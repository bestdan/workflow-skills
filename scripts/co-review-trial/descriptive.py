"""Repo-access trial: grader noise and the overlap of high findings, the
descriptive analyses that sit beside the outcomes.

scripts/co-review-stats.py loads this file by path (its directory has a
hyphen) as `trial_descriptive`, for its owner-run `--trial repo-access`
report. Nothing inside a co-review run imports it. The two analyses,
`grader_noise` and `overlap`, are pure functions over plain dicts; the
readers at the bottom do the file I/O, and `noise_inputs` and
`overlap_inputs` assemble what they read. Nothing here calls a model. The
design is dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "The live
review and blinded grading"; the issue is #1854.

## Where the data is

Both analyses need each finding's file, line and issue. The synced trial
rows and synced ledgers drop them, so both read the grading host's own files
and cover only the gradings run on this host. Another host's gradings are
counted as not covered, by reason; run the report on that host to cover them.

  R           ~/.claude/co-review/trial-repo-access.jsonl, the host's rows
              file: every verdict row of the base and swap runs. Folded with
              records.py's `fold_grades`, so a recovered run is judged by its
              recovery alone. Appendix rows are not read.
  ledger      the finding rows co-review-record.py wrote for the live run,
              keyed (host, run_id), from the first ledger file that holds
              that run's run row (--ledger, default the local ledger first).
              Their `sources` are reviewer names, and a human-only finding
              is not there.
  mapping     ~/.claude/co-review-input/record/<run_id>.mapping.json, the
              label -> identity mapping co-review recorded the live run with
              (skills/co-review/references/recording.md). When it is gone,
              only the enrolled reviewers' labels, from the grading manifest,
              are known.
  run dir     ~/.claude/co-review-trial/runs/<run_id>/grade/: the live
              report `live-findings.json` and the matcher log
              `matcher.jsonl` the grading wrote (co-review-trial.py,
              "The appendix file").

## Grader noise

The base packet repeats the live reconciler's input, so the base run's grade
of a finding can be set beside the live grade of the same finding. The two
harnesses differ: the graders run headless without Bash (the protocol's
grading_packets.harness), so the agreement measures harness difference plus
noise, and the report says so.

A finding is identified by its sources and location: the set of agent names
behind its labels (human labels dropped, as the ledger drops them), the file
with surrounding space and a leading "./" stripped (grade.py's `_norm_file`)
and the line. A base finding is matched to the live finding with the same
identity. Left out of the agreement, and counted:

  omitted path   the base row's `omitted_path`: the grader could not read
                 the file the finding cites, while the live reconciler could.
                 Counted whether or not the finding has a live partner.
  human-only     every label is a human's; the ledger does not hold it.
  unmapped       a label the mapping does not name; on the live side, a
                 source no mapped label names, counted apart.
  ambiguous      an identity held by two findings on either side; the base
                 and live findings under it are counted apart.
  base-only and live-only  findings with no partner: the two reconcilers
                 merged or placed them differently. A base run graded with
                 no verdicts sends every live finding of its grading here.

A grading whose `base_matches_live` is false is left out whole: an enrolled
label's diff.out differed from its live text in more than its ending
(`base_matches_live` in co-review-trial.py), so the base packet was not the
live input. Agreement is the matched pairs with the same verdict over the
matched pairs, with the disagreements counted by (live, base) verdict.

## Overlap of high findings

Per analysed pair, the diff instance's high findings are the base run's
verdicts `high` that name the reviewer's label; the repo instance's are the
swap run's. Two of them are the same issue when #1762's matcher paired them.
The report makes no matcher call: it replays the call the grading recorded.
The appendix's `live:<reviewer>` call matched the repo highs against the
live report plus every base verdict naming the label, so every repo high
and diff high in one file met in it. `overlap` reruns grade.py's `match`
with a backend that returns the recorded output only when the input it is
given equals the recorded input, which checks that the rows are the ones
the matcher saw. A pair whose highs share no file needs no call.

The matched repo-high and diff-high findings are joined into issues (a
connected group). An issue with highs from both instances was found by both;
the rest were found by one. Two highs of one instance are never matched to
each other, so each counts as its own issue. This matching never changes a
grade.

A pair is not compared when an arm has no graded output (a diff label in
`diff_no_output`, a grading with no base run, or a swap run that is not
graded). It is not covered when
the highs share a file and there is no usable record: no recorded call, two
of them, no live report, or a record that does not match the rows.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

HIGH = "high"
# Where co-review-record.py's caller writes the live run's mapping
# (skills/co-review/references/recording.md, "The three input files").
RECORD_DIR = Path.home() / ".claude" / "co-review-input" / "record"

Grading = Tuple[str, str]  # host, grading_id
Identity = Tuple[frozenset, Optional[str], Optional[int]]


def _sibling(module: str, filename: str) -> Any:
    mod = sys.modules.get(module)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            module, Path(__file__).resolve().parent / filename
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def _grade() -> Any:
    return _sibling("co_review_trial_grade", "grade.py")


def _records() -> Any:
    return _sibling("co_review_trial_records", "records.py")


def rows_path() -> Path:
    """R, where grade.py appends."""
    return Path(_grade().rows_path())


def runs_root() -> Path:
    """T/runs, the driver's per-run state (co-review-trial/driver.py)."""
    return Path(_records().STATE_ROOT) / "runs"


