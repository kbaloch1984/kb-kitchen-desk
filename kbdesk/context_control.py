"""Block 2: context control. A hard token budget per request and a cut for long tool results.

The budget is checked BEFORE each model call with a cautious estimate (prompt + the largest reply),
so a call that could pass the ceiling is never sent. After the call the REAL counts from Ollama are charged.
The step limit (MAX_TURNS) is enforced by the loop in agent.py.
"""
import json
import math

from . import config


def estimate_tokens(messages, tools=None):
    """Cautious estimate of the prompt size: characters / CHARS_PER_TOKEN, rounded up."""
    chars = sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", ""))) for m in messages)
    if tools:
        chars += len(json.dumps(tools))
    return math.ceil(chars / config.CHARS_PER_TOKEN)


class TokenBudget:
    def __init__(self, limit=None):
        self.limit = limit if limit is not None else config.TOKEN_BUDGET
        self.used_in = 0
        self.used_out = 0

    @property
    def used(self):
        return self.used_in + self.used_out

    @property
    def left(self):
        return self.limit - self.used

    def can_afford(self, messages, tools=None):
        """(ok, needed): ok is False when the next call COULD go over the budget."""
        needed = estimate_tokens(messages, tools) + config.MAX_OUTPUT_TOKENS
        return needed <= self.left, needed

    def charge(self, tokens_in, tokens_out=0):
        self.used_in += tokens_in
        self.used_out += tokens_out


def clip(text, limit=None):
    """Cut a long tool result so one tool cannot flood the context window."""
    limit = limit or config.MAX_TOOL_CHARS
    if len(text) <= limit:
        return text
    return text[:limit] + f" ...[cut: {len(text) - limit} more characters]"
