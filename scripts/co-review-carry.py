#!/usr/bin/env python3
"""Carry a passing co-review round's `success` to the fix commit it pushed.

The `co-review` status binds a verdict to the head a round reviewed, and the
round's own fix commit is unreviewed by construction. Left at that, a round
that passes but pushes wording fixes leaves the new head without a status, and
the PR waits for another round that tends to find more wording to fix. This
script lets such a round reach the head that merges. Supply the round's
decisions with `--findings` or the explicit verdict and counts. Behavioural
judgment stays explicit. The script checks the evidence and GitHub:

1. The round's verdict was `pass` or `pass with suggestions` (asserted by
   `--verdict` or derived from the findings); `blocking` is always refused.
2. None of the fixes it applied was `(blocking)` (asserted by
   `--applied-blocking` or derived from the findings).
3. For `pass with suggestions` only: every applied fix was a code comment, a
   docstring, test wording, or prose nothing loads at runtime; an edit to
   prompt text (a skill, command or agent page) is behavioural
   (`--applied-behavioural` is 0), and no high finding is
   left unresolved (the derived or explicit `--unresolved-high` is 0).
   What remains is deferred
   mediums, which a later round would only re-litigate. The count is the
   agent's, and an agent can miscount, so the script also reads the fix
   commit's paths: when every one is known documentation (a `.md` under the
   top-level `dev_docs/` or `docs/`, or a root README.md, CHANGELOG.md or
   CONTRIBUTING.md; never an instruction file such as AGENTS.md, nor anything
   under a skills, commands, agents, .claude, .codex or .github directory), a
   non-zero count is treated as 0, with
   a note on stderr. Otherwise the count stands; the paths never raise it.
4. Its evidence record recommends `no further round`. On a plain `pass` it
   also counts no unresolved finding, which catches a `pass` the record
   contradicts; on `pass with suggestions` the deferred mediums stay counted
   in the carried record, so the lander and the owner still see them.
5. The reviewed head's own `co-review` status is `success`, so at least two
   reviewers ran and none failed.
6. The fix commit is exactly one commit on top of the reviewed head (GitHub's
   compare reads `ahead_by` 1, `behind_by` 0), so nothing but that one commit
   rides on the carried status.

When every condition holds, it re-stamps the PR with the record moved to the
fix commit (`head` set to it, `carried_from` naming the reviewed head), and
then posts `success` on the fix commit, described as carried. The stamp goes
first, so a status never exists without the evidence that explains it. The
lander can tell a carried head from a reviewed one by `carried_from`.

Usage:
  python3 scripts/co-review-carry.py --repo <owner/name> --pr <n> \
    --reviewed <40-hex> --head <40-hex> --findings <final-findings.json> \
    [--applied-behavioural <n>] \
    --evidence <file> --summary "<one line>" [--target-url <url>]

For explicit inputs, replace `--findings` with `--verdict` and
`--applied-blocking`, plus `--unresolved-high` for a pass with suggestions.
A pass with suggestions always needs `--applied-behavioural`.

`--evidence` is the round's own record, for the reviewed head: the file
step 12 already passed to co-review-stamp.py.

Exit 0 prints `CARRY: carried from=<short> to=<short> stamp=<outcome>
status=<url>`, plus a `co-review-carry: warning:` line on stderr when the
stamp could not delete a duplicate. Exit 3 prints `CARRY: refused reason=<why>` and writes
nothing; that is the normal answer for a round that did not pass, and for a
repo co-review-status.py's owner list leaves out. Exit 1
prints `CARRY: error reason=<why>` for a `gh` failure (a stamp written before
a failed status leaves the fix commit without `success`, which the lander
holds on). A usage error exits 2 before any `gh` call. /co-review treats
every non-zero exit as a line on its run summary, never as a failed run.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    assert spec is not None and spec.loader is not None, f"cannot load {filename}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stamp_mod = _load("co_review_stamp", "co-review-stamp.py")
status_mod = _load("co_review_status", "co-review-status.py")
evidence_mod = _load("co_review_evidence", "co-review-evidence.py")

VERDICTS = ("pass", "pass with suggestions", "blocking")
REFUSED = 3


def run_gh(args, stdin=None):
    """The single subprocess seam; tests replace it."""
    try:
        proc = subprocess.run(
            ["gh", *args], input=stdin, capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def _seam(args, stdin=None):
    # Looked up at call time, so a test that replaces run_gh here reaches the
    # stamp and status modules' calls too.
    return run_gh(args, stdin)


setattr(stamp_mod, "run_gh", _seam)
setattr(status_mod, "run_gh", _seam)


class Refused(Exception):
    pass


def reviewed_status(repo, sha):
    """The latest `co-review` state on `sha`, or None when there is none."""
    out = stamp_mod.gh(
        [
            "api",
            "--paginate",
            f"repos/{repo}/commits/{sha}/statuses",
            "--jq",
            f'[.[] | select(.context == "{status_mod.CONTEXT}")][0].state // empty',
        ]
    )
    # The list is newest first, and --paginate applies the filter per page, so
    # the first non-empty line is the latest status.
    for line in out.splitlines():
        if line.strip():
            return line.strip()
    return None


def compare(repo, base, head):
    out = stamp_mod.gh(
        [
            "api",
            f"repos/{repo}/compare/{base}...{head}",
            "--jq",
            # Drop only the patch text; changed_paths picks the fields, where a
            # test can reach it.
            "{status, ahead_by, behind_by, files: [(.files // [])[] | del(.patch)]}",
        ]
    )
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise stamp_mod.StampError(f"unreadable compare response: {exc}") from exc
    if not isinstance(data, dict):
        raise stamp_mod.StampError("unreadable compare response")
    return data


# Inert prose is an allow-list: a prompt can live anywhere (a script's
# matcher-prompt.md, a plugin's root writing_about_code.md), so a path counts
# only when it is known documentation. A miss costs one more round; a wrong
# "inert" would carry an unreviewed prompt change.
INERT_DIRS = frozenset({"dev_docs", "docs"})  # top-level only
INERT_ROOT_FILES = frozenset({"readme.md", "changelog.md", "contributing.md"})
# Never inert, even inside an allowed directory.
LOADED_DIRS = frozenset(
    {"skills", "commands", "agents", ".claude", ".codex", ".github"}
)
LOADED_NAMES = frozenset(
    {"agents.md", "claude.md", "claude_only.md", "gemini.md", "skill.md"}
)
# GitHub's compare lists at most this many files; a list that long may be cut.
COMPARE_FILE_CAP = 300


def inert_prose(path):
    """True when `path` is prose nothing loads at runtime."""
    parts = path.split("/")
    name = parts[-1].lower()
    if not name.endswith(".md") or name in LOADED_NAMES:
        return False
    if LOADED_DIRS.intersection(p.lower() for p in parts[:-1]):
        return False
    if len(parts) == 1:
        return name in INERT_ROOT_FILES
    return parts[0] in INERT_DIRS


def changed_paths(files):
    """Every path the compare's file entries touch, or None when unreadable.

    A rename lists its old path too, so moving a file out of `skills/` still
    counts as touching `skills/`.
    """
    if not isinstance(files, list):
        return None
    paths = []
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("filename"), str):
            return None
        paths.append(entry["filename"])
        old = entry.get("previous_filename")
        if old is not None:
            if not isinstance(old, str):
                return None
            paths.append(old)
    return paths


def prose_only(files):
    """True when the fix commit's paths are all inert prose.

    Used only to lower --applied-behavioural to 0, never to raise it, so any
    doubt (no list, a list GitHub may have cut short) answers False.
    """
    if not isinstance(files, list) or not files or len(files) >= COMPARE_FILE_CAP:
        return False
    paths = changed_paths(files)
    return paths is not None and all(inert_prose(p) for p in paths)


def require_fix_commit(args, diff):
    if (diff.get("ahead_by"), diff.get("behind_by")) != (1, 0):
        raise Refused(
            f"{args.head[:7]} is not one commit on top of {args.reviewed[:7]}"
            f" (ahead {diff.get('ahead_by')}, behind {diff.get('behind_by')})"
        )


def check(args, record, *, diff=None):
    """Raise Refused with the first condition that does not hold.

    Returns a note when the fix commit's own paths overrode a non-zero
    --applied-behavioural, else None.
    """
    skip = status_mod.owner_skip_reason(args.repo)
    if skip:
        raise Refused(skip)
    if args.verdict == "blocking":
        raise Refused("verdict is blocking")
    if args.applied_blocking:
        raise Refused(f"{args.applied_blocking} applied fix(es) were blocking")
    if args.dropped_blocking:
        raise Refused(f"{args.dropped_blocking} dropped blocking finding(s) unresolved")
    if args.verdict == "pass with suggestions":
        if args.applied_behavioural is None or args.unresolved_high is None:
            if args.findings is not None:
                raise Refused("pass with suggestions needs --applied-behavioural")
            raise Refused(
                "pass with suggestions needs --applied-behavioural and --unresolved-high"
            )
        if args.unresolved_high:
            raise Refused(f"{args.unresolved_high} high finding(s) unresolved")
    if record["next_round"] != "no further round":
        raise Refused(
            f"the round recommends {record['next_round']}. "
            "Retrying with unchanged evidence will be refused again. "
            "Run a new co-review on the fix commit."
        )
    if args.verdict == "pass" and record["unresolved_findings"]:
        raise Refused(f"{record['unresolved_findings']} finding(s) unresolved")
    state = reviewed_status(args.repo, args.reviewed)
    if state != "success":
        raise Refused(
            f"`co-review` on {args.reviewed[:7]} is {state or 'missing'}, not success"
        )
    if diff is None:
        diff = compare(args.repo, args.reviewed, args.head)
    require_fix_commit(args, diff)
    if args.verdict == "pass with suggestions" and args.applied_behavioural:
        # The agent's count can be wrong; the commit's paths cannot. A commit
        # that touches only prose nothing loads changed no behaviour, whatever
        # count was passed. Anything else keeps the count as given.
        if not prose_only(diff.get("files")):
            raise Refused(
                f"{args.applied_behavioural} applied fix(es) changed behaviour"
            )
        return (
            f"--applied-behavioural {args.applied_behavioural} overridden:"
            f" {args.head[:7]} changes only prose nothing loads"
        )
    return None


def eligibility(verdict):
    rule = (
        "no unresolved findings"
        if verdict == "pass"
        else "wording fixes only and no unresolved high findings"
    )
    return (
        f"eligible ({verdict}): {rule}; "
        "no applied blocking fixes, no further round, reviewed success, one fix commit"
    )


def carry(args, record):
    override = check(args, record)
    if override:
        print(f"co-review-carry: note: {override}", file=sys.stderr)
    carried = {**record, "head": args.head, stamp_mod.CARRIED_FROM: args.reviewed}
    stamp_mod.validate_evidence(carried, args.head)
    print(f"co-review-carry: {eligibility(args.verdict)}", file=sys.stderr)
    base_branch = getattr(args, "expect_base_branch", None)
    outcome, _url, warning = stamp_mod.stamp(
        args.repo,
        args.pr,
        args.head,
        args.summary,
        carried,
        expected_head=args.head if getattr(args, "check_current_head", False) else None,
        expected_base_branch=base_branch,
    )
    deferred = record["unresolved_findings"]
    note = f", {deferred} suggestion(s) deferred" if deferred else ""
    try:
        if base_branch is not None:
            stamp_mod.require_pr_head(
                args.repo, args.pr, args.head, expected_base_branch=base_branch
            )
        url = status_mod.post_status(
            args.repo,
            args.head,
            "success",
            f"carried from {args.reviewed[:7]}{note} — {args.summary}",
            args.target_url,
        )
    except (status_mod.StatusError, stamp_mod.StampError) as exc:
        raise stamp_mod.StampError(
            f"stamp {outcome}, status not posted: {exc}"
        ) from exc
    return outcome, url, warning


def derive_counts(args, record, findings):
    """Use the same final decisions for preview and publication."""
    unresolved = evidence_mod.unresolved_findings(findings)
    if len(unresolved) != record["unresolved_findings"]:
        raise ValueError("--findings: unresolved count differs from --evidence")
    args.verdict = evidence_mod.rolled_verdict(findings)
    args.applied_blocking = sum(
        f["disposition"] == "fixed" and f["decoration"] == "blocking" for f in findings
    )
    args.unresolved_high = sum(f["verdict"] == "high" for f in unresolved)
    args.dropped_blocking = sum(
        f["disposition"] == "dropped" and f["decoration"] == "blocking"
        for f in unresolved
    )


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--pr", required=True, type=int)
    p.add_argument(
        "--reviewed",
        required=True,
        help=f"{stamp_mod.FULL_SHA_HELP} of the reviewed head",
    )
    p.add_argument(
        "--head", required=True, help=f"{stamp_mod.FULL_SHA_HELP} of the fix commit"
    )
    p.add_argument("--findings", type=Path, help="saved final-findings.json array")
    p.add_argument("--verdict", choices=VERDICTS)
    p.add_argument("--applied-blocking", type=int)
    p.add_argument(
        "--applied-behavioural",
        type=int,
        help="applied fixes that change behaviour, prompt text included",
    )
    p.add_argument("--unresolved-high", type=int, help="high findings left unresolved")
    p.add_argument(
        "--evidence",
        required=True,
        help=f"Reviewed round's evidence JSON file. {stamp_mod.EVIDENCE_ENUM_HELP}",
    )
    p.add_argument("--summary", required=True, help="the stamp's one line")
    p.add_argument(
        "--check-current-head",
        action="store_true",
        help="require the fix commit to still head the PR",
    )
    p.add_argument("--target-url", help="where the status links to, e.g. the PR")
    p.add_argument("--expect-base-branch", help="require the pinned PR base branch")
    args = p.parse_args(argv)
    args.dropped_blocking = 0
    if args.findings is None:
        if args.verdict is None or args.applied_blocking is None:
            p.error("provide --findings or both --verdict and --applied-blocking")
    elif any(
        value is not None
        for value in (args.verdict, args.applied_blocking, args.unresolved_high)
    ):
        p.error(
            "--findings cannot be combined with --verdict, --applied-blocking or --unresolved-high"
        )
    for name in ("reviewed", "head"):
        if not stamp_mod.SHA_RE.match(getattr(args, name)):
            p.error(f"--{name} must be a full 40-character lowercase hex sha")
    if args.reviewed == args.head:
        p.error("--head must be the fix commit, not the reviewed head")
    if "/" not in args.repo:
        p.error("--repo must be owner/name")
    for name in ("applied_blocking", "applied_behavioural", "unresolved_high"):
        value = getattr(args, name)
        if value is not None and value < 0:
            p.error(f"--{name.replace('_', '-')} must not be negative")
    if not args.summary.strip():
        p.error("--summary must not be empty")
    if args.expect_base_branch is not None and not args.expect_base_branch.strip():
        p.error("--expect-base-branch must not be empty")
    try:
        with open(args.evidence, encoding="utf-8") as fh:
            args.record = stamp_mod.validate_evidence(json.load(fh), args.reviewed)
    except (OSError, ValueError) as exc:
        p.error(f"--evidence: {exc}")
    if stamp_mod.CARRIED_FROM in args.record:
        p.error("--evidence: a carried record cannot be carried again")
    if args.findings is not None:
        try:
            findings = evidence_mod.validate_findings(
                evidence_mod.read_build_input(args.findings), final=True
            )
        except (OSError, ValueError) as exc:
            p.error(f"--findings: {exc}")
        try:
            derive_counts(args, args.record, findings)
        except ValueError as exc:
            p.error(str(exc))
    return args


def main(argv=None):
    args = parse_args(argv)
    try:
        outcome, url, warning = carry(args, args.record)
    except Refused as exc:
        print(f"CARRY: refused reason={exc}")
        return REFUSED
    except stamp_mod.StampError as exc:
        print(f"CARRY: error reason={exc}")
        return 1
    print(
        f"CARRY: carried from={args.reviewed[:7]} to={args.head[:7]}"
        f" stamp={outcome} status={url}"
    )
    if warning:
        print(f"co-review-carry: warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