def _line(value: Any) -> Optional[int]:
    return value if type(value) is int else None


# --- grader noise -------------------------------------------------------------


@dataclass
class NoiseInput:
    """One grading: its base run's verdict rows (R rows, `sources` labels),
    the live run's ledger finding rows (`sources` names), label -> name (None
    for a human), and whether the base packet repeated the live input."""

    grading: Grading
    base: List[Dict[str, Any]]
    live: List[Dict[str, Any]]
    names: Dict[str, Optional[str]]
    base_matches_live: bool = True


@dataclass
class NoiseSummary:
    gradings: int = 0
    base_differs: int = 0  # gradings left out whole
    compared: int = 0
    agree: int = 0
    omitted: int = 0
    human_only: int = 0
    unmapped: int = 0
    ambiguous: int = 0
    base_only: int = 0
    live_only: int = 0
    # Live findings left out: a source no mapped label names, or an identity
    # held by two findings on either side.
    live_unmapped: int = 0
    live_ambiguous: int = 0
    # (live verdict, base verdict) -> count, over the compared pairs that differ
    disagreements: "Counter[Tuple[str, str]]" = field(default_factory=Counter)

    @property
    def agreement(self) -> Optional[Fraction]:
        return Fraction(self.agree, self.compared) if self.compared else None


def _identity(names: Sequence[str], row: Dict[str, Any]) -> Identity:
    return (
        frozenset(names),
        _grade()._norm_file(row.get("file")),
        _line(row.get("line")),
    )


