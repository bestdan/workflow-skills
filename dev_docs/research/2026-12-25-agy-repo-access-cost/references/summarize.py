#!/usr/bin/env python3
"""Tables from runs.jsonl and batches.jsonl beside this file, or from the
directory given: per setting, then against diff-only on the same reviews."""

import collections
import json
import os
import statistics as st
import sys

D = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))


def rows(name):
    with open(os.path.join(D, name)) as f:
        return [json.loads(x) for x in f]


runs = collections.defaultdict(dict)
for r in rows("runs.jsonl" if os.path.exists(D + "/runs.jsonl") else "rows.jsonl"):
    runs[r["setting"]][r["review"]] = r
quota = collections.defaultdict(list)
for b in rows("batches.jsonl"):
    quota[b["setting"]].append(b)

COLS = (
    "uncached",
    "cached",
    "output",
    "seconds",
    "model_steps",
    "paths",
    "repo_reads",
    "repo_bytes",
)
for s, rs in runs.items():
    print(
        f"\n{s}: {len(rs)} runs, {collections.Counter(r['status'] for r in rs.values())}"
    )
    for c in COLS:
        v = [r[c] for r in rs.values()]
        print(
            f"  {c:12} mean {st.mean(v):>11,.1f}  median {st.median(v):>11,.1f}"
            f"  range {min(v):,.0f} to {max(v):,.0f}"
        )
    print("  runs that read outside:", sum(r["outside"] > 0 for r in rs.values()))
    for w in ("gemini-5h", "gemini-weekly"):
        ok = [b for b in quota[s] if b[w] is not None and not b["others"]]
        n = sum(len(b["reviews"]) for b in ok)
        if n:
            each = [f"{b[w] / len(b['reviews']):.2%}" for b in ok]
            print(
                f"  {w} per run: {sum(b[w] for b in ok) / n:.2%} over {n} runs; by batch {each}"
            )

print("\nExtra over diff-only, same review: median (range)")
for s, rs in runs.items():
    both = [k for k in rs if k in runs["diff"]]
    if s == "diff" or not both:
        continue
    out = []
    for c in ("uncached", "cached", "output", "seconds"):
        v = [rs[k][c] - runs["diff"][k][c] for k in both]
        out.append(f"{c} {st.median(v):+,.0f} ({min(v):+,.0f} to {max(v):+,.0f})")
    print(f"  {s} (n={len(both)}): " + "; ".join(out))
