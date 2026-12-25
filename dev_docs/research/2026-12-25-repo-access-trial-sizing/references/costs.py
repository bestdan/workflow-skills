#!/usr/bin/env python3
"""Tokens, run time and outcome per reviewer and condition in repo-access-v3.

Reads only each run's launch.json (which pair it is) and <condition>.done (the
launcher's outcome, timing and usage). Never opens a review or a grade.
"""

import collections
import glob
import json
import os
import statistics

runs = collections.defaultdict(list)
for p in glob.glob(
    os.path.expanduser("~/.claude/co-review-trial/runs/*/*/launch.json")
):
    with open(p) as f:
        key = json.load(f)["pair_key"]
    if key["trial_version"] != "repo-access-v3":
        continue
    for arm in ("diff", "repo"):
        done = os.path.join(os.path.dirname(p), arm + ".done")
        if os.path.isfile(done):
            with open(done) as f:
                runs[key["reviewer"], arm].append(json.load(f))

for (name, arm), rs in sorted(runs.items()):
    used = [
        r["usage"] for r in rs if r.get("usage", {}).get("input_tokens") is not None
    ]
    tokens = [u["input_tokens"] for u in used]
    cached = [u["cached_input_tokens"] or 0 for u in used]
    fresh = [i - c for i, c in zip(tokens, cached)]
    output = [u["output_tokens"] or 0 for u in used]
    print(
        f"{name} {arm}: {len(rs)} runs, {dict(collections.Counter(r['disposition'] for r in rs))}; "
        f"input mean {statistics.mean(tokens):,.0f}, median {statistics.median(tokens):,.0f}, "
        f"max {max(tokens):,}, cached mean {statistics.mean(cached):,.0f}, "
        f"uncached mean {statistics.mean(fresh):,.0f} and median {statistics.median(fresh):,.0f}, "
        f"output mean {statistics.mean(output):,.0f}; "
        f"median {statistics.median(r['timings']['elapsed_s'] for r in rs):.0f} s"
    )
