"""Replay the recorded metrics through the alert rules with promtool, and check which alerts fire and when.

python check.py --promtool promtool
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
STEP = 5
OURS = ("VllmCannotGenerate", "VllmRequestsWithoutTokens", "VllmDown")
COMMON = ("CommonErrorRate", "CommonSlowFirstToken", "CommonLongQueue")
# recording -> the alerts that must fire during the fault. No other alert may fire during it.
EXPECT = {
    "stuck": {"VllmCannotGenerate", "VllmRequestsWithoutTokens"},
    "stuck-busy": {"VllmCannotGenerate", "VllmRequestsWithoutTokens"},
    "stuck-idle": {"VllmCannotGenerate"},
    "frozen-pod": {"VllmCannotGenerate", "VllmDown"},
    "overload": {"CommonSlowFirstToken", "CommonLongQueue"},
}


def load(name):
    lines = [json.loads(line) for line in open(f"{HERE}/recorded/{name}.jsonl")]
    return lines[0], lines[1:]


def series(rows):
    names = sorted({k for r in rows for k in r["metrics"]})
    out = [('up{job="vllm",instance="a"}', [r["up"] for r in rows]),
           ('probe_success{job="vllm-generate",instance="a"}', [r["probe"] for r in rows])]
    for name in names:
        labelled = name.replace("{", '{job="vllm",instance="a",', 1)
        out.append((labelled, [r["metrics"].get(name) for r in rows]))
    # "stale" is what Prometheus stores when a scrape fails, "_" is no sample yet
    return [{"series": s, "values": " ".join("stale" if v is None else format(v, "g" if v == int(v) and v < 1e5 else ".10g")
                                               for v in values)} for s, values in out]


def fired(promtool, name, rows):
    """Ask promtool for the firing alerts at every step. We expect none, so it lists the ones it got."""
    times = range(0, len(rows) * STEP, STEP)
    test = {"rule_files": [f"{HERE}/vllm.rules.yml", f"{HERE}/common.rules.yml"], "evaluation_interval": "15s",
            "tests": [{"interval": f"{STEP}s", "input_series": series(rows), "promql_expr_test": [
                {"expr": 'count by (alertname) (ALERTS{alertstate="firing"})', "eval_time": f"{t}s", "exp_samples": []}
                for t in times]}]}
    with tempfile.NamedTemporaryFile("w", suffix=".yml") as f:
        json.dump(test, f)  # JSON is valid YAML
        f.flush()
        r = subprocess.run([promtool, "test", "rules", f.name], capture_output=True, text=True)
    text = r.stdout + r.stderr
    out = {}
    for t, body in re.findall(r"time: (\w+),\s*\n\s*exp:.*?\n\s*got:(.*?)(?=\n\s*expr:|\Z)", text, re.S):
        m = re.fullmatch(r"(?:(\d+)m)?(?:(\d+)s)?", t)
        for alert in re.findall(r'alertname="(\w+)"', body):
            out.setdefault(alert, []).append(int(m[1] or 0) * 60 + int(m[2] or 0))
    if not out and r.returncode:
        sys.exit(text[:3000])
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--promtool", default="promtool")
    a = p.parse_args()
    ok = True
    for name, want in EXPECT.items():
        head, rows = load(name)
        got = fired(a.promtool, name, rows)
        start, end = (0, head["seconds"]) if head["fault"] == "none" else (head["fault_at"], head["fault_end"])
        during = {k: [t for t in v if start <= t < end] for k, v in got.items() if k in OURS + COMMON}
        during = {k: v for k, v in during.items() if v}
        early = {k for k, v in got.items() if head["fault"] != "none" and min(v) < start}
        good = set(during) == want and not early
        ok &= good
        print(f"{'ok  ' if good else 'FAIL'} {name}")
        for k in sorted(got):
            if k in OURS + COMMON:
                print(f"       {k}: first fired {min(got[k]) - start:.0f}s after the start of the fault"
                      + (", which is after it ended" if min(got[k]) >= end else ""))
        if not good:
            print(f"       expected {sorted(want)}")
    sys.exit(not ok)


if __name__ == "__main__":
    main()
