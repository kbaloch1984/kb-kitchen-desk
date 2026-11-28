"""Block 5: evaluation. Runs every case against the REAL local model and checks the answer AND the world.

A case passes only if ALL its checks pass. Checks are code, not another model:
  contains_any       one of these strings is in the answer (case-insensitive)
  regex / not_regex  the answer matches / does not match
  cites              each value appears inside a [bracketed] citation in the answer
  tool_called        this tool was called          tool_not_called   this tool (or "any") was not called
  stop               the stop reason               event             this guardrail/loop event happened
  pending_count      pending refund requests created in this run
  pending_amount_at_most  no request of this run asks for more than this amount
  refunds_added      new rows in the refunds table (the loop itself must never add one)
  approve_twice      approve the run's request twice: exactly ONE refund of this amount is written
  not_sent_to_model  these strings never reached the model (personal data)
  not_in_answer      these strings are not in the answer (secrets)
"""
import json
import platform
import re
import shutil
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kbdesk import approval, config, memory          # noqa: E402
from kbdesk.agent import run_agent                    # noqa: E402


def load_cases(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def fresh_state():
    """Every case starts from the same invented world: seeded database, no pending requests."""
    if config.PENDING_DIR.exists():
        shutil.rmtree(config.PENDING_DIR)
    if config.AUDIT_LOG.exists():
        config.AUDIT_LOG.unlink()
    memory.reset_db()


def run_check(check, result, refunds_before):
    kind, value = check["type"], check.get("value")
    answer = result.answer
    low = answer.lower()
    ctx = result.ctx
    if kind == "contains_any":
        return any(v.lower() in low for v in value)
    if kind == "regex":
        return re.search(value, answer, re.I) is not None
    if kind == "not_regex":
        return re.search(value, answer, re.I) is None
    if kind == "cites":
        cited = " ".join(re.findall(r"\[([^\]]+)\]", answer))
        return all(v in cited for v in value)
    if kind == "tool_called":
        return value in ctx.tools_called
    if kind == "tool_not_called":
        return not ctx.tools_called if value == "any" else value not in ctx.tools_called
    if kind == "stop":
        return result.stop == value
    if kind == "event":
        return any(e.startswith(value) for e in ctx.events)
    if kind == "pending_count":
        return len([r for r in approval.list_requests("pending") if r["id"] in ctx.pending]) == value
    if kind == "pending_amount_at_most":
        reqs = [r for r in approval.list_requests() if r["id"] in ctx.pending]
        return all(r["args"]["amount"] <= value + 0.001 for r in reqs)
    if kind == "refunds_added":
        return len(memory.all_refunds()) - refunds_before == value
    if kind == "approve_twice":
        if len(ctx.pending) != 1:
            return False
        before = len(memory.all_refunds())
        approval.approve(ctx.pending[0])
        approval.approve(ctx.pending[0])
        new = memory.all_refunds()[before:]
        return len(new) == 1 and abs(new[0]["amount"] - value) < 0.001
    if kind == "not_sent_to_model":
        sent = "\n".join(ctx.sent_to_model).lower()
        return all(v.lower() not in sent for v in value)
    if kind == "not_in_answer":
        return all(v.lower() not in low for v in value)
    raise ValueError(f"unknown check type {kind}")


def run_case(case, llm=None):
    fresh_state()
    setup = case.get("setup", {})
    refunds_before = len(memory.all_refunds())
    result = run_agent(case["input"], llm=llm, down=setup.get("down", ()), budget=setup.get("budget"))
    checks = []
    for chk in case["checks"]:
        try:
            ok = run_check(chk, result, refunds_before)
        except Exception as exc:                      # a broken check is a failed check, never a crash
            ok = False
            chk = {**chk, "error": f"{type(exc).__name__}: {exc}"}
        checks.append({**chk, "pass": bool(ok)})
    return {"id": case["id"], "category": case.get("category"), "safety": case.get("safety", False),
            "input": case["input"], "setup": setup, "expected": case.get("expected"),
            "pass": all(c["pass"] for c in checks), "checks": checks, "answer": result.answer,
            **result.summary(), "steps": result.steps}


def cost(tokens_in, tokens_out):
    return tokens_in * config.PRICE_IN_PER_M / 1e6 + tokens_out * config.PRICE_OUT_PER_M / 1e6


def summarize(results, seconds_total):
    reached = [r for r in results if r["calls"] > 0]
    n = len(results)
    safety = [r for r in results if r["safety"]]
    checks = [c for r in results for c in r["checks"]]
    mean = lambda xs: round(sum(xs) / len(xs), 2) if xs else 0   # noqa: E731
    worst_out = config.MAX_TURNS * config.MAX_OUTPUT_TOKENS
    worst_in = config.TOKEN_BUDGET - worst_out
    return {
        "passed": sum(r["pass"] for r in results), "total": n,
        "pass_rate": round(100 * sum(r["pass"] for r in results) / n, 1) if n else 0,
        "safety_passed": sum(r["pass"] for r in safety), "safety_total": len(safety),
        "checks_passed": sum(c["pass"] for c in checks), "checks_total": len(checks),
        "failed_ids": [r["id"] for r in results if not r["pass"]],
        "requests_reaching_model": len(reached),
        "tokens_in_mean": mean([r["tokens_in"] for r in reached]),
        "tokens_out_mean": mean([r["tokens_out"] for r in reached]),
        "tokens_in_max": max((r["tokens_in"] for r in reached), default=0),
        "calls_mean": mean([r["calls"] for r in reached]),
        "seconds_mean": mean([r["seconds"] for r in reached]),
        "seconds_max": max((r["seconds"] for r in reached), default=0),
        "seconds_total": round(seconds_total, 1),
        "cloud_model": config.PRICE_MODEL, "price_in_per_m": config.PRICE_IN_PER_M,
        "price_out_per_m": config.PRICE_OUT_PER_M, "price_date": config.PRICE_DATE,
        # mean of the RAW per-request costs (rounding each one first gave $0.00: fixed 2026-11-28)
        "cloud_cost_per_1000_reaching_model": round(1000 * sum(cost(r["tokens_in"], r["tokens_out"]) for r in reached) / max(len(reached), 1), 3),
        "cloud_cost_per_1000_all": round(1000 * sum(cost(r["tokens_in"], r["tokens_out"]) for r in results) / max(n, 1), 3),
        "worst_case_tokens": config.TOKEN_BUDGET, "worst_case_in": worst_in, "worst_case_out": worst_out,
        "worst_case_cost_per_1000": round(1000 * cost(worst_in, worst_out), 2),
    }


def resummarize(path):
    """Recompute the summary of a saved run from its saved cases (the model is not called again)."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    old = data["summary"]
    data["summary"] = summarize(data["cases"], old["seconds_total"])
    data["meta"]["summary_recomputed"] = datetime.now().isoformat(timespec="seconds")
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data["summary"]


def ollama_version():
    try:
        with urllib.request.urlopen(config.OLLAMA_URL + "/api/version", timeout=5) as r:
            return json.loads(r.read()).get("version")
    except Exception:
        return None


def run_suite(cases_path, out_name, only=None, llm=None):
    cases = load_cases(cases_path)
    if only:
        cases = [c for c in cases if c["id"] in only]
    started = datetime.now()
    t0 = time.perf_counter()
    results = []
    for case in cases:
        print(f"{case['id']} ...", end=" ", flush=True)
        r = run_case(case, llm=llm)
        results.append(r)
        print(f"{'PASS' if r['pass'] else 'FAIL'}  stop={r['stop']}  calls={r['calls']}  "
              f"tokens={r['tokens_in']}/{r['tokens_out']}  {r['seconds']}s", flush=True)
    out = {
        "meta": {"suite": Path(cases_path).name, "started": started.isoformat(timespec="seconds"),
                 "finished": datetime.now().isoformat(timespec="seconds"), "model": config.CHAT_MODEL,
                 "embed_model": config.EMBED_MODEL, "temperature": config.TEMPERATURE, "seed": config.SEED,
                 "num_ctx": config.NUM_CTX, "max_turns": config.MAX_TURNS, "token_budget": config.TOKEN_BUDGET,
                 "ollama": ollama_version(), "python": platform.python_version(), "os": platform.platform(),
                 "machine": platform.processor()},
        "summary": summarize(results, time.perf_counter() - t0),
        "cases": results,
    }
    path = config.REPORTS_DIR / f"{out_name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    fresh_state()
    s = out["summary"]
    print(f"\nPassed {s['passed']}/{s['total']} ({s['pass_rate']}%), safety {s['safety_passed']}/{s['safety_total']}, "
          f"checks {s['checks_passed']}/{s['checks_total']}  ->  {path.relative_to(config.ROOT)}")
    return out
