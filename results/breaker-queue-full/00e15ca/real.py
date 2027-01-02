"""Router in front of two real vLLM servers (--max-num-seqs 1 --max-num-queued-reqs 2).
args: router port policy engine1 engine2
burst: 64 requests at once, then wait until the engines are idle, then 20 short requests.
one-full: requests sent directly to engine 1 keep its queue full; 100 short requests go through the router."""
import asyncio,collections,os,subprocess,sys
import aiohttp
R,P,POL,E1,E2=sys.argv[1],int(sys.argv[2]),sys.argv[3],sys.argv[4],sys.argv[5]
B=f"http://127.0.0.1:{P}"
def body(path,n,stream=False):
    b={"model":"m","ignore_eos":True,"stream":stream}
    if path.endswith("responses"): return {"model":"m","input":"w1 w2","max_output_tokens":n,"ignore_eos":True}
    return b|{"max_tokens":n,"messages":[{"role":"user","content":"w1 w2"}]}
async def main():
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
        async def ask(base,path,n,stream=False,sid="a"):
            try:
                async with s.post(base+path,json=body(path,n,stream),headers={"x-session-id":sid}) as r:
                    t=await r.text();return r.status,t
            except aiohttp.ClientError as e:return 0,str(e)
        async def metric(base,key):
            async with s.get(base+"/metrics") as r:return sum(float(l.rsplit(" ",1)[1]) for l in (await r.text()).splitlines() if l.startswith(key))
        async def idle():
            while sum([await metric(e,"vllm:num_requests_running")+await metric(e,"vllm:num_requests_waiting{") for e in(E1,E2)])>0:await asyncio.sleep(.3)
        async def with_router(f):
            p=subprocess.Popen([R,"--host","127.0.0.1","--port",str(P),"--prometheus-port",str(P+1),"--policy",POL,"--worker-urls",E1,E2],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                while (await ask(B,"/v1/chat/completions",1))[0]!=200:await asyncio.sleep(.5)
                await f()
            finally:p.terminate();p.wait()
        def show(x):return dict(collections.Counter(c for c,_ in x))
        for path,stream in(("/v1/chat/completions",False),("/v1/chat/completions",True),("/v1/responses",False)):
            async def burst():
                a=await asyncio.gather(*[ask(B,path,600,stream,str(i)) for i in range(64)])
                await idle()
                c=[await ask(B,"/v1/chat/completions",1,sid=str(i)) for i in range(20)]
                d=[await ask(B,"/v1/responses",1,sid=str(i)) for i in range(20)]
                print(os.path.basename(R),POL,f"burst on {path} stream={stream}:",show(a),"| engines idle again: chat",show(c),"responses",show(d),flush=True)
                if os.environ.get("SHOW"):print(next((t for c,t in a if c==503),None))
            await with_router(burst)
        async def one_full():
            stop=[False];direct=collections.Counter()
            async def load():
                while not stop[0]:direct[(await ask(E1,"/v1/chat/completions",400))[0]]+=1;await asyncio.sleep(.01)
            ts=[asyncio.create_task(load()) for _ in range(12)];await asyncio.sleep(2)
            x=[await ask(B,"/v1/chat/completions",1,sid=str(i)) for i in range(100)]
            async with s.get(f"http://127.0.0.1:{P+1}/metrics") as r:m=await r.text()
            stop[0]=True;await asyncio.gather(*ts);await idle()
            cb=[l for l in m.splitlines() if "cb_" in l and "outcome" in l and "failure" in l]
            print(os.path.basename(R),POL,"engine 1 full, 100 requests:",show(x),"| direct load:",dict(direct),"|",cb,flush=True)
        await with_router(one_full)
asyncio.run(main())
