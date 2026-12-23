"""Repo-access trial: the per-pair records the analysis reads, built from the
reservation store and every host's synced trial file.

scripts/co-review-stats.py loads this file by path (its directory has a
hyphen) as `trial_records`, for its owner-run `--trial repo-access` report.
Nothing inside a co-review run imports it. It builds plain dicts in the form
co-review-trial/analysis.py's `pair_from_dict` takes, so it does not depend on
that module and that module stays pure. The design is
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "Outcomes"; the issue
is #1833.

## Inputs

- The reservation store: each reviewer's pairs, folded by store.py's
  `list_pairs`, in enrollment order. A child's disposition there is its
  terminal disposition, and its `data.reason` says why it failed.
- The synced trial files, `trial/<host>.jsonl` in the shared ledger clone
  (co-review-ledger-sync.py --pull leaves them at TRIAL_DIR; the record shapes
  are in dev_docs/designs/2026-10-18-co-review-ledger-sync.md, "The trial's
  grading data"). Each line is a `grade` record (one row of a host's rows
  file, R) or a `manifest` record (one grading). Records of another trial
  version are ignored.

## Run state

A grading run is keyed (host, grading_id, packet, target, dispatch_index).
Its state is the status of the LAST grade record with that key, across the
files in sorted name order and within a file in line order; a graded run's
verdicts are the graded records after its last non-graded one, so a recovered
run is judged by its recovery alone, as accounting.py folds R. Each run keeps
those verdict records whole too (`RunState.rows`), so descriptive.py can fold
a host's own rows file, which still has the file, line and issue, the same
way. A line that is not such a record is counted as skipped, never fatal.

## Attribution

A store pair is joined to its grading through the manifests' `enrolled:
[{reviewer, label, pair_key}]`, and to a driver no-input row (a grade record
under a grading of its own, with no manifest) through that row's
`pair_keys[target]`.

- Diff child: the base run's verdict records whose `sources` name the
  reviewer's manifest label. A label in the grading's `diff_no_output` carried
  its live findings, so the child counts one `no_result` failure and no
  findings, whatever the base run graded.
- Repo child: the verdict records of the swap run whose target is the
  reviewer, credited through the same label. The other reviewer's label in
  that packet is never counted. A no-input swap run is one `no_result`
  failure with no findings.
- A child whose store disposition is a failure keeps that failure as its
  outcome (`failed`, `timed_out`, `abandoned`), with the store's reason, or
  the disposition when the store gives none. It still counts any grades its
  run has. `crossed-over` maps to outcome `failed`, reason `crossed-over`: the
  child did not run in its intended condition, so its assignment failed, and
  any grades stay with the condition it was assigned (intention to treat).
- A diff child with no grading that failed in the store is a known failure
  with no output: the driver grades only a reviewer whose diff child ran.
  The same holds for a repo child that failed in the store and has no swap run.
- A child that is not yet terminal is a record with `terminal: false` and
  outcome "ok"; the analysis treats it as missing data on its own.

## Unique high and run identity

Beside each pair dict, the records carry two sidecars keyed by `pair_id`, so
the pair dicts keep the exact form `pair_from_dict` takes. `unique_high` is
`{arm: count}`: the verdict records of the run the arm's findings come from
whose verdict is `high` and whose `sources` is exactly the reviewer's label
alone, the rule of co-review-stats.py's ledger table. A child with no graded
run, or one whose findings are missing, counts 0. `pair_runs` is
`(host, run_id)`, the live run the pair was enrolled from, which keys the
ledger's run rows (repo and PR identity). Both cover every store pair.

A third sidecar, `cli_versions`, is `{pair_id: version or None}`: the
reviewer CLI version `launch` stamps on every child update (store `data`
key `cli_version`). The protocol pins no CLI version, so it is what the
by-version counts group on. Both children carry the same stamp; a pair
whose children name none, or name different ones, is None.

A fourth, `strata`, is `{pair_id: (model_family, effort) or None}`: the
reviewer model and effort the pair ran at, which the primary is stratified by
(analysis.py's `stratified_primary`). `launch` records both fields in the
store `data` of each child it spawned. A child without both keys is skipped,
since one that failed in setup made no model call and recorded neither. The
pair is None, unknown, when no child recorded them (a pair launched before
the fields existed, or both children failed in setup), when a recorded value
is null or empty, and when the two children differ, which `audit` also fails.

Five more feed only the report's secondary tables, each `{pair_id: value or
None}`, None being unknown:

- `model_ids`: the store data's `model_id`, read by the rule of `strata`.
- `plugin_versions`: the `plugin_version` stamp, read by the rule of
  `cli_versions`, so a child without one makes the pair unknown.
- `graders`, `matchers` and `reconcilers`: `grader_model`, `matcher_model` and
  `reconciler_model` of the manifest of the pair's one grading. The first two
  are the models the grading asked for; the model the CLI reported is on the
  rows alone, as `grader_models`, which the sync leaves behind. The third is
  the live reconciler that ran.

A manifest lacks a model field when it was written before the field existed or
first pushed by a sync that dropped it. Nothing fills the gap from the
protocol: that names what a cohort asks for, not what this grading recorded.
`manifested` holds the pairs whose one grading has a synced manifest, so a
report can tell a pair that was not graded from one whose manifest lacks the
field.

## Grading usage

Every row one grading attempt (a `grade` or a `recover`) appends carries the
same `usage_attempt` id and its grader and matcher token counts
(co-review-trial.py, "State records"). A grading's usage is the sum over its
attempts, a count unknown (None) when any attempt's is, or when any of its
rows predates the fields. A grading with no rows has unknown usage. An attempt
that died before its append left no rows, so its usage is not seen.

## Missing data

An arm whose findings cannot be reconstructed is missing, with a reason:
`no synced manifest` (the child ran, but no synced grading enrolls it),
`two gradings` (two gradings name the pair), `base run <state>` or `swap run
<state>` (the run is missing, invalid, or has no record), `no swap run`
(the repo child ran, but its grading neither dispatched nor skipped it), and
`ungraded findings` (the run's `labels_with_findings` lists the reviewer's
label, but no verdict names it: the grades were lost). A label the graded run
does not list there is not missing: its reviewer found nothing, which is zero
findings.

A pair with a missing arm is left out of the analysed pairs and counted by arm
and reason; the caller passes `missing_data=True` to the decision. It still
gets a best-known record, which the safety look reads: there its failures
come from the store, plus any no_result a grading row establishes (a no-input
swap row, or the grading's `diff_no_output`), since the look reads failures
only.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

ARMS = ("diff", "repo")
STATUSES = ("graded", "missing", "invalid", "no-input")
TRIAL_DIR = Path.home() / ".claude" / "co-review" / "shared" / "trial"
STATE_ROOT = Path.home() / ".claude" / "co-review-trial"

# Store disposition -> analysis outcome, for the terminal failures.
FAILURE_OUTCOMES = {
    "failed": "failed",
    "timed-out": "timed_out",
    "abandoned": "abandoned",
    "crossed-over": "failed",
}
CROSSED_OVER = "crossed-over"
DIFF_NO_OUTPUT = "diff_no_output"
UNGRADED = "ungraded findings"
NO_INPUT = "no-input"

PairKey = Tuple[str, str, str, str]  # trial_version, host, run_id, reviewer
Grading = Tuple[str, str]  # host, grading_id
RunKey = Tuple[str, str, str, Optional[str], Optional[int]]


class RecordsError(Exception):
    """The store or a trial file could not be read."""


def _store() -> Any:
    mod = sys.modules.get("co_review_trial_store")
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            "co_review_trial_store", Path(__file__).resolve().parent / "store.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


# --- the reservation store ---------------------------------------------------


def store_pairs_from_dir(
    root: Path, trial_version: str, reviewers: List[str]
) -> Dict[str, List[Dict[str, Any]]]:
    """Each reviewer's folded pairs, in enrollment order, from a local copy of
    the store laid out as the store repo is (pairs/<trial_version>/
    <reviewer>.jsonl). An absent file is no pairs."""
    store = _store()
    out: Dict[str, List[Dict[str, Any]]] = {}
    for reviewer in reviewers:
        try:
            path = root / store.store_path(trial_version, reviewer)
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                text = ""
            out[reviewer] = store.list_pairs(store.parse_events(text))
        except (store.StoreError, OSError, UnicodeDecodeError) as exc:
            raise RecordsError(f"reservation store ({reviewer}): {exc}")
    return out


def store_pairs_from_remote(
    remote: str, trial_version: str, reviewers: List[str], state_root: Path
) -> Dict[str, List[Dict[str, Any]]]:
    """Each reviewer's folded pairs from a live fetch of the store, through
    the trial's own clone at state_root/store-clone, as `audit` reads them."""
    store = _store()
    try:
        gs = store.GitStore(state_root, remote)
    except store.StoreError as exc:
        raise RecordsError(f"reservation store: {exc}")
    out: Dict[str, List[Dict[str, Any]]] = {}
    for reviewer in reviewers:
        try:
            out[reviewer] = store.list_pairs(gs.events(trial_version, reviewer))
        except (store.StoreError, OSError) as exc:
            raise RecordsError(f"reservation store ({reviewer}): {exc}")
    return out


