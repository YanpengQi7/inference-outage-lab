"""How long until the router notices a dead worker while other workers hang? Health check: 5 s interval, 5 s timeout, 3 failures."""
import asyncio, re, sys, time, os, subprocess, json
BIN, HUNG, BASE = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
state = {"fault": False}
OK = b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n%s"
def handler(kind):
    async def handle(r, w):
        try:
            while True:
                head = await r.readuntil(b"\r\n\r\n")
                path = head.split()[1].decode()
                if state["fault"] and kind == "hung":
                    await asyncio.sleep(3600)
                if state["fault"] and kind == "dead":
                    w.write(b"HTTP/1.1 500 Error\r\ncontent-length: 0\r\n\r\n")
                else:
                    body = b'{"object":"list","data":[{"id":"m","object":"model"}]}' if "models" in path else b"{}"
                    w.write(OK % (len(body), body))
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError): pass
        finally: w.close()
    return handle
async def main():
    kinds = ["hung"] * HUNG + ["dead", "ok"]
    ports = [BASE + 10 + i for i in range(len(kinds))]
    for k, p in zip(kinds, ports): await asyncio.start_server(handler(k), "127.0.0.1", p)
    log = open(f"router-{HUNG}-{BASE}.log", "w+")
    urls = [f"http://127.0.0.1:{p}" for p in ports]
    proc = await asyncio.create_subprocess_exec(os.path.expanduser(BIN), "--host", "127.0.0.1", "--port", str(BASE), "--prometheus-port", str(BASE + 1),
        "--health-check-interval-secs", "5", "--health-check-timeout-secs", "5", "--worker-urls", *urls, stdout=log, stderr=subprocess.STDOUT)
    try:
        await asyncio.sleep(12)
        assert proc.returncode is None, open(log.name).read()[-800:]
        state["fault"] = True; t0 = time.monotonic(); seen = {}
        while time.monotonic() - t0 < 30 + 20 * (HUNG + 1) and len(seen) < HUNG + 1:
            await asyncio.sleep(0.2)
            for p in re.findall(r"Worker http://127.0.0.1:(\d+) marked unhealthy", open(log.name).read()):
                seen.setdefault(int(p), round(time.monotonic() - t0, 1))
        dead = ports[HUNG]
        print(json.dumps({"hung": HUNG, "dead_noticed_s": seen.get(dead), "last_hung_noticed_s": max([v for k, v in seen.items() if k != dead], default=None), "noticed": len(seen)}), flush=True)
    finally:
        proc.terminate(); await proc.wait()
asyncio.run(main())
