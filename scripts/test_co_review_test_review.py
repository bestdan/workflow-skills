#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-test-review.py: the parts with no round.

test_co_review_round.py runs the stages, with this script behind them.
"""

import importlib.util
import io
import json
import os
import re
import select
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / "co-review-test-review.py"
_spec = importlib.util.spec_from_file_location("test_review", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
review = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(review)


class RulesTests(unittest.TestCase):
    def test_a_value_is_the_rest_of_its_line(self):
        line = '''just judge "$TEST_REVIEW_RESULT" --note "a: b # c"'''
        rules = review.parse_rules(
            f"---\n# why\nchecks:\n  - unit tests\n- lint\njudge: {line}\n"
            "wait_minutes: 5\n---\n\njudge: not this\n"
        )
        self.assertEqual(rules["judge"], line)
        self.assertEqual(rules["checks"], ["unit tests", "lint"])
        self.assertEqual((rules["wait_minutes"], rules["review_minutes"]), (5, 30))
        self.assertEqual(rules["artifacts"], [])

    def test_a_file_that_cannot_be_used_is_refused_with_why(self):
        for text, why in (
            ("Hunt for lost checks.", "no front matter"),
            ("---\njudge: x\n", "no front matter"),
            ("---\nsetup: x\n---\n", "no `judge`"),
            ("---\njudge:\n---\n", "needs a value"),
            ("---\njudge: x\nchecks: [a, b]\n---\n", "needs a list"),
            ("---\njudge: x\nwait_minute: 5\n---\n", "unknown key `wait_minute`"),
            ("---\njudge: x\njudge: y\n---\n", "twice"),
            ("---\njudge: x\nwait_minutes: 61\n---\n", "from 1 to 60"),
            ("---\njudge: x\nwait_minutes: 0\n---\n", "from 1 to 60"),
            ("---\njudge: x\nartifacts:\n  - a\n---\n", "no `checks`"),
            (
                "---\njudge: x\nchecks:\n  - c\nartifacts:\n  - ../a\n---\n",
                "cannot be an artifact's name",
            ),
        ):
            with (
                self.subTest(text),
                self.assertRaisesRegex(review.NotDone, re.escape(why)),
            ):
                review.parse_rules(text)


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        for name in ("out", "judge", "old", "new"):
            (self.work / name).mkdir()

    def plan(self, **rules):
        given = {"judge": "true", "judge_minutes": 1, "checks": [], **rules}
        plan = {"rules": given, "commit": "c", "base_branch": "main", "checks": {}}
        return {**plan, "run_id": "r"}

    def quietly(self, call, *args):
        with redirect_stdout(io.StringIO()):
            return call(self.work, *args)

    def saved(self, verb):
        return json.loads((self.work / "out" / f"{verb}.json").read_text())

    def test_a_command_that_hangs_is_stopped_with_what_it_started(self):
        # The child holds the pipe open for as long as it lives.
        pipe = self.work / "pipe"
        os.mkfifo(pipe)
        reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        wait = review.subprocess.Popen.wait

        def wait_once_started(proc, timeout=None):
            # The limit counts from the child's start, so a slow machine cannot
            # reach it with no child there to stop.
            if timeout is not None:
                self.assertTrue(select.select([reader], [], [], 30)[0], "no child")
            return wait(proc, timeout=timeout)

        line = "(echo up; exec sleep 30) >pipe & sleep 10"
        env, log = dict(os.environ), self.work / "log"
        with mock.patch.object(review.subprocess.Popen, "wait", wait_once_started):
            ran = review.run_command(line, self.work, env, 0.01, log)
        self.assertIsNone(ran.code)
        self.assertEqual(os.read(reader, 10), b"up\n")
        # The pipe ends once nothing holds it.
        self.assertTrue(select.select([reader], [], [], 10)[0], "the child lives")
        self.assertEqual(os.read(reader, 10), b"")

    def test_a_result_too_long_for_a_comment_goes_back_to_the_agent(self):
        plan = self.plan(judge="touch ran")
        # The fence around a run of backticks is longer than the run, at both ends.
        for text in ("x" * review.MAX_COMMENT, "`" * 2000 + "x" * 62_000):
            (self.work / "result").write_text(text)
            self.assertEqual(self.quietly(review.check, plan, "check"), review.CORRECT)
            self.assertEqual(self.saved("check")["code"], review.CORRECT)
            self.assertFalse((self.work / "judge/ran").exists())

    def test_a_link_in_the_folder_is_neither_read_nor_written_through(self):
        other = self.work / "judge/other"
        other.write_text("private")
        (self.work / "result").symlink_to(other)
        self.assertEqual(self.quietly(review.check, self.plan(), "check"), 1)
        self.assertIsNone(review.read_out(self.work, "check"))
        # The folder itself can be the link.
        (self.work / "out").rename(self.work / "judge/out")
        (self.work / "out").symlink_to(self.work / "judge/out")
        saved = self.work / "judge/out/start.json"
        saved.write_text('{"needed": false}')
        self.assertIsNone(review.read_out(self.work, "start"))
        with self.assertRaises(OSError):
            review.unlink_plain(self.work / "out/start.json")
        self.assertTrue(saved.exists())
        (self.work / "plan.json").symlink_to(other)
        review.save_plan(self.work, self.plan())
        self.assertEqual(other.read_text(), "private")
        self.assertFalse((self.work / "plan.json").is_symlink())

    def test_what_the_helper_never_writes_counts_as_nothing(self):
        for verb, text in (
            ("start", "{}"),
            ("start", '{"needed": true, "warnings": "x"}'),
            ("check", '{"result": "x"}'),
            ("check", '{"code": 0}'),
            ("check", "[]"),
        ):
            with self.subTest(text):
                (self.work / "out" / f"{verb}.json").write_text(text)
                self.assertIsNone(review.read_out(self.work, verb))

    def test_a_draft_is_not_taken_for_the_result(self):
        (self.work / "result").write_text("x")
        self.assertEqual(self.quietly(review.check, self.plan(), "draft"), 0)
        self.assertIsNone(review.read_out(self.work, "check"))

    def test_the_wait_ends_by_the_limit_or_soon_after_the_result(self):
        plan = {**self.plan(review_minutes=2), "step": 1}
        (self.work / "result").write_text("x")
        for done_at, next_at, ends_at, says in (
            (None, None, 120, "had its 2 minutes"),
            (0, None, 60, "has handed over"),
            (115, None, 120, "has handed over"),
            # The driver has heard of the agent's end, before or after `done`.
            (None, 30, 30, "nothing to do"),
            (0, 30, 30, "nothing to do"),
            (None, 120, 120, "nothing to do"),
            (0, 60, 60, "nothing to do"),
        ):
            with self.subTest(done_at=done_at, next_at=next_at):
                review.save_plan(self.work, plan)
                review.unlink_plain(self.work / "out/done.json")
                now, said = [0.0], io.StringIO()

                def at_this_time():
                    if now[0] == next_at:
                        review.save_plan(self.work, {**plan, "step": 2})
                    if now[0] == done_at:
                        self.quietly(review.hand_over)

                def sleep(seconds):
                    now[0] += seconds
                    at_this_time()

                at_this_time()
                with mock.patch.object(review, "time") as clock, redirect_stdout(said):
                    clock.time.side_effect = lambda: now[0]
                    clock.sleep.side_effect = sleep
                    review.wait(self.work, plan)
                self.assertEqual(now[0], ends_at)
                self.assertIn(says, said.getvalue())

    def test_the_wait_goes_on_without_a_plan_that_can_be_read(self):
        plan = {**self.plan(review_minutes=2), "step": 1}
        for over, ends_at in ((False, 120), (True, 0)):
            with self.subTest(over=over):
                now = [0.0]
                review.replace_plain(self.work / "plan.json", "{")
                if over:
                    review.remove(self.work)
                with mock.patch.object(review, "time") as clock:
                    clock.time.side_effect = lambda: now[0]
                    clock.sleep.side_effect = lambda s: now.__setitem__(0, now[0] + s)
                    self.quietly(review.wait, plan)
                self.assertEqual(now[0], ends_at)

    def test_the_agents_own_folder_is_never_a_link(self):
        elsewhere = self.work / "elsewhere"
        elsewhere.mkdir()
        (self.work / "saved").symlink_to(elsewhere)
        with self.assertRaises(review.NotDone):
            review.start_reviewing(self.work, self.plan(), "/checkout")

    def test_a_copy_goes_back_to_what_setup_left(self):
        """Beyond a changed file: what only git's own rules for files decide."""
        copy, elsewhere = self.work / "new", self.work / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "a").write_text("mine")
        env = review.quiet_git()
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]

        def git(*argv):
            return review.git("-C", str(copy), *who, *argv, env=env).strip()

        git("init", "--quiet", "--template=")
        (copy / "src").mkdir()
        (copy / "src/a").write_text("fine\n")
        (copy / "kept.log").write_text("fine")
        (copy / ".gitignore").write_text("*.log\n")
        git("add", "--force", "src/a", "kept.log", ".gitignore")
        git("commit", "--quiet", "-m", "x")
        commit = git("rev-parse", "HEAD")
        (copy / "made").write_text("by setup")
        (copy / "cache.log").write_text("by setup")
        here = Path.cwd()
        self.addCleanup(os.chdir, here)
        # The driver runs in the checkout that the copies take their objects from.
        os.chdir(copy)
        tree = review.save_copy(copy, commit)
        # A tracked file that is ignored, a folder that is now a link, and a new folder.
        (copy / "kept.log").write_text("planted")
        (copy / "src/a").unlink()
        (copy / "src").rmdir()
        (copy / "src").symlink_to(elsewhere)
        (copy / "made").unlink()
        (copy / "made").mkdir()
        (copy / ".gitattributes").write_text("* text eol=crlf\n")
        (copy / "made/more").write_text("planted")
        review.reset_copy(copy, tree)
        self.assertEqual((copy / "kept.log").read_text(), "fine")
        self.assertFalse((copy / "src").is_symlink())
        self.assertEqual((copy / "src/a").read_bytes(), b"fine\n")
        self.assertEqual((elsewhere / "a").read_text(), "mine")
        self.assertEqual((copy / "made").read_text(), "by setup")
        self.assertEqual((copy / "cache.log").read_text(), "by setup")
        # A link in the copy's own place would send the files somewhere else.
        copy.rename(self.work / "moved")
        copy.symlink_to(elsewhere)
        with self.assertRaises(review.NotDone):
            review.reset_copy(copy, tree)

    def test_a_copy_that_cannot_be_set_up(self):
        for copy, code, key in (("judge", 1, "problem"), ("old", 0, "warnings")):
            with self.subTest(copy):
                plan = self.plan(judge="exit 2", setup=f'[ "${{PWD##*/}}" != {copy} ]')
                self.assertEqual(self.quietly(review.start, plan), code)
                self.assertIn(f"in the {copy} copy", str(self.saved("start")[key]))
                self.assertIsNotNone(review.read_out(self.work, "start"))


class CheckTests(unittest.TestCase):
    def test_an_artifact_that_is_too_large_is_never_downloaded(self):
        size = review.MAX_ARTIFACT + 1
        row = {"id": 1, "name": "a", "expired": False, "size_in_bytes": size}
        with mock.patch.object(review, "listed", return_value=[row]):
            with mock.patch.object(review, "gh") as gh:
                with self.assertRaisesRegex(review.NotDone, "too large"):
                    checks = {"c": {"run": 5, "conclusion": "success"}}
                    review.save_artifacts("o/r", ["a"], checks, Path("unused"))
        gh.assert_not_called()

    def test_the_newest_run_of_a_check_counts(self):
        old = {"id": 1, "name": "a", "status": "completed", "conclusion": "success"}
        new = {"id": 2, "name": "a", "status": "queued", "conclusion": None}
        for rows in ([old, new], [new, old]):
            with mock.patch.object(review, "listed", return_value=rows):
                found = review.check_results("o/r", "c", ["a", "b"])
            self.assertIsNone(found["a"]["conclusion"])
            self.assertIsNone(found["b"])


if __name__ == "__main__":
    unittest.main()
