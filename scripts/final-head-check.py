#!/usr/bin/env python3
"""Say whether a co-review round has seen a pull request's current head.

/deliver-task bounds co-review at two rounds, and a fix pushed after the last
round lands on a head no reviewer has read, which is how a write guard's
most security-relevant change can ship unreviewed. This script is the hand-off's
check for that case. It reads the co-review stamp comments and compares the
head each names with the PR's head: a stamp names the head its round reviewed,
or, after co-review-carry.py, the fix commit a passing round's verdict was
carried to. Either way the head counts as seen.

Whose stamps count is co-review-evidence.py's rule (this account's and the
repo owner's), loaded from there so the two cannot drift.

Usage:
  python3 scripts/final-head-check.py --repo <owner/name> --pr <n> \
    [--head <40-hex sha>] [--body-file <path>]

--head defaults to the PR's headRefOid. --body-file rewrites that file in
place: the merge-blocker block is put at the top when the head is not
reviewed, and any earlier block is removed when it is, so re-running the
check on a later head never leaves a stale marker behind.

Output, one fact per line:
  HEAD: reviewed sha=<sha> [carried_from=<sha>]
  HEAD: not reviewed sha=<sha> last_reviewed=<sha|none>
  MARKER: final head not reviewed: <sha>
  GUARDED: <path>      (a guard or hook file among the unreviewed changes:
                        GUARDED_GLOBS, or a script hooks/hooks.json wires in.
                        Other code those scripts load is not followed: a
                        change only there gets the MARKER but no GUARDED
                        line)
  GUARDED: unknown    (no reviewed head is an ancestor of this one, or the
                        local clone lacks a commit needed to diff)

Exit 0: reviewed. Exit 3: not reviewed. Exit 1: a gh failure, so no verdict;
the body file is left untouched. Exit 2: usage error.
"""

from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import re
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


evidence = _load("co_review_evidence", "co-review-evidence.py")
stamp = evidence.stamp

NOT_REVIEWED = 3
HEAD_RE = re.compile(r"head=([0-9a-f]{40})")
BLOCK_OPEN = "<!-- final-head-check -->"
BLOCK_CLOSE = "<!-- /final-head-check -->"
BLOCK_RE = re.compile(
    re.escape(BLOCK_OPEN) + r".*?" + re.escape(BLOCK_CLOSE) + r"\n*", re.DOTALL
)
# Guard and hook code: a fix there that no reviewer saw costs the most, so
# deliver-task allows one extra round scoped to these. The static globs are
# joined by every script the reviewed repo's own hooks/hooks.json wires in.
# bash_command.py is named because the Bash guards parse every command with it.
GUARDED_GLOBS = ("scripts/guard-*.py", "hooks/*", "scripts/bash_command.py")
HOOKS_JSON = "hooks/hooks.json"
HOOK_SCRIPT_RE = re.compile(r"\bscripts/[\w./-]+")


