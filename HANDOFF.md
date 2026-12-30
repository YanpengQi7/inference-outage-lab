# Handoff: gateway comparison on the Linux + GPU machine

Delete this file before the branch goes to main. Reply to the user in Chinese; use simple English in the repo and on GitHub.

## Goal

One replica of two breaks. What do the clients of each gateway see, with default settings and with health checks or timeouts on?
Gateways: LiteLLM, vLLM Router, production-stack router, SGLang Router. The first version uses `standin.py` as the model
server. The Mac does `kill` and `engine`. This machine does what the Mac cannot:

1. **`hang` with stand-ins** (freeze the whole server for 4 minutes). On macOS the accept queue holds only 128 connections, so
   the queue filled after about a minute and the result was wrong. All `hang` data from the Mac is void.
2. **A few cases with real vLLM** on the RTX 5080 (16 GB), to check that the stand-in behaves like it. Start with
   `engine`, which has never been run on a real vLLM server in this lab.
3. Later, if the user agrees: Dynamo and the llm-d router.

## Set up (WSL2, Ubuntu; vLLM has no Windows build)

- Keep the repo in the Linux home folder, not under `/mnt/c`.
- `nvidia-smi` must work inside WSL. The driver belongs on Windows; do not install a Linux display driver.
- `ulimit -n` at least 8192. `cat /proc/sys/net/core/somaxconn` should be 4096.
- One virtual environment per gateway, with Python 3.12, so that the versions match the Mac:

```
uv venv -p 3.12 ~/gw/litellm          && uv pip install -p ~/gw/litellm 'litellm[proxy]==1.114.2'
uv venv -p 3.12 ~/gw/vllm-router      && uv pip install -p ~/gw/vllm-router vllm-router==0.1.18.1
uv venv -p 3.12 ~/gw/sglang-router    && uv pip install -p ~/gw/sglang-router sglang-router==0.3.2
uv venv -p 3.12 ~/gw/production-stack && uv pip install -p ~/gw/production-stack \
  'git+https://github.com/vllm-project/production-stack@vllm-stack-0.1.14'
```

vLLM Router and production-stack both install a program called `vllm-router`. Do not mix them up.

## Before the first `hang` run

- `standin.py` has `request_queue_size = 128` in two places. That is the same limit again, now in our own code. vLLM's web
  server (uvicorn) uses 2048 by default. Raise it, and check with a 4 minute freeze that no client gets an early error.
- `provenance.machine()` reads the chip name with `sysctl`, which is macOS only. Add Linux (`/proc/cpuinfo`) and the GPU name.
- `compare.py` can only start `standin.py`. For real vLLM it needs options for the program and the model. `lab.py` shows how
  vLLM is started, with 0.3 of the GPU memory per server.

Then: `python compare_all.py --bins ~/gw --out ~/cmp --faults hang` (32 runs of about 5 minutes, 12 at once).

## What to know when reading the results

- vLLM Router asks **every** replica for `/v1/chat/completions/render` before it picks one, and waits up to 1 second for all of
  them. vLLM 0.32 and later answer 403 without `--enable-scale-out`. The router then has no tokens and takes the least loaded
  replica. Only after a 404, 405 or 501 does it try `/tokenize`. So its cache-aware routing is off with a default vLLM. With the
  first stand-in, which answered 404, it was on, and 83-84 requests were stuck with the same system prompt. With one frozen server, about 57 to 59% of requests were 1 s late in the void Mac runs, for
  about 145 s with default settings. Check this again here. With only the engine frozen it did not happen.
- SGLang Router is cache-aware by default. With the same system prompt in all requests, one replica got all of them before the
  fault.
- Default health checks of those two: every 60 s, 3 failures, path `/health`. `/health` still answers 200 when only the engine is
  frozen, so "tuned" uses `/health_generate`, which asks the engine for a token. Both SGLang and vLLM have it.
- production-stack has health checks and rerouting off with a static list. In Kubernetes, readiness probes do that work. Say
  so next to its numbers.
- `kill` for 4 minutes, 8 runs per gateway, about 960 requests each. Failed with default / tuned settings: SGLang Router 1 / 1,
  vLLM Router 1-2 / 1, LiteLLM 6-11 / 4-9, production-stack 480 / 0.
- `engine` for 4 minutes with stand-ins, two runs per case, about 960 requests each. Failed or waited over 2 s for the first token:

| gateway | default, different prompts | default, same system prompt | tuned, different | tuned, same |
|---|---|---|---|---|
| vLLM Router | 22-23 | 22-23 | 1-2 | 1 |
| SGLang Router | 22 | 567 | 1 | 64 |
| LiteLLM | 462-508 | 460-497 | 177-189 | 176-178 |
| production-stack | 476 | 476 | 11-12 | 12-13 |

  Tuned LiteLLM: nearly all of these were answered late; only 4-9 failed. SGLang Router repeats the fault with the same system prompt: clients give up after 30 s,
  the broken replica looks free again, and the router still names it as the owner of the prefix.

## Rules

- Mistakes already made here: an answer without a token was counted as ok; the stand-in answered `/render` as a chat. So compare
  the client's count with the replicas' logs before believing a number.
- Commit on the branch `compare-gateways` only, with the user's GitHub noreply address. Ask the user before pushing. Posting in
  other people's repos always needs the user's OK.
- The Mac session owns the README text and the `kill` and `engine` results. Put new results in `results/compare/`.
