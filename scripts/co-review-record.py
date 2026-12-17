#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Append one /co-review run's blind-graded findings to the reviewer ledger.

The reconciler grades findings labelled "Reviewer A/B/C" without knowing who
wrote them; the main agent holds the label -> identity mapping. This script
performs the join, so no agent ever holds both the grades and the scores.

It is a script rather than a sub-agent for one reason: a sub-agent returns text
into the caller's context, and that would leak scores back into the review
path. So on success it prints exactly one receipt line and never echoes ledger
contents — that silence is the firewall.

Usage:
  uv run scripts/co-review-record.py --run <meta.json> --findings <recon.json> \
    --mapping <map.json> [--ledger <path>] [--check]

Exit 0 on a full write or a duplicate run_id; exit 1 on invalid input or a
failed write, having written nothing; exit 3 when the run was written but one or
more findings were rejected. A finding is rejected, and only that finding
dropped, when a source label is not a string or not in the mapping; the first
such label of each rejected finding is reported on stderr as
"findings[<i>]: source <label> is not in the mapping, finding not recorded".
With --check, exit 0 on valid inputs or 3 on rejected findings without
opening the ledger. Invalid input still exits 1.
Every other validation failure stays all-or-nothing, including a mapping
`context` outside "diff", "repo" or null and a malformed readiness field
(`ready_at`, `ready_disposition`, `prereqs_ready_at`) or timing field
(`invoked_at`, `reconciled_at`). The caller treats failure
as non-fatal, so a torn write is worse than no write.

