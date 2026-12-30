#!/usr/bin/env bash
# How long does /health_generate take on a healthy vLLM server? No fault and no gateway.
#
#   gateways/health-generate.sh v0.36.0
#
# First one normal request, as soon as /health says 200. Then one call with a lot of patience, and a normal request one second
# behind it. Then once per second with a limit of 10 seconds:
# 60 times while the server is idle and 60 times while it gets 2 requests per second, and /health next to it.
# Writes logs/health-generate/VERSION.csv. Needs Docker on an x86 Linux machine, but no GPU.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$1
url=http://127.0.0.1:8101
out=logs/health-generate/$version.csv
mkdir -p "$(dirname "$out")"
trap 'docker logs vllm-1 >"logs/health-generate/$version.log" 2>&1; docker rm -f vllm-1 >/dev/null' EXIT

docker run -d --name vllm-1 --cap-add SYS_PTRACE --shm-size 1g -p 127.0.0.1:8101:8000 --cpuset-cpus 0,1 -e VLLM_CPU_OMP_THREADS_BIND=nobind \
  -e OMP_NUM_THREADS=2 -e VLLM_CPU_KVCACHE_SPACE=1 "vllm/vllm-openai-cpu:$version-x86_64" HuggingFaceTB/SmolLM2-135M-Instruct \
  --served-model-name m --max-model-len 2048 --dtype float32 --enforce-eager >/dev/null
for _ in $(seq 200); do curl -sf -m 5 "$url/health" >/dev/null && break; sleep 2; done
sleep 3  # /health says 200 now. How long does the first real answer take?
python load.py --url "$url" --rate 1 --seconds 1 --max-tokens 20 --timeout 300 --out "logs/health-generate/$version-first.jsonl"
echo "the first request after /health said 200: $(tail -1 "logs/health-generate/$version-first.jsonl")"

echo "state,check,status,seconds" >"$out"
ask() { # state, path, limit
  echo "$1,$2,$(curl -s -m "${3:-10}" -o /dev/null -w '%{http_code},%{time_total}' "$url$2" || true)" >>"$out"
}
docker exec vllm-1 sh -c 'pip install -q py-spy || uv pip install -q --system py-spy || uv pip install -q py-spy' >/dev/null 2>&1 || true
grep -m1 "model name" /proc/cpuinfo
ask first "/health_generate?timeout_s=170" 180 &
first=$!
sleep 1
python load.py --url "$url" --rate 1 --seconds 1 --max-tokens 20 --timeout 180 --out "logs/health-generate/$version-behind.jsonl" &
behind=$!
sleep 3
if kill -0 $first 2>/dev/null; then  # still not back: where is the engine?
  docker exec vllm-1 sh -c 'for p in $(grep -l [E]ngineCore /proc/[0-9]*/cmdline | cut -d/ -f3); do py-spy dump --native --pid $p; done' \
    >"logs/health-generate/$version-stack.txt" 2>&1 || true
fi
wait $first $behind
echo "a normal request sent 1 second after the first call: $(tail -1 "logs/health-generate/$version-behind.jsonl")"
for _ in $(seq 60); do ask idle /health; ask idle /health_generate; sleep 1; done
python load.py --url "$url" --rate 2 --seconds 200 --max-tokens 20 --out "logs/health-generate/$version-load.jsonl" &
sleep 5
for _ in $(seq 60); do
  kill -0 $! 2>/dev/null || break  # only while the load runs
  ask busy /health; ask busy /health_generate; sleep 1
done
wait

python - "$out" <<'END'
import csv, collections, sys
groups = collections.defaultdict(list)
for r in csv.DictReader(open(sys.argv[1])):
    groups[r["state"], r["check"]].append((r["status"], float(r["seconds"])))
for (state, check), rows in groups.items():
    times = sorted(t for _, t in rows)
    print(f"{state:5} {check:17} {len(rows)} asked, {sum(s != '200' for s, _ in rows)} not 200, "
          f"median {times[len(times) // 2]:.3f}s, {sum(t > 5 for t in times)} over 5s, longest {times[-1]:.3f}s")
END
