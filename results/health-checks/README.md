# Hung workers delay the health checks of all others

vLLM Router asks its workers for `/health` one after another. A worker that accepts the connection but never answers holds up the
round until the timeout. So with more hung workers, the router needs longer to notice any other problem.

`run.py` starts small HTTP servers, no vLLM and no GPU. After 12 s, some of them stop answering, and one other server starts to answer
500. The table shows how long the router needs to mark that one server as unhealthy. Checks run every 5 s with a timeout of 5 s, and 3
failures in a row are needed. Two rounds.

| hung workers | main (a4f4651) | all checks at once (e3017f8) | at most 128 at once (a015194) |
|---|---|---|---|
| 0 | 14 s, 13 s | 13 s, 13 s | 13 s, 13 s |
| 1 | 14 s, 13 s | 13 s, 13 s | 13 s, 13 s |
| 5 | 79 s, 73 s | 13 s, 13 s | 13 s, 13 s |
| 10 | 119 s, 118 s | 13 s, 13 s | 13 s, 13 s |
| 200 | not run | not run | 28 s, 23 s |

With 10 hung workers, the last of them was marked unhealthy after 154 s and 153 s on main, and after 18 s with both versions of the fix. 3ca24ac, a step
between the two versions, gave the same times as a015194.

The time on main depends on the order of the checks, so it changes between runs. An earlier run gave 13, 13, 58 and 143 s. It used the
build of [PR 852](https://github.com/vllm-project/router/pull/852), which has the same health check code, and its log was not kept.

The default interval is 60 s. There, a round only takes longer than the interval with more than 12 hung workers.

    python3 run.py path/to/vllm-router 10 9000

## Large pools and open files

Checks side by side need more connections. When the router has no open files left, healthy workers fail their checks. `pool.py` starts
healthy servers with 8 data-parallel ranks each and gives the router 1024 open files. Two runs of 45 s each.

600 servers, so 4800 workers. A check takes 2 ms to answer:

| build | most open files | healthy ranks marked unhealthy |
|---|---|---|
| main (a4f4651) | 611, 611 | 0, 0 |
| all checks at once (e3017f8) | 1024, 1024 | 3787, 3787 |
| at most 128 at once (3ca24ac) | 1024, 1024 | 173, 156 |
| the same, and one idle connection per server (a015194) | 638, 636 | 0, 0 |

The limit alone was not enough: the ranks of one server each opened a connection, and these stayed open after the check.

With 200 servers and 0.2 s per answer, e3017f8 marked 587 healthy ranks in both runs, and 3ca24ac and a015194 marked none. Main also
marked none, but this says little: it checks one worker after another, so in 45 s it did not get through the 1600 ranks once.

`most_at_once` in the data also counts the checks that the router sends when it starts, before the health loop. The first six lines of
`pool-results.jsonl` are from an older version of the script that did not count open files.

The price of the limit: with 128 or more hung workers, the others wait too, about one timeout per round for every 128.

    python3 pool.py path/to/vllm-router 600 8 21000 45 0.002
