"""Repo-access trial: the wait replay, over the readiness stamps a live
co-review run records and the finish times the reservation store keeps.

scripts/co-review-stats.py loads this file by path (its directory has a
hyphen) as `trial_waits`, for its owner-run `--trial repo-access` report.
Nothing inside a co-review run imports it. The design is
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "Outcomes" ("Which
reviewer held up reconciliation?"); the issue is #1851.

## Inputs

- The live run row, from the co-review ledger (findings.jsonl), keyed
  (host, run_id). co-review-record.py stores each awaited input's `ready_at`
  and `ready_disposition` (ran, failed, timed-out) and the run's
  `prereqs_ready_at`, epoch seconds on the coordinator's clock (#1753).
  co-review-ledger-sync.py does not carry these fields, so a synced copy of
  another host's row has none: that run is reported as `no readiness fields`.
- The store pair, as store.py's `list_pairs` folds it. Its children's `data`
  hold the launcher's `ended_at` (epoch seconds, same host).

## Observed

Every input whose `disposition` is not `skipped` is awaited, and needs a
`ready_at` and a `ready_disposition`. Stamps are compared at clock resolution,
whole seconds (floored). Ranked by finish: the last finisher's `gap` is its
finish minus the runner-up's; its `exclusive` wait runs from the later of
`prereqs_ready_at` and the runner-up's finish to its own, floored at 0. Inputs
that tie for last are joint last with gap and exclusive wait 0. Reconciliation
could start at the later of `prereqs_ready_at` and the last finish. A wait is
a timeout wait when a last finisher's `ready_disposition` is `timed-out`.

## Replayed

The target's diff-only finish is moved by its repo-access sibling's lead or
lag on the launcher's clock, `repo.ended_at - diff.ended_at`, and every other
stamp is held fixed. The difference, rather than `repo.ended_at` itself, keeps
the coordinator's own delay between a child ending and its input counting as
ready out of the replay. The target's replayed disposition is the repo
child's: `ran`, `timed-out`, or otherwise `failed`. No live report ever waits
on a repo-access instance, so this is a replay under the trial's concurrent
load, not an observation.

## Not analysed

A pair is analysed only when both the observed and the replayed wait can be
computed, so the two are compared on the same runs. Every other pair is
counted under one reason, checked in this order: `run row not found`, `no
readiness fields`, `incomplete timestamps`, `single input`, `target not an
input`, `repo child not terminal`, `diff finish not recorded`, `repo finish
not recorded`.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA = 1
SKIPPED = "skipped"
TIMED_OUT = "timed-out"
READY_DISPOSITIONS = ("ran", "failed", TIMED_OUT)
# The store's terminal child dispositions (store.py RANK), and how each reads
# as the end of a wait.
REPLAY_DISPOSITIONS = {
    "ran": "ran",
    "timed-out": TIMED_OUT,
    "failed": "failed",
    "abandoned": "failed",
    "crossed-over": "failed",
}

NO_ROW = "run row not found"
NO_READINESS = "no readiness fields"
INCOMPLETE = "incomplete timestamps"
SINGLE = "single input"
NO_TARGET = "target not an input"
REPO_OPEN = "repo child not terminal"
NO_DIFF_END = "diff finish not recorded"
NO_REPO_END = "repo finish not recorded"
REASONS = (
    NO_ROW, NO_READINESS, INCOMPLETE, SINGLE, NO_TARGET, REPO_OPEN,
    NO_DIFF_END, NO_REPO_END,
)  # fmt: skip

RunKey = Tuple[str, str]  # host, run_id


@dataclass(frozen=True)
class Finish:
    """One awaited input's end, on the coordinator's clock."""

    name: str
    at: float
    disposition: str  # ran | failed | timed-out


@dataclass(frozen=True)
class Wait:
    """The ranking of one run's finishes."""

    last: Tuple[str, ...]  # every input that finished last, sorted
    gap: int
    exclusive: int
    reconcile_at: int
    timeout: bool
    timed_out: Tuple[str, ...] = ()  # the last finishers that timed out, sorted


@dataclass(frozen=True)
class PairWait:
    """One enrolled pair's observed and replayed wait; `reason` names why it
    was not analysed, and both waits are None then."""

    pair_id: str
    reason: Optional[str]
    observed: Optional[Wait] = None
    replayed: Optional[Wait] = None
    inputs: Tuple[str, ...] = ()


