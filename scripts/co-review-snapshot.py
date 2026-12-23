#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Freeze co-review's reviewed input once, as a capture, and replay it.

A review that reads the live repository can read something other than what
was reviewed: the PR head moves, or a `--local` working tree changes under the
builder. A capture fixes the input once; the reviewer diff and the reviewer
snapshot are both derived from it, so they cannot disagree.

  capture --mode pr --head <sha> --raw-diff <path> [--repo <dir>]
  capture --mode local --base <ref> [--repo <dir>]
  diff --capture <id-or-path> --out <path> [--repo <dir>] [--config <yml>]
       [--root <dir>] [--exclude <re>]... [--no-default-excludes] [--json]
  export --capture <id> --purpose reviewer|grader [--exclude-file <list>]
         [--lease-seconds N] [--owner-pid N] [--reader-pid N] [--repo <dir>]
  lease --export <id> [--reader-pid N] [--lease-seconds N]
  release --export <id>
  reclaim
  purge-captures --older-than <duration>      (e.g. 14d, 12h, 30m, 90s)
  purge-capture --capture <id>

Never calls `gh` or the network. A caller's GIT_DIR, GIT_WORK_TREE,
GIT_INDEX_FILE, GIT_PREFIX, GIT_COMMON_DIR, GIT_OBJECT_DIRECTORY and
GIT_ALTERNATE_OBJECT_DIRECTORIES are cleared from every git child's
environment before the script adds its own (the temporary index and object
directory `diff` uses), so the caller's environment cannot point it at
another repository, index or object store. `--capture`
takes a capture id, looked up in the store only (never the cwd), or, for
`diff` and `export`, a path to a capture directory (it holds a `/`). Exit 0 ok; 1 capture failed (raw diff does
not match `--head`, input changed during capture, unmerged paths, unreadable
or corrupt capture), or an export, release or purge could not be done; 2
usage. `diff` passes coreview-reviewer-diff.py's own exit code through (3:
the diff is empty).

STORE. `--store <dir>`, else `$CO_REVIEW_TRIAL_HOME/captures`, else
`$HOME/.claude/co-review-trial/captures`. Each capture is one directory, 0700,
files 0600, built under `<store>/.tmp-*` and renamed into place only after the
stability check passes, so a failed capture leaves no capture directory:

  <capture_id>/capture.json   manifest: mode, repo (toplevel, git_dir and
                              common_dir), head, base, merge_base,
                              digest, created_at, expires_at (created + 14
                              days, for the purge), entries, skipped,
                              untracked, raw_diff_sha256; local mode adds
                              unreproduced_submodules (see LINKS AND
                              SUBMODULES)
  <capture_id>/raw.diff       PR mode: the raw diff bytes, unchanged
  <capture_id>/files/<path>   PR mode: every regular file at --head, read from
                              the object store; local mode: only the changed
                              and untracked regular files

capture_id is `<digest[:16]>-<UTC yyyymmddThhmmssZ>-<6 random hex>`: two
captures of one state share a digest but never a directory.

PR MODE reads blobs with `git ls-tree` + `git cat-file --batch` and never
checks a tree out, so no hook or filter runs and no `.git` pointer appears.
Every `diff --git` section must agree with --head: its post-image blob id
(the `index a..b` line, prefix match) is the blob at that path; a deletion's
path is absent; a section with no index line (pure rename, mode change) names
a path that exists, with its `new mode` if given. Any mismatch is exit 1.

LOCAL MODE stores HEAD's sha plus the final working bytes of every path
`git diff HEAD` reports (staged and unstaged; a rename is a deletion plus an
addition) and every non-ignored untracked file. Each working file is opened
with O_NOFOLLOW (and O_NONBLOCK) and must still be the regular file its lstat
saw, so a path swapped for a symlink or FIFO mid-capture fails the capture
(only the final component is checked; the parents are the repository's own
directories). Under core.fileMode=false a file's mode is the index's view, as
`git add` would take it: the index entry's regular mode, else 100644, so an
untracked executable is 100644. Unchanged tracked files are
not copied: they are the blobs at HEAD. The review diff is never rebuilt by
applying the merge-base diff to HEAD, which would replay committed changes;
`diff` instead writes the captured final tree into a temporary index and
object directory (the repo's own objects reached as an alternate, so nothing
is written to the repository) and runs
`git diff --src-prefix=a/ --dst-prefix=b/ <merge-base> <tree>`, then appends
the untracked files as `--untracked` would render them.

