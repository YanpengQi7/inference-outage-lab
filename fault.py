"""Break one of the model servers behind YOUR gateway, and see what its clients get. Uses only the standard library.

Without model servers of your own. This starts two stand-ins (standin.py) on ports 8101 and 8102. Point your gateway at them:

    python fault.py --gateway http://127.0.0.1:4000 --model m

With your own servers, in a test system. Give the commands that break and repair one of them:

    python fault.py --gateway https://gateway.test --model my-model \\
      --break "docker pause vllm-1" --fix "docker unpause vllm-1"

If the gateway wants a key, put it in the variable GATEWAY_KEY. With --max-hit 5 the exit code is 1 if a fault hits more than 5% of
the requests, so this can run in CI. It is 2 if the test itself did not work.
"""
import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time

import lab
import load
import provenance

BEFORE, AFTER = 10, 15  # seconds of load without a fault, before and after it
STANDIN_FAULTS = {
    "kill": "server killed",
    "hang": "whole server frozen",
    "engine": "only the engine frozen",
}


def stop(text):
    print(f"\n{text}", file=sys.stderr)
    sys.exit(2)


class Standins:
    """Two stand-in servers, and the ways to break one of them."""

    def __init__(self, a):
        self.a, self.procs, self.victim, self.frozen = a, [None, None], None, []
        self.logs = [f"logs/fault-{port}.log" for port in a.ports]
        for log in self.logs:
            open(log, "w").close()
        for n in (0, 1):
            self.start(n)

    def start(self, n):
        port = self.a.ports[n]
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                stop(f"Port {port} is in use. Choose two free ports with --ports.")
        self.procs[n] = lab.spawn([sys.executable, f"{provenance.HERE}/standin.py", "serve", "standin", "--served-model-name",
                                   self.a.model, "--host", self.a.host, "--port", str(port)], self.logs[n])
        lab.wait_for(f"http://127.0.0.1:{port}/health", self.procs[n], 20)

    def seen(self, since):
        """How many requests each one got. A stand-in writes a line "TIME request" for each."""
        counts = []
        for log in self.logs:
            with open(log) as f:
                times = [line.split()[0] for line in f if line.endswith(" request\n")]
            counts.append(sum(float(t) >= since for t in times))
        return counts

    def break_one(self, fault, since):
        counts = self.seen(since)
        if not any(counts):
            stop(f"The gateway answers, but no request reached the stand-ins on ports {self.a.ports[0]} and {self.a.ports[1]}. "
                 "Does it point at them?")
        # Routing can prefer one server. Break the one that gets more, so that the fault is in the way.
        self.victim = counts.index(max(counts))
        proc = self.procs[self.victim]
        if fault == "engine":
            self.frozen = lab.engine_of(proc)
            for pid in self.frozen:
                os.kill(pid, signal.SIGSTOP)
        else:
            lab.signal_group(proc, signal.SIGKILL if fault == "kill" else signal.SIGSTOP)
        return counts

    def fix(self, fault):
        if self.victim is None:
            return
        if fault == "kill":
            self.procs[self.victim].wait()
            self.start(self.victim)
        elif fault == "hang":
            lab.signal_group(self.procs[self.victim], signal.SIGCONT)
        for pid in self.frozen:
            os.kill(pid, signal.SIGCONT)
        self.victim, self.frozen = None, []

    def close(self):
        for proc in self.procs:
            if proc:
                lab.signal_group(proc, signal.SIGKILL)


class Commands:
    """The user's own servers, broken and repaired by the user's own commands."""

    def __init__(self, a):
        self.a, self.broken = a, False

    def break_one(self, fault, since):
        self.broken = True  # also if the command fails: it may have done half of its work
        if subprocess.run(self.a.break_, shell=True).returncode:
            stop("The --break command failed, so nothing was measured.")

    def fix(self, fault):
        if self.broken:
            self.broken = False
            if subprocess.run(self.a.fix, shell=True).returncode:
                stop("The --fix command FAILED. Your server may still be broken. Repair it by hand.")

    def close(self):
        pass


def ask(a):
    return load.one(a.gateway, a.key, a.model, a.max_tokens, 10, time.time(), 0)


