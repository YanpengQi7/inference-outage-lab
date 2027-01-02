"""Four workers. The worker that a session maps to says that its queue is full. 200 requests of that session, one after the other. Arguments: router binary, policy, port, path, router flags."""
import asyncio, os, subprocess, sys, collections
import aiohttp
from aiohttp import web
ROUTER, POLICY, PORT, PATH = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
FLAGS=sys.argv[5:]; MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
full=set(); hits=collections.Counter(); paths=collections.Counter()
async def engine(port):
    async def chat(r):
        await r.read(); hits[port]+=1; paths[(port in full, r.path)]+=1
        if port in full: return web.json_response({"error":{"message":MSG,"type":"Service Unavailable","param":None,"code":503}},status=503)
        return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}]})
    async def ok(r): return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    app=web.Application(); app.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/{p:.*}",chat)])
    rn=web.AppRunner(app); await rn.setup(); await web.TCPSite(rn,"127.0.0.1",port).start()
async def main():
    for i in range(4): await engine(PORT+1+i)
    p=subprocess.Popen([ROUTER,"--host","127.0.0.1","--port",str(PORT),"--prometheus-port",str(PORT+9),"--policy",POLICY,"--worker-urls",*[f"http://127.0.0.1:{PORT+1+i}" for i in range(4)],*FLAGS],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with aiohttp.ClientSession() as s:
            async def ask():
                try:
                    async with s.post(f"http://127.0.0.1:{PORT}{PATH}",json={"model":"m","messages":[{"role":"user","content":"hi "*200}]},headers={"x-session-id":"u1"}) as r: await r.read(); return r.status
                except aiohttp.ClientError: return 0
            while await ask()!=200: await asyncio.sleep(.5)
            hits.clear(); await ask(); target=next(iter(hits)); full.add(target); hits.clear(); paths.clear()
            st=collections.Counter([await ask() for _ in range(200)])
            print(dict(paths)); print(f"{os.path.basename(ROUTER)} {POLICY} {PATH} {' '.join(FLAGS)}: client statuses {dict(st)}; full worker asked {hits[target]}, others {sum(v for k,v in hits.items() if k!=target)}")
    finally: p.terminate()
asyncio.run(main())