Caveats of that rebuild: captured bytes are hashed with `--no-filters`, so a
repo with clean filters or eol conversion can show a different diff than the
live `git diff <merge-base>`; a gitlink is taken from the index, so a
submodule checked out at another commit, or dirty, is not reproduced (the
manifest's unreproduced_submodules names each one); and
`.gitattributes` diff drivers are read from the checkout when `diff` runs.

LINKS AND SUBMODULES. Only regular files are captured as files. A symlink is
recorded, never followed, as `skipped` with its target; a gitlink (160000) as
`skipped` with its commit; anything else on disk as `skipped`, kind `other`.
Their metadata lets `diff` reproduce a changed symlink or gitlink exactly as
`git diff` shows it, while the exported snapshot leaves them out. A local
capture records gitlinks from the index, so it is an accepted gap that a
submodule checked out at another commit than the index's, or holding
tracked changes, renders differently live (its checked-out commit,
`-dirty`). Untracked files alone inside a submodule are not a gap: the live
`git diff` does not mark them either. The capture is not refused: its manifest and receipt
list each such submodule under `unreproduced_submodules` as {path,
index_commit, reasons}, from `git status --porcelain=v2`, and the list is
empty when none applies. An untracked
symlink is rendered from its recorded target, as the live `--untracked`
renderer shows one, never by following it; an untracked nested repository
is listed but not rendered.

DIGEST. sha256 over, for each final-tree entry sorted by path bytes (regular
files, symlinks, gitlinks; deletions excluded),

  <path bytes> NUL <mode> NUL <sha256 hex of the bytes> NUL

where a symlink's bytes are its target and a gitlink's its commit id in ASCII,
followed by one final record with an empty path: `NUL raw-diff NUL
<sha256 of raw.diff> NUL` in PR mode, `NUL merge-base NUL <sha> NUL` in local
mode, since that sha also decides the review diff.

STABILITY. After building, the inputs are read again: PR mode re-hashes the
raw diff file and re-resolves --head; local mode re-lists the changes and
re-hashes every captured working file. Any difference discards the capture,
exit 1. Test hook: CO_REVIEW_SNAPSHOT_TEST_MID_CAPTURE holds a command
(shlex-split, no shell) run in the repository between the first read and the
re-read. It exists only so tests can change a file mid-capture.

EXPORTS. An export is a private, disposable directory of ordinary files
written from one capture, for one reader. `--exports <dir>`, else
`$CO_REVIEW_TRIAL_HOME/exports`, else `$HOME/.claude/co-review-trial/exports`;
never under `$HOME/.claude/co-review-input/`, which agy's ordinary dispatch
trusts whole through `--add-dir` (refused, exit 2). Layout:

  <exports>/<export_id>/          the tree: 0700 dirs, 0600 files, nothing else
  <exports>/.leases/<id>.json     the lease (kept outside the tree, so the
                                  reader never sees it)
  <exports>/.tmp-<id>/            the tree while it is being built

The tree holds every regular file of the capture's final tree: PR mode from
`files/`, local mode from `files/` for changed and untracked paths and from
the repository's object store (`git cat-file`) for unchanged HEAD blobs,
reached through the common git directory once the checkout is gone.
Every byte is checked against the manifest's sha256. Symlinks, gitlinks and
deletions are never exported. The executable bit is not kept.

EXPOSURE POLICY. A path is omitted when any of its components, compared
case-insensitively (a case-insensitive filesystem would otherwise serve
`.Claude` as `.claude`), is in OMITTED_NAMES: Git metadata and agent
configuration. Convention files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`) stay
as data, and generated files keep their full bytes even where the reviewer
diff stubs them. `--exclude-file` names further repo-relative paths, one per
line (`#` comments and blank lines ignored); each removes that path and
everything under it. It applies to a `reviewer` export only: a `grader`
export always uses the base policy, and passing it there is refused (exit 2).
`cites_omitted_path(path)` answers the base-policy question for a path a
finding cites.

The receipt is one JSON object: export_id, path, capture_id, purpose, files,
omitted (capture paths the policy removed), excluded (paths the exclude list
removed), skipped (links and submodules, never exported) and the lease.

LEASES AND CLEANUP. The builder owns cleanup. A lease records owner_pid (the
process that asked for the export, default this command's parent), reader_pid
(the process reading it, set by `export --reader-pid` or later by `lease`),
builder_pid (the `export` process itself, so a tree still being built is
never reclaimed, even with a dead owner or `--lease-seconds 0`) and
expires_at (unix seconds; `--lease-seconds`, default 7200). The lease is
written before the tree is renamed into place, so an export never exists
without one; a failed or interrupted build (SIGTERM included) removes both.
`release` deletes the tree, then the lease, and succeeds when neither exists.
`reclaim` releases each export whose lease this builder wrote, has expired,
and names no live pid (builder, owner or reader); it never touches a
directory without such a lease.
A pid is live if it can be signalled, so a recycled pid keeps an export
until it too exits: reclaim errs towards keeping.

PURGE. `purge-captures` deletes captures whose `created_at` is older than the
duration; `purge-capture` deletes one, and succeeds when it is already gone.
Both skip `.tmp-*` entries and anything without a `capture.json`.
`purge-captures` lists a capture whose `capture.json` cannot be read under
`errors` and keeps sweeping; `purge-capture` fails on one.
co-review-trial.py's `purge`, `recover`, `grade`, `gate` and `launch` call the
same functions (`purge_captures`, `purge_one`) in-process.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Iterable

_SPEC = importlib.util.spec_from_file_location(
    "coreview_reviewer_diff",
    Path(__file__).resolve().parent / "coreview-reviewer-diff.py",
)
assert _SPEC is not None and _SPEC.loader is not None
rd = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("coreview_reviewer_diff", rd)
_SPEC.loader.exec_module(rd)

RETENTION_DAYS = 14
TEST_HOOK_ENV = "CO_REVIEW_SNAPSHOT_TEST_MID_CAPTURE"
REGULAR = ("100644", "100755")
# Cleared from every git child's environment: co-review-ledger-sync.py's four,
# plus the variables that would move the object store or the common dir.
GIT_LOCATION_ENV = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_PREFIX",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    }
)

# The exposure policy: names omitted from every export at every depth. The one
# copy; `cites_omitted_path` and the export both read it.
OMITTED_NAMES = frozenset(
    {
        ".git",
        ".claude",
        ".codex",
        ".agents",
        ".grok",
        ".crush",
        ".mcp.json",
        "crush.json",
        ".crush.json",
        "crushrc",
        ".crushrc",
        ".antigravity",
        ".antigravity-plugin",
        "mcp_config.json",
        ".gemini",
    }
)
_OMITTED_FOLDED = frozenset(n.casefold() for n in OMITTED_NAMES)
DEFAULT_LEASE_SECONDS = 7200
LEASE_BUILDER = "co-review-snapshot"
LEASE_DIR = ".leases"
_ID_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*$")


class CaptureError(Exception):
    """The capture cannot be trusted; exit 1, leave nothing behind."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fsdec(b: bytes) -> str:
    return b.decode("utf-8", "surrogateescape")


def fsenc(s: str) -> bytes:
    return s.encode("utf-8", "surrogateescape")


# --- git --------------------------------------------------------------------


class Repo:
    """One repository, every git call run at its top level (or git dir)."""

    def __init__(self, where: str, extra_env: dict | None = None):
        # A caller's GIT_DIR-family variables would point every call below
        # at another repository or index than `where`. Stripped here, before
        # local_diff_text adds its own GIT_INDEX_FILE on top of this env.
        self.env = {k: v for k, v in os.environ.items() if k not in GIT_LOCATION_ENV}
        self.env["GIT_OPTIONAL_LOCKS"] = "0"
        self.env.update(extra_env or {})
        self.cwd = where
        self.git_dir = self.run("rev-parse", "--absolute-git-dir").strip().decode()
        top = self._try("rev-parse", "--show-toplevel")
        self.toplevel = top.strip().decode() if top is not None else None
        if self.toplevel:
            self.cwd = self.toplevel
        objects = self.run("rev-parse", "--git-path", "objects").strip().decode()
        self.objects = os.path.abspath(os.path.join(self.cwd, objects))
        common = self.run("rev-parse", "--git-common-dir").strip().decode()
        self.common_dir = os.path.abspath(os.path.join(self.cwd, common))

    def record(self) -> dict:
        """A manifest's `repo`. A linked worktree's git_dir goes when the
        worktree is removed; the common dir, which has the objects, stays."""
        return dict(
            git_dir=self.git_dir, toplevel=self.toplevel, common_dir=self.common_dir
        )

    def run(
        self, *args: str, stdin: bytes | None = None, env: dict | None = None
    ) -> bytes:
        p = subprocess.run(
            ["git", *args],
            cwd=self.cwd,
            env=env or self.env,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if p.returncode != 0:
            raise CaptureError(
                f"git {' '.join(args[:3])} failed: {fsdec(p.stderr).strip()}"
            )
        return p.stdout

    def _try(self, *args: str) -> bytes | None:
        try:
            return self.run(*args)
        except CaptureError:
            return None

    def commit(self, rev: str) -> str:
        return (
            self.run("rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}")
            .strip()
            .decode()
        )

    def tree(self, commit: str) -> dict[str, tuple[str, str, str]]:
        """path -> (mode, type, object id) for every entry under `commit`."""
        out: dict[str, tuple[str, str, str]] = {}
        for rec in self.run("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
            if not rec:
                continue
            meta, _, path = rec.partition(b"\t")
            mode, typ, oid = meta.decode().split()
            out[fsdec(path)] = (mode, typ, oid)
        return out

    def cat_blobs(
        self, oids: Iterable[str], each: Callable[[str, bytes], None]
    ) -> None:
        """Stream blob contents through `git cat-file --batch`, one call each."""
        wanted = list(dict.fromkeys(oids))
        if not wanted:
            return
        proc = subprocess.Popen(
            ["git", "cat-file", "--batch"],
            cwd=self.cwd,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        assert proc.stdin is not None and proc.stdout is not None
        stdin = proc.stdin

        def feed() -> None:
            # A writer thread, so a large batch cannot deadlock on full pipes.
            try:
                stdin.write("".join(o + "\n" for o in wanted).encode())
            except BrokenPipeError:
                pass  # cat-file was killed after an error below
            finally:
                try:
                    stdin.close()
                except BrokenPipeError:
                    pass

        writer = threading.Thread(target=feed)
        writer.start()
        try:
            for oid in wanted:
                header = proc.stdout.readline().split()
                if len(header) != 3 or header[1] != b"blob":
                    raise CaptureError(f"cat-file could not read blob {oid}")
                size = int(header[2])
                data = proc.stdout.read(size)
                if len(data) != size or proc.stdout.read(1) != b"\n":
                    raise CaptureError(f"cat-file ended partway through blob {oid}")
                each(oid, data)
        except BaseException:
            # Stop cat-file first: with its stdout undrained it stops reading
            # stdin, and joining the writer would then block forever.
            proc.kill()
            raise
        finally:
            writer.join()
            proc.stdout.close()
            code = proc.wait()
        if code != 0:
            raise CaptureError(f"git cat-file --batch exited {code}")


# --- store ------------------------------------------------------------------


def home_dir() -> Path:
    return Path(os.environ.get("HOME") or str(Path.home()))


def trial_home() -> Path:
    return Path(
        os.environ.get("CO_REVIEW_TRIAL_HOME")
        or home_dir() / ".claude" / "co-review-trial"
    )


def store_dir(arg: str | None) -> Path:
    return Path(arg) if arg else trial_home() / "captures"


def mkdir_private(path: Path) -> None:
    """Create `path` and any missing parents at 0700 (makedirs only sets the
    leaf's mode)."""
    missing = []
    p = path
    while not p.exists():
        missing.append(p)
        p = p.parent
    for d in reversed(missing):
        d.mkdir(mode=0o700, exist_ok=True)  # a concurrent capture may win


def safe_rel(path: str) -> str:
    parts = path.split("/")
    if not path or path.startswith("/") or any(x in ("", ".", "..") for x in parts):
        raise CaptureError(f"refusing unsafe path {path!r}")
    return path


def write_private(root: Path, rel: str, data: bytes) -> None:
    dest = root / safe_rel(rel)
    mkdir_private(dest.parent)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def digest_of(final: dict[str, tuple[str, str]], trailer: tuple[str, str]) -> str:
    """See DIGEST in the module docstring. `final`: path -> (mode, sha256)."""
    h = hashlib.sha256()
    for path in sorted(final, key=fsenc):
        mode, sha = final[path]
        h.update(fsenc(path) + b"\0" + mode.encode() + b"\0" + sha.encode() + b"\0")
    h.update(b"\0" + trailer[0].encode() + b"\0" + trailer[1].encode() + b"\0")
    return h.hexdigest()


def run_test_hook(repo: Repo) -> None:
    cmd = os.environ.get(TEST_HOOK_ENV)
    if cmd:
        subprocess.run(shlex.split(cmd), cwd=repo.cwd, check=False)


def kind_of(mode: str) -> str:
    return {"120000": "symlink", "160000": "submodule"}.get(mode, "other")


def finish(store: Path, tmp: Path, manifest: dict, receipt: dict) -> int:
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    capture_id = (
        f"{manifest['digest'][:16]}-{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    )
    manifest.update(
        capture_id=capture_id,
        created_at=now.isoformat().replace("+00:00", "Z"),
        expires_at=(now + dt.timedelta(days=RETENTION_DAYS))
        .isoformat()
        .replace("+00:00", "Z"),
    )
    write_private(tmp, "capture.json", json.dumps(manifest, indent=1).encode())
    final = store / capture_id
    os.rename(tmp, final)
    print(json.dumps(dict(capture_id=capture_id, path=str(final), **receipt)))
    return 0


# --- PR mode ----------------------------------------------------------------


def unquote(s: str) -> str:
    """Undo git's C-style quoting of a path, if quoted."""
    if not (s.startswith('"') and s.endswith('"')):
        return s
    body, out, i = s[1:-1], bytearray(), 0
    esc = {
        "n": 10,
        "t": 9,
        '"': 34,
        "\\": 92,
        "a": 7,
        "b": 8,
        "f": 12,
        "r": 13,
        "v": 11,
    }
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in esc:
                out.append(esc[nxt])
                i += 2
                continue
            if nxt.isdigit():
                out.append(int(body[i + 1 : i + 4], 8))
                i += 4
                continue
        out += fsenc(c)
        i += 1
    return fsdec(bytes(out))


def strip_prefix(path: str, prefix: str) -> str:
    path = unquote(path)
    return path[len(prefix) :] if path.startswith(prefix) else path


def gitline_new_path(line: str) -> str:
    """The b-side path of a `diff --git a/X b/Y` line."""
    rest = line[len("diff --git ") :].rstrip("\n")
    if rest.endswith('"'):
        start = rest.rfind(' "b/')
        return strip_prefix(rest[start + 1 :], "b/")
    n = (len(rest) - 5) // 2
    if rest == f"a/{rest[2 : 2 + n]} b/{rest[2 : 2 + n]}":
        return rest[2 : 2 + n]
    return strip_prefix(rest[rest.rfind(" b/") + 1 :], "b/")


def parse_section(section: str) -> dict:
    """Header facts of one `diff --git` section."""
    lines = section.splitlines()
    info: dict = {"new_path": gitline_new_path(lines[0]), "old_path": None}
    for line in lines[1:]:
        if line.startswith(("@@", "Binary files", "GIT binary patch")):
            break
        if line.startswith("index "):
            ids = line.split()[1].split("..")
            info["post"] = ids[1]
            if len(line.split()) > 2:
                info["mode"] = line.split()[2]
        elif line.startswith(("new file mode ", "new mode ")):
            info["mode"] = line.split()[-1]
        elif line.startswith("deleted file mode "):
            info["deleted"] = True
        elif line.startswith(("rename to ", "copy to ")):
            info["new_path"] = unquote(line.split(" ", 2)[2])
        elif line.startswith(("--- ", "+++ ")):
            # git ends a ---/+++ name that holds a space with one TAB; a TAB
            # inside a name is always C-quoted, so dropping it is safe.
            name = line[4:]
            if name.endswith("\t"):
                name = name[:-1]
            if line.startswith("--- "):
                if name != "/dev/null":
                    info["old_path"] = strip_prefix(name, "a/")
            elif name == "/dev/null":
                info["deleted"] = True
            else:
                info["new_path"] = strip_prefix(name, "b/")
    if info.get("post") and set(info["post"]) == {"0"}:
        info["deleted"] = True
    return info


def validate_raw(text: str, tree: dict[str, tuple[str, str, str]]) -> None:
    _, sections = rd.split_sections(text)
    if not sections:
        raise CaptureError("raw diff holds no `diff --git` section")
    infos = [parse_section(s) for s in sections]
    # A typechange (file <-> symlink) is a deletion section plus a creation
    # section at one path: the path is present at head, and rightly so.
    recreated = {i["new_path"] for i in infos if not i.get("deleted")}
    for info in infos:
        if info.get("deleted"):
            path = info["old_path"] or info["new_path"]
            if path in tree and path not in recreated:
                raise CaptureError(
                    f"{path}: deleted in the raw diff but present at head"
                )
            continue
        path = info["new_path"]
        if path not in tree:
            raise CaptureError(f"{path}: in the raw diff but absent at head")
        mode, _, oid = tree[path]
        post = info.get("post")
        if post and not oid.startswith(post):
            raise CaptureError(
                f"{path}: raw diff post-image {post} is not head blob {oid}"
            )
        if info.get("mode") and info["mode"] != mode:
            raise CaptureError(
                f"{path}: raw diff mode {info['mode']} is not head mode {mode}"
            )


def capture_pr(args: argparse.Namespace, store: Path) -> int:
    if not args.head or not args.raw_diff:
        return usage("--mode pr needs --head and --raw-diff")
    repo = Repo(args.repo)
    try:
        raw = Path(args.raw_diff).read_bytes()
    except OSError as exc:
        return usage(f"cannot read raw diff: {exc}")
    head = repo.commit(args.head)
    tree = repo.tree(head)
    validate_raw(fsdec(raw), tree)

    mkdir_private(store)
    tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=store))
    try:
        write_private(tmp, "raw.diff", raw)
        paths_of: dict[str, list[str]] = {}
        for path, (mode, typ, oid) in tree.items():
            if typ == "blob":
                paths_of.setdefault(oid, []).append(path)
        entries, skipped, final = [], [], {}

        def store_blob(oid: str, data: bytes) -> None:
            for path in paths_of[oid]:
                mode = tree[path][0]
                final[path] = (mode, sha256(data))
                if mode in REGULAR:
                    write_private(tmp / "files", path, data)
                    entries.append(
                        dict(
                            path=path,
                            mode=mode,
                            sha256=final[path][1],
                            status="head",
                            blob=oid,
                        )
                    )
                else:
                    skipped.append(
                        dict(
                            path=path,
                            kind=kind_of(mode),
                            mode=mode,
                            sha256=final[path][1],
                            status="head",
                            target=fsdec(data),
                        )
                    )

        repo.cat_blobs(paths_of, store_blob)
        for path, (mode, typ, oid) in tree.items():
            if typ == "commit":
                final[path] = (mode, sha256(oid.encode()))
                skipped.append(
                    dict(
                        path=path,
                        kind="submodule",
                        mode=mode,
                        sha256=final[path][1],
                        status="head",
                        commit=oid,
                    )
                )
        raw_sha = sha256(raw)
        digest = digest_of(final, ("raw-diff", raw_sha))

        run_test_hook(repo)
        try:
            again = Path(args.raw_diff).read_bytes()
        except OSError:
            again = b""
        if sha256(again) != raw_sha or repo.commit(args.head) != head:
            raise CaptureError("input changed during capture; discarded")

        entries.sort(key=lambda e: fsenc(e["path"]))
        skipped.sort(key=lambda e: fsenc(e["path"]))
        manifest = dict(
            version=1,
            mode="pr",
            repo=repo.record(),
            head=head,
            digest=digest,
            raw_diff_sha256=raw_sha,
            entries=entries,
            skipped=skipped,
            untracked=[],
        )
        receipt = dict(
            mode="pr",
            head=head,
            digest=digest,
            files=len(entries),
            skipped=[dict(path=s["path"], kind=s["kind"]) for s in skipped],
            raw_diff_sha256=raw_sha,
        )
        return finish(store, tmp, manifest, receipt)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


# --- local mode -------------------------------------------------------------


def observe_local(repo: Repo) -> tuple[str, list[dict]]:
    """HEAD and every path whose final bytes differ from HEAD, plus untracked.

    Each item: path, status (changed|deleted|untracked), kind (file|symlink|
    submodule|other), mode, data (bytes or None).
    """
    top = repo.cwd
    head = repo.commit("HEAD")
    index: dict[str, tuple[str, str]] = {}
    for rec in repo.run("ls-files", "-s", "-z").split(b"\0"):
        if rec:
            meta, _, raw_path = rec.partition(b"\t")
            mode, oid, stage = meta.decode().split()
            if stage != "0":
                raise CaptureError(
                    f"unmerged path {fsdec(raw_path)}; resolve it before capturing"
                )
            index[fsdec(raw_path)] = (mode, oid)
    filemode = repo._try("config", "--bool", "core.fileMode")
    honour_x = filemode is None or filemode.strip() != b"false"

    fields = repo.run(
        "diff", "--name-status", "-z", "--no-renames", "--no-ext-diff", "HEAD"
    ).split(b"\0")
    changed = [
        (fields[i].decode(), fsdec(fields[i + 1])) for i in range(0, len(fields) - 1, 2)
    ]
    items: list[dict] = []
    for st, path in changed:
        if st.startswith("U"):
            raise CaptureError(f"unmerged path {path}; resolve it before capturing")
        if index.get(path, ("", ""))[0] == "160000":
            oid = index[path][1]
            items.append(
                dict(
                    path=path,
                    status="changed",
                    kind="submodule",
                    mode="160000",
                    data=oid.encode(),
                )
            )
            continue
        if st == "D":
            # Gone from the index or the disk. A path `git rm --cached` left on
            # disk but ignored is not untracked, so reading it would keep a file
            # the live review shows deleted.
            items.append(
                dict(path=path, status="deleted", kind="file", mode=None, data=None)
            )
            continue
        items.append(read_working(top, path, "changed", honour_x, index))
    for rec in repo.run("ls-files", "--others", "--exclude-standard", "-z").split(
        b"\0"
    ):
        if not rec:
            continue
        path = fsdec(rec)
        if path.endswith("/"):  # a nested repository: never descended into
            items.append(
                dict(
                    path=path.rstrip("/"),
                    status="untracked",
                    kind="submodule",
                    mode="160000",
                    data=None,
                )
            )
            continue
        items.append(read_working(top, path, "untracked", honour_x, index))
    # A path dropped from the index but left on disk (`git rm --cached`) is
    # both a change against HEAD and untracked. Keep the untracked item only:
    # `diff` then shows the deletion plus the new file, as the live review does.
    untracked = {i["path"] for i in items if i["status"] == "untracked"}
    items = [
        i for i in items if i["status"] == "untracked" or i["path"] not in untracked
    ]
    return head, items


def read_working(top: str, path: str, status: str, honour_x: bool, index: dict) -> dict:
    full = os.path.join(top, path)
    try:
        st = os.lstat(full)
    except FileNotFoundError:
        return dict(path=path, status="deleted", kind="file", mode=None, data=None)
    if stat.S_ISLNK(st.st_mode):
        return dict(
            path=path,
            status=status,
            kind="symlink",
            mode="120000",
            data=os.fsencode(os.readlink(full)),
        )
    if stat.S_ISDIR(st.st_mode) and status == "changed":
        # A file replaced by a directory: the file is gone; the directory's
        # own files are listed on their own.
        return dict(path=path, status="deleted", kind="file", mode=None, data=None)
    if not stat.S_ISREG(st.st_mode):
        return dict(path=path, status=status, kind="other", mode=None, data=None)
    data = read_regular(full, path, st)
    mode = "100755" if st.st_mode & 0o100 else "100644"
    if not honour_x:
        # The index's view, as `git add` takes it: a regular index mode is
        # kept; anything else, an untracked path included, is a plain file.
        prev = (index.get(path) or ("100644",))[0]
        mode = prev if prev in REGULAR else "100644"
    return dict(path=path, status=status, kind="file", mode=mode, data=data)


_SUBMODULE_STATES = (
    (1, "C", "checked-out commit differs from the index"),
    (2, "M", "tracked changes"),
)


def unreproduced_submodules(repo: Repo) -> list[dict]:
    """Submodules whose working state a local capture does not reproduce: it
    takes each gitlink from the index, while the live `git diff` shows the
    checked-out commit and a `-dirty` mark (see LINKS AND SUBMODULES)."""
    out = []
    for rec in repo.run(
        "status", "--porcelain=v2", "-z", "--no-renames", "--untracked-files=no"
    ).split(b"\0"):
        if not rec.startswith(b"1 "):
            continue
        fields = rec.split(b" ", 8)
        sub = fields[2].decode()
        if not sub.startswith("S"):
            continue
        reasons = [why for i, flag, why in _SUBMODULE_STATES if sub[i] == flag]
        if reasons:
            out.append(
                dict(
                    path=fsdec(fields[8]),
                    index_commit=fields[7].decode(),
                    reasons=reasons,
                )
            )
    return sorted(out, key=lambda r: fsenc(r["path"]))


def read_regular(full: str, path: str, seen: os.stat_result) -> bytes:
    """The bytes of the regular file `seen` describes. Opened without
    following a final symlink, and without blocking on a FIFO, so a path
    swapped since the lstat is refused rather than read through."""
    try:
        fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise CaptureError(f"{path}: changed while being captured ({exc.strerror})")
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != (
            seen.st_dev,
            seen.st_ino,
        ):
            raise CaptureError(f"{path}: changed while being captured")
        return fh.read()


def fingerprint(head: str, items: list[dict]) -> list:
    return [head] + sorted(
        (
            i["path"],
            i["status"],
            i["kind"],
            i["mode"],
            None if i["data"] is None else sha256(i["data"]),
        )
        for i in items
    )


def capture_local(args: argparse.Namespace, store: Path) -> int:
    if not args.base:
        return usage("--mode local needs --base")
    repo = Repo(args.repo)
    if not repo.toplevel:
        return usage("--mode local needs a repository with a working tree")
    head, items = observe_local(repo)
    gaps = unreproduced_submodules(repo)
    base = args.base
    merge_base = repo.run("merge-base", "--end-of-options", base, head).strip().decode()
    head_tree = repo.tree(head)

    mkdir_private(store)
    tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=store))
    try:
        final: dict[str, tuple[str, str]] = {}
        meta: dict[str, dict] = {}
        blobs = {oid for mode, typ, oid in head_tree.values() if typ == "blob"}
        links = {oid for mode, typ, oid in head_tree.values() if mode == "120000"}
        hashed: dict[str, tuple[str, bytes]] = {}
        # Keep the bytes only of symlink blobs (their targets); hash the rest.
        repo.cat_blobs(
            blobs,
            lambda oid, data: hashed.__setitem__(
                oid, (sha256(data), data if oid in links else b"")
            ),
        )
        for path, (mode, typ, oid) in head_tree.items():
            if typ == "commit":
                final[path] = (mode, sha256(oid.encode()))
                meta[path] = dict(
                    path=path, kind="submodule", mode=mode, status="head", commit=oid
                )
            else:
                final[path] = (mode, hashed[oid][0])
                rec = dict(path=path, mode=mode, status="head", blob=oid)
                if mode not in REGULAR:
                    rec.update(kind=kind_of(mode), target=fsdec(hashed[oid][1]))
                meta[path] = rec
        untracked = []
        for i in items:
            path = i["path"]
            final.pop(path, None)
            if i["status"] == "deleted":
                meta[path] = dict(path=path, status="deleted")
                continue
            if i["status"] == "untracked":
                untracked.append(path)
            if i["data"] is None:  # kind other, or a nested repository
                meta[path] = dict(
                    path=path, kind=i["kind"], mode=i["mode"], status=i["status"]
                )
                continue
            digest_sha = sha256(i["data"])
            final[path] = (i["mode"], digest_sha)
            rec = dict(path=path, mode=i["mode"], sha256=digest_sha, status=i["status"])
            if i["kind"] == "file":
                write_private(tmp / "files", path, i["data"])
            elif i["kind"] == "symlink":
                rec.update(kind="symlink", target=fsdec(i["data"]))
            else:
                rec.update(kind="submodule", commit=i["data"].decode())
            meta[path] = rec
        for path, rec in meta.items():
            if path in final and "sha256" not in rec:
                rec["sha256"] = final[path][1]
        digest = digest_of(final, ("merge-base", merge_base))

        run_test_hook(repo)
        head2, items2 = observe_local(repo)
        if fingerprint(head2, items2) != fingerprint(head, items):
            raise CaptureError("working tree changed during capture; discarded")

        ordered = sorted(meta.values(), key=lambda r: fsenc(r["path"]))
        entries = [r for r in ordered if "kind" not in r]
        skipped = [r for r in ordered if "kind" in r]
        manifest = dict(
            version=1,
            mode="local",
            repo=repo.record(),
            head=head,
            base=base,
            merge_base=merge_base,
            digest=digest,
            entries=entries,
            skipped=skipped,
            untracked=untracked,
            unreproduced_submodules=gaps,
        )
        receipt = dict(
            mode="local",
            head=head,
            digest=digest,
            files=sum(1 for e in entries if e["status"] != "deleted"),
            skipped=[dict(path=s["path"], kind=s["kind"]) for s in skipped],
            base=base,
            merge_base=merge_base,
            unreproduced_submodules=gaps,
        )
        return finish(store, tmp, manifest, receipt)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


