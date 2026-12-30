"""Does stall detection in vLLM Router help when an engine freezes, and does it leave healthy replicas alone?

python stall.py --bin ROUTER --case frozen --out out/frozen.jsonl [--args "--some-router-option 5"] [--slot 0]
python stall.py --bin ROUTER --case all --out out/ [--args "..."]          every case, in parallel, about 6 minutes

Ports are 8400 + 10 * slot and the 4 after it. The gateway and SIGSTOP are real, the model servers are standin.py. Logs are in logs/.
"""
import argparse
import collections
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import urllib.request

import load

HERE = os.path.dirname(os.path.abspath(__file__))
STREAM, WHOLE = True, False
# load: (from, to, requests per second). kinds: (stream, max_tokens), taken in turn. limit: above this the first token (or the whole
# answer, without streaming) is late. For healthy cases it is 2 s more than an unloaded replica needs.
BASE = {"load": [(0, 60, 4)], "kinds": [(STREAM, 20)], "standin": [], "limit": 2, "timeout": 30, "freeze": None, "slow": None}
CASES = {
    # A. The engine of the busier replica freezes. The load goes on for 60 s after it.
    "frozen": {"load": [(0, 320, 4)], "freeze": (20, 260, 1)},
    "frozen-short": {"load": [(0, 140, 4)], "freeze": (20, 80, 1)},
    # B. Nothing is broken. Any traffic that leaves the owner of the prefix is a false alarm, except in overload.
    "long-whole": {"load": [(0, 120, 2)], "kinds": [(WHOLE, 20)], "standin": ["--token-seconds", "1"], "limit": 22, "timeout": 60},
    "long-prefill": {"load": [(0, 120, 2)], "standin": ["--prefill-seconds", "8"], "limit": 10, "timeout": 60},
    # One very long prompt at a time: the replica is silent for longer than the limit, but it works.
    "lone-prefill": {"load": [(0, 150, 1 / 12)], "standin": ["--prefill-seconds", "13"], "limit": 15, "timeout": 60},
    # Several very long prompts at a time, each silent for longer than the limit. Here a false alarm is expected: what does it cost?
    "over-limit-prefill": {"load": [(0, 150, .5)], "standin": ["--prefill-seconds", "13"], "limit": 15, "timeout": 60},
    "overload": {"load": [(0, 120, 6)], "standin": ["--token-seconds", "0.1", "--max-num-seqs", "4"]},
    "both-slow": {"load": [(0, 150, 2)], "standin": ["--token-seconds", "0.1", "--prefill-seconds", "0.4"], "slow": (40, 100),
                  "limit": 7, "timeout": 60},
    "idle": {"load": [(0, 30, 4), (60, 100, 4)]},
    "mixed": {"load": [(0, 120, 4)], "kinds": [(STREAM, 20), (WHOLE, 100)], "standin": ["--token-seconds", "0.1"], "limit": 12},
    # C. Both engines freeze. The router has nowhere good to send requests, but it must send them.
    "both-frozen": {"load": [(0, 120, 4)], "freeze": (20, 80, 2)},
}


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as f:
            return f.read().decode() if f.status == 200 else None
    except OSError:
        return None


def wait_for(url, proc):
    end = time.time() + 60
    while get(url) is None:
        if proc.poll() is not None or time.time() > end:
            sys.exit(f"{url} is not up, see logs/")
        time.sleep(.2)


def signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def engine_of(proc):
    rows = subprocess.run(["ps", "-axo", "pid=,pgid=,command="], capture_output=True, text=True).stdout.splitlines()
    return [int(r.split()[0]) for r in rows if int(r.split()[1]) == proc.pid and "EngineCore" in r] or sys.exit("no engine found")


