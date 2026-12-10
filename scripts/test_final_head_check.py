#!/usr/bin/env python3
"""Hermetic tests for scripts/final-head-check.py.

The stamp comments live in the in-memory thread from test_co_review_stamp.py
(its FakeGh), written by co-review-stamp.py's own stamp_body so the check reads
the real marker format rather than a copy. The ancestry cases run against a
throwaway git repo in a temp directory.
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stamp_tests = _load(
    "test_co_review_stamp", ROOT / "scripts" / "test_co_review_stamp.py"
)
check = _load("final_head_check", ROOT / "scripts" / "final-head-check.py")
FakeGh = stamp_tests.FakeGh
REPO, PR = stamp_tests.REPO, stamp_tests.PR
HEAD_A, HEAD_B = stamp_tests.HEAD_A, stamp_tests.HEAD_B
HEAD_C = "c" * 40


def comment(cid, head, login="me", carried=None):
    record = None
    if carried:
        record = {
            "head": head,
            "carried_from": carried,
            "unresolved_findings": 0,
            "verification_open": 0,
            "consult_calls": [],
            "next_round": "no further round",
        }
    body = check.stamp.stamp_body(head, "claude ✅", record)
    return {"id": cid, "login": login, "body": body}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.body = self.tmp / "body.md"
        self.body.write_text("Closes #7\n\nSummary.\n")

    def use(self, fake):
        orig = check.stamp.run_gh
        check.stamp.run_gh = fake.run_gh
        self.addCleanup(setattr, check.stamp, "run_gh", orig)

    def run_check(self, *extra, head=HEAD_B, body=True):
        argv = ["--repo", REPO, "--pr", str(PR)]
        if head:
            argv += ["--head", head]
        if body:
            argv += ["--body-file", str(self.body)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = check.main([*argv, *extra])
        return code, out.getvalue().splitlines()


class VerdictTests(Base):
    def test_reviewed_head_passes_and_clears_a_stale_block(self):
        self.use(FakeGh(comments=[comment(1, HEAD_B)]))
        self.body.write_text(check.block(HEAD_A, None) + "Closes #7\n")
        code, lines = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"HEAD: reviewed sha={HEAD_B}"])
        self.assertEqual(self.body.read_text(), "Closes #7\n")

    def test_carried_stamp_counts_as_seen(self):
        self.use(FakeGh(comments=[comment(1, HEAD_B, carried=HEAD_A)]))
        code, lines = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"HEAD: reviewed sha={HEAD_B} carried_from={HEAD_A}"])

    def test_unreviewed_head_is_marked_at_the_top_once(self):
        self.use(FakeGh(comments=[comment(1, HEAD_A)]))
        code, lines = self.run_check()
        self.assertEqual(code, 3)
        self.assertEqual(
            lines[0], f"HEAD: not reviewed sha={HEAD_B} last_reviewed={HEAD_A}"
        )
        self.assertEqual(lines[1], f"MARKER: final head not reviewed: {HEAD_B}")
        text = self.body.read_text()
        self.assertTrue(text.startswith(check.BLOCK_OPEN))
        self.assertIn(f"final head not reviewed: {HEAD_B}", text)
        self.assertIn("`aaaaaaa`", text)
        self.assertTrue(text.endswith("Closes #7\n\nSummary.\n"))
        # A re-run replaces the block rather than stacking a second one.
        self.run_check()
        self.assertEqual(self.body.read_text(), text)

    def test_no_stamp_at_all_is_not_reviewed(self):
        self.use(FakeGh())
        code, lines = self.run_check()
        self.assertEqual(code, 3)
        self.assertIn(f"HEAD: not reviewed sha={HEAD_B} last_reviewed=none", lines)
        self.assertIn("GUARDED: unknown", lines)
        self.assertIn("last reviewed head is none", self.body.read_text())

    def test_a_strangers_stamp_does_not_count(self):
        self.use(FakeGh(comments=[comment(1, HEAD_B, login="mallory")]))
        code, _ = self.run_check()
        self.assertEqual(code, 3)

    def test_the_repo_owners_stamp_counts(self):
        self.use(FakeGh(comments=[comment(1, HEAD_B, login="owner")]))
        code, _ = self.run_check()
        self.assertEqual(code, 0)

    def test_malformed_trusted_stamps(self):
        broken_evidence = {
            "id": 1,
            "login": "me",
            "body": check.stamp.stamp_body(HEAD_B, "claude ✅")
            + "\n<!-- co-review-evidence v1\n{not json\n-->\n",
        }
        no_head = {
            "id": 1,
            "login": "me",
            "body": check.stamp.MARKER_PREFIX + "v1 -->\nreviewed\n",
        }
        cases = [
            ("unparseable evidence still counts, uncarried", broken_evidence, 0),
            ("no head= on the marker line is skipped", no_head, 3),
        ]
        for name, stamp_comment, want in cases:
            with self.subTest(name):
                self.use(FakeGh(comments=[stamp_comment]))
                code, lines = self.run_check(body=False)
                self.assertEqual(code, want)
                if want == 0:
                    self.assertEqual(lines, [f"HEAD: reviewed sha={HEAD_B}"])

    def test_gh_failure_gives_no_verdict_and_leaves_the_body(self):
        self.use(FakeGh(fail_on="GET", fail_path="comments"))
        before = self.body.read_text()
        code, lines = self.run_check()
        self.assertEqual(code, 1)
        self.assertTrue(lines[0].startswith("HEAD: unknown reason="))
        self.assertEqual(self.body.read_text(), before)

    def test_head_defaults_to_the_prs_head(self):
        fake = FakeGh(comments=[comment(1, HEAD_C)])

        def run_gh(args, stdin=None):
            if args[:2] == ["pr", "view"]:
                return 0, json.dumps({"headRefOid": HEAD_C}), ""
            return fake.run_gh(args, stdin)

        orig = check.stamp.run_gh
        check.stamp.run_gh = run_gh
        self.addCleanup(setattr, check.stamp, "run_gh", orig)
        code, lines = self.run_check(head=None, body=False)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"HEAD: reviewed sha={HEAD_C}"])

    def test_usage_errors(self):
        for argv in (
            ["--repo", "noslash", "--pr", "1"],
            ["--repo", REPO, "--pr", "1", "--head", "abc"],
            ["--repo", REPO, "--pr", "1", "--body-file", str(self.tmp / "missing")],
        ):
            with (
                self.assertRaises(SystemExit) as cm,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                check.main(argv)
            self.assertEqual(cm.exception.code, 2)


class GuardedTests(Base):
    """The unreviewed diff is read from the nearest reviewed ancestor."""

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", path)
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init", "-q", "-b", "main")
        self.first = self.commit("README.md", "one\n")
        self.round2 = self.commit("scripts/guard-old.py", "x = 1\n")
        self.commit("scripts/guard-foreign-worktree.py", "x = 2\n")
        self.commit("hooks/hooks.json", "{}\n")
        self.head = self.commit("docs.md", "prose\n")
        cwd = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, cwd)

    def test_lists_only_guard_and_hook_files_since_the_nearest_reviewed_head(self):
        # The round-2 stamp is the OLDER comment (a login re-stamps one comment),
        # so comment order alone would pick the round-1 head and over-report.
        self.use(
            FakeGh(
                comments=[
                    comment(1, self.round2),
                    comment(2, self.first, login="owner"),
                ]
            )
        )
        code, lines = self.run_check(head=self.head, body=False)
        self.assertEqual(code, 3)
        self.assertEqual(
            lines,
            [
                f"HEAD: not reviewed sha={self.head} last_reviewed={self.round2}",
                f"MARKER: final head not reviewed: {self.head}",
                "GUARDED: hooks/hooks.json",
                "GUARDED: scripts/guard-foreign-worktree.py",
            ],
        )

    def test_no_guarded_line_when_only_prose_moved(self):
        self.use(FakeGh(comments=[comment(1, self.git("rev-parse", "HEAD~1"))]))
        code, lines = self.run_check(head=self.head, body=False)
        self.assertEqual(code, 3)
        self.assertFalse([line for line in lines if line.startswith("GUARDED")])

    def test_the_command_parser_the_guards_import_counts_as_guarded(self):
        self.commit("scripts/bash_command.py", "# parser\n")
        head = self.git("rev-parse", "HEAD")
        self.use(FakeGh(comments=[comment(1, self.head)]))
        code, lines = self.run_check(head=head, body=False)
        self.assertEqual(code, 3)
        self.assertEqual(
            [x for x in lines if x.startswith("GUARDED")],
            ["GUARDED: scripts/bash_command.py"],
        )

    def test_a_script_wired_in_hooks_json_counts_as_guarded(self):
        # Wired in by the unreviewed commits themselves, so the wiring has to
        # be read at the head, not at the reviewed one.
        self.commit(
            "hooks/hooks.json",
            '{"command": "${CLAUDE_PLUGIN_ROOT}/scripts/exit-worktree-guard.sh"}\n',
        )
        self.commit("scripts/exit-worktree-guard.sh", "exit 0\n")
        self.commit("scripts/unwired.sh", "exit 0\n")
        head = self.git("rev-parse", "HEAD")
        self.use(FakeGh(comments=[comment(1, self.head)]))
        code, lines = self.run_check(head=head, body=False)
        self.assertEqual(code, 3)
        self.assertEqual(
            [x for x in lines if x.startswith("GUARDED")],
            ["GUARDED: hooks/hooks.json", "GUARDED: scripts/exit-worktree-guard.sh"],
        )

    def test_a_rebased_away_head_is_named_but_never_diffed(self):
        # A stamped head that exists locally but is not an ancestor: the branch
        # was rebased after the round. Diffing it would list the base's changes.
        self.git("switch", "-q", "-c", "side", self.first)
        side = self.commit("hooks/other.json", "{}\n")
        self.git("switch", "-q", "main")
        self.use(FakeGh(comments=[comment(1, side)]))
        code, lines = self.run_check(head=self.head, body=False)
        self.assertEqual(code, 3)
        self.assertIn(f"HEAD: not reviewed sha={self.head} last_reviewed={side}", lines)
        self.assertEqual(
            [x for x in lines if x.startswith("GUARDED")], ["GUARDED: unknown"]
        )

    def test_missing_commit_reports_unknown(self):
        self.use(FakeGh(comments=[comment(1, HEAD_A)]))
        code, lines = self.run_check(head=self.head, body=False)
        self.assertEqual(code, 3)
        self.assertIn("GUARDED: unknown", lines)


if __name__ == "__main__":
    unittest.main()