# --- diff -------------------------------------------------------------------


def load_capture(ref: str, store: Path) -> tuple[Path, dict]:
    """A path (it holds a separator) is read where it points; anything else
    is a capture id and is looked up in the store only, never in the cwd."""
    if os.sep in ref or "/" in ref:
        path = Path(ref)
    else:
        path = store / check_id(ref, "capture")
    try:
        return path, json.loads((path / "capture.json").read_text())
    except (OSError, ValueError) as exc:
        raise CaptureError(f"cannot read capture {ref}: {exc}")


def stored(cap: Path, rel: str, want: str) -> bytes:
    data = (cap / rel).read_bytes()
    if sha256(data) != want:
        raise CaptureError(f"capture file {rel} does not match its manifest")
    return data


def captured_repo(m: dict) -> str:
    """Where to read the captured repository: its checkout, else its git dir,
    else the common git dir, which outlives a removed linked worktree. A
    capture written before `common_dir` was recorded has only the first two."""
    repo = m["repo"]
    for key in ("toplevel", "git_dir", "common_dir"):
        if repo.get(key) and os.path.isdir(repo[key]):
            return repo[key]
    return repo["git_dir"]


def local_diff_text(cap: Path, m: dict, repo_arg: str | None) -> str:
    """The merge-base review diff, rebuilt from the capture (see LOCAL MODE)."""
    where = repo_arg or captured_repo(m)
    with tempfile.TemporaryDirectory(prefix="co-review-snapshot-") as tmp:
        repo = Repo(where)
        objdir = os.path.join(tmp, "objects")
        os.mkdir(objdir)
        env = dict(
            repo.env,
            GIT_INDEX_FILE=os.path.join(tmp, "index"),
            GIT_OBJECT_DIRECTORY=objdir,
            GIT_ALTERNATE_OBJECT_DIRECTORIES=repo.objects,
        )
        repo.run("read-tree", m["head"], env=env)
        # The null id is as long as the repository's ids (SHA-1 or SHA-256).
        zero = b"0" * len(m["head"])
        info = []
        for r in m["entries"] + m["skipped"]:
            st, path = r["status"], fsenc(r["path"])
            if st == "head":
                continue
            # An untracked path is rendered as a new file after the diff, so it
            # must not be in the tree; at HEAD it shows as deleted, as live.
            if (
                st in ("deleted", "untracked")
                or r.get("kind") == "other"
                or "sha256" not in r
            ):
                info.append(b"0 " + zero + b"\t" + path)
                continue
            if r.get("kind") == "submodule":
                oid = r["commit"]
            else:
                data = (
                    fsenc(r["target"])
                    if r.get("kind") == "symlink"
                    else stored(cap, "files/" + r["path"], r["sha256"])
                )
                oid = (
                    repo.run(
                        "hash-object",
                        "-w",
                        "--no-filters",
                        "--stdin",
                        stdin=data,
                        env=env,
                    )
                    .strip()
                    .decode()
                )
            info.append(r["mode"].encode() + b" " + oid.encode() + b"\t" + path)
        if info:
            repo.run(
                "update-index",
                "-z",
                "--index-info",
                stdin=b"".join(x + b"\0" for x in info),
                env=env,
            )
        tree = repo.run("write-tree", env=env).strip().decode()
        out = repo.run(
            "diff",
            "--no-ext-diff",
            "--no-color",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            m["merge_base"],
            tree,
            env=env,
        )
    text = fsdec(out)
    by_path = {r["path"]: r for r in m["entries"]}
    links = {r["path"]: r for r in m["skipped"] if r.get("kind") == "symlink"}
    for path in m["untracked"]:
        r = by_path.get(path)
        if r is not None:
            text += rd.untracked_text(path, stored(cap, "files/" + path, r["sha256"]))
        elif path in links:
            # Its recorded target, as the live renderer shows an untracked
            # link (coreview-reviewer-diff.py symlink_text); never followed.
            text += rd.symlink_text(path, links[path]["target"])
        # An untracked nested repository is not rendered.
    return text


