"""Put the same fault behind different gateways, with stand-in servers, and record what clients saw.

python compare.py --gateway NAME --bin PATH --setup default|tuned --fault kill|hang|engine --out results/x.jsonl

The gateways, the signals and the load are real. The model servers are standin.py. The replica that gets more
requests is broken for 4 minutes, because some gateways look at a replica only once a minute. Use another --slot to run several at once.
"""
import argparse
import os
import re
import signal
import subprocess
import sys
import time

import lab
import provenance

FAULT_AT, FAULT_END, SECONDS = 20, 260, 290
RUST_CHECKS = ["--health-check-endpoint", "/health_generate", "--health-check-interval-secs", "5",
               "--health-check-timeout-secs", "5"]


def rust(*first):
    return lambda a, urls, port: [a.bin, *first, "--host", "127.0.0.1", "--port", str(port), "--worker-urls", *urls,
                                  "--prometheus-port", str(port + 5), *(RUST_CHECKS if a.setup == "tuned" else [])]


def litellm(a, urls, port):
    """The config files of the lab, with the ports of this slot."""
    text = open("gateway-timeout.yaml" if a.setup == "tuned" else "gateway.yaml").read()
    for old, new in zip(lab.PORTS, urls):
        text = text.replace(f"http://127.0.0.1:{old}", new)
    path = f"logs/compare-{a.slot}.yaml"
    with open(path, "w") as f:
        f.write(text)
    return [a.bin, "--config", path, "--host", "127.0.0.1", "--port", str(port)]


def production_stack(a, urls, port):
    checks = ["--static-backend-health-checks", "--static-model-types", "chat,chat", "--static-backend-health-check-interval",
              "5", "--static-backend-health-check-timeout-seconds", "5", "--max-instance-failover-reroute-attempts", "2"]
    return [a.bin, "--host", "127.0.0.1", "--port", str(port), "--service-discovery", "static", "--static-backends",
            ",".join(urls), "--static-models", "m,m", "--routing-logic", "roundrobin", *(checks if a.setup == "tuned" else [])]


# name: (command, address that says the gateway is up, package)
GATEWAYS = {
    "litellm": (litellm, "/health/liveliness", "litellm"),
    "vllm-router": (rust(), "/health", "vllm-router"),
    "production-stack": (production_stack, "/health", "vllm-router"),
    "sglang-router": (rust("launch"), "/health", "sglang-router"),
}


def requests_seen(log, start, end):
    """How many requests reached a replica. A frozen one cannot write this down."""
    return sum(start <= float(t) < end for t in re.findall(r"^([\d.]+) request$", open(log).read(), re.M))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--gateway", choices=GATEWAYS, required=True)
    p.add_argument("--bin", required=True, help="the program of the gateway")
    p.add_argument("--setup", choices=("default", "tuned"), default="default")
    p.add_argument("--fault", choices=("none", "kill", "hang", "engine"), required=True)
    p.add_argument("--system-words", type=int, default=0, help="the same system prompt, this long, for every request")
    p.add_argument("--rate", type=float, default=4)
    p.add_argument("--slot", type=int, default=0)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    os.makedirs("logs", exist_ok=True)
    base = 8200 + 10 * a.slot
    ports, port = (base + 1, base + 2), base + 3
    urls = [f"http://127.0.0.1:{n}" for n in ports]
    command, up, package = GATEWAYS[a.gateway]
    logs = [f"logs/compare-{n}.log" for n in ports]
    for log in (*logs, f"logs/compare-{port}.log"):
        open(log, "w").close()

    def replica(n):
        return lab.spawn([sys.executable, "standin.py", "serve", "standin", "--port", str(ports[n])], logs[n])

    procs = [replica(0), replica(1)]
    try:
        for url, proc in zip(urls, procs):
            lab.wait_for(f"{url}/health", proc)
        cmd = command(a, urls, port)
        procs.append(lab.spawn(cmd, f"logs/compare-{port}.log",
                               {"LITELLM_LOCAL_MODEL_COST_MAP": "True", "LITELLM_TELEMETRY": "False"}))
        lab.wait_for(f"http://127.0.0.1:{port}{up}", procs[2])
        time.sleep(5)  # some gateways are up before they know their replicas
        run = subprocess.Popen([sys.executable, "load.py", "--key", "sk-local-test", "--max-tokens", "20", "--url",
                                f"http://127.0.0.1:{port}", "--rate", str(a.rate), "--seconds", str(SECONDS),
                                "--system-words", str(a.system_words), "--out", a.out])
        t0 = time.time()
        time.sleep(FAULT_AT)
        # Routing can prefer one replica. Break the one that gets more, so that the fault is in the way.
        victim = max((0, 1), key=lambda n: requests_seen(logs[n], t0, time.time()))
        frozen = lab.engine_of(procs[victim]) if a.fault == "engine" else []
        began = time.time()
        if a.fault == "kill":
            lab.signal_group(procs[victim], signal.SIGKILL)
        elif a.fault == "hang":
            lab.signal_group(procs[victim], signal.SIGSTOP)
        for pid in frozen:
            os.kill(pid, signal.SIGSTOP)
        time.sleep(t0 + FAULT_END - time.time())
        ended = time.time()
        if a.fault == "kill":
            procs[victim] = replica(victim)
        elif a.fault == "hang":
            lab.signal_group(procs[victim], signal.SIGCONT)
        for pid in frozen:
            os.kill(pid, signal.SIGCONT)
        run.wait()
        t = provenance.started(a.out)
        hide = re.compile(r"^/.*/")
        provenance.add(a.out, gateway=a.gateway, setup=a.setup, fault=a.fault, victim=victim,
                       fault_began=round(began - t, 2), fault_ended=round(ended - t, 2), replicas="standin",
                       command=" ".join(hide.sub("", c) for c in cmd), before=[requests_seen(log, t, began) for log in logs],
                       during=[requests_seen(log, began, ended) for log in logs],
                       versions=provenance.versions(a.bin, package), machine=provenance.machine(),
                       lab_commit=provenance.lab_commit())
    finally:
        for proc in procs:
            lab.signal_group(proc, signal.SIGCONT)
            lab.signal_group(proc, signal.SIGKILL)


if __name__ == "__main__":
    main()
