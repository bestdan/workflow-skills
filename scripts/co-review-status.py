#!/usr/bin/env python3
"""Post the `co-review` commit status on the head a co-review round reviewed.

The status is what binds a co-review verdict to one exact commit. It is a
commit status with context `co-review`, posted on the head SHA the round read
(step 3's `headRefOid`), never as a review of co-review's own fix commit. A
later push leaves the new head without the status, so a required `co-review`
check goes back to waiting until a run reviews that head too. The one marked
exception is co-review-carry.py, which carries a passing round's `success` to
its fix commit with a description saying so. The merge lander reads the
status as "review-complete on this SHA".

Usage:
  python3 scripts/co-review-status.py --repo <owner/name> --sha <40-hex> \
    (--from-run <id> [--dir <record-dir>] |
     --state pending|failure --description "<text>") [--target-url <url>]

On success prints exactly one line, `STATUS: <state> sha=<short> url=<url>`,
and exits 0. `<url>` is the status's `target_url` when one was given, else the
API URL of the status itself. A `gh` failure prints `STATUS: error sha=<short>
reason=<reason>` and exits 1. A usage error (including a SHA that is not 40
lowercase hex) exits 2 before any `gh` call. /co-review treats exit 1 and 2 as
a warning on its run summary, never as a failed run.

`WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS`, a comma-separated list of GitHub
owners, limits the status to repos those owners hold. Unset or empty, it is
posted everywhere. For a repo outside the list the script prints `STATUS:
skipped sha=<short> reason=<reason>`, makes no `gh` call, and exits 3: a repo
whose merges the lander never gates gets a check nobody reads, and on a repo
someone else owns it is noise on every PR.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CONTEXT = "co-review"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# GitHub rejects a status description longer than 140 characters.
DESCRIPTION_MAX = 140
OWNERS_ENV = "WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS"
SKIPPED = 3


class StatusError(Exception):
    pass


def run_gh(args, stdin=None):
    """The single subprocess seam; tests replace it."""
    try:
        proc = subprocess.run(
            ["gh", *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def clip(description):
    line = " ".join(description.split())
    if len(line) <= DESCRIPTION_MAX:
        return line
    return line[: DESCRIPTION_MAX - 1] + "…"


def owner_skip_reason(repo, environ=None):
    """Why `repo` gets no status under OWNERS_ENV, or None when it gets one."""
    raw = (os.environ if environ is None else environ).get(OWNERS_ENV, "")
    owners = {o.strip().lower() for o in raw.split(",") if o.strip()}
    owner = repo.split("/", 1)[0]
    if not owners or owner.lower() in owners:
        return None
    return f"owner {owner} is not in {OWNERS_ENV}"


def post_status(repo, sha, state, description, target_url=None):
    payload = {"state": state, "context": CONTEXT, "description": clip(description)}
    if target_url:
        payload["target_url"] = target_url
    args = ["api", "--method", "POST", f"repos/{repo}/statuses/{sha}", "--input", "-"]
    code, out, err = run_gh(args, stdin=json.dumps(payload))
    if code != 0:
        detail = (err or out).strip().splitlines()
        raise StatusError(
            f"gh api failed (rc {code})" + (f": {detail[-1]}" if detail else "")
        )
    try:
        body = json.loads(out)
    except json.JSONDecodeError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return body.get("target_url") or body.get("url") or ""


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--sha", required=True, help="the 40-hex head the round reviewed")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--state", choices=("pending", "failure"))
    source.add_argument(
        "--from-run", help="derive the terminal status from saved decisions"
    )
    p.add_argument("--dir", type=Path, help="directory containing saved run decisions")
    p.add_argument(
        "--description", help="one human-readable line for an explicit state"
    )
    p.add_argument("--target-url", help="where the status links to, e.g. the PR")
    args = p.parse_args(argv)
    if not SHA_RE.match(args.sha):
        p.error("--sha must be a full 40-character lowercase hex sha")
    if "/" not in args.repo:
        p.error("--repo must be owner/name")
    if args.state and (not args.description or not args.description.strip()):
        p.error("--state needs a non-empty --description")
    if args.from_run is not None and args.description is not None:
        p.error("--from-run derives its description")
    if args.state and args.dir is not None:
        p.error("--dir needs --from-run")
    return args


def post_saved_status(args):
    # Load lazily: record-inputs also loads carry, which imports this module.
    spec = importlib.util.spec_from_file_location(
        "co_review_record_inputs",
        Path(__file__).with_name("co-review-record-inputs.py"),
    )
    assert spec is not None and spec.loader is not None
    inputs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inputs)
    try:
        with inputs.status_from_run(
            args.dir or inputs.DEFAULT_DIR, args.from_run, args.repo, args.sha
        ) as result:
            state = result["state"]
            url = post_status(
                args.repo, args.sha, state, result["description"], args.target_url
            )
            return state, url
    except (inputs.InputError, ValueError, OSError, KeyError, TypeError) as exc:
        raise StatusError(f"saved run: {exc}") from exc


def main(argv=None):
    args = parse_args(argv)
    short = args.sha[:7]
    skip = owner_skip_reason(args.repo)
    if skip:
        print(f"STATUS: skipped sha={short} reason={skip}")
        return SKIPPED
    try:
        if args.from_run is not None:
            state, url = post_saved_status(args)
        else:
            state = args.state
            url = post_status(
                args.repo, args.sha, state, args.description, args.target_url
            )
    except StatusError as exc:
        print(f"STATUS: error sha={short} reason={exc}")
        return 1
    print(f"STATUS: {state} sha={short} url={url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