def cmd_diff(args: argparse.Namespace, store: Path) -> int:
    cap, m = load_capture(args.capture, store)
    if m.get("mode") == "pr":
        text = fsdec(stored(cap, "raw.diff", m["raw_diff_sha256"]))
    elif m.get("mode") == "local":
        text = local_diff_text(cap, m, args.repo)
    else:
        raise CaptureError(f"capture {args.capture} has unknown mode {m.get('mode')!r}")
    argv = ["--out", args.out]
    if args.config:
        argv += ["--config", args.config]
    if args.root:
        argv += ["--root", args.root]
    for e in args.exclude:
        argv += ["--exclude", e]
    if args.no_default_excludes:
        argv.append("--no-default-excludes")
    if args.json:
        argv.append("--json")
    return rd.main(argv, text=text)


# --- exports ----------------------------------------------------------------


class UsageError(Exception):
    """Bad arguments found after parsing; exit 2."""


def _policy_omits(parts: Iterable[str]) -> bool:
    return any(p.casefold() in _OMITTED_FOLDED for p in parts)


def cites_omitted_path(path: str) -> bool:
    """True when `path` falls under the base exposure policy, so a grader
    reading the export cannot check a finding that cites it.

    Lenient about how a finding spells the path: a leading `./`, `\\`
    separators and repeated slashes are all accepted. The grader export never
    applies a reviewer's extra exclusions, so neither does this."""
    parts = path.strip().replace("\\", "/").split("/")
    return _policy_omits(p for p in parts if p not in ("", "."))


