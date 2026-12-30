#!/usr/bin/env bash
# Freeze the engine of one of two stand-in servers on Kubernetes, and wait for the alert. Use a new, empty test cluster:
#   kind create cluster && slo/k8s-test/run.sh
set -euo pipefail
cd "$(dirname "$0")/../.."

# The stand-in does not know the option timeout_s of vLLM, so leave it out here.
kubectl create configmap slo --from-file=slo/vllm.rules.yml --from-file=slo/blackbox.yml \
  --from-file=prometheus-kubernetes.yml=<(sed 's/?timeout_s=5//' slo/prometheus-kubernetes.yml)
kubectl create configmap standin --from-file=standin.py
kubectl apply -f slo/k8s-test/monitoring.yaml
for name in vllm blackbox prometheus; do kubectl rollout status "deployment/$name" --timeout=300s; done

ask() { kubectl exec deploy/prometheus -- promtool query instant http://localhost:9090 "$1"; }
firing='ALERTS{alertstate="firing"}'

echo "Waiting until Prometheus has seen both servers work"
for _ in $(seq 60); do
  [ "$(ask 'probe_success{job="vllm-generate"} == 1' | grep -c instance)" = 2 ] && break
  sleep 2
done
ask 'probe_success{job="vllm-generate"}'
[ "$(ask 'probe_success{job="vllm-generate"} == 1' | grep -c instance)" = 2 ]
sleep 60  # longer than an alert needs
[ -z "$(ask "$firing")" ] || { echo "An alert fired without a fault:"; ask "$firing"; exit 1; }

pod=$(kubectl get pods -l app=vllm -o jsonpath='{.items[0].metadata.name}')
signal() { kubectl exec "$pod" -- sh -c "kill -$1 \$(grep -l '[E]ngineCore' /proc/[0-9]*/cmdline | cut -d/ -f3)"; }
signal STOP
start=$SECONDS
echo "Froze the engine of $pod"
until ask "$firing" | grep -q VllmCannotGenerate; do
  [ $((SECONDS - start)) -lt 180 ] || { echo "No alert within 180 seconds"; exit 1; }
  sleep 2
done
echo "VllmCannotGenerate fired after $((SECONDS - start)) seconds:"
ask "$firing"
[ "$(ask "$firing" | grep -c .)" = 1 ] && ask "$firing" | grep -q "instance=\"default/$pod\""
kubectl get pods -l app=vllm  # /health still says 200, so both are ready
[ "$(kubectl get pods -l app=vllm --no-headers | grep -c '1/1')" = 2 ]

signal CONT
until [ -z "$(ask "$firing")" ]; do
  [ $((SECONDS - start)) -lt 300 ] || { echo "The alert did not end"; exit 1; }
  sleep 2
done
echo "The engine runs again, and the alert ended."
