# Finding and handling a stuck model server

Status: tested in a lab, not used in production.

## The problem

A vLLM server has an API process and an engine process. If the engine gets stuck, the API process keeps running. It accepts requests, sends status 200, and then sends no tokens.

From the outside this looks like a healthy server with nothing to do. This is what one server reported while its engine was frozen and 2 requests per second were coming in:

| Signal | Value |
| --- | --- |
| `/health` | 200 |
| Requests running, waiting | 0, 0 |
| HTTP status | only 2xx |
| New records in the first-token histogram | none |

In a second recording, two requests were running when the engine froze. The running count then stayed at 2 the whole time.

On Kubernetes, with `/health` for both probes, the stuck replica stayed in the Service and nearly half of all requests failed until the test ended.

## Goals

- Stop sending users to a stuck replica within 10 seconds.
- Tell a person in about 1 minute, even when there is no traffic.
- Do not remove or restart a replica only because it is busy.

Not covered: wrong answers, slow answers after the first token, and faults in the gateway.

## What users should get (SLO)

**99% of requests get their first token within 2.5 seconds, over 28 days.** 2.5 seconds is a bucket in vLLM's histogram, so it can be measured exactly. The numbers are a starting point. Change them to fit your product.

- Good requests: `vllm:time_to_first_token_seconds_bucket{le="2.5"}`
- All requests: `http_requests_total` for the completion endpoints, without 4xx

**Do not use the histogram's own count as the total.** A request that never got a token is not in the histogram. With that total, a stuck server scores 100%.

If one of two replicas is stuck and stays in the Service, about half of the requests fail. That uses the whole 28 day budget in about 13 hours.

## Finding it

| Alert | How it works | Needs |
| --- | --- | --- |
| `VllmCannotGenerate` | Calls `/health_generate`, which makes the engine do real work | A blackbox exporter |
| `VllmRequestsWithoutTokens` | Requests end but no tokens are made | Traffic, and clients that give up |
| `VllmDown` | `/metrics` does not answer | Nothing |
| `VllmSloFastBurn`, `VllmSloSlowBurn` | The error budget is used too fast | Traffic |

I recorded `/metrics` from a real server in ten situations and replayed the recordings through these rules and three common ones. Times are from the start of the fault. It lasted 120 seconds in the first four, 95 in the four that follow the overload, and 40 in the last.

| Situation | `VllmCannotGenerate` | `VllmRequestsWithoutTokens` | `VllmDown` | Common alerts: 5xx, slow first token, long queue |
| --- | --- | --- | --- | --- |
| Engine stuck, short answers | 45s | 90s | no | not during the fault |
| Engine stuck, long answers | 45s | 90s | no | not during the fault |
| Engine stuck, no traffic | 45s | no | no | no |
| Whole pod frozen | 45s | no | 30s | no |
| Too much load, no fault | no | no | no | slow first token and long queue, 45s |
| Engine killed | 45s | no | 45s | no |
| Traffic stops, no fault | no | no | no | no |
| KV cache full, no fault | no | no | no | slow first token and long queue, 45s |
| Very long prompts, no fault | no | no | no | slow first token and long queue, 45s |
| Engine stuck, first 40 seconds only | no, too early | no | no | no |

**The common first-token alert fired only after the fault was over.** While the engine was stuck there was nothing to measure. When it came back, the old requests got their first tokens and were counted as slow.

**A killed engine is easy to see, a stuck one is not.** When I killed the engine process, the API server went down with it. `/health` and `/metrics` stopped answering within 5 seconds.

**In the first 30 seconds, a stuck engine looks like a server that nobody uses.** In both recordings `/health` said 200 and none of the metrics I saved moved. Only `/health_generate` was different: its first failure was recorded 10 seconds after the freeze. The 40 second recording ends too early for any alert. `VllmCannotGenerate` was waiting to fire, and it needs 45 seconds.