def grader_noise(inputs: Sequence[NoiseInput]) -> NoiseSummary:
    """Live-versus-base agreement over the gradings given (module docstring,
    "Grader noise")."""
    out = NoiseSummary()
    for g in inputs:
        out.gradings += 1
        if not g.base_matches_live:
            out.base_differs += 1
            continue
        base: Dict[Identity, List[Dict[str, Any]]] = {}
        for row in g.base:
            labels = row.get("sources") or []
            if any(lbl not in g.names for lbl in labels):
                out.unmapped += 1
                continue
            agents = [g.names[lbl] for lbl in labels if g.names[lbl] is not None]
            if not agents:
                out.human_only += 1
                continue
            base.setdefault(
                _identity([a for a in agents if a is not None], row), []
            ).append(row)
        known = {n for n in g.names.values() if n is not None}
        live: Dict[Identity, List[Dict[str, Any]]] = {}
        for row in g.live:
            names = [s for s in row.get("sources") or [] if isinstance(s, str)]
            if any(n not in known for n in names):
                # No base row can carry this identity: its partner, if any,
                # was left out above as unmapped.
                out.live_unmapped += 1
                continue
            live.setdefault(_identity(names, row), []).append(row)
        for key, rows in base.items():
            partners = live.get(key, [])
            # The flag is a function of the file, so a group is all flagged
            # or none; its key stays in `base`, so a partner is not live-only.
            if any(r.get("omitted_path") is True for r in rows):
                out.omitted += len(rows)
                continue
            if len(rows) > 1 or len(partners) > 1:
                out.ambiguous += len(rows)
                out.live_ambiguous += len(partners)
                continue
            if not partners:
                out.base_only += 1
                continue
            row, partner = rows[0], partners[0]
            out.compared += 1
            if row.get("verdict") == partner.get("verdict"):
                out.agree += 1
            else:
                out.disagreements[
                    (str(partner.get("verdict")), str(row.get("verdict")))
                ] += 1
        for key, partners in live.items():
            if key not in base:
                out.live_only += len(partners)
    return out


# --- overlap of high findings -------------------------------------------------


@dataclass
class OverlapInput:
    """One analysed pair: the repo instance's high verdict rows (the swap
    run's `high` rows naming the label), every base verdict row naming the
    label (the diff instance, any verdict, in row order), the live report,
    and the matcher calls the grading recorded for this reviewer."""

    pair_id: str
    repo_highs: List[Dict[str, Any]]
    sibling: List[Dict[str, Any]]
    live: Optional[List[Dict[str, Any]]]
    calls: List[Dict[str, Any]]


@dataclass
class PairOverlap:
    both: int
    diff_only: int
    repo_only: int


@dataclass
class OverlapSummary:
    pairs: int = 0
    compared: int = 0
    both: int = 0
    diff_only: int = 0
    repo_only: int = 0
    diff_highs: int = 0
    repo_highs: int = 0
    not_compared: "Counter[str]" = field(default_factory=Counter)
    not_covered: "Counter[str]" = field(default_factory=Counter)
    per_pair: Dict[str, PairOverlap] = field(default_factory=dict)


class _Mismatch(Exception):
    pass


def _replayed_pairs(item: OverlapInput) -> Tuple[Optional[List[Tuple[int, int]]], str]:
    """(pairs of (repo-high index, sibling index), "") from the recorded
    call, or (None, why it cannot be read)."""
    grade = _grade()
    usable = [c for c in item.calls
              if isinstance(c.get("output"), str) and "error" not in c]  # fmt: skip
    if not usable:
        return None, "no recorded matcher call"
    if len(usable) > 1:
        return None, "two recorded matcher calls"
    if item.live is None:
        return None, "no live report"
    call = usable[0]
    b = list(item.live) + list(item.sibling)
    mismatch: List[bool] = []

    def backend(input_obj: Dict[str, Any], _timeout: float) -> str:
        if input_obj != call.get("input"):
            mismatch.append(True)
            raise _Mismatch("the rows are not the recorded input")
        return str(call["output"])

    def record(*_args: Any) -> None:
        return None

    try:
        pairs, _ = grade.match(item.repo_highs, b, backend, record, math.inf,
                               lambda: 0.0, "replay")  # fmt: skip
    except grade.AppendixSkip:
        if mismatch:
            return None, "matcher record does not match the rows"
        return None, "matcher record unreadable"
    n = len(item.live)
    return [(a, j - n) for a, j in pairs if j >= n], ""


