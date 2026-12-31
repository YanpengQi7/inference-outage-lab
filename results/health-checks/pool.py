"""Large pool of healthy data-parallel ranks, router limited to 1024 open files. Are healthy ranks marked unhealthy?
Usage: pool.py BINARY SERVERS RANKS BASE_PORT [SECONDS] [DELAY]. Every /health answer takes DELAY seconds (0.2). Checks: 5 s interval, 5 s timeout, 3 failures."""
import asyncio, json, os, re, resource, subprocess, sys
BIN, SERVERS, RANKS, BASE = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
SECONDS = int(sys.argv[5]) if len(sys.argv) > 5 else 40
DELAY = float(sys.argv[6]) if len(sys.argv) > 6 else 0.2
seen = {"checks": 0, "open": 0, "now": 0, "most_at_once": 0}
async def handle(r, w):
    try:
        while True:
            head = await r.readuntil(b"\r\n\r\n")
            path = head.split()[1].decode()
            if path.startswith("/health"):
                seen["checks"] += 1; seen["now"] += 1
                seen["most_at_once"] = max(seen["most_at_once"], seen["now"])
                try: await asyncio.sleep(DELAY)
                finally: seen["now"] -= 1
            body = b'{"object":"list","data":[{"id":"m","object":"model"}]}' if "models" in path else b"{}"
            w.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n%s" % (len(body), body))
            await w.drain()
    except (asyncio.IncompleteReadError, ConnectionError): pass
    finally: w.close()
async def main():
    ports = [BASE + 10 + i for i in range(SERVERS)]
    for p in ports: await asyncio.start_server(handle, "127.0.0.1", p, backlog=4096)
    log = open(f"pool-{os.path.basename(BIN)}-{SERVERS}x{RANKS}-{DELAY}.log", "w+")
    proc = await asyncio.create_subprocess_exec(os.path.expanduser(BIN), "--host", "127.0.0.1", "--port", str(BASE), "--prometheus-port", str(BASE + 1),
        "--intra-node-data-parallel-size", str(RANKS), "--health-check-interval-secs", "5", "--health-check-timeout-secs", "5",
        "--worker-urls", *[f"http://127.0.0.1:{p}" for p in ports], stdout=log, stderr=subprocess.STDOUT,
        preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (1024, 1024)))
    try:
        for _ in range(SECONDS):
            await asyncio.sleep(1)
            ls = await asyncio.create_subprocess_exec("lsof", "-nP", "-a", "-p", str(proc.pid), "-d", "0-99999", "-Ff", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            seen["open"] = max(seen["open"], sum(x.startswith(b"f") for x in (await ls.communicate())[0].splitlines()))
        assert proc.returncode is None, open(log.name).read()[-800:]
        text = open(log.name).read()
        bad = set(re.findall(r"Worker (\S+) marked unhealthy", text))
        print(json.dumps({"binary": os.path.basename(BIN), "servers": SERVERS, "ranks_per_server": RANKS, "open_files": 1024,
            "seconds": SECONDS, "answer_delay_s": DELAY, "most_open_files": seen["open"], "checks_answered": seen["checks"], "most_at_once": seen["most_at_once"], "healthy_ranks_marked_unhealthy": len(bad)}), flush=True)
    finally:
        proc.terminate(); await proc.wait()
asyncio.run(main())
