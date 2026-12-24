"""Find how many requests per second one replica can finish, alone and while the other replica is also busy.

python capacity.py --vllm VLLM_BIN --model MODEL_DIR --slots 4 --max-tokens 200 --out results/capacity.json
"""
import argparse
import json
import os
import signal
import threading
import time

import provenance
from lab import MAX_MODEL_LEN, MEMORY, PORTS, signal_group, spawn, wait_for
from load import one


def closed_loop(port, workers, seconds, max_tokens, out):
    end = time.time() + seconds
    done = []

    def work(w):
        n = w * 10000
        while time.time() < end:
            row = one(f"http://127.0.0.1:{port}", "none", "m", max_tokens, 60, time.time(), n)
            n += 1
            if row["result"] == "ok" and time.time() <= end:
                done.append(row["seconds"])

    ts = [threading.Thread(target=work, args=(w,)) for w in range(workers)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    out[port] = {"req_per_s": round(len(done) / seconds, 2), "mean_seconds": round(sum(done) / max(1, len(done)), 3)}


p = argparse.ArgumentParser()
p.add_argument("--vllm", required=True)
p.add_argument("--model", required=True)
p.add_argument("--slots", type=int, required=True)
p.add_argument("--max-tokens", type=int, default=200)
p.add_argument("--out", help="also save the result, with versions and settings, in this file")
a = p.parse_args()
os.makedirs("logs", exist_ok=True)
procs = [spawn([a.vllm, "serve", a.model, "--served-model-name", "m", "--host", "127.0.0.1", "--port", str(port),
                "--max-model-len", MAX_MODEL_LEN, "--gpu-memory-utilization", MEMORY, "--max-num-seqs", str(a.slots)],
               f"logs/vllm-{port}.log") for port in PORTS]
try:
    for port, proc in zip(PORTS, procs):
        wait_for(f"http://127.0.0.1:{port}/health", proc)
    for port in PORTS:
        closed_loop(port, a.slots, 3, a.max_tokens, {})
    alone, both = {}, {}
    closed_loop(PORTS[0], a.slots * 2, 10, a.max_tokens, alone)
    ts = [threading.Thread(target=closed_loop, args=(port, a.slots * 2, 10, a.max_tokens, both)) for port in PORTS]
    [t.start() for t in ts]
    [t.join() for t in ts]
    result = {"slots": a.slots, "alone": alone, "both busy": both}
    print(json.dumps(result))
    if a.out:
        with open(a.out, "w") as f:
            json.dump({**result, "max_tokens": a.max_tokens, "max_model_len": MAX_MODEL_LEN, "gpu_memory_utilization": MEMORY,
                       "model_name": os.path.basename(os.path.normpath(a.model)),
                       "versions": provenance.versions(a.vllm, "vllm", "vllm-metal"),
                       "machine": provenance.machine(), "lab_commit": provenance.lab_commit()}, f)
            f.write("\n")
finally:
    for proc in procs:
        signal_group(proc, signal.SIGTERM)
    time.sleep(2)
    for proc in procs:
        signal_group(proc, signal.SIGKILL)
