"""Make the tables in gateways/README.md from gateways/results/.

python gateways/table.py            write them into the README
python gateways/table.py --check    only compare, and exit with 1 if they differ
"""
import csv
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import fault  # noqa: E402

GATEWAYS = {"litellm": "LiteLLM", "vllm-router": "vLLM Router", "sglang-router": "SGLang Router", "nginx": "nginx", "envoy": "Envoy"}
FAULTS = {"engine": "Only the engine frozen", "hang": "Whole server frozen", "kill": "Server killed"}
START, END = "<!-- made by table.py -->", "<!-- end -->"


def cell(folder, name):
    path = f"{HERE}/results/{folder}/{name}.jsonl"
    if not os.path.exists(path):
        return "no data"
    with open(path) as f:
        head, *rows = map(json.loads, f)
    s = fault.summary(rows, head["fault_began"], head["fault_ended"], 2)
    last = "none" if s["last_hit"] is None else "to the end" if s["until_the_end"] else f"last after {s['last_hit']:.0f}s"
    before = f", and {s['hit_before']} before the fault" if s["hit_before"] else ""
    return f"{s['failed'] + s['slow']} of {s['sent']}, {last}{before}" if s["last_hit"] is not None else f"0 of {s['sent']}{before}"


def tables():
    out = []
    for name, title in FAULTS.items():
        out += [f"### {title}", "", "| Gateway | Setup | Hit, real vLLM | Hit, stand-ins |", "| --- | --- | --- | --- |"]
        out += [f"| {label} | {setup} | {cell(f'{g}-{setup}-vllm', name)} | {cell(f'{g}-{setup}-standin', name)} |"
                for g, label in GATEWAYS.items() for setup in ("default", "tuned", *["reuse"] * (g == "envoy"))]
        out.append("")
    out += ["### First answer after `/health` said 200", "", "| CPU of the machine | Server starts | Time to the first token |",
            "| --- | --- | --- |"]
    waits = {}
    for path in glob.glob(f"{HERE}/results/*-vllm/warm-*.jsonl"):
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
