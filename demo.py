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


def run(number, name, start, end, *options):
    """Run the lab once, and return the requests sent between start and end."""
    print(f"{number} of 5: {name}, about 1 minute ...", flush=True)
    out = f"logs/demo-{name}.jsonl"
    done = subprocess.run([sys.executable, "lab.py", "--vllm", f"{HERE}/standin.py", "--model", "standin", "--out", out,
                           "--litellm", os.path.join(os.path.dirname(sys.executable), "litellm"), *options],
                          cwd=HERE, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"{done.stdout}{done.stderr}\nThe logs are in {HERE}/logs")
    with open(f"{HERE}/{out}") as f:
        rows = [r for r in [json.loads(line) for line in f][1:] if start <= r["sent"] < end]
    print(f"        {len(rows)} requests during the fault: {answered(rows)} answered, {slow(rows)} waited over 1s, "
          f"longest wait {longest(rows):.1f}s", flush=True)
    return rows


def answered(rows):
    return sum(r["result"] == "ok" for r in rows)


def slow(rows):
    return sum((r["ttft"] or 0) > 1 for r in rows)


def longest(rows):
    return max(r["ttft"] or 0 for r in rows)


# The same windows as in the README: light load during the fault, heavy load from 2s after the fault until its end.
killed = run(1, "killed", 10, 25, "--fault", "kill", *LIGHT)
frozen = run(2, "frozen", 10, 25, "--fault", "hang", *LIGHT)
engine = run(3, "engine-frozen", 10, 25, "--fault", "engine", *LIGHT)
on = run(4, "cooldown-on", 12, 30, *FULL)
off = run(5, "cooldown-off", 12, 30, *FULL, "--gateway-config", "gateway-no-cooldown.yaml")

print(f"""
1. One of two replicas breaks for 15s. There is plenty of spare capacity.

   Fault             Requests  Failed  Waited over 1s  Longest wait
   Killed            {len(killed):8}  {len(killed) - answered(killed):6}  {slow(killed):14}  {longest(killed):11.1f}s
   Frozen            {len(frozen):8}  {len(frozen) - answered(frozen):6}  {slow(frozen):14}  {longest(frozen):11.1f}s
   Only engine frozen{len(engine):8}  {len(engine) - answered(engine):6}  {slow(engine):14}  {longest(engine):11.1f}s

   Real vLLM: killed 2, 2 failed and 0, 0 slow. Frozen 0, 0 failed and 28, 29 slow, up to 15.2s.
   Only the engine frozen, with real vLLM behind the gateway: see gateways/README.md.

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
