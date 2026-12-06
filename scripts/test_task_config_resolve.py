#!/usr/bin/env python3
"""Hermetic tests for commands/handlers/assets/task-config-resolve.py.

Stubs the module's run_git() seam so nothing shells out to git. The cases that
matter are the three sources the committed layer can come from, and above all
that they are three and not two: a config tracked here but deleted in the
fetched base must yield an EMPTY layer, not the still-checked-out file, whose
stale `branch_prefix` is the #748 split this whole change exists to close.
"""

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "commands" / "handlers" / "assets" / "task-config-resolve.py"

_spec = importlib.util.spec_from_file_location("task_config_resolve", ASSET)
assert _spec is not None and _spec.loader is not None, f"cannot load {ASSET}"
task_config_resolve = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(task_config_resolve)

TRACKED_IN_BASE = "handler: gh-issue\ngh-issue:\n  branch_prefix: fetched/\n"


class FakeGit:
    """git answers for the three cases, plus the case where git itself fails.

    `tracked` drives `ls-files --error-unmatch` (0 tracked / 1 untracked),
    `base_resolves` drives `rev-parse --verify <base>^{commit}`, `in_base`
    drives `cat-file -e <base>:<path>`, and `broken` makes every call fail with
    a code that is neither 0 nor 1 — the "cannot answer" case, which must never
    be read as untracked.

    `base_resolves=False` and `in_base=False` both make `cat-file -e` exit 128
    in real git, which is exactly why the base is checked separately.
    """

    def __init__(self, tracked=True, in_base=True, broken=False, base_resolves=True):
        self.tracked = tracked
        self.in_base = in_base
        self.broken = broken
        self.base_resolves = base_resolves
        self.calls = []

    def run_git(self, args, root=None):
        self.calls.append(args)
        if self.broken:
            return 128, "", "fatal: not a git repository"
        if args[:2] == ["ls-files", "--error-unmatch"]:
            return (0, "", "") if self.tracked else (1, "", "error: pathspec")
        if args[:2] == ["rev-parse", "--verify"]:
            return (
                (0, "deadbeef\n", "")
                if self.base_resolves
                else (128, "", "fatal: invalid object name 'main'.")
            )
        if args[:2] == ["cat-file", "-e"]:
            return (
                (0, "", "")
                if self.in_base
                else (128, "", "fatal: path ... does not exist")
            )
        if args[0] == "show":
            return 0, TRACKED_IN_BASE, ""
        raise AssertionError(f"unexpected git call: {args}")


