#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Print a per-reviewer quality table from the /co-review findings ledger.

Read-only: this script never writes the ledger. It is the only reader of the
ledger that scripts/co-review-record.py writes, and the arithmetic lives here,
not in a model, so every number on stdout is computed.

Usage:
  uv run scripts/co-review-stats.py [--ledger <path>]... [--since <ISO date>] [--repo <name>]
                                    [--no-by-model] [--sort name] [--min-runs <n>]
                                    [--wrong-weight <w>] [--wait-cost <c>]

--ledger may repeat, and a directory means every *.jsonl in it, sorted. The
default is the local ledger; with CO_REVIEW_LEDGER_REMOTE set, it is the local
ledger followed by the shared clone's ledgers/ directory, which
scripts/co-review-ledger-sync.py --pull keeps current. Files are read in order,
and a (host, run_id) seen in an earlier file is dropped from a later one, so
this machine's full rows win over its own redacted copies.

Rows are keyed by name@model, the model the run recorded for that reviewer, so
a reviewer whose pin changed gets one row per model; --no-by-model pools a
reviewer's models into one row. A run that
recorded no model keeps the bare name, except a skipped entry, which is
dropped: it was never dispatched, so it adds only an empty row. claude is
split the same way, but Δ claude still pairs against claude across all its
models.

Definitions (a run is identified by the pair (host, run_id), never run_id alone):
  runs         runs where the reviewer's disposition was "ran".
  findings     finding rows listing the reviewer in sources.
  wrong/n/a/oos %  verdict counts / findings. "—" when the reviewer has no findings.
  Δ claude     PAIRED wrong-rate delta in percentage points: over the cohort of
               runs where both the reviewer and "claude" ran, the reviewer's
               wrong-rate minus claude's wrong-rate, each over its own findings
               in those runs. The cohort size is printed as (n=N). It is "—"
               for the claude row, for an empty cohort, and when either side
               has zero findings in the cohort (its rate is undefined).
  high         findings with verdict "high", whoever else is in sources.
  unique-high  verdict "high", sources == [reviewer] exactly, human_corroborated false.
  finds/run    findings / runs ("—" when runs is 0).
  p50 s, p90 s nearest-rank percentile (the ceil(p*n)-th smallest value) of
               duration_s over runs where the reviewer ran or failed. A
               timed-out run's duration is the timeout bound, so it is
               excluded; null or missing durations are skipped. "—" if none.
  fail %       (timed-out + failed) / (ran + failed + timed-out); skipped
               dispositions are not dispatches. "—" when never dispatched.
  score        net catches per dispatch, less the wait the reviewer adds:
               (unique-high - W × wrong) / dispatches
                 - C × max(0, p90 s - claude's p90 s) / 60
               where dispatches = ran + failed + timed-out, so a failure
               lowers the score by adding a dispatch with no catches. Only
               wait past claude's p90 is charged, since claude runs on nearly
               every run and already sets that much of the wait. W is
               --wrong-weight (default 0.5: a wrong finding is skipped by the
               reconciler, not acted on) and C is --wait-cost (default 0.05);
               both are judgement, so the footer prints them. "—" under
               --min-runs dispatches (default 10) or with no p90.

Rows are ordered by score, highest first, "—" last, then by name; --sort name
orders claude first, then by name.

The denominator is reconciled runs: invocations that aborted before
reconciliation never reached the ledger, by design. Runs whose schema is not 1
are skipped (with their findings) and counted in the footer, as are
unparseable lines.

The repo-access trial's statistics live in co-review-trial/analysis.py, loaded
here as `trial_analysis`.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_LEDGER = Path.home() / ".claude" / "co-review" / "findings.jsonl"
SHARED_LEDGERS = Path.home() / ".claude" / "co-review" / "shared" / "ledgers"
SCHEMA = 1
BASE = "claude"
DASH = "—"
Key = Tuple[str, str]

# Loaded by path: the directory name has a hyphen. Registered in sys.modules
# because dataclasses resolve a class's module through it, and an existing
# registration is reused so a caller that already loaded the module shares its
# classes with this one.
_TRIAL_ANALYSIS_NAME = "co_review_trial_analysis"
if _TRIAL_ANALYSIS_NAME in sys.modules:
    trial_analysis = sys.modules[_TRIAL_ANALYSIS_NAME]
else:
    _TRIAL_ANALYSIS_SPEC = importlib.util.spec_from_file_location(
        _TRIAL_ANALYSIS_NAME,
        Path(__file__).resolve().parent / "co-review-trial" / "analysis.py",
    )
    assert _TRIAL_ANALYSIS_SPEC is not None and _TRIAL_ANALYSIS_SPEC.loader is not None
    trial_analysis = importlib.util.module_from_spec(_TRIAL_ANALYSIS_SPEC)
    sys.modules[_TRIAL_ANALYSIS_NAME] = trial_analysis
    _TRIAL_ANALYSIS_SPEC.loader.exec_module(trial_analysis)


def pct(num: int, den: int) -> Optional[float]:
    return 100.0 * num / den if den else None


def fmt_num(value: Optional[float]) -> str:
    return DASH if value is None else f"{value:.1f}"


def nearest_rank(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(p * len(ordered))) - 1]


