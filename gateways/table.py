"""Make the tables in gateways/README.md from gateways/results/.

python gateways/table.py            write them into the README
python gateways/table.py --check    only compare, and exit with 1 if they differ
"""
import csv
import datetime
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import fault  # noqa: E402

GATEWAYS = {"litellm": "LiteLLM", "vllm-router": "vLLM Router", "sglang-router": "SGLang Router", "nginx": "nginx", "envoy": "Envoy"}
FAULTS = {"engine": "Only the engine frozen", "hang": "Whole server frozen", "kill": "Server killed"}
ENVOY = ["reuse", "reuse-keepalive", "reuse-2-checks"]
START, END = "<!-- made by table.py -->", "<!-- end -->"


def cell(folder, name):
    found = []
    for path in [f"{HERE}/results/{folder}/{name}.jsonl", *glob.glob(f"{HERE}/results/{folder}-[0-9]/{name}.jsonl")]:
        if os.path.exists(path):
            with open(path) as f:
                head, *rows = map(json.loads, f)
            found.append(fault.summary(rows, head["fault_began"], head["fault_ended"], 2))
    if not found:
        return "not run"
    before = f", and {sum(s['hit_before'] for s in found)} before the fault" if any(s["hit_before"] for s in found) else ""
    if len(found) > 1:
        hits, last = [s["failed"] + s["slow"] for s in found], [s["last_hit"] or 0 for s in found]
        return f"**{len(found)} runs:** {min(hits)} to {max(hits)}, last after {min(last):.0f} to {max(last):.0f}s{before}"
    s = found[0]
    if s["last_hit"] is None:
        return f"0 of {s['sent']}{before}"
    last = "to the end" if s["until_the_end"] else f"last after {s['last_hit']:.0f}s"
    return f"{s['failed'] + s['slow']} of {s['sent']}, {last}{before}"


def checks(setup):
    """Envoy's health checks that used a connection for the second time or later: passed, and failed after how many idle seconds."""
    passed, failed = 0, []
    for path in glob.glob(f"{HERE}/results/envoy-{setup}-vllm*/checks.log"):
        answered, timed_out = {}, set()
        with open(path) as f:
            for line in f:
                connection = re.search(r'"ConnectionId":"(\d+)"', line)[1]
                now = datetime.datetime.strptime(line[1:24], "%Y-%m-%d %H:%M:%S.%f")
                if "stream timeout" in line:  # the server that is broken
                    timed_out.add(connection)
                elif "response_code=200" in line:
                    passed += connection in answered
                    answered[connection] = now
                elif "stream error" in line and connection in answered and connection not in timed_out:
                    failed.append((now - answered[connection]).total_seconds())
    return passed, failed


def tables():
    out = []
    for name, title in FAULTS.items():
        out += [f"### {title}", "", "| Gateway | Setup | Hit, real vLLM | Hit, stand-ins |", "| --- | --- | --- | --- |"]
        out += [f"| {label} | {setup} | {cell(f'{g}-{setup}-vllm', name)} | {cell(f'{g}-{setup}-standin', name)} |"
                for g, label in GATEWAYS.items() for setup in ("default", "tuned", *ENVOY * (g == "envoy"))]
        out.append("")
    out += ["### Envoy's checks on a connection that was used before", "", "| Setup | Passed | Failed | Idle time before a failed check |",
            "| --- | --- | --- | --- |"]
    for setup in ("tuned", *ENVOY):
        passed, failed = checks(setup)
        out.append(f"| {setup} | {passed} | {len(failed)} | {f'{min(failed):.3f} to {max(failed):.3f}s' if failed else 'none'} |")
    out.append("")
    out += ["### First answer after `/health` said 200", "", "| CPU of the machine | Server starts | Time to the first token |",
            "| --- | --- | --- |"]
    waits = {}
    for path in glob.glob(f"{HERE}/results/*-vllm*/warm-*.jsonl"):
        with open(path) as f, open(f"{os.path.dirname(path)}/engine.jsonl") as g:
            waits.setdefault(json.loads(g.readline())["machine"]["chip"], []).append([json.loads(line) for line in f][1]["ttft"])
    out += [f"| {chip} | {len(w)} | {min(w):.1f} to {max(w):.1f}s |" for chip, w in sorted(waits.items(), key=lambda x: -max(x[1]))]
    calls = [row for path in glob.glob(f"{HERE}/results/first-answer/*.csv") for row in csv.DictReader(open(path))
             if row["check"] == "/health_generate"]
    out += ["", f"After that first answer, {sum(r['status'] != '200' for r in calls)} of {len(calls)} calls to `/health_generate` failed, "
            f"and the slowest took {max(float(r['seconds']) for r in calls):.2f}s (6 servers, vLLM 0.35.0 and 0.36.0, idle and with 2 "
            "requests per second).", ""]
    return "\n".join(out)


with open(f"{HERE}/README.md") as f:
    old = f.read()
start, end = old.index(START) + len(START), old.index(END)
new = f"{old[:start]}\n\n{tables()}\n{old[end:]}"
if "--check" in sys.argv[1:]:
    sys.exit("gateways/README.md does not match gateways/results/. Run python gateways/table.py" if new != old else 0)
with open(f"{HERE}/README.md", "w") as f:
    f.write(new)