Every addition is optional. A finding row gains `source_contexts` (agent name
-> context) only when a mapping entry for one of its sources carries `context`,
and the readiness fields and the run's timing fields pass through on the run
row as given, so a run without them writes exactly the rows it always did. The
timing fields are epoch seconds on the coordinator's clock: `invoked_at` when
the co-review run began, `reconciled_at` when its reconciler first returned.
The run's `coordinator_model` (the session that ran the review) and
`reconciler_model` (the model that produced the verdicts) are each a non-empty
string or null; a run recorded before `coordinator_model` existed has none.
"""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import math
import os
import socket
import sys
from pathlib import Path

# Loaded by path: the filename has a hyphen.
_NAMES_SPEC = importlib.util.spec_from_file_location(
    "co_review_names", Path(__file__).resolve().parent / "co-review-names.py"
)
assert _NAMES_SPEC is not None and _NAMES_SPEC.loader is not None
_names = importlib.util.module_from_spec(_NAMES_SPEC)
_NAMES_SPEC.loader.exec_module(_names)
canonical_reviewer = _names.canonical_reviewer

VERDICTS = {"high", "medium", "wrong", "not-applicable", "out-of-scope"}
KINDS = {"agent", "human"}
# The access a reviewer was actually offered; None means unknown or never
# dispatched. Absent from historical rows, which read as unmeasured.
# Tuples, not sets: membership then compares with ==, so an unhashable JSON
# value is rejected as invalid instead of raising TypeError.
CONTEXTS = ("diff", "repo", None)
# How a reviewer's wait ended on the coordinator's clock: its input became
# available, or the wait ended in failure or timeout.
READY_DISPOSITIONS = ("ran", "failed", "timed-out", None)
DEFAULT_LEDGER = Path.home() / ".claude" / "co-review" / "findings.jsonl"


class InputError(Exception):
    pass


def load_json(path: str, what: str):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"{what}: cannot read {path}: {exc}") from exc


def validate_mapping(mapping) -> dict:
    if not isinstance(mapping, dict):
        raise InputError("mapping: expected an object of label -> identity")
    contexts: dict = {}
    for label, ident in mapping.items():
        if not isinstance(ident, dict) or ident.get("kind") not in KINDS:
            raise InputError(f"mapping: {label!r} needs kind 'agent' or 'human'")
        if ident["kind"] == "agent" and not ident.get("name"):
            raise InputError(f"mapping: agent {label!r} has no name")
        # Written canonical, so a bot's aliases are one reviewer in the row and
        # in the context-conflict check below.
        if ident["kind"] == "agent":
            ident["name"] = canonical_reviewer(ident["name"])
        if "context" not in ident:
            continue
        if ident["context"] not in CONTEXTS:
            raise InputError(
                f"mapping: {label!r} context must be 'diff', 'repo' or null"
            )
        # Rows name sources by reviewer, so two labels for one reviewer must
        # agree on what it was offered or the row could not say which applied.
        name = ident.get("name")
        if ident["kind"] == "agent":
            if not isinstance(name, str):
                raise InputError(f"mapping: agent {label!r} name must be a string")
            if name in contexts and contexts[name] != ident["context"]:
                raise InputError(f"mapping: agent {name!r} has conflicting contexts")
            contexts[name] = ident["context"]
    return mapping


def check_timestamp(value, where: str) -> None:
    """Epoch seconds on the coordinator's clock, or null."""
    if value is not None and (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise InputError(f"run: {where} must be non-negative epoch seconds or null")


def validate_run(run) -> dict:
    if not isinstance(run, dict):
        raise InputError("run: expected an object")
    if not isinstance(run.get("run_id"), str) or not run["run_id"]:
        raise InputError("run: run_id is required")
    # Ledgers from several machines merge on (host, run_id), so every run
    # names the machine it was recorded on.
    run.setdefault("host", os.environ.get("CO_REVIEW_HOST") or socket.gethostname())
    if not isinstance(run["host"], str) or not run["host"]:
        raise InputError("run: host must be a non-empty string")
    for key in ("prereqs_ready_at", "invoked_at", "reconciled_at"):
        check_timestamp(run.get(key), key)
    for key in ("coordinator_model", "reconciler_model"):
        model = run.get(key)
        if model is not None and (not isinstance(model, str) or not model.strip()):
            raise InputError(f"run: {key} must be a non-empty string or null")
    reviewers = run.get("reviewers", [])
    if not isinstance(reviewers, list):
        raise InputError("run: reviewers must be a list")
    for i, reviewer in enumerate(reviewers):
        if not isinstance(reviewer, dict):
            raise InputError(f"run: reviewers[{i}] must be an object")
        if "name" in reviewer:
            reviewer["name"] = canonical_reviewer(reviewer["name"])
        # Wall-clock seconds from dispatch to result; null when never dispatched.
        duration = reviewer.get("duration_s")
        if duration is not None and (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or not math.isfinite(duration)
            or duration < 0
        ):
            raise InputError(
                f"run: reviewers[{i}].duration_s must be a non-negative number or null"
            )
        check_timestamp(reviewer.get("ready_at"), f"reviewers[{i}].ready_at")
        if reviewer.get("ready_disposition") not in READY_DISPOSITIONS:
            raise InputError(
                f"run: reviewers[{i}].ready_disposition must be "
                "'ran', 'failed', 'timed-out' or null"
            )

        # A reviewer dispatched over a named route says which model it asked
        # for, and `model` is the one that produced a review: a reviewer that
        # returned nothing has none, so a skip can never read as a model's run.
        route = reviewer.get("route")
        if route is not None:
            if not isinstance(route, str) or not route:
                raise InputError(
                    f"run: reviewers[{i}].route must be a non-empty string"
                )
            requested = reviewer.get("requested_model")
            if requested is not None and not isinstance(requested, str):
                raise InputError(
                    f"run: reviewers[{i}].requested_model must be a string or null"
                )
            if (
                reviewer.get("disposition") != "ran"
                and reviewer.get("model") is not None
            ):
                raise InputError(
                    f"run: reviewers[{i}] did not return a review, so model must be null"
                )
    return run


def join_findings(
    findings, mapping: dict, run_id: str, host: str
) -> tuple[list[dict], list[str]]:
    """Unblind each finding's sources; drop findings only humans raised.

    Returns (records, rejections). A finding with an unmapped source is left
    out of records and gets one rejection line naming its index and first bad
    label.
    """
    if not isinstance(findings, list):
        raise InputError("findings: expected an array")
    records: list[dict] = []
    rejections: list[str] = []
    for i, finding in enumerate(findings):
        if not isinstance(finding, dict):
            raise InputError(f"findings[{i}]: expected an object")
        verdict = finding.get("verdict")
        if verdict not in VERDICTS:
            raise InputError(f"findings[{i}]: unknown verdict {verdict!r}")
        sources = finding.get("sources")
        if not isinstance(sources, list) or not sources:
            raise InputError(f"findings[{i}]: sources must be a non-empty list")
        unmapped = [x for x in sources if not isinstance(x, str) or x not in mapping]
        if unmapped:
            rejections.append(
                f"findings[{i}]: source {unmapped[0]!r} is not in the mapping, "
                "finding not recorded"
            )
            continue
        agents, human = [], False
        contexts: dict = {}
        for label in sources:
            ident = mapping[label]
            if ident["kind"] == "human":
                human = True
                continue
            if ident["name"] not in agents:
                agents.append(ident["name"])
            if "context" in ident:
                contexts[ident["name"]] = ident["context"]
        if not agents:
            continue
        record = {
            **{
                k: v
                for k, v in finding.items()
                if k not in ("sources", "schema", "source_contexts")
            },
            "type": "finding",
            "run_id": run_id,
            "host": host,
            "sources": agents,
            "human_corroborated": human,
        }
        # Only when the mapping said something: a run without contexts must
        # write the rows it always did.
        if contexts:
            record["source_contexts"] = contexts
        records.append(record)
    return records, rejections


def append(ledger: Path, run: dict, findings: list[dict]) -> bool:
    """Write the run and its findings under one lock. False on a duplicate."""
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        line = ""
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (
                rec.get("type") == "run"
                and rec.get("run_id") == run["run_id"]
                and rec.get("host") == run["host"]
            ):
                return False
        lines = [{**run, "type": "run", "schema": 1}, *findings]
        # A crash can leave the last line unterminated; gluing the run record
        # onto it would make the run unparseable and a retry undetectable.
        torn = "\n" if line and not line.endswith("\n") else ""
        payload = torn + "".join(json.dumps(r, sort_keys=True) + "\n" for r in lines)
        # Write unbuffered bytes so a failure leaves nothing queued for close()
        # to flush after the truncate below.
        fd = fh.fileno()
        data = payload.encode()
        end = os.lseek(fd, 0, os.SEEK_END)
        try:
            while data:
                data = data[os.write(fd, data) :]
        except OSError:
            # A partial run on disk would read as recorded and block every
            # retry, so put the ledger back the way it was.
            os.ftruncate(fd, end)
            raise
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", required=True)
    ap.add_argument("--findings", required=True)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    ap.add_argument(
        "--check",
        action="store_true",
        help="validate inputs without opening the ledger",
    )
    args = ap.parse_args(argv)
    try:
        run = validate_run(load_json(args.run, "run"))
        mapping = validate_mapping(load_json(args.mapping, "mapping"))
        records, rejections = join_findings(
            load_json(args.findings, "findings"), mapping, run["run_id"], run["host"]
        )
    except InputError as exc:
        print(f"co-review-record: {exc}", file=sys.stderr)
        return 1
    written = False
    if not args.check:
        try:
            written = append(args.ledger, run, records)
        except OSError as exc:
            print(
                f"co-review-record: cannot write {args.ledger}: {exc}", file=sys.stderr
            )
            return 1
        if not written:
            print("RECORDED: duplicate, skipped")
        else:
            print(
                f"RECORDED: {len(records)} findings, "
                f"{len(run.get('reviewers', []))} reviewers"
            )
    for line in rejections:
        print(f"co-review-record: {line}", file=sys.stderr)
    return 3 if rejections and (args.check or written) else 0


if __name__ == "__main__":
    sys.exit(main())
