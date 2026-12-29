# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["litellm[proxy]==1.114.2"]
# ///
"""Break one of two replicas behind a real LiteLLM gateway, on any Mac or Linux machine, in about 5 minutes.

uv run demo.py

The gateway, the load, SIGKILL and SIGSTOP are real. The two model servers are stand-ins (standin.py), so no GPU, vLLM or
model is needed. Exits with 1 if the findings do not show up.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FULL = ["--fault", "kill", "--slots", "4", "--limit", "8", "--max-tokens", "20", "--rate", "14",
        "--fault-at", "10", "--fault-end", "30", "--seconds", "45"]
LIGHT = ["--max-tokens", "20", "--rate", "4", "--fault-at", "10", "--fault-end", "25", "--seconds", "38"]


def run(name, *options):
    print(f"running: {name} ...", flush=True)
    out = f"logs/demo-{name}.jsonl"
    done = subprocess.run([sys.executable, "lab.py", "--vllm", f"{HERE}/standin.py", "--model", "standin", "--out", out,
                           "--litellm", os.path.join(os.path.dirname(sys.executable), "litellm"), *options],
                          cwd=HERE, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"{done.stdout}{done.stderr}\nThe logs are in {HERE}/logs")
    with open(f"{HERE}/{out}") as f:
        return [json.loads(line) for line in f][1:]


def sent(rows, start, end):
    return [r for r in rows if start <= r["sent"] < end]


def answered(rows):
    return sum(r["result"] == "ok" for r in rows)


def slow(rows):
    return sum((r["ttft"] or 0) > 1 for r in rows)


def longest(rows):
    return max(r["ttft"] or 0 for r in rows)


# The same windows as in the README: light load during the fault, heavy load from 2s after the fault until its end.
killed = sent(run("killed", "--fault", "kill", *LIGHT), 10, 25)
frozen = sent(run("frozen", "--fault", "hang", *LIGHT), 10, 25)
engine = sent(run("engine-frozen", "--fault", "engine", *LIGHT), 10, 25)
on = sent(run("cooldown-on", *FULL), 12, 30)
off = sent(run("cooldown-off", *FULL, "--gateway-config", "gateway-no-cooldown.yaml"), 12, 30)

print(f"""
1. One of two replicas breaks for 15s. There is plenty of spare capacity.

   Fault             Requests  Failed  Waited over 1s  Longest wait
   Killed            {len(killed):8}  {len(killed) - answered(killed):6}  {slow(killed):14}  {longest(killed):11.1f}s
   Frozen            {len(frozen):8}  {len(frozen) - answered(frozen):6}  {slow(frozen):14}  {longest(frozen):11.1f}s
   Only engine frozen{len(engine):8}  {len(engine) - answered(engine):6}  {slow(engine):14}  {longest(engine):11.1f}s

   Real vLLM: killed 2, 2 failed and 0, 0 slow. Frozen 0, 0 failed and 28, 29 slow, up to 15.2s.
   Not measured with real vLLM: only the engine frozen, behind the gateway.

2. One replica is killed, and the other one gets more than it can carry. It refuses the extra work with a 503.

   LiteLLM cooldown  Answered, of {len(on)}
   On (default)      {answered(on)}
   Off               {answered(off)}

   Real vLLM: 24, 24 with cooldown on and 98, 98 with it off.
""")
problems = [text for bad, text in (
    (slow(frozen) <= slow(killed), "the frozen replica did not hold up more requests than the killed one"),
    (slow(engine) <= slow(killed), "the frozen engine did not hold up more requests than the killed replica"),
    (answered(off) < 2 * answered(on), "cooldown did not make the outage much worse")) if bad]
print("\n".join(f"NOT REPRODUCED: {x}" for x in problems) or "All findings showed up.")
sys.exit(bool(problems))
