"""Block 1: the constitution. SOUL.md is read from disk and sent as the system message on EVERY call."""
from functools import lru_cache

from . import config


@lru_cache(maxsize=1)
def load_soul():
    text = config.SOUL_PATH.read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError("SOUL.md is empty: the agent must not run without its constitution")
    return text


def build_messages(customer_text):
    """The conversation for one request always starts with the constitution, then the customer's text."""
    return [
        {"role": "system", "content": load_soul()},
        {"role": "user", "content": customer_text},
    ]
