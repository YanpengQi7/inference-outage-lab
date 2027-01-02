# vLLM Router: a full queue opens the circuit breaker

**The newest data, with real vLLM, is in [00e15ca](00e15ca). [dd6a0c1](dd6a0c1) repeats the main measurements on the final commit.** The files here are from an earlier version of the fix.

Data for [vllm-project/router#871](https://github.com/vllm-project/router/issues/871), measured on 2027-01-01 (macOS arm64).

- `main-*.log`: router built from main 2492f96. `fix-*.log`: main plus the fix, commit 41ae1ab.
- `breaker.py` is the script from the issue (by jinhojun). I only made the router binary and the ports settable:
  `ROUTER=path/to/vllm-router PORT=18100 python breaker.py`
- `faulted.py`: one of four workers answers every request with a 503, once with the message of a faulted vLLM engine, once with the message of a full queue.
- `one-full.py`, `one-full.log`: four workers, and the one that a session maps to is always full. 200 requests of this session for each policy, one run. `/v1/custom` is a path that the router passes through unchanged.
  `python one-full.py path/to/vllm-router consistent_hash 19100 /v1/chat/completions`

An earlier version of the fix (5bfa87c) did not skip the full worker on a retry. With the hash policies all 200 requests of such a session failed. That is why `one-full.py` exists.

The engines are small HTTP servers, not real vLLM.
