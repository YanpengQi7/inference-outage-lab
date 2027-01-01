# vLLM Router: a full queue opens the circuit breaker

Data for [vllm-project/router#871](https://github.com/vllm-project/router/issues/871), measured on 2027-01-01 (macOS arm64).

- `main-*.log`: router built from main 2492f96. `fix-*.log`: main plus the fix, commit 5bfa87c.
- `breaker.py` is the script from the issue (by jinhojun). I only made the router binary and the ports settable:
  `ROUTER=path/to/vllm-router PORT=18100 python breaker.py`
- `faulted.py`: one of four workers answers every request with a 503, once with the message of a faulted vLLM engine, once with the message of a full queue.

The engines are small HTTP servers, not real vLLM.
