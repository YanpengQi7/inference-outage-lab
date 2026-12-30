# Gateway comparison: results from the Linux + GPU machine

Two replicas, 4 requests per second, one replica broken for 240 seconds: about 960 requests during the fault. "a / b" is repeat 1 /
repeat 2. "not ok" is failed or cut. "same" means the same 400 word system prompt in every request. "about 1 s late" is a first
token after 0.9 to 1.5 s.

Machine: Ubuntu 26.04 in WSL2, Ryzen 7 9800X3D, RTX 5080. Gateways: LiteLLM 1.114.2, vLLM Router 0.1.18.1, production-stack router
0.1.14, SGLang Router 0.3.2. The files say `df5dc37-dirty`: they were made with the script changes that are in the same commit as
this file, before they were committed.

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

## Open

With the engine frozen and the same system prompt, stand-in servers gave 83-84 for vLLM Router with default settings, real vLLM with
`--enable-scale-out` gives 498 (not ok and late together). The reason is not known. Real vLLM answers in about 0.05 s, the stand-in
in about 0.7 s.
