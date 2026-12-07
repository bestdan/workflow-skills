#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Freeze co-review's reviewed input once, as a capture, and replay it.

A review that reads the live repository can read something other than what
was reviewed: the PR head moves, or a `--local` working tree changes under the
builder. A capture fixes the input once; the reviewer diff and the reviewer
snapshot (#1755) are both derived from it, so they cannot disagree.

  capture --mode pr --head <sha> --raw-diff <path> [--repo <dir>]
  capture --mode local --base <ref> [--repo <dir>]
  diff --capture <id-or-path> --out <path> [--repo <dir>] [--config <yml>]
       [--root <dir>] [--exclude <re>]... [--no-default-excludes] [--json]

Never calls `gh` or the network. Exit 0 ok; 1 capture failed (raw diff does
not match `--head`, input changed during capture, unmerged paths, unreadable
or corrupt capture); 2 usage. `diff` passes coreview-reviewer-diff.py's own
exit code through (3: the diff is empty).

STORE. `--store <dir>`, else `$CO_REVIEW_TRIAL_HOME/captures`, else
`$HOME/.claude/co-review-trial/captures`. Each capture is one directory, 0700,
files 0600, built under `<store>/.tmp-*` and renamed into place only after the
stability check passes, so a failed capture leaves no capture directory:

  <capture_id>/capture.json   manifest: mode, repo, head, base, merge_base,
                              digest, created_at, expires_at (created + 14
                              days, for the purge in #1755), entries, skipped,
                              untracked, raw_diff_sha256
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
addition) and every non-ignored untracked file. Unchanged tracked files are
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
submodule checked out at another commit, or dirty, is not reproduced; and
`.gitattributes` diff drivers are read from the checkout when `diff` runs.

LINKS AND SUBMODULES. Only regular files are captured as files. A symlink is
recorded, never followed, as `skipped` with its target; a gitlink (160000) as
`skipped` with its commit; anything else on disk as `skipped`, kind `other`.
Their metadata lets `diff` reproduce a changed symlink or gitlink exactly as
`git diff` shows it, while the exported snapshot leaves them out. An untracked
symlink or nested repository is listed but not rendered, since rendering it
would mean following it.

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
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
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
        self.env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        self.env.update(extra_env or {})
        self.cwd = where
        self.git_dir = self.run("rev-parse", "--absolute-git-dir").strip().decode()
        top = self._try("rev-parse", "--show-toplevel")
        self.toplevel = top.strip().decode() if top is not None else None
        if self.toplevel:
            self.cwd = self.toplevel
        objects = self.run("rev-parse", "--git-path", "objects").strip().decode()
        self.objects = os.path.abspath(os.path.join(self.cwd, objects))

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


def store_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    home = os.environ.get("CO_REVIEW_TRIAL_HOME") or os.path.join(
        os.environ.get("HOME", str(Path.home())), ".claude", "co-review-trial"
    )
    return Path(home) / "captures"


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
            repo=dict(git_dir=repo.git_dir, toplevel=repo.toplevel),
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
    head_tree = repo.tree(head)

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
        items.append(read_working(top, path, "changed", honour_x, index, head_tree))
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
        items.append(read_working(top, path, "untracked", True, index, head_tree))
    # A path dropped from the index but left on disk (`git rm --cached`) is
    # both a change against HEAD and untracked. Keep the untracked item only:
    # `diff` then shows the deletion plus the new file, as the live review does.
    untracked = {i["path"] for i in items if i["status"] == "untracked"}
    items = [
        i for i in items if i["status"] == "untracked" or i["path"] not in untracked
    ]
    return head, items


def read_working(
    top: str, path: str, status: str, honour_x: bool, index: dict, head_tree: dict
) -> dict:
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
    with open(full, "rb") as fh:
        data = fh.read()
    mode = "100755" if st.st_mode & 0o100 else "100644"
    if not honour_x:
        # As git does: keep a regular previous mode, else a plain file.
        prev = (index.get(path) or head_tree.get(path) or ("100644",))[0]
        mode = prev if prev in REGULAR else "100644"
    return dict(path=path, status=status, kind="file", mode=mode, data=data)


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
            repo=dict(git_dir=repo.git_dir, toplevel=repo.toplevel),
            head=head,
            base=base,
            merge_base=merge_base,
            digest=digest,
            entries=entries,
            skipped=skipped,
            untracked=untracked,
        )
        receipt = dict(
            mode="local",
            head=head,
            digest=digest,
            files=sum(1 for e in entries if e["status"] != "deleted"),
            skipped=[dict(path=s["path"], kind=s["kind"]) for s in skipped],
            base=base,
            merge_base=merge_base,
        )
        return finish(store, tmp, manifest, receipt)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


# --- diff -------------------------------------------------------------------


def load_capture(ref: str, store: Path) -> tuple[Path, dict]:
    path = Path(ref) if os.sep in ref or Path(ref).is_dir() else store / ref
    try:
        return path, json.loads((path / "capture.json").read_text())
    except (OSError, ValueError) as exc:
        raise CaptureError(f"cannot read capture {ref}: {exc}")


def stored(cap: Path, rel: str, want: str) -> bytes:
    data = (cap / rel).read_bytes()
    if sha256(data) != want:
        raise CaptureError(f"capture file {rel} does not match its manifest")
    return data


def local_diff_text(cap: Path, m: dict, repo_arg: str | None) -> str:
    """The merge-base review diff, rebuilt from the capture (see LOCAL MODE)."""
    where = repo_arg or (
        m["repo"]["toplevel"]
        if m["repo"].get("toplevel") and os.path.isdir(m["repo"]["toplevel"])
        else m["repo"]["git_dir"]
    )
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
    for path in m["untracked"]:
        r = by_path.get(path)
        if r is not None:  # untracked symlinks and nested repos are not rendered
            text += rd.untracked_text(path, stored(cap, "files/" + path, r["sha256"]))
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


# --- cli --------------------------------------------------------------------


def usage(msg: str) -> int:
    print(f"co-review-snapshot: {msg}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    ap.add_argument(
        "--store", help="captures directory (default: see module docstring)"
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
    args = ap.parse_args(argv)
    store = store_dir(args.store)
    try:
        if args.cmd == "diff":
            return cmd_diff(args, store)
        return (capture_pr if args.mode == "pr" else capture_local)(args, store)
    except (CaptureError, OSError) as exc:
        print(f"co-review-snapshot: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
