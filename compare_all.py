"""Run compare.py for every gateway, setup, fault and kind of prompt, several at once. Skips results that are already there.

python compare_all.py --bins DIR --out DIR [--faults hang,engine,kill] [--repeats 2] [--parallel 12]

DIR has one virtual environment per gateway: litellm, vllm-router, production-stack, sglang-router.
"""
import argparse
import itertools
import os
import queue
import subprocess
import sys
import threading

PROGRAMS = {"litellm": "litellm", "production-stack": "vllm-router", "sglang-router": "sglang-router",
            "vllm-router": "vllm-router"}
p = argparse.ArgumentParser()
p.add_argument("--bins", required=True)
p.add_argument("--out", required=True)
p.add_argument("--faults", default="hang,engine,kill")
p.add_argument("--repeats", type=int, default=2)
p.add_argument("--parallel", type=int, default=12)
a = p.parse_args()
os.makedirs(a.out, exist_ok=True)
cases = queue.Queue()
for case in itertools.product(range(1, a.repeats + 1), a.faults.split(","), (0, 400), ("default", "tuned"), PROGRAMS):
    cases.put(case)
failed = []


def work(slot):
    while True:
        try:
            repeat, fault, words, setup, gateway = cases.get_nowait()
        except queue.Empty:
            return
        name = f"{gateway}-{setup}-{fault}-{'shared' if words else 'unique'}-{repeat}"
        path = os.path.join(a.out, name)
        if os.path.exists(f"{path}.jsonl"):
            continue
        program = os.path.join(a.bins, gateway, "bin", PROGRAMS[gateway])
        r = subprocess.run([sys.executable, "compare.py", "--gateway", gateway, "--bin", program, "--setup", setup, "--fault",
                            fault, "--system-words", str(words), "--slot", str(slot), "--out", f"{path}.part"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            os.replace(f"{path}.part", f"{path}.jsonl")
            print("done", name, flush=True)
        else:
            failed.append(name)
            print("FAILED", name, (r.stdout + r.stderr)[-300:], flush=True)


threads = [threading.Thread(target=work, args=(slot,)) for slot in range(a.parallel)]
for t in threads:
    t.start()
for t in threads:
    t.join()
sys.exit(bool(failed))