def _seconds(value: Any) -> Optional[float]:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        return None
    return float(value)


def rank(finishes: List[Finish], prereqs_at: float) -> Wait:
    """The last finisher, its gap and its exclusive wait (module docstring,
    "Observed"). Needs at least two finishes."""
    if len(finishes) < 2:
        raise ValueError("a wait needs at least two inputs")
    floored = sorted(
        ((math.floor(f.at), f) for f in finishes), key=lambda pair: pair[0]
    )
    last_at = floored[-1][0]
    tied = [f for at, f in floored if at == last_at]
    prereqs = math.floor(prereqs_at)
    if len(tied) > 1:
        gap = exclusive = 0
    else:
        runner_up = floored[-2][0]
        gap = last_at - runner_up
        exclusive = max(0, last_at - max(prereqs, runner_up))
    return Wait(
        last=tuple(sorted(f.name for f in tied)),
        gap=gap,
        exclusive=exclusive,
        reconcile_at=max(prereqs, last_at),
        timeout=any(f.disposition == TIMED_OUT for f in tied),
        timed_out=tuple(sorted(f.name for f in tied if f.disposition == TIMED_OUT)),
    )


def run_finishes(row: Dict[str, Any]) -> Tuple[List[Finish], float, Optional[str]]:
    """(finishes, prereqs_ready_at, reason) for one ledger run row; reason is
    None when the run can be ranked."""
    reviewers = row.get("reviewers")
    reviewers = (
        [r for r in reviewers if isinstance(r, dict)]
        if isinstance(reviewers, list)
        else []
    )
    if "prereqs_ready_at" not in row and not any("ready_at" in r for r in reviewers):
        return [], 0.0, NO_READINESS
    prereqs = _seconds(row.get("prereqs_ready_at"))
    finishes: List[Finish] = []
    complete = prereqs is not None
    for r in reviewers:
        if r.get("disposition") == SKIPPED:
            continue
        name, at = r.get("name"), _seconds(r.get("ready_at"))
        disposition = r.get("ready_disposition")
        if not isinstance(name, str) or not name or at is None:
            complete = False
            continue
        if disposition not in READY_DISPOSITIONS:
            complete = False
            continue
        finishes.append(Finish(name, at, disposition))
    if not complete:
        return finishes, prereqs or 0.0, INCOMPLETE
    assert prereqs is not None
    if len(finishes) < 2:
        return finishes, prereqs, SINGLE
    return finishes, prereqs, None


def _ended_at(child: Any) -> Optional[float]:
    data = child.get("data") if isinstance(child, dict) else None
    return _seconds(data.get("ended_at")) if isinstance(data, dict) else None


def replay_finish(
    finish: Finish, pair: Dict[str, Any]
) -> Tuple[Optional[Finish], Optional[str]]:
    """(the target's replayed finish, None) or (None, reason) (module
    docstring, "Replayed")."""
    children = pair.get("children")
    children = children if isinstance(children, dict) else {}
    repo, diff = children.get("repo"), children.get("diff")
    disposition = repo.get("disposition") if isinstance(repo, dict) else None
    if disposition not in REPLAY_DISPOSITIONS:
        return None, REPO_OPEN
    diff_end, repo_end = _ended_at(diff), _ended_at(repo)
    if diff_end is None:
        return None, NO_DIFF_END
    if repo_end is None:
        return None, NO_REPO_END
    at = max(0.0, finish.at + (repo_end - diff_end))
    return Finish(finish.name, at, REPLAY_DISPOSITIONS[disposition]), None


def pair_wait(
    pair: Dict[str, Any], reviewer: str, rows: Dict[RunKey, Dict[str, Any]]
) -> PairWait:
    """One store pair's observed and replayed wait, the target being
    `reviewer`."""
    pk = pair.get("pair_key") or {}
    host, run_id = pk.get("host"), pk.get("run_id")
    pair_id = f"{host}/{run_id}/{reviewer}"
    row = (
        rows.get((host, run_id))
        if isinstance(host, str) and isinstance(run_id, str)
        else None
    )
    if row is None:
        return PairWait(pair_id, NO_ROW)
    finishes, prereqs, reason = run_finishes(row)
    if reason is not None:
        return PairWait(pair_id, reason)
    mine = [f for f in finishes if f.name == reviewer]
    if len(mine) != 1:
        return PairWait(pair_id, NO_TARGET)
    moved, reason = replay_finish(mine[0], pair)
    if moved is None:
        return PairWait(pair_id, reason)
    replayed = [moved if f.name == reviewer else f for f in finishes]
    return PairWait(
        pair_id,
        None,
        rank(finishes, prereqs),
        rank(replayed, prereqs),
        tuple(sorted({f.name for f in finishes})),
    )


