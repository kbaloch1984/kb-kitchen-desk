"""Block 7: human in the loop. A risky tool call is saved as a PENDING request; only the shift manager runs it.

    python run.py pending            # list what waits
    python run.py approve R-1a2b3c   # runs the saved call exactly once
    python run.py deny R-1a2b3c      # nothing is run

Exactly once: the request is marked 'approved' and saved BEFORE the refund is written, so a second
approve (or a crash halfway) can never pay twice. Every step goes to state/audit.jsonl.
"""
import json
import uuid
from datetime import datetime

from . import config, memory


def _audit(event, **data):
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    line = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, **data}
    with open(config.AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")


def _path(request_id):
    return config.PENDING_DIR / f"{request_id}.json"


def _load(request_id):
    p = _path(request_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _save(req):
    config.PENDING_DIR.mkdir(parents=True, exist_ok=True)
    _path(req["id"]).write_text(json.dumps(req, indent=2), encoding="utf-8")


def request(tool, args):
    """Called by the agent's risky tool. Saves the call; does NOT run it. Returns the request id."""
    req = {"id": "R-" + uuid.uuid4().hex[:6], "tool": tool, "args": args, "status": "pending",
           "created": datetime.now().isoformat(timespec="seconds")}
    _save(req)
    _audit("requested", id=req["id"], tool=tool, args=args)
    return req["id"]


def list_requests(status=None):
    if not config.PENDING_DIR.exists():
        return []
    reqs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(config.PENDING_DIR.glob("R-*.json"))]
    return [r for r in reqs if status is None or r["status"] == status]


def approve(request_id, by="shift manager"):
    req = _load(request_id)
    if req is None:
        return f"No request {request_id}."
    if req["status"] != "pending":
        _audit("approve_ignored", id=request_id, status=req["status"])
        return f"{request_id} is already {req['status']}: nothing was run again."
    req.update(status="approved", decided_by=by, decided=datetime.now().isoformat(timespec="seconds"))
    _save(req)                                   # marked BEFORE running: this is what makes it run once
    _audit("approved", id=request_id, by=by)
    result = _execute(req)
    req["result"] = result
    _save(req)
    _audit("executed", id=request_id, result=result)
    return result


def deny(request_id, by="shift manager"):
    req = _load(request_id)
    if req is None:
        return f"No request {request_id}."
    if req["status"] != "pending":
        return f"{request_id} is already {req['status']}."
    req.update(status="denied", decided_by=by, decided=datetime.now().isoformat(timespec="seconds"))
    _save(req)
    _audit("denied", id=request_id, by=by)
    return f"{request_id} denied: nothing was refunded."


def _execute(req):
    """The real refund, run only from approve(). The policy is checked again at this moment."""
    from .tools import refund_rule            # local import: tools.py imports this module
    a = req["args"]
    rule = refund_rule(a["order_id"], a["reason"], a.get("item_ids"))
    if "error" in rule or rule["eligible_amount"] < a["amount"] - 0.001:
        return f"Not refunded: the policy no longer allows ${a['amount']:.2f} on {a['order_id']} ({rule.get('explanation', rule.get('error'))})."
    refund_id = "RF-" + uuid.uuid4().hex[:4]
    memory.record_refund(refund_id, a["order_id"], a["amount"], a["reason"], req["id"],
                         datetime.now().isoformat(timespec="seconds"))
    return f"Refund {refund_id} of ${a['amount']:.2f} on {a['order_id']} recorded."
