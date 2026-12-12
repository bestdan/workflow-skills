#!/usr/bin/env python3
"""Hermetic tests for scripts/check-prose-refs.py.

Detection and scoping are pure functions and are tested directly. The
end-to-end cases build a throwaway git repo (global config pinned), so the
`git ls-files` scope and the index file (scripts/prose-refs-allow.txt) are
exercised as the gate runs them.
--check-open's `gh` call is stubbed; nothing here touches the network.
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
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-prose-refs.py"

_spec = importlib.util.spec_from_file_location("check_prose_refs", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
cpr = importlib.util.module_from_spec(_spec)
# dataclasses resolve string annotations through sys.modules.
sys.modules[_spec.name] = cpr
_spec.loader.exec_module(cpr)


def refs(text: str) -> list[str]:
    return [ref for _, ref, _ in cpr.find_refs(text)]


class DetectionTest(unittest.TestCase):
    def test_hash_reference(self) -> None:
        self.assertEqual(refs("fixed in #1234."), ["#1234"])
        self.assertEqual(refs("(#42)"), ["#42"])

    def test_single_digit_hash_is_not_a_reference(self) -> None:
        self.assertEqual(refs("step #1 then #2"), [])

    def test_owner_repo_hash_is_one_reference(self) -> None:
        self.assertEqual(refs("see bestdan/dotfiles#7"), ["bestdan/dotfiles#7"])

    def test_tracker_keys(self) -> None:
        self.assertEqual(refs("PRE-650 and PLAT-1"), ["PRE-650", "PLAT-1"])

    def test_github_urls_key_as_owner_repo(self) -> None:
        for kind in ("pull", "issues"):
            with self.subTest(kind=kind):
                self.assertEqual(
                    refs(f"https://github.com/o/r/{kind}/12#discussion_r9"),
                    ["o/r#12"],
                )

    def test_milestones_key_apart_from_issues(self) -> None:
        self.assertEqual(
            refs("https://github.com/o/r/milestone/12 and ../milestone/13"),
            ["o/r/milestone#12", "milestone#13"],
        )

    def test_relative_pull_link(self) -> None:
        self.assertEqual(refs("[x](../pull/88)"), ["#88"])
        self.assertEqual(refs("see (https://…/pull/188)"), ["#188"])
        self.assertEqual(refs("see docs/issues/12"), [])

    def test_words(self) -> None:
        self.assertEqual(
            refs("PR 12, issue 13, pull request #14, Issues 15"),
            ["#12", "#13", "#14", "#15"],
        )

    def test_single_digit_words_are_ordinals(self) -> None:
        self.assertEqual(refs("in PR 1, then PR 2; the same issue #1"), [])

    def test_finding(self) -> None:
        self.assertEqual(refs("finding #3 stands"), ["finding#3"])

    def test_code_spans_and_fences_are_scanned(self) -> None:
        self.assertEqual(
            refs("`gh pr view 1` and `#99`\n```\nPRE-1\n```"), ["#99", "PRE-1"]
        )

    def test_left_out(self) -> None:
        for text in (
            "[a](file.md#section)",
            "[a](file.md#12-step)",
            "[a](#12-heading)",
            "colour #fff and #1a2b3c and #000000",
            "&#123; entity",
            "UTF-8, SHA-256, ISO-8601, GPT-4, RFC-2119",
            "model X-1.2 and v2.267.0",
            "CVE-2024-1234",
            "a-PRE-12 and PRE-12-b",
        ):
            with self.subTest(text=text):
                self.assertEqual(refs(text), [])


class ScopeTest(unittest.TestCase):
    def test_in_scope(self) -> None:
        for path in (
            "README.md",
            "skills/x/SKILL.md",
            "dev_docs/gate-performance.md",
            "evals/README.md",
        ):
            with self.subTest(path=path):
                self.assertTrue(cpr.in_scope(path))

    def test_out_of_scope(self) -> None:
        for path in (
            "CHANGELOG.md",
            "dev_docs/research/a.md",
            "dev_docs/designs/a.md",
            "dev_docs/decisions/a.md",
            "dev_docs/workflow-review/a.md",
            "dev_docs/tasks/a.md",
            "dev_docs/.handoffs/README.md",
            "dev_docs/2026-01-02-note.md",
            "x/2026-01-02-bundle/references/a.md",
            "test/vendor/bats-core/README.md",
            "test/fixtures/lint/README.md",
            "scripts/task-dashboard/fixtures/gh/README.md",
            "scripts/x.py",
        ):
            with self.subTest(path=path):
                self.assertFalse(cpr.in_scope(path))


class IndexTest(unittest.TestCase):
    def entries(self, *lines: str) -> list:
        return [cpr.Entry(i, *line.split(None, 2)) for i, line in enumerate(lines, 1)]

    def test_reason_rules(self) -> None:
        self.assertIsNone(cpr.reason_problem("placeholder an example key"))
        self.assertIsNone(cpr.reason_problem("open-work"))
        self.assertIn("no reason", cpr.reason_problem(""))
        self.assertIn("TODO", cpr.reason_problem("TODO"))
        self.assertIn("not one of", cpr.reason_problem("history"))

    def test_render_keeps_reasons_and_marks_new_todo(self) -> None:
        hits = [cpr.Hit("a.md", 1, "#12", "#12"), cpr.Hit("a.md", 2, "#13", "#13")]
        out = cpr.render_index(
            hits, self.entries("a.md #12 placeholder x", "b.md #9 open-work")
        )
        body = [ln for ln in out.splitlines() if not ln.startswith("#")]
        self.assertEqual(body, ["a.md #12 placeholder x", "a.md #13 TODO"])


class EndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.env = dict(
            os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1"
        )
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, env=self.env)
        (self.root / "scripts").mkdir()
        self.index = self.root / cpr.INDEX_REL

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str, track: bool = True) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if track:
            subprocess.run(
                ["git", "-C", str(self.root), "add", rel], check=True, env=self.env
            )

    def run_main(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, self.env):
            rc = cpr.main(["--root", str(self.root), *args])
        return rc, out.getvalue()

    def test_clean_tree_passes(self) -> None:
        self.write("README.md", "No references here.\n")
        self.assertEqual(self.run_main(), (0, ""))

    def test_unindexed_hit_fails_with_the_fix(self) -> None:
        self.write("README.md", "Added in #1234.\n")
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("README.md:1: '#1234' (#1234) is not indexed", out)
        self.assertIn("state the rule or fact in words", out)
        self.assertIn("dated record", out)
        self.assertIn(cpr.INDEX_REL, out)

    def test_untracked_and_record_files_are_ignored(self) -> None:
        self.write("notes.md", "#1234\n", track=False)
        self.write("dev_docs/decisions/x.md", "#1234\n")
        self.write("dev_docs/2026-01-02-x.md", "#1234\n")
        self.assertEqual(self.run_main()[0], 0)

    def test_indexed_hit_passes(self) -> None:
        self.write("README.md", "Keys look like ABC-12.\n")
        self.index.write_text("README.md ABC-12 placeholder\n")
        self.assertEqual(self.run_main()[0], 0)

    def test_index_line_without_reason_fails(self) -> None:
        self.write("README.md", "ABC-12\n")
        self.index.write_text("README.md ABC-12\n")
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("has no reason", out)

    def test_stale_index_line_fails(self) -> None:
        self.write("README.md", "nothing\n")
        self.index.write_text("README.md ABC-12 placeholder\n")
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("stale", out)

    def test_write_index_seeds_todo_which_fails(self) -> None:
        self.write("README.md", "#1234 and ABC-12\n")
        self.assertEqual(self.run_main("--write-index")[0], 0)
        body = [
            ln for ln in self.index.read_text().splitlines() if not ln.startswith("#")
        ]
        self.assertEqual(body, ["README.md #1234 TODO", "README.md ABC-12 TODO"])
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("TODO", out)

    def test_check_open(self) -> None:
        self.write("README.md", "#15 #16 o/r#7 ABC-1\n")
        self.index.write_text(
            "README.md #15 open-work\nREADME.md #16 open-work\n"
            "README.md o/r#7 open-work\nREADME.md ABC-1 open-work\n"
        )
        states = {"me/repo#15": "open", "me/repo#16": "closed", "o/r#7": "open"}
        with (
            mock.patch.object(cpr, "origin_slug", return_value="me/repo"),
            mock.patch.object(
                cpr, "gh_state", side_effect=lambda s, n: states[f"{s}#{n}"]
            ),
        ):
            rc, out = self.run_main("--check-open")
        self.assertEqual(rc, 1)
        self.assertIn("me/repo#16 is closed", out)
        self.assertNotIn("#15 is", out)
        self.assertIn("note: ", out)
        self.assertIn("ABC-1: not a GitHub reference", out)

    def test_check_open_gh_failure_fails(self) -> None:
        self.write("README.md", "#15\n")
        self.index.write_text("README.md #15 open-work\n")
        with (
            mock.patch.object(cpr, "origin_slug", return_value="me/repo"),
            mock.patch.object(cpr, "gh_state", return_value=None),
        ):
            rc, out = self.run_main("--check-open")
        self.assertEqual(rc, 1)
        self.assertIn("gh could not read me/repo#15", out)

    def test_check_open_notes_what_it_cannot_ask(self) -> None:
        self.write("README.md", "#15 and o/r/milestone/3 o/r#9\n")
        self.write("docs.md", "https://github.com/o/r/milestone/3\n")
        self.index.write_text(
            "README.md #15 open-work\ndocs.md o/r/milestone#3 open-work\n"
            "README.md o/r#9 open-work\n"
        )
        gh = mock.Mock(return_value="open")
        with (
            mock.patch.object(cpr, "origin_slug", return_value=None),
            mock.patch.object(cpr, "gh_state", gh),
        ):
            rc, out = self.run_main("--check-open")
        self.assertEqual(rc, 0, out)
        self.assertIn("README.md #15: not a GitHub reference", out)
        self.assertIn("docs.md o/r/milestone#3: not a GitHub reference", out)
        gh.assert_called_once_with("o/r", "9")

    def test_write_index_reports_dropped_lines(self) -> None:
        self.write("README.md", "#1234\n")
        self.index.write_text("lonely\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(self.run_main("--write-index")[0], 0)
        self.assertIn("dropped", err.getvalue())


if __name__ == "__main__":
    unittest.main()