**A full KV cache or very long prompts did not cause a false page.** In one recording the KV cache was 81% to 100% full, with 346 preemptions and up to 156 requests waiting. In the other, prompts of 12,000 words arrived twice per second, and up to 118 requests waited. `/health_generate` answered 200 every time, so `VllmCannotGenerate` did not even start to wait. This is one recording of each. It also has a simple reason: a busy engine only answers that it is busy. The same reason is the blind spot described in the main README.

I also ran the real thing once: Prometheus 3.17.0 and blackbox exporter 0.30.0 with these config files, watching a server whose engine I froze. `VllmCannotGenerate` fired after 61 seconds and `VllmRequestsWithoutTokens` after 91. The time depends on where the fault falls between two checks.

The SLO alerts are slower on purpose. In a test with made-up data, with one of two replicas stuck, the fast one fired between 15 and 20 minutes and the slow one between 40 and 50. They are there for problems that nobody thought of. They are not the way to find a stuck engine. `check.py` prints them but does not judge them, because a recording has only a few minutes of data. In the live run they fired after 48 seconds, but only because Prometheus had just started and had no older data. Expect that on a new setup.

**A server that is still loading its model does not page.** `VllmCannotGenerate` and `VllmDown` only fire for a server that worked at some time in the last day. Without this, every rollout of a model that loads for more than about 45 seconds would page. So a new server that never starts does not page either: watch the rollout for that. `slo_test.yml` covers this with made-up data.

## Handling it

**Readiness: use `/health_generate` with short limits.** 2 second limit, every 3 seconds, 2 failures. In the Kubernetes test the replica left the Service after 7 seconds. With the 20 second limit from the vLLM guide it took 64. Under heavy overload the short limits did not remove any replica.

**Liveness: keep `/health` at first, and let the alert call a person.** Readiness stops the harm to users, but the capacity stays gone until someone restarts the pod.

**Later, consider `/health_generate` for liveness too.** In the test the stuck replica was back after 52 and 56 seconds with no person involved. Turn it on only if all of these are true:

- You do not use vLLM's sleep mode. A sleeping engine fails this check, so Kubernetes would restart it.
- You tested it with your own model and your longest prompts, above your real capacity.
- The other replicas can carry the load during a restart. Large models can take many minutes to load, not the seconds in this lab.
- You save logs and GPU state before the restart, or accept losing them.

The danger is a cause that hits every replica at once, such as a bad driver. Readiness then removes all of them, and liveness restarts all of them together, again and again.

## Other choices

| Choice | Why not |
| --- | --- |
| Only a short client timeout | Users still hit the stuck replica, and it does not come back |
| Only alerts on 5xx | A stuck engine sends status 200 |
| Only the gateway's cooldown | It can also remove the last healthy replica. See "Two safety features" in the main README |
| Restart on "requests without tokens" | It needs traffic, and it takes 90 seconds |

## Rolling it out

1. Add the blackbox check and the alerts. Send them to a chat channel for a week and look at each one.
2. Change readiness on one replica, then on all of them.
3. Freeze an engine in staging, as `k8s/run.py` does. Check that the replica leaves the Service and that the alert arrives.
4. Decide about liveness with the list above.

## What to do when the page arrives

1. Is the pod out of the Service? If not, remove it by changing its label. Deleting it also works, but you lose the evidence.
2. Can the other replicas carry the load? If not, add one or refuse extra work early.
3. Save the vLLM log, `nvidia-smi` and kernel messages from the node.
4. Delete the pod. If the new one gets stuck on the same node, take the node out of use.
5. If every replica is stuck, do not only restart them. Look for a shared cause: a new version, a driver, or one kind of request.

## What this does not show

- The fault is a process frozen with `SIGSTOP`, on one Mac. A real GPU hang may look different.
- Small models, vLLM 0.35.0 only. Metric names and behavior can change between versions.
- Each situation was recorded once. The two stuck recordings with traffic gave the same alert times.
- `VllmRequestsWithoutTokens` can fire on a quiet server if the only client in that minute gives up before its first token.
- In the recordings, a script made the `/health_generate` calls. The live run used the blackbox exporter, with one server and no Kubernetes.
- If a whole pod is frozen, its requests are not counted in its metrics. Measure the SLO at the gateway or the client if you can.
