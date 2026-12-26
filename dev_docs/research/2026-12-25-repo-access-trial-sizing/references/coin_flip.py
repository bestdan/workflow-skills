#!/usr/bin/env python3
"""Power of a coin flip per ordinary review, by resampling the recent set.

Each simulated review is a real one, drawn with replacement. Half get access,
which turns a wrong finding into a not-wrong one with a fixed probability: the
audit's share of avoidable wrong findings (AVOIDABLE), or half of it, or none.
Reviews are drawn independently, so rounds of one PR are not modelled as alike.
"""

import json
import math
import random

from ledger import DAYS, HOME, MODELS, recent

rng = random.Random(5)
# audit.py's share of wrong findings both raters call avoidable in an obvious place
AVOIDABLE = {"codex": 0.46, "agy": 0.70}
with open(HOME + "co-review-trial/consent.json") as f:
    consent = json.load(f)

for name in MODELS:
    data = recent(name)
    d = [
        (
            len(f),
            sum(x["verdict"] == "wrong" for x in f),
            sum(x["verdict"] == "high" for x in f),
        )
        for _, f in data
    ]
    p0 = sum(w for _, w, _ in d) / sum(m for m, _, _ in d)
    opted = sum(name in consent.get(r["repo"], []) for r, _ in data)
    only = sum(
        set(x["sources"]) == {name}
        for _, f in data
        for x in f
        if x["verdict"] == "high"
    )
    print(
        f"\n{name}: {len(d)} reviews, wrong {p0:.1%}, {sum(w for _, w, _ in d) / len(d):.2f} per review, "
        f"in {sum(w > 0 for _, w, _ in d) / len(d):.0%} of reviews; "
        f"{opted / DAYS:.0f} a day in opted-in repos; "
        f"high raised by no other source: {only} of {sum(h for *_, h in d)}"
    )

    def simulate(n, avoided, reps=2000):
        hits, gaps = 0, []
        for _ in range(reps):
            arms = ([], [])
            for _ in range(n):
                m, w, h = rng.choice(d)
                access = rng.random() < 0.5
                if access:
                    w = sum(rng.random() > avoided for _ in range(w))
                arms[access].append((m, w, h))
            share, var = [], 0.0
            for g in arms:
                total = sum(m for m, _, _ in g)
                p = sum(w for _, w, _ in g) / total
                share.append(p)
                var += sum((w - p * m) ** 2 for m, w, _ in g) / total**2
            hits += (share[1] - share[0]) / math.sqrt(var) < -1.96
            means = [sum(h for *_, h in g) / len(g) for g in arms]
            gaps.append(means[1] - means[0])
        return hits / reps, 1.96 * math.sqrt(sum(x * x for x in gaps) / reps)

    top = AVOIDABLE[name]
    for n in (200, 400, 800, 1600):
        power = ", ".join(
            f"{share * p0 * 100:.1f} points {simulate(n, share)[0]:.0%}"
            for share in (0, top / 2, top)
        )
        print(
            f"  {n} reviews: {power}; high per review measured to ±{simulate(n, 0)[1]:.2f}"
        )
