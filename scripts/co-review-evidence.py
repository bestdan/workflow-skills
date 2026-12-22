#!/usr/bin/env python3
"""Read or build the co-review evidence record for one pull request head.

The record is what the merge lander demotes on: unresolved blocking findings,
open verification items, consult-decided calls with their confidence and kind,
and the next-round recommendation. co-review writes it into its stamp comment with
`co-review-stamp.py --evidence`; this script reads it back. The format, and the
listing that finds the stamp, live in co-review-stamp.py, which this script
loads, so the writer and the reader cannot drift apart.

Only two accounts' stamps are read: the authenticated account's own, the
comment the stamp script edits, and the repo owner's, since the owner may run
the round from a machine where it is not the account landing the PR. Any other
account's comment carrying the markers is ignored.

Usage:
  python3 scripts/co-review-evidence.py --repo <owner/name> --pr <n> \
    --head <40-hex sha>

Exit 0 prints the record as one JSON line. Exit 3 means there is no record for
that head: no stamp, a stamp without a record, or a record for another head.
Exit 1 is a `gh` failure or a record that does not parse or validate; a lander
must treat it as no evidence too. A usage error exits 2.

Roll up a review without reading or writing its stamp:
  python3 scripts/co-review-evidence.py roll-up --stage {9,11} [--post]

Stdin holds an array of objects with decoration and disposition. Stage 9
counts unresolved findings after planned fixes. Stage 11 counts only the
final comments. The JSON result includes a proposed event when using --post.

Write the review a --post run submits, with `review-payload --help`. The event
is the stage-11 roll-up of the posted findings: REQUEST_CHANGES when one is
blocking, APPROVE otherwise. A COMMENT review tells the author nothing about
whether the change can merge, so it is refused unless the user asked for one.

Build a stamp record offline with `build --help`.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from typing import Optional

_SPEC = importlib.util.spec_from_file_location(
    "co_review_stamp", Path(__file__).resolve().parent / "co-review-stamp.py"
)
assert _SPEC is not None and _SPEC.loader is not None
stamp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(stamp)

ABSENT = 3
DISPOSITIONS = ("fixed", "deferred", "posted", "dropped")
DECORATIONS = ("blocking", "non-blocking", "if-minor")
ACTIONABLE_VERDICTS = ("high", "medium")
VERDICTS = ACTIONABLE_VERDICTS + ("wrong", "not-applicable", "out-of-scope")
REMAINING = ("deferred", "posted")


def validate_findings(data: object, *, final: bool = False) -> list[dict[str, str]]:
    if not isinstance(data, list):
        raise ValueError("expected an array of findings")
    for index, finding in enumerate(data, start=1):
        if not isinstance(finding, dict):
            raise ValueError(f"finding {index}: expected an object")
        if (
            finding.get("disposition") not in DISPOSITIONS
            or finding.get("decoration") not in DECORATIONS
        ):
            raise ValueError(f"finding {index}: invalid disposition or decoration")
        if final:
            if finding.keys() != {"verdict", "disposition", "decoration"}:
                raise ValueError(
                    f"finding {index}: expected only verdict, disposition and decoration"
                )
            if finding["verdict"] not in VERDICTS:
                raise ValueError(f"finding {index}: invalid verdict")
    return data


def unresolved_findings(findings: list[dict[str, str]]) -> list[dict[str, str]]:
    # Only a `blocking` finding can hold the lander: `non-blocking` and
    # `if-minor` are optional by definition, so leaving one unfixed is a
    # follow-up, not a hold. A declined blocking finding still holds
    # even when it was dropped from the overview or will never become a PR
    # comment.
    return [
        finding
        for finding in findings
        if finding["verdict"] in ACTIONABLE_VERDICTS
        and finding["decoration"] == "blocking"
        and finding["disposition"] != "fixed"
    ]


def optional_findings(findings: list[dict[str, str]]) -> list[dict[str, str]]:
    """Actionable `non-blocking` or `if-minor` findings left unfixed.

    These never hold the lander; they are follow-up work.
    """
    return [
        finding
        for finding in findings
        if finding["verdict"] in ACTIONABLE_VERDICTS
        and finding["decoration"] != "blocking"
        and finding["disposition"] != "fixed"
    ]


def rolled_verdict(
    findings: list[dict[str, str]], included: tuple[str, ...] = REMAINING
) -> str:
    remaining = [f["decoration"] for f in findings if f["disposition"] in included]
    if "blocking" in remaining:
        return "blocking"
    return "pass with suggestions" if remaining else "pass"


def roll_up(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="co-review-evidence.py roll-up",
        description="Roll up a JSON array of findings from stdin.",
    )
    parser.add_argument("--stage", choices=("9", "11"), required=True)
    parser.add_argument("--post", action="store_true")
    args = parser.parse_args(argv)
    included = REMAINING if args.stage == "9" else ("posted",)
    try:
        findings = validate_findings(json.load(sys.stdin))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    verdict = rolled_verdict(findings, included)
    result = {"verdict": verdict}
    if args.post:
        result["event"] = post_event(verdict)
    print(json.dumps(result, sort_keys=True))
    return 0


def post_event(verdict: str) -> str:
    """The review event for a rolled-up verdict; never COMMENT."""
    return "REQUEST_CHANGES" if verdict == "blocking" else "APPROVE"


def validate_comments(data: object) -> list[dict]:
    if not isinstance(data, list):
        raise ValueError("comments: expected an array")
    for index, comment in enumerate(data, start=1):
        if not (
            isinstance(comment, dict)
            and isinstance(comment.get("path"), str)
            and isinstance(comment.get("line"), int)
            and not isinstance(comment.get("line"), bool)
            and comment["line"] >= 1
            and isinstance(comment.get("body"), str)
            and comment["body"].strip()
        ):
            raise ValueError(
                f"comment {index}: expected path, positive integer line and non-empty body"
            )
    return data


def review_payload(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="co-review-evidence.py review-payload",
        description=(
            "Write the review JSON a --post run submits. The event is the "
            "stage-11 roll-up of the posted findings unless --event overrides it."
        ),
    )
    parser.add_argument(
        "--findings",
        type=Path,
        required=True,
        help="JSON array of findings with decoration and disposition",
    )
    parser.add_argument("--body", type=Path, required=True, help="review body file")
    parser.add_argument(
        "--comments",
        type=Path,
        required=True,
        help="anchored inline comments: JSON array of {path, line, body}",
    )
    parser.add_argument("--commit", required=True, help=stamp.FULL_SHA_HELP)
    parser.add_argument(
        "--event",
        choices=("APPROVE", "REQUEST_CHANGES", "COMMENT"),
        help="the user's flip of the rolled-up event",
    )
    parser.add_argument(
        "--comment-requested-by-user",
        action="store_true",
        help="the user asked for a COMMENT review by name; required with --event COMMENT",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not stamp.SHA_RE.fullmatch(args.commit):
        parser.error("--commit must be a full 40-character lowercase hex sha")
    if args.event == "COMMENT" and not args.comment_requested_by_user:
        parser.error(
            "refusing a COMMENT review: it gives the author no signal on whether "
            "the change can merge. Post APPROVE or REQUEST_CHANGES; pass "
            "--comment-requested-by-user only when the user asked for COMMENT by name"
        )
    if args.comment_requested_by_user and args.event != "COMMENT":
        parser.error("--comment-requested-by-user applies only with --event COMMENT")

    try:
        findings = validate_findings(read_build_input(args.findings))
        comments = validate_comments(read_build_input(args.comments))
        body = args.body.read_text(encoding="utf-8")
        if not body.strip():
            raise ValueError(f"{args.body}: review body is empty")
        rolled = post_event(rolled_verdict(findings, ("posted",)))
        payload = {
            "commit_id": args.commit,
            "event": args.event or rolled,
            "body": body,
            "comments": comments,
        }
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"event": payload["event"], "rolled_up": rolled}, sort_keys=True))
    return 0


def read_build_input(path: Path) -> object:
    def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys
        )
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def evidence_record(args: argparse.Namespace, findings: list[dict[str, str]]) -> dict:
    record = {
        "head": args.head,
        "unresolved_findings": len(unresolved_findings(findings)),
        "verification_open": args.verification_open,
        "consult_calls": read_build_input(args.consult_calls),
        "next_round": args.next_round,
    }
    if args.post_release:
        record[stamp.POST_RELEASE] = args.post_release
    if args.reviewer_diff is not None:
        metadata = read_build_input(args.reviewer_diff)
        if not isinstance(metadata, dict) or not isinstance(
            metadata.get("omitted"), list
        ):
            raise ValueError("reviewer-diff metadata must contain an omitted array")
        if metadata["omitted"]:
            record[stamp.GENERATED_OMITTED] = metadata["omitted"]
    return stamp.validate_evidence(record, args.head)


def build(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="co-review-evidence.py build",
        description="Build a stamp record from saved round decisions.",
        epilog=stamp.EVIDENCE_ENUM_HELP,
    )
    parser.add_argument("--head", required=True, help=stamp.FULL_SHA_HELP)
    parser.add_argument(
        "--findings", type=Path, required=True, help="final findings JSON array"
    )
    parser.add_argument("--verification-open", type=int, required=True)
    parser.add_argument(
        "--consult-calls", type=Path, required=True, help="consult calls JSON array"
    )
    parser.add_argument("--next-round", choices=stamp.NEXT_ROUNDS, required=True)
    parser.add_argument("--post-release", type=int, default=0)
    parser.add_argument(
        "--reviewer-diff", type=Path, help="saved reviewer-diff --json output"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not stamp.SHA_RE.fullmatch(args.head):
        parser.error("--head must be a full 40-character lowercase hex sha")

    try:
        findings = validate_findings(read_build_input(args.findings), final=True)
        record = evidence_record(args, findings)
        payload = json.dumps(record, sort_keys=True) + "\n"

        stream = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=args.out.parent, delete=False
        )
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(payload)
            temp.replace(args.out)
        finally:
            temp.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


def trusted_logins(repo):
    """Whose stamps count: this account's, then the repo owner's.

    The owner runs co-review on some machines while a bot account lands on
    others, so a round's stamp may carry either login. An org owns no
    comments, so for an org repo only this account's stamp counts.
    """
    viewer = stamp.viewer_login()
    owner = repo.split("/", 1)[0]
    return [viewer] if owner.lower() == viewer.lower() else [viewer, owner]


def read_evidence(repo, pr, head):
    """The validated record for `head`, or None when there is none."""
    for login in trusted_logins(repo):
        stamps = stamp.own_stamps(repo, pr, login)
        if not stamps:
            continue
        body = stamps[0].get("body") or ""
        record = stamp.parse_evidence(body)
        if record is None:
            continue
        # Validate against the record's own head first, so a malformed record is
        # an error (exit 1) rather than reading as a record for some other head.
        own_head = record.get("head") if isinstance(record, dict) else None
        stamp.validate_evidence(record, own_head)
        if own_head == head and body.lstrip().startswith(stamp.marker(head)):
            return record
    return None


def main(argv: Optional[list[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["roll-up"]:
        return roll_up(argv[1:])
    if argv[:1] == ["build"]:
        return build(argv[1:])
    if argv[:1] == ["review-payload"]:
        return review_payload(argv[1:])
    p = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], epilog=stamp.EVIDENCE_ENUM_HELP
    )
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--pr", required=True, type=int)
    p.add_argument(
        "--head", required=True, help=f"{stamp.FULL_SHA_HELP} to read evidence for"
    )
    args = p.parse_args(argv)
    if not stamp.SHA_RE.match(args.head):
        p.error("--head must be a full 40-character lowercase hex sha")
    if "/" not in args.repo:
        p.error("--repo must be owner/name")

    try:
        record = read_evidence(args.repo, args.pr, args.head)
    except stamp.StampError as exc:
        print(f"co-review-evidence: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"co-review-evidence: unreadable evidence record: {exc}", file=sys.stderr)
        return 1
    if record is None:
        print(f"co-review-evidence: no record for {args.head[:7]}", file=sys.stderr)
        return ABSENT
    print(json.dumps(record, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