def run(a):
    case = {**BASE, **CASES[a.case]}
    base = 8400 + 10 * a.slot
    name = f"{a.case}-{base}"
    os.makedirs(f"{HERE}/logs", exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    slow_file = f"{HERE}/logs/{name}.slow"
    if os.path.exists(slow_file):
        os.remove(slow_file)
    urls = [f"http://127.0.0.1:{base + n}" for n in (1, 2)]
    router, metrics = f"http://127.0.0.1:{base + 3}", f"http://127.0.0.1:{base + 4}/metrics"
    logs = [f"{HERE}/logs/{name}-{n}.log" for n in (1, 2)]
    procs = []

    def spawn(cmd, log):
        procs.append(subprocess.Popen(cmd, stdout=open(log, "w"), stderr=subprocess.STDOUT, start_new_session=True))
        return procs[-1]

    def arrivals():
        """When each replica got requests, in seconds on the clock of the load."""
        return [[float(x) - t0 for x in re.findall(r"^([\d.]+) request$", open(log).read(), re.M)] for log in logs]

    rows, lock, threads, events = [], threading.Lock(), [], {}
    try:
        for n, log in enumerate(logs):
            spawn([sys.executable, f"{HERE}/standin.py", "serve", "m", "--port", str(base + n + 1), "--slow-file", slow_file,
                   *case["standin"]], log)
        for url, proc in zip(urls, list(procs)):
            wait_for(f"{url}/health", proc)
        cmd = [a.bin, "--host", "127.0.0.1", "--port", str(base + 3), "--worker-urls", *urls, "--prometheus-port", str(base + 4),
               *shlex.split(a.args)]
        wait_for(f"{router}/health", spawn(cmd, f"{HERE}/logs/{name}-router.log"))
        time.sleep(3)
        t0 = time.time()

        def later(at, action):
            t = threading.Timer(at, action)
            t.daemon = True
            t.start()

        def freeze():
            got = [len(x) for x in arrivals()]
            events["owner"] = victim = got.index(max(got))
            pids = [p for n in ([victim] if case["freeze"][2] == 1 else [0, 1]) for p in engine_of(procs[n])]
            for pid in pids:
                os.kill(pid, signal.SIGSTOP)
            events["began"] = time.time() - t0
            events["pids"] = pids

        def thaw():
            for pid in events["pids"]:
                os.kill(pid, signal.SIGCONT)
            events["ended"] = time.time() - t0

        if case["freeze"]:
            later(case["freeze"][0], freeze)
            later(case["freeze"][1], thaw)
        if case["slow"]:
            later(case["slow"][0], lambda: open(slow_file, "w").close())
            later(case["slow"][1], lambda: os.remove(slow_file))

        def one(n):
            stream, tokens = case["kinds"][n % len(case["kinds"])]
            row = load.one(router, "none", "m", tokens, case["timeout"], t0, n, 0, 400, stream)
            with lock:
                rows.append({**row, "stream": stream})

        n = 0
        for begin, end, rate in case["load"]:
            for i in range(round((end - begin) * rate)):
                time.sleep(max(0, t0 + begin + i / rate - time.time()))
                threads.append(threading.Thread(target=one, args=(n,)))
                threads[-1].start()
                n += 1
        for t in threads:
            t.join()
        found = re.findall(r'^vllm_router_prefix_routing_decisions_total\{(.*)\} ([\d.]+)', get(metrics) or "", re.M)
        decisions = collections.Counter()
        for labels, value in found:
            decisions[re.search(r'(?:result|outcome|reason|decision)="([^"]+)"', labels).group(1)] += int(float(value))
        got = arrivals()
    finally:
        for proc in procs:
            signal_group(proc, signal.SIGCONT)
            signal_group(proc, signal.SIGKILL)
        if os.path.exists(slow_file):
            os.remove(slow_file)

    rows.sort(key=lambda r: r["n"])
    failed = [r for r in rows if r["result"] != "ok"]
    hit = [r for r in rows if r["result"] != "ok" or r["ttft"] > case["limit"]]
    owner = events.get("owner", [len(x) for x in got].index(max(len(x) for x in got)))
    total = sum(map(len, got))
    out = {"case": a.case, "args": a.args, "sent": len(rows), "failed": len(failed), "hit": len(hit), "limit": case["limit"],
           "per_replica": [len(x) for x in got], "owner": owner, "owner_share": round(len(got[owner]) / total, 3),
           "prefix": dict(decisions), "prefix_hit_share": round(decisions["prefix_hit"] / max(1, sum(decisions.values())), 3),
           "status": dict(collections.Counter(str(r["status"]) for r in rows)),
           "max_ttft": max((r["ttft"] for r in rows if r["ttft"] is not None), default=None)}
    if case["freeze"]:
        began, ended = events["began"], events["ended"]
        inside = [r for r in hit if began <= r["sent"] < ended]
        after = [x - ended for x in got[owner] if x >= ended]
        late = [x - ended for g in got for x in g if x >= ended]
        out.update(began=round(began, 2), ended=round(ended, 2), sent_in_fault=sum(began <= r["sent"] < ended for r in rows),
                   hit_in_fault=len(inside), last_hit=round(max((r["sent"] - began for r in inside), default=0), 1),
                   hit_after=sum(r["sent"] >= ended for r in hit),
                   owner_got_in_fault=sum(began <= x < ended for x in got[owner]),
                   back_after=round(min(after), 1) if after else None, owner_share_after=round(len(after) / max(1, len(late)), 3))
    with open(a.out, "w") as f:
        f.write(json.dumps({**out, "arrivals": [[round(x, 2) for x in g] for g in got]}) + "\n")
        f.writelines(json.dumps(r) + "\n" for r in rows)
    line = (f"{a.case:13} sent {out['sent']:4} failed {out['failed']:3} hit {out['hit']:3} (>{case['limit']}s) replicas {out['per_replica']} "
            f"owner {out['owner_share']:.0%} prefix_hit {out['prefix_hit_share']:.0%} {out['prefix']} status {out['status']}")
    if case["freeze"]:
        line += (f" | fault: hit {out['hit_in_fault']}/{out['sent_in_fault']}, last {out['last_hit']}s after it began, owner got "
                 f"{out['owner_got_in_fault']} | after: hit {out['hit_after']}, owner back after {out['back_after']}s, "
                 f"share {out['owner_share_after']:.0%}")
    print(line, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bin", required=True, help="the vllm-router program")
    p.add_argument("--args", default="", help="more router options in one string: --args=\"--x 5\"")
    p.add_argument("--case", choices=(*CASES, "all"), required=True)
    p.add_argument("--slot", type=int, default=0)
    p.add_argument("--out", required=True, help="a file, or a folder for --case all")
    a = p.parse_args()
    if a.case != "all":
        run(a)
    else:
        jobs = [subprocess.Popen([sys.executable, __file__, "--bin", a.bin, f"--args={a.args}", "--case", c, "--slot",
                                  str(a.slot + i), "--out", os.path.join(a.out, f"{c}.jsonl")]) for i, c in enumerate(CASES)]
        sys.exit(any([j.wait() for j in jobs]))
