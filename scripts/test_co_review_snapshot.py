#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-snapshot.py (stdlib unittest, temp git
repos only, no network, no gh)."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "co-review-snapshot.py"
REVIEWER_DIFF = HERE / "coreview-reviewer-diff.py"

# Every git call here, and in the scripts under test, inherits this env.
os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
for k, v in {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}.items():
    os.environ[k] = v
os.environ.pop("CO_REVIEW_SNAPSHOT_TEST_MID_CAPTURE", None)

LOCK_V1 = "".join(f"pkg{i} = {i}\n" for i in range(8))
LOCK_V2 = LOCK_V1.replace("pkg3 = 3", "pkg3 = 33") + "pkg9 = 9\n"
APP_V1 = "def outer():\n" + "".join(f"    x{i} = {i}\n" for i in range(10))


def load_snapshot_module():
    spec = importlib.util.spec_from_file_location("snapshot_mod", SNAPSHOT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SNAP = load_snapshot_module()


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.store = base / "store"
        self.scratch = base / "scratch"
        self.scratch.mkdir()
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.write("app.py", APP_V1)
        self.write("keep.txt", "keep\n")
        self.write("gone.txt", "gone\n")
        self.write("old_name.txt", "rename me\n" * 3)
        self.write("uv.lock", LOCK_V1)
        os.symlink("keep.txt", self.repo / "link")
        self.commit("base")
        self.base_sha = self.rev("HEAD")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, *args: str, stdin: bytes | None = None) -> bytes:
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            input=stdin,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ).stdout

    def rev(self, r: str) -> str:
        return self.git("rev-parse", r).decode().strip()

    def write(self, rel: str, text: str) -> None:
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def add_submodule(self) -> str:
        """A checked-out nested repository staged as a gitlink at `sub` (no
        `submodule add`, so no protocol or network)."""
        sub = self.repo / "sub"
        sub.mkdir()

        def run(*args: str) -> bytes:
            return subprocess.run(
                ["git", *args],
                cwd=sub,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ).stdout

        run("init", "-q", "-b", "main")
        (sub / "inner.txt").write_text("inner\n")
        run("add", "-A")
        run("commit", "-q", "--no-verify", "-m", "inner")
        oid = run("rev-parse", "HEAD").decode().strip()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{oid},sub")
        return oid

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", msg)

    def snap(
        self,
        *args: str,
        env: dict | None = None,
        cwd: Path | None = None,
        spawn: bool = False,
    ) -> subprocess.CompletedProcess:
        """Run the script: its `main()` in this process, or, with `spawn`, the
        real command. Spawn where the process itself is under test: its
        environment, its exit status, or a pid it records in a lease."""
        argv = ["--store", str(self.store), *args]
        where = cwd or self.repo
        if spawn:
            return subprocess.run(
                [sys.executable, str(SNAPSHOT), *argv],
                cwd=where,
                env=dict(os.environ, **(env or {})),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        return self.run_main(argv, env or {}, where)

    def run_main(
        self, argv: list[str], env: dict, cwd: Path
    ) -> subprocess.CompletedProcess:
        out, err = io.StringIO(), io.StringIO()
        before = os.getcwd()
        os.chdir(cwd)
        try:
            with (
                mock.patch.dict(os.environ, env),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = SNAP.main(argv)
        finally:
            os.chdir(before)
        return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())

    def capture(self, *args: str, env: dict | None = None, spawn: bool = False) -> dict:
        p = self.snap("capture", *args, env=env, spawn=spawn)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def manifest(self, receipt: dict) -> dict:
        return json.loads((Path(receipt["path"]) / "capture.json").read_text())

    def store_is_empty(self) -> None:
        left = list(self.store.iterdir()) if self.store.exists() else []
        self.assertEqual(left, [], "a failed capture left something in the store")

    def reviewer_diff(
        self, raw: bytes, *opts: str, cwd: Path | None = None
    ) -> tuple[str, bytes]:
        out = self.scratch / "expected.diff"
        p = subprocess.run(
            [sys.executable, str(REVIEWER_DIFF), "--out", str(out), *opts],
            cwd=cwd or self.repo,
            input=raw,
            stdout=subprocess.PIPE,
            check=True,
        )
        return p.stdout.decode(), out.read_bytes()

    def snapshot_diff(self, receipt: dict, *opts: str) -> tuple[str, bytes]:
        out = self.scratch / "got.diff"
        p = self.snap(
            "diff",
            "--capture",
            receipt["capture_id"],
            "--out",
            str(out),
            *opts,
            cwd=self.scratch,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.replace(str(out), "OUT"), out.read_bytes()


class PRMode(Fixture):
    def make_feature(self) -> str:
        """A second branch, left checked out on main, with every section kind."""
        self.git("checkout", "-q", "-b", "feature")
        self.write("app.py", APP_V1.replace("x5 = 5", "x5 = 50"))
        self.write("uv.lock", LOCK_V2)
        self.write("new.txt", "new\n")
        (self.repo / "gone.txt").unlink()
        self.git("mv", "old_name.txt", "new_name.txt")
        (self.repo / "keep.txt").chmod(0o755)
        self.commit("feature")
        feature = self.rev("HEAD")
        self.git("checkout", "-q", "main")
        return feature

    def raw_diff(self, head: str) -> bytes:
        raw = self.git(
            "diff", "--src-prefix=a/", "--dst-prefix=b/", self.base_sha, head
        )
        # A hunk header local git would not write: the replay must keep it.
        edited = raw.replace(b"@@ def outer():", b"@@ custom-context-from-github")
        self.assertNotEqual(raw, edited)
        return edited

    def test_capture_reads_object_store_without_checkout(self) -> None:
        feature = self.make_feature()
        marker = self.scratch / "hook-ran"
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        hook.chmod(0o755)
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(self.raw_diff(feature))

        r = self.capture("--mode", "pr", "--head", feature, "--raw-diff", str(raw_path))

        self.assertFalse(marker.exists(), "a checkout hook fired")
        self.assertEqual(self.rev("HEAD"), self.base_sha)
        self.assertEqual(self.git("status", "--porcelain"), b"")
        cap = Path(r["path"])
        self.assertEqual((cap / "raw.diff").read_bytes(), raw_path.read_bytes())
        for path in ("app.py", "uv.lock", "new.txt", "new_name.txt", "keep.txt"):
            blob = self.git("cat-file", "blob", f"{feature}:{path}")
            self.assertEqual((cap / "files" / path).read_bytes(), blob, path)
        self.assertFalse((cap / "files" / "gone.txt").exists())
        self.assertFalse((cap / ".git").exists())
        self.assertEqual(r["mode"], "pr")
        self.assertEqual(r["head"], feature)
        self.assertEqual(r["files"], 5)
        self.assertIn({"path": "link", "kind": "symlink"}, r["skipped"])
        m = self.manifest(r)
        self.assertTrue(m["expires_at"] > m["created_at"])
        # Store permissions: private directories and files.
        self.assertEqual(stat.S_IMODE(cap.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((cap / "files").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((cap / "capture.json").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((cap / "files" / "app.py").stat().st_mode), 0o600)

    def test_raw_diff_not_matching_head_is_refused(self) -> None:
        feature = self.make_feature()
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(self.raw_diff(feature))
        p = self.snap(
            "capture",
            "--mode",
            "pr",
            "--head",
            self.base_sha,
            "--raw-diff",
            str(raw_path),
        )
        self.assertEqual(p.returncode, 1)
        self.assertIn("head", p.stderr)
        self.store_is_empty()

    def test_diff_replays_the_stored_raw_bytes(self) -> None:
        feature = self.make_feature()
        raw = self.raw_diff(feature)
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(raw)
        r = self.capture("--mode", "pr", "--head", feature, "--raw-diff", str(raw_path))
        raw_path.write_bytes(b"overwritten after capture\n")

        for opts in (
            [],
            ["--json"],
            ["--json", "--exclude", r"\.txt$", "--root", str(self.repo)],
        ):
            want_out, want = self.reviewer_diff(raw, *opts)
            got_out, got = self.snapshot_diff(r, *opts)
            self.assertEqual(got, want, opts)
            self.assertEqual(
                got_out, want_out.replace(str(self.scratch / "expected.diff"), "OUT")
            )
        self.assertIn(b"custom-context-from-github", got)
        self.assertIn(b"[co-review] generated file omitted: uv.lock", got)

    def test_spaced_path_and_typechange_are_accepted(self) -> None:
        # git ends a spaced ---/+++ name with a TAB, and writes a file turned
        # symlink as a deletion section plus a creation section at one path.
        self.git("checkout", "-q", "-b", "feature")
        self.write("a b.txt", "spaced\n")
        (self.repo / "gone.txt").unlink()
        os.symlink("keep.txt", self.repo / "gone.txt")
        self.commit("feature")
        head = self.rev("HEAD")
        raw = self.git(
            "diff", "--src-prefix=a/", "--dst-prefix=b/", self.base_sha, head
        )
        self.assertIn(b"+++ b/a b.txt\t\n", raw)
        self.assertEqual(raw.count(b"diff --git a/gone.txt b/gone.txt"), 2)
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(raw)
        r = self.capture("--mode", "pr", "--head", head, "--raw-diff", str(raw_path))
        self.assertEqual(
            (Path(r["path"]) / "files" / "a b.txt").read_text(), "spaced\n"
        )
        self.assertIn({"path": "gone.txt", "kind": "symlink"}, r["skipped"])

    def test_c_quoted_paths_are_resolved(self) -> None:
        # git C-quotes a path with a quote, a TAB or non-ASCII bytes, in the
        # `diff --git` line and in ---/+++; validation must unquote all three.
        quoted_del = "dél.txt"
        self.write(quoted_del, "to delete\n")
        self.commit("quoted base")
        self.base_sha = self.rev("HEAD")
        self.git("checkout", "-q", "-b", "feature")
        (self.repo / quoted_del).unlink()
        names = ['naïve "q".txt', "tab\there.txt"]
        for name in names:
            self.write(name, f"{name}\n")
        self.commit("quoted")
        head = self.rev("HEAD")
        raw = self.git(
            "diff", "--src-prefix=a/", "--dst-prefix=b/", self.base_sha, head
        )
        for needle in (
            b'"b/na\\303\\257ve \\"q\\".txt"',
            b'"b/tab\\there.txt"',
            b'--- "a/d\\303\\251l.txt"',
        ):
            self.assertIn(needle, raw)
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(raw)
        r = self.capture("--mode", "pr", "--head", head, "--raw-diff", str(raw_path))
        for name in names:
            self.assertEqual(
                (Path(r["path"]) / "files" / name).read_text(), f"{name}\n"
            )
        self.assertFalse((Path(r["path"]) / "files" / quoted_del).exists())
        # The unquoted path is the one checked: a wrong blob id on it is caught.
        oid = self.rev(f"{head}:tab\there.txt")[:7]
        bad = raw.replace(f"..{oid}".encode(), b"..1234567", 1)
        self.assertNotEqual(bad, raw)
        raw_path.write_bytes(bad)
        p = self.snap(
            "capture", "--mode", "pr", "--head", head, "--raw-diff", str(raw_path)
        )
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("tab\there.txt: raw diff post-image", p.stderr)

    def test_deletion_still_present_at_head_is_refused(self) -> None:
        feature = self.make_feature()
        raw = self.git(
            "diff",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            self.base_sha,
            feature,
            "--",
            "gone.txt",
        )
        self.assertIn(b"deleted file mode", raw)
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(raw)
        # gone.txt is deleted in the diff but still present at the base.
        p = self.snap(
            "capture",
            "--mode",
            "pr",
            "--head",
            self.base_sha,
            "--raw-diff",
            str(raw_path),
        )
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("gone.txt: deleted in the raw diff but present at head", p.stderr)
        self.store_is_empty()

    def test_raw_diff_changing_during_capture_discards_it(self) -> None:
        feature = self.make_feature()
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(self.raw_diff(feature))
        hook = f"{sys.executable} -c \"open({str(raw_path)!r},'a').write('x')\""
        p = self.snap(
            "capture",
            "--mode",
            "pr",
            "--head",
            feature,
            "--raw-diff",
            str(raw_path),
            env={"CO_REVIEW_SNAPSHOT_TEST_MID_CAPTURE": hook},
        )
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("changed during capture", p.stderr)
        self.store_is_empty()


class LocalMode(Fixture):
    def setUp(self) -> None:
        super().setUp()
        # A committed branch change relative to the base, then local work.
        self.git("checkout", "-q", "-b", "work")
        self.write("app.py", APP_V1.replace("x1 = 1", "x1 = 100"))
        self.write("committed_only.txt", "committed\n")
        self.commit("branch work")

    def local_state(self) -> None:
        self.write(
            "app.py", APP_V1.replace("x1 = 1", "x1 = 100").replace("x8 = 8", "x8 = 800")
        )
        self.write("staged.txt", "staged\n")
        self.git("add", "staged.txt")
        self.write("keep.txt", "keep, edited and unstaged\n")
        self.git("mv", "old_name.txt", "renamed.txt")
        (self.repo / "gone.txt").unlink()
        self.write("uv.lock", LOCK_V2)
        self.write("untracked.txt", "untracked\n")
        self.write("package-lock.json", '{"lockfileVersion": 3}\n')

    def test_captures_final_working_bytes_of_every_change(self) -> None:
        self.local_state()
        r = self.capture("--mode", "local", "--base", "main")
        m = self.manifest(r)
        cap = Path(r["path"])
        by_path = {e["path"]: e for e in m["entries"]}
        for path in (
            "app.py",
            "staged.txt",
            "keep.txt",
            "renamed.txt",
            "uv.lock",
            "untracked.txt",
            "package-lock.json",
        ):
            self.assertEqual(
                (cap / "files" / path).read_bytes(),
                (self.repo / path).read_bytes(),
                path,
            )
        self.assertEqual(by_path["gone.txt"]["status"], "deleted")
        self.assertEqual(by_path["old_name.txt"]["status"], "deleted")
        self.assertEqual(by_path["renamed.txt"]["status"], "changed")
        self.assertEqual(by_path["untracked.txt"]["status"], "untracked")
        self.assertEqual(sorted(m["untracked"]), ["package-lock.json", "untracked.txt"])
        self.assertEqual(r["merge_base"], self.base_sha)
        self.assertEqual(r["head"], self.rev("HEAD"))
        self.assertEqual(r["base"], "main")

    def test_committed_changes_are_not_replayed(self) -> None:
        self.write(
            "app.py", APP_V1.replace("x1 = 1", "x1 = 100").replace("x2 = 2", "x2 = 200")
        )
        r = self.capture("--mode", "local", "--base", "main")
        m = self.manifest(r)
        cap = Path(r["path"])
        self.assertEqual(
            (cap / "files" / "app.py").read_bytes(), (self.repo / "app.py").read_bytes()
        )
        self.assertFalse((cap / "files" / "committed_only.txt").exists())
        by_path = {e["path"]: e for e in m["entries"]}
        self.assertEqual(by_path["committed_only.txt"]["status"], "head")
        self.assertEqual(by_path["app.py"]["status"], "changed")

    def test_symlinks_and_submodules_are_skipped_and_listed(self) -> None:
        self.add_submodule()
        (self.repo / "link").unlink()
        os.symlink("app.py", self.repo / "link")
        os.symlink("keep.txt", self.repo / "untracked_link")
        r = self.capture("--mode", "local", "--base", "main")
        skipped = {(s["path"], s["kind"]) for s in r["skipped"]}
        self.assertLessEqual(
            {("link", "symlink"), ("sub", "submodule"), ("untracked_link", "symlink")},
            skipped,
        )
        cap = Path(r["path"])
        for name in ("link", "sub", "untracked_link"):
            self.assertFalse((cap / "files" / name).exists(), name)
        m = self.manifest(r)
        link = next(s for s in m["skipped"] if s["path"] == "link")
        self.assertEqual(link["target"], "app.py")
        # PR mode: the committed gitlink and symlink are skipped there too.
        self.commit("sub")
        head = self.rev("HEAD")
        raw_path = self.scratch / "raw.diff"
        raw_path.write_bytes(
            self.git("diff", "--src-prefix=a/", "--dst-prefix=b/", self.base_sha, head)
        )
        r = self.capture("--mode", "pr", "--head", head, "--raw-diff", str(raw_path))
        self.assertLessEqual(
            {("link", "symlink"), ("sub", "submodule")},
            {(s["path"], s["kind"]) for s in r["skipped"]},
        )

    def test_change_during_capture_discards_it(self) -> None:
        self.local_state()
        hook = f"{sys.executable} -c \"open('app.py','a').write('# late\\n')\""
        p = self.snap(
            "capture",
            "--mode",
            "local",
            "--base",
            "main",
            env={"CO_REVIEW_SNAPSHOT_TEST_MID_CAPTURE": hook},
        )
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("changed during capture", p.stderr)
        self.assertTrue((self.repo / "app.py").read_text().endswith("# late\n"))
        self.store_is_empty()

    def test_diff_matches_todays_local_reviewer_diff(self) -> None:
        self.local_state()
        self.add_submodule()
        (self.repo / "link").unlink()
        os.symlink("app.py", self.repo / "link")
        (self.repo / "keep.txt").chmod(0o755)
        self.write("gen/__generated__/api.py", "x = 1\n")
        # Today's pipeline: git diff <merge-base> + --untracked, from the root.
        mb = self.git("merge-base", "main", "HEAD").decode().strip()
        raw = self.git("diff", "--src-prefix=a/", "--dst-prefix=b/", mb)
        untracked = (
            self.git("ls-files", "--others", "--exclude-standard", "-z")
            .decode()
            .split("\0")
        )
        opts = ["--json", "--root", str(self.repo)]
        for u in filter(None, untracked):
            opts += ["--untracked", u]
        want_out, want = self.reviewer_diff(raw, *opts)

        objects = self.git("count-objects")
        r = self.capture("--mode", "local", "--base", "main")
        # The capture is frozen: later edits do not reach its diff.
        self.write("app.py", "changed after capture\n")
        self.write("untracked.txt", "changed after capture\n")
        got_out, got = self.snapshot_diff(r, "--json", "--root", str(self.repo))
        self.assertEqual(got, want)
        self.assertEqual(
            got_out, want_out.replace(str(self.scratch / "expected.diff"), "OUT")
        )
        for needle in (
            b"uv.lock",
            b"package-lock.json",
            b"Subproject commit",
            b"new mode 100755",
        ):
            self.assertIn(needle, got)
        self.assertIn(b"generated file omitted: package-lock.json", got)
        # The rebuild wrote no object into the repository itself.
        self.assertEqual(self.git("count-objects"), objects)

    def test_an_untracked_symlink_replays_as_the_live_renderer_shows_it(self) -> None:
        # The replay must match the live diff, so an untracked link comes out
        # as the live --untracked renderer writes it: its target text, the
        # target never read.
        self.local_state()
        outside = self.scratch / "outside-secret.txt"
        outside.write_text("SENTINEL-OUTSIDE\n")
        os.symlink(str(outside), self.repo / "untracked_link")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        got = self.snapshot_diff(r)[1]
        self.assertEqual(got, want)
        self.assertIn(
            b"diff --git a/untracked_link b/untracked_link\nnew file mode 120000\n", got
        )
        self.assertIn(f"+{outside}\n".encode(), got)
        self.assertNotIn(b"SENTINEL-OUTSIDE", got)

    def live_reviewer_diff(self) -> bytes:
        """Today's `--local` pipeline: git diff <merge-base> + --untracked."""
        mb = self.git("merge-base", "main", "HEAD").decode().strip()
        raw = self.git("diff", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", mb)
        opts: list[str] = []
        for u in self.git("ls-files", "--others", "--exclude-standard", "-z").split(
            b"\0"
        ):
            if u:
                opts += ["--untracked", u.decode()]
        return self.reviewer_diff(raw, *opts)[1]

    def test_path_dropped_from_index_but_on_disk(self) -> None:
        # `git rm --cached`: a change against HEAD and untracked at once.
        self.write("keep.txt", "keep, edited\n")
        self.git("rm", "-q", "--cached", "keep.txt")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        self.assertIn("keep.txt", self.manifest(r)["untracked"])
        got = self.snapshot_diff(r)[1]
        self.assertEqual(got, want)
        self.assertIn(b"deleted file mode 100644", got)

    def test_ignored_path_dropped_from_index_is_deleted(self) -> None:
        # `git rm --cached` on an ignored file: not untracked, so the review
        # shows only the deletion and the capture must not keep the file.
        self.write(".gitignore", "keep.txt\n")
        self.git("rm", "-q", "--cached", "keep.txt")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        self.assertNotIn("keep.txt", self.manifest(r)["untracked"])
        got = self.snapshot_diff(r)[1]
        self.assertEqual(got, want)
        self.assertIn(b"deleted file mode 100644", got)

    def test_diff_refuses_a_tampered_stored_file(self) -> None:
        self.write("keep.txt", "keep, edited\n")
        r = self.capture("--mode", "local", "--base", "main")
        (Path(r["path"]) / "files" / "keep.txt").write_text("tampered\n")
        p = self.snap(
            "diff", "--capture", r["capture_id"], "--out", str(self.scratch / "x")
        )
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("does not match its manifest", p.stderr)

    def test_diff_ignores_user_color_config(self) -> None:
        self.write("keep.txt", "keep, edited\n")
        self.git("config", "color.diff", "always")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        got = self.snapshot_diff(r)[1]
        self.assertEqual(got, want)
        self.assertNotIn(b"\x1b[", got)

    def test_symlink_turned_file_without_filemode(self) -> None:
        # core.fileMode=false: a regular file must not inherit 120000.
        self.git("config", "core.fileMode", "false")
        (self.repo / "link").unlink()
        self.write("link", "now a file\n")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        link = next(e for e in self.manifest(r)["entries"] if e["path"] == "link")
        self.assertEqual(link["mode"], "100644")
        self.assertEqual(self.snapshot_diff(r)[1], want)

    def test_sha256_repository(self) -> None:
        self.repo = self.repo.parent / "repo256"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main", "--object-format=sha256")
        self.write("a.txt", "a\n")
        self.write("b.txt", "b\n")
        self.commit("base")
        (self.repo / "b.txt").unlink()
        self.write("new.txt", "untracked\n")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        self.assertEqual(len(r["head"]), 64)
        self.assertEqual(self.snapshot_diff(r)[1], want)

    def test_unmerged_paths_are_refused(self) -> None:
        self.git("checkout", "-q", "-b", "other")
        self.write("keep.txt", "other side\n")
        self.commit("other")
        self.git("checkout", "-q", "work")
        self.write("keep.txt", "work side\n")
        self.commit("work side")
        merged = subprocess.run(
            ["git", "merge", "-q", "other"], cwd=self.repo, capture_output=True
        )
        self.assertNotEqual(merged.returncode, 0, "the merge was meant to conflict")
        p = self.snap("capture", "--mode", "local", "--base", "main", spawn=True)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("unmerged path keep.txt", p.stderr)
        self.store_is_empty()

    def test_untracked_executable_without_filemode_is_the_index_view(self) -> None:
        # core.fileMode=false: `git add` would record 100644, so must the capture.
        self.git("config", "core.fileMode", "false")
        tool = self.repo / "tool.sh"
        self.write("tool.sh", "#!/bin/sh\n")
        tool.chmod(0o644)
        plain = self.capture("--mode", "local", "--base", "main")
        tool.chmod(0o755)
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        entry = next(e for e in self.manifest(r)["entries"] if e["path"] == "tool.sh")
        self.assertEqual(entry["mode"], "100644")
        self.assertEqual(r["digest"], plain["digest"])
        self.assertEqual(self.snapshot_diff(r)[1], want)

    def test_unreproduced_submodules_are_named_in_the_manifest(self) -> None:
        oid = self.add_submodule()
        clean = self.capture("--mode", "local", "--base", "main")
        self.assertEqual(self.manifest(clean)["unreproduced_submodules"], [])
        self.assertEqual(clean["unreproduced_submodules"], [])
        sub = self.repo / "sub"
        # Untracked files alone: the live diff does not mark them, so no gap.
        (sub / "scratch.txt").write_text("untracked\n")
        self.assertNotIn(b"-dirty", self.live_reviewer_diff())
        r = self.capture("--mode", "local", "--base", "main")
        self.assertEqual(r["unreproduced_submodules"], [])
        (sub / "inner.txt").write_text("moved\n")
        subprocess.run(
            ["git", "commit", "-q", "--no-verify", "-am", "moved"], cwd=sub, check=True
        )
        (sub / "inner.txt").write_text("dirty\n")
        r = self.capture("--mode", "local", "--base", "main")
        want = [
            dict(
                path="sub",
                index_commit=oid,
                reasons=[
                    "checked-out commit differs from the index",
                    "tracked changes",
                ],
            )
        ]
        self.assertEqual(self.manifest(r)["unreproduced_submodules"], want)
        self.assertEqual(r["unreproduced_submodules"], want)
        # The gap itself: the rebuilt diff shows the index's gitlink.
        self.assertIn(f"+Subproject commit {oid}\n".encode(), self.snapshot_diff(r)[1])

    def test_caller_git_location_env_is_ignored(self) -> None:
        self.local_state()
        other = self.scratch / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=other, check=True)
        (other / "x.txt").write_text("x\n")
        subprocess.run(["git", "add", "-A"], cwd=other, check=True)
        subprocess.run(
            ["git", "commit", "-q", "--no-verify", "-m", "x"], cwd=other, check=True
        )
        hostile = {
            "GIT_DIR": str(other / ".git"),
            "GIT_WORK_TREE": str(other),
            "GIT_INDEX_FILE": str(other / ".git" / "index"),
            "GIT_PREFIX": "nowhere/",
            "GIT_COMMON_DIR": str(other / ".git"),
            "GIT_OBJECT_DIRECTORY": str(other / ".git" / "objects"),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(other / ".git" / "objects"),
        }
        want = self.live_reviewer_diff()
        plain = self.capture("--mode", "local", "--base", "main")
        r = self.capture("--mode", "local", "--base", "main", env=hostile, spawn=True)
        self.assertEqual(r["head"], self.rev("HEAD"))
        self.assertEqual(r["digest"], plain["digest"])
        out = self.scratch / "hostile.diff"
        p = self.snap(
            "diff",
            "--capture",
            r["capture_id"],
            "--out",
            str(out),
            env=hostile,
            spawn=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(out.read_bytes(), want)
        # The other repository's index was neither read nor written.
        self.assertEqual(
            subprocess.run(
                ["git", "status", "--porcelain"], cwd=other, capture_output=True
            ).stdout,
            b"",
        )

    def test_capture_id_is_read_from_the_store_not_the_cwd(self) -> None:
        self.write("keep.txt", "keep, edited\n")
        want = self.live_reviewer_diff()
        r = self.capture("--mode", "local", "--base", "main")
        # A decoy in the cwd, named like the capture id, holding another diff.
        decoy = self.scratch / r["capture_id"]
        decoy.mkdir()
        raw = b"diff --git a/decoy b/decoy\nnew file mode 100644\n"
        (decoy / "raw.diff").write_bytes(raw)
        (decoy / "capture.json").write_text(
            json.dumps(dict(mode="pr", raw_diff_sha256=hashlib.sha256(raw).hexdigest()))
        )
        got = self.snapshot_diff(r)[1]  # runs with the scratch dir as cwd
        self.assertEqual(got, want)
        self.assertNotIn(b"decoy", got)
        # An id is never a path: a traversal is refused as usage.
        p = self.snap("diff", "--capture", "..", "--out", str(self.scratch / "x"))
        self.assertEqual(p.returncode, 2, p.stderr)

    def test_a_file_swapped_after_its_lstat_is_refused(self) -> None:
        seen = os.lstat(self.repo / "keep.txt")
        os.symlink("keep.txt", self.repo / "swapped_link")
        os.mkfifo(self.repo / "swapped_fifo")
        self.write("swapped_file", "a different file\n")
        for name in ("swapped_link", "swapped_fifo", "swapped_file"):
            with mock.patch.object(SNAP.os, "lstat", return_value=seen):
                with self.assertRaisesRegex(
                    SNAP.CaptureError, f"{name}: changed while being captured"
                ):
                    SNAP.read_working(str(self.repo), name, "untracked", True, {})
        got = SNAP.read_working(str(self.repo), "keep.txt", "changed", True, {})
        self.assertEqual(got["data"], b"keep\n")

    def test_digest_is_stable_and_sensitive(self) -> None:
        self.local_state()
        a = self.capture("--mode", "local", "--base", "main")
        b = self.capture("--mode", "local", "--base", "main")
        self.assertEqual(a["digest"], b["digest"])
        self.assertNotEqual(a["capture_id"], b["capture_id"])
        self.write("untracked.txt", "untracked!\n")
        c = self.capture("--mode", "local", "--base", "main")
        self.assertNotEqual(a["digest"], c["digest"])


FAKE_GIT = """#!{python}
import os, subprocess, sys
REAL = {real!r}
if sys.argv[1:3] == ["cat-file", "--batch"]:
    out = subprocess.run(
        [REAL, "cat-file", "--batch"], input=sys.stdin.buffer.read(),
        stdout=subprocess.PIPE, check=True,
    ).stdout
    mode = os.environ["FAKE_CAT_FILE"]
    if mode == "short":
        out = out[:-3]  # the last blob loses two bytes and its newline
    elif mode == "no-newline":
        out = out[:-1]
    sys.stdout.buffer.write(out)
    sys.stdout.flush()
    sys.exit(1 if mode == "exit" else 0)
os.execv(REAL, [REAL] + sys.argv[1:])
"""


class CatBlobs(Fixture):
    """`cat_blobs` must refuse a batch that cat-file did not finish."""

    def run_with(self, mode: str) -> list[bytes]:
        bin_dir = self.scratch / "bin"
        bin_dir.mkdir(exist_ok=True)
        real = shutil.which("git")
        assert real
        fake = bin_dir / "git"
        fake.write_text(FAKE_GIT.format(python=sys.executable, real=real))
        fake.chmod(0o755)
        repo = SNAP.Repo(
            str(self.repo),
            extra_env={
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "FAKE_CAT_FILE": mode,
            },
        )
        oids = [self.rev("HEAD:keep.txt"), self.rev("HEAD:app.py")]
        got: list[bytes] = []
        try:
            repo.cat_blobs(oids, lambda oid, data: got.append(data))
        except SNAP.CaptureError as exc:
            raise AssertionError(f"refused: {exc}") from exc
        return got

    def test_only_a_finished_batch_is_read(self) -> None:
        with self.subTest("complete batch is read"):
            self.assertEqual(self.run_with("ok"), [b"keep\n", APP_V1.encode()])
        for mode, refusal in (
            ("short", "partway"),
            ("no-newline", "partway"),
            ("exit", "exited 1"),
        ):
            with self.subTest(f"{mode} is refused"):
                with self.assertRaisesRegex(AssertionError, f"refused: .*{refusal}"):
                    self.run_with(mode)


OMITTED = [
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
]


def dead_pid() -> int:
    """The pid of a process that has exited and been reaped."""
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


class Exports(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.exports = Path(self._tmp.name) / "exports"

    def ex(self, *args: str, spawn: bool = False) -> subprocess.CompletedProcess:
        return self.snap("--exports", str(self.exports), *args, spawn=spawn)

    def export(self, *args: str, spawn: bool = False) -> dict:
        """`spawn` when the test runs reclaim over the export: reclaim keeps one
        whose builder still runs, and in-process the builder is this test."""
        p = self.ex("export", *args, spawn=spawn)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def fake_capture(self, files: dict[str, bytes], **extra: object) -> str:
        """A PR-mode capture written straight into the store, so it can hold
        paths git itself refuses to commit, such as `.git/config`."""
        capture_id = "f" * 16 + "-20261207T000000Z-abcdef"
        cap = self.store / capture_id
        (cap / "files").mkdir(parents=True)
        entries = []
        for path, data in sorted(files.items()):
            dest = cap / "files" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            entries.append(
                dict(
                    path=path,
                    mode="100644",
                    sha256=hashlib.sha256(data).hexdigest(),
                    status="head",
                    blob="0" * 40,
                )
            )
        manifest = dict(
            version=1,
            mode="pr",
            capture_id=capture_id,
            digest="f" * 64,
            created_at="2026-12-07T00:00:00Z",
            entries=entries,
            skipped=[],
            untracked=[],
            repo=dict(git_dir=str(self.repo / ".git"), toplevel=str(self.repo)),
        )
        manifest.update(extra)
        (cap / "capture.json").write_text(json.dumps(manifest))
        return capture_id

    def tree_files(self, path: str) -> dict[str, bytes]:
        root = Path(path)
        return {
            str(p.relative_to(root)): p.read_bytes()
            for p in root.rglob("*")
            if p.is_file()
        }

    def exports_empty(self) -> None:
        left = sorted(
            str(p.relative_to(self.exports))
            for p in self.exports.rglob("*")
            if p.name != ".lock" and p.name != ".leases"
        )
        self.assertEqual(left, [], "something was left behind in the exports")

    # --- exposure policy ---

    def test_policy_omits_every_name_at_depth_0_and_3(self) -> None:
        files = {"AGENTS.md": b"agents\n", "uv.lock": LOCK_V2.encode()}
        for name in OMITTED:
            files[f"{name}/inner"] = b"x\n"  # depth 0, as a directory
            files[f"a/b/c/{name}"] = b"y\n"  # depth 3, as a file
            files[f"p/q/r/{name}/inner"] = b"z\n"  # depth 3, as a directory
        files[".Claude/settings.json"] = b"{}"  # names match in any case
        files["src/.GIT"] = b"x"
        receipt = self.export(
            "--capture", self.fake_capture(files), "--purpose", "grader"
        )
        got = self.tree_files(receipt["path"])
        self.assertEqual(sorted(got), ["AGENTS.md", "uv.lock"])
        self.assertEqual(got["uv.lock"], LOCK_V2.encode())
        self.assertEqual(sorted(receipt["omitted"]), sorted(set(files) - set(got)))
        self.assertEqual(stat.S_IMODE(os.stat(receipt["path"]).st_mode), 0o700)

    def test_local_capture_exports_head_blobs_and_working_bytes(self) -> None:
        self.write(".claude/settings.json", "{}\n")
        self.write("deep/x/y/.codex/config.toml", "k = 1\n")
        self.write("AGENTS.md", "rules\n")
        self.commit("config")
        self.write("uv.lock", LOCK_V2)  # changed generated file: stubbed in diff
        self.write("new.txt", "untracked\n")
        (self.repo / "gone.txt").unlink()
        cap = self.capture("--mode", "local", "--base", self.base_sha)
        receipt = self.export("--capture", cap["capture_id"], "--purpose", "reviewer")
        got = self.tree_files(receipt["path"])
        self.assertEqual(
            sorted(got),
            ["AGENTS.md", "app.py", "keep.txt", "new.txt", "old_name.txt", "uv.lock"],
        )
        self.assertEqual(got["uv.lock"], LOCK_V2.encode())
        self.assertEqual(got["keep.txt"], b"keep\n")
        self.assertEqual(
            receipt["omitted"], [".claude/settings.json", "deep/x/y/.codex/config.toml"]
        )
        self.assertEqual(receipt["skipped"], [dict(path="link", kind="symlink")])

    def test_local_capture_outlives_its_linked_worktree(self) -> None:
        linked = Path(self._tmp.name) / "linked"
        self.git("worktree", "add", "-q", "-b", "side", str(linked))
        (linked / "app.py").write_text("changed\n")
        cap = self.capture(
            "--mode", "local", "--base", self.base_sha, "--repo", str(linked)
        )["capture_id"]

        def replay() -> tuple[dict[str, bytes], bytes]:
            receipt = self.export("--capture", cap, "--purpose", "grader")
            out = self.scratch / "replayed.diff"
            p = self.snap("diff", "--capture", cap, "--out", str(out))
            self.assertEqual(p.returncode, 0, p.stderr)
            return self.tree_files(receipt["path"]), out.read_bytes()

        before = replay()
        self.assertEqual(before[0]["keep.txt"], b"keep\n")  # a HEAD blob
        self.git("worktree", "remove", "--force", str(linked))
        self.assertEqual(replay(), before)

    def test_a_capture_without_a_common_dir_still_exports(self) -> None:
        cap = self.capture("--mode", "local", "--base", self.base_sha)["capture_id"]
        path = self.store / cap / "capture.json"
        manifest = json.loads(path.read_text())
        del manifest["repo"]["common_dir"]
        path.write_text(json.dumps(manifest))
        receipt = self.export("--capture", cap, "--purpose", "grader")
        self.assertEqual(self.tree_files(receipt["path"])["keep.txt"], b"keep\n")

    def test_corrupt_capture_leaves_nothing(self) -> None:
        cid = self.fake_capture({"a.txt": b"a\n"})
        (self.store / cid / "files" / "a.txt").write_bytes(b"tampered\n")
        p = self.ex("export", "--capture", cid, "--purpose", "reviewer")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.exports_empty()

    def test_refuses_exports_under_co_review_input(self) -> None:
        home = Path(self._tmp.name) / "h"
        p = self.snap(
            "--exports",
            str(home / ".claude" / "co-review-input" / "x"),
            "export",
            "--capture",
            self.fake_capture({"a": b"a"}),
            "--purpose",
            "reviewer",
            env={"HOME": str(home)},
        )
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("co-review-input", p.stderr)

    def test_policy_names_match_in_any_case_and_whole(self) -> None:
        for path in [".git/config", "a/.Claude/x", "mcp_config.json"]:
            self.assertTrue(SNAP._policy_omits(path.split("/")), path)
        for path in ["AGENTS.md", "src/claude.py", ".github/x", "a/.gitignore"]:
            self.assertFalse(SNAP._policy_omits(path.split("/")), path)
        self.assertEqual(SNAP._OMITTED_FOLDED, {n.casefold() for n in OMITTED})

    def test_each_subcommand_requires_the_directories_it_uses(self) -> None:
        home = Path(self._tmp.name) / "h"
        home.mkdir()
        store, exports = ["--store", str(self.store)], ["--exports", str(self.exports)]
        export = ["export", "--capture", "c", "--purpose", "reviewer"]
        for given, args, missing in [
            ([], ["capture", "--mode", "local", "--base", "main"], "--store"),
            ([], ["diff", "--capture", "c", "--out", "o"], "--store"),
            ([], ["purge-captures", "--older-than", "1d"], "--store"),
            ([], ["purge-capture", "--capture", "c"], "--store"),
            (exports, export, "--store"),
            (store, export, "--exports"),
            (store, ["lease", "--export", "e"], "--exports"),
            (store, ["release", "--export", "e"], "--exports"),
            (store, ["reclaim"], "--exports"),
        ]:
            with self.subTest(args=args, missing=missing):
                p = self.run_main([*given, *args], {"HOME": str(home)}, self.repo)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertIn(f"{args[0]} needs {missing}", p.stderr)
        self.assertEqual(list(home.iterdir()), [])

    # --- extra exclusions ---

    def test_exclude_file_applies_to_reviewer_only(self) -> None:
        cid = self.fake_capture(
            {
                "GEMINI.md": b"g",
                "docs/AGENTS.md": b"a",
                "docs/x.md": b"x",
                "vendor/a/b.md": b"v",
                "vendor_keep/x.md": b"k",
            }
        )
        lst = self.scratch / "exclude.txt"
        lst.write_text(
            "# failed the marker test\nGEMINI.md\n./docs/AGENTS.md\nvendor/\n\n"
        )
        rev = self.export(
            "--capture", cid, "--purpose", "reviewer", "--exclude-file", str(lst)
        )
        # A directory entry removes its subtree; a sibling sharing its prefix stays.
        self.assertEqual(
            sorted(self.tree_files(rev["path"])), ["docs/x.md", "vendor_keep/x.md"]
        )
        self.assertEqual(
            rev["excluded"], ["GEMINI.md", "docs/AGENTS.md", "vendor/a/b.md"]
        )
        p = self.ex(
            "export",
            "--capture",
            cid,
            "--purpose",
            "grader",
            "--exclude-file",
            str(lst),
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn("reviewer exports only", p.stderr)
        grader = self.export("--capture", cid, "--purpose", "grader")
        self.assertEqual(
            sorted(self.tree_files(grader["path"])),
            [
                "GEMINI.md",
                "docs/AGENTS.md",
                "docs/x.md",
                "vendor/a/b.md",
                "vendor_keep/x.md",
            ],
        )

    def test_bad_inputs_fail_cleanly(self) -> None:
        bad = self.scratch / "exclude.bin"
        bad.write_bytes(b"\xff\xfe\n")
        p = self.ex(
            "export",
            "--capture",
            self.fake_capture({"a": b"a"}),
            "--purpose",
            "reviewer",
            "--exclude-file",
            str(bad),
        )
        self.assertEqual(p.returncode, 2, p.stderr)
        p = self.ex("lease", "--export", "missing", "--reader-pid", "1")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertFalse(self.exports.exists(), "lease created the exports dir")

    # --- leases, release, reclaim ---

    def test_release_is_idempotent(self) -> None:
        r = self.export(
            "--capture", self.fake_capture({"a": b"a"}), "--purpose", "reviewer"
        )
        for want in ("released", "absent"):
            p = self.ex("release", "--export", r["export_id"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads(p.stdout)["result"], want)
        self.exports_empty()

    def test_reclaim(self) -> None:
        cid = self.fake_capture({"a": b"a"})
        dead = str(dead_pid())
        alive = subprocess.Popen(["sleep", "60"])
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)
        common = ("--capture", cid, "--purpose", "reviewer", "--owner-pid", dead)
        gone = self.export(
            *common, "--reader-pid", dead, "--lease-seconds", "0", spawn=True
        )
        held = self.export(
            *common, "--reader-pid", str(alive.pid), "--lease-seconds", "0", spawn=True
        )
        fresh = self.export(*common, "--reader-pid", dead, spawn=True)
        foreign = self.exports / "not-ours"
        foreign.mkdir()
        (foreign / "f").write_text("x")
        p = self.ex("reclaim")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["reclaimed"], [gone["export_id"]])
        self.assertEqual(
            sorted(k["export_id"] for k in out["kept"]),
            sorted([held["export_id"], fresh["export_id"]]),
        )
        self.assertFalse(Path(gone["path"]).exists())
        self.assertTrue(Path(held["path"]).is_dir())
        self.assertTrue(Path(fresh["path"]).is_dir())
        self.assertEqual((foreign / "f").read_text(), "x")
        # A directory with no lease is never ours to release either.
        self.assertEqual(self.ex("release", "--export", "not-ours").returncode, 1)
        self.assertTrue(foreign.is_dir())

    def test_reclaim_keeps_a_build_in_progress(self) -> None:
        # An export still being built has an expired lease (--lease-seconds 0)
        # and a dead owner; only its live builder_pid keeps reclaim off it.
        builder = subprocess.Popen(["sleep", "60"])
        self.addCleanup(builder.wait)
        self.addCleanup(builder.kill)
        eid = "reviewer-ffffffffffff-20261207T000000Z-abcdef"
        tmp = self.exports / f".tmp-{eid}"
        tmp.mkdir(parents=True)
        (tmp / "half").write_text("x")
        SNAP.write_lease(
            self.exports,
            dict(
                builder=SNAP.LEASE_BUILDER,
                version=1,
                export_id=eid,
                path=str(self.exports / eid),
                owner_pid=dead_pid(),
                reader_pid=None,
                builder_pid=builder.pid,
                created_at=0,
                expires_at=0,
            ),
        )
        out = json.loads(self.ex("reclaim").stdout)
        self.assertEqual(out["reclaimed"], [])
        self.assertTrue((tmp / "half").exists())
        builder.kill()
        builder.wait()
        out = json.loads(self.ex("reclaim").stdout)
        self.assertEqual(out["reclaimed"], [eid])
        self.exports_empty()

    def test_sigterm_reader_then_release_or_reclaim_leaves_nothing(self) -> None:
        cid = self.fake_capture({"a": b"a", "d/b": b"b"})
        for how in ("release", "reclaim"):
            reader = subprocess.Popen(["sleep", "60"])
            r = self.export(
                "--capture",
                cid,
                "--purpose",
                "reviewer",
                "--owner-pid",
                str(dead_pid()),
                "--lease-seconds",
                "0",
                spawn=True,
            )
            p = self.ex(
                "lease", "--export", r["export_id"], "--reader-pid", str(reader.pid)
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            # While the reader lives, reclaim keeps the expired export.
            self.assertEqual(json.loads(self.ex("reclaim").stdout)["reclaimed"], [])
            reader.send_signal(signal.SIGTERM)
            reader.wait()
            if how == "release":
                p = self.ex("release", "--export", r["export_id"])
            else:
                p = self.ex("reclaim")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.exports_empty()

    def test_sigterm_during_export_leaves_nothing(self) -> None:
        big = {f"d{i}/f{j}": os.urandom(64) for i in range(40) for j in range(50)}
        cid = self.fake_capture(big)
        proc = subprocess.Popen(
            [
                sys.executable,
                str(SNAPSHOT),
                "--store",
                str(self.store),
                "--exports",
                str(self.exports),
                "export",
                "--capture",
                cid,
                "--purpose",
                "reviewer",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        lease_dir = self.exports / ".leases"
        for _ in range(2000):  # wait for the lease, i.e. the build has started
            if lease_dir.is_dir() and any(lease_dir.glob("*.json")):
                break
            time.sleep(0.005)
        proc.send_signal(signal.SIGTERM)
        proc.communicate()
        if proc.returncode == 0:
            self.skipTest("export finished before SIGTERM arrived")
        self.exports_empty()

    # --- purge ---

    def test_purge_captures_and_purge_capture(self) -> None:
        old = self.fake_capture({"a": b"a"}, created_at="2026-11-01T00:00:00Z")
        fresh = self.capture("--mode", "local", "--base", self.base_sha)
        (self.store / ".tmp-building").mkdir()
        (self.store / "stray").mkdir()
        p = self.snap("purge-captures", "--older-than", "1d")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["purged"], [old])
        self.assertEqual(out["kept"], [fresh["capture_id"]])
        self.assertEqual(out["ignored"], ["stray"])
        self.assertTrue((self.store / ".tmp-building").is_dir())
        self.assertEqual(
            self.snap("purge-captures", "--older-than", "7x").returncode, 2
        )
        for want in ("purged", "absent"):
            p = self.snap("purge-capture", "--capture", fresh["capture_id"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads(p.stdout)["result"], want)
        self.assertEqual(self.snap("purge-capture", "--capture", "stray").returncode, 1)
        self.assertEqual(self.snap("purge-capture", "--capture", "../x").returncode, 2)

    def test_an_unreadable_capture_is_listed_and_the_sweep_goes_on(self) -> None:
        old = self.fake_capture({"a": b"a"}, created_at="2026-11-01T00:00:00Z")
        bad = self.store / ("0" * 16 + "-20261101T000000Z-badbad")
        (bad / "capture.json").mkdir(parents=True)  # reading it is an OSError
        p = self.snap("purge-captures", "--older-than", "1d")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["purged"], [old])
        self.assertEqual([e["capture"] for e in out["errors"]], [bad.name])
        self.assertTrue(bad.is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=1)
