"""Draw chart.svg, the picture at the top of the README, from the raw data in results/.

python chart.py
Uses only the standard library.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
WIDTH, LEFT, RIGHT = 760, 250, 700  # the bars run from LEFT (0%) to RIGHT (100%)


def load(name):
    with open(f"{HERE}/results/{name}.jsonl") as f:
        lines = [json.loads(line) for line in f]
    return lines[0], lines[1:]


def sent(rows, start, end):
    return [r for r in rows if start <= r["sent"] < end]


def bad(rows):
    return [r for r in rows if r["result"] != "ok"]


def first_minute(name):
    """Requests sent in the 60 seconds after a pod was frozen."""
    head, rows = load(name)
    return sent(rows, head["frozen_at"], head["frozen_at"] + 60)


def late_fault(name):
    """14 requests per second: from 2s after the fault until its end. The fault was from 10s to 30s."""
    return sent(load(name)[1], 12, 30)


GROUPS = [
    ("Engine frozen on Kubernetes, first 60 seconds", first_minute, [
        ("Readiness: /health", "k8s-docs-engine-r2", True),
        ("Readiness: /health_generate", "k8s-fast-engine-r2", False)]),
    ("Replica killed behind LiteLLM, 14 requests per second", late_fault, [
        ("Cooldown on (default)", "load14-kill-limit", True),
        ("Cooldown off", "load14-kill-limit-nocooldown", False)]),
]


def svg():
    y, body, words = 88, [], []
    for title, rows, bars in GROUPS:
        body.append(f'<text class="group" x="20" y="{y}">{title}</text>')
        y += 14
        body += [f'<path class="grid" d="M{x} {y - 4}v{30 * len(bars) + 2}"/>' for x in (LEFT, (LEFT + RIGHT) / 2, RIGHT)]
        for label, name, main in bars:
            both = rows(name + "-1") + rows(name + "-2")
            share = len(bad(both)) / len(both)
            end = LEFT + share * (RIGHT - LEFT)
            body.append(f'<text class="label" x="{LEFT - 10}" y="{y + 16}" text-anchor="end">{label}</text>')
            body.append(f'<path class="{"main" if main else "other"}" d="M{LEFT} {y}H{end - 4:.1f}a4 4 0 0 1 4 4v14a4 4 0 0 1-4 4H{LEFT}z"/>')
            body.append(f'<text class="value" x="{end + 8:.1f}" y="{y + 16}">{share:.0%}</text>')
            words.append(f"{title}, {label}: {share:.0%}.")
            y += 30
        y += 28
    bottom = y - 28
    axis = "".join(f'<text class="tick" x="{x}" y="{bottom + 18}" text-anchor="middle">{t}</text>'
                   for t, x in (("0%", LEFT), ("50%", (LEFT + RIGHT) / 2), ("100%", RIGHT)))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {bottom + 34}" role="img" aria-labelledby="t d">
<title id="t">Requests that failed while one of two replicas was broken</title>
<desc id="d">{" ".join(words)}</desc>
<style>
text {{ font-family: system-ui, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; font-size: 14px; fill: #191919 }}
.back {{ fill: #ffffff }} .title {{ font-size: 17px; font-weight: 600 }} .group {{ font-weight: 600 }}
.note, .tick {{ fill: #666666 }} .tick {{ font-size: 12px }} .value {{ font-weight: 600 }}
.grid {{ stroke: #e3e3e3; stroke-width: 1 }} .main {{ fill: #257de0 }} .other {{ fill: #8c8c8c }}
@media (prefers-color-scheme: dark) {{
  text {{ fill: #efefef }} .back {{ fill: #191919 }} .note, .tick {{ fill: #9c9c9c }}
  .grid {{ stroke: #383838 }} .main {{ fill: #338ced }} .other {{ fill: #8c8c8c }}
}}
</style>
<rect class="back" width="{WIDTH}" height="{bottom + 34}" rx="6"/>
<text class="title" x="20" y="30">Requests that failed while one of two replicas was broken</text>
<text class="note" x="20" y="51">Two runs together. Blue: the documented or default setting. Gray: the changed setting.</text>
{axis}
{chr(10).join(body)}
</svg>
'''


if __name__ == "__main__":
    with open(f"{HERE}/chart.svg", "w") as f:
        f.write(svg())
