"""router port policy K N conc flags: two servers x K ranks. Server 1 refuses everything (its queue stays full); server 2 is fine, 200 ms per request. Closed loop, conc clients, each its own session."""
import asyncio,os,subprocess,sys,collections,time
import aiohttp
from aiohttp import web
R,PORT,POL,K,N,C=sys.argv[1],int(sys.argv[2]),sys.argv[3],int(sys.argv[4]),int(sys.argv[5]),int(sys.argv[6]);FL=sys.argv[7:]
MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
SV=int(os.environ["SV"]);NF=int(os.environ["NF"]);full=set();hits=collections.Counter()
async def engine(port):
    async def chat(r):
        await r.read();hits[port]+=1
        if port in full: return web.json_response({"error":{"message":MSG,"code":503}},status=503)
        await asyncio.sleep(.2)
        return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}]})
    async def ok(r): return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    app=web.Application();app.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/v1/chat/completions",chat)])
    rn=web.AppRunner(app);await rn.setup();await web.TCPSite(rn,"127.0.0.1",port).start()
async def main():
    for i in range(1,SV+1): await engine(PORT+i)
    dp=["--intra-node-data-parallel-size",str(K)] if K>1 else []
    p=subprocess.Popen([R,"--host","127.0.0.1","--port",str(PORT),"--prometheus-port",str(PORT+29),"--policy",POL,*dp,"--worker-urls",*[f"http://127.0.0.1:{PORT+i}" for i in range(1,SV+1)],*FL],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            async def ask(sid="w"):
                try:
                    async with s.post(f"http://127.0.0.1:{PORT}/v1/chat/completions",json={"model":"m","messages":[{"role":"user","content":"hi "+sid}]},headers={"x-session-id":sid}) as r: await r.read();return r.status
                except aiohttp.ClientError: return 0
            while await ask()!=200: await asyncio.sleep(.3)
            await asyncio.sleep(1)
            full.update(range(PORT+1,PORT+1+NF));hits.clear();st=[]
            async def client(c):
                for i in range(N//C): st.append(await ask(f"s{c}"))
            await asyncio.gather(*[client(c) for c in range(C)])
            bad=lambda x:sum(v!=200 for v in x)
            print(os.path.basename(R),POL,f"K={K} conc={C}",*FL,f"{NF} of {SV} full | failed {bad(st)} of {len(st)}, in the second half {bad(st[len(st)//2:])} | full server asked",sum(hits[q] for q in full),flush=True)
    finally: p.terminate()
asyncio.run(main())