def terminal_dispositions() -> frozenset:
    return _store().TERMINAL


# --- the synced trial files ---------------------------------------------------


@dataclass
class TrialFiles:
    grades: List[Dict[str, Any]]
    manifests: List[Dict[str, Any]]
    files: int
    skipped: int


def read_trial_files(trial_dir: Path) -> TrialFiles:
    """Every `*.jsonl` in trial_dir, in sorted name order, split on `type`.
    An absent directory is no files; an unreadable file raises RecordsError."""
    grades: List[Dict[str, Any]] = []
    manifests: List[Dict[str, Any]] = []
    skipped = files = 0
    if not trial_dir.is_dir():
        return TrialFiles(grades, manifests, 0, 0)
    for path in sorted(p for p in trial_dir.glob("*.jsonl") if p.is_file()):
        files += 1
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise RecordsError(f"{path}: unreadable: {exc}")
        for line in data.split(b"\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                skipped += 1
                continue
            kind = rec.get("type") if isinstance(rec, dict) else None
            if kind == "grade":
                grades.append(rec)
            elif kind == "manifest":
                manifests.append(rec)
            else:
                skipped += 1
    return TrialFiles(grades, manifests, files, skipped)


def _pair_key(value: Any) -> Optional[PairKey]:
    if not isinstance(value, dict):
        return None
    parts = tuple(value.get(k) for k in ("trial_version", "host", "run_id", "reviewer"))
    if not all(isinstance(p, str) and p for p in parts):
        return None
    return parts  # type: ignore[return-value]


@dataclass
class RunState:
    status: str
    # (sources, verdict) of the graded verdict records since the last
    # non-graded one.
    verdicts: List[Tuple[List[str], str]] = field(default_factory=list)
    pair_keys: Dict[str, PairKey] = field(default_factory=dict)
    # The rows behind `verdicts`, whole and in the same order: a host's own
    # rows file keeps the file, line and issue the synced copy drops.
    rows: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Folded:
    states: Dict[RunKey, RunState]
    # Per grading, the labels its records list in diff_no_output (the list is
    # the same on every record of a grading).
    diff_no_output: Dict[Grading, Set[str]]
    skipped: int


def _run_key(row: Dict[str, Any]) -> Optional[RunKey]:
    host, gid, packet = row.get("host"), row.get("grading_id"), row.get("packet")
    target, index = row.get("target"), row.get("dispatch_index")
    if (
        not isinstance(host, str)
        or not host
        or not isinstance(gid, str)
        or not gid
        or packet not in ("base", "swap")
        or not (target is None or isinstance(target, str))
        or not (index is None or type(index) is int)
        or row.get("status") not in STATUSES
    ):
        return None
    return (host, gid, packet, target, index)


def fold_grades(rows: List[Dict[str, Any]], trial_version: str) -> Folded:
    """The latest state of each run of this trial (module docstring, "Run
    state"). Records of another trial are ignored; a record missing a key
    field is skipped and counted."""
    states: Dict[RunKey, RunState] = {}
    dno: Dict[Grading, Set[str]] = {}
    skipped = 0
    for row in rows:
        if row.get("trial_version") != trial_version:
            continue
        key = _run_key(row)
        if key is None:
            skipped += 1
            continue
        status = row["status"]
        prev = states.get(key)
        verdicts: List[Tuple[List[str], str]] = []
        kept: List[Dict[str, Any]] = []
        if status == "graded" and prev is not None and prev.status == "graded":
            verdicts = list(prev.verdicts)
            kept = list(prev.rows)
        pks: Dict[str, PairKey] = {}
        raw = row.get("pair_keys")
        if isinstance(raw, dict):
            for reviewer, value in raw.items():
                pk = _pair_key(value)
                if isinstance(reviewer, str) and pk is not None:
                    pks[reviewer] = pk
        state = RunState(status, verdicts, pks, kept)
        verdict = row.get("verdict")
        if status == "graded" and isinstance(verdict, str) and verdict:
            srcs = row.get("sources")
            names = (
                [s for s in srcs if isinstance(s, str)]
                if isinstance(srcs, list)
                else []
            )
            state.verdicts.append((names, verdict))
            state.rows.append(row)
        states[key] = state
        labels = row.get("diff_no_output")
        if isinstance(labels, list):
            grading = (key[0], key[1])
            dno.setdefault(grading, set()).update(
                lbl for lbl in labels if isinstance(lbl, str)
            )
    return Folded(states, dno, skipped)


@dataclass
class Manifest:
    labels: Dict[str, str]  # reviewer -> label
    pair_keys: Dict[str, PairKey]  # reviewer -> pair key
    runs: List[Tuple[str, Optional[str], int]]  # (packet, target, dispatch_index)
    # run -> the labels whose reviewer output had findings for the grader
    findings: Dict[Tuple[str, Optional[str], int], FrozenSet[str]] = field(
        default_factory=dict
    )
    # The models the grading asked for, and the live reconciler that ran; None
    # when the manifest does not record one.
    grader_model: Optional[str] = None
    matcher_model: Optional[str] = None
    reconciler_model: Optional[str] = None


def _name(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def index_manifests(
    manifests: List[Dict[str, Any]], trial_version: str
) -> Tuple[Dict[Grading, Manifest], int]:
    """({(host, grading_id): Manifest}, count of malformed manifests). A
    manifest repeated for one grading keeps its first copy: a grading's
    manifest is written once."""
    out: Dict[Grading, Manifest] = {}
    bad = 0
    for m in manifests:
        if m.get("trial_version") != trial_version:
            continue
        host, gid = m.get("host"), m.get("grading_id")
        enrolled, runs = m.get("enrolled"), m.get("runs")
        if not (isinstance(host, str) and host and isinstance(gid, str) and gid):
            bad += 1
            continue
        if not isinstance(enrolled, list) or not isinstance(runs, list):
            bad += 1
            continue
        labels: Dict[str, str] = {}
        pks: Dict[str, PairKey] = {}
        parsed: List[Tuple[str, Optional[str], int]] = []
        findings: Dict[Tuple[str, Optional[str], int], FrozenSet[str]] = {}
        ok = True
        for e in enrolled:
            reviewer = e.get("reviewer") if isinstance(e, dict) else None
            lbl = e.get("label") if isinstance(e, dict) else None
            pk = _pair_key(e.get("pair_key")) if isinstance(e, dict) else None
            if not (isinstance(reviewer, str) and isinstance(lbl, str) and pk):
                ok = False
                break
            labels[reviewer] = lbl
            pks[reviewer] = pk
        for r in runs:
            if not isinstance(r, dict):
                ok = False
                break
            packet, target, index = (
                r.get("packet"),
                r.get("target"),
                r.get("dispatch_index"),
            )
            if (
                packet not in ("base", "swap")
                or not (target is None or isinstance(target, str))
                or type(index) is not int
            ):
                ok = False
                break
            with_findings = r.get("labels_with_findings", [])
            if not isinstance(with_findings, list) or not all(
                isinstance(lbl, str) for lbl in with_findings
            ):
                ok = False
                break
            parsed.append((packet, target, index))
            findings[(packet, target, index)] = frozenset(with_findings)
        if not ok:
            bad += 1
            continue
        out.setdefault(
            (host, gid),
            Manifest(
                labels,
                pks,
                parsed,
                findings,
                grader_model=_name(m.get("grader_model")),
                matcher_model=_name(m.get("matcher_model")),
                reconciler_model=_name(m.get("reconciler_model")),
            ),
        )
    return out, bad


# --- building the records -----------------------------------------------------


@dataclass
class ReviewerRecords:
    """One reviewer's records, in enrollment order.

    analysed      pair dicts (pair_from_dict form) with no missing arm.
    all_pairs     a best-known pair dict for every store pair, for the safety
                  look (module docstring, "Missing data").
    missing       Counter of (arm, reason) over the missing arms.
    missing_pairs pairs with at least one missing arm.
    gradings      per store pair, in order, the grading it joins to, or None
                  when it names none or two.
    unique_high   {pair_id: {arm: unique-high count}} for every store pair
                  (module docstring, "Unique high and run identity").
    pair_runs     {pair_id: (host, run_id)} for every store pair.
    cli_versions  {pair_id: reviewer CLI version or None} for every store
                  pair (module docstring, "Unique high and run identity").
    strata        {pair_id: (model_family, effort) or None} for every store
                  pair (module docstring, "Unique high and run identity").
    model_ids, plugin_versions, graders, matchers, reconcilers
                  {pair_id: value or None} for every store pair, and
    manifested    the pair_ids whose one grading has a synced manifest (the
                  same paragraph).
    """

    reviewer: str
    enrolled: int
    analysed: List[Dict[str, Any]]
    all_pairs: List[Dict[str, Any]]
    missing: "Counter[Tuple[str, str]]"
    missing_pairs: int
    gradings: List[Optional[Grading]] = field(default_factory=list)
    unique_high: Dict[str, Dict[str, int]] = field(default_factory=dict)
    pair_runs: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    cli_versions: Dict[str, Optional[str]] = field(default_factory=dict)
    strata: Dict[str, Optional[Tuple[str, str]]] = field(default_factory=dict)
    model_ids: Dict[str, Optional[str]] = field(default_factory=dict)
    plugin_versions: Dict[str, Optional[str]] = field(default_factory=dict)
    graders: Dict[str, Optional[str]] = field(default_factory=dict)
    matchers: Dict[str, Optional[str]] = field(default_factory=dict)
    reconcilers: Dict[str, Optional[str]] = field(default_factory=dict)
    manifested: Set[str] = field(default_factory=set)


def pair_stamp(pair: Dict[str, Any], key: str) -> Optional[str]:
    """The `key` both children's store data carry, else None. A null and a
    missing key read alike."""
    children = pair.get("children")
    if not isinstance(children, dict):
        return None
    seen = set()
    for child in children.values():
        data = child.get("data") if isinstance(child, dict) else None
        value = data.get(key) if isinstance(data, dict) else None
        seen.add(value if isinstance(value, str) and value else None)
    return seen.pop() if len(seen) == 1 else None


def pair_cli_version(pair: Dict[str, Any]) -> Optional[str]:
    """The `cli_version` both children's store data carry, else None."""
    return pair_stamp(pair, "cli_version")


def _spawned(pair: Dict[str, Any], *keys: str) -> Optional[Tuple[str, ...]]:
    """The `keys` values the pair's spawned children recorded and agree on,
    else None (module docstring, "Unique high and run identity"). Unlike
    `pair_stamp`, a child that did not record them all does not decide it."""
    children = pair.get("children")
    if not isinstance(children, dict):
        return None
    seen: Set[Optional[Tuple[str, ...]]] = set()
    for child in children.values():
        data = child.get("data") if isinstance(child, dict) else None
        if not isinstance(data, dict) or not set(keys) <= set(data):
            continue
        values = tuple(data[k] for k in keys)
        known = all(isinstance(v, str) and v for v in values)
        seen.add(values if known else None)
    return seen.pop() if len(seen) == 1 else None


def pair_stratum(pair: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """The (model_family, effort) the pair ran at, or None (`_spawned`)."""
    got = _spawned(pair, "model_family", "effort")
    return (got[0], got[1]) if got else None


def pair_model_id(pair: Dict[str, Any]) -> Optional[str]:
    """The `model_id` the pair ran, or None (`_spawned`)."""
    got = _spawned(pair, "model_id")
    return got[0] if got else None


def _pair_id(pk: PairKey) -> str:
    return "/".join(pk[1:])  # host/run_id/reviewer, as `recover --pair` spells it


def _store_failure(state: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(outcome, reason) for a child whose store disposition is a terminal
    failure, else (None, None)."""
    disposition = state.get("disposition")
    outcome = (
        FAILURE_OUTCOMES.get(disposition) if isinstance(disposition, str) else None
    )
    if outcome is None:
        return None, None
    data = state.get("data")
    reason = data.get("reason") if isinstance(data, dict) else None
    reason = reason.strip() if isinstance(reason, str) else ""
    if disposition == CROSSED_OVER:
        return outcome, CROSSED_OVER + (f": {reason}" if reason else "")
    return outcome, reason or disposition


def _child(
    grades: List[str], outcome: Optional[str], reason: Optional[str], terminal: bool
) -> Dict[str, Any]:
    if outcome is None:
        return {
            "grades": list(grades),
            "outcome": "ok",
            "reason": None,
            "terminal": terminal,
        }
    return {
        "grades": list(grades),
        "outcome": outcome,
        "reason": reason,
        "terminal": terminal,
    }


def _credited(state: RunState, label: str) -> List[str]:
    return [verdict for sources, verdict in state.verdicts if label in sources]


def _unique_high(state: RunState, label: str) -> int:
    """Verdicts `high` credited to `label` alone (no other source)."""
    return sum(1 for sources, verdict in state.verdicts
               if verdict == "high" and sources == [label])  # fmt: skip


def _graded_child(
    manifest: Manifest,
    run: Tuple[str, Optional[str], int],
    st: RunState,
    label: str,
    outcome: Optional[str],
    reason: Optional[str],
    terminal: bool,
) -> Tuple[Dict[str, Any], Optional[str], int]:
    """(child, missing reason, unique-high count) for a graded run credited to
    `label`. A label the grader saw findings for that no verdict names lost its
    grades: missing data."""
    grades = _credited(st, label)
    if not grades and label in manifest.findings.get(run, frozenset()):
        return _child([], outcome, reason, terminal), UNGRADED, 0
    return (
        _child(grades, outcome, reason, terminal),
        None,
        _unique_high(st, label),
    )


def _state_name(state: Optional[RunState]) -> str:
    return "has no record" if state is None else state.status


class _Builder:
    def __init__(
        self, folded: Folded, manifests: Dict[Grading, Manifest], terminal: frozenset
    ):
        self.folded = folded
        self.manifests = manifests
        self.terminal = terminal
        # pair key -> gradings that name it: manifests that enroll it, and
        # no-input runs whose target's pair key it is.
        self.gradings: Dict[PairKey, Set[Grading]] = {}
        for grading, m in manifests.items():
            for pk in m.pair_keys.values():
                self.gradings.setdefault(pk, set()).add(grading)
        self.no_input: Dict[Tuple[Grading, str], RunState] = {}
        for (host, gid, packet, target, _), st in folded.states.items():
            if packet != "swap" or target is None or st.status != NO_INPUT:
                continue
            self.no_input[((host, gid), target)] = st
            named = st.pair_keys.get(target)
            if named is not None:
                self.gradings.setdefault(named, set()).add((host, gid))

    def grading_of(self, pk: Optional[PairKey]) -> Optional[Grading]:
        """The one grading that names `pk`, or None for none or two."""
        gradings = self.gradings.get(pk, set()) if pk is not None else set()
        return next(iter(gradings)) if len(gradings) == 1 else None

    def pair(
        self, pair: Dict[str, Any], reviewer: str
    ) -> Tuple[Dict[str, Any], Dict[str, str], Dict[str, int]]:
        """(best-known pair dict, {arm: missing reason}, {arm: unique-high
        count})."""
        raw_pk = pair.get("pair_key") or {}
        pk = _pair_key(raw_pk)
        children = pair.get("children")
        children = children if isinstance(children, dict) else {}
        diff_state: Dict[str, Any] = children.get("diff") or {}
        repo_state: Dict[str, Any] = children.get("repo") or {}
        if not isinstance(diff_state, dict):
            diff_state = {}
        if not isinstance(repo_state, dict):
            repo_state = {}
        missing: Dict[str, str] = {}
        if pk is None:
            raise RecordsError(f"store pair with a malformed pair_key: {raw_pk!r}")
        grading = self.grading_of(pk)
        gradings = self.gradings.get(pk, set())
        if len(gradings) > 1:
            missing = {"diff": "two gradings", "repo": "two gradings"}
        diff, why, diff_unique = self.diff_child(diff_state, reviewer, grading)
        if why and "diff" not in missing:
            missing["diff"] = why
        repo, why, repo_unique = self.repo_child(repo_state, reviewer, grading)
        if why and "repo" not in missing:
            missing["repo"] = why
        return (
            {
                "pair_id": _pair_id(pk),
                "reviewer": reviewer,
                "diff": diff,
                "repo": repo,
            },
            missing,
            {"diff": diff_unique, "repo": repo_unique},
        )

    def diff_child(
        self, state: Dict[str, Any], reviewer: str, grading: Optional[Grading]
    ) -> Tuple[Dict[str, Any], Optional[str], int]:
        terminal = state.get("disposition") in self.terminal
        outcome, reason = _store_failure(state)
        manifest = self.manifests.get(grading) if grading else None
        label = manifest.labels.get(reviewer) if manifest else None
        if manifest is None or label is None:
            if outcome is not None or not terminal:
                # A known failure with no output (the driver grades only a
                # reviewer whose diff child ran), or not finished yet.
                return _child([], outcome, reason, terminal), None, 0
            return _child([], None, None, terminal), "no synced manifest", 0
        assert grading is not None
        if label in self.folded.diff_no_output.get(grading, set()):
            return (
                _child([], outcome or "no_result", reason or DIFF_NO_OUTPUT, terminal),
                None,
                0,
            )
        base = [(p, t, i) for p, t, i in manifest.runs if p == "base"]
        if len(base) != 1:
            return (
                _child([], outcome, reason, terminal),
                "base run not in the manifest",
                0,
            )
        p, t, i = base[0]
        st = self.folded.states.get((grading[0], grading[1], p, t, i))
        if st is None or st.status != "graded":
            return (
                _child([], outcome, reason, terminal),
                f"base run {_state_name(st)}",
                0,
            )
        return _graded_child(manifest, base[0], st, label, outcome, reason, terminal)

    def repo_child(
        self, state: Dict[str, Any], reviewer: str, grading: Optional[Grading]
    ) -> Tuple[Dict[str, Any], Optional[str], int]:
        terminal = state.get("disposition") in self.terminal
        outcome, reason = _store_failure(state)
        manifest = self.manifests.get(grading) if grading else None
        label = manifest.labels.get(reviewer) if manifest else None
        swaps = (
            [(p, t, i) for p, t, i in manifest.runs if p == "swap" and t == reviewer]
            if manifest
            else []
        )
        if swaps and label is not None:
            assert grading is not None and manifest is not None
            if len(swaps) != 1:
                return _child([], outcome, reason, terminal), "two swap runs", 0
            p, t, i = swaps[0]
            st = self.folded.states.get((grading[0], grading[1], p, t, i))
            if st is None or st.status != "graded":
                return (
                    _child([], outcome, reason, terminal),
                    f"swap run {_state_name(st)}",
                    0,
                )
            return _graded_child(
                manifest, swaps[0], st, label, outcome, reason, terminal
            )
        if grading is not None and (grading, reviewer) in self.no_input:
            return (
                _child([], outcome or "no_result", reason or NO_INPUT, terminal),
                None,
                0,
            )
        if outcome is not None or not terminal:
            return _child([], outcome, reason, terminal), None, 0
        return (
            _child([], None, None, terminal),
            "no swap run" if manifest is not None else "no synced manifest",
            0,
        )


def build(
    pairs_by_reviewer: Dict[str, List[Dict[str, Any]]],
    folded: Folded,
    manifests: Dict[Grading, Manifest],
    terminal: frozenset,
) -> Dict[str, ReviewerRecords]:
    """Each reviewer's records from its store pairs, in the order given."""
    builder = _Builder(folded, manifests, terminal)
    out: Dict[str, ReviewerRecords] = {}
    for reviewer, pairs in pairs_by_reviewer.items():
        analysed: List[Dict[str, Any]] = []
        all_pairs: List[Dict[str, Any]] = []
        missing: "Counter[Tuple[str, str]]" = Counter()
        missing_pairs = 0
        gradings: List[Optional[Grading]] = []
        unique_high: Dict[str, Dict[str, int]] = {}
        pair_runs: Dict[str, Tuple[str, str]] = {}
        cli_versions: Dict[str, Optional[str]] = {}
        strata: Dict[str, Optional[Tuple[str, str]]] = {}
        model_ids: Dict[str, Optional[str]] = {}
        plugin_versions: Dict[str, Optional[str]] = {}
        graders: Dict[str, Optional[str]] = {}
        matchers: Dict[str, Optional[str]] = {}
        reconcilers: Dict[str, Optional[str]] = {}
        manifested: Set[str] = set()
        for pair in pairs:
            record, gaps, unique = builder.pair(pair, reviewer)
            key = _pair_key(pair.get("pair_key"))
            assert key is not None  # builder.pair raised otherwise
            pid = record["pair_id"]
            grading = builder.grading_of(key)
            gradings.append(grading)
            unique_high[pid] = unique
            pair_runs[pid] = (key[1], key[2])
            cli_versions[pid] = pair_cli_version(pair)
            strata[pid] = pair_stratum(pair)
            model_ids[pid] = pair_model_id(pair)
            plugin_versions[pid] = pair_stamp(pair, "plugin_version")
            manifest = manifests.get(grading) if grading else None
            graders[pid] = manifest.grader_model if manifest else None
            matchers[pid] = manifest.matcher_model if manifest else None
            reconcilers[pid] = manifest.reconciler_model if manifest else None
            if manifest:
                manifested.add(pid)
            all_pairs.append(record)
            if gaps:
                missing_pairs += 1
                missing.update(gaps.items())
            else:
                analysed.append(record)
        out[reviewer] = ReviewerRecords(
            reviewer,
            len(pairs),
            analysed,
            all_pairs,
            missing,
            missing_pairs,
            gradings,
            unique_high,
            pair_runs,
            cli_versions,
            strata,
            model_ids,
            plugin_versions,
            graders,
            matchers,
            reconcilers,
            manifested,
        )
    return out


USAGE_FIELDS = (
    "grader_input_tokens",
    "grader_output_tokens",
    "matcher_input_tokens",
    "matcher_output_tokens",
)


def _tokens(value: Any) -> Optional[int]:
    return value if type(value) is int and value >= 0 else None


def grading_usage(
    rows: List[Dict[str, Any]], manifests: Dict[Grading, Manifest], trial_version: str
) -> Dict[Grading, Dict[str, Any]]:
    """Per manifest's grading, {USAGE_FIELDS: total or None, "enrolled": the
    pairs it enrolled} (module docstring, "Grading usage"). costs.py's
    `grading_cost` reads these."""
    attempts: Dict[Grading, Dict[str, Dict[str, Optional[int]]]] = {}
    predates: Set[Grading] = set()
    for row in rows:
        if row.get("trial_version") != trial_version:
            continue
        host, gid = row.get("host"), row.get("grading_id")
        if not (isinstance(host, str) and isinstance(gid, str)):
            continue
        attempt = row.get("usage_attempt")
        if not isinstance(attempt, str) or not attempt:
            predates.add((host, gid))
            continue
        attempts.setdefault((host, gid), {}).setdefault(
            attempt, {k: _tokens(row.get(k)) for k in USAGE_FIELDS}
        )
    out: Dict[Grading, Dict[str, Any]] = {}
    for grading, manifest in manifests.items():
        seen = list(attempts.get(grading, {}).values())
        totals: Dict[str, Any] = {}
        for k in USAGE_FIELDS:
            values = [a[k] for a in seen]
            unknown = not seen or grading in predates or None in values
            totals[k] = None if unknown else sum(v for v in values if v is not None)
        totals["enrolled"] = len(manifest.pair_keys)
        out[grading] = totals
    return out
