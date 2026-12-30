# Five gateways, with stand-ins and with real vLLM

[fault.py](../fault.py) against five gateways, each with two stand-in servers and with two real vLLM servers. It answers two questions: does the test work with any gateway, and do the stand-ins behave like real vLLM?

- **The test works with all five**, without a change to `fault.py`.
- **The stand-ins are close enough to compare settings, but they miss three things** that only real vLLM showed. They are below.

**Each number is one run on a GitHub Actions machine.** So small differences mean nothing, and this is not a ranking. The larger comparison, with two runs per case, is in [results/compare](../results/compare/README.md).

One of two servers is broken for 120 seconds, at 2 requests per second. A request is hit if it failed, was cut off, or got its first token after more than 2 seconds. "Last after 15s" is when the last request that was hit was sent, counted from the start of the fault. "To the end" means that requests were still hit in the last 12 seconds.

## What only real vLLM showed

**1. Envoy's health checks can take a healthy vLLM server out.** By default Envoy keeps the connection of a check open for the next one. vLLM closes a connection after 5 idle seconds (`VLLM_HTTP_TIMEOUT_KEEP_ALIVE`). With a check every 5 seconds, both happen at about the same moment. During a fault the healthy server was then left out again and again, 5 seconds each time, and clients got `no healthy upstream`. That is the setup `reuse` below. The setup `tuned` differs from it in one line, `reuse_connection: false`, and had none of these errors. That a check fails because its connection was just closed is my explanation. I did not record the connections. If you use Envoy with vLLM, set that line, or let more than one check fail before a server is out (I did not test the second one).

**2. `/health` says 200 long before the first answer.** On one kind of CI machine the first token came more than a minute later, on the others after 7 to 10 seconds. The table is below. `/health_generate` did wait for the engine. This is a CPU build with a tiny model, so expect other times on a GPU. But send a new server a real request before it gets traffic.

**3. After a freeze, a real server first has to catch up.** Behind LiteLLM with default settings, 5 and 6 requests that were sent after the end of the freeze still waited more than 2 seconds, up to 9 seconds. With stand-ins there were none. I think the engine first works on requests whose clients have already given up. I did not check that.

vLLM Router and SGLang Router with default settings also had 2 to 3 times as many hits with real vLLM. I do not know why.

## What both showed

- **No gateway noticed a frozen engine quickly with default settings.** nginx, Envoy and LiteLLM kept sending it about half of the requests. The two routers from the vLLM and SGLang projects stop after a few failures, but try the broken server again from time to time.
- **A read timeout does not find a frozen engine.** nginx with a limit of 2 seconds helped when the whole server was frozen, and not at all when only the engine was. vLLM sends status 200 first and the tokens later, so nginx has already passed on the start of the answer and cannot use the other server.
- **Envoy without checks and retries fails half of the requests even when a server is simply gone.** nginx tries the other server by itself, and no request failed.

## Tables

<!-- made by table.py -->

### Only the engine frozen

| Gateway | Setup | Hit, real vLLM | Hit, stand-ins |
| --- | --- | --- | --- |
| LiteLLM | default | 114 of 241, to the end | 103 of 240, to the end |
| LiteLLM | tuned | 5 of 241, last after 4s | 8 of 240, last after 6s |
| vLLM Router | default | 18 of 241, to the end | 7 of 240, last after 96s |
| vLLM Router | tuned | 4 of 241, last after 8s | 2 of 240, last after 1s |
| SGLang Router | default | 10 of 241, to the end | 3 of 240, last after 91s |
| SGLang Router | tuned | 2 of 241, last after 1s | 2 of 240, last after 1s |
| nginx | default | 120 of 241, to the end | 118 of 240, to the end |
| nginx | tuned | 118 of 241, to the end | 118 of 240, to the end |
| Envoy | default | 119 of 241, to the end | 119 of 240, to the end |
| Envoy | tuned | 10 of 241, last after 10s | 5 of 240, last after 5s |
| Envoy | reuse | 57 of 241, last after 106s | 10 of 240, last after 10s |

### Whole server frozen

