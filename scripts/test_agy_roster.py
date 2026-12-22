"""Hermetic tests for the roster shared by agy review and coding dispatch."""

import contextlib
import io
import subprocess
import sys
import unittest
from unittest import mock

import agy_roster


class SplitEffort(unittest.TestCase):
    def test_the_last_segment_is_the_effort(self):
        for model_id, want in (
            ("gemini-4-hydrogen-high", ("gemini-4-hydrogen", "high")),
            ("Gemini-4-Neon-XHigh", ("Gemini-4-Neon", "xhigh")),
        ):
            with self.subTest(model_id):
                self.assertEqual(agy_roster.split_effort(model_id), want)
        for model_id in ("gemini-4-hydrogen", "gemini-4-neon-max", "high", ""):
            with self.subTest(model_id), self.assertRaises(agy_roster.RosterError):
                agy_roster.split_effort(model_id)


class Roster(unittest.TestCase):
    def test_only_exact_entries_in_the_roster_count(self):
        output = """Default model: Gemini 4 Neon (High)  gemini-4-neon-high
Available models:
  Gemini 4 Hydrogen (High)
  Gemini 4 Neon (XHigh)
Default model: Gemini 4 Neon (High)  gemini-4-neon-high
"""
        result = subprocess.CompletedProcess(["agy", "models"], 0, output, "")
        with mock.patch.object(agy_roster.subprocess, "run", return_value=result):
            available = agy_roster.roster()
        self.assertEqual(
            available, {"Gemini 4 Hydrogen (High)", "Gemini 4 Neon (XHigh)"}
        )
        requested = "Gemini 4 Neon (High)"
        with self.assertRaises(agy_roster.RosterError):
            agy_roster.resolve(requested, available)
        self.assertEqual(
            agy_roster.resolve(requested, available, fallback_approved=True),
            agy_roster.HYDROGEN,
        )
        self.assertEqual(
            agy_roster.resolve(
                requested, available | {requested}, fallback_approved=True
            ),
            "gemini-4-neon-high",
        )

    def test_a_known_label_resolves_to_its_listed_id(self):
        available = {"gemini-4-hydrogen-high", "Gemini Hydrogen (High)"}
        for requested in (
            "gemini-4-hydrogen-high",
            "Gemini 4 Hydrogen (High)",
            "Gemini Hydrogen (High)",
            "  gemini 4  hydrogen (HIGH) ",
        ):
            with self.subTest(requested=requested):
                self.assertEqual(
                    agy_roster.resolve(requested, available), "gemini-4-hydrogen-high"
                )
        for requested in ("Gemini 4 Neon (High)", "Gemini 4 Hydrogen (Low)", "other"):
            with self.subTest(requested=requested):
                with self.assertRaisesRegex(
                    agy_roster.RosterError, "agy model unavailable: "
                ):
                    agy_roster.resolve(requested, available)

    def test_a_roster_of_bare_labels_serves_the_id(self):
        for requested in (
            "gemini-4-hydrogen-high",
            "Gemini 4 Hydrogen (High)",
            "Gemini Hydrogen (High)",
        ):
            with self.subTest(requested=requested):
                self.assertEqual(
                    agy_roster.resolve(requested, {"Gemini Hydrogen (High)"}),
                    "gemini-4-hydrogen-high",
                )

    def test_a_label_reused_by_a_newer_model_does_not_serve_the_pin(self):
        available = {"gemini-5-hydrogen-high", "Gemini Hydrogen (High)"}
        with self.assertRaises(agy_roster.RosterError):
            agy_roster.resolve(agy_roster.HYDROGEN, available, fallback_approved=True)

    def test_only_the_exact_string_counts_for_a_strict_caller(self):
        available = {"gemini-4-hydrogen-high", "Gemini Hydrogen (High)"}
        self.assertTrue(agy_roster.lists_exactly("gemini-4-hydrogen-high", available))
        self.assertFalse(
            agy_roster.lists_exactly("Gemini 4 Hydrogen (High)", available)
        )

    def test_main_prints_the_id_and_says_what_changed(self):
        output = "gemini-4-hydrogen-high\tGemini Hydrogen (High)\n"
        result = subprocess.CompletedProcess(["agy", "models"], 0, output, "")
        for argv, note in (
            (["gemini-4-hydrogen-high"], ""),
            (["Gemini 4 Hydrogen (High)"], "agy model: "),
            (["Gemini 4 Neon (High)", "--approve-fallback"], "agy fallback: "),
        ):
            out, err = io.StringIO(), io.StringIO()
            with (
                self.subTest(argv=argv),
                mock.patch.object(agy_roster.subprocess, "run", return_value=result),
                mock.patch.object(sys, "argv", ["agy_roster.py", *argv]),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                self.assertEqual(agy_roster.main(), 0)
                self.assertEqual(out.getvalue(), "gemini-4-hydrogen-high\n")
                self.assertTrue(err.getvalue().startswith(note))
                self.assertEqual(bool(err.getvalue()), bool(note))

    def test_tabular_report_matches_names_and_ids(self):
        output = (
            "Gemini 4 Hydrogen (High)  gemini-4-hydrogen-high\n"
            "Gemini 4 Neon (XHigh)     gemini-4-neon-xhigh\n"
        )
        result = subprocess.CompletedProcess(["agy", "models"], 0, output, "")
        with mock.patch.object(agy_roster.subprocess, "run", return_value=result):
            self.assertEqual(
                agy_roster.roster(),
                {
                    "Gemini 4 Hydrogen (High)",
                    "gemini-4-hydrogen-high",
                    "Gemini 4 Neon (XHigh)",
                    "gemini-4-neon-xhigh",
                },
            )

    def test_headerless_cli_report_matches_exact_names_and_ids(self):
        output = """Fetching available models...
gemini-4-hydrogen-high	Gemini 4 Hydrogen (High)
gemini-4-neon-high	Gemini 4 Neon (High)
Default model:	Gemini 4 Neon (XHigh)
"""
        result = subprocess.CompletedProcess(["agy", "models"], 0, output, "")
        with mock.patch.object(agy_roster.subprocess, "run", return_value=result):
            self.assertEqual(
                agy_roster.roster(),
                {
                    "Gemini 4 Hydrogen (High)",
                    "gemini-4-hydrogen-high",
                    "Gemini 4 Neon (High)",
                    "gemini-4-neon-high",
                },
            )

    def test_headerless_diagnostics_do_not_form_a_roster(self):
        output = """Fetching available models...
Error:	sign-in required
warning	Roster unavailable
Error  unavailable
gemini-4-neon-high	Gemini 4 Neon (High)	unexpected column
"""
        result = subprocess.CompletedProcess(["agy", "models"], 0, output, "")
        with mock.patch.object(agy_roster.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(agy_roster.RosterError, "no recognized roster"):
                agy_roster.roster()

    def test_probe_failure_does_not_use_partial_output(self):
        output = f"Available models:\n  {agy_roster.HYDROGEN}\n"
        result = subprocess.CompletedProcess(["agy", "models"], 1, output, "")
        with mock.patch.object(agy_roster.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(agy_roster.RosterError, "exited 1"):
                agy_roster.roster()

    def test_timeout_is_a_roster_error(self):
        with mock.patch.object(
            agy_roster.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired("agy", 15),
        ):
            with self.assertRaisesRegex(agy_roster.RosterError, "timed out"):
                agy_roster.roster()
