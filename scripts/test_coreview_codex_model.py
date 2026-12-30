"""Hermetic tests for coreview_codex_model.py."""

import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import coreview_codex_model as codex_model

PIN, STRONG = codex_model.PIN, codex_model.STRONG
ASSESS = Path(__file__).resolve().parent.parent / "skills/assess-task/SKILL.md"


class Choice(unittest.TestCase):
    def test_what_each_change_is_reviewed_with(self):
        for given, model, reason in (
            (("architecture",), STRONG, "architecture"),
            (("standard-pr",), PIN, "standard-pr"),
            # A close call counts from either side.
            (
                ("standard-pr", "architecture"),
                STRONG,
                "standard-pr, runner-up architecture",
            ),
            (
                ("architecture", "standard-pr"),
                STRONG,
                "architecture, runner-up standard-pr",
            ),
            (
                ("mechanical-bulk", "standard-pr"),
                PIN,
                "mechanical-bulk, runner-up standard-pr",
            ),
            # A costly mistake outranks an easy label, and needs none.
            (("standard-pr", None, "auth"), STRONG, "standard-pr, costly: auth"),
            ((None, None, "data"), STRONG, "costly: data"),
            # Size speaks only when there is no profile.
            (("mechanical-bulk", None, None, "very-large"), PIN, "mechanical-bulk"),
            ((None, None, None, "medium"), PIN, "no profile, medium by size"),
            ((None, None, None, "large"), STRONG, "no profile, large by size"),
            ((None,), PIN, "no profile or size"),
        ):
            with self.subTest(given=given):
                self.assertEqual(codex_model.choose(*given), (model, reason))

    def test_every_label_of_assess_task_has_a_model(self):
        rows = re.findall(r"^\| \d+ +\| `([a-z-]+)`", ASSESS.read_text(), re.M)
        self.assertEqual(sorted(rows), sorted(codex_model.MODELS))


class CommandLine(unittest.TestCase):
    def obstacle(self, models, usage="--effort <LEVEL>", error=None):
        def run(argv, **_):
            if error:
                raise error
            said = usage if "--help" in argv else models
            return subprocess.CompletedProcess(argv, 0, said.encode(), b"")

        with mock.patch.object(codex_model.subprocess, "run", run):
            return codex_model.cli_obstacle()

    def test_what_keeps_the_stronger_model_off_the_command_line(self):
        listed = json.dumps({"models": [{"slug": PIN}, {"slug": STRONG}]})
        self.assertEqual(self.obstacle(listed), "")
        without = json.dumps({"models": [{"slug": PIN}]})
        self.assertIn("does not list", self.obstacle(without))
        self.assertIn("update codex", self.obstacle(listed, usage="--model"))
        for bad in ("", "[]", '{"models": null}', '{"models": ["x"]}'):
            with self.subTest(models=bad):
                self.assertIn("could not say", self.obstacle(bad))
        gone = self.obstacle(listed, error=FileNotFoundError("codex"))
        self.assertIn("could not say", gone)


if __name__ == "__main__":
    unittest.main()
