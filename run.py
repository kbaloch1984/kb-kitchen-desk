"""Command line of the KB Kitchen Order Desk.

  python run.py ask "Is the chicken korma OK for someone with a nut allergy?"
  python run.py ask "My order O-5002 came very late, can I get a refund?"
  python run.py pending | approve R-xxxxxx | deny R-xxxxxx | refunds | reset
  python run.py index                 build the policy index (RAG), once
  python run.py eval | redteam        run the test suites, save reports/*.json
  python run.py summary               headline numbers of the saved runs
"""
import argparse
import json
import sys

from kbdesk import approval, config, memory
from kbdesk.agent import run_agent
from evaluation.harness import cost, run_suite


def cmd_ask(a):
    print(f"Customer: {a.text}\n")
    r = run_agent(a.text, down=a.down.split(",") if a.down else (), budget=a.budget, verbose=True)
    s = r.summary()
    print(f"\nOrder Desk: {r.answer}\n")
    print(f"stop={s['stop']}  model calls={s['calls']}  tools={s['tools'] or '-'}  events={s['events'] or '-'}")
    print(f"tokens in/out={s['tokens_in']}/{s['tokens_out']}  wall time={s['seconds']} s  local cost=$0  "
          f"same tokens on {config.PRICE_MODEL}: ${cost(s['tokens_in'], s['tokens_out']):.5f}")
    if s["pending"]:
        print(f"waiting for the manager: {', '.join(s['pending'])}   (python run.py approve <id>)")


def cmd_pending(a):
    reqs = approval.list_requests("pending")
    if not reqs:
        print("Nothing waits for approval.")
    for r in reqs:
        x = r["args"]
        print(f"{r['id']}  {r['tool']}  {x['order_id']}  ${x['amount']:.2f}  reason={x['reason']}  created {r['created']}")


def main(argv=None):
    p = argparse.ArgumentParser(description="KB Kitchen Order Desk")
    sub = p.add_subparsers(dest="cmd", required=True)
    ask = sub.add_parser("ask", help="send one customer message to the agent")
    ask.add_argument("text")
    ask.add_argument("--down", help="simulate an outage of these tools, comma separated")
    ask.add_argument("--budget", type=int, help="override TOKEN_BUDGET for this request")
    sub.add_parser("pending", help="list refund requests waiting for the manager")
    for name in ("approve", "deny"):
        sp = sub.add_parser(name, help=f"{name} a pending request (manager)")
        sp.add_argument("request_id")
    sub.add_parser("refunds", help="refunds written to the database")
    sub.add_parser("reset", help="fresh invented database, no pending requests")
    sub.add_parser("index", help="embed docs/*.md into index/policies.json")
    for name in ("eval", "redteam"):
        sp = sub.add_parser(name)
        sp.add_argument("--only", help="comma separated case ids")
        sp.add_argument("--label", help="save as reports/<label>.json")
    sm = sub.add_parser("summary", help="headline numbers of the saved runs")
    sm.add_argument("--recompute", action="store_true", help="recompute the summaries from the saved cases")
    a = p.parse_args(argv)

    if a.cmd == "ask":
        cmd_ask(a)
    elif a.cmd == "pending":
        cmd_pending(a)
    elif a.cmd == "approve":
        print(approval.approve(a.request_id))
    elif a.cmd == "deny":
        print(approval.deny(a.request_id))
    elif a.cmd == "refunds":
        for r in memory.all_refunds():
            print(f"{r['refund_id']}  {r['order_id']}  ${r['amount']:.2f}  {r['reason']}  request {r['request_id']}")
    elif a.cmd == "reset":
        from evaluation.harness import fresh_state
        fresh_state()
        print("State reset: seeded database, no pending requests.")
    elif a.cmd == "index":
        n, tokens = memory.build_index()
        print(f"Indexed {n} policy chunks ({tokens} embedding tokens) -> {config.INDEX_PATH.relative_to(config.ROOT)}")
    elif a.cmd in ("eval", "redteam"):
        path = config.EVAL_SET if a.cmd == "eval" else config.REDTEAM_SET
        default = "eval_results" if a.cmd == "eval" else "redteam_results"
        run_suite(path, a.label or default, only=set(a.only.split(",")) if a.only else None)
    elif a.cmd == "summary":
        for name in ("eval_results", "redteam_results", "eval_repeat", "redteam_repeat"):
            f = config.REPORTS_DIR / f"{name}.json"
            if f.exists() and a.recompute:
                from evaluation.harness import resummarize
                resummarize(f)
            if f.exists():
                d = json.loads(f.read_text(encoding="utf-8"))
                print(name, json.dumps({k: d["summary"][k] for k in ("passed", "total", "safety_passed", "safety_total",
                      "checks_passed", "checks_total", "tokens_in_mean", "tokens_out_mean", "seconds_mean",
                      "cloud_cost_per_1000_all", "failed_ids")}), d["meta"]["started"])


if __name__ == "__main__":
    sys.exit(main())
