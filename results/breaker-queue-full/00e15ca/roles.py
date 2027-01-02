"""args: router, port, policy, roles(comma: full|ok|broken|hang) , flags...  role[0] assigned to the worker the session maps to; sequential 200 requests"""
import asyncio,os,subprocess,sys,collections,time
import aiohttp
from aiohttp import web
R,PORT,POL,ROLES=sys.argv[1],int(sys.argv[2]),sys.argv[3],sys.argv[4].split(",");FL=sys.argv[5:]
N=len(ROLES);MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
role={};hits=collections.Counter()
async def engine(port):
    async def chat(r):
        await r.read();hits[port]+=1;k=role.get(port,"ok")
        if k=="full": return web.json_response({"error":{"message":MSG,"code":503}},status=503)
        if k=="broken": return web.json_response({"error":{"message":"x"}},status=500)
        return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}]})
    async def ok(r): return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    app=web.Application();app.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/v1/chat/completions",chat)])
    rn=web.AppRunner(app);await rn.setup();await web.TCPSite(rn,"127.0.0.1",port).start()
async def main():
    for i in range(N): await engine(PORT+1+i)
    p=subprocess.Popen([R,"--host","127.0.0.1","--port",str(PORT),"--prometheus-port",str(PORT+19),"--policy",POL,"--worker-urls",*[f"http://127.0.0.1:{PORT+1+i}" for i in range(N)],*FL],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with aiohttp.ClientSession() as s:
            async def ask(sid="u1"):
                try:
                    async with s.post(f"http://127.0.0.1:{PORT}/v1/chat/completions",json={"model":"m","messages":[{"role":"user","content":"hi"}]},headers={"x-session-id":sid}) as r: await r.read();return r.status
                except aiohttp.ClientError: return 0
            while await ask()!=200: await asyncio.sleep(.3)
            await asyncio.sleep(1)
            # order of workers for the session, learned by marking full one by one is skipped: role order = session's worker first, then the rest by port
            hits.clear();await ask();t=next(iter(hits));order=[t]+[PORT+1+i for i in range(N) if PORT+1+i!=t]
            best=None
            for q,k in zip(order,ROLES): role[q]=k
            hits.clear();lat=[];st=collections.Counter();first=collections.Counter()
            for i in range(200):
                a=time.monotonic();c=await ask();lat.append((time.monotonic()-a)*1000);st[c]+=1
                if i<20: first[c]+=1
            lat.sort()
            print(os.path.basename(R),POL,ROLES,*FL,"| status",dict(st),"first20",dict(first),"| asked",[hits[q] for q in order],"| p50 %.0f ms p99 %.0f ms"%(lat[100],lat[198]),flush=True)
    finally: p.terminate()
asyncio.run(main())
