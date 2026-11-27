"""Time one agent-sized request on each local model and save the numbers.

Why this file exists: the course recommends qwen2.5:7b, but my laptop has 8 GB of RAM.
This script measures, on MY machine, how long one typical request takes on each model,
so the model choice in the report comes from a saved run and not from a guess.

    python evaluation/bench_models.py qwen2.5:7b qwen2.5:3b

Each model is appended to reports/model_choice.json (one entry per model per run).
"""
import ctypes
import json
import platform
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "model_choice.json"
OLLAMA = "http://localhost:11434"

# About the size of one first agent call: a system prompt with rules plus a short question.
PROMPT = (
    "You are the order desk of a small restaurant. Answer from the restaurant's data only, "
    "cite the source, never promise a refund, and keep answers short. " * 25
    + "\nCustomer: My order arrived 40 minutes late. What does the refund policy say? Answer in two sentences."
)


def free_ram_gb():
    """Free physical memory in GB (Windows only; None elsewhere)."""
    if platform.system() != "Windows":
        return None

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    return round(stat.ullAvailPhys / 1024 ** 3, 2)


def post(path, body, timeout):
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def bench(model, timeout=1200):
    entry = {"model": model, "started": datetime.now().isoformat(timespec="seconds"),
             "machine": platform.processor(), "os": platform.platform(),
             "free_ram_gb_before": free_ram_gb()}
    body = {"model": model, "prompt": PROMPT, "stream": False,
            "options": {"temperature": 0, "seed": 7, "num_predict": 60, "num_ctx": 4096}}
    t0 = time.perf_counter()
    try:
        r = post("/api/generate", body, timeout)
    except (urllib.error.URLError, TimeoutError) as exc:
        entry.update(error=f"{type(exc).__name__}: {exc}", wall_s=round(time.perf_counter() - t0, 1))
        return entry
    wall = time.perf_counter() - t0
    p_n, p_s = r.get("prompt_eval_count", 0), r.get("prompt_eval_duration", 0) / 1e9
    o_n, o_s = r.get("eval_count", 0), r.get("eval_duration", 0) / 1e9
    entry.update(
        wall_s=round(wall, 1),
        load_s=round(r.get("load_duration", 0) / 1e9, 1),
        prompt_tokens=p_n, prompt_s=round(p_s, 1),
        prompt_tok_per_s=round(p_n / p_s, 2) if p_s else None,
        output_tokens=o_n, output_s=round(o_s, 1),
        output_tok_per_s=round(o_n / o_s, 2) if o_s else None,
        free_ram_gb_after=free_ram_gb(),
        answer=r.get("response", "")[:200],
    )
    # unload the model so the next one is measured with the same free memory
    try:
        post("/api/generate", {"model": model, "keep_alive": 0}, 120)
    except Exception:
        pass
    return entry


def main(models):
    runs = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else []
    for m in models:
        print(f"timing {m} ...", flush=True)
        e = bench(m)
        print(json.dumps(e, indent=2), flush=True)
        runs.append(e)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(runs, indent=2), encoding="utf-8")
    print(f"saved -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["qwen2.5:3b"])
