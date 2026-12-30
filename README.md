# inference-outage-lab

What do users see when one of your model servers breaks? And why is a server that hangs worse than one that dies?

This lab puts two [vLLM](https://github.com/vllm-project/vllm) replicas behind a [LiteLLM](https://github.com/BerriAI/litellm) gateway or a Kubernetes Service, breaks one of them under load, and records what each client got. It is for people who run vLLM and have to choose health checks, gateway settings and alerts.

**You can also use it on your own setup:** [test your gateway](#test-your-own-gateway) without a GPU, or copy the [Prometheus alert rules](slo/README.md) for a vLLM server that hangs.

| What breaks (1 of 2 replicas) | In front of it | What clients saw | With one setting changed |
| --- | --- | --- | --- |
| The engine freezes, its API server still answers | Kubernetes, `/health` as the readiness probe | 58, 58 of 120 failed, all with status 200 | `/health_generate` as a fast readiness probe: 8, 3 failed |
| The whole server freezes | LiteLLM, light load | 28, 29 of 60 waited over 1s, up to 15.2s | 2s timeout and 2 retries: 16, 14 waited, up to 4.1s, and 2, 2 failed |
| The server is killed | LiteLLM, light load | 2, 2 of 60 failed, nobody waited over 1s | |
| The server is killed, and the other one refuses extra work | LiteLLM, 14 requests per second | 24, 24 of 252 answered | `disable_cooldowns: true`: 98, 98 answered |

Two runs per case, and both numbers are shown. **It is a lab, not production:** these are real vLLM servers, but with small models on one Mac. See [Limits](#limits).

**Try it.** This needs [uv](https://docs.astral.sh/uv/) and about 5 minutes, but no GPU, vLLM or model:

```sh
git clone https://github.com/YanpengQi7/inference-outage-lab && cd inference-outage-lab
uv run demo.py
```

It repeats the three LiteLLM rows with the real gateway and real signals, and also [freezes only the engine](#only-the-engine-frozen-behind-the-gateway). Only the two model servers are replaced, by [a small script](standin.py). On my Mac 29 of 60 requests waited when a server froze, and 30 of 252 were answered with cooldown on, against 102 with it off. GitHub Actions runs it on every push. To use real vLLM servers, see [Run it](#run-it).

## Test your own gateway

`fault.py` works with any gateway that has an OpenAI-compatible API. It needs Python 3.10 or later and no packages.

1. Give your gateway two servers for one model: `http://127.0.0.1:8101/v1` and `http://127.0.0.1:8102/v1`. For LiteLLM, [gateway.yaml](gateway.yaml) already does this.
2. Run this. It starts two stand-in servers on those ports, waits for your gateway, and breaks one of them in three ways, for a minute each:

   ```sh
   python fault.py --gateway http://127.0.0.1:4000 --model m
   ```

3. Read the table. This one is from GitHub Actions, for LiteLLM 1.114.2 with default settings, one run:

   | Fault | Requests | Failed or cut | Answered, first token after 2s or more | Hit | Last hit |
   | --- | --- | --- | --- | --- | --- |
   | server killed | 240 | 2 | 0 | 0.8% | after 7s |
   | whole server frozen | 240 | 61 | 53 | 47.5% | until it ended |
   | only the engine frozen | 240 | 61 | 58 | 49.6% | until it ended |

"Until it ended" means that the gateway never stopped using the broken server. With [background health checks](gateway-checks.yaml) every 5 seconds, 12 of 240 requests were hit in the last case, and none later than 6 seconds after the freeze.

- If the gateway wants a key, set `GATEWAY_KEY`. If it runs in a container, add `--host 0.0.0.0` and use the address of your machine.
- If the gateway checks its servers only once a minute, use `--fault-seconds 240`.
- `--max-hit 5` exits with 1 if a fault hits more than 5% of the requests. So you can run this in CI and notice when a new version or setting makes it worse.

**With your own model servers**, in a test system, give the command that breaks one of them and the command that repairs it. `docker pause vllm-1` and `docker unpause vllm-1` freeze a whole server. This freezes only the engine of a pod:

```sh
python fault.py --gateway https://gateway.test --model my-model \
  --break "kubectl exec vllm-0 -- sh -c 'kill -STOP \$(grep -l [E]ngineCore /proc/[0-9]*/cmdline | cut -d/ -f3)'" \
  --fix   "kubectl exec vllm-0 -- sh -c 'kill -CONT \$(grep -l [E]ngineCore /proc/[0-9]*/cmdline | cut -d/ -f3)'"
```

The `--fix` command also runs if you stop the test early. GitHub Actions tests `fault.py` with LiteLLM, with the stand-ins and with own commands.

**It also ran against LiteLLM, vLLM Router, SGLang Router, nginx and Envoy, with stand-ins and with real vLLM 0.36.0**, on CI machines, mostly once per case: [tables and settings](gateways/README.md). Two results from there:

- Envoy with a health check every 5 seconds took a healthy vLLM server out again and again. It reuses the connection of the check, and vLLM closes that after 5 idle seconds. With an engine frozen, 27 to 76 of about 240 requests were hit in 6 runs. With `reuse_connection: false` it was 6 to 10, also in 6 runs.
- `/health` said 200 up to 70 seconds before the first token of a new server. Send a real request before you send traffic.

[On a real GPU](results/gpu-5080/README.md), one RTX 5080, both were milder. Envoy took the healthy server out in 2 of 5 runs, once each, and in 0 of 5 with `reuse_connection: false`. The first token came 18 to 20 ms after `/health` said 200.

Did you test a gateway that is not in this README? [Send me the table](https://github.com/YanpengQi7/inference-outage-lab/issues/new?template=gateway-result.yml), good or bad.

## The two main findings

**1. `/health` said 200 while about half of all requests failed, also with status 200.** I froze the engine of one replica on Kubernetes. Its API server still answered, so it kept getting traffic. In the first minute 58 of 120 requests failed, in both runs. With a fast `/health_generate` readiness check, 8 and 3 failed. [Details](#does-kubernetes-notice)

**2. The gateway removed the last healthy replica.** I killed one replica at 14 requests per second, more than the other one could carry. The other one refused the extra work, and LiteLLM took it out of use for that. In 18 seconds, 24 of 252 requests were answered, in both runs. With cooldown off it was 98. [Details](#two-safety-features-that-work-against-each-other)

![Share of requests that failed. Engine frozen on Kubernetes: 48% with /health for readiness, 5% with /health_generate. Replica killed behind LiteLLM: 90% with cooldown on, 61% with cooldown off.](chart.svg)

What came out of it, as of 2026-12-29:

- AIBrix [PR #3990](https://github.com/vllm-project/aibrix/pull/3990), merged: its deployment guide now shows `/health_generate` as a readiness check.
- LiteLLM [PR #61165](https://github.com/BerriAI/litellm/pull/61165), open: keep the last working replica in use. I reported the problem in [#60738](https://github.com/BerriAI/litellm/issues/60738).
- vLLM Router [PR #852](https://github.com/vllm-project/router/pull/852), open: send requests with the same prompt to the same server again, with a default vLLM.
- llm-d [PR #3389](https://github.com/llm-d/llm-d/pull/3389), open: add `/health_generate` to its readiness guide.

All tables below can be rebuilt from the raw data in this repo, without a GPU. See [Check the numbers](#check-the-numbers).

## With spare capacity

Light load: 4 requests per second, about 100 tokens each.

| Fault on 1 of 2 replicas, for 15s | Requests sent during the fault | Failed | Waited over 1s | Longest wait for the first token |
| --- | --- | --- | --- | --- |
| Killed | 60, 60 | 2, 2 | 0, 0 | under 1s |
| Frozen (connects, never answers) | 60, 60 | 0, 0 | 28, 29 | 15.2s, 15.1s |
| Frozen, with a 2s timeout and 2 retries | 60, 60 | 2, 2 | 16, 14 | 4.1s, 4.1s |

Each case was run twice, and both numbers are shown.

**A frozen replica is worse than a dead one.** When a replica was killed, the gateway moved away from it within about 3 seconds. When it was frozen, the gateway kept sending it about half of the requests until it came back. In one run where the freeze lasted 36 seconds, 12 of 144 requests failed because the client gave up after 30 seconds.

**A short timeout helps a lot, but it is not a full fix.** The longest wait fell from 15s to 4s. The gateway still tried the frozen replica again and again.

**Healthy does not mean fast.** After the killed replica was started again, about 10 requests waited 1 to 6 seconds for their first token, even though `/health` had already returned 200.

**One answer was cut off in each kill run.** The request that was running on the killed replica stopped half way. The gateway cannot retry it, because the user has already seen part of the answer.

### Only the engine frozen, behind the gateway

**These runs use stand-in servers, not vLLM.** The gateway and `SIGSTOP` are real. The stand-in copies what the real servers did in the Kubernetes runs: its API server answers `/health` with 200 and starts each answer with status 200, but no token comes. Light load, 4 requests per second, and the engine of one replica is frozen for 15 seconds.

| Gateway | Requests during the freeze | Failed | Waited over 1s | Longest wait for the first token |
| --- | --- | --- | --- | --- |
| Default | 60, 60 | 0, 0 | 27, 30 | 14.8s, 15.0s |
| 2s timeout, 2 retries | 60, 60 | 0, 6 | 19, 13 | 4.1s, 4.1s |

**With its default settings, the gateway did not notice.** No request failed, so it kept sending the stuck replica about half of them, and they waited until the freeze ended. `/health` of that replica was 200 at the start and the end of the freeze.

**A `stream_timeout` works here too.** It counts the time without a token, not only the time without an answer, so the gateway could try the other replica even after a status 200. It still sent some requests to the stuck one.

With real vLLM behind LiteLLM I have one longer run per setting, on a CI machine: [gateways/README.md](gateways/README.md). With default settings about half of the requests were hit there too, until the freeze ended. That run used `fault.py`. `lab.py --fault engine` looks for the same `EngineCore` process, but I have not run it on real vLLM.

## Four gateways, one frozen engine

**These runs use stand-in servers too.** The engine of one of two replicas is frozen for 4 minutes, at 4 requests per second: about 960 requests. A request is hit if it failed, or if its first token took more than 2 seconds. Each case was run twice, with different prompts and with the same long system prompt.

| Gateway | Hit, default settings | Hit, with a check that runs the engine |
| --- | --- | --- |
| LiteLLM | 460 to 508 | 11 to 19 |
| production-stack router | 476 | 11 to 13 |
| SGLang Router, different prompts | 22 | 1 |
| SGLang Router, same system prompt | 567 | 64 |
| vLLM Router | 22 to 23 | 1 to 2 |

**A check that makes the engine work helped every gateway, and none of them had one on in this setup.** For vLLM Router and SGLang Router it is `/health_generate` instead of `/health`. LiteLLM has background health checks with routing. The production-stack router can send test requests to a fixed list of servers, and here it could also try another server. On Kubernetes it can use readiness probes, which I did not test. All checks ran every 5 seconds.

**Sending the same prompts to the same server can make a fault bigger.** With one long system prompt for all requests, SGLang Router sent most of them to the replica that was frozen.

**The low numbers of vLLM Router come from a bug.** It also wants to send the same prompts to the same server, but that did not work with a default vLLM from 0.32 on ([issue #851](https://github.com/vllm-project/router/issues/851), [fix](https://github.com/vllm-project/router/pull/852)). In front of real vLLM 0.36.0, one run each, 8 requests were hit with the bug. With the fix it was 499, and 65 with the better check.

This is not a ranking. The other faults, the runs with real vLLM and the exact settings are in [results/compare](results/compare/README.md).

## Near full load

Here each replica runs at most 4 requests at once, and each answer is 200 tokens. I measured the capacity with `capacity.py`: about 8 requests per second for both replicas, and 5.6 for one alone. One replica is broken for 20 seconds. Each run sends requests for 60 seconds, and each case was run twice.

| Load | Fault | Gateway | Failed or cut off | Answered, but waited over 5s |
| --- | --- | --- | --- | --- |
| 5/s (300 requests) | Killed | default | 2, 7 | 0, 0 |
| 7/s (420 requests) | None | default | 0, 0 | 0, 0 |
| 7/s | Killed | default | 9, 7 | 83, 168 |
| 7/s | Killed | 2s timeout, 2 retries | 43, 45 | 14, 20 |
| 7/s | Killed | 2s timeout, no retries | 67, 73 | 0, 0 |
| 7/s | Frozen | default | 1, 0 | 163, 181 |
| 7/s | Frozen | 2s timeout, 2 retries | 27, 26 | 18, 15 |

**Spare capacity decides how bad it gets.** At 5 requests per second, one replica could carry the load and few users noticed. At 7 it could not, and a queue built up.

**The slow period lasts longer than the outage.** The killed replica was healthy again after about 13 seconds of startup. Requests sent 2 to 17 seconds later still waited a median of 4.0s and 7.6s for the first token. Without a fault it was 0.12s.

**At full load, a timeout is a trade.** It turns long waits into errors. That can be the right choice, but it does not add capacity.

**I expected retries to make things worse. They did not.** With the same timeout, removing the 2 retries raised the errors from 43 and 45 to 67 and 73. This is a small test, and it does not show that retries are safe in a bigger system.

## Refusing extra work early

vLLM can refuse new requests with a 503 when it is full (`--max-num-queued-reqs`). Here each replica runs 4 requests and lets 4 more wait. One replica is killed for 20 seconds. Each case was run twice.

At 7 requests per second (420 requests):

| Setup | Failed or cut off | Answered, but waited over 5s | 95% of answers started within |
| --- | --- | --- | --- |
| No limit | 9, 7 | 83, 168 | 6.1s, 11.0s |
| 2s timeout, 2 retries | 43, 45 | 14, 20 | 4.0s, 5.4s |
| Limit of 8 per replica | 63, 63 | 4, 6 | 1.0s, 1.0s |

**A limit keeps the accepted requests fast.** Half of the refused requests got their error within 0.04s, so the client can try something else. Without a fault, the limit refused nothing.

**You can estimate the failures before the outage.** 7 requests per second come in and one replica can finish 5.6, so 1.4 per second have nowhere to go. The replica was gone for about 33 seconds, which makes about 46. The runs had 46 and 47 failures in that time.

### Two safety features that work against each other

LiteLLM stops using a replica for 5 seconds when more than half of its requests fail. That is a good way to avoid a broken replica. But a full replica that refuses extra work also returns errors.

At 7 requests per second the errors stayed under half, and nothing went wrong. At 14, with one replica gone, the other had to refuse more than half. In the 18 seconds from 2s after the fault until its end:

| Gateway | Answered, of 252 | Per second | Longest time with no answer |
| --- | --- | --- | --- |
| Default | 24, 24 | 1.3 | 4.9s, 4.9s |
| `disable_cooldowns: true` | 98, 98 | 5.4 | 0.7s, 0.3s |

**The gateway took the last healthy replica out of use, because it was protecting itself.** Clients got "No deployments available". With cooldown off, the same replica answered 4 times as many requests.

Turning cooldown off has a cost: the gateway keeps trying the dead replica, and requests fail there too. If you use both features, test them together above your real capacity.

## Does Kubernetes notice?

Here two CPU vLLM replicas run on Kubernetes behind a plain Service, with no gateway. Load is light: 2 requests per second, 20 tokens each. Ten seconds in, one replica is frozen and stays frozen. The client gives up after 30 seconds.

There are two faults. "Engine" freezes only the process that runs the model, so the API server still answers. "Whole pod" freezes every vLLM process in the pod.

| Fault | Probes | Out of the Service after | Container restarted after | Failed, of about 120 sent in the first 60s |
| --- | --- | --- | --- | --- |
| Whole pod | `/health` for both | 15s, 15s | 59s, 59s | 11, 14 |
| Engine | `/health` for both | never, never | never, never | 58, 58 |
| Engine | `/health_generate` for readiness, slow | 64s, 64s | never, never | 56, 52 |
| Engine | `/health_generate` for readiness, fast | 7s, 7s | never, never | 8, 3 |
| Engine | `/health_generate` for both, fast | 7s, 7s | 37s, 37s | 5, 7 |

Each case was run twice. "Never" means not before the run ended, 60 to 130 seconds after the fault. The first two probe setups follow the examples in the vLLM Kubernetes guide. "Slow" is a 20s limit, checked every 10s, 3 failures. "Fast" is a 2s limit, checked every 3s, 2 failures. The exact settings are in `k8s/run.py`.

**`/health` does not see a stuck engine.** The API server was alive and said it was healthy, so Kubernetes kept sending the broken replica about half of the requests, and they all failed.

**The failed requests had status 200.** With a stuck engine, vLLM sent the headers and then no tokens. An alert that only counts 5xx errors would miss this. Watch the time to the first token, or the client timeouts.

**`/health_generate` works, but its settings decide how fast.** It asks the engine to do real work. With the slow settings it took about a minute to act.

**Readiness alone does not repair anything.** The stuck pod got no more traffic, but it was never restarted, so half of the capacity stayed gone. With `/health_generate` as the liveness probe too, the replica was back in the Service after 52 and 56 seconds.

**The fast probes did not remove busy replicas.** I also sent 30 requests per second with no fault, far more than the replicas can handle. About 72% of requests timed out, with the fast probes and with `/health` alike. No pod was removed or restarted.

Be careful with `/health_generate` as a liveness probe. The vLLM guide advises against it, because it also fails while the engine sleeps. It can also restart a replica that is slow for another reason. I only tested one kind of overload.

### Which check notices what

One vLLM 0.35.0 server on a Mac, three tries per state, all with the same result. Each check had 5 seconds.

| State | `/health` | `/v1/models` | `/health_generate` | Ask for one token |
|---|---|---|---|---|
| Healthy, idle or busy | 200 | 200 | 200 | 200 |
| Too much traffic | 200 | 200 | 200 | no answer |
| Engine frozen, idle or busy | 200 | 200 | **503** | **no answer** |
| Whole server frozen | no answer | no answer | no answer | no answer |

Asking for a token also fails when the server is only overloaded, so it could remove a pod that is just busy. `/health_generate` has its own blind spot: a busy engine only answers that it is busy, so a scheduler that runs without serving anyone should still pass. I read that in the code and did not test it.

The script is `slo/probes.py` and the answers are in `slo/recorded/probes.jsonl`.

## Alerts that notice a stuck engine

While its engine was frozen, a vLLM server reported `/health` 200, no waiting requests and only 2xx responses. It looked idle. Common alerts on 5xx errors, slow first tokens and long queues stayed silent. The one on slow first tokens fired only after the fault was over.

[slo/](slo/README.md) has an SLO, alert rules that find this fault in about a minute, and ten recordings from a real server to test them with. The three alerts for a broken replica stayed quiet when the KV cache was full, when prompts were very long, and when traffic stopped. [slo/DESIGN.md](slo/DESIGN.md) explains the choices: which probes to use, when to restart, and what to do when the page arrives.

## What was known before

vLLM users have reported this before. [vLLM issue #36960](https://github.com/vllm-project/vllm/issues/36960) (March 2026) describes a GPU fault in production: inference failed, `/health` still returned 200, and Kubernetes kept sending traffic to the broken pod. The issue was closed for inactivity. vLLM later added `/health_generate` in [PR #60505](https://github.com/vllm-project/vllm/pull/60505), and its [Kubernetes guide](https://github.com/vllm-project/vllm/blob/v0.35.0/docs/deployment/k8s.md#generation-readiness-probe) says that `/health` only checks that the server processes are alive.

Two other projects from December 2026 measure nearby things. I read their results and did not run them. [router-faults](https://github.com/axm0/router-faults) breaks one of four vLLM servers behind vLLM Router and SMG, with a 7B model and one GPU per server. [vllm-fault-injection](https://github.com/oladri-renuka/vllm-fault-injection) breaks a single vLLM server on an H100 in 21 ways, with no gateway.

This lab adds measurements: how many client requests fail, how fast each probe setting acts, and alert rules with recordings to test them on.

A [study of 156 serious incidents](https://arxiv.org/abs/2511.07424) in Microsoft's LLM serving, from April to June 2025, puts about 60% of them (94) down to the inference engine. About 40% of those were timeouts. The paper links these timeouts to long-running requests. It does not say how often an engine freezes, so it does not show how common the fault in this lab is.

## Limits

- **Few runs.** Two per case. The direction was the same both times, but the exact numbers moved a lot. This is too little for error bars.
- **Evenly spaced requests.** The load script sends one request every 1/rate seconds. Real traffic comes in bursts, which fill a queue sooner.
- **One GPU for both replicas.** The gateway runs used one Apple M5 Pro laptop, except for some runs of the comparison, which used one RTX 5080. Because the GPU is shared, the replica that is left gets about 40% faster when the other one breaks. With separate GPUs it would not, so the near-full-load results are probably too kind.
- **Very small models.** Qwen3-0.6B (4-bit) behind the gateway. SmolLM2-135M on the CPU, on one k3s node in a virtual machine, for the Kubernetes runs.
- **Not a real GPU hang.** A frozen replica is a process stopped with `SIGSTOP`. A real GPU hang may look different.
- **Mostly one gateway.** Apart from the comparison of four gateways, only LiteLLM 1.114.2 with its default routing, and vLLM 0.35.0 with vllm-metal 0.35.0.
- **Small batches.** The near-full-load runs allow 4 requests at once per replica, far below vLLM's default.
- **The killed-replica runs at 7 requests per second end too early.** At 60 seconds, requests still waited longer than normal for their first token. I did not measure how long the full recovery takes.
- **The engine-only freeze mostly used stand-ins behind a gateway.** With real vLLM I ran it once per case: behind vLLM Router and SGLang Router, and on small CI machines also behind LiteLLM, nginx and Envoy.
- One extra run was started again because a replica did not become ready within 180 seconds. I did not find the cause.
- The numbers show how the system behaves. They are not a speed benchmark.

## Check the numbers

```sh
python rebuild.py --promtool /path/to/promtool
```

This rebuilds every table with measurements, here and in `slo/DESIGN.md`, from the raw data and compares it with the text. It also checks the main numbers in the sentences, redraws the chart, and replays the alert rules. It needs Python and `promtool`, which comes with Prometheus. It does not need vLLM, a gateway or a GPU. GitHub Actions runs it on every push.

Some numbers cannot be rebuilt, because I did not save the data:

- The capacity of about 8 and 5.6 requests per second, and what I worked out from it: the 1.4 per second with nowhere to go, the estimate of about 46 failures, and the "about 40% faster" above. `capacity.py` can now save its result with `--out`.
- The startup time of about 13 seconds after a kill, and the 36 seconds of the one long freeze.
- The `/health` answers of the replica whose engine was frozen behind the gateway. `lab.py` only prints them.
- The one live run with Prometheus in `slo/DESIGN.md` (61, 91 and 48 seconds).

The old files in `results/` also do not say when the fault began and ended, how many slots a replica had, or which gateway settings were used. For the gateway runs I take these from the commands below and from the file names. New result files have them in the first line, together with versions and the machine.

## Run it

Without vLLM, `uv run demo.py` is enough. For the real runs you need an Apple silicon Mac with [vllm-metal](https://github.com/vllm-project/vllm-metal), LiteLLM with its proxy (`pip install 'litellm[proxy]'`), and a small model in MLX format. I used `mlx-community/Qwen3-0.6B-4bit`. The scripts use only the Python standard library.

```sh
python lab.py --vllm /path/to/vllm --litellm /path/to/litellm --model /path/to/model \
  --fault hang --seconds 38 --fault-at 10 --fault-end 25 --out results/hang.jsonl
```

`--fault` is `none`, `kill`, `hang` or `engine`. For the stand-in runs, use `--vllm ./standin.py --model standin --max-tokens 20`. Add `--gateway-config gateway-timeout.yaml` for the timeout case. For the near-full-load runs, use `--slots 4 --max-tokens 200 --rate 7 --fault-at 10 --fault-end 30 --seconds 60`. Add `--limit 8` to refuse extra work, and `--gateway-config gateway-no-cooldown.yaml` to turn cooldown off. The 14 per second runs use `--rate 14 --seconds 45`. The raw data for all tables is in `results/`.

For the comparison of gateways, use `compare.py` for one case or `compare_all.py` for many. Both explain their options at the top.

For the Kubernetes runs you need an arm64 cluster with about 7 GB of free memory, and the model files in `/models/model` on the node. I used k3s 1.37.4 in [Lima](https://github.com/lima-vm/lima). On other machines, change the image in `k8s/replicas.yaml`.

```sh
cd k8s
python run.py --probes docs --fault engine --seconds 100 --out ../results/my-run.jsonl
```

`--probes` is `docs`, `docs-generate`, `fast` or `fast-restart`, in the order of the engine rows above. `--fault` is `none`, `engine` or `process`. `--model-name` is only written into the result. The overload runs use `--fault none --rate 30 --seconds 60`.

Two things that can stop vLLM from starting on Kubernetes: a Service named `vllm` (Kubernetes then sets `VLLM_PORT`, which vLLM reads itself), and the default 64 MB of shared memory.

To test only the alert rules:

```sh
cd slo
promtool test rules slo_test.yml
python check.py --promtool promtool
```

`slo/record.py` makes new recordings. `chart.py` draws the chart at the top.

## Next experiment

I have not run this yet. It is meant to remove the largest limits above:

- Two separate NVIDIA GPUs, one per replica, and a model of about 8B parameters
- vLLM's default batching, with no `--max-num-seqs`
- Requests at random times instead of evenly spaced
- An engine-only freeze of real vLLM behind the production-stack router, and more than one run behind LiteLLM
- `/health` against `/health_generate` as the check that decides who gets traffic
- At least 10 runs per case, long enough to see the full recovery

## Related

All of these are about one problem: a dependency that hangs without disconnecting.

- [outage-proof](https://github.com/YanpengQi7/outage-proof) breaks the dependencies of a Node.js app and shows what goes down with them.
- [flake8-tmo](https://github.com/YanpengQi7/flake8-tmo) finds Python clients that would wait forever.
- [bowout](https://github.com/YanpengQi7/bowout) lets a Node.js service shut down on time when a dependency is stuck.
- [ai-reliability-copilot](https://github.com/YanpengQi7/ai-reliability-copilot) was tested on the vLLM recordings from this lab.

## License

MIT
