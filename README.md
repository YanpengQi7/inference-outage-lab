# inference-outage-lab

What do users see when one of your model servers breaks?

This lab runs two real [vLLM](https://github.com/vllm-project/vllm) replicas behind a [LiteLLM](https://github.com/BerriAI/litellm) gateway, breaks one replica under load, and records what each client got.

## First results

| Fault on 1 of 2 replicas, for 15s | Requests sent during the fault | Failed | Waited over 1s | Longest wait for the first token |
| --- | --- | --- | --- | --- |
| Killed | 60, 60 | 2, 2 | 0, 0 | under 1s |
| Frozen (connects, never answers) | 60, 60 | 0, 0 | 28, 29 | 15.2s, 15.1s |
| Frozen, with a 2s timeout and 2 retries | 60, 60 | 2, 2 | 16, 14 | 4.1s, 4.1s |

Each case was run twice, and both numbers are shown.

**A frozen replica is worse than a dead one.** When a replica was killed, the gateway moved away from it within about 3 seconds. When it was frozen, the gateway kept sending it about half of the requests until it came back. In one run where the freeze lasted 36 seconds, 12 of 144 requests failed because the client gave up after 30 seconds.

**A short timeout helps a lot, but it is not a full fix.** The longest wait fell from 15s to 4s. The gateway still tried the frozen replica again and again.

**Healthy does not mean fast.** After the killed replica was started again, about 10 requests waited 1 to 6 seconds for their first token, even though `/health` had already returned 200.

**One answer was cut off in each kill run.** The request that was running on the killed replica stopped half way. The gateway cannot retry it, because the user has already seen part of the answer.

## Limits

- One Apple M5 Pro laptop, both replicas sharing one GPU. No Kubernetes and no NVIDIA GPU yet.
- A small model (Qwen3-0.6B, 4-bit), 4 requests per second, 100 tokens each. This is a light load, so one replica could easily carry all of it.
- Only LiteLLM 1.114.2 with its default routing, and vLLM 0.35.0 with vllm-metal 0.35.0.
- The numbers show how the system behaves. They are not a speed benchmark.

## Run it

```sh
python lab.py --vllm /path/to/vllm --litellm /path/to/litellm --model /path/to/model \
  --fault hang --seconds 38 --fault-at 10 --fault-end 25 --out results/hang.jsonl
```

`--fault` is `none`, `kill` or `hang`. Add `--gateway-config gateway-timeout.yaml` for the timeout case. The raw data for the table is in `results/`.

## Next

- Run near full load, where losing one replica also overloads the other
- Compare other gateways and Kubernetes health checks
- Repeat on NVIDIA GPUs with a larger model
