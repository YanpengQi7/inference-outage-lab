# The fix for a false OVERLOAD in `sre vllm`, with real vLLM on one RTX 5080

In [results/gpu-5080](../gpu-5080/README.md), `sre vllm` 0.3.0 said `OVERLOAD` for a server that kept up with a few very long prompts.
The fix ([17c2d1c](https://github.com/YanpengQi7/ai-reliability-copilot/commit/17c2d1c)): if requests wait at both reads of `/metrics`,
it reads up to 3 more times and says `OVERLOAD` only if they wait at every read. The rule was chosen after those results were known, so
these are new measurements, made on 2026-12-30.

- **The false `OVERLOAD` did not happen with the fix: 0 of 90 checks, against 11 of 90 with 0.3.0**, on the same server, taking turns.
- **No real queue was missed:** `OVERLOAD` in 20 of 20 checks.
- **With an 8B model, no healthy server was called stuck or slow** (50 checks), and a frozen engine was found in 20 of 20 checks.

## Setup

- NVIDIA GeForce RTX 5080 (16 GB), driver 617.42, Ubuntu in WSL2 on Windows, vLLM 0.36.0. Windows used the same GPU for its screen.
- `vllm serve MODEL --served-model-name m --host 127.0.0.1 --port 8101 --max-model-len N --gpu-memory-utilization M`, and more options
  where the text says so.
- Models: Qwen3-0.6B, and [Qwen3-8B-AWQ](https://huggingface.co/Qwen/Qwen3-8B-AWQ) at revision 4da05a8.
- [measure.py](measure.py) did all of it. "Old" is `bin/vllm.mjs` of `sre-copilot-cli` 0.3.0, "new" is `cli/bin/vllm.mjs` at 17c2d1c. They
  took turns, with a random pause between checks. The load has a fixed number of clients, each sends its next request when the last one
  is done. `/metrics` was read about every 0.1 seconds.

## 1. A few very long prompts

Qwen3-0.6B, `--max-model-len 16384 --gpu-memory-utilization 0.6`, prompts of about 16200 tokens, 20 tokens of output:

| Clients | `OVERLOAD`, old | `OVERLOAD`, new | Samples with a waiting request | Most waiting | First token, median | p95 |
|---|---|---|---|---|---|---|
| 1 | 0 of 5 | 0 of 5 | 0% | 0 | 0.57 s | 0.57 s |
| 2 | 1 of 30 | 0 of 30 | 13% | 1 | 1.01 s | 1.13 s |
| 3 | 2 of 30 | 0 of 30 | 11% | 1 | 0.98 s | 0.99 s |
| 4 | 8 of 30 | 0 of 30 | 30% | 1 | 1.06 s | 1.08 s |
| 6 | 30 of 30 | 30 of 30 | 100% | 3 | 2.18 s | 2.33 s |
| 8 | 30 of 30 | 30 of 30 | 100% | 5 | 3.32 s | 3.39 s |

- With 2 to 4 clients the new version found a waiting request at both of its first reads 12 times. Each time the third read showed none.
- **Where does "busy" end?** Here between 4 and 6 clients. This server has room for 4.28 such prompts (70,144 tokens). With 6 and 8 clients
  never more than 4 ran, somebody waited in every sample, and the first token took 4 and 6 times as long as with 1 client. So
  `OVERLOAD` is right there. All requests were still answered.

**A slow period that I cannot fully explain.** From 12:07:34 to about 12:08:55, at the end of the case with 2 clients and the start of the one
with 3, the GPU was very slow: one first token took 59 seconds, and `/health_generate` up to 13.8 seconds. Then it was normal again. Another
program on Windows may have used the GPU. The numbers above include it. The five checks that needed more than 1 second for
`/health_generate` in that time all said `no_problem_found`. The limit is 20 seconds, so a longer pause could have become `ENGINE STUCK`
or `ENGINE SLOW`.

## 2. A real queue

Qwen3-0.6B, `--max-model-len 2048 --gpu-memory-utilization 0.3`:

| Load | `OVERLOAD`, old | `OVERLOAD`, new | Waiting at the reads of the new version |
|---|---|---|---|
| 400 clients | 10 of 10 | 10 of 10 | 155 to 334 |
| 6 clients, `--max-num-seqs 4` | 10 of 10 | 10 of 10 | 1 or 2 |

In the small queue 2 of 1454 samples showed nobody waiting. A check that hits such a moment would miss the queue. It did not happen in these
10 checks.

## 3. A larger model

Qwen3-8B-AWQ, `--max-model-len 16384 --gpu-memory-utilization 0.8`, only the new version, 10 checks per state:

| State | Verdict | Slowest `/health_generate` | First token, median and slowest |
|---|---|---|---|
| idle | 10 `no_problem_found` | 0.22 s | |
| 4 requests at once | 10 `no_problem_found` | 0.01 s | 0.03 s, 0.05 s |
| 2 prompts of about 16200 tokens at once | 10 `no_problem_found` | 0.30 s | 3.3 s, 6.5 s |
| 4 prompts of about 8000 tokens at once | 10 `no_problem_found` | 0.33 s | 2.1 s, 5.5 s |
| 2 prompts of about 16200 tokens, `--max-num-batched-tokens 16384` | 10 `no_problem_found` | **1.64 s** | 6.4 s, 6.4 s |
| engine frozen, idle | 10 `engine_stuck` | 20 s, no answer | |
| engine frozen, 4 requests running | 10 `engine_stuck` | 20 s, no answer | |

- The last healthy row is a try to make the steps slow: one step may read a whole prompt. The slowest answer was still far from the 20
  seconds of `--timeout`.
- After both groups of frozen runs the verdict was `no_problem_found` again.
- This does not show what happens with much larger models or on several GPUs.

## Files

- `STATE.jsonl`: one line per check, with the version, the whole output, the exit code and the time.
- `metrics-STATE.jsonl`: the samples of `/metrics`. `load/STATE.jsonl`: what the clients saw, not kept for the runs with a frozen engine.
