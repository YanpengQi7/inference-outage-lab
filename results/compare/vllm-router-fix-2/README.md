# vLLM Router with the second version of the /render fix, real vLLM 0.36.0

The router is a release build of https://github.com/vllm-project/router/pull/852, commit
`21fc44a9367a764493b04d9ed11a38957c702246`, so `versions` has null for it. This version falls back to `/tokenize` only for the 403
that vLLM sends without `--enable-scale-out`, and remembers that answer for 60 s. It does not remember it for a request with an
`Authorization` header. vLLM ran with default options. All requests had the same 400 word system prompt. No fault, default setup, one
run per case.

| run | file ends with | requests per replica | `/render` calls per replica | `/tokenize` calls per replica | not ok | prefix routing decisions |
|---|---|---|---|---|---|---|
| with `Authorization` | `-1` | 1160 / 0 | 1160 | 1160 | 0 | prefix_hit 1158, prefix_miss 1 (see below) |
| without `Authorization` | `-noauth` | 0 / 1160 | 5 | 1160 | 0 | prefix_hit 1159, prefix_miss 1 |

All `/render` calls got 403 and all `/tokenize` calls got 200. The 5 calls came about 60 s apart. The calls are counted in the logs of
vLLM, which are not in this folder.

`load.py` always sends an `Authorization` header. The second run used a local copy of the lab with two changes, so its `lab_commit`
says `e74b74d-dirty`:

- `load.py` does not send the header.
- `compare.py` waits 3 s after the last request, so that the metrics of the router can be read after it. In the first run they were
  probably read just before the last request was counted, so one is missing.

Time to first token, median / p99: 13 / 22 ms with the header, 13 / 19 ms without it. With one run each, this does not show that one
is faster. At 4 requests/s, these runs do not show what happens when many requests arrive at the moment the 60 s are over.