def pair_overlap(item: OverlapInput) -> Tuple[Optional[PairOverlap], str]:
    """(the pair's issue counts, "") or (None, why it is not covered)."""
    norm = _grade()._norm_file
    diff_idx = [j for j, v in enumerate(item.sibling) if v.get("verdict") == HIGH]
    repo_files = {norm(v.get("file")) for v in item.repo_highs} - {None}
    diff_files = {norm(item.sibling[j].get("file")) for j in diff_idx} - {None}
    edges: List[Tuple[int, int]] = []
    if repo_files & diff_files:
        replayed, why = _replayed_pairs(item)
        if replayed is None:
            return None, why
        edges = [(a, j) for a, j in replayed if j in diff_idx]
    nodes = [("r", i) for i in range(len(item.repo_highs))] + [
        ("d", j) for j in diff_idx
    ]
    parent = {n: n for n in nodes}

    def find(n: Tuple[str, int]) -> Tuple[str, int]:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for a, j in edges:
        ra, rb = find(("r", a)), find(("d", j))
        if ra != rb:
            parent[rb] = ra
    sides: Dict[Tuple[str, int], Set[str]] = {}
    for n in nodes:
        sides.setdefault(find(n), set()).add(n[0])
    both = sum(1 for s in sides.values() if s == {"r", "d"})
    return (
        PairOverlap(
            both=both,
            diff_only=sum(1 for s in sides.values() if s == {"d"}),
            repo_only=sum(1 for s in sides.values() if s == {"r"}),
        ),
        "",
    )


def overlap(
    inputs: Sequence[OverlapInput],
    not_compared: "Optional[Counter[str]]" = None,
    not_covered: "Optional[Counter[str]]" = None,
) -> OverlapSummary:
    """Issue counts over the pairs given (module docstring, "Overlap of high
    findings"). `not_compared` and `not_covered` carry the pairs the caller
    left out, by reason; they count in `pairs`."""
    out = OverlapSummary(
        not_compared=Counter(not_compared or {}),
        not_covered=Counter(not_covered or {}),
    )
    out.pairs = (
        len(inputs) + sum(out.not_compared.values()) + sum(out.not_covered.values())
    )
    for item in inputs:
        got, why = pair_overlap(item)
        if got is None:
            out.not_covered[why] += 1
            continue
        out.compared += 1
        out.per_pair[item.pair_id] = got
        out.both += got.both
        out.diff_only += got.diff_only
        out.repo_only += got.repo_only
        out.diff_highs += sum(1 for v in item.sibling if v.get("verdict") == HIGH)
        out.repo_highs += len(item.repo_highs)
    return out


# --- assembling the inputs ------------------------------------------------------


@dataclass
class Local:
    """What this host's files hold, read by the readers below."""

    folded: Any  # records.py's Folded over R
    base_matches_live: Dict[Grading, bool]
    ledger: Dict[Tuple[str, str], List[Dict[str, Any]]]  # (host, run_id) -> findings
    mappings: Dict[str, Dict[str, Optional[str]]]  # run_id -> label -> name
    live_reports: Dict[str, Optional[List[Dict[str, Any]]]]  # run_id -> live report
    calls: Dict[str, List[Dict[str, Any]]]  # run_id -> matcher log entries


def _runs_by_grading(rec: Any) -> Dict[Grading, Tuple[str, str]]:
    out: Dict[Grading, Tuple[str, str]] = {}
    for p, g in zip(rec.all_pairs, rec.gradings):
        if g is not None:
            out.setdefault(g, rec.pair_runs[p["pair_id"]])
    return out


def _run(
    manifest: Any, packet: str, target: Optional[str]
) -> Optional[Tuple[str, Optional[str], int]]:
    runs = [r for r in manifest.runs if r[0] == packet and r[1] == target]
    return runs[0] if len(runs) == 1 else None


def _graded(
    local: Local, g: Grading, run: Optional[Tuple[str, Optional[str], int]]
) -> Optional[Any]:
    if run is None:
        return None
    st = local.folded.states.get((g[0], g[1], run[0], run[1], run[2]))
    return st if st is not None and st.status == "graded" else None