def iso_date(value: str) -> str:
    # ts is always UTC "...Z" (co-review's recording step writes it with date -u),
    # so a YYYY-MM-DD string compares correctly against it; anything else would
    # compare silently wrong.
    try:
        return datetime.date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {value!r}")


def expand(values: List[str]) -> List[Path]:
    """Each --ledger value as files: a directory is its *.jsonl, sorted."""
    files: List[Path] = []
    for value in values:
        path = Path(value).expanduser()
        if path.is_dir():
            files.extend(sorted(p for p in path.glob("*.jsonl") if p.is_file()))
        elif path.is_file() and path.stat().st_size > 0:
            files.append(path)
    return files


def label(name: str, model: Any) -> str:
    return f"{name}@{model}" if isinstance(model, str) and model else name


def load(
    paths: List[Path], since: Optional[str], repo: Optional[str], by_model: bool = False
):
    """Return (runs, findings, stats). runs: key -> {disp, dur}; findings: key -> [rec]."""
    runs: Dict[Key, Dict[str, Any]] = {}
    findings: Dict[Key, List[Dict[str, Any]]] = {}
    skipped_schema = torn = 0
    # A repeated (host, run_id) — two ledgers concatenated — keeps its first run
    # record. The writer appends a run and its findings as one block, so the
    # findings that follow a repeat are the repeat's, and are dropped with it.
    # An unknown-schema run's findings are dropped the same way, so a later
    # valid run with its key does not inherit them. `seen` spans every file, so
    # a run in two files counts once; `dropping` restarts at each file, which
    # begins with a run record of its own.
    seen: Set[Key] = set()
    for path in paths:
        dropping: Optional[Key] = None
        with path.open(encoding="utf-8") as fh:
            lines = list(fh)
        for line in lines:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                if not isinstance(rec, dict):
                    raise ValueError("not an object")
                key = (str(rec["host"]), str(rec["run_id"]))
            except (ValueError, KeyError):
                torn += 1
                continue
            if rec.get("type") == "run":
                dropping = key if key in seen else None
                if rec.get("schema") != SCHEMA:
                    skipped_schema += 1
                    dropping = key
                    continue
                if dropping:
                    continue
                seen.add(key)
                if since is not None and not str(rec.get("ts", "")) >= since:
                    continue
                if repo is not None and rec.get("repo") != repo:
                    continue
                disp: Dict[str, Any] = {}
                dur: Dict[str, Optional[float]] = {}
                labels: Dict[str, str] = {}
                for r in rec.get("reviewers") or []:
                    if isinstance(r, dict) and r.get("name"):
                        lbl = (
                            label(r["name"], r.get("model")) if by_model else r["name"]
                        )
                        # A skipped entry was never dispatched, so it pins no
                        # model; split out, it would only add an empty row.
                        if (
                            by_model
                            and lbl == r["name"]
                            and r.get("disposition") == "skipped"
                        ):
                            continue
                        labels[r["name"]] = lbl
                        disp[lbl] = r.get("disposition")
                        d = r.get("duration_s")
                        ok = isinstance(d, (int, float)) and not isinstance(d, bool)
                        dur[lbl] = d if ok else None
                runs[key] = {"disp": disp, "dur": dur, "labels": labels}
            elif rec.get("type") == "finding" and key != dropping:
                findings.setdefault(key, []).append(rec)
    findings = {k: v for k, v in findings.items() if k in runs}
    if by_model:
        for key, recs in findings.items():
            labels = runs[key]["labels"]
            for f in recs:
                f["sources"] = [labels.get(s, s) for s in f.get("sources") or []]
    return runs, findings, {"schema": skipped_schema, "torn": torn}