@dataclass
class InputWaits:
    """One input's waits on one side, over the runs it was awaited in that
    did not end in a timeout wait."""

    runs: int = 0
    last: int = 0  # last, joint or alone
    unique_last: int = 0
    gaps: List[int] = field(default_factory=list)  # when uniquely last
    exclusive: List[int] = field(default_factory=list)  # 0 unless uniquely last


@dataclass
class Side:
    inputs: Dict[str, InputWaits] = field(default_factory=dict)
    timeouts: "Counter[str]" = field(
        default_factory=Counter
    )  # timed-out last finisher -> runs
    timeout_exclusive: List[int] = field(default_factory=list)


@dataclass
class WaitSummary:
    pairs: int
    analysed: int
    not_analysed: "Counter[str]"
    observed: Side
    replayed: Side
    changed_last: int
    # replayed minus observed reconciliation start, per analysed pair
    reconcile_shift: List[int]


def _side(waits: List[Tuple[Wait, Tuple[str, ...]]]) -> Side:
    side = Side()
    for wait, inputs in waits:
        if wait.timeout:
            side.timeouts.update(wait.timed_out)
            side.timeout_exclusive.append(wait.exclusive)
            continue
        alone = wait.last[0] if len(wait.last) == 1 else None
        for name in inputs:
            iw = side.inputs.setdefault(name, InputWaits())
            iw.runs += 1
            if name in wait.last:
                iw.last += 1
            if name == alone:
                iw.unique_last += 1
                iw.gaps.append(wait.gap)
                iw.exclusive.append(wait.exclusive)
            else:
                iw.exclusive.append(0)
    return side


def summarize(waits: List[PairWait]) -> WaitSummary:
    done = [w for w in waits if w.reason is None and w.observed and w.replayed]
    observed = [(w.observed, w.inputs) for w in done if w.observed]
    replayed = [(w.replayed, w.inputs) for w in done if w.replayed]
    return WaitSummary(
        pairs=len(waits),
        analysed=len(done),
        not_analysed=Counter(w.reason for w in waits if w.reason is not None),
        observed=_side(observed),
        replayed=_side(replayed),
        changed_last=sum(
            1
            for w in done
            if w.observed and w.replayed and w.observed.last != w.replayed.last
        ),
        reconcile_shift=[
            w.replayed.reconcile_at - w.observed.reconcile_at
            for w in done
            if w.observed and w.replayed
        ],
    )


# --- the ledger ----------------------------------------------------------------


@dataclass
class RunRows:
    rows: Dict[RunKey, Dict[str, Any]]
    files: int
    skipped: int


# Run-level stamps only a host's own ledger row carries; the sync drops them.
LOCAL_RUN_FIELDS = ("prereqs_ready_at", "invoked_at", "reconciled_at")


def _has_readiness(row: Dict[str, Any]) -> bool:
    reviewers = row.get("reviewers")
    return any(k in row for k in LOCAL_RUN_FIELDS) or (
        isinstance(reviewers, list)
        and any(isinstance(r, dict) and "ready_at" in r for r in reviewers)
    )


def read_run_rows(paths: List[Path]) -> RunRows:
    """Schema-1 run rows by (host, run_id), from ledger files in the order
    given. A run in several files keeps its first row that carries readiness
    or run timing fields, else its first row: a host's own ledger has them,
    and a synced copy of it does not. An unparseable line is skipped and counted; an
    unreadable file raises OSError."""
    rows: Dict[RunKey, Dict[str, Any]] = {}
    skipped = 0
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                skipped += 1
                continue
            if not isinstance(rec, dict) or rec.get("type") != "run":
                continue
            host, run_id = rec.get("host"), rec.get("run_id")
            if (
                rec.get("schema") != SCHEMA
                or not isinstance(host, str)
                or not isinstance(run_id, str)
            ):
                skipped += 1
                continue
            key = (host, run_id)
            have = rows.get(key)
            if have is None or (not _has_readiness(have) and _has_readiness(rec)):
                rows[key] = rec
    return RunRows(rows, len(paths), skipped)
