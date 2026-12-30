#!/usr/bin/env bash
# Run fault.py against one gateway, with stand-in servers or with real vLLM.
#
#   gateways/run.sh litellm|vllm-router|sglang-router|nginx|envoy default|tuned standin|vllm    (envoy has more setups, see below)
#
# The gateway must be installed. For vllm it needs Docker on an x86 Linux machine with 4 cores and 16 GB, but no GPU: it starts two
# CPU servers with a very small model. The raw data goes to logs/gateways/. Used by .github/workflows/gateways.yml.
set -euo pipefail
cd "$(dirname "$0")/.."
gateway=$1 setup=$2 servers=$3
vllm_image=vllm/vllm-openai-cpu:v0.36.0-x86_64
model=HuggingFaceTB/SmolLM2-135M-Instruct
out=logs/gateways/$gateway-$setup-$servers
rm -rf "$out"
mkdir -p "$out" logs/nginx

urls=(http://127.0.0.1:8101 http://127.0.0.1:8102)
checks=() server_env=()
[ "$setup" = tuned ] && checks=(--health-check-endpoint /health_generate --health-check-interval-secs 5 --health-check-timeout-secs 5)
file=$([ "$setup" = tuned ] && echo -tuned || true)
case $gateway in
  litellm)
    export GATEWAY_KEY=sk-local-test LITELLM_LOCAL_MODEL_COST_MAP=True LITELLM_TELEMETRY=False
    version="LiteLLM $(python -c 'from importlib.metadata import version; print(version("litellm"))')"
    command=(litellm --config "$([ "$setup" = tuned ] && echo gateway-checks.yaml || echo gateway.yaml)" --port 4000) ;;
  vllm-router)
    version="vLLM Router $(python -c 'from importlib.metadata import version; print(version("vllm-router"))')"
    command=(vllm-router --host 127.0.0.1 --port 4000 --worker-urls "${urls[@]}" --prometheus-port 4005 "${checks[@]}") ;;
  sglang-router)
    version="SGLang Router $(python -c 'from importlib.metadata import version; print(version("sglang-router"))')"
    command=(sglang-router launch --host 127.0.0.1 --port 4000 --worker-urls "${urls[@]}" --prometheus-port 4005 "${checks[@]}") ;;
  nginx)
    version="$(nginx -v 2>&1 | sed 's/.*nginx.\([0-9.]*\).*/nginx \1/')"
    command=(nginx -p "$PWD/logs/nginx/" -c "$PWD/gateways/nginx$file.conf" -g 'daemon off; error_log stderr;') ;;
  envoy)
    version="Envoy $(envoy --version | grep -o '[0-9]*\.[0-9]*\.[0-9]*' | head -1)"
    config=gateways/envoy$file.yaml
    # reuse: like tuned, but the checks share a connection, which is Envoy's default
    # reuse-keepalive: like reuse, but vLLM keeps an idle connection for 75 seconds instead of 5
    # reuse-2-checks: like reuse, but a server is out only after 2 failed checks
    if [[ $setup = reuse* ]]; then
      config=logs/envoy-$setup.yaml
      grep -v "reuse_connection: false" gateways/envoy-tuned.yaml >"$config"
      case $setup in
        reuse-keepalive) server_env=(-e VLLM_HTTP_TIMEOUT_KEEP_ALIVE=75) ;;
        reuse-2-checks) sed -i 's/unhealthy_threshold: 1/unhealthy_threshold: 2/' "$config" ;;
      esac
    fi
    rm -f logs/envoy-health.jsonl
    command=(envoy -c "$config" --component-log-level hc:debug) ;;
  *) echo "unknown gateway $gateway" >&2; exit 2 ;;
esac

ready() { for _ in $(seq 200); do curl -sf -m 5 "$1/health" >/dev/null && return; sleep 2; done; echo "$1 is not ready" >&2; exit 1; }
start_gateway() { "${command[@]}" >"logs/gateways/$gateway-$setup-$servers.log" 2>&1 & gateway_pid=$!; }
clean() { kill "${gateway_pid:-}" 2>/dev/null || true; mv logs/envoy-health.jsonl "$out/health.jsonl" 2>/dev/null || true; [ "$servers" = standin ] || docker rm -f vllm-1 vllm-2 >/dev/null 2>&1 || true; }
trap clean EXIT

# The same load for both kinds of servers. 2 minutes, because some gateways look at a server only once a minute.
options=(--gateway http://127.0.0.1:4000 --rate 2 --fault-seconds 120)
label="$version, $setup"

if [ "$servers" = standin ]; then
  start_gateway
  python fault.py "${options[@]}" --faults engine,hang,kill --label "$label, stand-in servers" --out "$out"
  exit
fi

for n in 1 2; do  # one after the other, so that the second one finds the model on the disk
  docker run -d --name "vllm-$n" --shm-size 1g -p "127.0.0.1:810$n:8000" -v "$HOME/.cache/huggingface:/root/.cache/huggingface" \
    --cpuset-cpus "$((2 * n - 2)),$((2 * n - 1))" -e VLLM_CPU_OMP_THREADS_BIND=nobind -e OMP_NUM_THREADS=2 -e VLLM_CPU_KVCACHE_SPACE=1 \
    "${server_env[@]}" "$vllm_image" "$model" --served-model-name m --max-model-len 2048 --dtype float32 --enforce-eager >/dev/null
  ready "http://127.0.0.1:810$n"
  # /health can say 200 more than a minute before the first answer is there, so wait for real answers
  python load.py --url "http://127.0.0.1:810$n" --rate 1 --seconds 5 --max-tokens 20 --timeout 300 --out "$out/warm-$n.jsonl"
  if grep -q '"result": "\(failed\|cut\)"' "$out/warm-$n.jsonl"; then echo "vllm-$n failed during the warm-up" >&2; docker logs "vllm-$n" 2>&1 | tail -50; exit 1; fi
done
label="$label, vLLM $(curl -s "${urls[0]}/version" | grep -o '[0-9][0-9.]*' | head -1)"
start_gateway

engine='$(grep -l [E]ngineCore /proc/[0-9]*/cmdline | cut -d/ -f3)'
measure() { # name, command that breaks vllm-1, command that repairs it
  for url in "${urls[@]}"; do ready "$url"; done
  echo "=== $1"
  python fault.py "${options[@]}" --break "$2" --fix "$3" --label "$label" --out "$out"
  mv "$out/own.jsonl" "$out/$1.jsonl"
}
measure engine "docker exec vllm-1 sh -c 'kill -STOP $engine'" "docker exec vllm-1 sh -c 'kill -CONT $engine'"
measure hang "docker pause vllm-1" "docker unpause vllm-1"
measure kill "docker kill vllm-1" "docker start vllm-1"
