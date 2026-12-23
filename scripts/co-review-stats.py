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
here as `trial_analysis`, and its per-pair records are built by
co-review-trial/records.py, loaded as `trial_records`; the wait replay is
co-review-trial/waits.py, loaded as `trial_waits`, the cost outcomes are
co-review-trial/costs.py, loaded as `trial_costs`, the secondary outcomes
and robustness checks are co-review-trial/sensitivity.py, loaded as
`trial_sensitivity`, and grader noise and the overlap of high findings are
co-review-trial/descriptive.py, loaded as `trial_descriptive`.

The trial report (owner-run; never from inside a review):
  uv run scripts/co-review-stats.py --trial repo-access [--reviewer codex|agy]
                                    [--safety-look]

It reads the reservation store (a live fetch, as co-review-trial.py `audit`
does) and every host's synced trial/<host>.jsonl, which
co-review-ledger-sync.py --pull leaves in the shared clone; records.py's
docstring says how a grade is credited to a reviewer and an arm.

Each cohort, one protocol file in TRIAL_PROTOCOLS (repo-access-v3, then
repo-access-astra-v2), is analysed on its own from its own records and
reported as its own section: no line pools two cohorts, and neither's result
says anything about the other's. A cohort other than the first keeps its
state under T/<trial_version> and is left out until it has enrolled a pair,
so the first cohort's report reads as it did before the second existed.
Within a cohort, each reviewer is reported separately, over every enrolled
pair:

  accounting   pairs enrolled, analysed and missing (by arm and reason), and
               non-terminal children. A pair with a missing arm is left out
               of the estimates but the failure figures, and its reviewer's
               decision is withheld.
  amendments   for a protocol with an amendment log, before the estimates are
               due too: each amendment dated after this reviewer's safety
               look, with its reason, as co-review-trial.py `audit` finds
               them (`after_safety_look`), or "none". A problem with the log,
               which could hide one, is listed as well.
  estimates    shown only once the reviewer's enrolled pairs reach the
               protocol's allocation.target_pairs: the design allows no
               interim efficacy look. Per arm: assignments, grades, wrong,
               high, wrong share, high per assignment, failures and failure
               rate, each pooled over the pairs; repo − diff with the pair
               bootstrap's 95% intervals (and Newcombe's paired score
               interval for failures); the failure table and reasons; and
               the decision. The failure figures cover every pair whose two
               children have ended, with a count when that is not the
               analysed pairs: a lost grade does not hide a known failure.
               The outcomes are those the safety look reads. The
               wrong-share contrast is the primary, stratified by reviewer
               model and effort: the within-stratum differences averaged by
               pair count, its interval resampled within strata. When there
               are several strata, those under 15 pairs merge into a residual.
               Under the table: the residual's share of pairs and its counts
               per model, the strata left out, and the draws that dropped a
               stratum or were undefined. co-review-trial/analysis.py's
               docstring has the definitions. A note follows when more than
               a fifth of the store pairs are known to have run off the
               reviewer model (and, for agy, effort) the target was sized on.
  secondary    shown with the estimates. The primary's estimate within each
               cell of six dimensions, over the analysed pairs: model family,
               effort within model family, reconciler, grader and matcher
               (the models the grading asked for), and plugin version. A cell
               under 15 pairs is a count only; an estimated one says how many
               of its pairs the estimate covers, its residual's share when
               the estimate uses one, the draws that dropped a stratum or
               were undefined when there are any, and the strata left out.
               Then store pair counts per reviewer model and grader.
               Descriptive, unadjusted for the number of cells, and no input
               to the decision.
  wait replay  shown with the estimates. Per input, observed and with the
               reviewer's diff-only finish replayed at its repo-access
               finish: how often it was last, median and p90 gap when
               uniquely last, and mean exclusive wait; timeout waits apart;
               and the shift in when reconciliation could start.
               co-review-trial/waits.py's docstring has the definitions. It
               reads the readiness stamps from the ledger run rows (--ledger,
               default the local ledger then the synced ledgers).
  costs        shown with the estimates, from the store's child timings and
               usage. Elapsed seconds per arm (median and p90, with
               preparation and dispatch apart) over the children that ran
               with a timing; timeouts, no-report runs, missing timings and
               non-terminal children counted apart; the within-pair repo −
               diff median with its interval. Token means per assignment
               (input, cached input, output), each labelled with its
               coverage when some usage is unknown; the within-pair
               difference with its interval and the per-pair reviewer total.
               Live co-review time, invocation to first reconciled report,
               median and p90 over the runs whose ledger row stamps both
               ends (read as the wait replay reads them). Grading usage,
               grader plus matcher tokens per pair, apart from the
               reviewer's, from the synced trial files. Elapsed seconds and
               tokens again per reviewer effort, each table led by the pooled
               figure. Each figure says how many runs or pairs it covers.
               co-review-trial/costs.py's docstring has the definitions.
  sensitivity  shown with the estimates, over the analysed pairs. Secondary
               outcomes per arm: not-applicable and out-of-scope shares,
               findings and unique-high per assignment (a high finding the
               reviewer alone reported; the trial ledger has no
               human_corroborated), with repo − diff and its interval.
               Findings on generated paths stubbed in the reviewer diff are
               not recorded, and the report says so. Robustness: counts per
               repo (an unknown bucket for runs the ledger does not name)
               and per reviewer CLI version; drift, as counts of the store
               pairs by model_id, by plugin version, and by model_id within
               blocks of 50 in enrollment order;
               the primary standardized to the enrolled repo mix over the
               repos where both arms have grades, with its interval and the
               share of the mix covered; and the primary, stratified again
               over the pairs kept, on the first review of each PR the
               ledger identifies (repo and PR), with the pairs dropped and
               the pairs it cannot identify. Repo and PR come from the
               ledger run rows, read as the wait replay reads them, and the
               sync drops the PR, so another host's runs need that host's
               own ledger. co-review-trial/sensitivity.py's docstring has
               the definitions.
  descriptive  shown with the estimates; it never changes a grade. Grader
               noise, labelled harness difference plus noise (and model
               difference too where any compared run's live reconciler is
               not its grader's model, or either is unknown): over the
               gradings of the reviewer's enrolled pairs, how often the base
               run gave a finding the grade the live reconciler gave it, a
               finding being its sources and location. Findings citing an
               omitted path are left out and counted, as are human-only,
               unmapped, ambiguous and unpartnered ones, and a grading whose
               base packet was not the live input. Overlap: over the analysed
               pairs, the high findings both instances found, and those only
               the diff or only the repo instance found, matched by replaying
               the matcher calls the grading recorded (no model call). Both
               need file and line, which only the grading host keeps: its
               rows file, its ledger, the live run's label mapping and the
               grading's run dir. Gradings and pairs this host does not cover
               are counted by reason. co-review-trial/descriptive.py's
               docstring has the definitions.

--safety-look prints only the one safety look at the first 50 enrolled
pairs, and refuses (exit 1) for a reviewer while fewer than 50 pairs are
enrolled or any of their children is non-terminal. Exit 2 when the store or a
trial file cannot be read, or a ledger or a host file the descriptive
section reads cannot be read once a replay is due: those are read only then.
When that happens in a cohort other than the default, the other cohorts'
sections still print unchanged and its error goes to stderr; the exit is
still 2.
--trial-dir, --store-dir (a local copy of the store,
pairs/<trial_version>/<reviewer>.jsonl), --protocol (repeatable, one per
cohort, the first the default), --rows-file, --record-dir and --runs-dir
(T/runs; another cohort's is <runs-dir>/<trial_version>) override the
inputs, for tests.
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
def _trial_module(name: str, filename: str) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parent / "co-review-trial" / filename
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_NAMES_SPEC = importlib.util.spec_from_file_location(
    "co_review_names", Path(__file__).resolve().parent / "co-review-names.py"
)
assert _NAMES_SPEC is not None and _NAMES_SPEC.loader is not None
_names = importlib.util.module_from_spec(_NAMES_SPEC)
_NAMES_SPEC.loader.exec_module(_names)
canonical_reviewer = _names.canonical_reviewer

trial_analysis = _trial_module("co_review_trial_analysis", "analysis.py")
trial_records = _trial_module("co_review_trial_records", "records.py")
trial_waits = _trial_module("co_review_trial_waits", "waits.py")
trial_costs = _trial_module("co_review_trial_costs", "costs.py")
trial_sensitivity = _trial_module("co_review_trial_sensitivity", "sensitivity.py")
trial_descriptive = _trial_module("co_review_trial_descriptive", "descriptive.py")


def _trial_cli() -> Any:
    """co-review-trial.py, which owns load_protocol(). Loaded on first use:
    only --trial needs it, and it brings in the launcher and the driver."""
    return _trial_module("co_review_trial", "../co-review-trial.py")


# Each trial's cohorts, one protocol file each, the default cohort first. A
# cohort is analysed alone, from its own records, and reported as its own
# section: no line combines two of them.
TRIAL_PROTOCOLS = {
    "repo-access": tuple(
        Path(__file__).resolve().parent / "co-review-trial" / name
        for name in ("repo-access-v3.core.json", "repo-access-astra-v2.core.json")
    )
}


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
                        # Fold old spellings of one reviewer into one row; the
                        # ledger is read, never rewritten.
                        r = {**r, "name": canonical_reviewer(r["name"])}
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
    for key, recs in findings.items():
        labels = runs[key]["labels"]
        for f in recs:
            mapped = []
            for s in f.get("sources") or []:
                s = canonical_reviewer(s)
                s = labels.get(s, s) if by_model else s
                if s not in mapped:
                    mapped.append(s)
            f["sources"] = mapped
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


# --- the repo-access trial report ----------------------------------------------


class TrialInputError(Exception):
    """The trial's protocol, store or synced files could not be read."""


def read_protocol(protocol: Path) -> Dict[str, Any]:
    """The protocol as co-review-trial.py loads it, a split one merged."""
    trial = _trial_cli()
    try:
        return trial.load_protocol(protocol)
    except trial.TrialError as exc:
        raise TrialInputError(str(exc))


def pp(value: Any) -> str:
    """A proportion or difference as percentage points, one decimal."""
    return DASH if value is None else f"{float(value) * 100:+.1f}"


def share(value: Any) -> str:
    return DASH if value is None else f"{float(value) * 100:.1f}%"


def per(value: Any) -> str:
    return DASH if value is None else f"{float(value):.3f}"


def signed(value: Any) -> str:
    return DASH if value is None else f"{float(value):+.3f}"


def interval(lower: Any, upper: Any, fmt: Any) -> str:
    if lower is None or upper is None:
        return "undefined"
    return f"[{fmt(lower)}, {fmt(upper)}]"


def table_lines(table: List[List[str]]) -> List[str]:
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    lines = []
    for i, row in enumerate(table):
        cells = [row[0].ljust(widths[0])] + [
            c.rjust(w) for c, w in zip(row[1:], widths[1:])
        ]
        lines.append("  ".join(cells).rstrip())
        if i == 0:
            lines.append("  ".join("-" * w for w in widths))
    return lines


def load_trial(
    protocol: Path,
    trial_dir: Path,
    store_dir: Optional[Path],
    reviewers: List[str],
    state_root: Optional[Path] = None,
) -> Tuple[
    Dict[str, Any],
    Dict[str, Any],
    Any,
    Dict[str, List[Dict[str, Any]]],
    Dict[Any, Dict[str, Any]],
]:
    """(protocol, {reviewer: ReviewerRecords}, TrialFiles, {reviewer: folded
    store pairs}, {grading: usage})."""
    proto = read_protocol(protocol)
    tv = proto["trial_version"]
    tr = trial_records
    try:
        if store_dir is not None:
            pairs = tr.store_pairs_from_dir(store_dir, tv, reviewers)
        else:
            remote = (proto.get("reservation_store") or {}).get("remote")
            if not isinstance(remote, str) or not remote:
                raise TrialInputError(
                    "the protocol has no reservation_store.remote, so there is "
                    "no store to read"
                )
            pairs = tr.store_pairs_from_remote(
                remote, tv, reviewers, state_root or tr.STATE_ROOT
            )
        files = tr.read_trial_files(trial_dir)
        folded = tr.fold_grades(files.grades, tv)
        manifests, bad = tr.index_manifests(files.manifests, tv)
        files.skipped += folded.skipped + bad
        records = tr.build(pairs, folded, manifests, tr.terminal_dispositions())
        usage = tr.grading_usage(files.grades, manifests, tv)
    except tr.RecordsError as exc:
        raise TrialInputError(str(exc))
    return proto, records, files, pairs, usage


def late_amendments(
    protocol: Path, proto: Dict[str, Any], pairs: Dict[str, List[Dict[str, Any]]]
) -> Optional[Tuple[List[Dict[str, Any]], List[str]]]:
    """(`audit`'s after_safety_look entries, what is wrong with the amendment
    log), computed by `audit`'s own functions; None for a single-file protocol,
    which has no log."""
    trial = _trial_cli()
    files = trial.protocol_files(protocol)
    if files["log"] is None:
        return None
    entries, _ = trial.read_amendment_log(files["log"])
    checks = trial.accounting.amendment_checks(
        proto, entries, pairs, trial_records.terminal_dispositions()
    )
    return checks["after_safety_look"], trial.amendment_log_problems(proto, files)


def render_amendments(
    late: Optional[Tuple[List[Dict[str, Any]], List[str]]], reviewer: str
) -> List[str]:
    """The amendments dated after `reviewer`'s safety look, as the design's
    amendment rule asks, and any problem with the log that could hide one."""
    if late is None:
        return []
    after = [e for e in late[0] if reviewer in e["reviewers"]]
    lines = [f"amendments after the safety look: {len(after) or 'none'}"]
    # A reason is free text: one line each, whatever it holds.
    lines += [f"  {e['date']}  {' '.join(e['reason'].split())}" for e in after]
    return lines + [f"  amendment log problem: {problem}" for problem in late[1]]


def missing_line(rec: Any, nonterminal: int) -> str:
    if not rec.missing_pairs:
        if nonterminal:
            return (
                f"missing data: none recorded; {nonterminal} non-terminal "
                "child(ren) withhold the decision"
            )
        return "missing data: none"
    parts = []
    for arm in trial_records.ARMS:
        reasons = sorted((r, n) for (a, r), n in rec.missing.items() if a == arm)
        if reasons:
            parts.append(f"{arm}: " + ", ".join(f"{r} {n}" for r, n in reasons))
    return f"missing data: {rec.missing_pairs} pair(s) ({'; '.join(parts)})"


def stratum_line(s: Any) -> str:
    """One stratum's pairs and raw counts (analysis.py's StratumCounts)."""
    return (
        f"{s.label}: {s.pairs} pairs; wrong of grades: diff {s.diff_wrong} of "
        f"{s.diff_grades}, repo {s.repo_wrong} of {s.repo_grades}"
    )


def several_strata(primary: Any) -> bool:
    """Whether the pairs formed more than one stratum, before any merging."""
    whole = [s for s in primary.kept + primary.left_out if s is not primary.residual]
    return len(whole) + len(primary.residual_models) > 1


def left_out_line(s: Any, primary: Any) -> str:
    """One stratum left out of `primary`, a StratifiedPrimary, and why."""
    least = trial_analysis.STRATUM_MIN_PAIRS
    why = []
    if s.difference is None:
        why.append("no grades in an arm")
    if s is primary.residual and s.pairs < least:
        why.append(f"under {least} pairs")
    return f"{stratum_line(s)} ({', '.join(why)})"


def render_strata(primary: Any) -> List[str]:
    """How the stratified primary was formed: `primary` is analysis.py's
    StratifiedPrimary."""
    kept = ", ".join(f"{s.label} ({s.pairs} pairs)" for s in primary.kept)
    lines = [
        "wrong share: the primary, repo − diff within each stratum (reviewer "
        "model / effort), averaged by pair count",
        f"  strata in the estimate: {kept or 'none, so there is no estimate'}",
    ]
    if several_strata(primary):
        lines.append(
            "  the arm table's wrong shares are pooled over every stratum, so "
            "this row need not equal their difference"
        )
    if primary.residual is None:
        lines.append("  residual stratum: none")
    else:
        lines.append(
            f"  residual stratum: {primary.residual.pairs} of {primary.pairs} "
            f"pairs ({share(primary.residual_share)}), pooled over"
        )
        lines += [f"    {stratum_line(s)}" for s in primary.residual_models]
    if primary.left_out:
        lines.append("  left out of the estimate and the draws:")
        lines += [f"    {left_out_line(s, primary)}" for s in primary.left_out]
    else:
        lines.append("  left out: none")
    ci = primary.interval
    lines.append(
        f"  draws that dropped a stratum: {primary.dropped_draws} of {ci.draws}; "
        f"undefined draws: {ci.undefined_draws}"
    )
    return lines


def render_off_target(rec: Any) -> List[str]:
    """The note that more than a fifth of the store pairs are known to have
    run off the model the target was sized on, or nothing."""
    an = trial_analysis
    got = an.off_target(rec.reviewer, [p["pair_id"] for p in rec.all_pairs], rec.strata)
    if got is None or not got.exceeds:
        return []
    family, effort = an.TARGET_SIZED_ON[rec.reviewer]
    sized = f"{family} at any effort" if effort is None else f"{family} / {effort}"
    line = (
        f"off target: {got.off} of {got.pairs} store pairs ({share(got.share)}) did "
        f"not run {sized}, which the pair target was sized on"
    )
    if got.unknown:
        line += (
            f"; {got.unknown} more are of unknown model or effort and are not "
            "counted as off target"
        )
    return [line]


UNKNOWN = "unknown"
NOT_GRADED = "not graded"


def by_name(counts: Dict[Any, int]) -> List[Tuple[Any, int]]:
    """Counts in key order, None (unknown) last."""
    return sorted(counts.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))


def unknown_why(rec: Any, pair_id: str, role: str) -> str:
    """Why a pair's grading model is unknown: "not graded" for a pair without
    one grading that has a synced manifest, else that manifest lacks it."""
    return f"{role} not recorded" if pair_id in rec.manifested else NOT_GRADED


def cell_line(cell: Any, label: str) -> List[str]:
    """One estimated SecondaryCell, and the strata its estimate leaves out."""
    est = cell.estimate
    if est.point is None:
        head = f"no estimate over its {cell.pairs} pairs"
    else:
        kept = len(est.kept)
        head = (
            f"{pp(est.point)} pp "
            f"{interval(est.interval.lower, est.interval.upper, pp)}; estimate over "
            f"{sum(s.pairs for s in est.kept)} of {cell.pairs} pairs, {kept} "
            f"{'stratum' if kept == 1 else 'strata'}"
        )
        if any(s is est.residual for s in est.kept):
            head += f"; residual share {share(est.residual_share)} of the cell"
        if est.dropped_draws:
            head += (
                f"; draws that dropped a stratum: {est.dropped_draws} of "
                f"{est.interval.draws}, undefined {est.interval.undefined_draws}"
            )
    return [f"    {label}: {head}"] + [
        f"      left out: {left_out_line(s, est)}" for s in est.left_out
    ]


def render_secondary(rec: Any, pairs: List[Any], primary: Any) -> List[str]:
    """The secondary cells over the analysed `pairs`, whose StratifiedPrimary
    is `primary`, and the reviewer by grader counts (co-review-trial/
    analysis.py, "Secondary cells"). Nothing here reaches the decision."""
    an = trial_analysis
    least = an.STRATUM_MIN_PAIRS
    families = {pid: s[0] if s else None for pid, s in rec.strata.items()}
    # (heading, {pair_id: key}, the manifest role an unknown is explained by)
    dimensions: List[Tuple[str, Dict[str, Any], Optional[str]]] = [
        ("model family", families, None),
        ("effort within model family", rec.strata, None),
        ("reconciler", rec.reconcilers, "reconciler"),
        ("grader, the model asked for", rec.graders, "grader"),
        ("matcher, the model asked for", rec.matchers, "matcher"),
        ("plugin version", rec.plugin_versions, None),
    ]
    lines = [
        "",
        f"secondary ({rec.reviewer}): wrong share, repo − diff, estimated as the "
        f"primary is within each cell of the {len(pairs)} analysed pairs",
        "  descriptive only: unadjusted for the number of cells, and no input to "
        "the decision",
        "  a residual stratum pools its models, so its share of a cell still "
        f"carries their mix; {NOT_GRADED}: no single grading with a synced manifest",
    ]
    for heading, key_of, role in dimensions:
        lines.append(f"  by {heading} (analysed pairs):")
        cells = an.secondary_cells(
            pairs, key_of, rec.strata, an.BOOTSTRAP_DRAWS, an.BOOTSTRAP_SEED, primary
        )
        small = []
        for cell in cells:
            why: Dict[Any, int] = {}
            if cell.key is None and role is not None:
                for p in pairs:
                    if key_of.get(p.pair_id) is None:
                        reason = unknown_why(rec, p.pair_id, role)
                        why[reason] = why.get(reason, 0) + 1
            parts = ", ".join(f"{reason} {n}" for reason, n in by_name(why))
            if cell.estimate is None:
                small.append(
                    f"{cell.label} {cell.pairs}" + (f" ({parts})" if parts else "")
                )
            else:
                lines += cell_line(cell, cell.label + (f" ({parts})" if parts else ""))
        if small:
            lines.append(f"    under {least} pairs, counted only: {', '.join(small)}")
        if not cells:
            lines.append("    none")

    combos: Dict[Tuple[str, str], int] = {}
    for p in rec.all_pairs:
        pid = p["pair_id"]
        grader = rec.graders.get(pid)
        if grader is None:
            grader = f"{UNKNOWN} ({unknown_why(rec, pid, 'grader')})"
        combo = (rec.model_ids.get(pid) or UNKNOWN, grader)
        combos[combo] = combos.get(combo, 0) + 1
    table = [["reviewer model_id", "grader asked for", "pairs"]]
    for (model, grader), n in sorted(
        combos.items(),
        key=lambda kv: (
            kv[0][0] == UNKNOWN,
            kv[0][0],
            kv[0][1].startswith(UNKNOWN),
            kv[0][1],
        ),
    ):
        table.append([model, grader, str(n)])
    lines += [
        "",
        f"  reviewer model by grader, counts of the {len(rec.all_pairs)} store pairs:",
    ]
    return lines + ["    " + line for line in table_lines(table)]


def render_trial(
    rec: Any,
    target: Optional[int],
    tv: str,
    late: Optional[Tuple[List[Dict[str, Any]], List[str]]] = None,
) -> List[str]:
    an = trial_analysis
    pairs = [an.pair_from_dict(p) for p in rec.analysed]
    nonterminal = sum(
        1 for p in rec.all_pairs for arm in an.ARMS if not p[arm]["terminal"]
    )
    lines = [
        f"repo-access trial ({tv}): {rec.reviewer}",
        f"enrolled {rec.enrolled} of {DASH if target is None else target} pairs; "
        f"analysed {len(pairs)}; non-terminal children {nonterminal}",
        missing_line(rec, nonterminal),
        *render_amendments(late, rec.reviewer),
    ]
    if target is None or rec.enrolled < target:
        lines.append(
            "estimates withheld until the target is enrolled: the protocol allows "
            "no interim efficacy look."
        )
        return lines

    report = an.reviewer_report(rec.reviewer, pairs, strata=rec.strata)
    primary = report.stratified
    decision = report.decision
    boot = report.bootstrap
    # Failures need outcomes, not grades: a pair that lost a grade still counts.
    known = [
        an.pair_from_dict(p)
        for p in rec.all_pairs
        if all(p[arm]["terminal"] for arm in an.ARMS)
    ]
    failure_boot = boot if known == pairs else an.bootstrap_intervals(known)
    failure_rate = an.failure_difference(known)
    f = an.failure_table(known)
    failed = {arm: an.arm_metrics(known, arm) for arm in an.ARMS}
    if rec.missing_pairs:
        decision = an.decide(
            primary.interval,
            boot.useful_yield,
            failure_rate,
            True,
        )
        lines.append(
            f"estimates cover the {len(pairs)} analysed pairs only; "
            f"{rec.missing_pairs} pair(s) with missing data are excluded."
        )
    if known != pairs:
        lines.append(
            f"failures and failure rates cover the {len(known)} pairs whose two "
            "outcomes are known."
        )
    table = [
        ["arm", "assignments", "grades", "wrong", "high", "wrong share",
         "high/assignment", "failures", "failure rate"],
    ]  # fmt: skip
    for m in (report.diff, report.repo):
        table.append([
            m.arm, str(m.assignments), str(m.grades), str(m.wrong), str(m.high),
            share(m.primary), per(m.useful_yield), str(failed[m.arm].failures),
            share(failed[m.arm].failure_rate),
        ])  # fmt: skip
    lines += [""] + table_lines(table)
    ci = an.failure_difference_interval(f)
    contrast = [
        ["repo − diff", "point", "95% interval"],
        ["wrong share (pp)", pp(primary.point),
         interval(primary.interval.lower, primary.interval.upper, pp)],
        ["high/assignment", signed(report.point.useful_yield),
         interval(boot.useful_yield.lower, boot.useful_yield.upper, signed)],
        ["failure rate (pp)", pp(failure_rate),
         interval(failure_boot.failure_rate.lower,
                  failure_boot.failure_rate.upper, pp)],
        ["failure rate, Newcombe (pp)", pp(failure_rate),
         DASH if ci is None else interval(ci[0], ci[1], pp)],
    ]  # fmt: skip
    lines += [""] + table_lines(contrast) + render_strata(primary)
    lines += render_off_target(rec)
    lines += [
        f"intervals: pair bootstrap, {boot.draws} draws, seed {boot.seed}, "
        "nearest-rank percentiles; the wrong share resamples pairs within "
        "strata, the other bootstrap rows over all pairs; the Newcombe row is a "
        "paired score interval",
        "",
        f"failures by pair: neither {f.neither}, diff only {f.diff_only}, "
        f"repo only {f.repo_only}, both {f.both}",
    ]
    for m in failed.values():
        for (outcome, reason), n in sorted(m.failure_reasons.items()):
            lines.append(f"  {m.arm}  {outcome}  {reason}: {n}")
    verdict = decision.verdict
    if decision.classification:
        verdict += f" ({decision.classification})"
    lines += ["", f"decision: {verdict}"]
    lines += [f"  {reason}" for reason in decision.reasons]
    return lines + render_secondary(rec, pairs, primary)


def seconds(value: Optional[float]) -> str:
    return DASH if value is None else f"{float(value):.1f}"


def render_waits(reviewer: str, summary: Any) -> List[str]:
    """The wait replay for one reviewer's enrolled pairs (co-review-trial/
    waits.py's docstring has the definitions)."""
    tw = trial_waits
    lines = [
        "",
        f"wait replay ({reviewer}): {summary.analysed} of {summary.pairs} pairs "
        f"analysed; replayed with {reviewer}'s repo-access finish, a replay "
        "under the trial's load",
    ]
    if summary.not_analysed:
        lines.append(
            "  not analysed: "
            + ", ".join(
                f"{r} {summary.not_analysed[r]}"
                for r in tw.REASONS
                if summary.not_analysed[r]
            )
        )
    if not summary.analysed:
        return lines
    shift = summary.reconcile_shift
    lines.append(
        f"  last finisher changed in {summary.changed_last} of {summary.analysed}; "
        "reconciliation start, replayed − observed: mean "
        f"{sum(shift) / len(shift):+.1f} s, median "
        f"{nearest_rank([float(v) for v in shift], 0.5):+.1f} s"
    )
    for name, side in (("observed", summary.observed), ("replayed", summary.replayed)):
        table = [
            [name, "runs", "last", "share last", "uniquely last", "median gap s",
             "p90 gap s", "mean exclusive s"],
        ]  # fmt: skip
        for reviewer_name in sorted(side.inputs):
            iw = side.inputs[reviewer_name]
            gaps = [float(g) for g in iw.gaps]
            table.append([
                reviewer_name, str(iw.runs), str(iw.last),
                share(iw.last / iw.runs if iw.runs else None), str(iw.unique_last),
                seconds(nearest_rank(gaps, 0.5)), seconds(nearest_rank(gaps, 0.9)),
                seconds(sum(iw.exclusive) / len(iw.exclusive) if iw.exclusive else None),
            ])  # fmt: skip
        covered = summary.analysed - len(side.timeout_exclusive)
        lines += [
            "",
            f"  runs in the {name} table: {covered} of {summary.analysed}; "
            "timeout waits are counted apart, below",
        ]
        lines += ["  " + line for line in table_lines(table)]
    lines.append("")
    for name, side in (("observed", summary.observed), ("replayed", summary.replayed)):
        n = len(side.timeout_exclusive)
        if not n:
            lines.append(f"  timeout waits, {name}: none")
            continue
        who = ", ".join(f"{k} {v}" for k, v in sorted(side.timeouts.items()))
        lines.append(
            f"  timeout waits, {name}: {n} ({who}), mean exclusive "
            f"{seconds(sum(side.timeout_exclusive) / n)} s; left out of the table"
        )
    lines.append(
        "  gaps: last minus runner-up when uniquely last; exclusive: from the later "
        "of prerequisites and the runner-up to the last finish, 0 unless uniquely "
        "last; nearest-rank percentiles"
    )
    return lines


def tokens(value: Any) -> str:
    return DASH if value is None else f"{float(value):.1f}"


def signed_tokens(value: Any) -> str:
    return DASH if value is None else f"{float(value):+.1f}"


def signed_seconds(value: Any) -> str:
    return DASH if value is None else f"{float(value):+.1f}"


def coverage(mean: Any) -> str:
    """A token mean, labelled with its coverage when it is partial."""
    if not mean.partial:
        return tokens(mean.value)
    return f"{tokens(mean.value)} (partial: {mean.known} of {mean.assignments})"


def grading_line(g: Any) -> str:
    m = g.means
    return (
        f"  grading usage per pair, apart from the reviewer's: {g.known} of "
        f"{g.pairs} pairs known; input {tokens(g.input)}, output "
        f"{tokens(g.output)} (grader {tokens(m['grader_input_tokens'])}/"
        f"{tokens(m['grader_output_tokens'])}, matcher "
        f"{tokens(m['matcher_input_tokens'])}/{tokens(m['matcher_output_tokens'])})"
    )


def render_costs(
    reviewer: str,
    pairs: List[Dict[str, Any]],
    run_rows: Dict[Any, Dict[str, Any]],
    grading_usage: List[Optional[Dict[str, Any]]],
    efforts: List[Optional[str]],
) -> List[str]:
    """Elapsed time and tokens for one reviewer's enrolled pairs: `run_rows`
    are the ledger's run rows by (host, run_id), `grading_usage` each pair's
    grading usage and `efforts` each pair's reviewer effort, None when unknown
    (co-review-trial/costs.py's docstring has the definitions)."""
    tc, an = trial_costs, trial_analysis
    draws, seed = an.BOOTSTRAP_DRAWS, an.BOOTSTRAP_SEED
    el = tc.elapsed_summary(pairs, draws, seed)
    lines = [
        "",
        f"elapsed ({reviewer}): seconds from assignment to result, over the "
        f"children that ran with a timing; {el.pairs} pairs enrolled",
    ]
    table = [
        ["arm", "timed", "median", "p90", "prep median", "prep p90",
         "dispatch median", "dispatch p90"],
    ]  # fmt: skip
    for arm in tc.ARMS:
        a = el.arms[arm]
        table.append([
            arm, str(a.elapsed.n), seconds(a.elapsed.median), seconds(a.elapsed.p90),
            seconds(a.prep.median), seconds(a.prep.p90),
            seconds(a.dispatch.median), seconds(a.dispatch.p90),
        ])  # fmt: skip
    lines += ["  " + line for line in table_lines(table)]
    for arm in tc.ARMS:
        apart = el.arms[arm].apart
        lines.append(
            f"  counted apart, {arm}: " + ", ".join(f"{k} {apart[k]}" for k in tc.APART)
        )
    for arm in tc.ARMS:
        a = el.arms[arm]
        if a.prep.n < a.elapsed.n or a.dispatch.n < a.elapsed.n:
            lines.append(
                f"  partial coverage, {arm}: prep over {a.prep.n} of {a.elapsed.n} "
                f"timed, dispatch over {a.dispatch.n} of {a.elapsed.n}"
            )
    w, ci = el.within_pair, el.within_pair_interval
    lines += [
        f"  within pair, repo − diff: {w.n} of {el.pairs} pairs with both "
        f"children timed; median {signed_seconds(w.median)} s "
        f"{interval(ci.lower, ci.upper, signed_seconds)}, p90 "
        f"{signed_seconds(w.p90)} s",
    ]
    live = tc.live_time(pairs, run_rows)
    apart = ", ".join(f"{k} {live.apart[k]}" for k in tc.LIVE_APART)
    lines.append(
        f"  live co-review, invocation to first reconciled report: {live.spread.n} "
        f"of {live.pairs} runs stamped; median {seconds(live.spread.median)} s, "
        f"p90 {seconds(live.spread.p90)} s; counted apart: {apart}"
    )
    # One group is the pooled call over again, so its summaries are reused.
    groups = tc.by_effort(pairs, efforts)
    one = len(groups) == 1
    table = [
        ["effort", "pairs", "diff timed", "diff median", "diff p90", "repo timed",
         "repo median", "repo p90", "both timed", "repo − diff median",
         "95% interval"],
    ]  # fmt: skip
    for label_, e in [("pooled", el)] + [
        (effort or UNKNOWN, el if one else tc.elapsed_summary(members, draws, seed))
        for effort, members in groups
    ]:
        w, ci = e.within_pair, e.within_pair_interval
        row = [label_, str(e.pairs)]
        for arm in tc.ARMS:
            a = e.arms[arm].elapsed
            row += [str(a.n), seconds(a.median), seconds(a.p90)]
        table.append(row + [
            str(w.n), signed_seconds(w.median),
            interval(ci.lower, ci.upper, signed_seconds),
        ])  # fmt: skip
    lines.append("  elapsed seconds by reviewer effort (store pairs):")
    lines += ["    " + line for line in table_lines(table)]
    tk = tc.token_summary(pairs, draws, seed)
    lines += [
        "",
        f"tokens ({reviewer}): mean per assignment, CLI-reported, retries "
        "included; input counts cached input",
    ]
    table = [
        ["arm", "assignments", "reported", "zero", "unknown", "input",
         "cached input", "output"],
    ]  # fmt: skip
    for arm in tc.ARMS:
        a = tk.arms[arm]
        table.append([
            arm, str(a.assignments), str(a.reported), str(a.zero), str(a.unknown),
            coverage(a.means["input_tokens"]),
            coverage(a.means["cached_input_tokens"]),
            coverage(a.means["output_tokens"]),
        ])  # fmt: skip
    lines += ["  " + line for line in table_lines(table)]
    for name, label_ in (("input_tokens", "input"), ("output_tokens", "output")):
        p = tk.paired[name]
        lines.append(
            f"  {label_}, {p.pairs} of {tk.pairs} pairs with both counts known: "
            f"repo − diff {signed_tokens(p.difference)} "
            f"{interval(p.interval.lower, p.interval.upper, signed_tokens)}; "
            f"reviewer total per pair {tokens(p.total)}"
        )
    table = [
        ["effort", "pairs", "diff input", "repo input", "input repo − diff",
         "95% interval", "diff output", "repo output", "output repo − diff",
         "95% interval"],
    ]  # fmt: skip
    for label_, t in [("pooled", tk)] + [
        (effort or UNKNOWN, tk if one else tc.token_summary(members, draws, seed))
        for effort, members in groups
    ]:
        row = [label_, str(t.pairs)]
        for name in tc.CONTRAST_FIELDS:
            p = t.paired[name]
            row += [coverage(t.arms[arm].means[name]) for arm in tc.ARMS]
            row += [
                signed_tokens(p.difference),
                interval(p.interval.lower, p.interval.upper, signed_tokens),
            ]
        table.append(row)
    lines.append("  tokens by reviewer effort (store pairs), mean per assignment:")
    lines += ["    " + line for line in table_lines(table)]
    lines += [
        "  zero: a verified pre-model failure; unknown: no usage recorded. A "
        "partial mean is over the assignments whose count is known.",
        grading_line(tc.grading_cost(grading_usage)),
        f"  intervals: pair bootstrap, {draws} draws, seed {seed}, nearest-rank "
        "percentiles",
    ]
    return lines


def render_drift(rec: Any) -> List[str]:
    """Counts of the store pairs by model_id, by plugin version, and by
    model_id within blocks of the safety look's size in enrollment order, so a
    reader can see whether the mix moved over the cohort."""
    ids = [p["pair_id"] for p in rec.all_pairs]
    size = trial_analysis.SAFETY_LOOK_PAIRS

    def tally(values: Dict[str, Optional[str]], of: List[str]) -> Dict[Any, int]:
        counts: Dict[Any, int] = {}
        for pid in of:
            value = values.get(pid)
            counts[value] = counts.get(value, 0) + 1
        return counts

    lines = ["", f"  drift, counts of the {len(ids)} store pairs:"]
    models = by_name(tally(rec.model_ids, ids))
    for head, counts in (
        ("model_id", models),
        ("plugin version", by_name(tally(rec.plugin_versions, ids))),
    ):
        table = [[head, "pairs"]] + [[k or UNKNOWN, str(n)] for k, n in counts]
        lines += ["    " + line for line in table_lines(table)] + [""]
    table = [["enrollment order"] + [k or UNKNOWN for k, _ in models]]
    for start in range(0, len(ids), size):
        block = ids[start : start + size]
        counts_ = tally(rec.model_ids, block)
        table.append(
            [f"{start + 1}-{start + len(block)}"]
            + [str(counts_.get(k, 0)) for k, _ in models]
        )
    return lines + ["    " + line for line in table_lines(table)]


def render_sensitivity(rec: Any, run_rows: Dict[Any, Dict[str, Any]]) -> List[str]:
    """Secondary outcomes and robustness checks over one reviewer's analysed
    pairs, with the drift counts over its store pairs: `rec` is its
    ReviewerRecords, `run_rows` the ledger's run rows by (host, run_id)
    (co-review-trial/sensitivity.py's docstring has the definitions)."""
    ts, an = trial_sensitivity, trial_analysis
    draws, seed = an.BOOTSTRAP_DRAWS, an.BOOTSTRAP_SEED
    pairs = [an.pair_from_dict(p) for p in rec.analysed]
    repo_of, pr_of = ts.identities(rec.pair_runs, run_rows)
    indices = ts.draw_indices(len(pairs), draws, seed)
    sec = ts.secondary_summary(pairs, rec.unique_high, indices)
    lines = [
        "",
        f"sensitivity ({rec.reviewer}): secondary outcomes and robustness checks "
        f"over the {len(pairs)} analysed pairs",
    ]
    nonterminal = sum(1 for p in pairs for arm in an.ARMS if not p.child(arm).terminal)
    if nonterminal:
        lines.append(
            f"  {nonterminal} non-terminal child(ren) among them count as "
            "assignments with what they hold, so the per-assignment figures "
            "may read low"
        )
    table = [
        ["arm", "assignments", "grades", "not-applicable", "out-of-scope",
         "findings/assignment", "unique-high", "unique-high/assignment"],
    ]  # fmt: skip
    for arm in ts.ARMS:
        a = sec.arms[arm]
        table.append([
            arm, str(a.assignments), str(a.grades),
            f"{a.not_applicable} ({share(a.not_applicable_share)})",
            f"{a.out_of_scope} ({share(a.out_of_scope_share)})",
            per(a.findings), str(a.unique_high), per(a.unique_high_per_assignment),
        ])  # fmt: skip
    lines += ["  " + line for line in table_lines(table)]
    contrast = [["repo − diff", "point", "95% interval"]]
    for name, label_, fmt in (
        ("not_applicable_share", "not-applicable share (pp)", pp),
        ("out_of_scope_share", "out-of-scope share (pp)", pp),
        ("findings", "findings/assignment", signed),
        ("unique_high", "unique-high/assignment", signed),
    ):
        c = sec.contrasts[name]
        contrast.append(
            [label_, fmt(c.point), interval(c.interval.lower, c.interval.upper, fmt)]
        )
    lines += [""] + ["  " + line for line in table_lines(contrast)]
    lines += [
        "  unique-high: verdict high with the reviewer as the only source; the "
        "trial ledger has no human_corroborated.",
        "  findings on stubbed generated paths: not recorded (the grade rows "
        "carry no generated-path field)",
        f"  intervals: pair bootstrap, {draws} draws, seed {seed}, nearest-rank "
        "percentiles",
    ]

    rows = ts.repo_counts(pairs, repo_of)
    lines += ["", "  counts by repo (from the ledger run rows):"]
    table = [
        ["repo", "pairs", "diff grades", "diff wrong", "diff high", "diff fail",
         "repo grades", "repo wrong", "repo high", "repo fail"],
    ]  # fmt: skip
    for row in rows:
        d, r = row.arms["diff"], row.arms["repo"]
        table.append([
            row.repo, str(row.pairs),
            str(d.grades), str(d.wrong), str(d.high), str(d.failures),
            str(r.grades), str(r.wrong), str(r.high), str(r.failures),
        ])  # fmt: skip
    lines += ["    " + line for line in table_lines(table)]

    # The protocol pins no CLI version, so pairs span the versions that
    # passed verification; this is where a version effect would show.
    rows = ts.repo_counts(pairs, rec.cli_versions)
    lines += ["", f"  counts by {rec.reviewer} CLI version (from the store):"]
    table = [
        ["version", "pairs", "diff grades", "diff wrong", "diff high", "diff fail",
         "repo grades", "repo wrong", "repo high", "repo fail"],
    ]  # fmt: skip
    for row in rows:
        d, r = row.arms["diff"], row.arms["repo"]
        table.append([
            row.repo, str(row.pairs),
            str(d.grades), str(d.wrong), str(d.high), str(d.failures),
            str(r.grades), str(r.wrong), str(r.high), str(r.failures),
        ])  # fmt: skip
    lines += ["    " + line for line in table_lines(table)]
    lines += render_drift(rec)

    weights = ts.repo_mix((p["pair_id"] for p in rec.all_pairs), repo_of)
    std = ts.standardized_primary(pairs, repo_of, weights, indices)
    ci = std.interval
    lines += [
        "",
        "  primary standardized to the enrolled repo mix (wrong share, repo − "
        f"diff): diff {share(std.diff)}, repo {share(std.repo)}, "
        f"{pp(std.contrast)} pp {interval(ci.lower, ci.upper, pp)}",
        f"    eligible repos (grades in both arms): {', '.join(std.eligible) or 'none'}"
        f"; excluded: {', '.join(std.excluded) or 'none'}; covers "
        f"{share(std.coverage)} of the enrolled mix; {std.unknown_pairs} analysed "
        "pair(s) with an unknown repo left out",
    ]

    first = ts.first_review_per_pr(pairs, pr_of, [p["pair_id"] for p in rec.all_pairs])
    again = an.stratified_primary(first.pairs, rec.strata, draws, seed)
    covered = sum(s.pairs for s in again.kept)
    lines += [
        "",
        f"  first review per PR: kept {first.kept} of {len(pairs)} analysed pairs; "
        f"dropped {first.dropped} repeat review(s); {first.unidentifiable} not "
        "identifiable by repo and PR, all kept",
        f"    primary, repo − diff, wrong share: {pp(again.point)} pp "
        f"{interval(again.interval.lower, again.interval.upper, pp)}",
    ]
    if several_strata(again) or again.left_out:
        lines.append(
            f"    strata formed again over the kept pairs; {covered} of "
            f"{again.pairs} are in a stratum the estimate uses"
        )
    return lines


def _reasons(counts: Any) -> str:
    return ", ".join(f"{why} {n}" for why, n in sorted(counts.items())) or "none"


def noise_sources(
    proto: Dict[str, Any], inputs: List[Any], manifests: Dict[Any, Any]
) -> str:
    """What live-versus-base disagreement measures over `inputs` (NoiseInputs),
    for the grader-noise label: harness difference plus noise, and model
    difference too when any base row's live reconciler is not the model that
    graded it, or either is unknown. The grader is the one the grading's
    manifest planned, else the protocol's, when the row's models include it,
    and unknown otherwise. A row with no `reconciler_model` key predates the
    field, and takes both models from the protocol."""
    legacy = (proto.get("eligibility") or {}).get("reconciler_model")
    pinned = (proto.get("models") or {}).get("grader")
    for item in inputs:
        manifest = manifests.get(item.grading)
        planned = (manifest.grader_model if manifest else None) or pinned
        for row in item.base:
            live, grader = legacy, pinned
            if "reconciler_model" in row:
                live = row["reconciler_model"]
                models = row.get("grader_models")
                ran = isinstance(models, list) and planned in models
                grader = planned if ran else None
            if live is None or live != grader:
                return "model difference plus harness difference plus noise"
    return "harness difference plus noise"


def render_descriptive(
    rec: Any,
    manifests: Dict[Any, Any],
    local: Any,
    proto: Dict[str, Any],
) -> List[str]:
    """Grader noise and the overlap of high findings for one reviewer
    (co-review-trial/descriptive.py's docstring has the definitions).
    `proto` is the cohort's protocol."""
    td = trial_descriptive
    inputs, missed = td.noise_inputs(rec, manifests, local)
    noise = td.grader_noise(inputs)
    sources = noise_sources(proto, inputs, manifests)
    lines = [
        "",
        f"descriptive ({rec.reviewer}): grader noise and high-finding overlap; "
        "neither changes a grade",
        f"  grader noise ({sources}): live grade versus "
        "base-run grade of the same finding (sources and location)",
        f"    gradings: {noise.gradings} covered on this host; not covered: "
        f"{_reasons(missed)}; base packet not the live input: "
        f"{noise.base_differs}, left out",
        f"    same grade: {noise.agree} of {noise.compared} matched findings "
        f"({share(noise.agreement)})",
        f"    left out: {noise.omitted} citing an omitted path, "
        f"{noise.human_only} human-only, {noise.unmapped} with an unmapped "
        f"label, {noise.ambiguous} sharing an identity; live findings left "
        f"out: {noise.live_unmapped} with an unmapped source, "
        f"{noise.live_ambiguous} sharing an identity; unpartnered: "
        f"{noise.base_only} base-only, {noise.live_only} live-only",
    ]
    if noise.disagreements:
        lines.append(
            "    different grade (live -> base): "
            + ", ".join(
                f"{a} -> {b} {n}" for (a, b), n in sorted(noise.disagreements.items())
            )
        )
    items, left, missed = td.overlap_inputs(rec, manifests, local)
    ov = td.overlap(items, left, missed)
    lines += [
        f"  overlap of high findings over the {ov.pairs} analysed pairs "
        "(the grading's recorded matcher calls, replayed):",
        f"    compared: {ov.compared} pair(s) ({ov.diff_highs} diff highs, "
        f"{ov.repo_highs} repo highs); not compared: {_reasons(ov.not_compared)}; "
        f"not covered: {_reasons(ov.not_covered)}",
        f"    issues found by both instances: {ov.both}; by the diff instance "
        f"only: {ov.diff_only}; by the repo instance only: {ov.repo_only}",
    ]
    return lines


def render_safety(rec: Any, tv: str) -> Tuple[List[str], bool]:
    """(lines, refused)."""
    an = trial_analysis
    pairs = [an.pair_from_dict(p) for p in rec.all_pairs]
    look = an.safety_look(pairs)
    n = an.SAFETY_LOOK_PAIRS
    head = f"repo-access safety look ({tv}): {rec.reviewer}"
    if look.verdict == "waiting":
        return [
            head,
            f"refused: {look.pairs} of the first {n} pairs enrolled, "
            f"{look.nonterminal} of their children non-terminal; the look waits "
            f"for all {n} pairs to be terminal.",
        ], True
    window = rec.all_pairs[:n]
    analysed = {p["pair_id"] for p in rec.analysed}
    gaps = sum(1 for p in window if p["pair_id"] not in analysed)
    lines = [
        head,
        f"first {look.pairs} pairs: diff failures {look.diff_failures} "
        f"({share(look.diff_rate)}), repo failures {look.repo_failures} "
        f"({share(look.repo_rate)}), repo − diff {pp(look.difference)} pp",
        f"verdict: {look.verdict}"
        + (
            " (repo exceeds diff by more than 10 points: pause enrollment)"
            if look.verdict == "pause"
            else ""
        ),
    ]
    if gaps:
        lines.append(
            f"{gaps} of these pairs lack grading data; the look counts "
            "failures only, and reads them from the store."
        )
    return lines, False


def cohort_report(
    args: argparse.Namespace,
    protocol: Path,
    reviewers: List[str],
    enrolled: List[str],
    default: bool,
) -> Optional[Tuple[str, List[str], bool]]:
    """(trial_version, report lines, whether its safety look refused) for one
    cohort, or None for a cohort other than the default that has enrolled no
    pair: it has not started, and leaving it out keeps the default's report
    as it was. Such a cohort has no store until its protocol names a remote.
    A cohort other than the default keeps its state under T/<trial_version>,
    as co-review-trial.py's version_root does. `reviewers` are the ones
    reported; whether such a cohort has started is read from every reviewer
    it `enrolled`, so --reviewer never hides a cohort another has started."""
    state_root = Path(trial_records.STATE_ROOT)
    if not default:
        proto = read_protocol(protocol)
        tv = proto["trial_version"]
        if not tv or "/" in tv or tv.startswith("."):
            raise TrialInputError(f"{protocol}: no usable trial_version")
        remote = (proto.get("reservation_store") or {}).get("remote")
        if args.store_dir is None and not (isinstance(remote, str) and remote):
            return None
        state_root = state_root / tv
    try:
        trial_dir = args.trial_dir or trial_records.TRIAL_DIR
        proto, records, files, store_pairs, usage = load_trial(
            protocol,
            trial_dir,
            args.store_dir,
            reviewers if default else enrolled,
            state_root,
        )
        if not default and not any(store_pairs.values()):
            return None
        late = late_amendments(protocol, proto, store_pairs)
        ledgers = args.ledger or [str(DEFAULT_LEDGER), str(SHARED_LEDGERS)]
        where = ", ".join(str(Path(v).expanduser()) for v in ledgers)
        targets = (proto.get("allocation") or {}).get("target_pairs") or {}
        due = {
            r for r in reviewers
            if type(targets.get(r)) is int and records[r].enrolled >= targets[r]
        }  # fmt: skip
        # The ledgers and this host's trial files feed only the sections shown
        # with the estimates, so they are read only when those show.
        run_rows = local = None
        local_skipped = 0
        if due and not args.safety_look:
            try:
                run_rows = trial_waits.read_run_rows(expand(ledgers))
            except (OSError, UnicodeDecodeError) as exc:
                raise TrialInputError(f"ledger: {exc}")
            td = trial_descriptive
            rows_file = args.rows_file or td.rows_path()
            try:
                local, local_skipped = td.read_local(
                    rows_file,
                    expand(ledgers),
                    args.record_dir or td.RECORD_DIR,
                    cohort_runs_dir(args, proto["trial_version"], default),
                    proto["trial_version"],
                )
            except (OSError, UnicodeDecodeError) as exc:
                raise TrialInputError(f"host files: {exc}")
            manifests, _ = trial_records.index_manifests(
                files.manifests, proto["trial_version"]
            )
    except TrialInputError as exc:
        if default:
            raise
        raise TrialInputError(f"{protocol.name}: {exc}")
    tv = proto["trial_version"]
    out: List[str] = []
    refused = False
    for reviewer in reviewers:
        if out:
            out.append("")
        rec = records[reviewer]
        if args.safety_look:
            lines, waiting = render_safety(rec, tv)
            refused = refused or waiting
        else:
            target = targets.get(reviewer)
            target = target if type(target) is int else None
            lines = render_trial(rec, target, tv, late)
            # The replay is an outcome like the estimates, so it waits for the
            # target too: the protocol allows no interim look.
            if run_rows is not None and reviewer in due:
                waits = [
                    trial_waits.pair_wait(p, reviewer, run_rows.rows)
                    for p in store_pairs.get(reviewer, [])
                ]
                lines += render_waits(reviewer, trial_waits.summarize(waits))
            if run_rows is not None and reviewer in due:
                lines += render_costs(
                    reviewer,
                    store_pairs.get(reviewer, []),
                    run_rows.rows,
                    [usage.get(g) if g else None for g in rec.gradings],
                    [(rec.strata.get(p["pair_id"]) or (None, None))[1]
                     for p in rec.all_pairs],
                )  # fmt: skip
                lines += render_sensitivity(rec, run_rows.rows)
                if local is not None:
                    lines += render_descriptive(rec, manifests, local, proto)
        out.extend(lines)
    out += [
        "",
        f"trial files: {files.files} read from {trial_dir}, {files.skipped} "
        "record(s) skipped. Run co-review-ledger-sync.py --pull first.",
    ]
    if run_rows is not None:
        out.append(
            f"run rows: {len(run_rows.rows)} from {run_rows.files} ledger file(s) "
            f"in {where}, {run_rows.skipped} line(s) skipped."
        )
    if local is not None:
        out.append(
            f"rows file: {rows_file}, {local_skipped} line(s) skipped; the "
            "descriptive section reads this host's files only."
        )
    return tv, out, refused


def cohort_runs_dir(args: argparse.Namespace, tv: str, default: bool) -> Path:
    """T/runs for the default cohort, T/<trial_version>/runs for another;
    --runs-dir stands in for T/runs, and another cohort reads
    <runs-dir>/<trial_version>."""
    if default:
        return args.runs_dir or trial_descriptive.runs_root()
    if args.runs_dir is not None:
        return args.runs_dir / tv
    return Path(trial_records.STATE_ROOT) / tv / "runs"


def trial_main(args: argparse.Namespace) -> int:
    """Print each cohort's section. A cohort other than the default that cannot
    be read (its store unreachable, say) never costs the default's report:
    the sections that could be read print exactly as they would without it,
    its error goes to stderr, and the exit is still 2. The default cohort's
    own error prints nothing, as before."""
    protocols = args.protocol or list(TRIAL_PROTOCOLS[args.trial])
    sections: List[List[str]] = []
    errors: List[str] = []
    refused = False
    try:
        # Read every cohort's reviewers first; a cohort other than the default
        # whose protocol cannot be read is left out with its error, as one
        # whose store cannot be read is below.
        cohorts: List[Tuple[int, Path, List[str]]] = []
        for i, p in enumerate(protocols):
            try:
                cohorts.append((i, p, read_protocol(p)["reviewers"]))
            except TrialInputError as exc:
                if i == 0:
                    raise
                errors.append(str(exc))
        if args.reviewer and all(args.reviewer not in r for _, _, r in cohorts):
            if not errors:
                raise TrialInputError(f"{args.reviewer} is not enrolled in this trial")
            cohorts = []  # it may be enrolled in a cohort that could not be read
        default_tv: Optional[str] = None
        for i, protocol, enrolled in cohorts:
            if args.reviewer and args.reviewer not in enrolled:
                continue
            reviewers = [args.reviewer] if args.reviewer else enrolled
            try:
                result = cohort_report(args, protocol, reviewers, enrolled, i == 0)
            except TrialInputError as exc:
                if i == 0:
                    raise
                errors.append(str(exc))
                continue
            if result is None:
                continue
            tv, lines, waiting = result
            refused = refused or waiting
            if i == 0:
                default_tv = tv
            else:
                # A cohort is its own trial: its results say nothing about the
                # default cohort's, and are never pooled with them.
                lines = [
                    f"cohort {tv}: analysed on its own, apart from "
                    f"{default_tv or 'the default cohort'}; neither cohort's "
                    "result says anything about the other.",
                    "",
                ] + lines
            sections.append(lines)
    except TrialInputError as exc:
        print(f"co-review-stats --trial: {exc}", file=sys.stderr)
        return 2
    print("\n\n".join("\n".join(lines) for lines in sections))
    for error in errors:
        print(f"co-review-stats --trial: {error}", file=sys.stderr)
    if errors:
        return 2
    return 1 if refused else 0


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
    ap.add_argument(
        "--trial",
        choices=sorted(TRIAL_PROTOCOLS),
        help="print the trial report instead of the reviewer table (owner-run)",
    )
    ap.add_argument(
        "--reviewer",
        choices=["codex", "agy"],
        help="with --trial: report this reviewer only",
    )
    ap.add_argument(
        "--safety-look",
        action="store_true",
        help="with --trial: print only the safety look at the first 50 pairs",
    )
    ap.add_argument("--trial-dir", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--store-dir", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--protocol", type=Path, action="append", help=argparse.SUPPRESS)
    ap.add_argument("--rows-file", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--record-dir", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--runs-dir", type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.trial:
        return trial_main(args)
    if args.reviewer or args.safety_look:
        ap.error("--reviewer and --safety-look need --trial")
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