def noise_inputs(
    rec: Any, manifests: Dict[Grading, Any], local: Local
) -> Tuple[List[NoiseInput], "Counter[str]"]:
    """(one NoiseInput per grading of the reviewer's enrolled pairs that this
    host covers, the gradings not covered by reason)."""
    inputs: List[NoiseInput] = []
    missed: "Counter[str]" = Counter()
    for g, (host, run_id) in _runs_by_grading(rec).items():
        m = manifests.get(g)
        base = _run(m, "base", None) if m is not None else None
        if m is not None and base is None:
            missed["no base run: every diff child failed"] += 1
            continue
        key = (g[0], g[1], *base) if base else None
        st = local.folded.states.get(key) if key else None
        if m is None or st is None:
            missed["not in this host's rows file"] += 1
            continue
        if st.status != "graded":
            missed[f"base run {st.status}"] += 1
            continue
        live = local.ledger.get((host, run_id))
        if live is None:
            missed["live run not in the ledger"] += 1
            continue
        if any("file" not in row for row in live):
            missed["ledger rows carry no location (a synced copy)"] += 1
            continue
        names = local.mappings.get(run_id)
        if names is None:
            names = {label: reviewer for reviewer, label in m.labels.items()}
        rows = [r for r in st.rows if r.get("verdict") is not None]
        inputs.append(
            NoiseInput(g, rows, live, names, local.base_matches_live.get(g, True))
        )
    return inputs, missed


def _names(row: Dict[str, Any], label: str) -> bool:
    return label in (row.get("sources") or [])


def overlap_inputs(
    rec: Any, manifests: Dict[Grading, Any], local: Local
) -> Tuple[List[OverlapInput], "Counter[str]", "Counter[str]"]:
    """(one OverlapInput per analysed pair this host covers, the analysed
    pairs not compared by reason, those this host does not cover by
    reason)."""
    grading_of = {p["pair_id"]: g for p, g in zip(rec.all_pairs, rec.gradings)}
    inputs: List[OverlapInput] = []
    left: "Counter[str]" = Counter()
    missed: "Counter[str]" = Counter()
    for p in rec.analysed:
        pid = p["pair_id"]
        g = grading_of.get(pid)
        m = manifests.get(g) if g is not None else None
        label = m.labels.get(rec.reviewer) if m is not None else None
        if g is None or m is None or label is None:
            # An analysed pair always has one grading, unless the store
            # failed both children before any ran.
            left["an arm has no graded output"] += 1
            continue
        base_run = _run(m, "base", None)
        if base_run is None:
            left["an arm has no graded output"] += 1
            continue
        if (g[0], g[1], *base_run) not in local.folded.states:
            missed["not in this host's rows file"] += 1
            continue
        base = _graded(local, g, base_run)
        swap = _graded(local, g, _run(m, "swap", rec.reviewer))
        if (
            base is None
            or swap is None
            or label in local.folded.diff_no_output.get(g, set())
        ):
            left["an arm has no graded output"] += 1
            continue
        run_id = rec.pair_runs[pid][1]
        inputs.append(
            OverlapInput(
                pid,
                [
                    r
                    for r in swap.rows
                    if r.get("verdict") == HIGH and _names(r, label)
                ],  # fmt: skip
                [r for r in base.rows if _names(r, label)],
                local.live_reports.get(run_id),
                [
                    c
                    for c in local.calls.get(run_id, [])
                    if c.get("grading_id") == g[1]
                    and c.get("purpose") == f"live:{rec.reviewer}"
                ],  # fmt: skip
            )
        )
    return inputs, left, missed


# --- reading this host's files --------------------------------------------------


