#!/usr/bin/env python3
"""Verify `purely` commits: replay each one's commands and compare trees.

A `purely` commit declares, in its message, the commands that produced it: a
line `purely:` followed by one fenced block. This replays that block on the
commit's parent and fails unless the result is exactly the commit's tree.
Same format as Betterment's `coach` CLI. Design:
dev_docs/designs/2026-12-04-purely-commits.md

Usage:
  python3 scripts/purely-verify.py --base-ref <ref> [--head <ref>]

For each commit in merge-base(base, head)..head, oldest first, whose message has
a line starting `purely:`:
  1. add a detached worktree at its parent, under the directory
     scripts/work-tmp.sh prints;
  2. run the block with `bash -eo pipefail` from that worktree's root;
  3. `git add -A` (so .gitignore is respected), `git write-tree`, and compare
     with the commit's tree;
  4. remove the worktree.

Output, one line per `purely` commit, then a summary:
  PURELY: ok <sha>
  PURELY: mismatch <sha> paths=<p1,p2>
  PURELY: error <sha> reason=<why>
  PURELY: pass|fail count=<n>
Exit 0 only when every `purely` commit is ok, including when there are none;
1 otherwise; 2 on a usage error or an unresolvable ref. A commit that claims
`purely` and cannot be checked (no fence, two blocks, a merge commit, a command
that fails) is an error, never a skip: the check fails closed.

The block is executed as shell. Run this only on commits you would run the
code of: CI runs it for same-repo PRs only.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

# Run from a workflow-skills checkout: it uses that repo's scripts/work-tmp.sh.
WORK_TMP = Path(__file__).resolve().parents[4] / "scripts" / "work-tmp.sh"
# A recipe that hangs must not hold CI for GitHub's 6-hour default.
COMMAND_TIMEOUT = 600

MARKER = re.compile(r"^purely:(.*)$")
FENCE = re.compile(r"^(```+|~~~+)")


class Malformed(Exception):
    pass


def git(*args: str, cwd: Optional[Path] = None, check: bool = True) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def parse_block(message: str) -> Optional[str]:
    """The command block, None if the message claims no `purely`.

    Raises Malformed when it claims one that cannot be read unambiguously.
    """
    lines = message.splitlines()
    markers = [i for i, line in enumerate(lines) if MARKER.match(line.rstrip())]
    if not markers:
        return None
    if len(markers) > 1:
        raise Malformed("more than one purely: line")
    start = markers[0]
    rest = MARKER.match(lines[start].rstrip())
    if rest is not None and rest.group(1).strip():
        raise Malformed("text after purely: on the same line")
    i = start + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    opener = FENCE.match(lines[i]) if i < len(lines) else None
    if opener is None:
        raise Malformed("no fenced block after purely:")
    fence = opener.group(1)
    body: List[str] = []
    i += 1
    while i < len(lines) and lines[i].rstrip() != fence:
        body.append(lines[i])
        i += 1
    if i == len(lines):
        raise Malformed("unclosed fenced block")
    if any(FENCE.match(line) for line in lines[:start] + lines[i + 1 :]):
        raise Malformed("more than one fenced block")
    if not "".join(body).strip():
        raise Malformed("empty command block")
    return "\n".join(body) + "\n"


def work_dir(repo: Path) -> Path:
    out = subprocess.run(
        ["bash", str(WORK_TMP), "--sub", "purely-verify"],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if out.returncode != 0:
        raise RuntimeError(f"work-tmp.sh: {out.stderr.strip()}")
    return Path(tempfile.mkdtemp(dir=out.stdout.strip()))


def replay(repo: Path, sha: str, parent: str, block: str) -> Tuple[str, str]:
    """('ok'|'mismatch'|'error', detail) for one commit."""
    scratch = work_dir(repo)
    tree_dir = scratch / "tree"
    try:
        git("worktree", "add", "--detach", "--quiet", str(tree_dir), parent, cwd=repo)
        try:
            run = subprocess.run(
                ["bash", "-eo", "pipefail", "-c", block],
                cwd=tree_dir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=COMMAND_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return "error", f"command timed out after {COMMAND_TIMEOUT}s"
        if run.returncode != 0:
            tail = "\n".join(run.stdout.splitlines()[-20:])
            if tail:
                print(f"--- output of {sha[:12]}'s block ---\n{tail}", file=sys.stderr)
            return "error", f"command exited {run.returncode}"
        git("add", "-A", cwd=tree_dir)
        got = git("write-tree", cwd=tree_dir).strip()
        want = git("rev-parse", f"{sha}^{{tree}}", cwd=repo).strip()
        if got == want:
            return "ok", ""
        paths = git("diff-tree", "-r", "--name-only", want, got, cwd=repo).split()
        return "mismatch", ",".join(paths)
    finally:
        git("worktree", "remove", "--force", str(tree_dir), cwd=repo, check=False)
        git("worktree", "prune", cwd=repo, check=False)
        shutil.rmtree(scratch, ignore_errors=True)


def verify(repo: Path, base: str, head: str) -> int:
    merge_base = git("merge-base", base, head, cwd=repo).strip()
    rows = git(
        "rev-list", "--reverse", "--parents", f"{merge_base}..{head}", cwd=repo
    ).splitlines()
    count = 0
    failed = False
    for row in rows:
        sha, *parents = row.split()
        message = git("log", "-1", "--format=%B", sha, cwd=repo)
        try:
            block = parse_block(message)
        except Malformed as exc:
            count += 1
            failed = True
            print(f"PURELY: error {sha} reason={exc}")
            continue
        if block is None:
            continue
        count += 1
        if len(parents) != 1:
            failed = True
            reason = "merge commit" if parents else "root commit"
            print(f"PURELY: error {sha} reason={reason} cannot be purely")
            continue
        try:
            verdict, detail = replay(repo, sha, parents[0], block)
        except RuntimeError as exc:
            verdict, detail = "error", str(exc).replace("\n", " ")
        if verdict == "ok":
            print(f"PURELY: ok {sha}")
        elif verdict == "mismatch":
            failed = True
            print(f"PURELY: mismatch {sha} paths={detail}")
        else:
            failed = True
            print(f"PURELY: error {sha} reason={detail}")
    print(f"PURELY: {'fail' if failed else 'pass'} count={count}")
    return 1 if failed else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--repo", default=".", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    for ref in (args.base_ref, args.head):
        if (
            git(
                "rev-parse",
                "--verify",
                "--quiet",
                f"{ref}^{{commit}}",
                cwd=repo,
                check=False,
            )
            == ""
        ):
            print(f"purely-verify: cannot resolve {ref}", file=sys.stderr)
            return 2
    return verify(repo, args.base_ref, args.head)


if __name__ == "__main__":
    sys.exit(main())
