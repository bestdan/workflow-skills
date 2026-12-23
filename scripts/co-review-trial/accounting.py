"""Trial accounting: audit what a grading left undone, recover missing grades,
and purge captures once their grades are in or their recovery window closes.

co-review-trial.py loads this file by path (its directory has a hyphen) for
its owner-run `audit`, `recover` and `purge` subcommands, and for the
opportunistic purge `gate` and `launch` run. That module's docstring holds
the record layout (rows, T/gradings/, captures) and the commands' output
lines; the design is dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md,
"Outcomes".

Only owner-run commands read the rows file. Nothing here is imported by, or
runs inside, a co-review run's reviewers or graders.

## Run state

A grading run is keyed (grading_id, packet, target, dispatch_index). Its
state is the status of the LAST row with that key, in file order; a graded
run's verdicts are the graded rows after the last non-graded one, so a
recovered run is judged by its recovery alone. A line that is not a JSON
object with those fields is skipped and counted, never fatal: the file is
append-only and a crash can tear its last line. A dispatched run (one in a
grading's manifest) with no row at all is `missing`: the grader died before
its one append.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

STATUSES = ("graded", "missing", "invalid", "no-input")
ARMS = ("diff", "repo")
COUNT_FIELDS = ("non_terminal", "aborted", "missing", "lost", "ungraded", "no_input")
DAY_S = 86400.0

RunKey = Tuple[str, str, Optional[str], Optional[int]]
# One run's status and the grader models its rows recorded (None: unknown).
Observed = Tuple[RunKey, str, Optional[Tuple[str, ...]]]


def _grade() -> Any:
    mod = sys.modules.get("co_review_trial_grade")
    if mod is None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "co_review_trial_grade", Path(__file__).resolve().parent / "grade.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def _snapshot() -> Any:
    return _grade()._snapshot()


def _analysis() -> Any:
    mod = sys.modules.get("co_review_trial_analysis")
    if mod is None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "co_review_trial_analysis", Path(__file__).resolve().parent / "analysis.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def window_days(proto: Dict[str, Any]) -> int:
    """The capture recovery window: the protocol's
    snapshot_policy.capture_recovery_window_days, else the snapshot's
    RETENTION_DAYS (the `expires_at` every capture carries)."""
    days = (proto.get("snapshot_policy") or {}).get("capture_recovery_window_days")
    if type(days) is int and days > 0:
        return days
    return int(_snapshot().RETENTION_DAYS)


# --- rows --------------------------------------------------------------------


def read_rows(path: Path) -> Tuple[List[Dict[str, Any]], int]:
    """(rows that are JSON objects, count of lines that are not). An absent
    file is no rows; an unreadable one raises OSError."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return [], 0
    rows: List[Dict[str, Any]] = []
    skipped = 0
    for line in data.split(b"\n"):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            skipped += 1
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            skipped += 1
    return rows, skipped


def _row_key(row: Dict[str, Any]) -> Optional[RunKey]:
    gid, packet = row.get("grading_id"), row.get("packet")
    target, index = row.get("target"), row.get("dispatch_index")
    if (
        not isinstance(gid, str)
        or packet not in ("base", "swap")
        or not (target is None or isinstance(target, str))
        or not (index is None or type(index) is int)
        or row.get("status") not in STATUSES
    ):
        return None
    return (gid, packet, target, index)


@dataclass
class RunState:
    status: str
    reason: Optional[str]
    reviewers: List[str]  # the grading's enrolled reviewers, from pair_keys
    pair_keys: Dict[str, Any]
    verdict_sources: List[List[str]] = field(default_factory=list)
    recovered: bool = False


@dataclass
class Folded:
    states: Dict[RunKey, RunState]
    skipped: int
    # Every row's Observed once, in file order, superseded rows included.
    observed: List[Observed] = field(default_factory=list)


def _row_models(row: Dict[str, Any]) -> Optional[Tuple[str, ...]]:
    models = row.get("grader_models")
    if not isinstance(models, list) or not models:
        return None
    if not all(isinstance(m, str) for m in models):
        return None
    return tuple(models)


