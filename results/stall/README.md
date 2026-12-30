# Should a router avoid a worker that sends no output?

vLLM Router, two stand-in model servers (`standin.py`), and a frozen engine process (`SIGSTOP`). A frozen server still answers `/health`
and sends response headers. This is not real vLLM, and no GPU was used.

4 streaming requests per second with the same 400 word system prompt, so cache routing sends them all to one server. Clients give up
after 30 s. The engine of the busier server is frozen 20 s after the start. "Affected" is a request sent during the freeze that failed
or waited more than 2 s for its first token.

| router | affected, 240 s freeze (of about 960) | affected, 60 s freeze (of about 240) |
|---|---|---|
| default | 511, 520 | 131, 131 |
| `--worker-canary-interval-secs 5` | 512, 511 | 131, 131 |
| `--worker-canary-interval-secs 1 --health-check-timeout-secs 2 --health-failure-threshold 1` | 511, 520 | 131, 131 |
| avoid a worker that is silent for 10 s | 45, 45 | 41, 41 |

Two runs each, in `canary/`. The router is vLLM Router at a4f4651 with [PR 852](https://github.com/vllm-project/router/pull/852). The
last row (`stall10-*`) is a prototype on the same code, turned on with an environment variable, so `args` is empty in those files.

## All cases, option off and on

`feat-off-*` and `feat-on-*`: the final version of the change, commit 4314537 on a4f4651, without and with
`--worker-stall-timeout-secs 10`. Two rounds, all cases of a round at the same time on one Mac.

| case | off: affected | on: affected | off: share of the busier server | on |
|---|---|---|---|---|
| engine frozen for 240 s | 511, 511 | 45, 45 | 66% | 23% |
| engine frozen for 60 s | 131, 131 | 41, 41 | 80% | 64% |
| both engines frozen for 60 s | 232, 232 | 233, 233 | 87% | 84% |
| overload | 696, 696 | 696, 696 | 64% | 64%, 63% |
| 8 s before the first token | 0, 0 | 0, 0 | 100% | 100% |
| 13 s before the first token, several requests at a time | 0, 0 | 0, 0 | 100% | 100% |
| 13 s before the first token, one or two at a time | 0, 0 | 0, 0 | 100% | 100% |
| whole answers of 20 s, no streaming | 0, 0 | 0, 0 | 100% | 100% |
| streaming and long whole answers mixed | 0, 0 | 0, 0 | 100% | 100% |
| idle for 30 s | 0, 0 | 0, 0 | 100% | 100% |
| both servers slow for 60 s | 0, 0 | 0, 0 | 100% | 100% |

In the cases without a fault, a share below 100% would be a false alarm, except in overload, where the router also balances the load.
The limit for "affected" is higher in the slow cases, see `CASES` in `stall.py`. The first line of each file has the totals.

The 13 s cases start requests one after the other, so some request got output at least every few seconds. Many such requests at the
same moment were not tested here.

Run it again: `python stall.py --bin ROUTER --case all --args="--worker-stall-timeout-secs 10" --out out/on`
