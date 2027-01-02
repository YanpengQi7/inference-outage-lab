# vLLM Router: a full queue does not open the circuit breaker

Data for [vllm-project/router#879](https://github.com/vllm-project/router/pull/879), which fixes [#871](https://github.com/vllm-project/router/issues/871).

- `*-main-2492f96-N.log`: main. `*-00e15ca-N.log`: the PR at commit 00e15ca. N is the run.
- Each script has its arguments in the first lines. `breaker.py`, `one-full.py` and `faulted.py` are in the folder above.
- `tiny-model.py` writes the model for the real vLLM test. Run it in the vLLM image with a folder mounted at `/m`, then start the server as below.
- Measured on Linux x86_64 with 4 cores.

## Costs

- When all workers are full, each request uses all its attempts (5 by default). With four full workers and 200 requests, the engines got 1000 requests instead of 44. Before, the open circuits stopped this. In this case the client waits about as long as before.
- With `--disable-retries`, a worker that stays full fails some requests every second. The open circuit failed about 10 and then kept it out for 60 seconds. In 65 seconds with one of four workers full, 55-499 requests failed instead of 11-19. The same holds for requests without a retry, such as `/v1/responses`. With retries none failed, on both.
- With `cache_aware` and `kv_aware`, the requests that try a full worker again after the second wait for its render call first. So do all others that arrive before it refuses. If this call takes 300 ms, `kv_aware` completed 16 % fewer requests and its p99 latency went from about 60 ms to 410 ms. The median stayed the same.
- A worker that is full often gets requests again after a second, where the open circuit kept it out for longer. If some engines are much slower than the others, more requests go to the slow ones. In such a test no request failed, but with 6 of 10 slow engines 24-25 % fewer were completed with one router and about 12 % fewer with 4 routers (averages of three runs of 15 seconds). The p99 latency went from about 0.3-0.5 s to 1.8-2.0 s with one router. With `--disable-circuit-breaker`, main completed 63 % fewer and 18 % failed. See the last table.
- With SGLang, one full rank keeps requests away from its whole server for a second if there is another server.
- While its worker is avoided, a session has no cached prefix on the other workers. A session pinned with `--session-affinity` also keeps its pin, so its requests can spread over several workers as long as its own one is full. Before, the open circuit moved the pin to one other worker.
- With `sticky_least_loaded`, a session moves to another worker after one refusal of its worker and stays there. Before, this took until the circuit opened.
- An engine that hangs but still answers that its queue is full is taken out only by its health check, or after enough accepted requests time out (1800 seconds by default).
- A 503 of at most 1024 bytes is read before the retry. If its body takes longer than 1 second, the attempt ends there and the body is lost.
- Refusals have no metric of their own. Before, they were visible as breaker failures.
- A refusal leaves a half-open circuit half-open. Before, it opened the circuit again.
- vLLM refuses a request with a larger `n` than its limit, also when it is idle. Such a request makes the router avoid each server that it tries for a second. Before, it counted as a failure of each.
- If an engine changes its message, its 503 counts as a failure again, as it does today.


## Real vLLM

The model is a Llama with 2 layers, hidden size 256 and 260 tokens. Each server was started like this:

```bash
docker run --network host -v $PWD/tiny:/m vllm/vllm-openai-cpu:v0.36.0-x86_64 /m --served-model-name m --load-format dummy \
  --dtype float32 --port 31001 --max-model-len 2048 --max-num-seqs 1 --max-num-queued-reqs 2
```

Two servers with `--max-num-seqs 1 --max-num-queued-reqs 2`. 64 requests at once, then I waited until both engines were idle, then 20 requests to `/v1/chat/completions` and 20 to `/v1/responses`. Three runs each with `round_robin`, `cache_aware` and `consistent_hash`:

| burst on | main: runs in which all 40 later requests failed | this PR |
|---|---|---|
| `/v1/chat/completions` | 9 of 9 | 0 of 9 |
| `/v1/chat/completions`, streaming | 8 of 9 | 0 of 9 |
| `/v1/responses` | 9 of 9 | 0 of 9 |

In all other runs none of the 40 failed. In the one good run on main the burst had only 5 refusals.

With one of the two servers kept full by direct requests, 100 requests through the router: 0 failed with this PR, and the breaker counted no failure. On main 2 failed with `consistent_hash` and 0 with the others, and the breaker counted 10 failures.

## Small HTTP servers as engines

I ran every measurement three times. A range means that the runs differ. All ran on one machine with 4 cores. For the tables with completed requests or latency, only one test ran at a time. The others ran in parallel, so look at their counts only.

Script from #871. 1648 requests, a burst of 20 seconds:

| | failed | failed 5 s or more after the burst |
|---|---|---|
| main | 975 | 308 of 680 |
| main, `--disable-circuit-breaker` | 367-368 | 0 of 680 |
| this PR | 365-367 | 0 of 680 |
| this PR, `--disable-circuit-breaker` | 366-368 | 0 of 680 |

With this PR all failures are in the burst, when the load is 2.5 times the capacity.

Four workers, one is full for the whole run. The workers answer in 50 ms:

| policy | clients | time | main: failed | this PR: failed | main: full worker asked | this PR: full worker asked |
|---|---|---|---|---|---|---|
| `cache_aware` | 32 | 30 s | 0 | 0 | 10-12 | 135-149 |
| `kv_aware` | 32 | 30 s | 0 | 0 | 10-13 | 128-136 |
| `round_robin --disable-retries` | 1 | 65 s | 11 | 55-58 | 11 | 55-58 |
| `round_robin --disable-retries` | 32 | 65 s | 13-14 | 118-125 | 13-14 | 118-125 |
| `consistent_hash --disable-retries` | 32 | 65 s | 14-18 | 90-146 | 14-18 | 90-146 |
| `power_of_two --disable-retries` | 32 | 65 s | 12-19 | 200-247 | 12-19 | 200-247 |
| `cache_aware --disable-retries` | 32 | 65 s | 12-18 | 475-499 | 12-18 | 475-499 |

With retries, `cache_aware` completed 15965-16308 requests on main and 16040-16256 with this PR, `kv_aware` 15802-16015 and 16120-16289.

The start of such a phase. Four workers, one is full. 200 requests of one session that belongs to the full worker, one after the other. These runs take less than one second, so they show a single cooldown and not what happens when the worker stays full:

| policy | main: failed | this PR: failed | main: full worker asked | this PR: full worker asked |
|---|---|---|---|---|
| `round_robin` | 0 | 0 | 10 | 1 |
| `cache_aware` | 0 | 0 | 30-31 | 2-17 |
| `power_of_two` | 0 | 0 | 10 | 1 |
| `consistent_hash` | 2 | 0 | 10 | 1 |
| `rendezvous_hash` | 2 | 0 | 10 | 1 |
| `sticky_least_loaded` | 2 | 0 | 10 | 1 |
| `round_robin --session-affinity hard` | 0 | 0 | 10 | 1 |
| `round_robin --disable-retries` | 10 | 1 | 10 | 1 |
| `power_of_two --disable-retries` | 10 | 1 | 10 | 1 |
| `consistent_hash --disable-retries` | 10 | 1 | 10 | 1 |
| `round_robin --session-affinity hard --disable-retries` | 10 | 1 | 10 | 1 |

For `cache_aware` the count includes the router's own `/render` calls. In three more runs that counted them (paths.py), the full worker got 10 chat requests and 26-47 render calls on main, and 1 and 1-8 with this PR.

`consistent_hash` with one full worker, one or two broken ones and one idle one. 200 requests of a session of the full worker, in four orders: 2 to 6 failed on main, 0 with this PR.

Two servers with 8 data-parallel ranks each, one server is full. 1600 requests, 32 clients:

| policy | main: failed | this PR: failed |
|---|---|---|
| `kv_aware` | 0 | 0 |
| `cache_aware --session-affinity soft` | 0 | 0 |
| `round_robin --session-affinity hard` | 0-2 | 0 |
| `power_of_two --session-affinity hard` | 1-4 | 0 |

Ten workers, 6 are always full. 1600 requests, 32 clients. With this PR none failed with `cache_aware`, `kv_aware`, `power_of_two`, `consistent_hash` and `round_robin`. On main 0-4 failed with `consistent_hash` and none with the others.

If one of four workers answers with vLLM's message for a faulted engine, its circuit opens after 10 requests, on main and with this PR.

Ten engines with real queues, some of them much slower (2 slots of 1 s instead of 32 slots of 0.2 s). 15 seconds, 64 clients, or 120 clients with 4 routers. With this PR no request failed; on main 0-4 failed with 4 routers and none with one:

| slow engines | policy | main: completed | this PR: completed | main: p99 | this PR: p99 |
|---|---|---|---|---|---|
| 6 of 10 | `cache_aware` | 4221-4306 | 3159-3272 | 445-494 ms | 1945-1965 ms |
| 6 of 10 | `kv_aware` | 4226-4300 | 3240-3309 | 474-498 ms | 1924-1968 ms |
| 6 of 10 | `power_of_two` | 4539-4543 | 3415-3438 | 266-288 ms | 1837-1909 ms |
| 3 of 10 | `cache_aware` | 4197-4288 | 3727-3900 | 457-488 ms | 1592-1757 ms |
| 6 of 10, 4 routers | `cache_aware` | 7030-7360 | 5958-6725 | 733-954 ms | 1704-1930 ms |

The first row on main with `--disable-circuit-breaker`: 1559-1579 completed, 329-345 failed, p99 2265-2274 ms.

Four workers, one is full and takes 300 ms for a render call. 8 clients, 14 seconds, `kv_aware`: 1670-1781 completed on main and 1441-1467 with this PR, median 58-60 ms and 58-59 ms, p99 63-64 ms and 408-409 ms. With `cache_aware` it was 1836-1846 and 1409-1470 in two runs each. In the third run, placement never chose the full worker on either. Then no circuit opened and no cooldown started, and all requests waited for the render.

Side effects on sessions of other workers, while one worker is full and avoided:

- `--session-affinity soft`: 20 sessions pinned to one worker, another one is idle. The pinned worker got 102-103 requests and the idle one 103-105 on main, 99-104 and 103-108 with this PR.
- `kv_aware` with an affinity TTL: 200 turns of a session bound to an idle worker. No render call and a median of 2 ms, on main and with this PR.
