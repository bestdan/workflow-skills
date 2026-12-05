#!/usr/bin/env python3
"""Tests for scripts/purely-verify.py against real git fixtures.

Each case builds a small repo on a `main` base, adds commits on top, and runs
the verifier over main..HEAD, asserting the per-commit line and the exit code.
GIT_CONFIG_GLOBAL=/dev/null keeps a developer's hooks and config out of the
fixture (AGENTS.md, "Shell and script conventions").
"""

import contextlib
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "purely-verify.py"

_spec = importlib.util.spec_from_file_location("purely_verify", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
pv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pv)

FENCE = "`" * 3


def purely(title, commands):
    return f"{title}\n\npurely:\n{FENCE}\n{commands}\n{FENCE}\n"


class PurelyVerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        env = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
            "WORK_TMP_ROOT": str(self.tmp / "work"),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init", "--quiet", "-b", "main", str(self.repo), cwd=self.tmp)
        self.write("names.txt", "old\nold\n")
        self.write(".gitignore", "ignored/\n")
        self.commit("base")
        self.git("switch", "--quiet", "-c", "work")

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def verify(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = pv.main(["--base-ref", "main", "--repo", str(self.repo)])
        return code, out.getvalue().splitlines()

    def test_a_commit_that_matches_its_commands_is_ok(self):
        self.write("names.txt", "new\nnew\n")
        sha = self.commit(
            purely(
                "chore: rename", "sed -i.bak s/old/new/g names.txt\nrm names.txt.bak"
            )
        )
        code, lines = self.verify()
        self.assertEqual(lines, [f"PURELY: ok {sha}", "PURELY: pass count=1"])
        self.assertEqual(code, 0)
        self.assertEqual(self.git("worktree", "list").count("\n"), 1)

    def test_an_extra_hand_edit_is_a_mismatch(self):
        self.write("names.txt", "new\nnew\n")
        self.write("extra.txt", "hand edit\n")
        sha = self.commit(
            purely(
                "chore: rename", "sed -i.bak s/old/new/g names.txt; rm names.txt.bak"
            )
        )
        code, lines = self.verify()
        self.assertEqual(lines[0], f"PURELY: mismatch {sha} paths=extra.txt")
        self.assertEqual(code, 1)

    def test_a_missing_output_is_a_mismatch(self):
        sha = self.commit(
            purely(
                "chore: rename", "sed -i.bak s/old/new/g names.txt; rm names.txt.bak"
            )
        )
        code, lines = self.verify()
        self.assertEqual(lines[0], f"PURELY: mismatch {sha} paths=names.txt")
        self.assertEqual(code, 1)

    def test_a_force_added_ignored_file_is_a_mismatch(self):
        self.write("ignored/out.txt", "x\n")
        self.git("add", "-f", "ignored/out.txt")
        sha = self.commit(
            purely("chore: generate", "mkdir -p ignored && echo x > ignored/out.txt")
        )
        code, lines = self.verify()
        self.assertEqual(lines[0], f"PURELY: mismatch {sha} paths=ignored/out.txt")
        self.assertEqual(code, 1)

    def test_a_failing_command_is_an_error(self):
        sha = self.commit(purely("chore: break", "false\ntrue"))
        code, lines = self.verify()
        self.assertEqual(lines[0], f"PURELY: error {sha} reason=command exited 1")
        self.assertEqual(code, 1)

    def test_a_failure_inside_a_pipeline_is_an_error(self):
        sha = self.commit(purely("chore: break", "false | cat"))
        code, lines = self.verify()
        self.assertEqual(lines[0], f"PURELY: error {sha} reason=command exited 1")
        self.assertEqual(code, 1)

    def test_malformed_blocks_are_errors(self):
        cases = {
            "no fenced block after purely:": "chore: x\n\npurely:\ntrue\n",
            "more than one fenced block": purely("chore: x", "true")
            + f"{FENCE}\ntrue\n{FENCE}\n",
            "more than one purely: line": purely("chore: x", "true") + "purely:\n",
            "unclosed fenced block": f"chore: x\n\npurely:\n{FENCE}\ntrue\n",
            "empty command block": f"chore: x\n\npurely:\n{FENCE}\n\n{FENCE}\n",
        }
        for reason, message in cases.items():
            with self.subTest(reason=reason):
                self.git("reset", "--quiet", "--hard", "main")
                sha = self.commit(message)
                code, lines = self.verify()
                self.assertEqual(
                    lines,
                    [f"PURELY: error {sha} reason={reason}", "PURELY: fail count=1"],
                )
                self.assertEqual(code, 1)

    def test_a_purely_merge_commit_is_an_error(self):
        self.git("switch", "--quiet", "-c", "side", "main")
        self.write("side.txt", "side\n")
        self.commit("side work")
        self.git("switch", "--quiet", "work")
        self.git(
            "merge", "--quiet", "--no-ff", "side", "-m", purely("merge side", "true")
        )
        sha = self.git("rev-parse", "HEAD").strip()
        code, lines = self.verify()
        self.assertIn(
            f"PURELY: error {sha} reason=merge commit cannot be purely", lines
        )
        self.assertEqual(code, 1)

    def test_a_range_with_no_purely_commits_passes(self):
        self.write("names.txt", "hand\n")
        self.commit("fix: an ordinary commit")
        code, lines = self.verify()
        self.assertEqual(lines, ["PURELY: pass count=0"])
        self.assertEqual(code, 0)

    def test_each_commit_replays_on_its_own_parent(self):
        self.write("names.txt", "new\nnew\n")
        first = self.commit(
            purely(
                "chore: rename", "sed -i.bak s/old/new/g names.txt; rm names.txt.bak"
            )
        )
        self.write("names.txt", "hand\n")
        self.commit("fix: hand edit in between")
        self.write("count.txt", "1\n")
        last = self.commit(
            purely("chore: count", "wc -l < names.txt | tr -d ' ' > count.txt")
        )
        code, lines = self.verify()
        self.assertEqual(
            lines, [f"PURELY: ok {first}", f"PURELY: ok {last}", "PURELY: pass count=2"]
        )
        self.assertEqual(code, 0)

    def test_an_unresolvable_ref_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code = pv.main(["--base-ref", "nope", "--repo", str(self.repo)])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
