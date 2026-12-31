# Hung workers delay the health checks of all others

vLLM Router asks its workers for `/health` one after another. A worker that accepts the connection but never answers holds up the
round until the timeout. So with more hung workers, the router needs longer to notice any other problem.

`run.py` starts small HTTP servers, no vLLM and no GPU. After 12 s, some of them stop answering, and one other server starts to answer
500. The table shows how long the router needs to mark that one server as unhealthy. Checks run every 5 s with a timeout of 5 s, and 3
failures in a row are needed. Two rounds.

| hung workers | main (a4f4651) | all checks at once (e3017f8) | at most 128 at once (3ca24ac) |
|---|---|---|---|
| 0 | 14 s, 13 s | 13 s, 13 s | 13 s, 13 s |
| 1 | 14 s, 13 s | 13 s, 13 s | 13 s, 13 s |
| 5 | 79 s, 73 s | 13 s, 13 s | 13 s, 13 s |
| 10 | 119 s, 118 s | 13 s, 13 s | 13 s, 13 s |
| 200 | not run | not run | 28 s, 23 s |

With 10 hung workers, the last of them was marked unhealthy after 154 s and 153 s on main, and after 18 s with both versions of the fix.

The time on main depends on the order of the checks, so it changes between runs. An earlier run gave 13, 13, 58 and 143 s. It used the
build of [PR 852](https://github.com/vllm-project/router/pull/852), which has the same health check code, and its log was not kept.

The default interval is 60 s. There, a round only takes longer than the interval with more than 12 hung workers.

    python3 run.py path/to/vllm-router 10 9000

## Why there is a limit

Without a limit, a large pool uses up the open files of the router, and then healthy workers fail their checks. `pool.py` starts 200
healthy servers with 8 data-parallel ranks each, so 1600 workers, and gives the router 1024 open files. Each check takes 0.2 s to
answer. Two runs of 45 s.

| build | healthy ranks marked unhealthy |
|---|---|
| main (a4f4651) | 0, 0 |
| all checks at once (e3017f8) | 587, 587 |
| at most 128 at once (3ca24ac) | 0, 0 |

`most_at_once` in the data also counts the 200 checks that the router sends when it starts, before the health loop.

The price: with more than 128 hung workers, a round takes one more timeout for every 128.

    python3 pool.py path/to/vllm-router 200 8 21000 45
