#!/usr/bin/env python3
"""Hermetic tests for scripts/coreview-reviewer-gate.py (stdlib unittest, no network).

Each `pre` test puts stub reviewer binaries on a private PATH, so no real CLI
is ever run.
"""

from __future__ import annotations

import importlib.util
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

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
        self.stub("agy", "Error: not authenticated", rc=1)
        rc, out = self.run_gate("pre", "agy")
        self.assertEqual(rc, 1)
        self.assertEqual(
            out,
            "GATE: skip agent=agy gate=auth-probe "
            "reason=agy models exited 1: Error: not authenticated",
        )

    def test_missing_binary_is_named_not_read_as_an_auth_failure(self) -> None:
        # The 2026-07-04 false negative: a missing `timeout` wrapper returned
        # rc 127, which read as a failed login. The probe runs bare, and a
        # missing binary says so.
        rc, out = self.run_gate("pre", "agy")
        self.assertEqual(rc, 1)
        self.assertIn("reason=agy is not on PATH", out)

    def test_book_needs_a_working_the_book_cli(self) -> None:
        rc, out = self.run_gate("pre", "book")
        self.assertEqual(rc, 1)
        self.assertIn("gate=cli-probe reason=the-book is not on PATH", out)

        self.stub("the-book", "mise ERROR No version is set for shim: the-book", rc=1)
        rc, out = self.run_gate("pre", "book")
        self.assertEqual(rc, 1)
        self.assertIn(
            "reason=the-book --version exited 1: mise ERROR No version is set", out
        )

        self.stub("the-book", "2026.12.8")
        rc, out = self.run_gate("pre", "book")
        self.assertEqual((rc, out), (0, "GATE: pass agent=book gate=cli-probe"))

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

    def test_a_telemetry_check_timeout_says_so(self) -> None:
        spec = importlib.util.spec_from_file_location("gate", SCRIPT)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod._run = lambda argv: (None, "")
        self.assertEqual(
            mod.gate("grok"),
            (
                "telemetry",
                f"telemetry pin check did not finish in {mod.PROBE_TIMEOUT_S}s",
            ),
        )

    def test_ungated_reviewers_pass(self) -> None:
        for agent in ("codex", "copilot", "my-custom-agent"):
            rc, out = self.run_gate("pre", agent)
            self.assertEqual((rc, out), (0, f"GATE: pass agent={agent} gate=none"))