def fold_rows(rows: List[Dict[str, Any]], trial_version: str, skipped: int) -> Folded:
    """Latest state per run key, for this trial's rows. Rows from another
    trial are ignored; a row missing a key field is skipped and counted."""
    states: Dict[RunKey, RunState] = {}
    observed: Dict[Observed, None] = {}
    for row in rows:
        if row.get("trial_version") != trial_version:
            continue
        # Appendix rows (grade.py's _appendix_rows) are rows, not runs: they
        # carry no packet or status, and are not torn lines either.
        if row.get("appendix") is True:
            continue
        key = _row_key(row)
        if key is None:
            skipped += 1
            continue
        status = row["status"]
        observed[(key, status, _row_models(row))] = None
        raw = row.get("pair_keys")
        pks: Dict[str, Any] = raw if isinstance(raw, dict) else {}
        prev = states.get(key)
        sources: List[List[str]] = []
        if status == "graded" and prev is not None and prev.status == "graded":
            sources = prev.verdict_sources
        st = RunState(
            status=status,
            reason=row.get("reason") if isinstance(row.get("reason"), str) else None,
            reviewers=sorted(pks),
            pair_keys=pks,
            verdict_sources=sources,
            recovered=row.get("recovered") is True,
        )
        if status == "graded" and row.get("verdict") is not None:
            srcs = row.get("sources")
            if isinstance(srcs, list):
                st.verdict_sources.append([s for s in srcs if isinstance(s, str)])
        states[key] = st
    return Folded(states, skipped, list(observed))


def run_key(gid: str, run: Dict[str, Any]) -> RunKey:
    return (gid, run["packet"], run["target"], run["dispatch_index"])


def run_status(
    gid: str, run: Dict[str, Any], folded: Folded
) -> Tuple[str, Optional[str]]:
    st = folded.states.get(run_key(gid, run))
    if st is None:
        return "missing", "no row"
    return st.status, st.reason


def complete(gid: str, manifest: Dict[str, Any], folded: Folded) -> bool:
    """Every dispatched run's latest status is graded (no-input runs are not
    dispatched, so they never block)."""
    return all(run_status(gid, r, folded)[0] == "graded" for r in manifest["runs"])


def arms_of(
    packet: str, target: Optional[str], reviewers: List[str]
) -> List[Tuple[str, str]]:
    """(reviewer, arm) pairs a grading run's outcome counts against: the base
    packet is every enrolled reviewer's diff arm; a swap is its target's repo
    arm."""
    if packet == "base":
        return [(r, "diff") for r in reviewers]
    return [(target, "repo")] if target else []


def capture_exists(store: Path, capture: str) -> bool:
    """False only when the store answers that `capture` is not a capture.
    A read error raises OSError: "gone" is what deletes packets, so it must
    never stand in for "could not look"."""
    snapshot = _snapshot()
    try:
        return snapshot.find_capture(store, capture) is not None
    except snapshot.UsageError:  # not a capture id, so never a capture
        return False


def lost_reason(
    gid: str, manifest: Dict[str, Any], index: int, gradings: Path, store: Path
) -> Optional[str]:
    """None when the run can be recovered: its packet is on disk with the
    manifest's digest and its capture is still in the store."""
    g = _grade()
    by_index = {r["dispatch_index"]: r for r in manifest["runs"]}
    if index not in by_index:
        return "not in the grading record"
    try:
        data = g.packet_path(gradings, gid, index).read_bytes()
    except OSError:
        return "packet gone"
    if g.sha256_hex(data) != by_index[index]["sha256"]:
        return "packet digest mismatch"
    if not capture_exists(store, manifest["capture"]):
        return "capture gone"
    return None


# --- audit -------------------------------------------------------------------


def _parse_iso(text: Any) -> Optional[float]:
    try:
        moment = datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc).timestamp()


def _zero() -> Dict[str, int]:
    return {k: 0 for k in COUNT_FIELDS}


def grader_flags(
    folded: Folded, manifests: Dict[str, Dict[str, Any]], current: Optional[str]
) -> Dict[str, Any]:
    """The runs with a row that names models but not the one its grading's
    manifest records, and the graded ones whose rows do not say which model
    graded them. Another model beside the planned one is no mismatch: the CLI
    reports every model it called, its own background work included. A run that
    did not grade and names no model has no grade to doubt. A grading with no
    recorded model (its manifest predates the field, or is gone) is held to
    `current`, the protocol's grader now."""
    mismatch: List[Dict[str, Any]] = []
    unrecorded: List[Dict[str, Any]] = []
    for (gid, packet, target, index), status, models in folded.observed:
        line: Dict[str, Any] = {
            "grading_id": gid,
            "packet": packet,
            "target": target,
            "dispatch_index": index,
            "status": status,
        }
        if models is None:
            if status == "graded":
                unrecorded.append(line)
            continue
        planned = manifests.get(gid, {}).get("grader_model", current)
        if planned not in models:
            mismatch.append(dict(line, planned=planned, actual=list(models)))
    return {"grader_mismatch": mismatch, "grader_unrecorded": unrecorded}


