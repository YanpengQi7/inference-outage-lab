"""kv_aware with affinity TTL: 4 workers; A is full and is asked every 200 ms by its own session. Count /render calls caused by 200 turns of a session bound to an idle worker. args: router port render_delay_ms"""
import asyncio,subprocess,sys,collections,os,time
import aiohttp
from aiohttp import web
R,PORT,DL=sys.argv[1],int(sys.argv[2]),float(sys.argv[3])/1000
MSG="The engine is currently busy and cannot accept new requests. Please try again later or on a different instance."
full=set();chat_h=collections.Counter();rend=collections.Counter()
async def engine(port):
    async def chat(r):
        b=await r.json();u=b["messages"][0]["content"];chat_h[(u,port)]+=1
        if port in full: return web.json_response({"error":{"message":MSG,"code":503}},status=503)
        return web.json_response({"id":"x","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":str(port)},"finish_reason":"stop"}]})
    async def render(r):
        b=await r.json();rend[b["messages"][0]["content"]]+=1;await asyncio.sleep(DL);return web.json_response({"token_ids":list(range(64)),"features":None})
    async def ok(r): return web.json_response({"object":"list","data":[{"id":"m","object":"model"}]})
    app=web.Application();app.add_routes([web.get("/health",ok),web.get("/v1/models",ok),web.post("/v1/chat/completions/render",render),web.post("/v1/chat/completions",chat)])
    rn=web.AppRunner(app);await rn.setup();await web.TCPSite(rn,"127.0.0.1",port).start()
async def main():
    for i in range(4): await engine(PORT+1+i)
    p=subprocess.Popen([R,"--host","127.0.0.1","--port",str(PORT),"--prometheus-port",str(PORT+9),"--policy","kv_aware","--kv-aware-session-affinity-ttl-secs","1800","--worker-urls",*[f"http://127.0.0.1:{PORT+1+i}" for i in range(4)]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with aiohttp.ClientSession() as s:
            async def ask(sid):
                try:
                    async with s.post(f"http://127.0.0.1:{PORT}/v1/chat/completions",json={"model":"m","messages":[{"role":"user","content":sid}]},headers={"x-session-id":sid}) as r:
                        j=await r.json(content_type=None);return int(j["choices"][0]["message"]["content"]) if r.status==200 else 0
                except (aiohttp.ClientError,ValueError): return 0
            while not await ask("w"): await asyncio.sleep(.3)
            home={f"s{i}":await ask(f"s{i}") for i in range(40)}
            a="s0";A=home[a];b=next(x for x in home if home[x]!=A);full.add(A);rend.clear();chat_h.clear()
            stop=[False]
            async def poke():
                while not stop[0]: await ask(a);await asyncio.sleep(.2)
            t=asyncio.create_task(poke());await asyncio.sleep(.5);rend.clear();lat=[]
            for _ in range(200):
                q=time.monotonic();await ask(b);lat.append(time.monotonic()-q);await asyncio.sleep(.01)
            n=rend[b];stop[0]=True;await t;lat.sort()
            print(os.path.basename(R),f"render delay {DL*1e3:.0f} ms | 200 turns of a session bound to an idle worker: /render calls {n}, p50 {lat[100]*1e3:.0f} ms p99 {lat[197]*1e3:.0f} ms | chat on bound worker {chat_h[(b,home[b])]}",flush=True)
    finally: p.terminate()
asyncio.run(main())
