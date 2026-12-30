# Real vLLM on one RTX 5080

Three questions, measured on 2026-12-30: does `sre vllm` give false alarms on a GPU, does Envoy take out a healthy server, and how long
after a start does the first real answer come?

- **`sre vllm` never called a healthy server stuck, and it found the frozen engine in 10 of 10 checks.** But it said `OVERLOAD` in 5 of
  35 checks of a server that kept up with 2 to 4 very long requests at a time. See below.
- **Envoy took the healthy server out in 2 of 5 runs with its default connection reuse, and in 0 of 5 with `reuse_connection: false`.**
- **The first token came 18 to 20 ms after `/health` said 200**, in 5 of 5 starts. On the CPU builds it took 7 to 70 seconds.

## Setup

- NVIDIA GeForce RTX 5080 (16 GB), driver 617.42, Ubuntu in WSL2 on Windows, AMD Ryzen 7 9800X3D. Windows used the same GPU for its screen.
- vLLM 0.36.0, model Qwen3-0.6B, no Docker:
  `vllm serve MODEL --served-model-name m --host 127.0.0.1 --port 8101 --max-model-len 2048 --gpu-memory-utilization 0.3`.
  The runs with `16k` in the name used `--max-model-len 16384 --gpu-memory-utilization 0.6`.
- `sre-copilot-cli` 0.3.0 with Node.js 22.24.0, Envoy 1.40.2.
- [measure.py](measure.py) did all of it. The load has a fixed number of clients, each sends its next request when the last one is done.

This is one machine and one small model. A larger model has slower steps, and that is where a false alarm is more likely.

## 1. `sre vllm`

`npx sre-copilot-cli@0.3.0 vllm http://127.0.0.1:8101 --json`

| State | Checks | Verdict | Exit code | As expected |
|---|---|---|---|---|
| just started, called when `/health` first said 200 | 5 | `no_problem_found` | 0 | yes |
| idle | 5 | `no_problem_found` | 0 | yes |
| 4 requests at once | 5 | `no_problem_found` | 0 | yes |
| 8 prompts of about 1950 tokens at once, limit 2048 | 5 | `no_problem_found` | 0 | yes |
| 3 prompts of about 16200 tokens at once, limit 16384 | 5 | 3 `no_problem_found`, **2 `overload`** | 0, 2 | **no** |
| 400 clients, about 230 to 330 requests waiting | 5 | `overload` | 2 | yes |
| engine frozen, idle | 5 | `engine_stuck` | 2 | yes |
| engine frozen, 4 requests running | 5 | `engine_stuck` | 2 | yes |
| after each group of frozen runs | 2 | `no_problem_found` | 0 | yes |

A frozen engine takes the check 20 seconds, its whole `--timeout`. On a working engine `/health_generate` took at most 0.1 seconds.

### `OVERLOAD` with only a few long prompts

I ran this state again with 1 to 4 clients, 10 checks each, and read `/metrics` about every 0.1 seconds:

| Clients | `overload` | Samples with a waiting request | Most requests waiting |
|---|---|---|---|
| 1 | 0 of 10 | 0 of 658 | 0 |
| 2 | 1 of 10 | 99 of 657 | 1 |
| 3 | 0 of 10 | 68 of 653 | 1 |
| 4 | 2 of 10 | 194 of 652 | 1 |

- No request failed, and the slowest first token came after 2.4 seconds. No request was preempted. While a request waited, the KV cache
  was at most 70% full.
- One request waits for a short moment: about 0.3 seconds at most in these samples. The check reads `/metrics` twice, 5 seconds apart, and
  calls it `OVERLOAD` when something waits both times. Here these were two different short waits.
- The likely reason: a step of vLLM has a limited number of tokens. While it reads a long prompt, the next one has to wait, although
  there is room. I did not trace the scheduler.
- The advice in the output does not fit this state. It says that a higher `--max-num-seqs` lets more requests run at once, but only 1 to 4
  were there.

It is not the false alarm that matters most: no healthy server was called stuck. But in a script the exit code 2 looks the same.
More than two reads, or a look at how many requests wait, would tell the two apart.
- This is changed since [17c2d1c](https://github.com/YanpengQi7/ai-reliability-copilot/commit/17c2d1c): requests must now wait at five
  reads in about 8 seconds. All numbers here are from 0.3.0, before that change. [New measurements of the fix](../gpu-5080-fix/README.md).

## 2. Envoy

Two servers on the one GPU, the engine of the first one frozen for 120 seconds, 2 requests per second, 5 runs of each setup. `tuned` is
[gateways/envoy-tuned.yaml](../../gateways/envoy-tuned.yaml). `reuse` is the same file without `reuse_connection: false`. The two took
turns, with a new Envoy for each run and the same two vLLM servers.

| Setup | Requests hit, of 240 | Healthy server taken out | Checks passed on a used connection | Failed on one |
|---|---|---|---|---|
| tuned | 7, 10, 10, 9, 10 | 0 times | 0 of 180 | 0 |
| reuse | 10, 11, 17, 18, 9 | 2 times, in runs 3 and 4 | 14 of 178 | 2 |

- Both failed checks came 5.000 seconds after the last answer on that connection. That fits the cause found on the CPU builds: vLLM closes
  an idle connection after 5 seconds, just when Envoy uses it again.
- Each time the healthy server was out for about 5 seconds, and 10 requests got `503 no healthy upstream`.
- It is much rarer here than on the CPU builds (27 to 76 hit). Most checks in `reuse` found the old connection already closed and opened a
  new one. The servers here ran without Docker's port forwarding, which can change that timing. I did not test it.
- The three `reuse` runs without a removal look like `tuned`. So a short test can miss this problem.

## 3. First answer after a start

| Start | Process start to `/health` 200 | First token of a request sent at that moment | First token of the next 5 |
|---|---|---|---|
| 1 | 22.4 s | 20 ms | 7 to 9 ms |
| 2 | 21.8 s | 19 ms | 6 to 8 ms |
| 3 | 20.7 s | 18 ms | 6 to 8 ms |
| 4 | 20.4 s | 19 ms | 7 to 8 ms |
| 5 | 20.1 s | 19 ms | 6 to 8 ms |

`/health` was asked every 20 ms. The model was in the page cache, so a first start after a reboot can take longer. On this machine
`/health` was a good sign that vLLM can answer. On the CPU builds it was not.

## Files

- `sre/STATE.jsonl`: one line per check, with the whole output, the exit code and the time.
- `sre/load-STATE.jsonl`: what the clients saw. `sre/metrics-why-16k-*.jsonl`: the samples of `/metrics`.
- `envoy/SETUP-RUN/`: `engine.jsonl` from `fault.py`, `health.jsonl` with Envoy's health events, `checks.log` with Envoy's lines about the
  checks.
- `start.jsonl`: one line per start.
