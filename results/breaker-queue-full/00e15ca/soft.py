"""soft pin: 3 workers; one (A) always full; sessions pinned to B all send concurrently. args: router port"""
import asyncio,subprocess,sys,collections,os
import aiohttp
from aiohttp import web
R,PORT,POKE=sys.argv[1],int(sys.argv[2]),sys.argv[3]=="poke"
MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
full=set();hits=collections.Counter();fl=collections.Counter();mx=collections.Counter();D=[0]
async def engine(port):
    async def chat(r):
        await r.read();hits[port]+=1
        if port in full: return web.json_response({"error":{"message":MSG,"code":503}},status=503)
        fl[port]+=1;mx[port]=max(mx[port],fl[port])
        try: await asyncio.sleep(D[0])
        finally: fl[port]-=1
        return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":str(port)},"finish_reason":"stop"}]})
    async def ok(r): return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    app=web.Application();app.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/v1/chat/completions",chat)])
    rn=web.AppRunner(app);await rn.setup();await web.TCPSite(rn,"127.0.0.1",port).start()
async def main():
    for i in range(3): await engine(PORT+1+i)
    p=subprocess.Popen([R,"--host","127.0.0.1","--port",str(PORT),"--prometheus-port",str(PORT+9),"--policy","round_robin","--session-affinity","soft","--worker-urls",*[f"http://127.0.0.1:{PORT+1+i}" for i in range(3)]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            async def ask(sid):
                try:
                    async with s.post(f"http://127.0.0.1:{PORT}/v1/chat/completions",json={"model":"m","messages":[{"role":"user","content":"hi"}]},headers={"x-session-id":sid}) as r:
                        j=await r.json(content_type=None);return int(j["choices"][0]["message"]["content"]) if r.status==200 else 0
                except (aiohttp.ClientError,ValueError): return 0
            while not await ask("w"): await asyncio.sleep(.3)
            home={}
            for i in range(60): home[f"s{i}"]=await ask(f"s{i}")
            A,B,C=PORT+1,PORT+2,PORT+3
            full.add(A);D[0]=.3
            a=[x for x in home if home[x]==A];b=[x for x in home if home[x]==B]
            await ask(a[0]) if POKE else None
            hits.clear();mx.clear();stop=[False]
            async def poke():
                k=0
                while not stop[0]: await ask(a[k%len(a)]);k+=1;await asyncio.sleep(.2)
            t=asyncio.create_task(poke()) if POKE else None
            async def turn(x):
                for _ in range(10): await ask(x)
            await asyncio.gather(*[turn(x) for x in b]);stop[0]=True
            if t: await t
            print(os.path.basename(R),"poke" if POKE else "quiet",f"{len(b)} sessions pinned to B | hits A {hits[A]} B {hits[B]} C {hits[C]} | max in flight B {mx[B]} C {mx[C]}",flush=True)
    finally: p.terminate()
asyncio.run(main())