def audit(
    proto: Dict[str, Any],
    pairs_by_reviewer: Dict[str, List[Dict[str, Any]]],
    folded: Folded,
    manifests: Dict[str, Dict[str, Any]],
    bad_manifests: List[str],
    gradings: Path,
    store: Path,
    now: float,
    terminal: Any,
) -> Tuple[Dict[str, Any], int]:
    """The audit line and its exit code (0 clean, 1 anything outstanding)."""
    counts: Dict[str, Dict[str, Dict[str, int]]] = {
        r: {a: _zero() for a in ARMS} for r in proto["reviewers"]
    }

    def count(reviewer: Optional[str], arm: Optional[str], what: str) -> None:
        if reviewer is None or arm not in ARMS:
            return
        counts.setdefault(reviewer, {a: _zero() for a in ARMS})[arm][what] += 1

    children: List[Dict[str, Any]] = []
    aborted: List[Dict[str, Any]] = []
    for reviewer, pairs in pairs_by_reviewer.items():
        for pair in pairs:
            for child, state in sorted((pair.get("children") or {}).items()):
                disposition = (state or {}).get("disposition")
                data = (state or {}).get("data") or {}
                if disposition == "abandoned" and data.get("aborted_stage"):
                    # Reserved, then refused before launch: its slot is spent
                    # and it has no result, so it is listed, not outstanding.
                    aborted.append(
                        {
                            "pair_key": pair.get("pair_key"),
                            "child": child,
                            "stage": data.get("aborted_stage"),
                            "reason": data.get("reason"),
                        }
                    )
                    count(reviewer, child, "aborted")
                    continue
                if disposition in terminal:
                    continue
                deadline = (state or {}).get("deadline")
                due = _parse_iso(deadline)
                children.append(
                    {
                        "pair_key": pair.get("pair_key"),
                        "child": child,
                        "disposition": disposition,
                        "deadline": deadline,
                        "past_deadline": None if due is None else now >= due,
                    }
                )
                count(reviewer, child, "non_terminal")

    runs: List[Dict[str, Any]] = []
    ungraded: List[Dict[str, Any]] = []
    unattributed = 0
    seen: Set[RunKey] = set()
    for gid, m in sorted(manifests.items()):
        if m.get("trial_version") != proto["trial_version"]:
            continue
        label_owner = {e["label"]: e["reviewer"] for e in m["enrolled"]}
        for r in m["runs"]:
            key = run_key(gid, r)
            seen.add(key)
            # A failed diff child's label is in its own swap alone (grade.py).
            reviewers = [
                e["reviewer"] for e in m["enrolled"] if e["label"] in r["labels"]
            ]
            status, reason = run_status(gid, r, folded)
            line = {
                "grading_id": gid,
                "packet": r["packet"],
                "target": r["target"],
                "dispatch_index": r["dispatch_index"],
                "status": status,
            }
            if status in ("missing", "invalid"):
                why = lost_reason(gid, m, r["dispatch_index"], gradings, store)
                if reason:
                    line["reason"] = reason
                line["recoverable"] = why is None
                if why is not None:
                    line["lost"] = why
                runs.append(line)
                for rev, arm in arms_of(r["packet"], r["target"], reviewers):
                    count(rev, arm, "missing" if why is None else "lost")
            elif status == "graded":
                named = folded.states[key].verdict_sources
                for label in r["labels_with_findings"]:
                    if any(label in srcs for srcs in named):
                        continue
                    arm = r["contexts"].get(label)
                    owner = r["target"] if arm == "repo" else label_owner.get(label)
                    entry = {k: v for k, v in line.items() if k != "status"}
                    ungraded.append(dict(entry, label=label, reviewer=owner, arm=arm))
                    if owner is None or arm is None:
                        unattributed += 1
                    count(owner, arm, "ungraded")

    # Rows a manifest does not account for: no-input runs (operational, not
    # grading loss), and missing or invalid runs with no grading record.
    no_input: List[Dict[str, Any]] = []
    for key, st in sorted(folded.states.items(), key=lambda kv: str(kv[0])):
        gid, packet, target, index = key
        if st.status == "no-input":
            no_input.append({"grading_id": gid, "target": target, "reason": st.reason})
            for rev, arm in arms_of(packet, target, st.reviewers):
                count(rev, arm, "no_input")
            continue
        if key in seen or st.status not in ("missing", "invalid"):
            continue
        why = "not in the grading record" if gid in manifests else "no grading record"
        line = {
            "grading_id": gid,
            "packet": packet,
            "target": target,
            "dispatch_index": index,
            "status": st.status,
            "recoverable": False,
            "lost": why,
        }
        if st.reason:
            line["reason"] = st.reason
        runs.append(line)
        for rev, arm in arms_of(packet, target, st.reviewers):
            count(rev, arm, "lost")

    flags = grader_flags(folded, manifests, (proto.get("models") or {}).get("grader"))
    clean = not (
        children or runs or ungraded or bad_manifests or flags["grader_mismatch"]
    )
    out = {
        "trial_version": proto["trial_version"],
        "clean": clean,
        "non_terminal": children,
        "aborted": aborted,
        "runs": runs,
        "ungraded": ungraded,
        "no_input": no_input,
        "counts": counts,
        "unattributed_ungraded": unattributed,
        "bad_gradings": bad_manifests,
        "skipped_lines": folded.skipped,
        **flags,
    }
    return out, 0 if clean else 1


