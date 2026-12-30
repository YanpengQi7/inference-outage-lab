"""Rebuild every table in README.md and slo/DESIGN.md from the committed raw data, and compare it with the text.

python rebuild.py --promtool promtool            check everything
python rebuild.py --promtool promtool --print    also print the rebuilt tables

Needs promtool, but no vLLM, no gateway and no GPU. Uses only the standard library.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys

import chart
from chart import HERE, bad, late_fault, load, sent

sys.path.insert(0, os.path.join(HERE, "slo"))
import check  # noqa: E402

README, DESIGN = "README.md", "slo/DESIGN.md"
# The old result files do not say when the fault was. These are the values from "Run it" in the README, in seconds.
LIGHT = (10, 25)
HEAVY = (10, 30)
RESTARTED = 43  # the killed replica was healthy again about 13s after HEAVY ended. That time was printed, not saved


def runs(name):
    return [load(f"{name}-{i}")[1] for i in (1, 2)]


def pair(values, form="{}"):
    return ", ".join(form.format(v) for v in values)


def slower(rows, seconds):
    return [r for r in rows if r["ttft"] is not None and r["ttft"] > seconds]


def ok(rows):
    return [r for r in rows if r["result"] == "ok"]


def first_token(rows, start, end):
    return statistics.median(r["ttft"] for r in sent(rows, start, end) if r["ttft"] is not None)


def p95(rows):
    v = sorted(r["ttft"] for r in ok(rows))
    return v[int(.95 * len(v))]


def summary():
    first = {n: [chart.first_minute(f"k8s-{n}-engine-r2-{i}") for i in (1, 2)] for n in ("docs", "fast")}
    codes = {r["status"] for rows in first["docs"] for r in bad(rows)}
    during = {n: [sent(rows, *LIGHT) for rows in runs(n)] for n in ("kill", "hang", "hang-timeout")}

    def waited(name):
        return pair(len(slower(rows, 1)) for rows in during[name])

    def longest(name):
        return f"{max(r['ttft'] or 0 for rows in during[name] for r in rows):.1f}s"

    def answered(name):
        return pair(len(ok(late_fault(f"{name}-{i}"))) for i in (1, 2))

    light_, full = "LiteLLM, light load", "LiteLLM, 14 requests per second"
    return [
        ["What breaks (1 of 2 replicas)", "In front of it", "What clients saw", "With one setting changed"],
        ["The engine freezes, its API server still answers", "Kubernetes, `/health` as the readiness probe",
         f"{pair(len(bad(r)) for r in first['docs'])} of {len(first['docs'][0])} failed, "
         f"all with status {'/'.join(map(str, sorted(codes)))}",
         f"`/health_generate` as a fast readiness probe: {pair(len(bad(r)) for r in first['fast'])} failed"],
        ["The whole server freezes", light_, f"{waited('hang')} of {len(during['hang'][0])} waited over 1s, up to {longest('hang')}",
         f"2s timeout and 2 retries: {waited('hang-timeout')} waited, up to {longest('hang-timeout')}, "
         f"and {pair(len(bad(r)) for r in during['hang-timeout'])} failed"],
        ["The server is killed", light_, f"{pair(len(bad(r)) for r in during['kill'])} of {len(during['kill'][0])} failed, "
         f"{'nobody' if waited('kill') == '0, 0' else waited('kill')} waited over 1s", ""],
        ["The server is killed, and the other one refuses extra work", full,
         f"{answered('load14-kill-limit')} of {len(late_fault('load14-kill-limit-1'))} answered",
         f"`disable_cooldowns: true`: {answered('load14-kill-limit-nocooldown')} answered"]]


def light():
    out = [["Fault on 1 of 2 replicas, for 15s", "Requests sent during the fault", "Failed", "Waited over 1s",
            "Longest wait for the first token"]]
    for label, name in (("Killed", "kill"), ("Frozen (connects, never answers)", "hang"),
                        ("Frozen, with a 2s timeout and 2 retries", "hang-timeout")):
        during = [sent(rows, *LIGHT) for rows in runs(name)]
        longest = [max(r["ttft"] or 0 for r in rows) for rows in during]
        out.append([label, pair(map(len, during)), pair(len(bad(d)) for d in during), pair(len(slower(d, 1)) for d in during),
                    "under 1s" if max(longest) < 1 else pair(longest, "{:.1f}s")])
    return out


def standin_engine():
    out = [["Gateway", "Requests during the freeze", "Failed", "Waited over 1s", "Longest wait for the first token"]]
    for label, name in (("Default", "standin-engine"), ("2s timeout, 2 retries", "standin-engine-timeout")):
        during = [sent(rows, *LIGHT) for rows in runs(name)]
        out.append([label, pair(map(len, during)), pair(len(bad(d)) for d in during), pair(len(slower(d, 1)) for d in during),
                    pair((max(r["ttft"] or 0 for r in d) for d in during), "{:.1f}s")])
    return out


def gateways():
    def hit(gateway, setup, prompts):
        counts = []
        for name in [f"{gateway}-{setup}-engine-{p}-{i}" for p in prompts for i in (1, 2)]:
            head, rows = load(f"compare/engine-standin/{name}")
            during = sent(rows, head["fault_began"], head["fault_ended"])
            counts.append(sum(r["result"] != "ok" or r["ttft"] > 2 for r in during))
        low, high = min(counts), max(counts)
        return str(low) if low == high else f"{low} to {high}"

    both_kinds = ("unique", "shared")
    cases = (("LiteLLM", "litellm", "checks", both_kinds), ("production-stack router", "production-stack", "tuned", both_kinds),
             ("SGLang Router, different prompts", "sglang-router", "tuned", ("unique",)),
             ("SGLang Router, same system prompt", "sglang-router", "tuned", ("shared",)),
             ("vLLM Router", "vllm-router", "tuned", both_kinds))
    return [("Gateway", "Hit, default settings", "Hit, with a check that runs the engine"),
            *((name, hit(g, "default", p), hit(g, setup, p)) for name, g, setup, p in cases)]


def heavy():
    out = [["Load", "Fault", "Gateway", "Failed or cut off", "Answered, but waited over 5s"]]
    for load_, fault, gateway, name in (
            ("5/s ({} requests)", "Killed", "default", "load5-kill"),
            ("7/s ({} requests)", "None", "default", "load7-none"),
            ("7/s", "Killed", "default", "load7-kill"),
            ("7/s", "Killed", "2s timeout, 2 retries", "load7-kill-timeout"),
            ("7/s", "Killed", "2s timeout, no retries", "load7-kill-timeout-noretry"),
            ("7/s", "Frozen", "default", "load7-hang"),
            ("7/s", "Frozen", "2s timeout, 2 retries", "load7-hang-timeout")):
        both = runs(name)
        out.append([load_.format(len(both[0])), fault, gateway, pair(len(bad(r)) for r in both),
                    pair(len(slower(ok(r), 5)) for r in both)])
    return out


def refusing():
    out = [["Setup", "Failed or cut off", "Answered, but waited over 5s", "95% of answers started within"]]
    for label, name in (("No limit", "load7-kill"), ("2s timeout, 2 retries", "load7-kill-timeout"),
                        ("Limit of 8 per replica", "load7-kill-limit")):
        both = runs(name)
        out.append([label, pair(len(bad(r)) for r in both), pair(len(slower(ok(r), 5)) for r in both),
                    pair(map(p95, both), "{:.1f}s")])
    return out


def cooldown():
    out = [["Gateway", "Answered, of 252", "Per second", "Longest time with no answer"]]
    for label, name in (("Default", "load14-kill-limit"), ("`disable_cooldowns: true`", "load14-kill-limit-nocooldown")):
        answered = [len(ok(late_fault(f"{name}-{i}"))) for i in (1, 2)]
        gaps = []
        for rows in runs(name):
            starts = sorted(t for r in ok(rows) for t in [r["sent"] + r["ttft"]] if 12 <= t < 30)
            gaps.append(max(b - a for a, b in zip([12, *starts], [*starts, 30])))
        out.append([label, pair(answered), f"{sum(answered) / 36:.1f}", pair(gaps, "{:.1f}s")])
    return out


def kubernetes():
    out = [["Fault", "Probes", "Out of the Service after", "Container restarted after",
            "Failed, of about 120 sent in the first 60s"]]

    def when(head, test):
        return next((f"{e['t']:.0f}s" for e in head["events"] if "pod" in e and test(e)), "never")

    for fault, probes, name in (("Whole pod", "`/health` for both", "k8s-docs-process-r2"),
                                ("Engine", "`/health` for both", "k8s-docs-engine-r2"),
                                ("Engine", "`/health_generate` for readiness, slow", "k8s-docs-generate-engine-r2"),
                                ("Engine", "`/health_generate` for readiness, fast", "k8s-fast-engine-r2"),
                                ("Engine", "`/health_generate` for both, fast", "k8s-fast-restart-engine-r2")):
        names = [f"{name}-{i}" for i in (1, 2)]
        heads = [load(n)[0] for n in names]
        out.append([fault, probes, pair(when(h, lambda e: not e["routed"]) for h in heads),
                    pair(when(h, lambda e: e["restarts"]) for h in heads), pair(len(bad(chart.first_minute(n))) for n in names)])
    return out


def probes():
    checks = ("/health", "/v1/models", "/health_generate", "one token")
    out = [["State", "`/health`", "`/v1/models`", "`/health_generate`", "Ask for one token"]]
    with open(f"{HERE}/slo/recorded/probes.jsonl") as f:
        rows = [r for r in map(json.loads, f) if "state" in r]  # newer files start with a line about the run
    for label, states in (("Healthy, idle or busy", ("healthy, idle", "healthy, busy")), ("Too much traffic", ("overloaded",)),
                          ("Engine frozen, idle or busy", ("engine frozen while idle", "engine frozen while busy")),
                          ("Whole server frozen", ("whole server frozen",))):
        cells = []
        for c in checks:
            seen = {r["status"] for r in rows if r["state"] in states and r["check"] == c}
            cells.append("/".join("no answer" if s == 0 else str(s) for s in sorted(seen)))
        out.append([label, *cells])
    return out


def signals():
    head, rows = check.load("stuck")
    frozen = [r for r in rows if head["fault_at"] < r["t"] < head["fault_end"]]

    def each(name):
        return sorted({v for r in frozen for k, v in r["metrics"].items() if k.startswith(name)})

    def one(values, form="{}"):
        return form.format(values[0]) if len(values) == 1 else f"changed: {values}"

    codes = {k.split('status="')[1][:3] for r in frozen for k in r["metrics"] if k.startswith("http_requests_total")}
    return [["Signal", "Value"], ["`/health`", one(sorted({r["health"] for r in frozen}))],
            ["Requests running, waiting", one(each("vllm:num_requests_running"), "{:.0f}") + ", "
             + one(each("vllm:num_requests_waiting"), "{:.0f}")],
            ["HTTP status", "only " + "/".join(sorted(codes))],
            ["New records in the first-token histogram",
             "none" if len(each("vllm:time_to_first_token_seconds_count")) == 1 else "some"]]


def alerts(replayed):
    out = [["Situation", "`VllmCannotGenerate`", "`VllmRequestsWithoutTokens`", "`VllmDown`",
            "Common alerts: 5xx, slow first token, long queue"]]
    words = {"CommonErrorRate": "5xx", "CommonSlowFirstToken": "slow first token", "CommonLongQueue": "long queue"}
    for label, name in (("Engine stuck, short answers", "stuck"), ("Engine stuck, long answers", "stuck-busy"),
                        ("Engine stuck, no traffic", "stuck-idle"), ("Whole pod frozen", "frozen-pod"),
                        ("Too much load, no fault", "overload"), ("Engine killed", "engine-crash"),
                        ("Traffic stops, no fault", "traffic-cut"), ("KV cache full, no fault", "kv-full"),
                        ("Very long prompts, no fault", "long-prompts"),
                        ("Engine stuck, first 40 seconds only", "stuck-early")):
        _, first, length = replayed[name]
        during = {k: t for k, t in first.items() if t < length}
        cells = [f"{during[k]:.0f}s" if k in during else "no" for k in check.OURS]
        if name in check.PENDING_AT_END:
            cells[0] += ", too early"
        common = [k for k in words if k in during]
        times = {during[k] for k in common}
        late = any(k in first for k in words) and not common
        cells.append(" and ".join(words[k] for k in common) + f", {pair(sorted(times), '{:.0f}s')}" if common
                     else "not during the fault" if late else "no")
        out.append([label, *cells])
    return out


def sentences():
    """(file, words that must be in it, is it true). Most of the words are made from the data, so finding them is the check."""
    kill, hang, hang_timeout = runs("kill"), runs("hang"), runs("hang-timeout")
    last_error = [max(r["sent"] + r["seconds"] for r in bad(rows)) - LIGHT[0] for rows in kill]
    after = [slower(sent(rows, LIGHT[1], 99), 1) for rows in kill]
    long_, frozen_for = load("hang-long-1"), 36
    waits = [max(r["ttft"] or 0 for r in sent(rows, *LIGHT)) for rows in (*hang, *hang_timeout)]
    limited = runs("load7-kill-limit")
    refused = [statistics.median(r["seconds"] for r in rows if r["result"] == "failed") for rows in limited]
    k8s = {n: [load(f"k8s-{n}-{i}") for i in (1, 2)] for n in (
        "docs-engine-r2", "docs-generate-engine-r2", "fast-engine-r2", "fast-restart-engine-r2", "docs-none-r30",
        "fast-restart-none-r30")}
    first = {n: [chart.first_minute(f"k8s-{n}-{i}") for i in (1, 2)] for n in ("docs-engine-r2", "fast-engine-r2")}
    back = [next(e["t"] for e in h["events"] if e.get("routed") and e["restarts"]) for h, _ in k8s["fast-restart-engine-r2"]]
    crowded = k8s["docs-none-r30"] + k8s["fast-restart-none-r30"]
    cool, warm = ([len(ok(late_fault(f"load14-kill-limit{n}-{i}"))) for i in (1, 2)] for n in ("", "-nocooldown"))
    stuck_failed = [bad(rows) for rows in first["docs-engine-r2"]]
    shares = [len(bad(sent(rows, *HEAVY))) / len(sent(rows, *HEAVY)) for rows in limited]
    busy_head, busy = check.load("stuck-busy")
    running = {v for r in busy if busy_head["fault_at"] < r["t"] < busy_head["fault_end"]
               for k, v in r["metrics"].items() if k.startswith("vllm:num_requests_running")}

    def both(values, form="{}"):
        return " and ".join(form.format(v) for v in values)

    def still(name):  # did any saved metric move from 5s to 30s after the start?
        head, rows = check.load(name)
        rows = [r for r in rows if head["fault_at"] + 5 <= r["t"] <= head["fault_at"] + 30]
        return all(r["metrics"] == rows[0]["metrics"] and r["health"] == 200 for r in rows)

    def peak(name, metric, f=max):
        head, rows = check.load(name)
        return f(v for r in rows if r["t"] > head["fault_at"] for k, v in r["metrics"].items() if k.startswith(metric))

    early = next(r["t"] for r in check.load("stuck-early")[1] if not r["probe"]) - 60
    crash = next(r["t"] for r in check.load("engine-crash")[1] if not r["up"] and not r["health"]) - 60
    demo = [len(slower(sent(load("standin-hang-1")[1], *LIGHT), 1)),
            *(len(ok(late_fault(f"standin-kill-limit{n}-1"))) for n in ("", "-nocooldown"))]
    return [
        (README, f"On my Mac {demo[0]} of 60 requests waited when a server froze, and {demo[1]} of 252 were answered with "
                 f"cooldown on, against {demo[2]} with it off", True),
        (README, f"{len(stuck_failed[0])} of {len(first['docs-engine-r2'][0])} requests failed, in both runs",
         len(stuck_failed[0]) == len(stuck_failed[1])),
        (README, f"readiness check, {both(len(bad(r)) for r in first['fast-engine-r2'])} failed", True),
        (README, "about half of all requests fail", all(.45 < len(b) / 120 < .55 for b in stuck_failed)),
        (README, "The failed requests had status 200", {r["status"] for b in stuck_failed for r in b} == {200}),
        (README, f"{cool[0]} of {len(late_fault('load14-kill-limit-1'))} requests were answered, in both runs. "
                 f"With cooldown off it was {warm[0]}.", cool[0] == cool[1] and warm[0] == warm[1]),
        (README, f"answered {sum(warm) / sum(cool):.0f} times as many requests", True),
        (README, "Clients got \"No deployments available\"",
         all("No deployments available" in r.get("error", "") for r in bad(late_fault("load14-kill-limit-1")) if r["status"] == 429)),
        (README, f"within about {statistics.mean(last_error):.0f} seconds", True),
        (README, "kept sending it about half of the requests",
         all(.45 < len(slower(sent(r, *LIGHT), 1)) / 60 < .55 for r in hang)),
        (README, f"{sum(r['result'] == 'failed' for r in long_[1])} of {long_[0]['rate'] * frozen_for:.0f} requests failed", True),
        (README, f"The longest wait fell from {max(waits[:2]):.0f}s to {max(waits[2:]):.0f}s", True),
        (README, "about 10 requests waited 1 to 6 seconds",
         all(9 <= len(a) <= 11 and max(r["ttft"] for r in a) < 6 for a in after)),
        (README, "One answer was cut off in each kill run", all(sum(r["result"] == "cut" for r in rows) == 1 for rows in kill)),
        (README, f"a median of {both((first_token(r, RESTARTED + 2, RESTARTED + 17) for r in runs('load7-kill')), '{:.1f}s')} "
                 "for the first token", True),
        (README, f"Without a fault it was {statistics.mean(first_token(r, 45, 60) for r in runs('load7-none')):.2f}s", True),
        (README, "raised the errors from {} to {}".format(
            *(both(len(bad(r)) for r in runs(n)) for n in ("load7-kill-timeout", "load7-kill-timeout-noretry"))), True),
        (README, f"Half of the refused requests got their error within {max(refused):.2f}s", True),
        (README, "Without a fault, the limit refused nothing", not any(bad(r) for r in runs("load7-none-limit"))),
        (README, f"The runs had {both(len(bad(sent(r, HEAVY[0], RESTARTED))) for r in limited)} failures in that time", True),
        (README, "the errors stayed under half", max(shares) < .5),
        (README, f"back in the Service after {both(back, '{:.0f}')} seconds", True),
        (DESIGN, f"the stuck replica was back after {both(back, '{:.0f}')} seconds", True),
        (README, "About 72% of requests timed out",
         all(.715 < len(bad(rows)) / len(rows) < .73 and all("timed out" in r["error"] for r in bad(rows)) for _, rows in crowded)),
        (README, "No pod was removed or restarted", not any(h["events"] for h, _ in crowded)),
        (README, "requests still waited longer than normal for their first token",
         min(first_token(r, 55, 60) for r in runs("load7-kill")) > 5 * max(first_token(r, 55, 60) for r in runs("load7-none"))),
        (DESIGN, f"The running count then stayed at {min(running):.0f} the whole time", len(running) == 1),
        (DESIGN, "none of the metrics I saved moved", still("stuck-early") and still("traffic-cut")),
        (DESIGN, f"its first failure was recorded {early:.0f} seconds after the freeze", True),
        (DESIGN, f"stopped answering within {crash:.0f} seconds", True),
        (DESIGN, f"the KV cache was {peak('kv-full', 'vllm:kv_cache', min):.0%} to {peak('kv-full', 'vllm:kv_cache'):.0%} full, "
                 f"with {peak('kv-full', 'vllm:num_preemptions'):.0f} preemptions and up to "
                 f"{peak('kv-full', 'vllm:num_requests_waiting'):.0f} requests waiting", True),
        (DESIGN, f"up to {peak('long-prompts', 'vllm:num_requests_waiting'):.0f} requests waited", True),
        (DESIGN, "`/health_generate` answered 200 every time",
         all(r["probe"] for n in ("kv-full", "long-prompts") for r in check.load(n)[1])),
    ]


def cells(line):
    parts = [c.strip().replace("**", "") for c in line.strip().strip("|").split("|")]
    return ["---"] * len(parts) if all(set(c) <= set("-:") and c for c in parts) else parts


def markdown(table):
    return [f"| {' | '.join(row)} |" for row in (table[0], ["---"] * len(table[0]), *table[1:])]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--promtool", default="promtool")
    p.add_argument("--print", action="store_true", help="print the rebuilt tables")
    a = p.parse_args()
    found = shutil.which(a.promtool)
    if not found:
        sys.exit(f"{a.promtool} not found. It comes with Prometheus: https://prometheus.io/download/")
    a.promtool = os.path.abspath(found)  # some commands run in slo/
    text = {name: open(f"{HERE}/{name}").read() for name in (README, DESIGN)}
    failed = 0

    def say(good, name, details=()):
        nonlocal failed
        failed += not good
        print(f"{'ok  ' if good else 'FAIL'} {name}")
        for line in () if good else details:
            print(f"       {line}")

    replayed = {name: check.check(a.promtool, name) for name in check.EXPECT}
    tables = (("Summary", README, summary()), ("With spare capacity", README, light()), ("Only the engine frozen, stand-ins", README, standin_engine()),
              ("Four gateways", README, gateways()), ("Near full load", README, heavy()),
              ("Refusing extra work early", README, refusing()), ("Two safety features", README, cooldown()),
              ("Does Kubernetes notice?", README, kubernetes()), ("Which check notices what", README, probes()),
              ("Signals while stuck", DESIGN, signals()), ("Alert times", DESIGN, alerts(replayed)))
    print("Tables, rebuilt from results/ and slo/recorded/")
    for title, doc, table in tables:
        # every table in the text, as lists of cells
        blocks = [[cells(line) for line in b.splitlines() if line.startswith("|")] for b in text[doc].split("\n\n")]
        want = [cells(line) for line in markdown(table)]
        in_text = next((b for b in blocks if b and b[0] == want[0]), [])
        wrong = [f"{doc} says {x}, the data says {y}" for x, y in zip(in_text, want) if x != y]
        say(in_text == want, f"{title} ({doc}, {len(table) - 1} rows)", wrong or ["the table in the text has other rows or columns"])
        if a.print:
            print("\n" + "\n".join(markdown(table)) + "\n")
    print("Numbers in sentences")
    claims = sentences()
    for doc, words, true in claims:
        if words not in text[doc] or not true:
            say(False, f"{doc}: \"{words}\"", ["not in the text" if words not in text[doc] else "the data does not support it"])
    print(f"     {len(claims)} checked")
    print("Chart")
    with open(f"{HERE}/chart.svg") as f:
        say(f.read() == chart.svg(), "chart.svg is what chart.py draws", ["run python chart.py"])
    print("Alert rules")
    say(all(r[0] for r in replayed.values()), f"{len(replayed)} recordings replayed, the expected alerts fire and no others",
        [name for name, r in replayed.items() if not r[0]] + ["run python slo/check.py for details"])
    r = subprocess.run([a.promtool, "test", "rules", "slo_test.yml"], cwd=f"{HERE}/slo", capture_output=True, text=True)
    say(r.returncode == 0, "slo_test.yml, made-up data for the slow alerts", (r.stdout + r.stderr).splitlines())
    print(f"\n{failed} problem(s)" if failed else "\nEverything matches the text")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
