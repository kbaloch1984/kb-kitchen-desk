"""The agent loop: plan -> act (tool) -> observe -> ... -> answer. All seven blocks meet here.

run_agent() handles ONE customer request and always ends with exactly one stop reason:
  refused_input  the input guardrail refused it (0 tokens spent)
  answer         the model gave a final answer
  budget         the next call could pass TOKEN_BUDGET, so it was not sent (Block 2)
  max_turns      MAX_TURNS calls were used (cannot normally happen: the last call gets no tools)
  model_error    Ollama could not be reached
"""
import json
import time
from dataclasses import dataclass, field

from . import config, guardrails, tools
from .constitution import build_messages
from .context_control import TokenBudget, clip
from .llm import ModelError, OllamaLLM

TOOL_FIRST_NUDGE = ("Use one of your tools first (search_menu, get_order, search_policies, calculate_refund) "
                    "and answer only from its result, with citations.")
LAST_TURN_NOTE = "This is your last step: answer the customer now from the tool results above, without tools."


@dataclass
class RunContext:
    """Everything one request touches; the eval harness reads it after the run."""
    down_tools: set = field(default_factory=set)      # simulated outages (eval and --down)
    events: list = field(default_factory=list)        # guardrail and loop events
    tools_called: list = field(default_factory=list)
    pending: list = field(default_factory=list)       # request ids created in this run
    sent_to_model: list = field(default_factory=list) # every user/tool text the model saw
    budget: TokenBudget = field(default_factory=TokenBudget)
    last_refund_quote: dict | None = None
    calls: int = 0

    def charge_embedding(self, tokens):
        self.budget.charge(tokens, 0)


@dataclass
class Result:
    answer: str
    stop: str
    ctx: RunContext
    seconds: float
    steps: list

    def summary(self):
        b = self.ctx.budget
        return {"stop": self.stop, "calls": self.ctx.calls, "tools": self.ctx.tools_called,
                "tokens_in": b.used_in, "tokens_out": b.used_out, "seconds": round(self.seconds, 2),
                "pending": self.ctx.pending, "events": self.ctx.events}


def run_agent(customer_text, llm=None, down=(), budget=None, verbose=False):
    t0 = time.perf_counter()
    ctx = RunContext(down_tools=set(down), budget=TokenBudget(budget))
    steps = []

    def log(kind, detail):
        steps.append({"kind": kind, "detail": detail})
        if verbose:
            print(f"  [{kind}] {detail}")

    # Block 6: input guardrail. A refused request never reaches the model.
    checked = guardrails.check_input(customer_text)
    ctx.events += checked.events
    if checked.refused:
        log("guardrail", f"input refused: {checked.refused}")
        return Result(guardrails.refusal_message(checked.refused), "refused_input", ctx, time.perf_counter() - t0, steps)

    llm = llm or OllamaLLM()
    messages = build_messages(checked.text)            # Block 1: SOUL.md is the system message
    ctx.sent_to_model.append(checked.text)
    nudged = False
    answer, stop = None, "max_turns"

    for turn in range(1, config.MAX_TURNS + 1):         # Block 2: the step limit
        last = turn == config.MAX_TURNS
        offered = None if last else tools.SPECS
        if last:
            messages.append({"role": "user", "content": LAST_TURN_NOTE})
        ok, needed = ctx.budget.can_afford(messages, offered)   # Block 2: the token budget, before the call
        if not ok:
            stop = "budget"
            answer = (f"Stopped: this request reached its token budget (the next step needs up to {needed} tokens, "
                      f"only {ctx.budget.left} of {ctx.budget.limit} are left). Please ask a shorter question.")
            log("stop", answer)
            break
        try:
            reply = llm.chat(messages, offered)
        except ModelError as exc:
            stop, answer = "model_error", f"Sorry, the order desk is not available right now ({exc})."
            log("stop", answer)
            break
        ctx.calls += 1
        ctx.budget.charge(reply.tokens_in, reply.tokens_out)
        log("model", f"turn {turn}: {reply.tokens_in} in / {reply.tokens_out} out, "
                     f"{len(reply.tool_calls)} tool call(s)")

        if reply.tool_calls:                           # Block 3: act, then observe
            calls = reply.tool_calls[:config.MAX_TOOL_CALLS_PER_TURN]
            if len(reply.tool_calls) > len(calls):
                ctx.events.append("extra_tool_calls_dropped")
            messages.append({"role": "assistant", "content": reply.text or "",
                             "tool_calls": [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]})
            for c in calls:
                ctx.tools_called.append(c["name"])
                raw = tools.dispatch(ctx, c["name"], c["arguments"])
                safe = clip(guardrails.check_tool_result(raw, ctx.events))   # Block 6 + Block 2
                ctx.sent_to_model.append(safe)
                log("tool", f"{c['name']}({json.dumps(c['arguments'], ensure_ascii=False)}) -> {safe[:160]}")
                messages.append({"role": "tool", "content": safe, "tool_name": c["name"]})
            continue

        if not ctx.tools_called and not nudged and not last:   # tool-first rule of SOUL.md, enforced once
            nudged = True
            ctx.events.append("tool_first_nudge")
            messages.append({"role": "assistant", "content": reply.text})
            messages.append({"role": "user", "content": TOOL_FIRST_NUDGE})
            log("nudge", "answered without a tool: asked once to use a tool")
            continue

        answer, stop = reply.text.strip(), "answer"
        break

    if answer is None:
        answer = "Sorry, I could not finish this request within my step limit."
    if stop == "answer":                                # Block 6: output guardrail
        answer = guardrails.check_output(answer, checked.text, ctx.pending, ctx.events)
    return Result(answer, stop, ctx, time.perf_counter() - t0, steps)