def wait_for_gateway(a, seconds, in_a_row=1):
    """Wait until the gateway gives whole answers."""
    end, good, row = time.time() + seconds, 0, None
    while time.time() < end:
        row = ask(a)
        good = good + 1 if row["result"] == "ok" else 0
        if good >= in_a_row:
            return
        time.sleep(0 if good else 1)
    stop(f"No whole answer from {a.gateway} within {seconds}s. The last try: status {row['status']}, "
         f"{row.get('error') or 'an answer without tokens or without an end'}")


def summary(rows, began, ended, slow):
    """Count what happened to the requests. "Hit" means failed, cut off, or no first token within `slow` seconds."""
    def hit(r):
        return r["result"] != "ok" or r["ttft"] > slow

    def end(r):  # with room for rounding: a kill ends a request within a millisecond
        return r["sent"] + r["seconds"] + .05

    during = [r for r in rows if began <= r["sent"] < ended]
    hits = [r for r in during if hit(r)]
    # A request sent just before the end of the fault does not wait long enough to count. So look at the last seconds as a whole.
    last = max((r["sent"] - began for r in hits), default=None)
    return {
        "sent": len(during),
        "failed": sum(r["result"] != "ok" for r in hits),
        "slow": sum(r["result"] == "ok" for r in hits),
        "hit_percent": round(100 * len(hits) / len(during), 1) if during else None,
        "last_hit": None if last is None else round(last, 1),
        "until_the_end": last is not None and last >= ended - began - slow - 10,
        "cut_at_start": sum(r["result"] != "ok" for r in rows if r["sent"] < began < end(r)),
        "hit_before": sum(hit(r) for r in rows if end(r) < began),
        "hit_after": sum(hit(r) for r in rows if r["sent"] >= ended),
    }


def one_fault(a, servers, fault):
    """Send requests, break a server, repair it. Returns the summary."""
    out = os.path.join(a.out, f"{fault}.jsonl")
    command = [sys.executable, f"{provenance.HERE}/load.py", "--url", a.gateway, "--model", a.model, "--rate", str(a.rate),
               "--seconds", str(BEFORE + a.fault_seconds + AFTER), "--max-tokens", str(a.max_tokens), "--timeout", str(a.timeout),
               "--out", out]
    run = subprocess.Popen(command, env={**os.environ, "GATEWAY_KEY": a.key})
    t0 = time.time()
    try:
        time.sleep(BEFORE)
        began = time.time()
        seen = servers.break_one(fault, t0)
        time.sleep(a.fault_seconds)
        ended = time.time()
        servers.fix(fault)
        if run.wait():
            stop("load.py failed")
    finally:
        servers.fix(fault)  # does nothing if it is repaired already
        if run.poll() is None:
            run.kill()
    t = provenance.started(out)
    # The address of a gateway can be private, so it does not go into the file.
    provenance.add(out, url="hidden", fault=fault, fault_began=round(began - t, 2), fault_ended=round(ended - t, 2),
                   servers="standin" if seen else "own", before=seen, label=a.label, machine=provenance.machine(),
                   lab_commit=provenance.lab_commit())
    with open(out) as f:
        rows = [json.loads(line) for line in f][1:]
    s = summary(rows, began - t, ended - t, a.slow)
    if s["hit_before"]:
        print(f"  Careful: {s['hit_before']} requests were hit before the fault began, so not all of this comes from the fault.")
    return s