# --- the amendment log -------------------------------------------------------
# co-review-trial.py reads and checks the log; its docstring has the format.

KeyPath = Tuple[str, ...]


def leaves(obj: Dict[str, Any], prefix: KeyPath = ()) -> Iterator[KeyPath]:
    """The key path of each leaf: any value but a non-empty object."""
    for key, value in obj.items():
        if isinstance(value, dict) and value:
            yield from leaves(value, prefix + (key,))
        else:
            yield prefix + (key,)


def rule_prefixes(fields: Dict[str, Any]) -> List[KeyPath]:
    """`amendment_rule.fields` as key paths."""
    return [tuple(name.split(".")) for name in fields]


def covered(leaf: KeyPath, prefixes: List[KeyPath]) -> bool:
    """True when a prefix covers `leaf`, matched by whole keys."""
    return any(leaf[: len(p)] == p for p in prefixes)


def canonical(value: Any) -> str:
    """`value` as comparable JSON text: in Python alone, 1 == 1.0 == True."""
    return json.dumps(value, sort_keys=True)


def changed_leaves(old: Dict[str, Any], new: Dict[str, Any]) -> List[KeyPath]:
    """The sorted leaves that were added, removed or given another value."""

    def values(obj: Dict[str, Any]) -> Dict[KeyPath, str]:
        out = {}
        for leaf in leaves(obj):
            value: Any = obj
            for key in leaf:
                value = value[key]
            out[leaf] = canonical(value)
        return out

    a, b = values(old), values(new)
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def safety_look_time(pairs: List[Dict[str, Any]], terminal: Any) -> Optional[float]:
    """When the last child of the safety look's pairs ended. None while there
    are too few pairs or a child of theirs is not terminal. A terminal child
    with no `ended_at` never ran, so it is passed over; None if none has one."""
    size = _analysis().SAFETY_LOOK_PAIRS
    if len(pairs) < size:
        return None
    ends: List[float] = []
    for pair in pairs[:size]:
        for arm in ARMS:
            state = (pair.get("children") or {}).get(arm) or {}
            ended = (state.get("data") or {}).get("ended_at")
            if state.get("disposition") not in terminal:
                return None
            if isinstance(ended, (int, float)) and not isinstance(ended, bool):
                ends.append(ended)
    return max(ends, default=None)


def amendment_checks(
    proto: Dict[str, Any],
    log_entries: List[Dict[str, Any]],
    pairs_by_reviewer: Dict[str, List[Dict[str, Any]]],
    terminal: Any,
) -> Dict[str, Any]:
    """The amendment log's part of the audit line. `amendments` is null for a
    single-file protocol, which has no log. `unanticipated` shows only that no
    amendment_rule.fields prefix covers a changed leaf; a covered one may
    still break the rule's other tests."""
    if "pinned_files_core" not in proto:
        return {"amendments": None}
    prefixes = rule_prefixes(proto["amendment_rule"]["fields"])
    looks = {
        reviewer: safety_look_time(pairs, terminal)
        for reviewer, pairs in pairs_by_reviewer.items()
    }
    amendments: List[Dict[str, Any]] = []
    unanticipated: List[Dict[str, Any]] = []
    after: List[Dict[str, Any]] = []
    previous: Optional[Dict[str, Any]] = None
    for entry in log_entries:
        line = {k: entry[k] for k in ("seq", "date", "reason")}
        changed = [] if previous is None else changed_leaves(previous, entry["ops"])
        previous = entry["ops"]
        amendments.append(dict(line, changed=[list(leaf) for leaf in changed]))
        # The merge exempts trial_version from the prefixes too.
        uncovered = [
            list(leaf)
            for leaf in changed
            if leaf[0] != "trial_version" and not covered(leaf, prefixes)
        ]
        if uncovered:
            unanticipated.append(dict(line, uncovered=uncovered))
        made = _parse_iso(entry["date"])
        reviewers = [
            reviewer
            for reviewer, look in looks.items()
            if made is not None and look is not None and made > look
        ]
        if reviewers:
            after.append(dict(line, reviewers=reviewers))
    return {
        "amendments": amendments,
        "unanticipated": unanticipated,
        "after_safety_look": after,
    }


