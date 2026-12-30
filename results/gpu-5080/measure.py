"""The measurements of this folder: `sre vllm`, Envoy, and the first answer after a start. Real vLLM on a GPU, Linux only.

python results/gpu-5080/measure.py sre    --vllm VLLM_BIN --model MODEL_DIR --npx NPX_BIN
python results/gpu-5080/measure.py why    --vllm VLLM_BIN --model MODEL_DIR --npx NPX_BIN
python results/gpu-5080/measure.py envoy  --vllm VLLM_BIN --model MODEL_DIR --envoy ENVOY_BIN
python results/gpu-5080/measure.py start  --vllm VLLM_BIN --model MODEL_DIR

Writes next to this file. The logs of vLLM and Envoy go to logs/, which is not in git.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import lab  # noqa: E402
import load  # noqa: E402
import provenance  # noqa: E402

URL = "http://127.0.0.1:8101"
running = []


def free_gpu():
    return int(provenance.output("nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits").split()[0])


def server(a, port=8101, length=2048, memory="0.3", log="vllm"):
    """Start vLLM like compare.py does. Does not wait for it."""
    proc = lab.spawn([a.vllm, "serve", a.model, "--served-model-name", "m", "--host", "127.0.0.1", "--port", str(port),
                      "--max-model-len", str(length), "--gpu-memory-utilization", memory], f"logs/gpu-{log}-{port}.log")
    running.append(proc)
    return proc


def stop(proc):
    lab.signal_group(proc, signal.SIGCONT)
    lab.signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(30)
    except subprocess.TimeoutExpired:
        pass
    lab.signal_group(proc, signal.SIGKILL)
    proc.wait()
    if proc in running:
        running.remove(proc)
    time.sleep(3)


def wait_health(proc, port=8101, limit=400):
    """Return the moment /health said 200 for the first time. Asks every 20 ms."""
    end = time.time() + limit
    while time.time() < end:
        if lab.healthy(f"http://127.0.0.1:{port}/health"):
            return time.time()
        if proc.poll() is not None:
            sys.exit("vLLM ended before it was ready, see logs/")
        time.sleep(.02)
    sys.exit("vLLM was not ready in time")


def one(n=0, port=8101, max_tokens=20, timeout=120, words=0):
    return load.one(f"http://127.0.0.1:{port}", "none", "m", max_tokens, timeout, time.time(), n, words)


def gauges():
    with urllib.request.urlopen(f"{URL}/metrics", timeout=10) as f:
        text = f.read().decode()
    return {k: sum(float(v) for v in re.findall(rf"^vllm:{k}\{{.*\}} (\S+)$", text, re.M))
            for k in ("num_requests_running", "num_requests_waiting")}


def drained(limit=180):
    end = time.time() + limit
    while time.time() < end:
        if not any(gauges().values()):
            return
        time.sleep(1)
    sys.exit("requests are still running")


class Load:
    """So many clients at once, each sends its next request when the last one is answered."""

    def __init__(self, clients, max_tokens, words=0, timeout=120):
        self.rows, self.on, self.n, self.lock = [], True, 0, threading.Lock()
        self.started = time.time()
        self.settings = {"clients": clients, "max_tokens": max_tokens, "prompt_words": words, "timeout": timeout}

        def client():
            while self.on:
                with self.lock:
                    self.n += 1
                    n = self.n
                row = load.one(URL, "none", "m", max_tokens, timeout, self.started, n, words)
                with self.lock:
                    self.rows.append(row)
        self.threads = [threading.Thread(target=client, daemon=True) for _ in range(clients)]
        for t in self.threads:
            t.start()

    def stop(self):
        self.on = False
        for t in self.threads:
            t.join()

    def save(self, name):
        with open(f"{HERE}/sre/load-{name}.jsonl", "w") as f:
            f.write(json.dumps({"started": self.started, **self.settings}) + "\n")
            f.writelines(json.dumps(r) + "\n" for r in sorted(self.rows, key=lambda r: r["n"]))
        ok = [r for r in self.rows if r["result"] == "ok"]
        errors = {r.get("error", "") for r in self.rows if r["result"] != "ok"}
        print(f"  load {name}: {len(self.rows)} requests, {len(ok)} ok, slowest first token {max((r['ttft'] for r in ok), default=None)}, "
              f"longest gap {max((r['max_gap'] for r in ok), default=None)}, errors {list(errors)[:2]}", flush=True)


def sre(a):
    """The exact command, its whole output and exit code."""
    began = time.time()
    r = subprocess.run([a.npx, "--yes", "sre-copilot-cli@0.3.0", "vllm", URL, "--json"], capture_output=True, text=True, cwd=a.npx_cwd)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = r.stdout
    return {"called": round(began, 3), "took": round(time.time() - began, 2), "exit": r.returncode, "stdout": out, "stderr": r.stderr}


def keep(state, n, row, **more):
    with open(f"{HERE}/sre/{state}.jsonl", "a") as f:
        f.write(json.dumps({"state": state, "run": n, **more, **row}) + "\n")
    o = row["stdout"][0] if isinstance(row["stdout"], list) else {}
    m = o.get("metrics", {})
    print(f"  {state} {n}: exit {row['exit']} {o.get('verdict')} | {json.dumps(o.get('checks'))} | {m.get('seconds_between')}s "
          f"{ {k: ((m.get('before') or {}).get(k), (m.get('after') or {}).get(k)) for k in ('running', 'waiting', 'tokens', 'kv_cache')} } "
          f"{ {k: v for k, v in more.items()} } {row['stderr'][:200]}", flush=True)


def freeze(proc, sig):
    for pid in lab.engine_of(proc):
        os.kill(pid, sig)


def run_sre(a):
    os.makedirs(f"{HERE}/sre", exist_ok=True)
    sre(a)  # so that the package is in the cache of npx. Nothing listens yet
    print("a: just started", flush=True)
    for n in range(1, a.runs + 1):
        proc = server(a, log="sre")
        ready = wait_health(proc)
        row = sre(a)
        after = one()  # does it really answer?
        keep("a-just-started", n, row, called_after_health=round(row["called"] - ready, 3),
             request_afterwards={k: after[k] for k in ("result", "ttft")})
        if n < a.runs:
            stop(proc)
    for n in range(5):
        one(n)

    print("b: idle", flush=True)
    drained()
    for n in range(1, a.runs + 1):
        keep("b-idle", n, sre(a))

    def under(state, clients, max_tokens, words=0, settle=8, timeout=120):
        print(f"{state}: {clients} clients, {words} words, {max_tokens} tokens", flush=True)
        work = Load(clients, max_tokens, words, timeout)
        time.sleep(settle)
        for n in range(1, a.runs + 1):
            keep(state, n, sre(a))
            time.sleep(2)
        work.stop()
        work.save(state)
        drained()

    under("c-normal-load", 4, 200)
    under("d-long-prompts", 8, 20, words=1950)
    under("e-queue", 400, 400, settle=15, timeout=300)

    print("f: engine frozen, idle", flush=True)
    for n in range(1, a.runs + 1):
        freeze(proc, signal.SIGSTOP)
        time.sleep(1)
        row = sre(a)
        freeze(proc, signal.SIGCONT)
        after = one()
        keep("f-frozen-idle", n, row, request_after_unfreeze={k: after[k] for k in ("result", "ttft")})
        drained()
    keep("f-frozen-idle-afterwards", 1, sre(a))
    print("f: engine frozen, under load", flush=True)
    for n in range(1, a.runs + 1):
        work = Load(4, 200)
        time.sleep(6)
        freeze(proc, signal.SIGSTOP)
        time.sleep(1)
        row = sre(a)
        freeze(proc, signal.SIGCONT)
        time.sleep(3)
        keep("f-frozen-load", n, row)
        work.stop()
        work.save(f"f-frozen-load-{n}")
        drained()
    keep("f-frozen-load-afterwards", 1, sre(a))
    stop(proc)

    # 2048 tokens are little work for a GPU, so also with a much longer context.
    proc = server(a, length=16384, memory="0.6", log="sre-long")
    wait_health(proc)
    for n in range(5):
        one(n)
    under("d-long-prompts-16k", 3, 20, words=16200)
    stop(proc)


def run_why(a):
    """Why `sre vllm` said OVERLOAD with 3 long requests: the raw values, every 0.1 s, while it runs."""
    proc = server(a, length=16384, memory="0.6", log="why")
    wait_health(proc)
    for n in range(5):
        one(n)
    names = r"num_requests_running|num_requests_waiting|num_requests_waiting_by_reason|kv_cache_usage_perc|num_preemptions_total"
    for clients in (1, 2, 3, 4):
        state, samples, on = f"why-16k-{clients}-clients", [], [True]
        work = Load(clients, 20, 16200)

        def sample():
            while on[0]:
                with urllib.request.urlopen(f"{URL}/metrics", timeout=10) as f:
                    text = f.read().decode()
                row = {"t": round(time.time() - work.started, 2)}
                for name, labels, value in re.findall(rf"^vllm:({names})\{{(.*)\}} (\S+)$", text, re.M):
                    reason = re.search(r'reason="(\w+)"', labels)
                    row[name + (f":{reason[1]}" if reason else "")] = float(value)
                samples.append(row)
                time.sleep(.1)
        time.sleep(5)
        sampler = threading.Thread(target=sample)
        sampler.start()
        for n in range(1, 2 * a.runs + 1):
            keep(state, n, sre(a))
            time.sleep(1.3)
        on[0] = False
        sampler.join()
        work.stop()
        work.save(state)
        with open(f"{HERE}/sre/metrics-{state}.jsonl", "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in samples)
        waiting = [r["num_requests_waiting"] for r in samples]
        print(f"  waiting > 0 in {sum(w > 0 for w in waiting)} of {len(waiting)} samples; keys {sorted(samples[-1])}", flush=True)
        drained()
    stop(proc)


def run_start(a):
    out = f"{HERE}/start.jsonl"
    for n in range(1, a.runs + 1):
        began = time.time()
        proc = server(a, log="start")
        ready = wait_health(proc)
        first = one(timeout=300)
        later = [one(i)["ttft"] for i in range(1, 6)]
        row = {"run": n, "process_start_to_health": round(ready - began, 2), "sent_after_health": round(first["at"] - ready, 3),
               "first": first, "ttft_of_the_next_5": later}
        with open(out, "a") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
        stop(proc)


_plain_one = load.one


def _one_with_time(*args, **kw):
    """load.one, and the clock time when the request was sent."""
    at = time.time()
    row = _plain_one(*args, **kw)
    return {**row, "at": round(at, 3)}


def run_envoy(a):
    provenance_text = provenance.output(a.envoy, "--version")
    version = re.search(r"\d+\.\d+\.\d+", provenance_text)[0]
    procs = []
    for port in (8101, 8102):  # one after the other, so that the second one sees the memory that is left
        procs.append(server(a, port, log="envoy"))
        wait_health(procs[-1], port)
        rows = [one(n, port) for n in range(10)]
        print(port, "warm-up", [(r["result"], r["ttft"], r["tokens"]) for r in rows], flush=True)
        if any(r["result"] != "ok" for r in rows):
            sys.exit("the warm-up failed")
        body = json.dumps({"model": "m", "max_tokens": 30, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
                           "messages": [{"role": "user", "content": "What is the capital of France?"}]}).encode()
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", body,
                                                           {"Content-Type": "application/json"}), timeout=60) as f:
            print(port, "says", json.load(f)["choices"][0]["message"]["content"], flush=True)
    reuse = "logs/envoy-reuse.yaml"
    with open("gateways/envoy-tuned.yaml") as f, open(reuse, "w") as g:
        g.writelines(line for line in f if "reuse_connection: false" not in line)
    pids = " ".join(map(str, lab.engine_of(procs[0])))
    for n in range(1, a.runs + 1):
        for setup in (("tuned", "reuse") if n % 2 else ("reuse", "tuned")):
            out = f"{HERE}/envoy/{setup}-{n}"
            os.makedirs(out, exist_ok=True)
            log, events = f"logs/gpu-envoy-{setup}-{n}.log", "logs/envoy-health.jsonl"
            for old in (log, events):
                if os.path.exists(old):
                    os.remove(old)
            gateway = lab.spawn([a.envoy, "-c", reuse if setup == "reuse" else "gateways/envoy-tuned.yaml",
                                 "--component-log-level", "hc:debug"], log)
            running.append(gateway)
            r = subprocess.run([sys.executable, "fault.py", "--gateway", "http://127.0.0.1:4000", "--rate", "2", "--fault-seconds",
                                "120", "--break", f"kill -STOP {pids}", "--fix", f"kill -CONT {pids}", "--label",
                                f"Envoy {version}, {setup}, vLLM 0.36.0", "--out", out], capture_output=True, text=True)
            stop(gateway)
            print(f"== {setup} {n} rc {r.returncode}\n{r.stdout[-900:]}{r.stderr[-500:]}", flush=True)
            if r.returncode:
                sys.exit("fault.py failed")
            os.replace(f"{out}/own.jsonl", f"{out}/engine.jsonl")
            os.replace(events, f"{out}/health.jsonl")
            with open(log) as f, open(f"{out}/checks.log", "w") as g:
                g.writelines(line for line in f if '"ConnectionId"' in line)
            time.sleep(10)
            for port in (8101, 8102):
                row = one(port=port)
                if row["result"] != "ok":
                    sys.exit(f"{port} did not recover: {row}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("sre", "why", "envoy", "start"))
    p.add_argument("--vllm", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--npx")
    p.add_argument("--npx-cwd", default="/", help="a folder without node_modules")
    p.add_argument("--envoy")
    p.add_argument("--runs", type=int, default=5)
    a = p.parse_args()
    os.makedirs("logs", exist_ok=True)
    print(f"{time.strftime('%T')} {a.what}, free GPU memory {free_gpu()} MiB, lab {provenance.lab_commit()}", flush=True)
    if a.what == "start":
        load.one = _one_with_time
    try:
        {"sre": run_sre, "why": run_why, "envoy": run_envoy, "start": run_start}[a.what](a)
    finally:
        for proc in list(running):
            lab.signal_group(proc, signal.SIGCONT)
            lab.signal_group(proc, signal.SIGKILL)
    print(f"{time.strftime('%T')} done", flush=True)


if __name__ == "__main__":
    main()