def is_within(path: Path, parent: Path) -> bool:
    """`path` is `parent` or below it, after resolving links. Compared
    case-insensitively, so a case-insensitive filesystem cannot slip past."""
    a = os.path.realpath(path).casefold()
    b = os.path.realpath(parent).casefold().rstrip(os.sep)
    return a == b or a.startswith(b + os.sep)


def exports_dir(arg: str | None) -> Path:
    root = Path(arg) if arg else trial_home() / "exports"
    trusted = home_dir() / ".claude" / "co-review-input"
    if is_within(root, trusted):
        raise UsageError(
            f"exports directory {root} is under {trusted}, which agy's "
            "dispatch trusts whole through --add-dir"
        )
    return root


def check_id(value: str, what: str) -> str:
    if not _ID_RE.match(value):
        raise UsageError(f"{what} {value!r} is not a plain id")
    return value


def remove_tree(p: Path) -> None:
    """Remove a file, link or directory, never following a link."""
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.exists():
        shutil.rmtree(p)


@contextlib.contextmanager
def signals_raise():
    """Turn SIGTERM and SIGHUP into SystemExit so `finally` cleanup runs."""

    def handler(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    old = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            old[sig] = signal.signal(sig, handler)
    except ValueError:  # not the main thread: nothing to install
        pass
    try:
        yield
    finally:
        for sig, h in old.items():
            signal.signal(sig, h)


def lease_path(exports: Path, export_id: str) -> Path:
    return exports / LEASE_DIR / f"{export_id}.json"


@contextlib.contextmanager
def lease_lock(exports: Path):
    """One writer at a time over the leases, so `reclaim` never decides on a
    lease that `lease` or `export` is rewriting."""
    d = exports / LEASE_DIR
    mkdir_private(d)
    fd = os.open(d / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def write_lease(exports: Path, lease: dict) -> None:
    d = exports / LEASE_DIR
    mkdir_private(d)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(lease, fh, indent=1)
        os.replace(tmp, lease_path(exports, lease["export_id"]))
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def read_lease(path: Path) -> dict | None:
    """The lease at `path` if this builder wrote it, else None."""
    try:
        lease = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if (
        not isinstance(lease, dict)
        or lease.get("builder") != LEASE_BUILDER
        or lease.get("export_id") != path.name[: -len(".json")]
        or not _ID_RE.match(str(lease.get("export_id")))
        or not isinstance(lease.get("expires_at"), (int, float))
    ):
        return None
    return lease


def pid_alive(pid: object) -> bool:
    """Whether `pid` names a process this user could signal. An unreaped
    zombie still counts as alive, so a reader's parent must wait() on it."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False  # never kill(0) or kill(-1): those mean process groups
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # EPERM: alive, someone else's
    return True


def read_exclude_file(path: str) -> list[str]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"cannot read exclude file: {exc}")
    out = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        while s.startswith("./"):
            s = s[2:]
        s = s.rstrip("/")
        try:
            out.append(safe_rel(s))
        except CaptureError:
            raise UsageError(f"exclude file names an unsafe path {line!r}")
    return out


def build_tree(
    tmp: Path, cap: Path, m: dict, extra: list[str], repo_arg: str | None
) -> dict:
    """Write the capture's final regular files under `tmp`, minus the policy
    and `extra`. Returns the receipt's path lists."""
    excl = [tuple(e.split("/")) for e in extra]
    omitted: list[str] = []
    excluded: list[str] = []
    skipped: list[dict] = []
    head: dict[str, list[dict]] = {}
    files = 0
    for r in m["entries"]:
        if r.get("status") == "deleted":
            continue
        path = safe_rel(r["path"])
        parts = tuple(path.split("/"))
        if _policy_omits(parts):
            omitted.append(path)
            continue
        if any(parts[: len(e)] == e for e in excl):
            excluded.append(path)
            continue
        if "sha256" not in r:
            raise CaptureError(f"capture entry {path} has no sha256")
        files += 1
        if m["mode"] == "local" and r.get("status") == "head":
            head.setdefault(r["blob"], []).append(r)
        else:
            write_private(tmp, path, stored(cap, "files/" + path, r["sha256"]))
    if head:

        def put(oid: str, data: bytes) -> None:
            for r in head[oid]:
                if sha256(data) != r["sha256"]:
                    raise CaptureError(f"HEAD blob for {r['path']} does not match")
                write_private(tmp, r["path"], data)

        Repo(repo_arg or captured_repo(m)).cat_blobs(head, put)
    for s in m["skipped"]:
        if _policy_omits(s["path"].split("/")):
            omitted.append(s["path"])
        else:
            skipped.append(dict(path=s["path"], kind=s.get("kind")))
    by = lambda p: fsenc(p)  # noqa: E731
    return dict(
        files=files,
        omitted=sorted(omitted, key=by),
        excluded=sorted(excluded, key=by),
        skipped=sorted(skipped, key=lambda s: fsenc(s["path"])),
    )


def cmd_export(args: argparse.Namespace, store: Path) -> int:
    exports = exports_dir(args.exports)
    if args.purpose == "grader" and args.exclude_file:
        raise UsageError(
            "--exclude-file applies to reviewer exports only; a grader "
            "export always uses the base exposure policy"
        )
    extra = read_exclude_file(args.exclude_file) if args.exclude_file else []
    cap, m = load_capture(args.capture, store)
    if m.get("mode") not in ("pr", "local"):
        raise CaptureError(f"capture {args.capture} has unknown mode {m.get('mode')!r}")
    now = time.time()
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    export_id = (
        f"{args.purpose}-{str(m.get('digest', ''))[:12]}-"
        f"{stamp:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    )
    tree = exports / export_id
    tmp = exports / f".tmp-{export_id}"
    lease = dict(
        builder=LEASE_BUILDER,
        version=1,
        export_id=export_id,
        path=str(tree),
        capture_id=m.get("capture_id"),
        purpose=args.purpose,
        owner_pid=args.owner_pid if args.owner_pid is not None else os.getppid(),
        reader_pid=args.reader_pid,
        builder_pid=os.getpid(),
        created_at=now,
        expires_at=now + args.lease_seconds,
    )
    mkdir_private(exports)
    with signals_raise():
        try:
            # The lease first: from here on a crash leaves something reclaim
            # owns, and a signal at any point lands in the cleanup below.
            with lease_lock(exports):
                write_lease(exports, lease)
            tmp.mkdir(mode=0o700)
            parts = build_tree(tmp, cap, m, extra, args.repo)
            os.rename(tmp, tree)
        except BaseException:
            remove_tree(tmp)
            remove_tree(tree)
            with contextlib.suppress(FileNotFoundError):
                lease_path(exports, export_id).unlink()
            raise
    print(
        json.dumps(
            dict(
                export_id=export_id,
                path=str(tree),
                capture_id=m.get("capture_id"),
                purpose=args.purpose,
                **parts,
                lease=dict(
                    owner_pid=lease["owner_pid"],
                    reader_pid=lease["reader_pid"],
                    expires_at=lease["expires_at"],
                ),
            )
        )
    )
    return 0


def cmd_lease(args: argparse.Namespace) -> int:
    exports = exports_dir(args.exports)
    export_id = check_id(args.export, "export")
    if not (exports / LEASE_DIR).is_dir():
        raise CaptureError(f"no lease from this builder for export {export_id}")
    with lease_lock(exports):
        lease = read_lease(lease_path(exports, export_id))
        if lease is None:
            raise CaptureError(f"no lease from this builder for export {export_id}")
        if not (exports / export_id).is_dir():
            raise CaptureError(f"export {export_id} is gone")
        if args.reader_pid is not None:
            lease["reader_pid"] = args.reader_pid
        if args.lease_seconds is not None:
            lease["expires_at"] = time.time() + args.lease_seconds
        write_lease(exports, lease)
    print(json.dumps(lease))
    return 0


def _release(exports: Path, export_id: str) -> str:
    """Caller holds the lease lock. Tree first, lease last, so a release cut
    short still leaves a lease for reclaim to finish."""
    lp = lease_path(exports, export_id)
    if read_lease(lp) is None:
        if lp.exists() or lp.is_symlink():
            raise CaptureError(f"lease {lp} was not written by this builder")
        for p in (exports / export_id, exports / f".tmp-{export_id}"):
            if p.exists() or p.is_symlink():
                raise CaptureError(f"{p} has no lease from this builder; left alone")
        return "absent"
    remove_tree(exports / export_id)
    remove_tree(exports / f".tmp-{export_id}")
    lp.unlink()
    return "released"


def cmd_release(args: argparse.Namespace) -> int:
    exports = exports_dir(args.exports)
    export_id = check_id(args.export, "export")
    if not exports.is_dir():
        print(json.dumps(dict(export_id=export_id, result="absent")))
        return 0
    with signals_raise(), lease_lock(exports):
        result = _release(exports, export_id)
    print(json.dumps(dict(export_id=export_id, result=result)))
    return 0


def cmd_reclaim(args: argparse.Namespace) -> int:
    exports = exports_dir(args.exports)
    out: dict[str, list] = dict(reclaimed=[], kept=[], ignored=[])
    if (exports / LEASE_DIR).is_dir():
        now = time.time()
        with signals_raise(), lease_lock(exports):
            for lp in sorted((exports / LEASE_DIR).glob("*.json")):
                eid = lp.name[: -len(".json")]
                lease = read_lease(lp)
                if lease is None:
                    out["ignored"].append(
                        dict(lease=lp.name, reason="not written by this builder")
                    )
                    continue
                if lease["expires_at"] > now:
                    out["kept"].append(dict(export_id=eid, reason="not expired"))
                    continue
                live = [
                    p
                    for p in (
                        lease.get("builder_pid"),
                        lease.get("owner_pid"),
                        lease.get("reader_pid"),
                    )
                    if pid_alive(p)
                ]
                if live:
                    out["kept"].append(dict(export_id=eid, reason=f"live pid {live}"))
                    continue
                _release(exports, eid)
                out["reclaimed"].append(eid)
    print(json.dumps(out))
    return 0


def parse_duration(text: str) -> float:
    hit = re.fullmatch(r"(\d+)([smhd])", text.strip())
    if not hit:
        raise UsageError(f"duration {text!r} is not <n>s|m|h|d")
    return int(hit.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[hit.group(2)]


def _capture_dir(store: Path, name: str) -> tuple[Path, dict] | None:
    """A capture this builder wrote, or None: not `.tmp-*`, a real directory,
    and a manifest naming this directory. A manifest that cannot be read
    raises OSError rather than read as absent: the trial's purge deletes
    packets on "capture gone"."""
    entry = store / name
    if name.startswith(".tmp-") or entry.is_symlink() or not entry.is_dir():
        return None
    try:
        m = json.loads((entry / "capture.json").read_text())
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return None
    if not isinstance(m, dict) or m.get("capture_id") != name:
        return None
    return entry, m


def capture_created(manifest: dict) -> float | None:
    """A capture manifest's `created_at` as epoch seconds, None when unreadable."""
    try:
        return (
            dt.datetime.strptime(manifest["created_at"], "%Y-%m-%dT%H:%M:%SZ")
            .replace(tzinfo=dt.timezone.utc)
            .timestamp()
        )
    except (KeyError, TypeError, ValueError):
        return None


def find_capture(store: Path, name: str) -> tuple[Path, dict] | None:
    """The capture `name` in `store` and its manifest, or None (see
    _capture_dir). The trial's purge reads captures through this."""
    return _capture_dir(store, check_id(name, "capture"))


def purge_captures(store: Path, cutoff: float) -> dict[str, list]:
    """Delete every capture created before `cutoff` (epoch seconds):
    {"purged", "kept", "ignored"} capture names, and "errors", one
    {"capture", "error"} per entry whose manifest could not be read. An
    unreadable entry is left alone; the sweep goes on past it."""
    out: dict[str, list] = dict(purged=[], kept=[], ignored=[], errors=[])
    for entry in sorted(store.iterdir()) if store.is_dir() else []:
        if entry.name.startswith(".tmp-"):
            continue
        try:
            found = _capture_dir(store, entry.name)
        except OSError as exc:
            out["errors"].append({"capture": entry.name, "error": str(exc)[:200]})
            continue
        created = None if found is None else capture_created(found[1])
        if created is None:
            out["ignored"].append(entry.name)
        elif created < cutoff:
            shutil.rmtree(entry)
            out["purged"].append(entry.name)
        else:
            out["kept"].append(entry.name)
    return out


def purge_one(store: Path, name: str) -> str:
    """Delete one capture: "purged", or "absent" when it is already gone.
    CaptureError when the entry is not a capture this builder wrote."""
    name = check_id(name, "capture")
    entry = store / name
    if not (entry.exists() or entry.is_symlink()):
        return "absent"
    if _capture_dir(store, name) is None:
        raise CaptureError(f"{entry} is not a capture this builder wrote; left alone")
    shutil.rmtree(entry)
    return "purged"


def cmd_purge_captures(args: argparse.Namespace, store: Path) -> int:
    cutoff = time.time() - parse_duration(args.older_than)
    print(json.dumps(purge_captures(store, cutoff)))
    return 0


def cmd_purge_capture(args: argparse.Namespace, store: Path) -> int:
    name = check_id(args.capture, "capture")
    print(json.dumps(dict(capture_id=name, result=purge_one(store, name))))
    return 0


# --- cli --------------------------------------------------------------------


def usage(msg: str) -> int:
    print(f"co-review-snapshot: {msg}", file=sys.stderr)
    return 2


def non_negative(text: str) -> int:
    n = int(text)
    if n < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    ap.add_argument(
        "--store", help="captures directory (default: see module docstring)"
    )
    ap.add_argument(
        "--exports", help="exports directory (default: see module docstring)"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--mode", choices=("pr", "local"), required=True)
    c.add_argument("--head")
    c.add_argument("--raw-diff")
    c.add_argument("--base")
    c.add_argument("--repo", default=".")
    d = sub.add_parser("diff")
    d.add_argument("--capture", required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--repo")
    d.add_argument("--config")
    d.add_argument("--root")
    d.add_argument("--exclude", action="append", default=[])
    d.add_argument("--no-default-excludes", action="store_true")
    d.add_argument("--json", action="store_true")
    e = sub.add_parser("export")
    e.add_argument("--capture", required=True)
    e.add_argument("--purpose", choices=("reviewer", "grader"), required=True)
    e.add_argument("--exclude-file")
    e.add_argument("--lease-seconds", type=non_negative, default=DEFAULT_LEASE_SECONDS)
    e.add_argument("--owner-pid", type=int)
    e.add_argument("--reader-pid", type=int)
    e.add_argument("--repo")
    le = sub.add_parser("lease")
    le.add_argument("--export", required=True)
    le.add_argument("--reader-pid", type=int)
    le.add_argument("--lease-seconds", type=non_negative)
    r = sub.add_parser("release")
    r.add_argument("--export", required=True)
    sub.add_parser("reclaim")
    pc = sub.add_parser("purge-captures")
    pc.add_argument("--older-than", required=True)
    p1 = sub.add_parser("purge-capture")
    p1.add_argument("--capture", required=True)
    args = ap.parse_args(argv)
    store = store_dir(args.store)
    try:
        if args.cmd == "diff":
            return cmd_diff(args, store)
        if args.cmd == "export":
            return cmd_export(args, store)
        if args.cmd == "lease":
            return cmd_lease(args)
        if args.cmd == "release":
            return cmd_release(args)
        if args.cmd == "reclaim":
            return cmd_reclaim(args)
        if args.cmd == "purge-captures":
            return cmd_purge_captures(args, store)
        if args.cmd == "purge-capture":
            return cmd_purge_capture(args, store)
        return (capture_pr if args.mode == "pr" else capture_local)(args, store)
    except UsageError as exc:
        return usage(str(exc))
    except (CaptureError, OSError) as exc:
        print(f"co-review-snapshot: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
