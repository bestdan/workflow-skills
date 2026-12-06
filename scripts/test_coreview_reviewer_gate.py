#!/usr/bin/env python3
"""Hermetic tests for scripts/coreview-reviewer-gate.py (stdlib unittest, no network).

Each `pre` test puts stub reviewer binaries on a private PATH, so no real CLI
is ever run.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "coreview-reviewer-gate.py"

PINNED_GROK_CONFIG = """[features]
telemetry = false
[telemetry]
trace_upload = false
[harness]
disable_codebase_upload = true
"""


class Gate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.grok_home = self.tmp / "grok"
        self.grok_home.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def stub(self, name: str, out: str, rc: int = 0) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\nprintf '%s\\n' '{out}'\nexit {rc}\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def run_gate(self, *argv: str) -> tuple[int, str]:
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "GROK_HOME": str(self.grok_home),
        }
        done = subprocess.run(
            [sys.executable, str(SCRIPT), *argv],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        return done.returncode, done.stdout.strip()

    def test_auth_probe_passes_on_rc_0(self) -> None:
        self.stub("agy", "gemini-4")
        rc, out = self.run_gate("pre", "agy")
        self.assertEqual((rc, out), (0, "GATE: pass agent=agy gate=auth-probe"))

    def test_auth_probe_skips_with_the_probes_first_line(self) -> None:
        self.stub("devin", "Error: not authenticated", rc=1)
        rc, out = self.run_gate("pre", "devin")
        self.assertEqual(rc, 1)
        self.assertEqual(
            out,
            "GATE: skip agent=devin gate=auth-probe "
            "reason=devin auth status exited 1: Error: not authenticated",
        )

    def test_missing_binary_is_named_not_read_as_an_auth_failure(self) -> None:
        # The 2026-07-04 false negative: a missing `timeout` wrapper returned
        # rc 127, which read as a failed login. The probe runs bare, and a
        # missing binary says so.
        rc, out = self.run_gate("pre", "agy")
        self.assertEqual(rc, 1)
        self.assertIn("reason=agy is not on PATH", out)

    def test_crush_version_must_match_the_whole_line(self) -> None:
        self.stub("crush", "crush version v0.105.0")
        self.assertEqual(self.run_gate("pre", "crush")[0], 0)
        self.stub("crush", "crush version v0.106.0")
        rc, out = self.run_gate("pre", "crush")
        self.assertEqual(rc, 1)
        self.assertIn("reason=crush crush version v0.106.0 is not validated", out)

    def test_grok_needs_the_telemetry_pin_then_the_version_field(self) -> None:
        self.stub("grok", "grok 1.0.34 (3736acbc8658) [stable]")
        rc, out = self.run_gate("pre", "grok")
        self.assertEqual(rc, 1, out)
        self.assertIn("gate=telemetry reason=telemetry pin check failed:", out)

        (self.grok_home / "config.toml").write_text(PINNED_GROK_CONFIG)
        self.assertEqual(self.run_gate("pre", "grok")[0], 0)

        # A rebuild of the same version moves only the hash: still a pass.
        self.stub("grok", "grok 1.0.34 (ffffffffffff) [stable]")
        self.assertEqual(self.run_gate("pre", "grok")[0], 0)

        self.stub("grok", "grok 1.0.35 (3736acbc8658) [stable]")
        rc, out = self.run_gate("pre", "grok")
        self.assertEqual(rc, 1)
        self.assertIn("reason=grok 1.0.35 is not validated", out)

    def test_ungated_reviewers_pass(self) -> None:
        for agent in ("codex", "copilot", "my-custom-agent"):
            rc, out = self.run_gate("pre", agent)
            self.assertEqual((rc, out), (0, f"GATE: pass agent={agent} gate=none"))


class Classify(unittest.TestCase):
    def classify(self, text: str, agent: str = "codex") -> tuple[int, str]:
        with tempfile.NamedTemporaryFile("w", suffix=".out", delete=False) as f:
            f.write(text)
        try:
            done = subprocess.run(
                [sys.executable, str(SCRIPT), "classify", agent, "--output", f.name],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(f.name)
        return done.returncode, done.stdout.strip()

    def test_sentinel_means_ran_and_the_last_verdict_wins(self) -> None:
        rc, out = self.classify("a.py:3 bug\nREVIEW_COMPLETE: FINDINGS\n")
        self.assertEqual(
            (rc, out), (0, "DISPOSITION: ran agent=codex verdict=FINDINGS")
        )
        rc, out = self.classify("hook noise\n**REVIEW_COMPLETE: PASS**\n")
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=PASS"))

    def test_findings_without_the_sentinel_still_ran(self) -> None:
        rc, out = self.classify("scripts/x.py:12 — off by one; use <=\n")
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=missing"))

    def test_copilot_policy_first_line_is_an_auth_failure(self) -> None:
        rc, out = self.classify("Access denied by policy settings\n", "copilot")
        self.assertEqual(rc, 1)
        self.assertIn("class=auth reason=Access denied by policy settings", out)

    def test_a_finding_about_auth_is_not_an_auth_failure(self) -> None:
        rc, out = self.classify("src/auth.py:12 returns 200 when not authenticated\n")
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=missing"))

    def test_devin_entitlement_reply_is_an_auth_failure(self) -> None:
        rc, out = self.classify(
            "Model locked.\n/upgrade to access this model\n", "devin"
        )
        self.assertEqual(rc, 1)
        self.assertIn("class=auth reason=model not entitled", out)

    def test_crush_out_of_credits_is_an_auth_failure(self) -> None:
        text = (
            "Agent processing failed: failed to start agent processing stream: "
            "payment required: You're out of credits.\n"
        )
        self.assertIn("class=auth", self.classify(text, "crush")[1])

    def test_no_input_is_an_error(self) -> None:
        rc, out = self.classify("NO INPUT\n", "agy")
        self.assertEqual(
            (rc, out), (1, "DISPOSITION: failed agent=agy class=error reason=NO INPUT")
        )

    def test_partial_or_empty_output_is_failed(self) -> None:
        # #1051: a codex read while it was still running. Partial output has
        # no verdict and no findings yet, so it is failed — which is why the
        # caller must classify only after the dispatch has finished.
        self.assertEqual(self.classify("Reading the diff...\n")[0], 1)
        rc, out = self.classify("")
        self.assertEqual(
            (rc, out),
            (1, "DISPOSITION: failed agent=codex class=error reason=empty output"),
        )

    def test_unreadable_output_is_a_usage_error(self) -> None:
        done = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "classify",
                "codex",
                "--output",
                "/nonexistent/x",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
