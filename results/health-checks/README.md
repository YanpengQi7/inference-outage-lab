# Hung workers delay the health checks of all others

vLLM Router asks its workers for `/health` one after another. A worker that accepts the connection but never answers holds up the
round until the timeout. So with more hung workers, the router needs longer to notice any other problem.

`run.py` starts small HTTP servers, no vLLM and no GPU. After 12 s, some of them stop answering, and one other server starts to answer
500. The table shows how long the router needs to mark that one server as unhealthy. Checks run every 5 s with a timeout of 5 s, and 3
failures in a row are needed. Two rounds.

| hung workers | main (a4f4651) | with the fix (e3017f8) |
|---|---|---|
| 0 | 14 s, 13 s | 13 s, 13 s |
| 1 | 14 s, 13 s | 13 s, 13 s |
| 5 | 79 s, 73 s | 13 s, 13 s |
| 10 | 119 s, 118 s | 13 s, 13 s |

With 10 hung workers, the last of them was marked unhealthy after 154 s and 153 s on main, and after 18 s with the fix.

The time on main depends on the order of the checks, so it changes between runs. An earlier run gave 13, 13, 58 and 143 s. It used the
build of [PR 852](https://github.com/vllm-project/router/pull/852), which has the same health check code, and its log was not kept.

The default interval is 60 s. There, a round only takes longer than the interval with more than 12 hung workers.

    python3 run.py path/to/vllm-router 10 9000
