"""Run one vLLM server under load, optionally break something, and save /metrics every 5 seconds.

Faults: engine or process (frozen), crash (engine killed), cut (requests stop arriving), extra (a second, heavier load).

python record.py --vllm VLLM_BIN --model MODEL_DIR --fault engine --out recorded/stuck.jsonl
Uses only the standard library.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import provenance  # noqa: E402

KEEP = ("vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:generation_tokens_total",
        "vllm:prompt_tokens_total", "vllm:request_success_total", "vllm:time_to_first_token_seconds",
        "vllm:e2e_request_latency_seconds_count", "vllm:kv_cache_usage_perc", "vllm:num_preemptions_total", "vllm:engine_sleep_state", "http_requests_total",
        "http_request_duration_seconds_count")


def get(url, timeout=4):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""
    except OSError:
        return 0, ""


def parse(text):
    out = {}
    for line in text.splitlines():
        if line.startswith(KEEP) and not line.startswith("vllm:num_requests_waiting_by"):
            name, value = line.rsplit(" ", 1)
            out[name] = float(value)
    return out


def processes(group):
    rows = subprocess.run(["ps", "-axo", "pid=,pgid=,command="], capture_output=True, text=True).stdout.splitlines()
    return [(int(r.split()[0]), r) for r in rows if int(r.split()[1]) == group]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--vllm", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--port", type=int, default=8201)
    p.add_argument("--fault", choices=("none", "engine", "process", "crash", "cut", "extra"), required=True)
    p.add_argument("--rate", type=float, default=2)
    p.add_argument("--max-tokens", type=int, default=50)
    p.add_argument("--slots", type=int, default=8)
    p.add_argument("--fault-at", type=float, default=60)
    p.add_argument("--fault-end", type=float, default=180)
    p.add_argument("--seconds", type=float, default=240)
    p.add_argument("--memory", default="0.2", help="vLLM --gpu-memory-utilization")
    p.add_argument("--max-model-len", default="2048")
    p.add_argument("--kv-bytes", help="vLLM --kv-cache-memory-bytes")
    p.add_argument("--extra", default="", help="load.py options of the second load, for --fault extra")
    p.add_argument("--every", type=float, default=5)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    base = f"http://127.0.0.1:{a.port}"
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    about = {"versions": provenance.versions(a.vllm, "vllm", "vllm-metal"), "machine": provenance.machine(),
             "lab_commit": provenance.lab_commit()}
    server = subprocess.Popen([a.vllm, "serve", a.model, "--served-model-name", "m", "--host", "127.0.0.1", "--port",
                               str(a.port), "--max-model-len", a.max_model_len, "--gpu-memory-utilization", a.memory,
                               "--max-num-seqs", str(a.slots),
                               *(["--kv-cache-memory-bytes", a.kv_bytes] if a.kv_bytes else [])],
                              stdout=open(a.out + ".log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    frozen = []
    try:
        end = time.time() + 180
        while get(base + "/health")[0] != 200:
            if server.poll() is not None or time.time() > end:
                sys.exit("the server did not start, see " + a.out + ".log")
            time.sleep(0.5)
        load = [sys.executable, HERE + "/../load.py", "--url", base, "--max-tokens", str(a.max_tokens)]
        subprocess.run([*load, "--rate", "2", "--seconds", "2", "--out", os.devnull], check=True)
        started = time.time()
        client = subprocess.Popen([*load, "--rate", str(a.rate), "--seconds",
                                   str(a.fault_at if a.fault == "cut" else a.seconds), "--out", a.out + ".clients"])
        extra = None
        probe = {"success": 1}

        def keep_probing():  # what a blackbox exporter would do, every 15 seconds
            while True:
                probe["success"] = int(get(base + "/health_generate?timeout_s=5", 8)[0] == 200)
                time.sleep(15)

        threading.Thread(target=keep_probing, daemon=True).start()
        with open(a.out, "w") as f:
            f.write(json.dumps({**{k: getattr(a, k) for k in ("fault", "rate", "max_tokens", "slots", "fault_at", "fault_end",
                                                               "seconds", "every", "max_model_len", "kv_bytes", "extra", "memory")},
                                "model_name": os.path.basename(os.path.normpath(a.model)), **about}) + "\n")
            for n in range(int(a.seconds / a.every) + 1):
                time.sleep(max(0, started + n * a.every - time.time()))
                t = time.time() - started
                if a.fault == "extra" and not extra and t >= a.fault_at:
                    extra = subprocess.Popen([*load, "--seconds", str(a.fault_end - a.fault_at), "--out", a.out + ".extra",
                                              *a.extra.split()])
                if a.fault in ("engine", "process", "crash") and not frozen and a.fault_at <= t < a.fault_end:
                    frozen = [pid for pid, row in processes(server.pid) if a.fault == "process" or "EngineCore" in row]
                    if not frozen:
                        sys.exit("found no process to freeze")
                    for pid in frozen:
                        os.kill(pid, signal.SIGKILL if a.fault == "crash" else signal.SIGSTOP)
                if frozen and a.fault != "crash" and t >= a.fault_end:
                    for pid in frozen:
                        os.kill(pid, signal.SIGCONT)
                    frozen = []
                status, text = get(base + "/metrics", 3)
                f.write(json.dumps({"t": n * a.every, "up": int(status == 200), "health": get(base + "/health", 1)[0],
                                    "probe": probe["success"],
                                    "metrics": parse(text)}) + "\n")
                f.flush()
        client.wait()
        if extra:
            extra.wait()
    finally:
        for sig in (signal.SIGCONT, signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(server.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            time.sleep(0 if sig == signal.SIGCONT else 3)


if __name__ == "__main__":
    main()
