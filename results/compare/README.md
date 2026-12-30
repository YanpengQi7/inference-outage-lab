# Gateway comparison: results

Two replicas, 4 requests per second, one replica broken for 240 seconds: about 960 requests during the fault. "a / b" is repeat 1 /
repeat 2. "not ok" is failed or cut. "same" means the same 400 word system prompt in every request. "about 1 s late" is a first
token after 0.9 to 1.5 s.

Machines: `engine-standin` and `kill-standin` are from a Mac (M5 Pro). Everything else is from Ubuntu 26.04 in WSL2, Ryzen 7 9800X3D,
RTX 5080. Gateways: LiteLLM 1.114.2, vLLM Router 0.1.18.1, production-stack router
0.1.14, SGLang Router 0.3.2. The Linux files say `df5dc37-dirty`: they were made with the script changes of commit 7b088ff, before they
were committed. The Mac files also name a commit with `-dirty`: they were made while the scripts were still changing. The commits of
the later LiteLLM runs lack only the two new config files and the options for them in compare.py.

## engine-standin: only the engine frozen, stand-in servers

These two parts count the requests sent during the fault.

| gateway | setup | system prompt | not ok | ok, first token after more than 2 s | ok, about 1 s late |
|---|---|---|---|---|---|
| litellm | default | different | 406 / 458 | 56 / 50 | 2 / 2 |
| litellm | default | same | 401 / 436 | 59 / 61 | 0 / 3 |
| litellm | tuned | different | 4 / 9 | 185 / 168 | 0 / 0 |
| litellm | tuned | same | 6 / 5 | 170 / 173 | 0 / 0 |
| litellm | checks | different | 11 / 19 | 0 / 0 | 0 / 0 |
| litellm | checks | same | 15 / 11 | 0 / 0 | 0 / 0 |
| litellm | tuned-checks | different | 3 / 2 | 11 / 9 | 0 / 0 |
| litellm | tuned-checks | same | 0 / 2 | 8 / 16 | 0 / 0 |
| production-stack | default | different | 420 / 420 | 56 / 56 | 1 / 1 |
| production-stack | default | same | 420 / 420 | 56 / 56 | 1 / 1 |
| production-stack | tuned | different | 11 / 12 | 0 / 0 | 0 / 0 |
| production-stack | tuned | same | 12 / 13 | 0 / 0 | 0 / 0 |
| sglang-router | default | different | 19 / 19 | 3 / 3 | 0 / 0 |
| sglang-router | default | same | 526 / 526 | 41 / 41 | 0 / 0 |
| sglang-router | tuned | different | 1 / 1 | 0 / 0 | 0 / 0 |
| sglang-router | tuned | same | 64 / 64 | 0 / 0 | 0 / 0 |
| vllm-router | default | different | 19 / 20 | 3 / 3 | 0 / 0 |
| vllm-router | default | same | 20 / 19 | 3 / 3 | 0 / 0 |
| vllm-router | tuned | different | 2 / 1 | 0 / 0 | 0 / 0 |
| vllm-router | tuned | same | 1 / 1 | 0 / 0 | 0 / 0 |

`tuned` for LiteLLM is a 2 second limit for the first token with 2 retries (`gateway-timeout.yaml`). `checks` is its background health
check with routing, every 5 seconds with a 5 second limit (`gateway-checks.yaml`). `tuned-checks` is both. I added the last two
later: the other gateways had a check in their `tuned` setup, and LiteLLM did not.

`tuned` for vLLM Router and SGLang Router is `/health_generate` every 5 seconds. For production-stack it is a test request every 5
seconds, and up to 2 tries on another server.

The stand-in answers 403 on `/render`, as vLLM does by default from 0.32 on, so vLLM Router does not use the prompt here.

## kill-standin: one server killed, stand-in servers

| gateway | setup | system prompt | not ok | ok, first token after more than 2 s | ok, about 1 s late |
|---|---|---|---|---|---|
| litellm | default | different | 11 / 8 | 0 / 0 | 0 / 0 |
| litellm | default | same | 7 / 6 | 0 / 0 | 0 / 0 |
| litellm | tuned | different | 7 / 9 | 0 / 0 | 0 / 0 |
| litellm | tuned | same | 4 / 7 | 0 / 0 | 0 / 0 |
| litellm | checks | different | 0 / 0 | 0 / 0 | 0 / 0 |
| litellm | checks | same | 1 / 2 | 0 / 0 | 0 / 0 |
| litellm | tuned-checks | different | 0 / 1 | 0 / 0 | 0 / 0 |
| litellm | tuned-checks | same | 2 / 1 | 0 / 0 | 0 / 0 |
| production-stack | default | different | 480 / 480 | 0 / 0 | 0 / 0 |
| production-stack | default | same | 480 / 480 | 0 / 0 | 0 / 0 |
| production-stack | tuned | different | 0 / 0 | 0 / 0 | 0 / 0 |
| production-stack | tuned | same | 0 / 0 | 0 / 0 | 0 / 0 |
| sglang-router | default | different | 1 / 1 | 0 / 0 | 0 / 0 |
| sglang-router | default | same | 1 / 1 | 0 / 0 | 0 / 0 |
| sglang-router | tuned | different | 1 / 1 | 0 / 0 | 0 / 0 |
| sglang-router | tuned | same | 1 / 1 | 0 / 0 | 0 / 0 |
| vllm-router | default | different | 2 / 2 | 0 / 0 | 0 / 0 |
| vllm-router | default | same | 1 / 2 | 0 / 0 | 0 / 0 |
| vllm-router | tuned | different | 1 / 1 | 0 / 0 | 0 / 0 |
| vllm-router | tuned | same | 1 / 1 | 0 / 0 | 0 / 0 |