STAMPS = ("core_sha256", "ops_sha256", "plugin_version")


def stamp_checks(
    proto: Dict[str, Any],
    log_entries: List[Dict[str, Any]],
    pairs_by_reviewer: Dict[str, List[Dict[str, Any]]],
    core_sha256: Optional[str],
) -> Dict[str, Any]:
    """The pairs of a split protocol whose launched children do not carry the
    stamps `launch` writes, or carry ones this protocol never had. Only a
    child whose data has `cli_version` launched: `launch` alone writes it, so
    a pair abandoned before launch, or only reserved, is passed over. A child
    whose sibling has no such data yet is checked on its own."""
    if "pinned_files_core" not in proto:
        return {}
    logged = {entry["ops_sha256"] for entry in log_entries}
    mismatched: List[Dict[str, Any]] = []
    for pairs in pairs_by_reviewer.values():
        for pair in pairs:
            launched: Dict[str, Dict[str, Any]] = {}
            for arm in ARMS:
                state = (pair.get("children") or {}).get(arm) or {}
                data = state.get("data") or {}
                if "cli_version" in data:
                    launched[arm] = data
            reasons: List[str] = []
            for arm, data in launched.items():
                reasons += [f"{arm}: no {key}" for key in STAMPS if not data.get(key)]
                core, ops = data.get("core_sha256"), data.get("ops_sha256")
                if core and core != core_sha256:
                    reasons.append(f"{arm}: core_sha256 is not the core file's")
                if ops and ops not in logged:
                    reasons.append(f"{arm}: ops_sha256 is not in the amendment log")
            for key in STAMPS:
                values = [data.get(key) for data in launched.values()]
                if len(values) == 2 and all(values) and values[0] != values[1]:
                    reasons.append(f"{key} differs between the siblings")
            if reasons:
                mismatched.append(
                    {"pair_key": pair.get("pair_key"), "reasons": reasons}
                )
    return {"stamp_mismatch": mismatched}


MODEL_FIELDS = ("model_id", "model_family", "effort")


