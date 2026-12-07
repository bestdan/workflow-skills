#!/usr/bin/env python3
"""Entry point for the reviewer repo-access trial (design:
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md).

Usage:
  co-review-trial.py eligible <reviewer> --repo OWNER/NAME
      --mode {interactive,unattended,post} --reconciler-model M --model M
      [--own-repo] [--selected] [--skipped] [--protocol PATH]
  co-review-trial.py gate <reviewer> [--protocol PATH]

Every subcommand prints exactly one JSON line on stdout and exits 0 for
yes/open, 1 for no/closed, and 2 on error (bad arguments, or an unreadable or
malformed protocol or state file), when the line is `{"error": "<reason>"}`.
`--post` reviews are expressed as `--mode post`; they are never eligible.
`eligible` does not evaluate the gate: the skill calls both.

The protocol defaults to co-review-trial/repo-access-v1.json beside this
script. Its `pinned_files` are repo-relative paths under the plugin root, each
pinned to a sha256 hex digest, or null until the protocol is frozen.

## State records

This file is the one home of the record layout. Everything lives under
T = $HOME/.claude/co-review-trial/, resolved at call time. Nothing here reads
$HOME/.claude/co-review/, the ordinary ledger: the trial keeps its records
apart so they cannot distort the historical reviewer scores.

- T/consent.json — operator consent per provider and repo:
  {"<owner>/<repo>": ["codex", "agy"]}. Malformed is an error. `gate` needs
  the reviewer consented in at least one repo; `eligible` checks the repo
  under review.
- T/cohorts.json — {"<reviewer>": {"status": "open"|"paused"|"closed",
  "enrolled": <int>}}. An absent file or reviewer means the cohort is not
  open; `enrolled` at or past the protocol's
  allocation.target_pairs[reviewer] means it is full.
- T/store.json — the reservation store: {"trial_version": ...,
  "remote": "<url>", "reachable": true, "checked_at": "<iso>"}. Counts only
  when `remote` equals the protocol's reservation_store.remote.
- T/hmac.key — the launch-slot key. Its commitment holds when
  sha256(key bytes) hex equals the protocol's launch_slots.key_commitment.
- T/verification/<reviewer>.json — per-host CLI verification:
  {"trial_version": ..., "reviewer": ..., "cli_version": "<x.y.z>",
  "passed": true}.
- T/permissions/<reviewer>.json — treatment permission check:
  {"trial_version": ..., "reviewer": ..., "passed": true}.

A record carrying a trial_version other than the protocol's counts as
missing, so a stale record from an earlier trial can never open a new one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = (
    Path(__file__).resolve().parent / "co-review-trial" / "repo-access-v1.json"
)
MODES = ("interactive", "unattended", "post")
GATE_RECORDS = (
    "consent",
    "store",
    "key_commitment",
    "cli_verification",
    "permissions",
    "frozen",
)
VERSION_RE = re.compile(r"\d+(?:\.\d+)+\S*")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_TIMEOUT_SECONDS = 15


class TrialError(Exception):
    """Exit 2: bad arguments or unreadable/malformed input."""


class Parser(argparse.ArgumentParser):
    # argparse would print usage to stderr and exit 2 with nothing on stdout;
    # callers parse stdout, so usage errors must still emit the JSON line.
    def error(self, message):
        raise TrialError(message)


def state_root() -> Path:
    return Path.home() / ".claude" / "co-review-trial"


def read_json(path: Path) -> Optional[Any]:
    """Parsed JSON at `path`, None when absent; TrialError when unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise TrialError(f"{path}: unreadable: {exc}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TrialError(f"{path}: malformed JSON: {exc}")


def read_object(path: Path) -> Optional[Dict[str, Any]]:
    data = read_json(path)
    if data is not None and not isinstance(data, dict):
        raise TrialError(f"{path}: expected a JSON object")
    return data


def get(obj: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def load_protocol(path: Path) -> Dict[str, Any]:
    proto = read_object(path)
    if proto is None:
        raise TrialError(f"{path}: protocol not found")
    if not isinstance(proto.get("trial_version"), str):
        raise TrialError(f"{path}: protocol has no trial_version")
    reviewers = proto.get("reviewers")
    if not isinstance(reviewers, list) or not all(
        isinstance(r, str) for r in reviewers
    ):
        raise TrialError(f"{path}: protocol reviewers must be a list of names")
    return proto


def load_consent() -> Dict[str, List[str]]:
    path = state_root() / "consent.json"
    data = read_object(path)
    if data is None:
        return {}
    for repo, reviewers in data.items():
        if not isinstance(reviewers, list) or not all(
            isinstance(r, str) for r in reviewers
        ):
            raise TrialError(f"{path}: {repo!r} must map to a list of reviewer names")
    return data


def current_record(path: Path, proto: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The record at `path` when it belongs to this trial version, else None."""
    record = read_object(path)
    if record is None or record.get("trial_version") != proto["trial_version"]:
        return None
    return record


def run_version(argv: List[str]) -> Optional[str]:
    """The single subprocess seam; tests replace it. None when the CLI is
    absent, fails or hangs."""
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=VERSION_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout + proc.stderr


def installed_version(argv: Any) -> Optional[str]:
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) for a in argv)
    ):
        return None
    out = run_version(argv)
    if out is None:
        return None
    match = VERSION_RE.search(out)
    return match.group(0) if match else None


def sha256_file(path: Path, strict: bool = False) -> Optional[str]:
    """Hex digest, or None when the file is unreadable. `strict` is for state
    records: only an absent file is None, and any other failure is an error,
    as read_json treats the JSON records."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError as exc:
        if strict:
            raise TrialError(f"{path}: unreadable: {exc}")
        return None


def pins_hold(pins: Any, root: Path) -> bool:
    if not isinstance(pins, dict) or not pins:
        return False
    for rel, digest in pins.items():
        if not isinstance(digest, str) or not SHA256_RE.match(digest):
            return False
        # A pin must name a file inside the plugin, never one it escapes to.
        pure = PurePosixPath(rel)
        if pure.is_absolute() or ".." in pure.parts:
            return False
        if sha256_file(root / pure) != digest:
            return False
    return True


# --- checks ------------------------------------------------------------------


def eligibility_reasons(args: argparse.Namespace, proto: Dict[str, Any]) -> List[str]:
    reviewer = args.reviewer
    if reviewer not in proto["reviewers"]:
        # Model, consent and cohort have no meaning for a reviewer the trial
        # does not enroll, so listing them would only be noise.
        return ["reviewer-not-enrolled"]
    reasons = []
    if args.mode in (get(proto, "eligibility", "excluded_modes") or []):
        reasons.append("post-excluded")
    elif args.mode not in (get(proto, "eligibility", "modes") or []):
        reasons.append("mode-not-eligible")
    if not args.own_repo:
        reasons.append("not-own-repo")
    if args.reconciler_model != get(proto, "eligibility", "reconciler_model"):
        reasons.append("reconciler-model-mismatch")
    if not args.selected:
        reasons.append("not-selected")
    if args.skipped:
        reasons.append("skipped")
    pinned_model = get(proto, "models", "reviewers", reviewer)
    if pinned_model is None or args.model != pinned_model:
        reasons.append("model-mismatch")
    if reviewer not in load_consent().get(args.repo, []):
        reasons.append("no-consent")
    reasons.extend(cohort_reasons(reviewer, proto))
    return reasons


def cohort_reasons(reviewer: str, proto: Dict[str, Any]) -> List[str]:
    path = state_root() / "cohorts.json"
    cohort = get(read_object(path), reviewer)
    if cohort is None:
        return ["cohort-not-open"]
    if not isinstance(cohort, dict):
        raise TrialError(f"{path}: {reviewer!r} must be an object")
    reasons = []
    if cohort.get("status") != "open":
        reasons.append("cohort-not-open")
    enrolled = cohort.get("enrolled")
    target = get(proto, "allocation", "target_pairs", reviewer)
    # `type(...) is int`, not isinstance: bool is an int subclass, so
    # `"enrolled": false` would otherwise count as an empty cohort.
    if type(enrolled) is not int or enrolled < 0 or type(target) is not int:
        # An uncountable cohort cannot be shown to have room left.
        reasons.append("cohort-full")
    elif enrolled >= target:
        reasons.append("cohort-full")
    return reasons


def gate_missing(reviewer: str, proto: Dict[str, Any], root: Path) -> List[str]:
    t = state_root()
    present = {}

    present["consent"] = any(reviewer in r for r in load_consent().values())

    store = current_record(t / "store.json", proto)
    remote = get(proto, "reservation_store", "remote")
    present["store"] = (
        store is not None
        and remote is not None
        and store.get("remote") == remote
        and store.get("reachable") is True
    )

    commitment = get(proto, "launch_slots", "key_commitment")
    key_digest = (
        sha256_file(t / "hmac.key", strict=True) if commitment is not None else None
    )
    present["key_commitment"] = key_digest is not None and key_digest == commitment

    pin = get(proto, "cli", reviewer, "version")
    verification = current_record(t / "verification" / f"{reviewer}.json", proto)
    present["cli_verification"] = (
        pin is not None
        and verification is not None
        and verification.get("reviewer") == reviewer
        and verification.get("passed") is True
        and verification.get("cli_version") == pin
        # Run last: the CLI is only invoked once everything else holds.
        and installed_version(get(proto, "cli", reviewer, "version_command")) == pin
    )

    permissions = current_record(t / "permissions" / f"{reviewer}.json", proto)
    present["permissions"] = (
        permissions is not None
        and permissions.get("reviewer") == reviewer
        and permissions.get("passed") is True
    )

    present["frozen"] = proto.get("frozen") is True and pins_hold(
        proto.get("pinned_files"), root
    )

    return [name for name in GATE_RECORDS if not present[name]]


# --- commands ----------------------------------------------------------------


def cmd_eligible(args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[^/\s]+/[^/\s]+", args.repo):
        raise TrialError("--repo must be OWNER/NAME")
    proto = load_protocol(args.protocol)
    reasons = eligibility_reasons(args, proto)
    emit(
        {
            "reviewer": args.reviewer,
            "eligible": "no" if reasons else "yes",
            "reasons": reasons,
        }
    )
    return 1 if reasons else 0


def cmd_gate(args: argparse.Namespace) -> int:
    proto = load_protocol(args.protocol)
    if args.reviewer not in proto["reviewers"]:
        raise TrialError(
            f"reviewer {args.reviewer!r} is not enrolled in {proto['trial_version']}"
        )
    missing = gate_missing(args.reviewer, proto, PLUGIN_ROOT)
    emit(
        {
            "reviewer": args.reviewer,
            "gate": "closed" if missing else "open",
            "missing": missing,
            "trial_version": proto["trial_version"],
        }
    )
    return 1 if missing else 0


def emit(obj: Dict[str, Any]) -> None:
    print(json.dumps(obj, separators=(",", ":")))


def build_parser() -> Parser:
    parser = Parser(prog="co-review-trial.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", parser_class=Parser)
    sub.required = True

    def with_common(name: str, help_text: str) -> Parser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("reviewer")
        p.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
        return p

    p = with_common("eligible", "is this review eligible to enroll this reviewer")
    p.add_argument("--repo", required=True, help="OWNER/NAME")
    p.add_argument("--mode", required=True, choices=MODES)
    p.add_argument("--reconciler-model", required=True)
    p.add_argument("--model", required=True, help="the reviewer's dispatched model")
    p.add_argument("--own-repo", action="store_true")
    p.add_argument("--selected", action="store_true")
    p.add_argument(
        "--skipped", action="store_true", help="skip known before enrollment"
    )
    p.set_defaults(func=cmd_eligible)

    p = with_common("gate", "are all of this reviewer's pre-enrollment gates present")
    p.set_defaults(func=cmd_gate)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        return int(args.func(args))
    except TrialError as exc:
        emit({"error": str(exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
