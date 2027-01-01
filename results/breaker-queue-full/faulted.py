"""One of four workers answers every request with a 503. Counts how often the router still asks it.
ROUTER=path PORT=18700 python faulted.py"""
import asyncio, os, subprocess
import aiohttp
from aiohttp import web
PORT = int(os.environ["PORT"])
FAULTED = "The engine has faulted and cannot accept new requests. Please try again later or on a different instance."
BUSY = "The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."

async def engine(port, hits, message):
    async def chat(request):
        await request.read(); hits.append(port)
        if message: return web.json_response({"error": {"message": message, "type": "Service Unavailable", "param": None, "code": 503}}, status=503)
        return web.json_response({"id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})
    async def ok(request): return web.json_response({"object": "list", "data": [{"id": "m", "object": "model"}]})
    app = web.Application(); app.add_routes([web.post("/v1/chat/completions", chat), web.get("/health", ok), web.get("/v1/models", ok)])
    runner = web.AppRunner(app); await runner.setup(); await web.TCPSite(runner, "127.0.0.1", port).start()

async def run(name, message, port):
    hits = []
    for i in range(4): await engine(port + 1 + i, hits, message if i == 0 else None)
    router = subprocess.Popen([os.environ["ROUTER"], "--host", "127.0.0.1", "--port", str(port), "--prometheus-port", str(port + 9), "--policy", "round_robin",
        "--worker-urls", *[f"http://127.0.0.1:{port + 1 + i}" for i in range(4)]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    async with aiohttp.ClientSession() as s:
        async def ask():
            try:
                async with s.post(f"http://127.0.0.1:{port}/v1/chat/completions", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]}) as r:
                    await r.read(); return r.status
            except aiohttp.ClientError: return 0
        while await ask() != 200: await asyncio.sleep(0.5)
        bad = sum([await ask() != 200 for _ in range(200)])
    router.terminate()
    print(f"{name}: worker 1 asked {hits.count(port + 1)} times, failed client requests {bad} of 200")

async def main():
    await run("faulted", FAULTED, PORT); await run("busy", BUSY, PORT + 20)
asyncio.run(main())
