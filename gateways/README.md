# Five gateways, with stand-ins and with real vLLM

[fault.py](../fault.py) against five gateways, each with two stand-in servers and with two real vLLM servers. It answers two questions: does the test work with any gateway, and do the stand-ins behave like real vLLM?

- **The test works with all five**, without a change to `fault.py`.
- **The stand-ins are close enough to compare settings, but they miss three things** that only real vLLM showed. They are below.

**Each number is one run on a GitHub Actions machine, except four Envoy setups with real vLLM: `tuned` and `reuse` ran 6 times, `reuse-keepalive` and `reuse-2-checks` 5 times.** For these the tables show the lowest and the highest result. Small differences mean nothing, and this is not a ranking. The larger comparison, with two runs per case, is in [results/compare](../results/compare/README.md).

One of two servers is broken for 120 seconds, at 2 requests per second. A request is hit if it failed, was cut off, or got its first token after more than 2 seconds. "Last after 15s" is when the last request that was hit was sent, counted from the start of the fault. "To the end" means that requests were still hit in the last 12 seconds.

## What only real vLLM showed

**1. Envoy's health checks can take a healthy vLLM server out.** By default Envoy keeps the connection of a check open for the next one. vLLM closes a connection after 5 idle seconds (`VLLM_HTTP_TIMEOUT_KEEP_ALIVE`). With a check every 5 seconds, the next check goes out just as vLLM closes the connection, and fails. If one failed check is enough, the healthy server is out until the next check. When the other server is broken, clients then get `no healthy upstream`.

I ran this with real vLLM in four setups, 5 or 6 runs of each. The other three each change one setting of `reuse`:

| Setup | Requests hit, engine frozen | Server frozen | Server killed |
| --- | --- | --- | --- |
| `reuse`: Envoy's default connection reuse | 27 to 76 | 10 to 47 | 23 to 50 |
| `tuned`: with `reuse_connection: false` | 6 to 10 | 6 to 9 | 1 to 6 |
| `reuse-keepalive`: like `reuse`, but vLLM waits 75 seconds | 5 to 8 | 6 to 8 | 2 to 4 |
| `reuse-2-checks`: like `reuse`, but out after 2 failed checks | 15 to 17 | 16 to 18 | 7 to 9 |

Envoy's log shows the cause. In `reuse`, 63 of 225 checks on a connection that had been used before failed, all of them 4.999 to 5.003 seconds after its last answer. With 75 seconds, 0 of 526 failed. The connections went through Docker's port forwarding.

So with Envoy and vLLM, do one of these: set `reuse_connection: false` (Envoy Gateway 1.10 calls it `disableConnectionReuse`), make vLLM's timeout clearly longer than the interval, or allow 2 failed checks. The last one never took the healthy server out here, but a frozen server stays in for one more check, so more requests are hit. I only tested an interval of 5 seconds.