production-stack had a fixed list of servers and no checks in its default setup. On Kubernetes it can use readiness probes, which I did
not test.

## hang-standin: the whole server frozen, stand-in servers

**The vLLM Router rows here do not show a default vLLM from 0.32 on.** The stand-in answered `/v1/chat/completions/render` with 404.
vLLM 0.36.0 answers 403 there, and then vLLM Router does not use the prompt to pick a replica. See the next two parts.

| gateway | setup | system prompt | not ok | ok, first token after more than 2 s | ok, about 1 s late |
|---|---|---|---|---|---|
| litellm | default | different | 430 / 431 | 51 / 59 | 0 / 0 |
| litellm | default | same | 440 / 430 | 63 / 58 | 0 / 0 |
| litellm | tuned | different | 8 / 1 | 186 / 198 | 2 / 1 |
| litellm | tuned | same | 4 / 6 | 187 / 178 | 3 / 2 |
| production-stack | default | different | 422 / 422 | 56 / 56 | 1 / 2 |
| production-stack | default | same | 422 / 422 | 56 / 56 | 1 / 2 |
| production-stack | tuned | different | 13 / 14 | 0 / 0 | 0 / 0 |
| production-stack | tuned | same | 14 / 13 | 0 / 0 | 0 / 0 |
| sglang-router | default | different | 18 / 18 | 0 / 0 | 0 / 0 |
| sglang-router | default | same | 361 / 361 | 0 / 0 | 0 / 0 |
| sglang-router | tuned | different | 3 / 3 | 0 / 0 | 0 / 0 |
| sglang-router | tuned | same | 67 / 67 | 0 / 0 | 0 / 0 |
| vllm-router | default | different | 18 / 18 | 0 / 0 | 623 / 622 |
| vllm-router | default | same | 18 / 18 | 0 / 0 | 624 / 623 |
| vllm-router | tuned | different | 3 / 3 | 0 / 0 | 77 / 78 |
| vllm-router | tuned | same | 3 / 3 | 0 / 0 | 79 / 79 |

## hang-standin-403: the same for vLLM Router, stand-in with 403 on /render

| gateway | setup | system prompt | not ok | ok, first token after more than 2 s | ok, about 1 s late |
|---|---|---|---|---|---|
| vllm-router | default | different | 18 / 18 | 0 / 0 | 623 / 622 |
| vllm-router | default | same | 18 / 18 | 0 / 0 | 621 / 622 |
| vllm-router | tuned | different | 3 / 3 | 0 / 0 | 78 / 78 |
| vllm-router | tuned | same | 3 / 3 | 0 / 0 | 78 / 79 |

The counts are the same as with 404, but before the fault the same-prompt requests were split about evenly, not 80 to 0.

## engine-vllm: only the engine frozen, real vLLM 0.36.0 with default options

Qwen3-0.6B, both servers on one GPU, one run per case.

| gateway | setup | system prompt | not ok | ok, first token after more than 2 s | ok, about 1 s late |
|---|---|---|---|---|---|
| sglang-router | default | same | 456 | 65 | 0 |
| sglang-router | tuned | same | 66 | 0 | 0 |
| vllm-router | default | same | 7 | 1 | 0 |
| vllm-router | tuned | same | 1 | 0 | 0 |

vLLM Router got a 403 from `/render` for every request and split them about evenly before the fault. So these low numbers do not
mean that it handles the fault better.

## engine-vllm-scale-out: the same for vLLM Router, vLLM with --enable-scale-out

| gateway | setup | system prompt | not ok | ok, first token after more than 2 s | ok, about 1 s late |
|---|---|---|---|---|---|
| vllm-router | default | same | 451 | 47 | 4 |
| vllm-router | tuned | same | 65 | 0 | 0 |

Now `/render` answers 200, and before the fault one replica got all 80 requests.

## none-vllm: no fault, real vLLM, vLLM Router default, same system prompt

| `--enable-scale-out` | requests per replica | `vllm_router_prefix_routing_decisions_total` |
|---|---|---|
| no | 565 / 595 | missing_tokens 1157 |
| yes | 1160 / 0 | prefix_hit 1154, prefix_miss 1 |

All 1160 requests of both runs were ok. The metric was read every 2 seconds, so the last few requests are missing from it.

## Why real vLLM gives 498 and the first stand-in 83-84

Engine frozen, same system prompt, vLLM Router default with working cache-aware routing (not ok and late together). The stand-in made
one token per word. A real tokenizer splits numbers into digits, and every prompt here has a request number in it. So the broken
replica often matches one digit more than the healthy one, and the router looks at load only if both match equally well.

Tested on a Mac with the stand-in, one run each, about 960 requests during the fault:

| tokens | slow answers (0.7 s) | fast answers (0.05 s) |
|---|---|---|
| one per word | 84 | 73 |
| numbers split into digits | 523 | 500 |

These runs used the router with the fix from [vllm-project/router#852](https://github.com/vllm-project/router/pull/852), which makes
cache-aware routing work without `--enable-scale-out`. [#842](https://github.com/vllm-project/router/pull/842), by someone else,
compares full cache blocks instead of single tokens. I have not tested it.
