"""Summarise a run: python report.py run.jsonl --fault-at 15 --fault-end 35"""
import argparse
import json


def pct(values, q):
    v = sorted(values)
    return v[min(len(v) - 1, int(q * len(v)))] if v else None


p = argparse.ArgumentParser()
p.add_argument("file")
p.add_argument("--fault-at", type=float, required=True)
p.add_argument("--fault-end", type=float, required=True)
a = p.parse_args()
rows = [json.loads(line) for line in open(a.file)][1:]
phases = {
    "before": [r for r in rows if r["sent"] + r["seconds"] < a.fault_at],
    "in flight at fault": [r for r in rows if r["sent"] < a.fault_at <= r["sent"] + r["seconds"]],
    "sent during fault": [r for r in rows if a.fault_at <= r["sent"] < a.fault_end],
    "sent after fault": [r for r in rows if r["sent"] >= a.fault_end],
}
print(f"{'phase':20} {'sent':>5} {'ok':>5} {'cut':>5} {'failed':>7} {'ttft p50':>9} {'ttft p95':>9} {'slowest':>8}")
for name, rs in phases.items():
    n = {k: sum(r["result"] == k for r in rs) for k in ("ok", "cut", "failed")}
    t = [r["ttft"] for r in rs if r["ttft"] is not None]
    slow = max((r["seconds"] for r in rs), default=0)
    print(f"{name:20} {len(rs):5} {n['ok']:5} {n['cut']:5} {n['failed']:7} {pct(t, .5) or '-':>9} {pct(t, .95) or '-':>9} {slow:8.1f}")
bad = [r["sent"] + r["seconds"] for r in rows if r["result"] != "ok"]
if bad:
    print(f"last client error seen {max(bad) - a.fault_at:.1f}s after the fault began")
