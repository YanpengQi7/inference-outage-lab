"""router port policy render_ms_on_full secs flags: 4 workers, #1 permanently full and its /render takes render_ms; others 1 ms. 8 clients"""
import asyncio,subprocess,sys,collections,time,os
import aiohttp
from aiohttp import web
R,PORT,POL,DL,T=sys.argv[1],int(sys.argv[2]),sys.argv[3],float(sys.argv[4])/1e3,float(sys.argv[5]);FL=sys.argv[6:]
MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
full=set();hits=collections.Counter()
async def eng(port):
    async def chat(r):
        await r.read();hits[port]+=1
        if port in full:return web.json_response({"error":{"message":MSG,"code":503}},status=503)
        await asyncio.sleep(.05);return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}]})
    async def render(r):
        await r.read();await asyncio.sleep(DL if port in full else .001);return web.json_response({"token_ids":list(range(64)),"features":None})
    async def ok(r):return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    a=web.Application();a.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/v1/chat/completions/render",render),web.post("/v1/chat/completions",chat)])
    n=web.AppRunner(a);await n.setup();await web.TCPSite(n,"127.0.0.1",port).start()
async def main():
    for i in range(4):await eng(PORT+1+i)
    p=subprocess.Popen([R,"--host","127.0.0.1","--port",str(PORT),"--prometheus-port",str(PORT+19),"--policy",POL,"--worker-urls",*[f"http://127.0.0.1:{PORT+1+i}" for i in range(4)],*FL],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            async def ask(k):
                try:
                    async with s.post(f"http://127.0.0.1:{PORT}/v1/chat/completions",json={"model":"m","messages":[{"role":"user","content":f"hi {k}"}]},headers={"x-session-id":k}) as r:await r.read();return r.status
                except aiohttp.ClientError:return 0
            while await ask("w")!=200:await asyncio.sleep(.3)
            full.add(PORT+1);hits.clear();st=collections.Counter();lat=[];t0=time.monotonic();end=t0+T
            async def cl(c):
                while (a:=time.monotonic())<end:
                    st[await ask(f"s{c}")]+=1
                    if a-t0>T/2: lat.append(time.monotonic()-a)
            await asyncio.gather(*[cl(c) for c in range(8)]);lat.sort()
            print(os.path.basename(R),POL,*FL,f"render on full {DL*1e3:.0f}ms {T:.0f}s",dict(st),"full chat asked",hits[PORT+1],f"2nd half p50 {lat[len(lat)//2]*1e3:.0f} p99 {lat[int(len(lat)*.99)]*1e3:.0f} ms",flush=True)
    finally:p.terminate()
asyncio.run(main())
