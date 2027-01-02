"""Real queue limits. args: port policy slow total nrouters conc ; env A,B binaries via argv. slow engines: 2 slots x 1s, others 32 slots x .1s; queue 8. Load only from our routers."""
import asyncio,subprocess,sys,collections,time,os
import aiohttp
from aiohttp import web
R,PORT,POL,NS,N,NR,C=sys.argv[1],int(sys.argv[2]),sys.argv[3],*map(int,sys.argv[4:8]);FL=sys.argv[8:]
MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
hits=collections.Counter();ref=collections.Counter()
async def engine(port,slots,sec,q):
    sem=asyncio.Semaphore(slots);w=[0]
    async def chat(r):
        await r.read();hits[port]+=1
        if sem.locked() and w[0]>=q:
            ref[port]+=1;return web.json_response({"error":{"message":MSG,"code":503}},status=503)
        w[0]+=1;await sem.acquire();w[0]-=1
        try: await asyncio.sleep(sec)
        finally: sem.release()
        return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}]})
    async def ok(r): return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    app=web.Application();app.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/v1/chat/completions",chat)])
    rn=web.AppRunner(app);await rn.setup();await web.TCPSite(rn,"127.0.0.1",port).start()
async def main():
    for i in range(N): await engine(PORT+10+i,*((2,1.,2) if i<NS else (32,.2,32)))
    ps=[subprocess.Popen([R,"--host","127.0.0.1","--port",str(PORT+k),"--prometheus-port",str(PORT+40+k),"--policy",POL,"--worker-urls",*[f"http://127.0.0.1:{PORT+10+i}" for i in range(N)],*FL],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for k in range(NR)]
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            async def ask(k,sid):
                try:
                    async with s.post(f"http://127.0.0.1:{PORT+k}/v1/chat/completions",json={"model":"m","messages":[{"role":"user","content":"hi "+sid}]},headers={"x-session-id":sid}) as r: await r.read();return r.status
                except aiohttp.ClientError: return 0
            for k in range(NR):
                while await ask(k,"w")!=200: await asyncio.sleep(.3)
            await asyncio.sleep(1);hits.clear();st=collections.Counter();lat=[];end=time.monotonic()+15
            async def client(c):
                i=0
                while time.monotonic()<end:
                    a=time.monotonic();st[await ask(c%NR,f"s{c}-{i//5}")]+=1;i+=1;lat.append(time.monotonic()-a)
            await asyncio.gather(*[client(c) for c in range(C)]);lat.sort();n=len(lat)
            print(os.path.basename(R),POL,*FL,f"slow {NS}/{N} routers={NR} conc={C} | {dict(st)} fail {100*(1-st[200]/n):.1f}% | refusals {sum(ref.values())} | p50 {lat[n//2]*1e3:.0f} p99 {lat[int(n*.99)]*1e3:.0f} ms",flush=True)
    finally:
        for p in ps:p.terminate()
asyncio.run(main())
