# vLLM Router with the fix for a 403 on /render, real vLLM 0.36.0

The router is a release build of https://github.com/vllm-project/router/pull/852, commit
`78b0827bd58ebc281dde264849a37e5eca417f7d`, so `versions` has null for it. vLLM ran with default options, without
`--enable-scale-out`. All requests had the same 400 word system prompt. One run per case.

| run | requests per replica before the fault | not ok | ok, first token after more than 2 s | prefix routing decisions |
|---|---|---|---|---|
| no fault, default | 1160 / 0 in the whole run | 0 | 0 | prefix_hit 1159, prefix_miss 1 |
| engine frozen, default | 80 / 0 | 451 | 48 | prefix_hit 769, load_imbalance 389, prefix_miss 1 |
| engine frozen, tuned | 80 / 0 | 65 | 0 | prefix_hit 1146, load_imbalance 13, prefix_miss 1 |

In the run without a fault, each vLLM server answered 1160 times 403 on `/render` and 1160 times 200 on `/tokenize`.

The runs without the fix, in `none-vllm` and `engine-vllm`, used version 0.1.18.1 from PyPI. The fix is on newer code, so the two
differ by more than the fix.
