"""Check a fix of `sre vllm` with real vLLM on a GPU: OVERLOAD only if requests wait at up to 5 reads. Uses ../gpu-5080/measure.py.

python results/gpu-5080-fix/measure.py long   --vllm VLLM_BIN --model MODEL_DIR --node NODE_BIN --old OLD.mjs --new NEW.mjs
python results/gpu-5080-fix/measure.py queue  (the same options)
python results/gpu-5080-fix/measure.py large  (the same options, with a larger model)

OLD.mjs is bin/vllm.mjs of sre-copilot-cli 0.3.0, NEW.mjs is cli/bin/vllm.mjs of ai-reliability-copilot at 17c2d1c.
"""
import argparse
import importlib.util
import json
import os
import random
import re
import signal
import subprocess
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("first", f"{os.path.dirname(HERE)}/gpu-5080/measure.py")
first = importlib.util.module_from_spec(spec)
spec.loader.exec_module(first)
lab, provenance, URL = first.lab, first.provenance, first.URL
NAMES = r"num_requests_running|num_requests_waiting|kv_cache_usage_perc|num_preemptions_total"


def server(a, *more, log):
    proc = lab.spawn([a.vllm, "serve", a.model, "--served-model-name", "m", "--host", "127.0.0.1", "--port", "8101", *more],
                     f"logs/gpu-{log}-8101.log")
    first.running.append(proc)
    first.wait_health(proc, limit=900)
    for n in range(5):
        row = first.one(n)
        if row["result"] != "ok":
            raise SystemExit(f"the warm-up failed: {row}")
    print(f"{time.strftime('%T')} server is up: {' '.join(more)}", flush=True)
    return proc


