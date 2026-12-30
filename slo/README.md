# Alert rules for a vLLM server that hangs

When the engine of a vLLM server hangs, `/health` still says 200, `/metrics` still answers, and requests still get status 200. They just never get a token. These Prometheus rules notice that in about a minute.

| Alert | Fires when | Needs |
| --- | --- | --- |
| `VllmCannotGenerate` | `/health_generate` fails: the engine does no work | The [blackbox exporter](https://github.com/prometheus/blackbox_exporter) |
| `VllmRequestsWithoutTokens` | Requests end with status 200, but no token was made | Only vLLM's own metrics, and clients that give up |
| `VllmDown` | `/metrics` does not answer | Only vLLM's own metrics |
| `VllmSloFastBurn`, `VllmSloSlowBurn` | Too many requests wait over 2.5 seconds for the first token | Only vLLM's own metrics |

## Install

1. Copy [vllm.rules.yml](vllm.rules.yml) into your Prometheus rules.
2. Add the two jobs from [prometheus-kubernetes.yml](prometheus-kubernetes.yml), or from [prometheus.yml](prometheus.yml) for a fixed list of servers. Keep the job names `vllm` and `vllm-generate`, because the rules use them.
3. Run the blackbox exporter with the module from [blackbox.yml](blackbox.yml).

If you skip step 3, only `VllmCannotGenerate` is missing. It is the fastest one, and the only one that works without traffic.

`VllmRequestsWithoutTokens` is also in [awesome-prometheus-alerts](https://github.com/samber/awesome-prometheus-alerts/blob/master/dist/rules/vllm/embedded-exporter.yml), as `VllmAnswersWithoutTokens`. The condition is the same, but that one looks at 2 minutes instead of 1, waits 1 minute instead of 30 seconds, and has the severity `critical` instead of `page`. So it fires later.

With the Prometheus Operator, put the jobs into `additionalScrapeConfigs` and make a `PrometheusRule` from the rules. The label must be one that your Prometheus looks for:

```sh
{ printf 'apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata: {name: vllm, labels: {release: prometheus}}\nspec:\n'
  sed 's/^/  /' vllm.rules.yml; } | kubectl apply -f -
```

## What to change

- **The SLO.** 2.5 seconds and 99% are a starting point. The limit must be a bucket of vLLM's histogram.
- **The severity labels** `page` and `ticket`, to fit your Alertmanager.
- **Scrape interval.** `VllmRequestsWithoutTokens` looks at one minute, so scrape at least every 30 seconds.

**Probe every pod, not the Service.** A Service leaves out a pod that is not ready, or answers from a healthy one. Then the check is green while a server hangs.

## Tested how

- `python check.py` replays ten recordings of a real vLLM 0.35.0 server, with and without a fault, and checks which alerts fire.
- `promtool test rules slo_test.yml` tests the slow SLO alerts and a server that is still loading its model.
- [k8s-test/run.sh](k8s-test/run.sh) runs Prometheus, the blackbox exporter and two stand-in servers on a Kubernetes cluster, freezes one engine, and waits for the alert. In a run on GitHub Actions it fired after 55 seconds and named the right pod, while Kubernetes still showed both pods as ready.

GitHub Actions runs all three. I have not used the rules in production, and I did not test the `PrometheusRule` on a cluster. [DESIGN.md](DESIGN.md) has the measurements, the choice of probes, and what to do when the page arrives.
