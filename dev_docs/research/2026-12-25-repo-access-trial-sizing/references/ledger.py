"""Reviews outside the trial, from the reviewer ledger. Shared by audit.py and
coin_flip.py.

Of the trial's own state this reads only run ids, to leave those reviews out,
and never a trial grade.
"""

import collections
import glob
import json
import os

HOME = os.path.expanduser("~/.claude/")
CUT, OPEN = "2026-12-06T15:05:27Z", "2026-12-24T14:52:00Z"
DAYS = 18  # CUT to OPEN
MODELS = {
    "codex": {"gpt-5.6-terra", "gpt-6.1-terra"},
    "agy": {"Gemini 4 Hydrogen (High)", "gemini-4-hydrogen-high"},
}


def recent(name):
    """[(run row, that reviewer's finding rows)] for the recent set."""
    with open(HOME + "co-review/findings.jsonl") as f:
        rows = [json.loads(line) for line in f]
    trial = set()
    for p in glob.glob(HOME + "co-review-trial/runs/*/*/launch.json"):
        with open(p) as f:
            trial.add(json.load(f)["pair_key"]["run_id"])
    found = collections.defaultdict(list)
    for r in rows:
        if r["type"] == "finding" and name in r["sources"]:
            found[(r["host"], r["run_id"])].append(r)
    return [
        (r, found[(r["host"], r["run_id"])])
        for r in rows
        if r["type"] == "run"
        and CUT <= r["ts"] < OPEN
        and r["run_id"] not in trial
        and str(r.get("reconciler_model")).startswith("claude-opus")
        for v in r["reviewers"]
        if v["name"] == name and v.get("model") in MODELS[name]
    ]