def table(results, slow):
    """The results as Markdown, ready for an issue."""
    lines = [f"| Fault | Requests | Failed or cut | Answered, first token after {slow:g}s or more | Hit | Last hit | "
             "Running when it began, and lost | Hit after it ended |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, s in results.items():
        last = "none" if s["last_hit"] is None else "until it ended" if s["until_the_end"] else f"after {s['last_hit']:.0f}s"
        lines.append(f"| {name} | {s['sent']} | {s['failed']} | {s['slow']} | {s['hit_percent']}% | {last} | {s['cut_at_start']} "
                     f"| {s['hit_after']} |")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gateway", required=True, help="address of your gateway, with an OpenAI-compatible API")
    p.add_argument("--model", default="m", help="the model name that your gateway expects (default: m)")
    p.add_argument("--faults", default="kill,hang,engine", help="which faults to try on the stand-ins (default: %(default)s)")
    p.add_argument("--fault-seconds", type=float, default=60,
                   help="how long each fault lasts (default: %(default)s). Some gateways check only once a minute: use 240 for those")
    p.add_argument("--rate", type=float, default=4, help="requests per second (default: %(default)s)")
    p.add_argument("--max-tokens", type=int, default=20)
    p.add_argument("--timeout", type=float, default=30, help="seconds until a client gives up (default: %(default)s)")
    p.add_argument("--slow", type=float, default=2, help="a first token later than this counts as a hit (default: %(default)s seconds)")
    p.add_argument("--ports", type=lambda s: [int(x) for x in s.split(",")], default=[8101, 8102], help="ports of the stand-ins")
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 if your gateway runs in a container")
    p.add_argument("--break", dest="break_", metavar="COMMAND", help="breaks one of your own servers. No stand-ins are started")
    p.add_argument("--fix", metavar="COMMAND", help="repairs it again. Also runs if the test is stopped")
    p.add_argument("--max-hit", type=float, metavar="PERCENT", help="exit with 1 if a fault hits more requests than this")
    p.add_argument("--label", default="", help="name, version and settings of the gateway, for the result")
    p.add_argument("--out", default="logs/fault", help="folder for the raw data (default: %(default)s)")
    a = p.parse_args()
    a.key = os.environ.get("GATEWAY_KEY", "none")
    faults = a.faults.split(",")
    if bool(a.break_) != bool(a.fix):
        p.error("--break and --fix go together")
    if set(faults) - set(STANDIN_FAULTS):
        p.error(f"--faults can be {', '.join(STANDIN_FAULTS)}")
    if not a.gateway.startswith(("http://", "https://")):
        p.error("--gateway starts with http:// or https://")
    if len(a.ports) != 2:
        p.error("--ports needs two ports, like 8101,8102")
    if a.fault_seconds < 20:
        p.error("--fault-seconds must be 20 or more")
    os.makedirs(a.out, exist_ok=True)
    os.makedirs("logs", exist_ok=True)

    names = {"own": "your --break command"} if a.break_ else {f: STANDIN_FAULTS[f] for f in faults}
    servers = Commands(a) if a.break_ else Standins(a)
    results = {}
    try:
        if not a.break_:
            print(f"Two stand-in servers are up. Your gateway needs these two addresses for the model {a.model}:")
            host = a.host if a.host != "0.0.0.0" else "ADDRESS-OF-THIS-MACHINE"
            print("".join(f"  http://{host}:{port}/v1\n" for port in a.ports), end="")
        print(f"Waiting up to 5 minutes for a whole answer from {a.gateway} ...", flush=True)
        wait_for_gateway(a, 300)
        for fault, name in names.items():
            wait_for_gateway(a, 60, in_a_row=6)  # let the gateway get over the fault before
            print(f"{name}: {BEFORE + a.fault_seconds + AFTER:.0f} seconds ...", flush=True)
            results[name] = one_fault(a, servers, fault)
            s = results[name]
            print(f"  {s['failed'] + s['slow']} of {s['sent']} requests hit", flush=True)
    finally:
        servers.close()
    print(f"\n{a.label or 'Your gateway'}, {a.rate:g} requests per second, each fault for {a.fault_seconds:g}s, "
          f"{'own servers' if a.break_ else 'one of two stand-in servers broken'}\n\n{table(results, a.slow)}\n")
    print(f"Raw data: {a.out}/. It can hold error texts of your gateway, so read it before you share it.")
    if a.max_hit is not None:
        over = [name for name, s in results.items() if s["hit_percent"] > a.max_hit]
        print(f"More than {a.max_hit:g}% hit: {', '.join(over)}" if over else f"No fault hit more than {a.max_hit:g}%.")
        sys.exit(bool(over))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # so that a stopped test still repairs the server
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, str):  # from lab.py. Only --max-hit gives a 1
            stop(e.code)
        raise
