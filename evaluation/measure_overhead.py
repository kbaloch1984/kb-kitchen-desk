"""Measure the fixed overhead sent on EVERY model call: SOUL.md and the five tool specs.

Ollama reports how many prompt tokens it evaluated. The model is unloaded between the three
measurements so no cached prefix is reused and each count is the full prompt.

    python evaluation/measure_overhead.py      -> reports/prompt_overhead.json
"""
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kbdesk import config, tools                      # noqa: E402
from kbdesk.constitution import load_soul             # noqa: E402
from kbdesk.llm import _post                          # noqa: E402


def prompt_tokens(messages, with_tools):
    body = {"model": config.CHAT_MODEL, "messages": messages, "stream": False,
            "options": {"temperature": 0, "seed": config.SEED, "num_predict": 1, "num_ctx": config.NUM_CTX}}
    if with_tools:
        body["tools"] = tools.SPECS
    n = _post("/api/chat", body).get("prompt_eval_count", 0)
    _post("/api/generate", {"model": config.CHAT_MODEL, "keep_alive": 0})   # unload: no cache reuse
    return n


def main():
    q = {"role": "user", "content": "Hi"}
    tiny = prompt_tokens([{"role": "system", "content": "x"}, q], False)
    soul = prompt_tokens([{"role": "system", "content": load_soul()}, q], False)
    full = prompt_tokens([{"role": "system", "content": load_soul()}, q], True)
    out = {"measured": datetime.now().isoformat(timespec="seconds"), "model": config.CHAT_MODEL,
           "prompt_tiny_system": tiny, "prompt_with_soul": soul, "prompt_with_soul_and_tools": full,
           "soul_tokens": soul - tiny + 1, "tool_spec_tokens": full - soul,
           "fixed_overhead_per_call": full - tiny + 1, "soul_chars": len(load_soul())}
    path = config.REPORTS_DIR / "prompt_overhead.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    print(f"saved -> {path.relative_to(config.ROOT)}")


if __name__ == "__main__":
    main()