def _jsonl(path: Path) -> Tuple[List[Dict[str, Any]], int]:
    """The JSON objects in a JSONL file and the count of other lines. An
    absent file is no lines; an unreadable one raises OSError."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], 0
    out: List[Dict[str, Any]] = []
    skipped = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if isinstance(obj, dict):
            out.append(obj)
        else:
            skipped += 1
    return out, skipped


def _run_ref(row: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(host, run_id) of the live run a row names, None when either is not a
    non-empty string, so a malformed row is skipped rather than hashed."""
    host, run_id = row.get("host"), row.get("run_id")
    if isinstance(host, str) and host and isinstance(run_id, str) and run_id:
        return (host, run_id)
    return None


def read_local(
    rows_path: Path,
    ledgers: List[Path],
    record_dir: Path,
    runs_root: Path,
    trial_version: str,
) -> Tuple[Local, int]:
    """(this host's files, lines skipped in R). An unreadable file raises
    OSError or UnicodeDecodeError."""
    rows, skipped = _jsonl(rows_path)
    rows = [r for r in rows if r.get("appendix") is not True]
    folded = _records().fold_grades(rows, trial_version)
    flags: Dict[Grading, bool] = {}
    run_ids: Set[str] = set()
    keys: Set[Tuple[str, str]] = set()
    for r in rows:
        if r.get("trial_version") != trial_version:
            continue
        host, gid, run_id = r.get("host"), r.get("grading_id"), r.get("run_id")
        if isinstance(host, str) and isinstance(gid, str):
            if r.get("base_matches_live") is False:
                flags[(host, gid)] = False
            else:
                flags.setdefault((host, gid), True)
        if isinstance(run_id, str) and run_id:
            run_ids.add(run_id)
        ref = _run_ref(r)
        if ref is not None:
            keys.add(ref)
    ledger = read_ledger_findings(ledgers, keys)
    mappings: Dict[str, Dict[str, Optional[str]]] = {}
    reports: Dict[str, Optional[List[Dict[str, Any]]]] = {}
    calls: Dict[str, List[Dict[str, Any]]] = {}
    for run_id in sorted(run_ids):
        if "/" in run_id or run_id.startswith("."):
            continue
        mapping = read_mapping(record_dir / f"{run_id}.mapping.json")
        if mapping is not None:
            mappings[run_id] = mapping
        grade_dir = runs_root / run_id / "grade"
        reports[run_id] = read_live_report(grade_dir)
        calls[run_id] = _jsonl(grade_dir / _grade().MATCHER_LOG)[0]
    return (
        Local(folded, flags, ledger, mappings, reports, calls),
        skipped + folded.skipped,
    )


def read_ledger_findings(
    paths: List[Path], keys: Set[Tuple[str, str]]
) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """The finding rows of each run in `keys`, from the first file that holds
    the run's run row."""
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for path in paths:
        rows, _ = _jsonl(path)
        here: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for r in rows:
            key = _run_ref(r)
            if key is None or key not in keys or key in out:
                continue
            if r.get("type") == "run":
                here.setdefault(key, [])
            elif r.get("type") == "finding":
                here.setdefault(key, []).append(r)
        has_run = {_run_ref(r) for r in rows if r.get("type") == "run"}
        for key, found in here.items():
            if key in has_run:
                out[key] = found
    return out


def read_mapping(path: Path) -> Optional[Dict[str, Optional[str]]]:
    """label -> agent name, None for a human; None when the file is absent
    or not a mapping. Any other read failure raises OSError, as the other
    readers here do."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    out: Dict[str, Optional[str]] = {}
    for label, ident in data.items():
        if not isinstance(ident, dict):
            return None
        if ident.get("kind") == "human":
            out[label] = None
        elif isinstance(ident.get("name"), str) and ident["name"]:
            out[label] = ident["name"]
        else:
            return None
    return out


def read_live_report(grade_dir: Path) -> Optional[List[Dict[str, Any]]]:
    """grade_dir's live report as grade.py reads it, None when absent or
    invalid."""
    grade = _grade()
    try:
        return list(grade.read_live_findings(grade_dir))
    except grade.AppendixSkip:
        return None
