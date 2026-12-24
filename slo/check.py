"""Replay the recorded metrics through the alert rules with promtool, and check which alerts fire and when.

The SLO alerts are printed but not judged. They need hours of data, and a recording has a few minutes.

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
SLO = ("VllmSloFastBurn", "VllmSloSlowBurn")
# recording -> the alerts that must fire during the fault. No other alert may fire during it.
EXPECT = {
    "stuck": {"VllmCannotGenerate", "VllmRequestsWithoutTokens"},
    "stuck-busy": {"VllmCannotGenerate", "VllmRequestsWithoutTokens"},
    "stuck-idle": {"VllmCannotGenerate"},
    "frozen-pod": {"VllmCannotGenerate", "VllmDown"},
    "overload": {"CommonSlowFirstToken", "CommonLongQueue"},
    "engine-crash": {"VllmCannotGenerate", "VllmDown"},
    "traffic-cut": set(),
    "kv-full": {"CommonSlowFirstToken", "CommonLongQueue"},
    "long-prompts": {"CommonSlowFirstToken", "CommonLongQueue"},
    "stuck-early": set(),  # ends 40s after the freeze, and the alert needs 45s
}
# recordings where VllmCannotGenerate must be waiting to fire at the end. In all others that expect no
# VllmCannotGenerate, it must not even start to wait: /health_generate answered every time.
PENDING_AT_END = {"stuck-early"}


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


def replay(promtool, rows):
    """Ask promtool for the alerts at every step. We expect none, so it lists the ones it got.

    Returns {"firing": {alert: [seconds]}, "pending": {alert: [seconds]}}.
    """
    times = range(0, len(rows) * STEP, STEP)
    test = {"rule_files": [f"{HERE}/vllm.rules.yml", f"{HERE}/common.rules.yml"], "evaluation_interval": "15s",
            "tests": [{"interval": f"{STEP}s", "input_series": series(rows), "promql_expr_test": [
                {"expr": "count by (alertname, alertstate) (ALERTS)", "eval_time": f"{t}s", "exp_samples": []}
                for t in times]}]}
    with tempfile.NamedTemporaryFile("w", suffix=".yml") as f:
        json.dump(test, f)  # JSON is valid YAML
        f.flush()
        r = subprocess.run([promtool, "test", "rules", f.name], capture_output=True, text=True)
    text = r.stdout + r.stderr
    out = {"firing": {}, "pending": {}}
    for t, body in re.findall(r"time: (\w+),\s*\n\s*exp:.*?\n\s*got:(.*?)(?=\n\s*expr:|\Z)", text, re.S):
        m = re.fullmatch(r"(?:(\d+)m)?(?:(\d+)s)?", t)
        for alert, state in re.findall(r'alertname="(\w+)", alertstate="(\w+)"', body):
            out[state].setdefault(alert, []).append(int(m[1] or 0) * 60 + int(m[2] or 0))
    if r.returncode and not out["firing"] and not out["pending"]:
        sys.exit(text[:3000])
    return out


def check(promtool, name):
    """Replay one recording. Returns (is it as expected, {alert: seconds from the start of the fault}, end of the fault)."""
    want = EXPECT[name]
    head, rows = load(name)
    got = replay(promtool, rows)
    start, end = (0, head["seconds"]) if head["fault"] == "none" else (head["fault_at"], head["fault_end"])
    firing = got["firing"]
    during = {k for k, v in firing.items() if k in OURS + COMMON and any(start <= t < end for t in v)}
    early = {k for k, v in firing.items() if head["fault"] != "none" and min(v) < start}
    pending = got["pending"].get("VllmCannotGenerate", [])
    waiting = (len(rows) - 1) * STEP in pending if name in PENDING_AT_END else "VllmCannotGenerate" in want or not pending
    return during == want and not early and waiting, {k: min(v) - start for k, v in sorted(firing.items())}, end - start


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--promtool", default="promtool")
    a = p.parse_args()
    ok = True
    for name in EXPECT:
        good, first, length = check(a.promtool, name)
        ok &= good
        print(f"{'ok  ' if good else 'FAIL'} {name}")
        for k, t in first.items():
            print(f"       {k}: first fired {t:.0f}s after the start of the fault"
                  + (", which is after it ended" if t >= length else "") + (" (not judged)" if k in SLO else ""))
        if not first:
            print("       no alert fired" + (", VllmCannotGenerate was waiting to fire at the end" if name in PENDING_AT_END else ""))
        if not good:
            print(f"       expected {sorted(EXPECT[name])}")
    sys.exit(not ok)


if __name__ == "__main__":
    main()
