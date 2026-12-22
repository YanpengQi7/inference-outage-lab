# inference-outage-lab

What do users see when one of your model servers breaks?

This lab runs two real [vLLM](https://github.com/vllm-project/vllm) replicas behind a [LiteLLM](https://github.com/BerriAI/litellm) gateway, breaks one replica under load, and records what each client got.

## With spare capacity

Light load: 4 requests per second, about 100 tokens each.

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

## Near full load

Here each replica runs at most 4 requests at once, and each answer is 200 tokens. I measured the capacity with `capacity.py`: about 8 requests per second for both replicas, and 5.6 for one alone. One replica is broken for 20 seconds. Each run sends requests for 60 seconds, and each case was run twice.

| Load | Fault | Gateway | Failed or cut off | Answered, but waited over 5s |
| --- | --- | --- | --- | --- |
| 5/s (300 requests) | Killed | default | 2, 7 | 0, 0 |
| 7/s (420 requests) | None | default | 0, 0 | 0, 0 |
| 7/s | Killed | default | 9, 7 | 83, 168 |
| 7/s | Killed | 2s timeout, 2 retries | 43, 45 | 14, 20 |
| 7/s | Killed | 2s timeout, no retries | 67, 73 | 0, 0 |
| 7/s | Frozen | default | 1, 0 | 163, 181 |
| 7/s | Frozen | 2s timeout, 2 retries | 27, 26 | 18, 15 |

**Spare capacity decides how bad it gets.** At 5 requests per second, one replica could carry the load and few users noticed. At 7 it could not, and a queue built up.

**The slow period lasts longer than the outage.** The killed replica was healthy again after about 13 seconds of startup. Requests sent 2 to 17 seconds later still waited a median of 4.0s and 7.6s for the first token. Without a fault it was 0.12s.

**At full load, a timeout is a trade.** It turns long waits into errors. That can be the right choice, but it does not add capacity.

**I expected retries to make things worse. They did not.** With the same timeout, removing the 2 retries raised the errors from 43 and 45 to 67 and 73. This is a small test, and it does not show that retries are safe in a bigger system.

## Refusing extra work early

vLLM can refuse new requests with a 503 when it is full (`--max-num-queued-reqs`). Here each replica runs 4 requests and lets 4 more wait. One replica is killed for 20 seconds. Each case was run twice.

At 7 requests per second (420 requests):

| Setup | Failed or cut off | Answered, but waited over 5s | 95% of answers started within |
| --- | --- | --- | --- |
| No limit | 9, 7 | 83, 168 | 6.1s, 11.0s |
| 2s timeout, 2 retries | 43, 45 | 14, 20 | 4.0s, 5.4s |
| Limit of 8 per replica | 63, 63 | 4, 6 | 1.0s, 1.0s |

**A limit keeps the accepted requests fast.** Half of the refused requests got their error within 0.04s, so the client can try something else. Without a fault, the limit refused nothing.

**You can estimate the failures before the outage.** 7 requests per second come in and one replica can finish 5.6, so 1.4 per second have nowhere to go. The replica was gone for about 33 seconds, which makes about 46. The runs had 46 and 47 failures in that time.

### Two safety features that work against each other

LiteLLM stops using a replica for 5 seconds when more than half of its requests fail. That is a good way to avoid a broken replica. But a full replica that refuses extra work also returns errors.

At 7 requests per second the errors stayed under half, and nothing went wrong. At 14, with one replica gone, the other had to refuse more than half. In the 18 seconds from 2s after the fault until its end:

| Gateway | Answered, of 252 | Per second | Longest time with no answer |
| --- | --- | --- | --- |
| Default | 24, 24 | 1.3 | 4.9s, 4.9s |
| `disable_cooldowns: true` | 98, 98 | 5.4 | 0.7s, 0.3s |

**The gateway took the last healthy replica out of use, because it was protecting itself.** Clients got "No deployments available". With cooldown off, the same replica answered 4 times as many requests.

Turning cooldown off has a cost: the gateway keeps trying the dead replica, and requests fail there too. If you use both features, test them together above your real capacity.

## Limits

- One Apple M5 Pro laptop, both replicas sharing one GPU. No Kubernetes and no NVIDIA GPU yet.
- Because the GPU is shared, the replica that is left gets about 40% faster when the other one breaks. With separate GPUs it would not, so the near-full-load results are probably too kind.
- A small model (Qwen3-0.6B, 4-bit).
- Two runs per case. The direction was the same both times, but the exact numbers moved a lot.
- One extra run was started again because a replica did not become ready within 180 seconds. I did not find the cause.
- Only LiteLLM 1.114.2 with its default routing, and vLLM 0.35.0 with vllm-metal 0.35.0.
- The numbers show how the system behaves. They are not a speed benchmark.

## Run it

You need an Apple silicon Mac with [vllm-metal](https://github.com/vllm-project/vllm-metal), LiteLLM with its proxy (`pip install 'litellm[proxy]'`), and a small model in MLX format. I used `mlx-community/Qwen3-0.6B-4bit`. The scripts use only the Python standard library.

```sh
python lab.py --vllm /path/to/vllm --litellm /path/to/litellm --model /path/to/model \
  --fault hang --seconds 38 --fault-at 10 --fault-end 25 --out results/hang.jsonl
```

`--fault` is `none`, `kill` or `hang`. Add `--gateway-config gateway-timeout.yaml` for the timeout case. For the near-full-load runs, use `--slots 4 --max-tokens 200 --rate 7 --fault-at 10 --fault-end 30 --seconds 60`. Add `--limit 8` to refuse extra work, and `--gateway-config gateway-no-cooldown.yaml` to turn cooldown off. The 14 per second runs use `--rate 14 --seconds 45`. The raw data for all tables is in `results/`.

## Next

- Compare other gateways and Kubernetes health checks
- Repeat on NVIDIA GPUs with a larger model

## License

MIT