[On an RTX 5080 without Docker](../results/gpu-5080/README.md#2-envoy) it was the same cause, but much rarer: the healthy server was taken out in 2 of 5 runs of `reuse`, once each, and in 0 of 5 of `tuned`. So a short test can miss it.

Normal requests can hit the same moment: see [llm-d-router #6044](https://github.com/llm-d/llm-d-router/issues/6044). That is not my measurement.

**2. `/health` says 200 long before the first answer.** On one kind of CI machine the first token came about a minute later (59 to 70 seconds), on the others after 7 to 10 seconds. The table is below. `/health_generate` did wait for the engine. This is a CPU build with a tiny model. [On an RTX 5080](../results/gpu-5080/README.md#3-first-answer-after-a-start) the first token came after 18 to 20 ms. But send a new server a real request before it gets traffic.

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
| Envoy | tuned | **6 runs:** 6 to 10, last after 6 to 10s | 5 of 240, last after 5s |
| Envoy | reuse | **6 runs:** 27 to 76, last after 56 to 120s | 10 of 240, last after 10s |
| Envoy | reuse-keepalive | **5 runs:** 5 to 8, last after 4 to 6s | not run |
| Envoy | reuse-2-checks | **5 runs:** 15 to 17, last after 14 to 16s | not run |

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
| Envoy | tuned | **6 runs:** 6 to 9, last after 6 to 8s | 7 of 240, last after 6s |
| Envoy | reuse | **6 runs:** 10 to 47, last after 74 to 120s | 6 of 240, last after 5s |
| Envoy | reuse-keepalive | **5 runs:** 6 to 8, last after 6 to 7s | not run |
| Envoy | reuse-2-checks | **5 runs:** 16 to 18, last after 16 to 18s | not run |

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
| Envoy | tuned | **6 runs:** 1 to 6, last after 0 to 5s | 2 of 240, last after 1s |
| Envoy | reuse | **6 runs:** 23 to 50, last after 70 to 118s, and 1 before the fault | 2 of 240, last after 0s |
| Envoy | reuse-keepalive | **5 runs:** 2 to 4, last after 1 to 3s | not run |
| Envoy | reuse-2-checks | **5 runs:** 7 to 9, last after 6 to 76s | not run |

### Envoy's checks on a connection that was used before

| Setup | Passed | Failed | Idle time before a failed check |
| --- | --- | --- | --- |
| tuned | 0 | 0 | none |
| reuse | 162 | 63 | 4.999 to 5.003s |
| reuse-keepalive | 526 | 0 | none |
| reuse-2-checks | 143 | 56 | 4.999 to 5.002s |

### First answer after `/health` said 200

| CPU of the machine | Server starts | Time to the first token |
| --- | --- | --- |
| AMD EPYC 7763 64-Core Processor | 28 | 58.8 to 70.2s |
| INTEL(R) XEON(R) PLATINUM 8573C | 16 | 9.7 to 10.3s |
| AMD EPYC 9V45 96-Core Processor | 14 | 7.2 to 8.7s |
| Intel(R) Xeon(R) 6975P-C | 4 | 7.1 to 7.3s |

After that first answer, 0 of 720 calls to `/health_generate` failed, and the slowest took 0.21s (6 servers, vLLM 0.35.0 and 0.36.0, idle and with 2 requests per second).

<!-- end -->

## Setup

- Gateways: LiteLLM 1.114.2, vLLM Router 0.1.18.1, SGLang Router 0.3.2, nginx 1.24.0, Envoy 1.40.2.
- Real servers: vLLM 0.36.0 for the CPU, in Docker, with SmolLM2-135M and 2 CPU cores each.
- `default`: only the addresses of the two servers are set. For nginx and Envoy also what streaming needs, see the config files.
- `tuned`: a check every 5 seconds that makes the engine work, with a limit of 5 seconds. For LiteLLM this is [gateway-checks.yaml](../gateway-checks.yaml), for the others `/health_generate`. The free version of nginx has no such checks, so it gets a limit of 2 seconds of silence instead.
- `reuse`, `reuse-keepalive`, `reuse-2-checks`: see above. Their 5 repeats ran on 5 machines, one after the other on each, in random order.
- "Only the engine frozen" stops the `EngineCore` process with `SIGSTOP`. "Whole server frozen" is `docker pause`, and "server killed" is `docker kill`.

Run it with [run.sh](run.sh) or with the [workflow](../.github/workflows/gateways.yml). [table.py](table.py) makes the tables from the raw data in `results/`.

The runs are [52744042192](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52744042192), [52753594444](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52753594444) for the first run of `reuse`, [52788489408](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52788489408) for the 5 repeats of the four Envoy setups, and [52744049916](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52744049916) for `results/first-answer/`, made by [health-generate.sh](health-generate.sh).

**I threw away one earlier run**, [52707340634](https://github.com/YanpengQi7/inference-outage-lab/actions/runs/52707340634). It did not check that the servers had given a first answer before the fault began, and its Envoy setup still reused connections. In it, SGLang Router with `/health_generate` sent every request to the frozen server for about 16 seconds, in two of three faults. A server that was not ready can explain the first of these, but not the second. It did not happen again.
