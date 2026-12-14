"""Hermetic tests for the roster shared by agy review and coding dispatch."""

import subprocess
import unittest
from unittest import mock

import agy_roster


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
        self.assertEqual(available, {agy_roster.HYDROGEN, "Gemini 4 Neon (XHigh)"})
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
            requested,
        )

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
                    agy_roster.HYDROGEN,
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
                    agy_roster.HYDROGEN,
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
