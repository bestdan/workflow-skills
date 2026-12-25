#!/usr/bin/env python3
"""Sizing check for the repo-access trial, from reviews outside the trial.

Reads the ledger (~/.claude/co-review/findings.jsonl) and, from the trial's
state, only run ids and whether codex's read log is empty. Never reads a trial
grade. Prints aggregates only.

Two planning sets, both reconciled by an Opus model:
  design   ts < 2026-12-06T15:05:27Z, the design's own cut
  recent   from that cut to the trial's opening (2026-12-24T14:52Z), with every
           run id the trial has state for removed
"""

import collections
import glob
import json
import math
import os
import random
from statistics import NormalDist

H = os.path.expanduser("~/.claude/")
CUT, OPEN = "2026-12-06T15:05:27Z", "2026-12-24T14:52:00Z"
N01 = NormalDist()
MODELS = {
    "codex": {"gpt-5.6-terra", "gpt-6.1-terra"},
    "agy": {"Gemini 4 Hydrogen (High)", "gemini-4-hydrogen-high"},
}

rows = [json.loads(line) for line in open(H + "co-review/findings.jsonl")]
trial_ids, reads = set(), collections.defaultdict(lambda: [0, 0])
for p in glob.glob(H + "co-review-trial/runs/*/*/launch.json"):
    key = json.load(open(p))["pair_key"]
    trial_ids.add(key["run_id"])
    if key["reviewer"] == "codex":
        q = os.path.join(os.path.dirname(p), "repo.reads")
        n = sum(1 for x in open(q) if x.strip()) if os.path.isfile(q) else 0
        reads[key["trial_version"]][0] += n > 0
        reads[key["trial_version"]][1] += 1

runs = {
    (r["host"], r["run_id"]): r
    for r in rows
    if r["type"] == "run"
    and r["ts"] < OPEN
    and r["run_id"] not in trial_ids
    and str(r.get("reconciler_model")).startswith("claude-opus")
}
graded = collections.defaultdict(list)
for r in rows:
    if r["type"] == "finding" and (r["host"], r["run_id"]) in runs:
        for s in set(r["sources"]):
            graded[(r["host"], r["run_id"], s)].append(r["verdict"])


def dataset(name, lo, hi):
    out = []
    for k, r in runs.items():
        if not lo <= r["ts"] < hi:
            continue
        for v in r["reviewers"]:
            if v["name"] == name and v.get("model") in MODELS[name]:
                g = graded[(*k, name)]
                out.append(
                    dict(
                        k=k,
                        ts=r["ts"],
                        pr=(r.get("repo"), r.get("pr")),
                        m=len(g),
                        w=g.count("wrong"),
                        h=g.count("high"),
                    )
                )
    return out


def corr(ps):
    n = len(ps)
    mx, my = sum(a for a, _ in ps) / n, sum(b for _, b in ps) / n
    sx, sy = sum((a - mx) ** 2 for a, _ in ps), sum((b - my) ** 2 for _, b in ps)
    return (
        sum((a - mx) * (b - my) for a, b in ps) / math.sqrt(sx * sy) if sx * sy else 0
    )


def adjacent(d):
    """Pairs of neighbouring rounds of one PR, grouped by PR."""
    by = collections.defaultdict(list)
    for x in d:
        if x["pr"][1]:
            by[x["pr"]].append(x)
    out = []
    for g in by.values():
        g.sort(key=lambda x: x["ts"])
        if len(g) > 1:
            out.append(list(zip(g, g[1:])))
    return out


def rho_ci(groups, f, rng):
    def r(gs):
        ps = [(f(a), f(b)) for g in gs for a, b in g]
        return corr(ps + [(b, a) for a, b in ps])

    draws = sorted(r([rng.choice(groups) for _ in groups]) for _ in range(1000))
    return r(groups), draws[25], draws[974], sum(map(len, groups))


def infl_sd(d, p):
    mbar = sum(m for m, _ in d) / len(d)
    return math.sqrt(sum((w - p * m) ** 2 for m, w in d) / len(d)) / mbar


def treated_sd(d, p0, delta, rng):
    big = [
        (m, sum(rng.random() > delta / p0 for _ in range(w)))
        for _ in range(40)
        for m, w in d
    ]
    p = sum(w for _, w in big) / sum(m for m, _ in big)
    return infl_sd(big, p)


rng = random.Random(1)
for label, lo, hi in (("design", "2026-10-18", CUT), ("recent", CUT, OPEN)):
    for name, target in (("codex", 285), ("agy", 100)):
        d = dataset(
            name, lo if name == "codex" or label == "recent" else "2026-01-01", hi
        )
        n, M, W = len(d), sum(x["m"] for x in d), sum(x["w"] for x in d)
        p0, mh = W / M, sum(x["h"] for x in d) / n
        sh = math.sqrt(sum((x["h"] - mh) ** 2 for x in d) / n)
        print(
            f"\n== {name}, {label} set: {n} reviews, {M} findings, wrong {p0:.1%}, "
            f"no findings {sum(x['m'] == 0 for x in d) / n:.0%}, high per review {mh:.2f} (SD {sh:.2f})"
        )
        adj = adjacent(d)
        for what, f in (
            ("wrong", lambda x: x["w"] - p0 * x["m"]),
            ("high", lambda x: x["h"]),
        ):
            r, a, b, k = rho_ci(adj, f, rng)
            print(
                f"   likeness of neighbouring rounds, {what}: {r:.2f} [{a:.2f}, {b:.2f}], {k} pairs of rounds"
            )
        mw = [(x["m"], x["w"]) for x in d]
        s1 = infl_sd(mw, p0)
        for rho in (0, 0.2, 0.35, 0.5):
            cells = []
            for dl in (0.10, 0.07, 0.04):
                s2 = treated_sd(mw, p0, dl, rng)
                v = s1 * s1 + s2 * s2 - 2 * rho * s1 * s2
                need = math.ceil((1.95996 + 0.84162) ** 2 * v / dl**2)
                cells.append(
                    f"{dl * 100:.0f}pt need {need}, power@{target} {N01.cdf(dl / math.sqrt(v / target) - 1.96):.0%}"
                )
            se = math.sqrt(2 * sh * sh * (1 - rho) / target)
            cells.append(
                f"yield check passes if no change {N01.cdf(0.1 / se - 1.96):.0%} (95% half-width {1.96 * se:.2f})"
            )
            print(f"   rho {rho:.2f}: " + "; ".join(cells))

print(
    "\ncodex repo-arm runs that opened any file:",
    {k: f"{a}/{b}" for k, (a, b) in sorted(reads.items())},
)


def sequential(drift, looks=3, c=2.004, fut=(0.0, 0.8), reps=100000):
    rej = used = 0
    for _ in range(reps):
        s = 0.0
        for k in range(1, looks + 1):
            s += rng.gauss(drift / math.sqrt(looks), 1)
            z = s / math.sqrt(k)
            stop = z > c * math.sqrt(looks / k)
            rej += stop
            if stop or k == looks or z < fut[k - 1]:
                used += k / looks
                break
    return rej / reps, used / reps


print(
    "\n3 equal looks, O'Brien-Fleming efficacy, stop for futility at z < 0 then z < 0.8:"
)
for label, drift in (
    ("no effect", 0),
    ("the planned effect (80% power without looks)", 2.8),
):
    r, u = sequential(drift)
    print(
        f"   {label}: declares benefit {r:.1%}, uses {u:.0%} of the maximum on average"
    )
