#!/usr/bin/env python3
"""Print the co-review evidence record for one head of a pull request.

The record is what the merge lander demotes on: unresolved findings, open
verification items, consult-decided calls with their confidence and kind, and
the next-round recommendation. co-review writes it into its stamp comment with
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
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "co_review_stamp", Path(__file__).resolve().parent / "co-review-stamp.py"
)
assert _SPEC is not None and _SPEC.loader is not None
stamp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(stamp)

ABSENT = 3


def trusted_logins(repo):
    """Whose stamps count: this account's, then the repo owner's.

    The owner runs co-review on some machines while a bot account lands on
    others, so a round's stamp may carry either login (#1664). An org owns no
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


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--head", required=True, help="the 40-hex head to read evidence for")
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