class Classify(unittest.TestCase):
    # A finished dispatch: opened at START, closed at END, output written
    # between the two.
    START, END = 1_800_000_000, 1_800_000_090

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.output = self.tmp / "in.agy.run1.out"
        self.stamps = self.tmp / "in.agy.run1.time"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_classify(self, agent: str = "codex") -> tuple[int, str, str]:
        done = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "classify",
                agent,
                "--output",
                str(self.output),
                "--stamps",
                str(self.stamps),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, done.stdout.strip(), done.stderr

    def classify(
        self,
        text: str,
        agent: str = "codex",
        stamps: str = f"{START}\n{END}\n",
        written: int = START + 45,
    ) -> tuple[int, str]:
        self.output.write_text(text)
        os.utime(self.output, (written, written))
        self.stamps.write_text(stamps)
        rc, out, _ = self.run_classify(agent)
        return rc, out

    def test_sentinel_means_ran_and_the_last_verdict_wins(self) -> None:
        rc, out = self.classify("a.py:3 bug\nREVIEW_COMPLETE: FINDINGS\n")
        self.assertEqual(
            (rc, out), (0, "DISPOSITION: ran agent=codex verdict=FINDINGS")
        )
        rc, out = self.classify("hook noise\n**REVIEW_COMPLETE: PASS**\n")
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=PASS"))
        for first, last in (("FINDINGS", "PASS"), ("PASS", "FINDINGS")):
            text = f"REVIEW_COMPLETE: {first}\na.py:3 bug\nREVIEW_COMPLETE: {last}\n"
            self.assertEqual(self.classify(text)[1].split()[-1], f"verdict={last}")

    def test_the_rubrics_echo_is_not_a_review(self) -> None:
        # codex echoes its prompt, rubric included, ending at `</stdin>`. The
        # rubric's bullets describing the verdicts, and any path:line in the
        # echoed diff, must not read as a review that ran.
        echo = (
            "OpenAI Codex v0.174.0\nuser\n"
            "- `REVIEW_COMPLETE: PASS` — you reviewed the change and have no findings.\n"
            "- `REVIEW_COMPLETE: FINDINGS` — you reviewed the change and are reporting.\n"
            "src/parser.py:87 is an example anchor\n</stdin>\n"
        )
        rc, out = self.classify(echo)
        self.assertEqual(rc, 1, out)
        self.assertEqual(
            self.classify(echo + "codex\nREVIEW_COMPLETE: PASS\n")[1],
            "DISPOSITION: ran agent=codex verdict=PASS",
        )
        # Without the end marker, a bullet quoting the rubric is still no
        # verdict; only the path:line keeps it a (verdict-less) review.
        self.assertEqual(
            self.classify(echo.replace("</stdin>\n", ""))[1],
            "DISPOSITION: ran agent=codex verdict=missing",
        )
        self.assertEqual(
            self.classify("- `REVIEW_COMPLETE: PASS` — you reviewed it.\n")[0], 1
        )

    def test_a_crash_trace_is_not_a_review(self) -> None:
        for text in (
            "panic: runtime error\n\ngoroutine 1 [running]:\n\t/src/main.go:45 +0x1d\n",
            "thread 'main' panicked at src/repl.rs:45:10:\nunwrap on None\n",
            "dial tcp api.host.com:443: connect: connection refused\n",
            "thread 'main' (41270) panicked at src/main.rs:2:5:\nboom\n",
        ):
            rc, out = self.classify(text)
            self.assertEqual(rc, 1, text)
            self.assertIn("class=error reason=crashed:", out)
            self.assertEqual(self.classify(text + "REVIEW_COMPLETE: PASS\n")[0], 1)
        # A finding that only mentions a panic is still a finding.
        self.assertEqual(
            self.classify("src/main.rs:45 unwrap here panicked at runtime\n")[1],
            "DISPOSITION: ran agent=codex verdict=missing",
        )

    def test_the_verdict_must_be_the_whole_line(self) -> None:
        # Deliberate: the rubric asks for nothing after the verdict, and a
        # looser tail would let the rubric's own bullets read as one.
        self.assertEqual(
            self.classify("REVIEW_COMPLETE: PASS (no findings)\n")[1],
            "DISPOSITION: failed agent=codex class=error "
            "reason=no REVIEW_COMPLETE line and no findings",
        )

    def test_findings_without_the_sentinel_still_ran(self) -> None:
        rc, out = self.classify("scripts/x.py:12 — off by one; use <=\n")
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=missing"))

    def test_copilot_policy_first_line_is_an_auth_failure(self) -> None:
        rc, out = self.classify(
            "Access denied by policy settings\nREVIEW_COMPLETE: PASS\n", "copilot"
        )
        self.assertEqual(rc, 1)
        self.assertIn("class=auth reason=Access denied by policy settings", out)

    def test_host_output_rejects_startup_failure_but_accepts_a_quoted_error(self):
        rc, out = self.classify(
            "2026-12-13T00:00:00Z ERROR codex_core::skills::loader: "
            "failed to load skill: fixture\nREVIEW_COMPLETE: PASS\n"
        )
        self.assertEqual(rc, 1)
        self.assertIn("reason=startup failed:", out)
        self.assertEqual(
            self.classify(
                'scripts/x.py:12 logs "failed to load skill" and "dial tcp"\n'
                "REVIEW_COMPLETE: FINDINGS\n"
            ),
            (0, "DISPOSITION: ran agent=codex verdict=FINDINGS"),
        )

    def test_unauthorized_and_policy_errors_are_auth_failures(self) -> None:
        for text in (
            "Error: unauthorized\n",
            "Error: 401 Unauthorized\n",
            "401 Unauthorized\n",
            "Unauthorized\n",
            "session/set_mode failed: Mode 'autonomous' is restricted by your "
            "organization's policy\n",
        ):
            rc, out = self.classify(text, "grok")
            self.assertEqual(rc, 1, text)
            self.assertIn("class=auth", out)

    def test_prose_about_unauthorized_access_is_not_an_auth_failure(self) -> None:
        for first in (
            "Allows unauthorized access to admin routes",
            "Unauthorized access is possible in the admin routes:",
        ):
            out = self.classify(f"{first}\nsrc/a.py:3 missing check\n", "grok")[1]
            self.assertEqual(out, "DISPOSITION: ran agent=grok verdict=missing")

    def test_a_url_with_a_port_is_not_a_finding(self) -> None:
        rc, out = self.classify(
            "Please sign in at http://127.0.0.1:8085/callback\n", "agy"
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("class=auth", out)

    def test_a_finding_about_auth_is_not_an_auth_failure(self) -> None:
        rc, out = self.classify("src/auth.py:12 returns 200 when not authenticated\n")
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=missing"))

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

    def test_a_finished_dispatch_with_no_output_file_failed(self) -> None:
        # Its input lock exited 3, so the capture redirect never ran.
        self.stamps.write_text(f"{self.START}\n{self.END} exit=3\n")
        rc, out, _ = self.run_classify("agy")
        self.assertEqual(rc, 1, out)
        self.assertTrue(
            out.startswith(
                "DISPOSITION: failed agent=agy class=error reason=no output"
            ),
            out,
        )

    def test_codex_exit_reports_only_a_fresh_terminal_model_rejection(self) -> None:
        diagnostic = (
            "ERROR: unexpected status 404 Not Found: The model `fixture-model` "
            "does not exist or you do not have\n"
            "access to it., url: https://example.invalid/responses\n"
        )
        err = self.output.with_suffix(".err")
        failed = f"{self.START}\n{self.END} exit=1\n"
        for stderr, written, agent, stamps, expected in (
            (diagnostic, self.START, "codex", failed, "model_unavailable"),
            (diagnostic, self.START - 1, "codex", failed, "error"),
            (diagnostic, self.START, "agy", failed, "error"),
            (
                "ERROR: unexpected status 404 Not Found: bad endpoint\n",
                self.START,
                "codex",
                failed,
                "error",
            ),
            (
                "ERROR: unexpected status 401 Unauthorized\n",
                self.START,
                "codex",
                failed,
                "error",
            ),
            (
                diagnostic.replace("ERROR:", "warning:", 1),
                self.START,
                "codex",
                failed,
                "error",
            ),
            ("", self.START, "codex", failed, "error"),
            ("", self.START, "codex", f"{self.START}\n{self.END}\n", "ran"),
        ):
            with self.subTest(
                stderr=stderr, written=written, agent=agent, stamps=stamps
            ):
                err.write_text(stderr)
                os.utime(err, (written, written))
                quoted = "src/reviewer.py:12 quotes a diagnostic\n" + diagnostic
                rc, out = self.classify(
                    quoted + "REVIEW_COMPLETE: FINDINGS\n", agent, stamps
                )
                if expected == "ran":
                    self.assertEqual(
                        (rc, out), (0, "DISPOSITION: ran agent=codex verdict=FINDINGS")
                    )
                else:
                    reason = (
                        "pinned model unservable"
                        if expected == "model_unavailable"
                        else "dispatch exited 1"
                    )
                    self.assertEqual(
                        (rc, out),
                        (
                            1,
                            f"DISPOSITION: failed agent={agent} class=error reason={reason}",
                        ),
                    )

    def test_unreadable_output_is_a_usage_error(self) -> None:
        self.stamps.write_text(f"{self.START}\n{self.END}\n")
        self.output.mkdir()  # exists and is fresh, but cannot be read
        os.utime(self.output, (self.START + 45, self.START + 45))
        rc, _, err = self.run_classify()
        self.assertEqual(rc, 2)
        self.assertIn("cannot read output", err)

    def test_unreadable_codex_stderr_preserves_nonzero_exit(self) -> None:
        spec = importlib.util.spec_from_file_location("gate", SCRIPT)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        err = self.output.with_suffix(".err")
        err.touch()
        self.output.touch()
        for capture in (err, self.output):
            os.utime(capture, (self.START, self.START))
        self.stamps.write_text(f"{self.START}\n{self.END} exit=7\n")
        read_text = Path.read_text

        def read(path: Path, *args, **kwargs) -> str:
            if path == err:
                raise PermissionError("unreadable fixture capture")
            return read_text(path, *args, **kwargs)

        argv = [
            "classify",
            "codex",
            "--output",
            str(self.output),
            "--stamps",
            str(self.stamps),
        ]
        with (
            patch.object(Path, "read_text", read),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            self.assertEqual(mod.main(argv), 1)
        self.assertEqual(
            out.getvalue().strip(),
            "DISPOSITION: failed agent=codex class=error reason=dispatch exited 7",
        )
        self.assertEqual(stderr.getvalue(), "")

    def test_unreadable_or_empty_stamps_are_a_usage_error(self) -> None:
        self.output.write_text("REVIEW_COMPLETE: PASS\n")
        self.assertEqual(self.run_classify()[0], 2)
        for bad in ("", "not-a-time\n", f"{self.START}\nnot-a-time\n"):
            self.stamps.write_text(bad)
            self.assertEqual(self.run_classify()[0], 2, repr(bad))

    def test_an_earlier_runs_output_at_a_reused_path_is_stale(self) -> None:
        # A capture file at a reused path can hold a previous run's complete
        # review while this dispatch waits on the input lock. Its verdict line
        # must not read as this run's review.
        rc, out = self.classify(
            "scripts/old.py:3 bug\nREVIEW_COMPLETE: FINDINGS\n",
            "agy",
            stamps=f"{self.START}\n{self.END} exit=3\n",
            written=self.START - 600,
        )
        self.assertEqual(rc, 3, out)
        self.assertTrue(out.startswith("DISPOSITION: stale agent=agy reason="), out)

    def test_a_dispatch_without_its_closing_stamp_is_pending(self) -> None:
        # The same reused path read early: the opening stamp alone means the
        # dispatch has not ended, whatever the output file holds.
        for written in (self.START - 600, self.START + 5):
            rc, out = self.classify(
                "REVIEW_COMPLETE: FINDINGS\n",
                "agy",
                stamps=f"{self.START}\n",
                written=written,
            )
            self.assertEqual(rc, 3, out)
            self.assertTrue(out.startswith("DISPOSITION: pending agent=agy"), out)

    def test_pending_needs_no_output_file_yet(self) -> None:
        # A reviewer still waiting on the input lock has not opened its
        # capture file, which is not a usage error.
        self.stamps.write_text(f"{self.START}\n")
        rc, out, _ = self.run_classify("agy")
        self.assertEqual(rc, 3, out)
        self.assertIn("DISPOSITION: pending", out)

    def test_output_written_in_the_opening_second_is_fresh(self) -> None:
        rc, out = self.classify("REVIEW_COMPLETE: PASS\n", written=self.START)
        self.assertEqual((rc, out), (0, "DISPOSITION: ran agent=codex verdict=PASS"))


class CommandContract(unittest.TestCase):
    """The command line as it was before `classify` moved to
    coreview_classify.py (#2150). Every expected line and exit code was
    recorded from the single-file script at 45a79772."""

    START, END = 1_800_000_000, 1_800_000_090

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.elsewhere = self.tmp / "elsewhere"
        self.elsewhere.mkdir()

    def run_script(self, *argv: str) -> tuple[int, str, str]:
        done = subprocess.run(
            [sys.executable, str(SCRIPT), *argv],
            capture_output=True,
            text=True,
            cwd=self.elsewhere,
            env={**os.environ, "COLUMNS": "200"},
            check=False,
        )
        return done.returncode, done.stdout, done.stderr

    def test_classify_prints_what_the_single_file_script_did(self) -> None:
        done = f"{self.START}\n{self.END}\n"
        fresh, old = self.START + 45, self.START - 600
        rejection = (
            "ERROR: unexpected status 404 Not Found: The model `m` does not exist "
            "or you do not have access to it.\n"
        )
        review = "a.py:3 bug\nREVIEW_COMPLETE: FINDINGS\n"
        failed = "DISPOSITION: failed agent=codex class="
        for name, output, err, stamps, written, expected in (
            (
                "ran",
                review,
                "",
                done,
                fresh,
                (0, "DISPOSITION: ran agent=codex verdict=FINDINGS\n"),
            ),
            (
                "ran without a verdict",
                "a.py:3 bug\n",
                "",
                done,
                fresh,
                (0, "DISPOSITION: ran agent=codex verdict=missing\n"),
            ),
            (
                "auth",
                "Error: unauthorized\n",
                "",
                done,
                fresh,
                (1, f"{failed}auth reason=Error: unauthorized\n"),
            ),
            (
                "no review",
                "Reading the diff...\n",
                "",
                done,
                fresh,
                (
                    1,
                    f"{failed}error reason=no REVIEW_COMPLETE line and no findings\n",
                ),
            ),
            (
                "nonzero exit",
                review,
                "",
                f"{self.START}\n{self.END} exit=7\n",
                fresh,
                (1, f"{failed}error reason=dispatch exited 7\n"),
            ),
            (
                "codex model rejection",
                review,
                rejection,
                f"{self.START}\n{self.END} exit=1\n",
                fresh,
                (1, f"{failed}error reason=pinned model unservable\n"),
            ),
            (
                "no output file",
                None,
                "",
                done,
                fresh,
                (
                    1,
                    f"{failed}error reason=no output: the dispatch finished "
                    "without creating its capture file\n",
                ),
            ),
            (
                "pending",
                review,
                "",
                f"{self.START}\n",
                fresh,
                (
                    3,
                    "DISPOSITION: pending agent=codex reason=the dispatch has not "
                    "written its closing stamp; wait for its own task to finish\n",
                ),
            ),
            (
                "stale",
                review,
                "",
                done,
                old,
                (
                    3,
                    "DISPOSITION: stale agent=codex reason=output last written at "
                    "1799999400, before this dispatch began at 1800000000; it is an "
                    "earlier run's leftover\n",
                ),
            ),
        ):
            with self.subTest(name):
                case = self.tmp / name.replace(" ", "-")
                case.mkdir()
                out = case / "codex.run1.out"
                if output is not None:
                    out.write_text(output)
                    os.utime(out, (written, written))
                if err:
                    out.with_suffix(".err").write_text(err)
                    os.utime(out.with_suffix(".err"), (written, written))
                (case / "codex.run1.time").write_text(stamps)
                self.assertEqual(
                    self.run_script(
                        "classify",
                        "codex",
                        "--output",
                        str(out),
                        "--stamps",
                        str(case / "codex.run1.time"),
                    ),
                    (*expected, ""),
                )

    def test_each_unreadable_input_keeps_its_exit_2_message(self) -> None:
        good = self.tmp / "good.time"
        good.write_text(f"{self.START}\n{self.END}\n")
        bad = self.tmp / "bad.time"
        bad.write_text("not-a-time\n")
        missing = self.tmp / "missing.time"
        directory = self.tmp / "directory.out"
        directory.mkdir()
        os.utime(directory, (self.START + 45, self.START + 45))
        under_a_file = good / "codex.out"
        for output, stamps, message in (
            (
                directory,
                missing,
                f"cannot read stamps: [Errno 2] No such file or directory: '{missing}'",
            ),
            (
                directory,
                bad,
                "bad stamp file: invalid literal for int() with base 10: 'not-a-time'",
            ),
            (
                under_a_file,
                good,
                f"cannot read output: [Errno 20] Not a directory: '{under_a_file}'",
            ),
            (
                directory,
                good,
                f"cannot read output: [Errno 21] Is a directory: '{directory}'",
            ),
        ):
            with self.subTest(message):
                self.assertEqual(
                    self.run_script(
                        "classify",
                        "codex",
                        "--output",
                        str(output),
                        "--stamps",
                        str(stamps),
                    ),
                    (2, "", f"coreview-reviewer-gate: {message}\n"),
                )

    def test_help_keeps_its_text(self) -> None:
        # Only the parts argparse lays out alike on every Python version.
        for argv, parts in (
            (
                ("--help",),
                (
                    "coreview-reviewer-gate.py — co-review's per-reviewer gate and "
                    "output classifier.",
                    "run a reviewer's pre-flight gate",
                    "classify a finished dispatch's output",
                ),
            ),
            (("pre", "--help"), ("coreview-reviewer-gate.py pre [-h] agent",)),
            (
                ("classify", "--help"),
                (
                    "the captured output file",
                    "the dispatch's own stamp file, <reviewer>.<run_id>.time",
                ),
            ),
        ):
            with self.subTest(argv):
                rc, out, err = self.run_script(*argv)
                self.assertEqual((rc, err), (0, ""))
                for part in parts:
                    self.assertIn(part, out)


if __name__ == "__main__":
    unittest.main(verbosity=1)