class CommittedLayerTests(unittest.TestCase):
    def setUp(self):
        self._real = task_config_resolve.run_git
        self.addCleanup(self._restore)

    def _restore(self):
        task_config_resolve.run_git = self._real

    def _layer(self, git, root=None):
        task_config_resolve.run_git = git.run_git
        return task_config_resolve.committed_layer("main", root=root)

    def test_tracked_and_present_reads_the_fetched_base(self):
        text, source = self._layer(FakeGit(tracked=True, in_base=True))
        self.assertEqual(source, "base")
        self.assertIn("branch_prefix: fetched/", text)

    def test_tracked_but_deleted_in_base_is_empty_not_the_worktree(self):
        # The whole point: the old file is still checked out, so a fallback to
        # the working tree here would hand back a stale prefix.
        text, source = self._layer(FakeGit(tracked=True, in_base=False))
        self.assertEqual(source, "absent")
        self.assertEqual(text, "")

    def test_untracked_reads_the_working_tree(self):
        with contextlib.ExitStack() as stack:
            tmp = stack.enter_context(_temp_repo("handler: gh-issue\n"))
            text, source = self._layer(FakeGit(tracked=False), root=tmp)
        self.assertEqual(source, "worktree")
        self.assertEqual(text, "handler: gh-issue\n")

    def test_untracked_and_missing_is_absent_not_an_error(self):
        with contextlib.ExitStack() as stack:
            tmp = stack.enter_context(_temp_repo(None))
            text, source = self._layer(FakeGit(tracked=False), root=tmp)
        self.assertEqual(source, "absent")
        self.assertEqual(text, "")

    def test_an_unreadable_untracked_config_is_not_absent(self):
        # A directory where the file should be reaches `open()` as an OSError
        # that is NOT FileNotFoundError. Reporting it as a decided empty layer
        # would drop `branch_prefix` silently.
        with contextlib.ExitStack() as stack:
            tmp = stack.enter_context(_temp_repo(None))
            (Path(tmp) / "dev_docs" / "tasks" / ".task-config.yml").mkdir()
            with self.assertRaises(task_config_resolve.GitUnavailable):
                self._layer(FakeGit(tracked=False), root=tmp)

    def test_git_failing_is_not_read_as_untracked(self):
        # Reading a git failure as "untracked" would send a TRACKED config's
        # read to the working tree, which is the stale-prefix case.
        with self.assertRaises(task_config_resolve.GitUnavailable):
            self._layer(FakeGit(broken=True))

    def test_an_unresolvable_base_is_not_a_deleted_config(self):
        # `cat-file -e` exits 128 for BOTH a missing path and a missing
        # revision, so a base that does not resolve would otherwise read as
        # "deleted upstream" and hand back an empty prefix — #748 again.
        with self.assertRaises(task_config_resolve.GitUnavailable):
            self._layer(FakeGit(tracked=True, base_resolves=False))

    def test_the_base_is_verified_before_the_path_is_looked_up(self):
        git = FakeGit(tracked=True, in_base=True)
        self._layer(git)
        verbs = [call[:2] for call in git.calls]
        self.assertLess(
            verbs.index(["rev-parse", "--verify"]),
            verbs.index(["cat-file", "-e"]),
            "an unresolvable base must be caught before it looks like a deletion",
        )

    def test_tracked_ness_is_decided_by_the_index_not_by_base_presence(self):
        git = FakeGit(tracked=True, in_base=True)
        self._layer(git)
        self.assertEqual(git.calls[0][:2], ["ls-files", "--error-unmatch"])


