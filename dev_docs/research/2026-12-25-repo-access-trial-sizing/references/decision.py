#!/usr/bin/env python3
"""Chance that agy passes the whole quality rule at 100 pairs, from the recent
set's summary figures.

Normal approximation; the wrong-share and yield statistics are treated as
independent; the failure condition is assumed to pass.
"""

import math
import random

random.seed(7)
MH, SH, N, R = 0.98, 1.42, 100, 200000
# pairs sizing.py says a 10-point fall needs, by correlation
NEED = {0.0: 97, 0.35: 66, 0.5: 53}
# O'Brien-Fleming limits for 1 and 2 equal looks
LIMITS = {1: [1.95996], 2: [2.7965, 1.9774]}


def run(drop, yld, rho, rule, looks):
    """(chance of passing, mean pairs used)."""
    sw = math.sqrt(NEED[rho]) * 0.10 / 2.80158
    sy = SH * math.sqrt(2 * (1 - rho))
    ok = used = 0
    for _ in range(R):
        a = b = 0.0
        prev = 0
        for i in range(looks):
            n = N * (i + 1) // looks
            k = n - prev
            prev = n
            a += random.gauss(drop * k, sw * math.sqrt(k))
            b += random.gauss(yld * MH * k, sy * math.sqrt(k))
            z = a / (sw * math.sqrt(n))
            d = b / n
            if rule == "now":
                y = d - 1.96 * sy / math.sqrt(n) > -0.1
            else:
                y = d >= -0.2 * MH
            passed = z > LIMITS[looks][i] and y
            ok += passed
            if passed or i == looks - 1 or z < 0:
                used += n
                break
    return ok / R, used / R


print(
    "wrong share, high findings | correlation | rule now, 100 pairs | "
    "observed >= 80%, looks at 50 and 100: passes, mean pairs"
)
for drop, y, lab in (
    (0, 0, "no change"),
    (0.10, 0, "-10 points, no change"),
    (0.10, 0.3, "-10 points, +30%"),
    (0.10, -0.2, "-10 points, -20%"),
    (0.10, -0.4, "-10 points, -40%"),
    (0.05, 0, "-5 points, no change"),
):
    for rho in NEED:
        p, _ = run(drop, y, rho, "now", 1)
        q, u = run(drop, y, rho, "new", 2)
        print(f"{lab:24} | {rho:.2f} | {p:4.0%} | {q:4.0%}, {u:.0f}")
