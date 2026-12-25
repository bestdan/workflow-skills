#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Flush a redacted copy of this machine's co-review ledger to a shared repo.

Each machine writes only its own files in the git repo named by
CO_REVIEW_LEDGER_REMOTE: ledgers/<host>.jsonl, whose union /co-review-stats
reads, and trial/<host>.jsonl, the repo-access trial's grading rows
(~/.claude/co-review/trial-repo-access.jsonl) and grading manifests
(~/.claude/co-review-trial/gradings/*/manifest.json), redacted through their
own allowlists, for the owner's trial analysis. Nothing in a review reads
either. The design, why each rule below exists, and the trial file's record
shapes are in dev_docs/designs/2026-10-18-co-review-ledger-sync.md.

It prints receipt lines and nothing else: never git's output, which can carry
the remote URL, and never ledger contents. That silence is the firewall.
--push and --pull always exit 0, so no flush caller can fail because of it;
--check exits 0 for PASS (including sync off) and 1 for WARN. A failure's reason is one
of a fixed set: unreachable, clone failed, push rejected twice, another flush
is running, git failed, ledger unreadable, internal error.

Usage:
  uv run scripts/co-review-ledger-sync.py --push    # send this machine's new runs
  uv run scripts/co-review-ledger-sync.py --push --detach  # the SessionEnd hook:
      # print nothing, return at once, receipt in ~/.claude/co-review/last-push.log
  uv run scripts/co-review-ledger-sync.py --pull    # --push, then fetch every host's file
  uv run scripts/co-review-ledger-sync.py --check   # one /doctor line

Environment:
  CO_REVIEW_LEDGER_REMOTE  the shared repo; unset means sync is off.
  CO_REVIEW_HOST           this machine's host name (default: the hostname).
  CO_REVIEW_SYNC_LOCK_TIMEOUT  seconds to wait for another flush (default 30).

--dir moves ~/.claude/co-review (the ledger, the trial rows, the clone, and the
lock), and --trial-dir the trial's home (default: co-review-trial beside --dir),
for tests.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from select import select as wait_readable
from typing import Callable, Dict, List, Optional, Set, Tuple

DEFAULT_DIR = Path.home() / ".claude" / "co-review"
BRANCH = "main"
UPSTREAM = f"refs/remotes/origin/{BRANCH}"
NETWORK_TIMEOUT_S = 120
LAST_PUSH_LOG = "last-push.log"
REBUILD = "co-review-rebuild"
# How long the SessionEnd hook, whose budget is 1.5 s, waits for the flush to
# leave the session's cgroup, and the longest a flush may then live.
LEAVE_WAIT_S = 1.0
SCOPE_MAX_S = 600
Key = Tuple[str, str]

# The allowlist. A field reaches the shared repo only by being named here, so a
# field added to the ledger later stays local until someone adds it on purpose.
RUN_FIELDS = (
    "type", "schema", "run_id", "host", "ts", "repo", "mode", "diff_lines",
    "co_review_version", "coordinator_model", "reconciler_model",
    "prereqs_ready_at",
)  # fmt: skip
REVIEWER_FIELDS = (
    "name", "disposition", "model", "duration_s", "ready_at", "ready_disposition",
)  # fmt: skip
FINDING_FIELDS = ("type", "run_id", "host", "sources", "human_corroborated", "verdict")

# The trial's allowlists, for trial/<host>.jsonl. A row's `reason` is left out
# on purpose: an export failure's reason carries the snapshot exporter's stderr,
# which can name repo files. Finding text, `file`, `line`, `seed`, a manifest's
# `capture` and packet digests stay on the host too, and appendix rows are
# dropped whole. The record shapes are documented in the ledger-sync design.
TRIAL_ROW_FIELDS = (
    "schema", "trial_version", "host", "run_id", "grading_id", "packet",
    "target", "dispatch_index", "status", "pair_keys", "source_contexts",
    "sources", "verdict", "omitted_path", "base_matches_live",
    "diff_no_output", "recovered", "graded_at", "usage_attempt",
    "grader_input_tokens", "grader_output_tokens", "matcher_input_tokens",
    "matcher_output_tokens", "grader_cli_version",
)  # fmt: skip
TRIAL_MANIFEST_FIELDS = (
    "schema", "trial_version", "host", "run_id", "grading_id",
    "grader_model", "matcher_model", "reconciler_model",
)  # fmt: skip
TRIAL_ENROLLED_FIELDS = ("reviewer", "label", "pair_key")
TRIAL_PAIR_KEY_FIELDS = ("trial_version", "host", "run_id", "reviewer")
TRIAL_RUN_FIELDS = (
    "dispatch_index", "packet", "target", "labels", "labels_with_findings",
    "contexts",
)  # fmt: skip
# Fields whose value is a {label: arm} map, a {reviewer: pair_key} map, or a
# list of labels; every other allowlisted field must hold a JSON scalar.
TRIAL_CONTEXT_FIELDS = ("source_contexts", "contexts")
TRIAL_LABEL_LIST_FIELDS = (
    "sources",
    "diff_no_output",
    "labels",
    "labels_with_findings",
)
TRIAL_ARMS = ("diff", "repo", None)
TRIAL_ROWS = "trial-repo-access.jsonl"


# Git's and ssh's stderr when the host answered but turned the credentials
# down, which --check reports apart from a host it never reached. GitHub
# answers a repository the credentials cannot see and one that does not exist
# alike with "Repository not found", so the message names both.
AUTH_REFUSED = (
    "Permission denied (publickey",
    "Authentication failed",
    "could not read Username",
    "Repository not found",
    "The requested URL returned error: 401",
    "The requested URL returned error: 403",
)


class SyncError(Exception):
    """A failure whose message is one of the fixed receipt reasons."""


def say(line: str) -> None:
    print(f"ledger sync: {line}")


def resolve_host() -> str:
    return os.environ.get("CO_REVIEW_HOST") or socket.gethostname()


def file_name(host: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", host) + ".jsonl"


# --- git ---------------------------------------------------------------------


def git_env() -> Dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    # attempt() tells a rejected push from an unreachable remote by git's
    # English stderr, so a localized git must not translate it.
    env["LC_ALL"] = "C"
    if "GIT_SSH_COMMAND" not in env and "GIT_SSH" not in env:
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    return env


def git(repo: Path, *args: str, network: bool = False) -> subprocess.CompletedProcess:
    # Hooks and signing come from the user's config and could refuse or prompt
    # for a commit to main; this repo is ours alone, so neither applies.
    cmd = [
        "git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
        "-c", "commit.gpgsign=false", *args,
    ]  # fmt: skip
    try:
        return subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=git_env(),
            timeout=NETWORK_TIMEOUT_S if network else None,
        )
    except subprocess.TimeoutExpired:
        raise SyncError("unreachable")
    except OSError:
        raise SyncError("git failed")


def ok(repo: Path, *args: str) -> bool:
    return git(repo, *args).returncode == 0


def must(repo: Path, *args: str) -> str:
    proc = git(repo, *args)
    if proc.returncode != 0:
        raise SyncError("git failed")
    return proc.stdout


def rev(repo: Path, ref: str) -> Optional[str]:
    proc = git(repo, "rev-parse", "--verify", "-q", ref)
    return proc.stdout.strip() if proc.returncode == 0 else None


# --- the clone is disposable ---------------------------------------------------


def usable(clone: Path, remote: str) -> bool:
    """True when the clone can be used as-is (after a local reset)."""
    if not (clone / ".git").is_dir():
        return False
    top = git(clone, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != clone.resolve():
        return False
    gitdir = clone / ".git"
    for marker in ("rebase-merge", "rebase-apply", "MERGE_HEAD", REBUILD):
        if (gitdir / marker).exists():
            return False
    # A clone of some other remote is treated as unusable and recloned rather
    # than repointed: repointing would keep that remote's history, and the
    # flush's resets would then act on rows that were never this remote's.
    url = git(clone, "config", "--get", "remote.origin.url")
    if url.returncode != 0 or url.stdout.strip() != remote:
        return False
    if git(clone, "symbolic-ref", "HEAD").stdout.strip() != f"refs/heads/{BRANCH}":
        return False
    # A local commit with no upstream is a first push that never landed. There
    # is nothing to reset it onto, so start over instead of building on it.
    if rev(clone, "HEAD") and not rev(clone, "@{u}"):
        return False
    return True


def discard(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def mark_for_rebuild(clone: Path) -> None:
    """Have the next flush reclone, leaving this copy readable until it has."""
    try:
        (clone / ".git" / REBUILD).touch()
    except OSError:
        pass  # No .git directory, so usable() already refuses it.


def retired(clone: Path) -> Path:
    """Where the old clone sits while its replacement is renamed into place."""
    return clone.with_name(clone.name + ".old")


def fresh_clone(clone: Path, tmp: Path, remote: str) -> None:
    """Clone into tmp and swap it into place only once it succeeded.

    The old clone stays until then, so a flush killed or failing partway leaves
    the last good copy. ensure_clone() undoes a kill between the two renames.

    init + fetch rather than `git clone -b main`: git before 2.45 refuses
    `clone -b main` of an empty remote, and an empty remote is a supported
    first state. The result is the same pinned-to-main clone either way.
    """
    discard(tmp)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["git", "init", "-q", "-b", BRANCH, str(tmp)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=git_env(),
    )
    try:
        if proc.returncode != 0:
            raise SyncError("clone failed")
        if not ok(tmp, "remote", "add", "origin", remote):
            raise SyncError("clone failed")
        if git(tmp, "fetch", "-q", "--prune", "origin", network=True).returncode:
            raise SyncError("unreachable")
        if rev(tmp, UPSTREAM):
            must(tmp, "reset", "-q", "--hard", UPSTREAM)
        elif must(tmp, "for-each-ref", "refs/remotes/origin").strip():
            # The remote has branches but no main: never invent one beside them.
            raise SyncError("clone failed")
        must(tmp, "config", f"branch.{BRANCH}.remote", "origin")
        must(tmp, "config", f"branch.{BRANCH}.merge", f"refs/heads/{BRANCH}")
    except SyncError:
        discard(tmp)
        raise
    old = retired(clone)
    discard(old)
    if clone.exists():
        clone.rename(old)
    tmp.rename(clone)
    discard(old)


def ensure_clone(clone: Path, tmp: Path, remote: str) -> None:
    if retired(clone).exists() and not clone.exists():
        retired(clone).rename(clone)
    if not usable(clone, remote):
        fresh_clone(clone, tmp, remote)
        return
    # A dirty tree is reset with no network; unpushed commits are left for
    # attempt(), whose reset onto @{u} drops them once their rows are reselected.
    if rev(clone, "HEAD"):
        must(clone, "reset", "-q", "--hard")
    must(clone, "clean", "-q", "-fdx")


def fetch(clone: Path, tmp: Path, remote: str) -> None:
    """Fetch, and start over when the remote's history was rewritten."""
    before = rev(clone, UPSTREAM)
    if git(clone, "fetch", "-q", "--prune", "origin", network=True).returncode:
        raise SyncError("unreachable")
    after = rev(clone, UPSTREAM)
    # Rewritten means the upstream we last saw is not in the new history. A
    # remote that merely moved ahead (another host pushed) passes this check.
    if before and (
        not after or not ok(clone, "merge-base", "--is-ancestor", before, after)
    ):
        fresh_clone(clone, tmp, remote)


# --- the local ledger ------------------------------------------------------------


def read_blocks(ledger: Path) -> List[Tuple[Key, List[dict]]]:
    """Every complete run block in the ledger, read under a shared lock."""
    try:
        fh = ledger.open("r", encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError:
        raise SyncError("ledger unreadable")
    with fh:
        fcntl.flock(fh, fcntl.LOCK_SH)
        text = fh.read()
    blocks: List[Tuple[Key, List[dict]]] = []
    current: Optional[List[Tuple[str, Optional[dict]]]] = None

    def close(block) -> None:
        # A block with a torn or unparseable line is skipped whole, never
        # trimmed: a partial run must not be copied and then count as flushed.
        if not block or any(
            rec is None or not raw.endswith("\n") for raw, rec in block
        ):
            return
        head = block[0][1]
        blocks.append(((str(head["host"]), str(head["run_id"])), [r for _, r in block]))

    for raw in text.splitlines(keepends=True):
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
            if not isinstance(rec, dict):
                rec = None
        except ValueError:
            rec = None
        if rec is not None and rec.get("type") == "run":
            close(current)
            ok_key = isinstance(rec.get("run_id"), str) and isinstance(
                rec.get("host"), str
            )
            current = [(raw, rec)] if ok_key else None
        elif current is not None:
            current.append((raw, rec))
    close(current)
    return blocks


def redact(rec: dict) -> Optional[dict]:
    if rec.get("type") == "run":
        out = {k: rec[k] for k in RUN_FIELDS if k in rec}
        reviewers = rec.get("reviewers")
        if isinstance(reviewers, list):
            out["reviewers"] = [
                {k: r[k] for k in REVIEWER_FIELDS if k in r}
                for r in reviewers
                if isinstance(r, dict)
            ]
        return out
    if rec.get("type") == "finding":
        return {k: rec[k] for k in FINDING_FIELDS if k in rec}
    return None


def keys_of(text: str) -> Set[Key]:
    keys: Set[Key] = set()
    for raw in text.splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("type") == "run":
            keys.add((str(rec.get("host")), str(rec.get("run_id"))))
    return keys


def select_runs(blocks, pushed: str) -> Tuple[int, List[dict]]:
    """(runs, redacted records) for the blocks `pushed` does not already hold."""
    have = keys_of(pushed)
    runs = 0
    lines: List[dict] = []
    for key, recs in blocks:
        if key in have:
            continue
        have.add(key)
        runs += 1
        lines.extend(r for r in (redact(x) for x in recs) if r is not None)
    return runs, lines


# --- the trial's grading data ------------------------------------------------------


def _scalar(value: object) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _trial_value(key: str, value: object) -> object:
    """`value` cut to the shape its field allows; None when it has another shape.

    The key allowlist keeps unnamed fields off the shared repo; this keeps a
    named field from carrying an object or list full of text.
    """
    if key in TRIAL_CONTEXT_FIELDS:
        if not isinstance(value, dict):
            return None
        return {
            k: v for k, v in value.items() if isinstance(k, str) and v in TRIAL_ARMS
        }
    if key in TRIAL_LABEL_LIST_FIELDS:
        if not isinstance(value, list):
            return None
        return [v for v in value if isinstance(v, str)]
    if key == "pair_keys":
        if not isinstance(value, dict):
            return None
        return {k: _pair_key(v) for k, v in value.items() if isinstance(k, str)}
    if key == "pair_key":
        return _pair_key(value)
    return value if _scalar(value) else None


def _pick(rec: dict, fields: Tuple[str, ...]) -> dict:
    return {k: _trial_value(k, rec[k]) for k in fields if k in rec}


def _pair_key(value: object) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    return {
        k: value[k] for k in TRIAL_PAIR_KEY_FIELDS if k in value and _scalar(value[k])
    }


def redact_trial_row(row: dict) -> Optional[dict]:
    """A grading row as trial/<host>.jsonl holds it; None for an appendix row."""
    if row.get("appendix") is True:
        return None
    return dict(_pick(row, TRIAL_ROW_FIELDS), type="grade")


def redact_manifest(manifest: dict) -> dict:
    out = dict(_pick(manifest, TRIAL_MANIFEST_FIELDS), type="manifest")
    for key, fields in (
        ("enrolled", TRIAL_ENROLLED_FIELDS),
        ("runs", TRIAL_RUN_FIELDS),
    ):
        items = manifest.get(key)
        if isinstance(items, list):
            out[key] = [_pick(i, fields) for i in items if isinstance(i, dict)]
    return out


def read_trial_rows(path: Path) -> List[dict]:
    """Every complete, parseable non-appendix row of R, in R's order, redacted.

    Read under a shared lock: grade.py appends under an exclusive one. A line
    with no newline is a torn append and is left out, never trimmed.
    """
    try:
        fh = path.open("r", encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError:
        raise SyncError("ledger unreadable")
    with fh:
        fcntl.flock(fh, fcntl.LOCK_SH)
        text = fh.read()
    rows: List[dict] = []
    for raw in text.splitlines(keepends=True):
        if not raw.endswith("\n") or not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict) or not isinstance(row.get("grading_id"), str):
            continue
        out = redact_trial_row(row)
        if out is not None:
            rows.append(out)
    return rows


def read_trial_manifests(gradings: Path) -> List[dict]:
    """Every readable grading manifest under `gradings`, oldest first, redacted."""
    try:
        dirs = sorted(gradings.iterdir()) if gradings.is_dir() else []
    except OSError:
        raise SyncError("ledger unreadable")
    found: List[Tuple[str, str, dict]] = []
    for d in dirs:
        try:
            data = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Absent or half-made: grade.py writes it atomically, so a later
            # flush sees it whole, and nothing is marked pushed meanwhile.
            continue
        if not isinstance(data, dict) or not isinstance(data.get("grading_id"), str):
            continue
        created = data.get("created_at")
        found.append(
            (created if isinstance(created, str) else "", data["grading_id"], data)
        )
    found.sort(key=lambda t: (t[0], t[1]))
    return [redact_manifest(m) for _, _, m in found]


def select_trial(
    rows: List[dict], manifests: List[dict], pushed: str
) -> Tuple[int, List[dict]]:
    """(records, records) that `pushed` does not already hold, in order.

    A manifest is keyed by its grading_id. A row is keyed by its grading_id and
    its position among that grading's rows in R: a recovery repeats every other
    field of the row it recovers, so no field identifies it, but it is always
    appended after its original. The first n rows of a grading are therefore the
    n already pushed, and the rest go after them in R's order, which keeps a
    run's state the status of its last row on the shared copy too.
    """
    pushed_rows: Dict[str, int] = {}
    pushed_manifests: Set[str] = set()
    for raw in pushed.splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("grading_id"), str):
            continue
        gid = rec["grading_id"]
        if rec.get("type") == "grade":
            pushed_rows[gid] = pushed_rows.get(gid, 0) + 1
        elif rec.get("type") == "manifest":
            pushed_manifests.add(gid)
    out: List[dict] = []
    for m in manifests:
        if m["grading_id"] not in pushed_manifests:
            pushed_manifests.add(m["grading_id"])
            out.append(m)
    seen: Dict[str, int] = {}
    for row in rows:
        gid = row["grading_id"]
        n = seen.get(gid, 0)
        seen[gid] = n + 1
        if n >= pushed_rows.get(gid, 0):
            out.append(row)
    return len(out), out


# --- the flush ---------------------------------------------------------------------


def watermark(clone: Path, path: str) -> str:
    """The pushed copy of this host's file; empty with no upstream or no file."""
    if not rev(clone, "@{u}"):
        return ""
    if not ok(clone, "cat-file", "-e", f"@{{u}}:{path}"):
        return ""
    return must(clone, "show", f"@{{u}}:{path}")


# One shared file's share of a flush: its path in the clone, and a function
# from the pushed copy of that file to (count for the receipt, records to append).
Part = Tuple[str, Callable[[str], Tuple[int, List[dict]]]]


def attempt(clone: Path, host: str, parts: List[Part]) -> Tuple[List[int], str]:
    """Select each file's unpushed records, reset onto @{u}, append, commit once,
    push once.

    Returns (each part's count, push outcome).
    """
    plans = []
    for path, select in parts:
        pushed = watermark(clone, path)
        n, lines = select(pushed)
        plans.append((path, pushed, n, lines))
    counts = [n for _, _, n, _ in plans]
    if not any(lines for _, _, _, lines in plans):
        return counts, "up to date"
    upstream = rev(clone, "@{u}")
    if upstream:
        must(clone, "reset", "-q", "--hard", "@{u}")
    must(clone, "clean", "-q", "-fdx")
    for path, pushed, _, lines in plans:
        if not lines:
            continue
        body = pushed if not pushed or pushed.endswith("\n") else pushed + "\n"
        body += "".join(json.dumps(r, sort_keys=True) + "\n" for r in lines)
        target = clone / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        must(clone, "add", "--", path)
    must(
        clone, "-c", "user.name=co-review-ledger-sync",
        "-c", "user.email=co-review-ledger-sync@localhost",
        "commit", "-q", "--no-verify", "-m", f"ledger: {host} {receipt_counts(counts, '+')}",
    )  # fmt: skip
    args = ["push", "-q", "origin", f"HEAD:{BRANCH}"]
    if not upstream:
        args.insert(2, "-u")
    proc = git(clone, *args, network=True)
    if proc.returncode == 0:
        return counts, "pushed"
    msg = proc.stderr
    if "[rejected]" in msg or "non-fast-forward" in msg or "fetch first" in msg:
        return counts, "rejected"
    raise SyncError("unreachable")


def receipt_counts(counts: List[int], sign: str = "") -> str:
    """`2 runs`, and `, 3 trial records` only when there are any, so a host
    with no trial data keeps the receipt it always had."""
    runs, trial = counts
    text = f"{sign}{runs} runs"
    if trial:
        sep = "" if sign else ","
        text += f"{sep} {sign}{trial} trial records"
    return text


def push(
    base: Path, ledger: Path, remote: str, host: str, trial: Optional[Path] = None
) -> str:
    """Push this host's runs, and with `trial` (the trial's home, holding
    gradings/) its grading rows from base/TRIAL_ROWS and its manifests."""
    clone, tmp = base / "shared", base / "shared.tmp"
    name = file_name(host)
    try:
        ensure_clone(clone, tmp, remote)
        blocks = read_blocks(ledger)
        rows = read_trial_rows(base / TRIAL_ROWS) if trial is not None else []
        manifests = (
            read_trial_manifests(trial / "gradings") if trial is not None else []
        )
        parts: List[Part] = [
            (f"ledgers/{name}", lambda pushed: select_runs(blocks, pushed)),
            (f"trial/{name}", lambda pushed: select_trial(rows, manifests, pushed)),
        ]
        label = name[: -len(".jsonl")]
        counts, outcome = attempt(clone, label, parts)
        if outcome == "rejected":
            # attempt()'s reset onto @{u} moves the branch onto the other machine's
            # commit; this machine's rows are re-appended from the new watermark.
            fetch(clone, tmp, remote)
            counts, outcome = attempt(clone, label, parts)
            if outcome == "rejected":
                raise SyncError("push rejected twice")
    except SyncError:
        mark_for_rebuild(clone)
        raise
    return (
        "up to date" if outcome == "up to date" else f"pushed {receipt_counts(counts)}"
    )


def pull(base: Path, remote: str) -> str:
    clone, tmp = base / "shared", base / "shared.tmp"
    try:
        ensure_clone(clone, tmp, remote)
        fetch(clone, tmp, remote)
        if rev(clone, "@{u}"):
            must(clone, "reset", "-q", "--hard", "@{u}")
        must(clone, "clean", "-q", "-fdx")
    except SyncError:
        mark_for_rebuild(clone)
        raise
    hosts = sorted((clone / "ledgers").glob("*.jsonl"))
    trial = sorted((clone / "trial").glob("*.jsonl"))
    line = f"pulled {len(hosts)} host files"
    return line + (f", {len(trial)} trial files" if trial else "")


def locked(lock_path: Path):
    """An exclusive flock on the lock file, or None after the timeout."""
    try:
        timeout = float(os.environ.get("CO_REVIEW_SYNC_LOCK_TIMEOUT", "30"))
    except ValueError:
        timeout = 30.0
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a")
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except OSError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(0.1)


def check(base: Path, remote: Optional[str]) -> int:
    """One /doctor line. Exit 0 for PASS, 1 for WARN."""
    name = "co-review ledger sync"
    if not remote:
        print(f"PASS  {name} — off (CO_REVIEW_LEDGER_REMOTE unset)")
        return 0
    clone = base / "shared"
    try:
        is_usable = clone.exists() and usable(clone, remote)
    except SyncError:
        is_usable = False
    if not clone.exists():
        clone_note: Optional[str] = "no clone yet (the next flush makes one)"
    elif is_usable:
        clone_note = "clone ok"
    else:
        clone_note = None
    try:
        cwd = base if base.is_dir() else Path.home()
        reach = git(cwd, "ls-remote", "-q", "--heads", remote, network=True)
        reachable = reach.returncode == 0
        refused = not reachable and any(m in reach.stderr for m in AUTH_REFUSED)
    except SyncError:
        reachable = refused = False
    if refused:
        print(
            f"WARN  {name} — remote refused access or the repository does not exist; check the URL and credentials for CO_REVIEW_LEDGER_REMOTE"
        )
        return 1
    if not reachable:
        print(
            f"WARN  {name} — remote unreachable; check network and access to CO_REVIEW_LEDGER_REMOTE"
        )
        return 1
    if clone_note is None:
        print(
            f"WARN  {name} — {clone} is not a usable clone; the next flush reclones it"
        )
        return 1
    print(f"PASS  {name} — {clone_note}, remote reachable")
    return 0


def own_cgroup() -> str:
    try:
        return Path("/proc/self/cgroup").read_text()
    except OSError:
        return ""


def leave_session_cgroup() -> None:
    """Move this process into a systemd scope of its own, where there is one.

    A host that runs each session in a systemd scope ends it by killing every
    process in the scope's cgroup, and setsid does not change a process's cgroup.
    Where no user manager answers (macOS, a container) this does nothing.
    """
    before = own_cgroup()
    if not before:
        return
    pid = str(os.getpid())
    cmd = [
        "busctl", "--user", "call", "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager",
        "StartTransientUnit", "ssa(sv)a(sa(sv))",
        f"co-review-ledger-sync-{pid}.scope", "fail", "3",
        "PIDs", "au", "1", pid,
        "RuntimeMaxUSec", "t", str(SCOPE_MAX_S * 1_000_000),
        "CollectMode", "s", "inactive-or-failed", "0",
    ]  # fmt: skip
    deadline = time.monotonic() + LEAVE_WAIT_S
    try:
        proc = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=LEAVE_WAIT_S
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    # The call only queues the move.
    while proc.returncode == 0 and own_cgroup() == before:
        if time.monotonic() >= deadline:
            return
        time.sleep(0.005)


def detach(base: Path) -> bool:
    """Fork the flush into its own session. True in the flush, False in the caller.

    The SessionEnd hook gets 1.5 s and a flush can take longer, so the hook
    returns at once and the flush finishes after the session has gone. A new
    session keeps a kill of the hook's process group from reaching it, a scope of
    its own keeps a kill of the session's cgroup from reaching it, and the flush
    keeps none of the hook's descriptors open, which Claude Code would otherwise
    wait on. The receipt lands in LAST_PUSH_LOG, overwritten each time.
    """
    sys.stdout.flush()
    try:
        left_r, left_w = os.pipe()
        pid = os.fork()
        if pid:
            # The first child only calls setsid and forks again, so this wait is
            # brief; returning before it would leave a window in which the flush
            # is still in the hook's process group.
            os.waitpid(pid, 0)
            # Returning lets the host end the session, so first wait for the
            # flush to close its end of the pipe, out of the session's cgroup.
            os.close(left_w)
            wait_readable([left_r], [], [], LEAVE_WAIT_S)
            return False
    except OSError:
        return False
    try:
        os.setsid()
        if os.fork():
            os._exit(0)
        null = os.open(os.devnull, os.O_RDWR)
        try:
            base.mkdir(parents=True, exist_ok=True)
            out = os.open(
                base / LAST_PUSH_LOG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644
            )
        except OSError:
            out = null
        os.dup2(null, 0)
        os.dup2(out, 1)
        os.dup2(out, 2)
        leave_session_cgroup()
        os.close(left_w)
        print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), flush=True)
        return True
    except Exception:
        os._exit(0)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--push", action="store_true")
    mode.add_argument("--pull", action="store_true")
    mode.add_argument("--check", action="store_true")
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument(
        "--trial-dir", type=Path, default=None,
        help="the repo-access trial's home, holding gradings/ "
        "(default: co-review-trial beside --dir)",
    )  # fmt: skip
    ap.add_argument(
        "--detach", action="store_true",
        help="with --push: return at once, finish in the background, print nothing",
    )  # fmt: skip
    args = ap.parse_args(argv)
    if args.detach and not args.push:
        ap.error("--detach needs --push")
    base = args.dir.expanduser()
    trial = (args.trial_dir or base.parent / "co-review-trial").expanduser()
    remote = os.environ.get("CO_REVIEW_LEDGER_REMOTE") or None
    if args.check:
        return check(base, remote)
    if not remote:
        if not args.detach:
            say("off")
        return 0
    if args.detach and not detach(base):
        return 0
    try:
        lock = locked(base / "shared.lock")
    except OSError:
        say("❌ internal error")
        return 0
    if lock is None:
        say("❌ another flush is running")
        return 0
    with lock:
        lines: List[str] = []
        try:
            lines.append(
                push(base, base / "findings.jsonl", remote, resolve_host(), trial)
            )
        except SyncError as exc:
            lines.append(f"❌ {exc}")
        except Exception:
            lines.append("❌ internal error")
        if args.pull:
            try:
                lines.append(pull(base, remote))
            except SyncError as exc:
                lines.append(f"❌ {exc}")
            except Exception:
                lines.append("❌ internal error")
    for line in lines:
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
