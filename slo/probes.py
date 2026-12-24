"""Ask one vLLM server four health questions in different states, and record which ones notice a problem.

python probes.py --vllm VLLM_BIN --model MODEL_DIR --out recorded/probes.jsonl
Uses only the standard library. Every check has a 5 second limit, like a Kubernetes probe with timeoutSeconds: 5.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

from record import HERE, processes, provenance

LIMIT = 5
ONE_TOKEN = json.dumps({"model": "m", "prompt": "Hi", "max_tokens": 1}).encode()
CHECKS = {  # the real request is last, because it leaves work behind in a stuck engine
    "/health": None,
    "/v1/models": None,
    "/health_generate": None,
    "one token": ONE_TOKEN,
}


def ask(base, check, limit=LIMIT):
    path = {"one token": "/v1/completions", "/health_generate": "/health_generate?timeout_s=3"}.get(check, check)
    started = time.time()
    try:
        r = urllib.request.Request(base + path, CHECKS.get(check), {"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=limit) as answer:
            answer.read()
            status = answer.status
    except urllib.error.HTTPError as e:
        status = e.code
    except OSError:
        status = 0  # no answer in time
    return status, round(time.time() - started, 3)


def wait_until_working(base, seconds=90):
    end = time.time() + seconds
    while ask(base, "one token", 30)[0] != 200:
        if time.time() > end:
            sys.exit("the server did not become ready again")
        time.sleep(0.5)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--vllm", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--port", type=int, default=8211)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    base = f"http://127.0.0.1:{a.port}"
    server = subprocess.Popen([a.vllm, "serve", a.model, "--served-model-name", "m", "--host", "127.0.0.1", "--port",
                               str(a.port), "--max-model-len", "2048", "--gpu-memory-utilization", "0.2",
                               "--max-num-seqs", "4"], stdout=open(a.out + ".log", "w"), stderr=subprocess.STDOUT,
                              start_new_session=True)
    rows, clients = [], []

    def load(rate, tokens):
        clients.append(subprocess.Popen([sys.executable, HERE + "/../load.py", "--url", base, "--rate", str(rate),
                                         "--seconds", "12", "--max-tokens", str(tokens), "--timeout", "20",
                                         "--out", os.devnull]))

    def look(state, repeat):
        for check in CHECKS:
            status, seconds = ask(base, check)
            rows.append({"state": state, "repeat": repeat, "check": check, "status": status, "seconds": seconds})
            print(rows[-1], flush=True)

    def frozen(state, repeat, only_engine):
        pids = [pid for pid, row in processes(server.pid) if not only_engine or "EngineCore" in row]
        if not pids:
            sys.exit("found no process to freeze")
        for pid in pids:
            os.kill(pid, signal.SIGSTOP)
        time.sleep(1)
        look(state, repeat)
        for pid in pids:
            os.kill(pid, signal.SIGCONT)

    try:
        wait_until_working(base, 180)
        for n in range(a.repeats):
            look("healthy, idle", n)
            frozen("engine frozen while idle", n, True)
            wait_until_working(base)
            load(2, 400)
            time.sleep(4)
            look("healthy, busy", n)
            frozen("engine frozen while busy", n, True)
            clients.pop().wait()
            wait_until_working(base)
            frozen("whole server frozen", n, False)
            wait_until_working(base)
            load(60, 200)
            time.sleep(8)
            look("overloaded", n)
            clients.pop().wait()
            wait_until_working(base)
    finally:
        for sig in (signal.SIGCONT, signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(server.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            time.sleep(0 if sig == signal.SIGCONT else 2)
    with open(a.out, "w") as f:  # the first line describes the run. Rows are the lines that have a "state"
        f.write(json.dumps({"repeats": a.repeats, "limit_seconds": LIMIT, "slots": 4,
                            "model_name": os.path.basename(os.path.normpath(a.model)),
                            "versions": provenance.versions(a.vllm, "vllm", "vllm-metal"),
                            "machine": provenance.machine(), "lab_commit": provenance.lab_commit()}) + "\n")
        f.writelines(json.dumps(r) + "\n" for r in rows)


if __name__ == "__main__":
    main()