class CliTests(unittest.TestCase):
    def setUp(self):
        self._real = task_config_resolve.run_git
        self.addCleanup(self._restore)

    def _restore(self):
        task_config_resolve.run_git = self._real

    def _run(self, git, root=None):
        task_config_resolve.run_git = git.run_git
        argv = ["committed", "--base", "main"]
        if root is not None:
            argv += ["--root", str(root)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = task_config_resolve.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_prints_the_layer_and_names_its_source(self):
        code, out, err = self._run(FakeGit(tracked=True, in_base=True))
        self.assertEqual(code, 0)
        self.assertIn("branch_prefix: fetched/", out)
        self.assertIn("source: base", err)

    def test_an_empty_layer_still_exits_0(self):
        code, out, err = self._run(FakeGit(tracked=True, in_base=False))
        self.assertEqual(
            code, 0, "an empty committed layer is a decision, not a failure"
        )
        self.assertEqual(out, "")
        self.assertIn("source: absent", err)

    def test_git_unavailable_is_exit_4_with_nothing_on_stdout(self):
        code, out, err = self._run(FakeGit(broken=True))
        self.assertEqual(code, 4)
        self.assertEqual(out, "", "a caller must not overlay a guessed layer")
        self.assertIn("cannot resolve", err)


@contextlib.contextmanager
def _temp_repo(config_text):
    """A directory that may or may not contain dev_docs/tasks/.task-config.yml."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tasks = Path(tmp) / "dev_docs" / "tasks"
        tasks.mkdir(parents=True)
        if config_text is not None:
            (tasks / ".task-config.yml").write_text(config_text)
        yield tmp


task_config = sys.modules["_task_config"]


class RootsTestCase(unittest.TestCase):
    """Config files under fake checkout roots; `checkout_roots` is stubbed so
    nothing shells out to git. roots[0] is this checkout, roots[1] the main."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.here = Path(tmp.name) / "worktree"
        self.main = Path(tmp.name) / "main"
        self.roots = [self.here, self.main]
        real = task_config.checkout_roots
        self.addCleanup(setattr, task_config, "checkout_roots", real)
        task_config.checkout_roots = lambda cwd=None: list(self.roots)

    def write(self, root, name, text):
        path = root / "dev_docs" / "tasks" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = task_config_resolve.main(argv)
        return code, out.getvalue(), err.getvalue()


class HandlerTests(RootsTestCase):
    def test_no_config_anywhere_is_repo_pr_by_default(self):
        code, out, _ = self.run_main(["handler"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "handler: repo-pr\nsource: default\n")

    def test_the_local_override_wins(self):
        self.write(self.here, ".task-config.yml", "handler: gh-issue\n")
        local = self.write(self.here, ".task-config.local.yml", "handler: linear\n")
        code, out, _ = self.run_main(["handler"])
        self.assertEqual(code, 0)
        self.assertIn("handler: linear\n", out)
        self.assertIn(f"source: {local}\n", out)

    def test_a_local_file_without_handler_falls_to_the_committed_one(self):
        self.write(self.here, ".task-config.yml", "handler: jira  # comment\n")
        self.write(self.here, ".task-config.local.yml", "jira:\n  site: x\n")
        self.assertIn("handler: jira\n", self.run_main(["handler"])[1])

    def test_a_linked_worktree_finds_the_main_checkouts_untracked_config(self):
        """The trap the hand-walked `cat "$ROOT/..."` pair fell into: the
        worktree holds no config, so it read as the repo-pr default."""
        self.write(self.main, ".task-config.yml", "handler: gh-issue\n")
        self.assertIn("handler: gh-issue\n", self.run_main(["handler"])[1])

    def test_a_comment_or_empty_value_is_the_default(self):
        for text in ("handler: # todo\n", 'handler: ""\n', "handler:\n"):
            with self.subTest(text=text):
                self.write(self.here, ".task-config.yml", text)
                self.assertIn("handler: repo-pr\n", self.run_main(["handler"])[1])

    def test_this_checkouts_own_copy_beats_the_main_checkouts(self):
        self.write(self.main, ".task-config.yml", "handler: gh-issue\n")
        self.write(self.here, ".task-config.yml", "handler: jira\n")
        self.assertIn("handler: jira\n", self.run_main(["handler"])[1])

    def test_an_unknown_value_exits_3_with_the_message_to_relay(self):
        self.write(self.here, ".task-config.yml", "handler: trello\n")
        code, out, err = self.run_main(["handler", "--verb", "list"])
        self.assertEqual((code, out), (3, ""))
        self.assertIn("Unknown task handler `trello`", err)
        self.assertIn("/task-config", err)

    def test_a_value_this_reader_cannot_parse_exits_4_not_default(self):
        self.write(self.here, ".task-config.yml", "handler: {name: linear}\n")
        code, out, err = self.run_main(["handler"])
        self.assertEqual((code, out), (4, ""))
        self.assertIn("cannot read", err)

    def test_verb_lists_the_files_in_order_as_absolute_paths(self):
        self.write(self.here, ".task-config.yml", "handler: linear\n")
        code, out, _ = self.run_main(["handler", "--verb", "execute"])
        self.assertEqual(code, 0)
        reads = [
            line[len("read: ") :]
            for line in out.splitlines()
            if line.startswith("read: ")
        ]
        self.assertEqual(
            [Path(p).name for p in reads], ["linear-common.md", "linear-claim.md"]
        )
        self.assertTrue(all(Path(p).is_absolute() for p in reads))

    def test_a_verb_with_no_file_for_the_handler_prints_no_read_line(self):
        code, out, _ = self.run_main(["handler", "--verb", "list"])
        self.assertEqual(code, 0)
        self.assertNotIn("read:", out)

    def test_handler_flag_skips_the_config(self):
        self.write(self.here, ".task-config.yml", "handler: {broken\n")
        code, out, _ = self.run_main(
            ["handler", "--handler", "jira", "--verb", "execute"]
        )
        self.assertEqual(code, 0)
        self.assertIn("source: --handler\n", out)
        self.assertTrue(out.rstrip().endswith("jira-claim.md"))

    def test_every_file_the_table_names_exists(self):
        for verb, table in task_config_resolve.VERBS.items():
            for handler, names in table.items():
                self.assertIn(handler, task_config_resolve.HANDLERS)
                for path in task_config_resolve.handler_files(verb, handler):
                    with self.subTest(verb=verb, handler=handler):
                        self.assertTrue(Path(path).is_file(), path)


class GetTests(RootsTestCase):
    def test_a_top_level_key(self):
        self.write(self.here, ".task-config.yml", "archive_after: 30\n")
        self.assertEqual(
            self.run_main(["get", "--key", "archive_after"])[:2], (0, "30\n")
        )

    def test_a_section_key_with_local_winning_leaf_by_leaf(self):
        self.write(
            self.here,
            ".task-config.yml",
            "garden:\n  importance_overlay: a.md\n  other: 1\n",
        )
        self.write(
            self.main,
            ".task-config.local.yml",
            "garden:\n  importance_overlay: 'b.md'\n",
        )
        self.assertEqual(
            self.run_main(["get", "--key", "garden.importance_overlay"])[:2],
            (0, "b.md\n"),
        )
        self.assertEqual(
            self.run_main(["get", "--key", "garden.other"])[:2], (0, "1\n")
        )

    def test_unset_exits_1(self):
        self.write(self.here, ".task-config.yml", "garden:\n  other: 1\n")
        self.assertEqual(self.run_main(["get", "--key", "garden.x"])[:2], (1, ""))
        self.assertEqual(self.run_main(["get", "--key", "archive_after"])[:2], (1, ""))

    def test_a_comment_only_value_is_unset(self):
        self.write(
            self.here, ".task-config.yml", "archive_after: # unset\ngarden:\n  x: # c\n"
        )
        self.assertEqual(self.run_main(["get", "--key", "archive_after"])[:2], (1, ""))
        self.assertEqual(self.run_main(["get", "--key", "garden.x"])[:2], (1, ""))

    def test_a_sequence_under_a_section_exits_4(self):
        for text in (
            "garden:\n- importance_overlay: x\n",
            "garden:\n  - importance_overlay: x\n",
        ):
            with self.subTest(text=text):
                self.write(self.here, ".task-config.yml", text)
                self.assertEqual(
                    self.run_main(["get", "--key", "garden.importance_overlay"])[0], 4
                )

    def test_a_null_section_is_unset(self):
        for text in ("garden: null\n", "garden: ~  # off\n"):
            with self.subTest(text=text):
                self.write(self.here, ".task-config.yml", text)
                self.assertEqual(self.run_main(["get", "--key", "garden.x"])[0], 1)

    def test_quoting_it_does_not_read_exits_4(self):
        for value in ("'it''s'", '"a \\"b\\""', '"abc', '"abc" x'):
            with self.subTest(value=value):
                self.write(self.here, ".task-config.yml", f"archive_after: {value}\n")
                self.assertEqual(self.run_main(["get", "--key", "archive_after"])[0], 4)

    def test_plain_quoting_reads(self):
        for value, want in (("'a' # c", "a"), ('"a # b"', "a # b"), ("''", "")):
            with self.subTest(value=value):
                self.write(self.here, ".task-config.yml", f"branch_prefix: {value}\n")
                self.assertEqual(
                    self.run_main(["get", "--key", "branch_prefix"])[:2],
                    (0, want + "\n"),
                )

    def test_a_nested_key_is_not_read_from_another_section(self):
        self.write(self.here, ".task-config.yml", "a:\n  x: 1\nb:\n  y: 2\n")
        self.assertEqual(self.run_main(["get", "--key", "a.y"])[0], 1)

    def test_a_nested_block_under_the_key_exits_4_not_unset(self):
        for text in (
            "garden:\n  importance_overlay:\n    path: x\n",
            "garden:\n  importance_overlay:\n  - x\n",
        ):
            with self.subTest(text=text):
                self.write(self.here, ".task-config.yml", text)
                self.assertEqual(
                    self.run_main(["get", "--key", "garden.importance_overlay"])[0], 4
                )
        self.write(self.here, ".task-config.yml", "handler:\n  name: linear\n")
        self.assertEqual(self.run_main(["handler"])[0], 4)

    def test_an_empty_value_before_a_sibling_is_unset(self):
        self.write(
            self.here,
            ".task-config.yml",
            "garden:\n  importance_overlay:\n  other: 1\n",
        )
        self.assertEqual(
            self.run_main(["get", "--key", "garden.importance_overlay"])[0], 1
        )

    def test_a_key_deeper_than_two_levels_is_refused(self):
        self.assertEqual(self.run_main(["get", "--key", "a.b.c"])[0], 2)

    def test_a_flow_section_exits_4(self):
        self.write(self.here, ".task-config.yml", "garden: {importance_overlay: x}\n")
        self.assertEqual(
            self.run_main(["get", "--key", "garden.importance_overlay"])[0], 4
        )


class RepoTests(RootsTestCase):
    def setUp(self):
        super().setUp()
        self.gh_calls: list = []
        self.gh_roots: list = []
        self.gh_reply = (0, "bestdan/current\n", "")
        real = task_config_resolve.run_gh
        self.addCleanup(setattr, task_config_resolve, "run_gh", real)

        def fake(args, root=None):
            self.gh_calls.append(args)
            self.gh_roots.append(root)
            return self.gh_reply

        task_config_resolve.run_gh = fake

    def test_the_configured_repo_wins_and_gh_is_not_asked(self):
        self.write(self.main, ".task-config.yml", "gh-issue:\n  repo: bestdan/other\n")
        code, out, err = self.run_main(["repo"])
        self.assertEqual((code, out), (0, "bestdan/other\n"))
        self.assertEqual(self.gh_calls, [])
        self.assertIn(".task-config.yml", err)

    def test_unset_falls_back_to_the_current_repo(self):
        self.write(self.here, ".task-config.yml", "gh-issue:\n  labels: [x]\n")
        code, out, err = self.run_main(["repo"])
        self.assertEqual((code, out), (0, "bestdan/current\n"))
        self.assertIn("gh repo view", err)

    def test_a_gh_failure_exits_4_with_nothing_on_stdout(self):
        for reply in ((1, "", "HTTP 401"), (0, "\n", "")):
            with self.subTest(reply=reply):
                self.gh_reply = reply
                code, out, err = self.run_main(["repo"])
                self.assertEqual((code, out), (4, ""))
                self.assertIn("cannot resolve the repo", err)

    def test_an_empty_configured_repo_falls_back_to_gh(self):
        self.write(self.main, ".task-config.yml", 'gh-issue:\n  repo: ""\n')
        code, out, _ = self.run_main(["repo"])
        self.assertEqual((code, out), (0, "bestdan/current\n"))
        self.assertEqual(len(self.gh_calls), 1)

    def test_gh_runs_in_the_given_root(self):
        code, _, _ = self.run_main(["repo", "--root", str(self.here)])
        self.assertEqual(code, 0)
        self.assertEqual(self.gh_roots, [str(self.here)])

    def test_a_malformed_configured_repo_exits_4_without_asking_gh(self):
        self.write(self.main, ".task-config.yml", "gh-issue:\n  repo: [a\n")
        code, out, _ = self.run_main(["repo"])
        self.assertEqual((code, out), (4, ""))
        self.assertEqual(self.gh_calls, [])


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class CheckoutRootsTests(unittest.TestCase):
    """The real `checkout_roots`, against a main checkout and a linked worktree."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = dict(os.environ)
        # Cleanups run last-in first-out: clear, then restore.
        self.addCleanup(os.environ.update, env)
        self.addCleanup(os.environ.clear)
        # A git hook exports these; they would point the fixture's git at the
        # caller's repo instead of the temp directory.
        for var in [v for v in os.environ if v.startswith("GIT_")]:
            del os.environ[var]
        os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        self.main = Path(tmp.name).resolve() / "main"
        self.main.mkdir()
        git("init", "-q", "-b", "main", cwd=self.main)
        git(
            "-c",
            "user.email=t@example.com",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "init",
            cwd=self.main,
        )
        self.linked = Path(tmp.name).resolve() / "linked"
        git("worktree", "add", "-q", "-b", "side", str(self.linked), cwd=self.main)

    def test_a_linked_worktree_lists_itself_then_the_main_checkout(self):
        self.assertEqual(
            task_config.checkout_roots(self.linked), [self.linked, self.main]
        )

    def test_the_main_checkout_lists_itself_once(self):
        self.assertEqual(task_config.checkout_roots(self.main), [self.main])

    def test_outside_a_checkout_there_are_no_roots(self):
        outside = self.main.parent / "plain"
        outside.mkdir()
        self.assertEqual(task_config.checkout_roots(outside), [])


if __name__ == "__main__":
    unittest.main()
