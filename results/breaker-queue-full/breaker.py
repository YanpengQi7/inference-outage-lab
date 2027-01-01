"""vllm-router in front of four full engines: a 20 s burst opens every circuit breaker, and the router then refuses
requests while the engines are empty. Real router, small model engines (16 slots, 16 waiting, then HTTP 503, as
SGLang with --max-queued-requests or vLLM with --max-num-queued-reqs). CPU only, 127.0.0.1, about 2.5 minutes.
pip install vllm-router aiohttp; python breaker.py"""
import asyncio, random, subprocess, time
import aiohttp
from aiohttp import web

ENGINES, SLOTS, QUEUE, SECONDS = 4, 16, 16, 4.0          # capacity 16 requests/s
CAPACITY = ENGINES * SLOTS / SECONDS
BURST, END = (20, 40), 130                               # load 50 % of capacity, 250 % during the burst

async def engine(port, state):
    slots = asyncio.Semaphore(SLOTS)
    async def chat(request):
        await request.read()
        if slots.locked() and state["waiting"] >= QUEUE:
            return web.json_response({"error": {"message": "The request queue is full.", "code": 503}}, status=503)
        state["waiting"] += 1
        await slots.acquire()
        state["waiting"] -= 1; state["running"] += 1
        await asyncio.sleep(SECONDS)
        state["running"] -= 1; slots.release()
        return web.json_response({"id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})
    async def ok(request): return web.json_response({"object": "list", "data": [{"id": "m", "object": "model"}]})
    app = web.Application()
    app.add_routes([web.post("/v1/chat/completions", chat), web.get("/health", ok), web.get("/v1/models", ok)])
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()

async def run(name, flags, port):
    states = [{"running": 0, "waiting": 0} for _ in range(ENGINES)]
    for i, s in enumerate(states): await engine(port + 1 + i, s)
    router = subprocess.Popen([__import__("os").environ["ROUTER"], "--host", "127.0.0.1", "--port", str(port), "--prometheus-port", str(port + 9),
        "--policy", "round_robin", "--worker-urls", *[f"http://127.0.0.1:{port + 1 + i}" for i in range(ENGINES)], *flags],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rng = random.Random(1); arrivals = []; t = 0.0
    while t < END:
        t += rng.expovariate(CAPACITY * (2.5 if BURST[0] <= t < BURST[1] else 0.5)); arrivals.append(t)
    rows, busy = [], []
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
        async def ask():
            try:
                async with s.post(f"http://127.0.0.1:{port}/v1/chat/completions", json={"model": "m", "messages": [
                        {"role": "user", "content": "hi"}]}) as r: await r.read(); return r.status
            except aiohttp.ClientError as e: return type(e).__name__
        while await ask() != 200: await asyncio.sleep(0.5)
        start = time.monotonic()
        async def one(t):
            await asyncio.sleep(max(0, start + t - time.monotonic())); rows.append((t, await ask()))
        async def watch():
            while True: busy.append((time.monotonic() - start, sum(x["running"] for x in states))); await asyncio.sleep(0.5)
        w = asyncio.create_task(watch()); await asyncio.gather(*map(one, arrivals)); w.cancel()
    router.terminate()
    late = [r for r in rows if r[0] >= 45]; bad = [r for r in late if r[1] != 200]
    print(f"{name}: failed {sum(r[1] != 200 for r in rows)} of {len(rows)}; "
          f"5 s or more after the burst: {len(bad)} of {len(late)}"
          + (f", status {sorted({r[1] for r in bad})}, last at {max(r[0] for r in bad):.0f} s" if bad else ""))
    for a in range(0, END, 10):
        n = [r for r in rows if a <= r[0] < a + 10]; b = [x for t, x in busy if a <= t < a + 10]
        print(f"  {a:3}-{a + 10:3} s  refused {sum(r[1] != 200 for r in n):3} of {len(n):3}   busy slots {100 * sum(b) / len(b) / ENGINES / SLOTS:3.0f} %")

async def main():
    await asyncio.gather(run("default", [], int(__import__("os").environ.get("PORT", "18100"))), run("--disable-circuit-breaker", ["--disable-circuit-breaker"], int(__import__("os").environ.get("PORT", "18100")) + 100))
asyncio.run(main())
