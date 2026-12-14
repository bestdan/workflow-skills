"""Exercise PR guard phases with fixture GitHub responses and a real Git tree."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "guard", Path(__file__).with_name("coreview-pr-guard.py")
)
assert SPEC and SPEC.loader
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


class GuardTests(unittest.TestCase):
    def git(self, *args):
        return guard.read("git", *args).strip()

    def setUp(self):
        git_env = patch.dict(
            os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        )
        git_env.start()
        self.addCleanup(git_env.stop)
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG_COUNT"):
            os.environ.pop(key, None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = Path.cwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        self.git("init", "-b", "topic")
        self.git("config", "user.email", "example@example.com")
        self.git("config", "user.name", "Test User")
        self.git("remote", "add", "origin", "git@github.com:bestdan/demo.git")
        Path("tracked").write_text("before\n")
        self.git("add", "tracked")
        self.git("commit", "-m", "reviewed")
        self.head = self.git("rev-parse", "HEAD")
        self.base = "a" * 40
        self.pr = {
            "state": "OPEN",
            "headRefOid": self.head,
            "baseRefOid": self.base,
            "headRefName": "topic",
            "author": {"login": "bestdan-bot"},
            "headRepository": {"nameWithOwner": "bestdan/demo"},
        }
        self.viewer = "bestdan-bot"
        self.queries = []

    def run_guard(self, phase, *extra, mode="default", reason=None):
        real_read = guard.read

        def fixture(*command):
            if command[0] != "gh":
                return real_read(*command)
            self.queries.append(command)
            if command[1] == "api":
                return self.viewer
            self.assertEqual(
                command[1:7], ("pr", "view", "23", "--repo", "bestdan/demo", "--json")
            )
            return json.dumps(self.pr)

        output = io.StringIO()
        args = [
            phase,
            "--mode",
            mode,
            "--head",
            self.head,
            "--repo",
            "bestdan/demo",
            "--pr",
            "23",
            "--branch",
            "topic",
            *extra,
        ]
        if phase in ("prepare", "dispatch"):
            args += ["--base", self.base]
        with (
            patch.object(guard, "read", side_effect=fixture),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(
                guard.main(args), int(reason is not None), output.getvalue()
            )
        if reason:
            self.assertIn(f"reason={reason}\n", output.getvalue())

    def test_clean_own_pr_and_owner_bot_pair(self):
        self.run_guard("prepare")
        self.run_guard("dispatch")
        self.viewer = "bestdan"
        self.run_guard("fix")
        self.pr["author"] = {"login": "bestdan"}
        self.viewer = "bestdan-bot"
        self.run_guard("dispatch")

    def test_foreign_and_unknown_metadata(self):
        self.pr["author"] = {"login": "somebody-else"}
        self.run_guard("prepare", reason="foreign-author")
        self.pr["author"] = None
        self.run_guard("dispatch", reason="unknown-owner")
        self.pr["state"] = None
        self.run_guard("dispatch", reason="unknown-state")
        self.pr["state"] = "OPEN"
        self.pr["headRefOid"] = None
        self.run_guard("dispatch", reason="unknown-head")

    def test_foreign_head_and_wrong_checkout(self):
        self.pr["headRepository"] = {"nameWithOwner": "fork/demo"}
        self.run_guard("prepare", reason="foreign-head-repo")
        self.pr["headRepository"] = {"nameWithOwner": "bestdan/demo"}
        self.git("switch", "-c", "unrelated")
        self.run_guard("dispatch", reason="wrong-branch")

    def test_own_fork_requires_matching_checkout_remote(self):
        self.pr["headRepository"] = {"nameWithOwner": "bestdan-bot/demo"}
        self.run_guard("prepare")
        self.run_guard("dispatch", reason="wrong-head-remote")
        self.git("remote", "set-url", "origin", "git@github.com:bestdan-bot/demo.git")
        self.run_guard("dispatch")
        self.run_guard("fix")

    def test_dirty_and_local_mode(self):
        Path("untracked").write_text("other session\n")
        self.run_guard("dispatch", reason="dirty-checkout")
        Path("untracked").unlink()
        Path("tracked").write_text("my edits\n")
        self.git("add", "tracked")
        self.run_guard("fix", reason="dirty-checkout")
        self.run_guard("fix", "--with-edits")
        self.queries.clear()
        self.run_guard("dispatch", mode="local")
        self.assertFalse(self.queries)

    def test_read_only_and_explicit_post(self):
        Path("untracked").touch()
        self.pr["author"] = None
        self.run_guard("dispatch", mode="post")
        self.run_guard("publish", mode="post")
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                self.pr["state"] = state
                self.run_guard("prepare", reason=state.lower())
                self.run_guard("fix", reason=state.lower())
                self.run_guard("publish", mode="post", reason=state.lower())
                self.run_guard("dispatch", mode="read-only")

    def test_remote_head_and_base_drift(self):
        self.pr["baseRefOid"] = "b" * 40
        self.run_guard("dispatch", reason="base-moved")
        self.pr["headRefOid"] = "c" * 40
        for phase, options in (
            ("prepare", ()),
            ("dispatch", ()),
            ("fix", ()),
            ("push", ("--fix-commit", self.head, "--remote", "origin")),
        ):
            with self.subTest(phase=phase):
                self.run_guard(phase, *options, reason="head-moved")
        self.run_guard("publish", mode="post", reason="head-moved")

    def test_push_allows_only_the_intended_fix_commit(self):
        self.git("commit", "--allow-empty", "-m", "review fixes")
        fix = self.git("rev-parse", "HEAD")
        options = ("--fix-commit", fix, "--remote", "origin")
        self.run_guard("fix", reason="checkout-head-moved")
        self.run_guard("push", *options)
        self.pr["state"] = "MERGED"
        self.run_guard("push", *options, reason="merged")
        self.pr["state"] = "OPEN"
        self.git(
            "remote", "set-url", "--push", "origin", "git@github.com:foreign/demo.git"
        )
        self.run_guard("push", *options, reason="wrong-head-remote")
        self.git("commit", "--allow-empty", "-m", "unrelated")
        self.run_guard("push", *options, reason="unexpected-fix-commit")
        self.run_guard(
            "push",
            "--fix-commit",
            self.git("rev-parse", "HEAD"),
            "--remote",
            "origin",
            reason="unexpected-fix-commit",
        )

    def test_unreadable_metadata_fails_closed(self):
        with patch.object(
            guard, "read", side_effect=subprocess.TimeoutExpired("gh", 30)
        ):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = guard.main(
                    [
                        "prepare",
                        "--mode",
                        "default",
                        "--pr",
                        "23",
                        "--repo",
                        "bestdan/demo",
                        "--head",
                        self.head,
                    ]
                )
        self.assertEqual(code, 1)
        self.assertIn("reason=read-failed", output.getvalue())


if __name__ == "__main__":
    unittest.main()