def model_checks(
    pairs_by_reviewer: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """The launched pairs whose children did not record one model and effort
    (`model_mismatch`), and those whose reservation has no `model` and so
    predates the fields (`model_unrecorded`, which wins). Launched is
    stamp_checks()'s test. Only a child with a `started_at` must have the
    fields: one that failed before it spawned made no model call. Siblings are
    compared once both have spawned."""
    mismatched: List[Dict[str, Any]] = []
    unrecorded: List[Dict[str, Any]] = []
    for pairs in pairs_by_reviewer.values():
        for pair in pairs:
            children = pair.get("children") or {}
            datas = {arm: (children.get(arm) or {}).get("data") or {} for arm in ARMS}
            if not any("cli_version" in data for data in datas.values()):
                continue
            if not pair.get("model"):
                unrecorded.append({"pair_key": pair.get("pair_key")})
                continue
            ran = {
                arm: data
                for arm, data in datas.items()
                if "cli_version" in data and data.get("started_at") is not None
            }
            reasons = [
                f"{arm}: no {key}"
                for arm, data in ran.items()
                for key in MODEL_FIELDS
                if not data.get(key)
            ]
            for key in MODEL_FIELDS:
                values = [data.get(key) for data in ran.values()]
                if len(values) == 2 and all(values) and values[0] != values[1]:
                    reasons.append(f"{key} differs between the siblings")
            if reasons:
                mismatched.append(
                    {"pair_key": pair.get("pair_key"), "reasons": reasons}
                )
    return {"model_mismatch": mismatched, "model_unrecorded": unrecorded}


def never_graded(
    trial_version: str,
    pairs_by_reviewer: Dict[str, List[Dict[str, Any]]],
    folded: Folded,
    manifests: Dict[str, Dict[str, Any]],
    host: str,
    runs: Path,
    now: float,
    terminal: Any,
) -> Dict[str, Any]:
    """This host's pairs whose children have ended, with each child that has a
    result (`ran`) no grading took up. Only this host's: the gradings and run
    dirs of another are not here.

    Both arms are read alike, each on its own: a failed sibling excuses
    neither. A manifest takes up a child when one of its packets carries that
    child's output. A grading that could not save a manifest takes up both
    children of each pair its rows name. A no-input row takes up nothing: it
    says that no grader was sent anything, by `submit` or by `grade`.

    `submit` can come at any time after the children end, so a pair is listed
    only once its run's `grade` has exited, or a day past its deadlines."""

    def ident(pair_key: Any) -> str:
        pk = pair_key if isinstance(pair_key, dict) else {}
        return canonical([pk.get(k) for k in ("run_id", "reviewer")])

    taken: Set[Tuple[str, str]] = set()
    for m in manifests.values():
        if m.get("trial_version") != trial_version:
            continue
        # The live findings stood in for these, as records.py reads them.
        stood_in = m.get("diff_no_output") or []
        for e in m["enrolled"]:
            label, pair_id = e["label"], ident(e.get("pair_key"))
            for r in m["runs"]:
                arm = r["contexts"].get(label)
                if arm == "repo" and r["target"] == e["reviewer"]:
                    taken.add((pair_id, "repo"))
                elif arm == "diff" and label not in stood_in:
                    taken.add((pair_id, "diff"))
    for (gid, *_), st in folded.states.items():
        if st.status != "no-input" and gid not in manifests:
            taken.update((ident(pk), a) for pk in st.pair_keys.values() for a in ARMS)
    listed: List[Dict[str, Any]] = []
    for pairs in pairs_by_reviewer.values():
        for pair in pairs:
            pk = pair.get("pair_key") or {}
            children = pair.get("children") or {}
            states = [children.get(arm) or {} for arm in ARMS]
            ended = [state.get("disposition") for state in states]
            left = [
                arm
                for arm, disposition in zip(ARMS, ended)
                if disposition == "ran" and (ident(pk), arm) not in taken
            ]
            if (
                pk.get("host") != host
                or not all(d in terminal for d in ended)
                or not left
            ):
                continue
            due = max(_parse_iso(state.get("deadline")) or 0.0 for state in states)
            exited = runs / str(pk.get("run_id")) / "grade" / "grade.exit"
            if now >= due + DAY_S or exited.exists():
                listed.append({"pair_key": pk, "children": left})
    return {"never_graded": listed}


def reconciler_flags(runs: Path) -> Dict[str, Any]:
    """The runs under `runs` whose submit.json records a substituted
    reconciler, and those that record a changed one, with the pair keys
    `start` reserved for them, and the run dirs whose submit.json or
    start.json could not be read. A run with no submit.json has nothing to
    flag yet. A missing `runs` is no run."""
    substituted: List[Dict[str, Any]] = []
    changed: List[Dict[str, Any]] = []
    unreadable: List[str] = []
    try:
        dirs = sorted(d for d in runs.iterdir() if d.is_dir())
    except FileNotFoundError:
        dirs = []
    for d in dirs:
        sub = d / "submit.json"
        if not sub.exists():
            continue
        try:
            state = json.loads(sub.read_text(encoding="utf-8"))
            start = json.loads((d / "start.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            unreadable.append(d.name)
            continue
        if not isinstance(state, dict) or not isinstance(start, dict):
            unreadable.append(d.name)
            continue
        rec = state.get("reconciler")
        if not isinstance(rec, dict):
            continue
        if rec.get("substituted") is True:
            flagged = substituted
        elif rec.get("changed") is True:
            flagged = changed
        else:
            continue
        pair_keys = {
            r.get("reviewer"): r.get("pair_key")
            for r in start.get("reviewers") or []
            if isinstance(r, dict) and r.get("reserved") is True
        }
        line = {
            "run_id": d.name,
            "planned": rec.get("planned"),
            "actual": rec.get("actual"),
            "pair_keys": pair_keys,
        }
        if isinstance(rec.get("reason"), str):
            line["reason"] = rec["reason"]
        flagged.append(line)
    return {
        "reconciler_substituted": substituted,
        "reconciler_changed": changed,
        "unreadable_runs": unreadable,
    }


# --- purge -------------------------------------------------------------------


def _orphan_packets(
    manifests: Dict[str, Dict[str, Any]], gradings: Path, store: Path
) -> List[str]:
    """Delete the packets of every grading whose capture is gone: they hold
    the same repo content and outlive it for nothing."""
    g = _grade()
    purged = []
    for gid, m in sorted(manifests.items()):
        packets = gradings / gid / "packets"
        if packets.is_dir() and not capture_exists(store, m["capture"]):
            g.purge_grading(gradings, gid, None, store)
            purged.append(gid)
    return purged


def purge_expired(gradings: Path, store: Path, now: float, days: int) -> Dict[str, Any]:
    """Delete every capture created more than `days` ago, then the packets of
    gradings whose capture is gone. Reads no rows: `gate` and `launch` run
    this."""
    expired = _snapshot().purge_captures(store, now - days * DAY_S)
    manifests, _ = _grade().read_manifests(gradings)
    return {
        "expired": expired["purged"],
        "packets": _orphan_packets(manifests, gradings, store),
    }


def purge_complete(
    gids: List[str],
    manifests: Dict[str, Dict[str, Any]],
    folded: Folded,
    gradings: Path,
    store: Path,
) -> Tuple[List[Dict[str, str]], List[str], List[Dict[str, str]]]:
    """For each of `gids` that is complete: its packets, and its capture once
    every grading naming that capture is complete. Returns (purged captures,
    purged packet dirs by grading id, errors)."""
    g = _grade()
    done = {gid for gid, m in manifests.items() if complete(gid, m, folded)}
    by_capture: Dict[str, List[str]] = {}
    for gid, m in manifests.items():
        by_capture.setdefault(m["capture"], []).append(gid)
    captures: List[Dict[str, str]] = []
    packets: List[str] = []
    errors: List[Dict[str, str]] = []
    for gid in sorted(set(gids) & done):
        cap = manifests[gid]["capture"]
        whole = all(other in done for other in by_capture[cap])
        try:
            res = g.purge_grading(gradings, gid, cap if whole else None, store)
        except Exception as exc:
            errors.append({"grading_id": gid, "error": str(exc)[:200]})
            continue
        if res.get("packets") == "purged":
            packets.append(gid)
        if res.get("capture") == "purged":
            captures.append({"capture": cap, "why": "complete"})
    return captures, packets, errors


def purge(
    proto: Dict[str, Any],
    folded: Folded,
    manifests: Dict[str, Dict[str, Any]],
    bad_manifests: List[str],
    gradings: Path,
    store: Path,
    now: float,
) -> Tuple[Dict[str, Any], int]:
    """The owner's purge: complete gradings' content, then every expired
    capture, then orphaned packets. Exit 0, or 1 when an item could not be
    purged."""
    ours = {
        gid: m
        for gid, m in manifests.items()
        if m.get("trial_version") == proto["trial_version"]
    }
    # Every manifest, as `recover` passes: a grading from another trial
    # version that names the same capture still needs it.
    captures, packets, errors = purge_complete(
        sorted(ours), manifests, folded, gradings, store
    )
    days = window_days(proto)
    try:
        expired = _snapshot().purge_captures(store, now - days * DAY_S)
    except OSError as exc:
        expired = {"purged": [], "kept": []}
        errors.append({"error": f"expiry: {exc}"[:200]})
    captures += [{"capture": c, "why": "expired"} for c in expired["purged"]]
    for e in expired.get("errors", []):
        errors.append({"error": f"expiry: {e['capture']}: {e['error']}"[:200]})
    try:
        # Every manifest: an older trial's packets outlive its capture too.
        packets += _orphan_packets(manifests, gradings, store)
    except OSError as exc:
        errors.append({"error": f"packets: {exc}"[:200]})
    waiting = {m["capture"] for gid, m in ours.items() if not complete(gid, m, folded)}
    out: Dict[str, Any] = {
        "purged_captures": captures,
        "purged_packets": sorted(set(packets)),
        "kept_captures": [
            {
                "capture": c,
                "why": "grades missing" if c in waiting else "no grading",
            }
            for c in expired.get("kept", [])
        ],
        "window_days": days,
        "bad_gradings": bad_manifests,
        "skipped_lines": folded.skipped,
    }
    if errors:
        out["errors"] = errors
    return out, 1 if errors else 0


# --- recover -----------------------------------------------------------------

RecoverFn = Callable[
    [Dict[str, Any], Dict[int, bytes], List[int], str], Tuple[Dict[str, Any], int]
]


def parse_pair(text: str) -> Tuple[str, str, str]:
    """`<host>/<run_id>/<reviewer>`; ValueError when it is not that."""
    parts = text.split("/")
    if len(parts) != 3 or not all(parts):
        raise ValueError("--pair must be <host>/<run_id>/<reviewer>")
    return parts[0], parts[1], parts[2]


def _names_pair(pair_keys: Any, pair: Tuple[str, str, str], tv: str) -> bool:
    host, run_id, reviewer = pair
    pk = pair_keys.get(reviewer) if isinstance(pair_keys, dict) else None
    return isinstance(pk, dict) and (
        pk.get("trial_version"),
        pk.get("host"),
        pk.get("run_id"),
    ) == (tv, host, run_id)


def recover(
    proto: Dict[str, Any],
    folded: Folded,
    manifests: Dict[str, Dict[str, Any]],
    gradings: Path,
    store: Path,
    pair: Optional[Tuple[str, str, str]],
    recover_fn: RecoverFn,
    reread: Callable[[], Folded],
    bad_manifests: List[str],
) -> Tuple[Dict[str, Any], int]:
    """Re-run the missing and invalid runs of every selected grading (all, or
    those whose pair_keys name `pair`) through `recover_fn(manifest,
    packet_bytes, indices, capture)`, then purge the content of each that is
    now complete. `reread` folds the rows again after the appends.
    `bad_manifests` (grading dirs with no readable manifest) are reported in
    `bad_gradings` and never re-run.

    Only a run whose status is missing or invalid is re-run. A graded run that
    left a label with findings ungraded (audit's `ungraded`) is recorded loss:
    the grader answered, so `recover` will not re-send that packet, and
    nothing here repairs it."""
    tv = proto["trial_version"]
    g = _grade()
    selected = sorted(
        gid
        for gid, m in manifests.items()
        if m.get("trial_version") == tv
        and (
            pair is None
            or _names_pair(
                {e["reviewer"]: e.get("pair_key") for e in m["enrolled"]}, pair, tv
            )
        )
    )
    outcomes: List[Dict[str, Any]] = []
    errors: List[str] = []
    touched: List[str] = []
    for gid in selected:
        m = manifests[gid]
        todo: List[int] = []
        packets: Dict[int, bytes] = {}
        for r in m["runs"]:
            status, _ = run_status(gid, r, folded)
            if status not in ("missing", "invalid"):
                continue
            i = r["dispatch_index"]
            why = lost_reason(gid, m, i, gradings, store)
            if why is None:
                try:
                    packets[i] = g.packet_path(gradings, gid, i).read_bytes()
                except OSError:
                    why = "packet gone"
            if why is not None:
                outcomes.append(
                    {
                        "grading_id": gid,
                        "packet": r["packet"],
                        "target": r["target"],
                        "dispatch_index": i,
                        "status": "lost",
                        "reason": why,
                    }
                )
                continue
            todo.append(i)
        if not todo:
            continue
        touched.append(gid)
        result, code = recover_fn(m, packets, todo, m["capture"])
        for line in result.get("runs", []):
            outcomes.append(dict(line, grading_id=gid))
        if code == 2:
            errors.append(str(result.get("error") or f"grading {gid}: append failed"))
    # Rows with no grading record that name the pair: loss, reported.
    for key, st in sorted(folded.states.items(), key=lambda kv: str(kv[0])):
        gid, packet, target, index = key
        if gid in manifests or st.status not in ("missing", "invalid"):
            continue
        if pair is not None and not _names_pair(st.pair_keys, pair, tv):
            continue
        outcomes.append(
            {
                "grading_id": gid,
                "packet": packet,
                "target": target,
                "dispatch_index": index,
                "status": "lost",
                "reason": "no grading record",
            }
        )
    after = reread() if touched else folded
    captures, purged_packets, purge_errors = purge_complete(
        touched, manifests, after, gradings, store
    )
    out: Dict[str, Any] = {
        "gradings": selected,
        "runs": outcomes,
        "purged_captures": captures,
        "purged_packets": purged_packets,
        "bad_gradings": bad_manifests,
        "skipped_lines": after.skipped,
    }
    if purge_errors:
        out["purge_errors"] = purge_errors
    if errors:
        out["error"] = "; ".join(errors)[:400]
        return out, 2
    ok = all(o.get("status") == "graded" for o in outcomes)
    # --all answers for every grading, so one it could not read is not done,
    # as in `audit`. --pair is not: an unrelated corrupt grading would fail
    # it forever.
    if pair is None and bad_manifests:
        ok = False
    return out, 0 if ok else 1