def pr_head(repo, pr):
    out = stamp.gh(["pr", "view", str(pr), "-R", repo, "--json", "headRefOid"])
    try:
        head = json.loads(out)["headRefOid"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise stamp.StampError(f"unreadable PR head: {exc}") from exc
    if not stamp.SHA_RE.match(head or ""):
        raise stamp.StampError(f"unreadable PR head: {head!r}")
    return head


def stamped_heads(repo, pr):
    """(comment id, head, carried_from) for every trusted stamp, oldest first."""
    found = []
    for login in evidence.trusted_logins(repo):
        for c in stamp.own_stamps(repo, pr, login):
            body = c.get("body") or ""
            first = body.lstrip().splitlines()[0] if body.strip() else ""
            match = HEAD_RE.search(first)
            if not match:
                continue
            carried = None
            try:
                record = stamp.parse_evidence(body)
            except ValueError:
                record = None
            if isinstance(record, dict):
                carried = record.get(stamp.CARRIED_FROM)
            found.append((c["id"], match.group(1), carried))
    found.sort(key=lambda t: t[0])
    return found


def _git(*args):
    try:
        proc = subprocess.run(
            ["git", *args], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def nearest_reviewed(heads, head):
    """The stamped head fewest commits behind `head`, among its ancestors.

    A login re-stamps one comment, so comment order says when a stamp was
    first written, not which round came last. Ancestry does say: the unreviewed
    work is what sits on top of the closest head a round saw. None when no
    stamped head is an ancestor, or this clone lacks the commits to tell.
    """
    best = None
    for sha in dict.fromkeys(heads):
        count = _git("rev-list", "--count", f"{sha}..{head}")
        if count is None or _git("merge-base", "--is-ancestor", sha, head) is None:
            continue
        n = int(count.strip())
        if best is None or n < best[0]:
            best = (n, sha)
    return best[1] if best else None


def hook_scripts(head):
    """Scripts the repo's hooks/hooks.json wires in at `head`.

    Read from the reviewed repo at `head`, never from beside this script: that
    copy is the installed plugin's, not the repo under review. Read at `head`
    so a hook wired in by the unreviewed commits counts too. No file, or one
    git cannot show, adds nothing and leaves the static globs.
    """
    text = _git("show", f"{head}:{HOOKS_JSON}")
    return set(HOOK_SCRIPT_RE.findall(text)) if text else set()


def guarded_paths(last, head):
    """Guard/hook files changed since `last`, or None when git cannot say."""
    if last is None:
        return None
    out = _git("diff", "--name-only", last, head)
    if out is None:
        return None
    hooks = hook_scripts(head)
    return [
        p
        for p in out.splitlines()
        if p in hooks or any(fnmatch.fnmatch(p, g) for g in GUARDED_GLOBS)
    ]


def marker_line(head):
    return f"final head not reviewed: {head}"


def block(head, last):
    seen = f"`{last[:7]}`" if last else "none"
    return (
        f"{BLOCK_OPEN}\n"
        f"> **Merge blocker — {marker_line(head)}**\n"
        f"> No co-review round has seen this head; the last reviewed head is "
        f"{seen}. Run another round on it before merging.\n"
        f"{BLOCK_CLOSE}\n\n"
    )


def rewrite_body(text, head, last, reviewed):
    text = BLOCK_RE.sub("", text)
    return text if reviewed else block(head, last) + text


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--head", help="40-hex head; defaults to the PR's headRefOid")
    p.add_argument("--body-file", help="PR body file to mark or unmark in place")
    args = p.parse_args(argv)
    if "/" not in args.repo:
        p.error("--repo must be owner/name")
    if args.head is not None and not stamp.SHA_RE.match(args.head):
        p.error("--head must be a full 40-character lowercase hex sha")
    body_path = Path(args.body_file) if args.body_file else None
    if body_path is not None and not body_path.is_file():
        p.error(f"--body-file {args.body_file} is not a file")

    try:
        head = args.head or pr_head(args.repo, args.pr)
        stamps = stamped_heads(args.repo, args.pr)
    except stamp.StampError as exc:
        print(f"HEAD: unknown reason={exc}")
        return 1

    match = [s for s in stamps if s[1] == head]
    reviewed = bool(match)
    # `ancestor` is what the unreviewed diff is read from. A stamped head that
    # is not an ancestor (the branch was rebased or force-pushed) is still
    # named, but a diff against it would also list whatever the rebase pulled
    # in from the base, so it is never diffed.
    ancestor = last = None
    if not reviewed and stamps:
        ancestor = nearest_reviewed([s[1] for s in stamps], head)
        last = ancestor or stamps[-1][1]

    if reviewed:
        carried = match[-1][2]
        extra = f" carried_from={carried}" if carried else ""
        print(f"HEAD: reviewed sha={head}{extra}")
    else:
        print(f"HEAD: not reviewed sha={head} last_reviewed={last or 'none'}")
        print(f"MARKER: {marker_line(head)}")
        paths = guarded_paths(ancestor, head)
        if paths is None:
            print("GUARDED: unknown")
        for path in paths or []:
            print(f"GUARDED: {path}")

    if body_path is not None:
        text = body_path.read_text(encoding="utf-8")
        new = rewrite_body(text, head, last, reviewed)
        if new != text:
            tmp = body_path.with_name(body_path.name + ".tmp")
            tmp.write_text(new, encoding="utf-8")
            tmp.replace(body_path)

    return 0 if reviewed else NOT_REVIEWED


if __name__ == "__main__":
    sys.exit(main())
