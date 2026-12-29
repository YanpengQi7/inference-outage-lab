"""Run two vLLM replicas behind LiteLLM, break one under load, and record what clients saw.

python lab.py --vllm VLLM_BIN --litellm LITELLM_BIN --model MODEL_DIR --fault kill|hang|engine --out results/kill.jsonl
"""
import argparse
import os
import signal
import subprocess
import sys
import time
import urllib.request

import provenance

PORTS = (8101, 8102)
GATEWAY = 4100
MAX_MODEL_LEN = "2048"
MEMORY = "0.3"  # vLLM --gpu-memory-utilization


def healthy(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def wait_for(url, proc, limit=180):
    end = time.time() + limit
    while time.time() < end:
        if healthy(url):
            return
        if proc.poll() is not None:
            sys.exit(f"process exited before {url} was ready")
        time.sleep(0.5)
    sys.exit(f"{url} was not ready after {limit}s")


def spawn(cmd, log, env=None):
    return subprocess.Popen(cmd, stdout=open(log, "a"), stderr=subprocess.STDOUT, start_new_session=True,
                            env={**os.environ, **(env or {})})


def signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):  # macOS gives PermissionError for a group that has already exited
        pass


def engine_of(proc):
    """The process that runs the model. The API server is another process, and it keeps answering."""
    rows = subprocess.run(["ps", "-axo", "pid=,pgid=,command="], capture_output=True, text=True).stdout.splitlines()
    found = [int(r.split()[0]) for r in rows if int(r.split()[1]) == proc.pid and "EngineCore" in r]
    return found or sys.exit("found no engine process to freeze")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--vllm", required=True)
    p.add_argument("--litellm", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--fault", choices=("none", "kill", "hang", "engine"), required=True,
                   help="kill: end the replica. hang: freeze all of it. engine: freeze only its engine process")
    p.add_argument("--gateway-config", default="gateway.yaml")
    p.add_argument("--rate", type=float, default=4)
    p.add_argument("--max-tokens", type=int, default=100)
    p.add_argument("--slots", type=int, help="most requests one replica runs at once (vLLM --max-num-seqs)")
    p.add_argument("--limit", type=int, help="refuse new requests with a 503 above this many running or waiting on one replica "
                                             "(vLLM --max-num-queued-reqs)")
    p.add_argument("--fault-at", type=float, default=12)
    p.add_argument("--fault-end", type=float, default=32)
    p.add_argument("--seconds", type=float, default=45)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    os.makedirs("logs", exist_ok=True)

    def replica(port):
        return spawn([a.vllm, "serve", a.model, "--served-model-name", "m", "--host", "127.0.0.1", "--port", str(port),
                      "--max-model-len", MAX_MODEL_LEN, "--gpu-memory-utilization", MEMORY,
                      *(["--max-num-seqs", str(a.slots)] if a.slots else []),
                      *(["--max-num-queued-reqs", str(a.limit)] if a.limit else [])], f"logs/vllm-{port}.log")

    procs = {port: replica(port) for port in PORTS}
    procs["gateway"] = spawn([a.litellm, "--config", a.gateway_config, "--host", "127.0.0.1", "--port", str(GATEWAY)],
                             "logs/gateway.log", {"LITELLM_LOCAL_MODEL_COST_MAP": "True", "LITELLM_TELEMETRY": "False"})
    try:
        for port in PORTS:
            wait_for(f"http://127.0.0.1:{port}/health", procs[port])
        wait_for(f"http://127.0.0.1:{GATEWAY}/health/liveliness", procs["gateway"])
        load = [sys.executable, "load.py", "--key", "sk-local-test", "--max-tokens", str(a.max_tokens)]
        for port in PORTS:  # warm up both replicas
            subprocess.run([*load, "--url", f"http://127.0.0.1:{port}", "--rate", "2", "--seconds", "2",
                            "--out", os.devnull], check=True)
        run = subprocess.Popen([*load, "--url", f"http://127.0.0.1:{GATEWAY}", "--rate", str(a.rate),
                                "--seconds", str(a.seconds), "--out", a.out])
        t0 = time.time()
        time.sleep(a.fault_at)
        victim = PORTS[0]
        began = ended = ready = None
        if a.fault != "none":
            began = time.time()
        if a.fault == "kill":
            signal_group(procs[victim], signal.SIGKILL)
        elif a.fault == "hang":
            signal_group(procs[victim], signal.SIGSTOP)
        elif a.fault == "engine":
            engine = engine_of(procs[victim])
            for pid in engine:
                os.kill(pid, signal.SIGSTOP)
            health = healthy(f"http://127.0.0.1:{victim}/health")
        time.sleep(max(0, t0 + a.fault_end - time.time()))
        if a.fault != "none":
            ended = time.time()
        if a.fault == "kill":
            procs[victim] = replica(victim)
            wait_for(f"http://127.0.0.1:{victim}/health", procs[victim])
            ready = time.time()
            print(f"replica answered /health {ready - ended:.1f}s after it was started again")
        elif a.fault == "hang":
            signal_group(procs[victim], signal.SIGCONT)
        elif a.fault == "engine":
            health = health and healthy(f"http://127.0.0.1:{victim}/health")
            print(f"/health of the replica with the frozen engine: {'200 at the start and the end' if health else 'not always 200'}")
            for pid in engine:
                os.kill(pid, signal.SIGCONT)
        run.wait()
        t = provenance.started(a.out)
        provenance.add(
            a.out, fault=a.fault, fault_at=a.fault_at, fault_end=a.fault_end,
            # what really happened, in seconds on the clock that "sent" uses
            **{k: v and round(v - t, 2) for k, v in (("fault_began", began), ("fault_ended", ended), ("replica_ready", ready))},
            replicas=len(PORTS), slots=a.slots, limit=a.limit, max_model_len=MAX_MODEL_LEN, gpu_memory_utilization=MEMORY,
            gateway=provenance.gateway(a.gateway_config), model_name=os.path.basename(os.path.normpath(a.model)),
            versions={**provenance.versions(a.vllm, "vllm", "vllm-metal"), **provenance.versions(a.litellm, "litellm")},
            machine=provenance.machine(), lab_commit=provenance.lab_commit())
    finally:
        for proc in procs.values():
            signal_group(proc, signal.SIGCONT)
            signal_group(proc, signal.SIGTERM)
        time.sleep(3)
        for proc in procs.values():
            signal_group(proc, signal.SIGKILL)
    subprocess.run([sys.executable, "report.py", a.out, "--fault-at", str(a.fault_at), "--fault-end", str(a.fault_end)])


if __name__ == "__main__":
    main()
