# Rerun on dd6a0c1

dd6a0c1 is 00e15ca plus one fix: next to Program scheduling, a request that is passed through and is not a Program request no longer waits for the render call of a full worker.

Only the main measurements were repeated. The results for main and all other measurements are in [../00e15ca](../00e15ca). That folder also explains the scripts.

- `real-*.log`: two real vLLM 0.36.0 servers, three policies, three runs. No request failed after any of the 27 bursts.
- `breaker-*.log`: the script from the issue, three runs. 0 of 680 requests failed 5 s or more after the burst.
- `long-*.log`: one of four workers full, `--disable-retries`, 65 seconds, two policies, one run. 70 requests failed with `round_robin`, 426 with `cache_aware`.
