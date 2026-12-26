#!/usr/bin/env python3
"""Score ratings.csv: what would have avoided each past wrong finding?

Codes are rater-brief.md's. Prints agreement, Cohen's kappa and the shares per
reviewer. The findings themselves are not here: they quote private code.
"""

import collections
import csv
import math
import pathlib

with open(pathlib.Path(__file__).with_name("ratings.csv")) as f:
    rows = list(csv.DictReader(f))
n = len(rows)
same = sum(r["rater_a"] == r["rater_b"] for r in rows) / n
a, b = (collections.Counter(r[c] for r in rows) for c in ("rater_a", "rater_b"))
chance = sum(a[k] * b[k] for k in a) / n**2
print(f"{n} items, agreement {same:.0%}, kappa {(same - chance) / (1 - chance):.2f}")


def share(name, what, hits, total):
    p, z = hits / total, 1.96
    mid = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = (
        z
        * math.sqrt(p * (1 - p) / total + z * z / (4 * total**2))
        / (1 + z * z / total)
    )
    print(f"  {name} {what}: {p:.0%} [{mid - half:.0%}, {mid + half:.0%}]")


for name in ("codex", "agy"):
    s = [r for r in rows if r["reviewer"] == name]
    repo = [(r["rater_a"] == "R") + (r["rater_b"] == "R") for r in s]
    easy = [r["rater_a_obvious"] == "y" == r["rater_b_obvious"] for r in s]
    print(name, len(s))
    share(name, "repo text, both raters", sum(x == 2 for x in repo), len(s))
    share(name, "and an obvious place, both", sum(easy), len(s))
    share(name, "repo text, either rater", sum(x > 0 for x in repo), len(s))