def check(a, tool, state, n, **more):
    began = time.time()
    r = subprocess.run([a.node, a.new if tool == "new" else a.old, URL, "--json"], capture_output=True, text=True)
    out = json.loads(r.stdout)
    row = {"state": state, "tool": tool, "run": n, **more, "called": round(began, 3), "took": round(time.time() - began, 2),
           "exit": r.returncode, "stdout": out, "stderr": r.stderr}
    with open(f"{HERE}/{state}.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    return out[0]["verdict"], out[0]


class Samples:
    """/metrics about every 0.1 s."""

    def __init__(self):
        self.rows, self.on, self.t0 = [], True, time.time()
        self.thread = threading.Thread(target=self.run)
        self.thread.start()

    def run(self):
        while self.on:
            try:
                with urllib.request.urlopen(f"{URL}/metrics", timeout=30) as f:
                    text = f.read().decode()
            except OSError:
                continue
            row = {"t": round(time.time() - self.t0, 2)}
            for name, value in re.findall(rf"^vllm:({NAMES})\{{.*\}} (\S+)$", text, re.M):
                row[name] = float(value)
            self.rows.append(row)
            time.sleep(.1)

    def save(self, state):
        self.on = False
        self.thread.join()
        with open(f"{HERE}/metrics-{state}.jsonl", "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in self.rows)
        w = [r["num_requests_waiting"] for r in self.rows]
        print(f"  samples: {sum(x > 0 for x in w)} of {len(w)} with a waiting request, most {max(w):.0f}, KV cache at most "
              f"{max(r['kv_cache_usage_perc'] for r in self.rows):.2f}, preemptions {self.rows[-1]['num_preemptions_total']:.0f}", flush=True)


def under(a, state, clients, max_tokens, words, checks, tools=("new",), settle=8, timeout=300):
    print(f"{time.strftime('%T')} {state}", flush=True)
    work = first.Load(clients, max_tokens, words, timeout) if clients else None
    time.sleep(settle)
    samples, seen = Samples(), {}
    for n in range(1, checks + 1):
        for tool in (tools if n % 2 else tools[::-1]):
            verdict, out = check(a, tool, state, n)
            seen.setdefault(tool, []).append((verdict, out["checks"]["health_generate"]["seconds"]))
            time.sleep(random.uniform(.2, 1.7))  # so that the checks do not fall into step with the load
    samples.save(state)
    if work:
        work.stop()
        work.save(state)
        os.replace(f"{HERE}/sre/load-{state}.jsonl", f"{HERE}/load/{state}.jsonl")
    for tool, found in seen.items():
        print(f"  {tool}: { {v: sum(x == v for x, _ in found) for v, _ in found} }, slowest /health_generate {max(s for _, s in found)}s", flush=True)
    first.drained(400)


def run_long(a):
    proc = server(a, "--max-model-len", "16384", "--gpu-memory-utilization", "0.6", log="fix-long")
    under(a, "long-1-client", 1, 20, 16200, 5, ("old", "new"))
    for clients in (2, 3, 4, 6, 8):
        under(a, f"long-{clients}-clients", clients, 20, 16200, 30, ("old", "new"))
    first.stop(proc)


def run_queue(a):
    proc = server(a, "--max-model-len", "2048", "--gpu-memory-utilization", "0.3", log="fix-queue")
    under(a, "queue-400-clients", 400, 400, 0, 10, ("old", "new"), settle=15)
    first.stop(proc)
    proc = server(a, "--max-model-len", "2048", "--gpu-memory-utilization", "0.3", "--max-num-seqs", "4", log="fix-small-queue")
    under(a, "queue-6-clients-4-slots", 6, 200, 0, 10, ("old", "new"))
    first.stop(proc)


def run_large(a):
    options = ("--max-model-len", "16384", "--gpu-memory-utilization", "0.8")
    proc = server(a, *options, log="fix-large")
    under(a, "large-idle", 0, 0, 0, 10, settle=1)
    under(a, "large-4-at-once", 4, 200, 0, 10)
    under(a, "large-2-prompts-16k", 2, 20, 16200, 10)
    under(a, "large-4-prompts-8k", 4, 20, 8000, 10)
    for state, clients in (("large-frozen-idle", 0), ("large-frozen-load", 4)):
        print(f"{time.strftime('%T')} {state}", flush=True)
        for n in range(1, 11):
            work = first.Load(clients, 200, 0, 300) if clients else None
            time.sleep(6 if clients else 0)
            first.freeze(proc, signal.SIGSTOP)
            time.sleep(1)
            verdict, out = check(a, "new", state, n)
            first.freeze(proc, signal.SIGCONT)
            if work:
                work.stop()
            after = first.one()
            print(f"  {n}: {verdict}, a request afterwards: {after['result']} {after['ttft']}", flush=True)
            first.drained()
        print("  afterwards:", check(a, "new", f"{state}-afterwards", 1)[0], flush=True)
    first.stop(proc)
    # One step may now read a whole prompt. That is the slowest step this server can make.
    proc = server(a, *options, "--max-num-batched-tokens", "16384", log="fix-large-steps")
    under(a, "large-big-steps-2-prompts-16k", 2, 20, 16200, 10)
    first.stop(proc)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("long", "queue", "large"))
    for name in ("vllm", "model", "node", "old", "new"):
        p.add_argument(f"--{name}", required=True)
    a = p.parse_args()
    os.makedirs("logs", exist_ok=True)
    os.makedirs(f"{HERE}/sre", exist_ok=True)  # Load.save of the first script writes there
    os.makedirs(f"{HERE}/load", exist_ok=True)
    first.HERE = HERE
    print(f"{time.strftime('%T')} {a.what}, free GPU memory {first.free_gpu()} MiB, lab {provenance.lab_commit()}", flush=True)
    try:
        {"long": run_long, "queue": run_queue, "large": run_large}[a.what](a)
    finally:
        for proc in list(first.running):
            lab.signal_group(proc, signal.SIGCONT)
            lab.signal_group(proc, signal.SIGKILL)
    print(f"{time.strftime('%T')} done", flush=True)


if __name__ == "__main__":
    main()
