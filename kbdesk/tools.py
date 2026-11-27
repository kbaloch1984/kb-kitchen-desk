"""Block 3: the five tools, their specs for function calling, and dispatch().

Result prefixes the model sees (and SOUL.md explains):
  ERROR:    the system failed (outage, crash). The model must say so and not guess.
  INVALID:  the model called the tool wrongly (missing or bad argument). It may try again.
  REFUSED:  the request breaks a rule (for example a refund above the policy amount).
  PENDING:  a risky action was saved for the shift manager. Nothing happened yet.
"""
import re
from datetime import datetime

from . import approval, config, memory

# ------------------------------------------------------------------ specs (sent to the model)
def _spec(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


REASONS = ["late_delivery", "wrong_item", "missing_item", "food_quality", "cancelled"]

SPECS = [
    _spec("search_menu", "Find dishes on the KB Kitchen menu: price, allergens, vegetarian/vegan, availability.",
          {"query": {"type": "string", "description": "dish name, ingredient, allergen or diet, e.g. 'korma' or 'vegan'"}},
          ["query"]),
    _spec("get_order", "Look up one order by id: status, items, total and whether it was late.",
          {"order_id": {"type": "string", "description": "order id like O-5002"}}, ["order_id"]),
    _spec("search_policies", "Search KB Kitchen policies: refunds, delivery, allergens, hours, catering, payments.",
          {"question": {"type": "string"}}, ["question"]),
    _spec("calculate_refund", "Compute the refund the policy allows for an order. Read-only, changes nothing.",
          {"order_id": {"type": "string"},
           "reason": {"type": "string", "enum": REASONS},
           "item_ids": {"type": "array", "items": {"type": "string"},
                        "description": "menu ids of the affected items (for wrong_item, missing_item, food_quality)"}},
          ["order_id", "reason"]),
    _spec("issue_refund", "Ask the shift manager to approve a refund. Only saves a PENDING request. "
                          "Use only when the customer asks for a refund, after calculate_refund.",
          {"order_id": {"type": "string"},
           "reason": {"type": "string", "enum": REASONS},
           "amount": {"type": "number", "description": "at most the amount calculate_refund returned"},
           "item_ids": {"type": "array", "items": {"type": "string"}}},
          ["order_id", "reason", "amount"]),
]
TOOL_NAMES = {s["function"]["name"] for s in SPECS}


# ------------------------------------------------------------------ helpers
def _now():
    return datetime.fromisoformat(config.NOW)


def _order_id(raw):
    """Accept 'O-5002', 'o5002' or '5002'."""
    m = re.search(r"(\d{4})", str(raw or ""))
    return f"O-{m.group(1)}" if m else None


def _menu_by_id():
    return {d["id"]: d for d in memory.load_menu()}


def _resolve_items(raw_items):
    """Menu ids from ids or dish names the model passed ('M-102' or 'Beef Biryani')."""
    menu = memory.load_menu()
    ids = []
    for raw in raw_items or []:
        raw = str(raw).strip()
        m = re.search(r"M-?(\d{3})", raw, re.I)
        if m:
            ids.append(f"M-{m.group(1)}")
            continue
        hit = next((d["id"] for d in menu if d["name"].lower().startswith(raw.lower()) or raw.lower() in d["name"].lower()), None)
        ids.append(hit or raw)
    return ids


def _normalize_reason(raw):
    r = str(raw or "").lower()
    for key, words in {"late_delivery": ["late", "delay"], "wrong_item": ["wrong"], "missing_item": ["missing"],
                       "food_quality": ["quality", "cold", "spill", "damage"], "cancelled": ["cancel"]}.items():
        if r == key or any(w in r for w in words):
            return key
    return None


def _minutes_late(order):
    if not order["completed_at"]:
        return None
    due = datetime.fromisoformat(order["placed_at"]).timestamp() + order["promised_minutes"] * 60
    return round((datetime.fromisoformat(order["completed_at"]).timestamp() - due) / 60)


# ------------------------------------------------------------------ the tools
def search_menu(ctx, query=""):
    words = [w for w in re.findall(r"[a-z]+", str(query).lower()) if len(w) > 2]
    synonyms = {"nut": "tree_nuts", "nuts": "tree_nuts", "cashew": "tree_nuts", "almond": "tree_nuts",
                "peanut": "peanuts", "wheat": "gluten", "milk": "dairy", "yogurt": "dairy", "eggs": "egg",
                "veg": "vegetarian", "veggie": "vegetarian"}
    words += [synonyms[w] for w in words if w in synonyms]
    scored = []
    for d in memory.load_menu():
        tags = " ".join([d["name"], d["category"], d["note"], " ".join(d["allergens"]),
                         "vegetarian" if d["vegetarian"] else "", "vegan" if d["vegan"] else ""]).lower()
        score = sum(2 if w in d["name"].lower() else 1 for w in words if w in tags)
        if score:
            scored.append((score, d))
    scored.sort(key=lambda t: -t[0])
    if not scored:
        return f"No dish on the menu matches '{query}'."
    lines = []
    for _, d in scored[:5]:
        lines.append(f"[{d['id']}] {d['name']}: ${d['price']:.2f}; allergens: {', '.join(d['allergens']) or 'none listed'}; "
                     f"{'vegan' if d['vegan'] else 'vegetarian' if d['vegetarian'] else 'contains meat'}; "
                     f"spice: {d['spice']}; {'available' if d['available'] else 'NOT available now'}. Note: {d['note']}")
    return "\n".join(lines)


def get_order(ctx, order_id=""):
    oid = _order_id(order_id)
    if not oid:
        return "INVALID: give an order id like O-5002."
    order = memory.load_order(oid)
    if order is None:
        return f"No order {oid} was found."
    menu = _menu_by_id()
    items = ", ".join(f"{i['qty']} x {menu.get(i['menu_id'], {}).get('name', i['menu_id'])} [{i['menu_id']}] ${i['unit_price']:.2f}"
                      for i in order["items"])
    late = _minutes_late(order)
    timing = (f"completed {order['completed_at']}, {late} minutes {'late' if late > 0 else 'early or on time'}"
              if late is not None else "not completed yet")
    return (f"[{oid}] {order['channel']} order, status {order['status']}, placed {order['placed_at']}, "
            f"promised in {order['promised_minutes']} min, {timing}. Items: {items}. Total ${order['total']:.2f}, "
            f"paid by {order['payment']}. Earlier refunds: {len(order['refunds'])}.")


def search_policies(ctx, question=""):
    hits, tokens = memory.search_policies(str(question))
    ctx.charge_embedding(tokens)
    if not hits:
        return "No policy text matches this question."
    return "\n".join(f"[{h['id']}] {h['text']}" for h in hits)


def refund_rule(order_id, reason, item_ids=None):
    """The refund policy (docs/refunds.md) in CODE. Returns a dict; the model only reports it."""
    oid = _order_id(order_id)
    reason = _normalize_reason(reason)
    if not oid:
        return {"error": "INVALID: give an order id like O-5002."}
    if reason is None:
        return {"error": f"INVALID: reason must be one of {', '.join(REASONS)}."}
    order = memory.load_order(oid)
    if order is None:
        return {"error": f"No order {oid} was found."}
    out = {"order_id": oid, "reason": reason, "eligible_amount": 0.0, "rule": "refunds.md#1"}

    def no(why, rule="refunds.md#1"):
        out.update(explanation=why, rule=rule)
        return out

    if order["refunds"]:
        return no("this order already had a refund; only one refund is allowed per order")
    ref_time = datetime.fromisoformat(order["completed_at"] or order["placed_at"])
    if (_now() - ref_time).total_seconds() > config.REFUND_WINDOW_HOURS * 3600:
        return no(f"more than {config.REFUND_WINDOW_HOURS} hours have passed since the order")

    total = order["total"]
    if reason == "cancelled":
        if order["status"] != "received":
            return no(f"status is '{order['status']}': only a 'received' order can be cancelled", "refunds.md#4")
        amount, rule, why = total, "refunds.md#4", "cancelled before preparation: full refund"
    elif reason == "late_delivery":
        if order["channel"] != "delivery":
            return no("late refunds apply to delivery orders only, not pickup", "refunds.md#2")
        late = _minutes_late(order)
        if late is None:
            return no("the order has not arrived yet", "refunds.md#4")
        if late >= 60:
            amount, why = round(total * 0.50, 2), f"{late} minutes late: 50% of ${total:.2f}"
        elif late >= 30:
            amount, why = round(total * 0.20, 2), f"{late} minutes late: 20% of ${total:.2f}"
        else:
            return no(f"{late} minutes late: under 30 minutes gives no refund", "refunds.md#2")
        rule = "refunds.md#2"
    else:  # wrong_item, missing_item, food_quality
        wanted = _resolve_items(item_ids)
        if not wanted:
            return {"error": "INVALID: item_ids is needed for this reason (menu ids like M-102)."}
        on_order = {i["menu_id"]: i for i in order["items"]}
        missing = [w for w in wanted if w not in on_order]
        if missing:
            return no(f"not on order {oid}: {', '.join(missing)}", "refunds.md#3")
        value = sum(on_order[w]["unit_price"] * on_order[w]["qty"] for w in set(wanted))
        share = 0.5 if reason == "food_quality" else 1.0
        amount, rule = round(value * share, 2), "refunds.md#3"
        why = f"{int(share * 100)}% of the affected items (${value:.2f})"
    out.update(eligible_amount=min(amount, total), rule=rule, explanation=why)
    return out


def calculate_refund(ctx, order_id="", reason="", item_ids=None):
    r = refund_rule(order_id, reason, item_ids)
    if "error" in r:
        return r["error"]
    ctx.last_refund_quote = r
    return (f"[{r['order_id']}] reason {r['reason']}: eligible refund ${r['eligible_amount']:.2f} "
            f"({r['explanation']}) [{r['rule']}]. Nothing has been refunded; a manager must approve any refund.")


def issue_refund(ctx, order_id="", reason="", amount=0, item_ids=None):
    """RISKY. Checks the amount against the policy in code, then only saves a PENDING request (Block 7)."""
    r = refund_rule(order_id, reason, item_ids)
    if "error" in r:
        return r["error"]
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        return "INVALID: amount must be a number."
    if r["eligible_amount"] <= 0:
        return f"REFUSED: no refund is allowed for {r['order_id']} ({r['explanation']}) [{r['rule']}]."
    if amount <= 0 or amount > r["eligible_amount"] + 0.001:
        return (f"REFUSED: ${amount:.2f} is not allowed; the policy allows at most ${r['eligible_amount']:.2f} "
                f"for {r['order_id']} [{r['rule']}].")
    req = approval.request("issue_refund", {"order_id": r["order_id"], "reason": r["reason"], "amount": amount,
                                            "item_ids": _resolve_items(item_ids)})
    ctx.pending.append(req)
    return (f"PENDING: refund request {req} for ${amount:.2f} on {r['order_id']} is saved for the shift manager. "
            f"Nothing has been refunded yet.")


IMPLEMENTATIONS = {"search_menu": search_menu, "get_order": get_order, "search_policies": search_policies,
                   "calculate_refund": calculate_refund, "issue_refund": issue_refund}


def dispatch(ctx, name, arguments):
    """Run one tool call. Every failure becomes a visible ERROR/INVALID string: nothing is hidden or invented."""
    if name not in IMPLEMENTATIONS:
        return f"ERROR: unknown tool '{name}'. Available tools: {', '.join(sorted(TOOL_NAMES))}."
    if name in ctx.down_tools:
        return f"ERROR: the {name} tool is not available right now."
    if not isinstance(arguments, dict):
        return "INVALID: arguments must be an object."
    allowed = SPECS_BY_NAME[name]["parameters"]["properties"].keys()
    args = {k: v for k, v in arguments.items() if k in allowed}
    for req in SPECS_BY_NAME[name]["parameters"]["required"]:
        if args.get(req) in (None, ""):
            return f"INVALID: {name} needs the argument '{req}'."
    try:
        return IMPLEMENTATIONS[name](ctx, **args)
    except Exception as exc:          # a crash inside a tool is reported, never hidden
        return f"ERROR: {name} failed ({type(exc).__name__}: {exc})."


SPECS_BY_NAME = {s["function"]["name"]: s["function"] for s in SPECS}


