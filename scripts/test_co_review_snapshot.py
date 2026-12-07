#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-snapshot.py (stdlib unittest, temp git
repos only, no network, no gh)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.store = base / "store"
        self.scratch = base / "scratch"
        self.scratch.mkdir()
        self.repo.mkdir()
        os.environ["CO_REVIEW_TRIAL_HOME"] = str(base / "home")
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

    def snap(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SNAPSHOT), "--store", str(self.store), *args],
            cwd=self.repo,
            env=dict(os.environ, **(env or {})),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def capture(self, *args: str, env: dict | None = None) -> dict:
        p = self.snap("capture", *args, env=env)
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
        p = subprocess.run(
            [
                sys.executable,
                str(SNAPSHOT),
                "--store",
                str(self.store),
                "diff",
                "--capture",
                receipt["capture_id"],
                "--out",
                str(out),
                *opts,
            ],
            cwd=self.scratch,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.decode().replace(str(out), "OUT"), out.read_bytes()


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
        spec = importlib.util.spec_from_file_location("snapshot", SNAPSHOT)
        assert spec and spec.loader
        snapshot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(snapshot)
        bin_dir = self.scratch / "bin"
        bin_dir.mkdir()
        real = shutil.which("git")
        assert real
        fake = bin_dir / "git"
        fake.write_text(FAKE_GIT.format(python=sys.executable, real=real))
        fake.chmod(0o755)
        repo = snapshot.Repo(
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
        except snapshot.CaptureError as exc:
            raise AssertionError(f"refused: {exc}") from exc
        return got

    def test_complete_batch_is_read(self) -> None:
        self.assertEqual(self.run_with("ok"), [b"keep\n", APP_V1.encode()])

    def test_short_last_blob_is_refused(self) -> None:
        with self.assertRaisesRegex(AssertionError, "refused: .*partway"):
            self.run_with("short")

    def test_missing_trailing_newline_is_refused(self) -> None:
        with self.assertRaisesRegex(AssertionError, "refused: .*partway"):
            self.run_with("no-newline")

    def test_failed_cat_file_is_refused(self) -> None:
        with self.assertRaisesRegex(AssertionError, "refused: .*exited 1"):
            self.run_with("exit")


if __name__ == "__main__":
    unittest.main(verbosity=1)
