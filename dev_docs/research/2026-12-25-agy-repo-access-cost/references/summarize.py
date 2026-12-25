#!/usr/bin/env python3
"""The record's tables, from runs.jsonl and batches.jsonl beside this file.

The quota fit: a batch's use of the 5-hour quota is modelled as
  price * (uncached + a * cached + b * output) + live * (other agy
  conversations started here during the batch),
by least squares over all batches, with the range from leaving out one batch
at a time."""

import collections
import json
import os
import statistics as st

D = os.path.dirname(os.path.abspath(__file__))


def rows(name):
    with open(os.path.join(D, name)) as f:
        return [json.loads(x) for x in f]


runs = collections.defaultdict(dict)
for r in rows("runs.jsonl"):
    runs[r["setting"]][r["review"]] = r
batches = rows("batches.jsonl")


def tokens(rs):
    return [sum(r[c] for r in rs) / 1e6 for c in ("uncached", "cached", "output")]


def fit(data, cached=None):
    best = None
    for a in [cached] if cached is not None else [i / 100 for i in range(31)]:
        for b in [i / 2 for i in range(21)]:
            f = [t[0] + a * t[1] + b * t[2] for t, _, _ in data]
            n, y = [d[1] for d in data], [d[2] for d in data]
            ff, fn, nn = (
                sum(map(lambda u, v: u * v, p, q)) for p, q in ((f, f), (f, n), (n, n))
            )
            fy, ny = (sum(map(lambda u, v: u * v, p, y)) for p in (f, n))
            det = ff * nn - fn * fn
            price, live = fy / ff, 0.0
            if nn:
                price, live = (fy * nn - ny * fn) / det, (ny * ff - fy * fn) / det
            err = sum((price * u + live * m - z) ** 2 for u, m, z in zip(f, n, y))
            if best is None or err < best[0]:
                best = (err, a, b, price, live)
    return best


data = [
    (
        tokens([runs[b["setting"]][k] for k in b["reviews"]]),
        b["others"],
        100 * b["gemini-5h"],
    )
    for b in batches
]
whole = fit(data)
alone = fit([d for d in data if not d[1]])
partial = [fit(data[:i] + data[i + 1 :]) for i in range(len(data))]


def cost(f, rs):
    t = tokens(rs)
    return f[3] * (t[0] + f[1] * t[1] + f[2] * t[2]) / len(rs)


LARGE = {"R08", "R09", "R10"}  # from the largest 5% of reviews


def spread(f):
    v = [f(p) for p in partial]
    return f"{min(v):.2f} to {max(v):.2f}"


COLS = ("uncached", "cached", "output", "seconds", "model_steps", "paths")
COLS += ("repo_reads", "repo_bytes")
for s, by in runs.items():
    rs = list(by.values())
    print(f"\n{s}: {len(rs)} runs, {collections.Counter(r['status'] for r in rs)}")
    for c in COLS:
        v = [r[c] for r in rs]
        print(
            f"  {c:12} mean {st.mean(v):>11,.1f}  median {st.median(v):>11,.1f}"
            f"  range {min(v):,.0f} to {max(v):,.0f}"
        )
    print("  verdicts", dict(collections.Counter(r["verdict"] for r in rs)))
    print("  runs naming a path outside:", sum(r["outside"] > 0 for r in rs))
    print("  runs that opened no repo file:", sum(r["paths"] == 0 for r in rs))
    mine = [b for b in batches if b["setting"] == s]
    net = sum(100 * b["gemini-5h"] - whole[4] * b["others"] for b in mine) / len(rs)
    print(
        f"  % of the 5-hour quota per run: fitted {cost(whole, rs):.2f}"
        f" ({spread(lambda f, rs=rs: cost(f, rs))}), read {net:.2f} net of live reviews"
    )
    big = cost(whole, [r for k, r in by.items() if k in LARGE])
    small = cost(whole, [r for k, r in by.items() if k not in LARGE])
    print(
        f"    typical {small:.2f}, large {big:.2f}, everyday mix"
        f" {0.95 * small + 0.05 * big:.2f}; fitted without overlapped batches"
        f" {cost(alone, rs):.2f}"
    )

print("\nExtra over diff-only, same review: median (range)")
for s, by in runs.items():
    both = [k for k in by if k in runs["diff"]]
    if s == "diff":
        continue
    out = []
    for c in ("uncached", "cached", "output", "seconds"):
        v = [by[k][c] - runs["diff"][k][c] for k in both]
        out.append(f"{c} {st.median(v):+,.0f} ({min(v):+,.0f} to {max(v):+,.0f})")
    print(f"  {s} (n={len(both)}): " + "; ".join(out))

print(f"\nFit over {len(data)} batches: cached input weighs {whole[1]:.2f} of uncached")
print(
    f"  ({spread(lambda f: f[1])}), output {whole[2]:.1f} ({spread(lambda f: f[2])}),"
)
print(f"  a live review {whole[4]:.2f} points; squared error {whole[0]:.1f}, against")
print(f"  {fit(data, 0.1)[0]:.1f} with cached at 0.1 and {fit(data, 1)[0]:.1f} at 1")
print(f"  {sum(b['others'] > 0 for b in batches)} batches overlapped by a live review")
ratio = sum(b["gemini-weekly"] for b in batches) / sum(b["gemini-5h"] for b in batches)
print(f"  weekly quota used per unit of 5-hour quota: {ratio:.2f}")