| Gateway | Setup | Hit, real vLLM | Hit, stand-ins |
| --- | --- | --- | --- |
| LiteLLM | default | 110 of 240, to the end | 118 of 240, to the end |
| LiteLLM | tuned | 4 of 241, last after 8s | 5 of 240, last after 5s |
| vLLM Router | default | 19 of 241, to the end | 8 of 240, to the end |
| vLLM Router | tuned | 4 of 241, last after 10s | 1 of 240, last after 0s |
| SGLang Router | default | 10 of 241, to the end | 3 of 240, last after 91s |
| SGLang Router | tuned | 2 of 240, last after 1s | 2 of 240, last after 1s |
| nginx | default | 121 of 241, to the end | 118 of 240, to the end |
| nginx | tuned | 5 of 240, last after 102s | 5 of 240, last after 102s |
| Envoy | default | 120 of 241, to the end | 118 of 240, to the end |
| Envoy | tuned | 6 of 241, last after 6s | 7 of 240, last after 6s |
| Envoy | reuse | 47 of 241, last after 102s | 6 of 240, last after 5s |

### Server killed

| Gateway | Setup | Hit, real vLLM | Hit, stand-ins |
| --- | --- | --- | --- |
| LiteLLM | default | 9 of 241, last after 90s | 1 of 240, last after 63s |
| LiteLLM | tuned | 0 of 241 | 0 of 240 |
| vLLM Router | default | 3 of 242, last after 2s | 1 of 240, last after 0s |
| vLLM Router | tuned | 2 of 242, last after 1s | 1 of 240, last after 1s |
| SGLang Router | default | 3 of 241, last after 31s | 2 of 240, last after 60s |
| SGLang Router | tuned | 2 of 241, last after 1s | 2 of 240, last after 1s |
| nginx | default | 0 of 241 | 0 of 240 |
| nginx | tuned | 0 of 241 | 0 of 240 |
| Envoy | default | 121 of 242, to the end | 120 of 240, to the end |
| Envoy | tuned | 3 of 241, last after 2s | 2 of 240, last after 1s |
| Envoy | reuse | 50 of 241, to the end | 2 of 240, last after 0s |

### First answer after `/health` said 200

| CPU of the machine | Server starts | Time to the first token |
| --- | --- | --- |
| AMD EPYC 7763 64-Core Processor | 4 | 67.0 to 69.5s |
| INTEL(R) XEON(R) PLATINUM 8573C | 8 | 9.7 to 10.3s |
| AMD EPYC 9V45 96-Core Processor | 6 | 7.3 to 7.8s |
| Intel(R) Xeon(R) 6975P-C | 4 | 7.1 to 7.3s |

After that first answer, 0 of 720 calls to `/health_generate` failed, and the slowest took 0.21s (6 servers, vLLM 0.35.0 and 0.36.0, idle and with 2 requests per second).

<!-- end -->

## Setup

- Gateways: LiteLLM 1.114.2, vLLM Router 0.1.18.1, SGLang Router 0.3.2, nginx 1.24.0, Envoy 1.40.2.
- Real servers: vLLM 0.36.0 for the CPU, in Docker, with SmolLM2-135M and 2 CPU cores each.
- `default`: only the addresses of the two servers are set. For nginx and Envoy also what streaming needs, see the config files.
- `tuned`: a check every 5 seconds that makes the engine work, with a limit of 5 seconds. For LiteLLM this is [gateway-checks.yaml](../gateway-checks.yaml), for the others `/health_generate`. The free version of nginx has no such checks, so it gets a limit of 2 seconds of silence instead.
- `reuse`: like `tuned`, but Envoy keeps the connection of its checks, which is its default.
- "Only the engine frozen" stops the `EngineCore` process with `SIGSTOP`. "Whole server frozen" is `docker pause`, and "server killed" is `docker kill`.

Run it with [run.sh](run.sh) or with the [workflow](../.github/workflows/gateways.yml). [table.py](table.py) makes the tables from the raw data in `results/`.

The runs are [52744042192](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52744042192), [52753594444](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52753594444) for `reuse`, and [52744049916](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52744049916) for `results/first-answer/`, made by [health-generate.sh](health-generate.sh).

**I threw away one earlier run**, [52707340634](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52707340634). It did not check that the servers had given a first answer before the fault began, and its Envoy setup still reused connections. In it, SGLang Router with `/health_generate` sent every request to the frozen server for about 16 seconds, in two of three faults. A server that was not ready can explain the first of these, but not the second. It did not happen again.
