"""Freeze one of two vLLM pods and record what Kubernetes and the clients see.

python run.py --kubectl kubectl --probes docs --fault engine --out ../results/k8s-docs-engine-1.jsonl
Uses only the standard library. Each run gets its own namespace and deletes it at the end.
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import provenance  # noqa: E402


def probe(path, period, timeout=1, failures=3):
    return {"httpGet": {"path": path, "port": 8000}, "periodSeconds": period, "timeoutSeconds": timeout,
            "failureThreshold": failures}


# (readiness, liveness)
PROBES = {
    # The deployment examples in the vLLM Kubernetes guide.
    "docs": (probe("/health", 5), probe("/health", 10)),
    # The "Generation readiness probe" section of the same guide.
    "docs-generate": (probe("/health_generate?timeout_s=20", 10, 30), probe("/health", 10)),
    # The same check with short limits.
    "fast": (probe("/health_generate?timeout_s=2", 3, 3, 2), probe("/health", 10)),
    # The same again, and restart a pod that stays stuck.
    "fast-restart": (probe("/health_generate?timeout_s=2", 3, 3, 2), probe("/health_generate?timeout_s=5", 10, 6, 3)),
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--kubectl", default="kubectl")
    p.add_argument("--probes", choices=PROBES, required=True)
    p.add_argument("--fault", choices=("none", "engine", "process"), required=True,
                   help="engine: freeze only the vLLM engine process. process: freeze every process in the pod")
    p.add_argument("--rate", type=float, default=2)
    p.add_argument("--max-tokens", type=int, default=20)
    p.add_argument("--fault-at", type=float, default=10)
    p.add_argument("--seconds", type=float, default=140)
    p.add_argument("--namespace")
    p.add_argument("--model-name", help="which model is in /models/model, only written into the result")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    ns = a.namespace or f"lab-{a.probes}-{a.fault}-{os.getpid()}"
    base = shlex.split(a.kubectl)

    def k(*args, stdin=None, check=True):
        r = subprocess.run([*base, "-n", ns, *args], input=stdin, capture_output=True, text=True)
        if check and r.returncode:
            sys.exit(f"kubectl {' '.join(args)}: {r.stderr.strip()}")
        return r.stdout

    def state():
        items = json.loads(k("get", "pods,endpointslices", "-o", "json"))["items"]
        routed = {e["targetRef"]["name"] for i in items if i["kind"] == "EndpointSlice"
                  for e in i.get("endpoints") or [] if e["conditions"].get("ready") and e.get("targetRef")}
        return {i["metadata"]["name"]: {"routed": i["metadata"]["name"] in routed,
                                        "restarts": sum(c["restartCount"] for c in i["status"].get("containerStatuses", []))}
                for i in items if i["kind"] == "Pod" and i["metadata"]["name"] != "client"}

    k("create", "namespace", ns)
    try:
        readiness, liveness = PROBES[a.probes]
        manifest = open(f"{HERE}/replicas.yaml").read()
        manifest = manifest.replace("READINESS", json.dumps(readiness)).replace("LIVENESS", json.dumps(liveness))
        k("apply", "-f", "-", stdin=manifest)
        k("rollout", "status", "deployment/vllm", "--timeout=300s")
        k("wait", "--for=condition=Ready", "pod/client", "--timeout=60s")
        k("exec", "-i", "client", "--", "sh", "-c", "cat > /tmp/load.py", stdin=open(f"{HERE}/../load.py").read())
        load = ["python3", "/tmp/load.py", "--url", "http://model:8000", "--max-tokens", str(a.max_tokens)]
        k("exec", "client", "--", *load, "--rate", "2", "--seconds", "5", "--out", "/dev/null")  # warm up
        victim = sorted(state())[0]
        about = describe(k, victim)

        result = {}
        client = threading.Thread(target=lambda: result.update(out=k(
            "exec", "client", "--", "sh", "-c", shlex.join([*load, "--rate", str(a.rate), "--seconds", str(a.seconds),
                                                            "--out", "/tmp/out"]) + " && cat /tmp/out")))
        started = time.time()
        client.start()
        events, last, frozen_at = [], None, None
        while client.is_alive():
            if frozen_at is None and a.fault != "none" and time.time() - started >= a.fault_at:
                match = "EngineCore" if a.fault == "engine" else "vllm|VLLM|python"
                # /proc, because the image may not have ps or pkill
                script = (f"for d in /proc/[0-9]*; do if tr '\\0' ' ' < $d/cmdline 2>/dev/null | grep -qE '{match}' "
                          "&& [ ${d#/proc/} != $$ ]; then echo ${d#/proc/}; fi; done")
                pids = k("exec", victim, "--", "sh", "-c", script).split()
                if not pids:
                    sys.exit("found no process to freeze")
                k("exec", victim, "--", "sh", "-c", f"kill -STOP {' '.join(pids)}")
                frozen_at = time.time()
                events.append({"t": 0.0, "event": f"froze {len(pids)} process(es)"})
            now = state()
            for name, s in now.items():
                before = (last or {}).get(name)
                if last is not None and s != before:
                    events.append({"t": round(time.time() - (frozen_at or started), 1),
                                   "pod": "frozen" if name == victim else "other", **s})
            last = now
            time.sleep(0.3)
        rows = result["out"].splitlines()
        header = {**json.loads(rows[0]), "probes": a.probes, "fault": a.fault, "fault_at": a.fault_at,
                  "readiness": readiness, "liveness": liveness, "model_name": a.model_name, **about, "events": events,
                  # seconds on the client's clock, which starts within about a second of ours
                  "frozen_at": None if frozen_at is None else round(frozen_at - started, 1)}
        with open(a.out, "w") as f:
            f.write("\n".join([json.dumps(header), *rows[1:]]) + "\n")
        report(header, [json.loads(r) for r in rows[1:]])
    finally:
        k("delete", "pods", "--all", "--grace-period=1", check=False)  # a frozen pod ignores a polite stop
        k("delete", "namespace", ns, "--wait=false", check=False)


def describe(k, pod):
    """What the pods run, asked from the cluster."""
    p = json.loads(k("get", "pod", pod, "-o", "json"))
    c = p["spec"]["containers"][0]
    status = (p["status"].get("containerStatuses") or [{}])[0]
    version = k("exec", pod, "--", "python3", "-c", "from importlib.metadata import version; print(version('vllm'))", check=False)
    server = json.loads(k("version", "-o", "json", check=False) or "{}").get("serverVersion", {})
    return {"vllm_command": c.get("command"), "vllm_env": {e["name"]: e.get("value") for e in c.get("env", [])},
            "image": c["image"], "image_id": status.get("imageID"),
            "versions": {"vllm": version.strip() or None, "kubernetes": server.get("gitVersion")},
            "lab_commit": provenance.lab_commit()}


def report(h, rows):
    print(f"== probes {h['probes']}, fault {h['fault']}, {h['rate']}/s")
    for e in h["events"]:
        print("  ", json.dumps(e))
    after = [r for r in rows if h["frozen_at"] is not None and r["sent"] >= h["frozen_at"]]
    for name, rs in (("all", rows), ("sent after the fault", after)):
        bad = [r for r in rs if r["result"] != "ok"]
        if rs:
            print(f"   {name}: {len(rs)} requests, {len(bad)} failed or cut, "
                  f"last bad one sent {bad[-1]['sent'] - (h['frozen_at'] or 0):.0f}s after the fault" if bad
                  else f"   {name}: {len(rs)} requests, 0 failed or cut")


if __name__ == "__main__":
    main()