def score(
    unique_high: int,
    wrong: int,
    dispatches: int,
    p90: Optional[float],
    base_p90: Optional[float],
    weights: Dict[str, float],
) -> Optional[float]:
    if dispatches < max(weights["min_runs"], 1) or p90 is None:
        return None
    net = (unique_high - weights["wrong_weight"] * wrong) / dispatches
    extra_min = max(0.0, p90 - (base_p90 or 0.0)) / 60.0
    return net - weights["wait_cost"] * extra_min


WEIGHTS = {"min_runs": 10, "wrong_weight": 0.5, "wait_cost": 0.05}


def compute(
    runs, findings, weights: Dict[str, float] = WEIGHTS
) -> List[Dict[str, Any]]:
    names: Set[str] = set()
    for run in runs.values():
        names.update(run["disp"])
    for recs in findings.values():
        for f in recs:
            names.update(f.get("sources") or [])

    ran_by: Dict[str, Set[Key]] = {n: set() for n in names}
    for key, run in runs.items():
        for n, d in run["disp"].items():
            if d == "ran":
                ran_by[n].add(key)

    def of(name: str, keys: Optional[Set[Key]] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for key, recs in findings.items():
            if keys is None or key in keys:
                out.extend(f for f in recs if name in (f.get("sources") or []))
        return out

    def wrong_rate(fs: List[Dict[str, Any]]) -> Optional[float]:
        return pct(sum(1 for f in fs if f.get("verdict") == "wrong"), len(fs))

    reviewer_of = {
        lbl: name for run in runs.values() for name, lbl in run["labels"].items()
    }

    def base_name(lbl: str) -> str:
        return reviewer_of.get(lbl, lbl)

    base_labels = sorted(n for n in names if base_name(n) == BASE)
    base_runs: Set[Key] = set().union(*(ran_by[n] for n in base_labels))
    base_p90 = nearest_rank(
        [
            secs
            for run in runs.values()
            for n in base_labels
            if run["disp"].get(n) in ("ran", "failed")
            and (secs := run["dur"].get(n)) is not None
        ],
        0.9,
    )

    def of_base(keys: Set[Key]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for key, recs in findings.items():
            if key in keys:
                out.extend(
                    f
                    for f in recs
                    if any(base_name(s) == BASE for s in f.get("sources") or [])
                )
        return out

    rows = []
    for name in sorted(names, key=lambda n: (base_name(n) != BASE, n)):
        fs = of(name)
        n_f = len(fs)
        verdicts = [f.get("verdict") for f in fs]
        n_runs = len(ran_by[name])
        durs: List[float] = []
        ran = failed = timed_out = 0
        for run in runs.values():
            d = run["disp"].get(name)
            if d == "ran":
                ran += 1
            elif d == "failed":
                failed += 1
            elif d == "timed-out":
                timed_out += 1
            secs = run["dur"].get(name)
            if d in ("ran", "failed") and secs is not None:
                durs.append(secs)
        delta = cohort = None
        if base_name(name) != BASE:
            common = ran_by[name] & base_runs
            cohort = len(common)
            mine, base = wrong_rate(of(name, common)), wrong_rate(of_base(common))
            if mine is not None and base is not None:
                delta = mine - base
        unique_high = sum(
            1
            for f in fs
            if f.get("verdict") == "high"
            and f.get("sources") == [name]
            and not f.get("human_corroborated")
        )
        p90 = nearest_rank(durs, 0.9)
        rows.append(
            {
                "name": name,
                "runs": n_runs,
                "findings": n_f,
                "wrong": pct(verdicts.count("wrong"), n_f),
                "delta": delta,
                "cohort": cohort,
                "na": pct(verdicts.count("not-applicable"), n_f),
                "oos": pct(verdicts.count("out-of-scope"), n_f),
                "high": verdicts.count("high"),
                "unique_high": unique_high,
                "per_run": (n_f / n_runs) if n_runs else None,
                "p50": nearest_rank(durs, 0.5),
                "p90": p90,
                "fail": pct(failed + timed_out, ran + failed + timed_out),
                "score": score(
                    unique_high,
                    verdicts.count("wrong"),
                    ran + failed + timed_out,
                    p90,
                    base_p90,
                    weights,
                ),
            }
        )
    return rows


def delta_cell(row: Dict[str, Any]) -> str:
    if not row["cohort"]:
        return DASH
    if row["delta"] is None:
        return f"{DASH} (n={row['cohort']})"
    return f"{row['delta']:+.1f} (n={row['cohort']})"


def render(rows, n_runs: int, stats, weights: Dict[str, float] = WEIGHTS) -> str:
    header = [
        "reviewer", "runs", "findings", "wrong %", "Δ claude", "n/a %", "oos %",
        "high", "unique-high", "finds/run", "p50 s", "p90 s", "fail %", "score",
    ]  # fmt: skip
    table = [header]
    for r in rows:
        per_run = DASH if r["per_run"] is None else f"{r['per_run']:.2f}"
        table.append([
            r["name"], str(r["runs"]), str(r["findings"]), fmt_num(r["wrong"]),
            delta_cell(r), fmt_num(r["na"]), fmt_num(r["oos"]), str(r["high"]),
            str(r["unique_high"]), per_run, fmt_num(r["p50"]), fmt_num(r["p90"]),
            fmt_num(r["fail"]), DASH if r["score"] is None else f"{r['score']:+.2f}",
        ])  # fmt: skip
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    lines = []
    for i, row in enumerate(table):
        cells = [row[0].ljust(widths[0])] + [
            c.rjust(w) for c, w in zip(row[1:], widths[1:])
        ]
        lines.append("  ".join(cells).rstrip())
        if i == 0:
            lines.append("  ".join("-" * w for w in widths))
    lines.append("")
    lines.append(
        f"{n_runs} reconciled runs (invocations that aborted before reconciliation "
        "are absent by design)."
    )
    lines.append(
        f"Skipped across the whole ledger: {stats['schema']} run(s) with unknown schema, "
        f"{stats['torn']} unparseable line(s)."
    )
    lines.append(
        "Δ claude: paired wrong-% delta in points over runs where both ran; "
        "p50/p90 exclude timed-out runs."
    )
    lines.append(
        f"score: (unique-high - {weights['wrong_weight']:g} × wrong) per dispatch, "
        f"minus {weights['wait_cost']:g} per minute of p90 past claude's; "
        f"— under {weights['min_runs']:g} dispatches."
    )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument(
        "--ledger",
        action="append",
        help="a ledger file, or a directory of *.jsonl ledgers; repeatable",
    )
    ap.add_argument(
        "--since", type=iso_date, help="only runs on or after this date (YYYY-MM-DD)"
    )
    ap.add_argument("--repo", help="only runs for this repo")
    ap.add_argument(
        "--by-model",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="one row per reviewer@model (default); --no-by-model pools models",
    )
    ap.add_argument(
        "--sort",
        choices=["name", "score"],
        default="score",
        help="row order: by score (default), or claude first then by name",
    )
    ap.add_argument(
        "--min-runs",
        type=int,
        default=WEIGHTS["min_runs"],
        help="dispatches a reviewer needs before it gets a score (default 10)",
    )
    ap.add_argument(
        "--wrong-weight",
        type=float,
        default=WEIGHTS["wrong_weight"],
        help="unique-highs one wrong finding cancels in the score (default 0.5)",
    )
    ap.add_argument(
        "--wait-cost",
        type=float,
        default=WEIGHTS["wait_cost"],
        help="score lost per minute of p90 past claude's (default 0.05)",
    )
    args = ap.parse_args(argv)
    weights = {
        "min_runs": args.min_runs,
        "wrong_weight": args.wrong_weight,
        "wait_cost": args.wait_cost,
    }
    values = args.ledger or [str(DEFAULT_LEDGER)]
    if not args.ledger and os.environ.get("CO_REVIEW_LEDGER_REMOTE"):
        values.append(str(SHARED_LEDGERS))
    where = ", ".join(str(Path(v).expanduser()) for v in values)
    paths = expand(values)
    if not paths:
        print(f"No co-review ledger data at {where}.")
        return 0
    runs, findings, stats = load(paths, args.since, args.repo, args.by_model)
    if not runs:
        print(
            f"No reconciled runs match in {where} (across the whole ledger: "
            f"{stats['schema']} unknown-schema run(s), {stats['torn']} unparseable line(s))."
        )
        return 0
    rows = compute(runs, findings, weights)
    if args.sort == "score":
        rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0.0), r["name"]))
    print(render(rows, len(runs), stats, weights))
    return 0


if __name__ == "__main__":
    sys.exit(main())
