#!/usr/bin/env python3
"""Hermetic tests for the driver subcommands of scripts/co-review-trial.py:
candidates, start, wait-diff, submit and appendix (co-review-trial/driver.py).

HOME is a temp dir, so the trial's state root, run dirs and the grading rows
file are fixtures. Every child process (eligible, gate, reserve, launch, the
snapshot's capture and diff, classify) is answered by Fakes.run, the clock is
a fake that only moves when the driver sleeps, and the detached grade is a
recording stub, so each branch the skill used to walk in prose runs here
without a network, a reviewer CLI or a real wait.
"""

import contextlib
import dataclasses
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Optional
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"

_spec = importlib.util.spec_from_file_location("co_review_trial_drv", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
trial = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trial)
driver = trial.driver
accounting = trial.accounting

VERSION = "repo-access-v3"
ASTRA = "repo-access-astra-v2"
ASTRA_RECONCILER = "gpt-6.3-astra"
HOST = "testhost"
OPUS = "claude-opus-5-5"
# A test-only cohort whose rule is an exact model, as the retired ones' was.
EXACT = "repo-access-exact-v1"
PLANNED = {VERSION: OPUS, ASTRA: ASTRA_RECONCILER, EXACT: OPUS}
RUN = "run-1"
CAPTURE = "0123456789abcdef-20261209T000000Z-a1b2c3"
DIGEST = "d" * 64
T0 = 1_800_000_000.0
SHARED = 900
GRADING = 1200
PROMPT = b"RUBRIC\n"


CODEX_MODEL = {
    "model_id": "gpt-6.1-terra",
    "model_family": "gpt-6.1-terra",
    "effort": "high",
}
AGY_MODEL = {
    "model_id": "gemini-4-hydrogen-high",
    "model_family": "gemini-4-hydrogen",
    "effort": "high",
}
# How a protocol that names agy's model, as the retired ones do, names it.
AGY_PIN = "Gemini 4 Hydrogen (High)"
AGY_PIN_REASON = f"{VERSION} pins {AGY_PIN}, co-review resolves gemini-4-hydrogen-high"


def fake_resolve(reviewer):
    """co-review's resolver."""
    return {"codex": CODEX_MODEL, "agy": AGY_MODEL}[reviewer]


def proc(code=0, out=None, err=""):
    if out is None:
        stdout = ""
    elif isinstance(out, str):
        stdout = out
    else:
        stdout = json.dumps(out) + "\n"
    return driver.Proc(code, stdout, err)


def pair_line(reviewer, outcome="reserved", repo="reserved", version=VERSION):
    pk = {"trial_version": version, "host": HOST, "run_id": RUN, "reviewer": reviewer}
    return {
        "outcome": outcome,
        "pair": {
            "pair_key": pk,
            "slot_order": ["diff", "repo"],
            "children": {
                "diff": {"deadline": "2027-01-01T00:00:00Z", "disposition": "reserved"},
                "repo": {"deadline": "2027-01-01T00:00:00Z", "disposition": repo},
            },
            "position": 1,
        },
        "slot_order": ["diff", "repo"],
        "position": 1,
        "target": 285,
    }


class Fakes:
    """Stubbed children and a fake clock. A handler is a Proc or a callable
    taking argv; an unhandled call fails the test."""

    def __init__(self):
        self.t = T0
        self.calls = []
        self.handlers = {}
        self.timers = []
        self.sleeps = 0

    @staticmethod
    def key(argv):
        if argv[0] == "git":
            return "git"
        name, sub = Path(argv[1]).name, argv[2]
        if name == "co-review-snapshot.py":
            return f"snapshot:{sub}"
        if name == "coreview-reviewer-gate.py":
            return f"classify:{argv[3]}"
        assert name == "co-review-trial.py", argv
        if sub in ("eligible", "gate"):
            return f"{sub}:{argv[3]}"
        if sub == "reserve":
            return f"reserve:{argv[argv.index('--reviewer') + 1]}"
        if sub == "launch":
            return f"launch:{Path(argv[argv.index('--run-dir') + 1]).name}"
        return sub

    def run(self, argv, timeout):
        key = self.key(argv)
        self.calls.append((key, list(argv)))
        if key not in self.handlers:
            raise AssertionError(f"unexpected child: {argv}")
        h = self.handlers[key]
        return h(argv) if callable(h) else h

    def keys(self):
        return [k for k, _ in self.calls]

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps += 1
        self.t += seconds
        due = [x for x in self.timers if x[0] <= self.t]
        self.timers = [x for x in self.timers if x[0] > self.t]
        for _, fn in due:
            fn()

    def at(self, moment, fn):
        self.timers.append((moment, fn))


class DriverCase(unittest.TestCase):
    # The cohort `start` enrolls in; a subclass names another to run there.
    trial_version = VERSION
    # The literal model the protocol names for agy; the shipped ones name none.
    agy_pin: Optional[str] = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state = self.home / ".claude" / "co-review-trial"
        self.plugin = self.tmp / "plugin"
        prompt = self.plugin / "skills" / "co-review" / "review_prompt.md"
        prompt.parent.mkdir(parents=True)
        prompt.write_bytes(PROMPT)
        for patch in (
            mock.patch.dict(
                os.environ,
                {
                    "HOME": str(self.home),
                    "CO_REVIEW_HOST": HOST,
                    "CO_REVIEW_TRIAL_HOME": str(self.state),
                },
            ),
            mock.patch.object(trial, "PLUGIN_ROOT", self.plugin),
            mock.patch.object(trial, "make_env", self.make_env),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        # Never this machine's `agy models` or codex config.
        resolver = mock.patch.object(
            driver._DISPATCH, "resolve_reviewer", side_effect=fake_resolve
        )
        self.resolve = resolver.start()
        self.addCleanup(resolver.stop)
        self.fx = Fakes()
        self.spawned = []
        self.abandoned = []
        self.checkout = self.tmp / "checkout"
        self.checkout.mkdir()
        self.out = self.tmp / "reviewer.diff"
        self.raw = self.tmp / "raw.diff"
        self.raw.write_text("raw\n")
        self.config = self.tmp / "config.yml"
        self.config.write_text("")
        self.part = self.tmp / "conventions.md"
        self.part.write_bytes(b"CONVENTIONS\n")

    def failing_write(self, name, times=1):
        """Make driver.write_json raise OSError for a file called `name`,
        `times` times, as a full disk or a lost permission would."""
        real = driver.write_json
        left = [times]

        def write(path, obj):
            if Path(path).name == name and left[0] > 0:
                left[0] -= 1
                raise OSError(28, "No space left on device", str(path))
            real(path, obj)

        patch = mock.patch.object(driver, "write_json", write)
        patch.start()
        self.addCleanup(patch.stop)

    def make_env(self):
        env = trial.driver_env()
        if self.agy_pin is not None:
            env.proto["models"]["reviewers"] = {"agy": self.agy_pin}
        return dataclasses.replace(
            env,
            run=self.fx.run,
            now=self.fx.now,
            sleep=self.fx.sleep,
            spawn_grade=self.spawned.append,
            abandon=lambda pk, stage, reason: self.abandoned.append(
                (pk, stage, reason)
            ),
        )

    def main(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = trial.main(list(argv))
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 1, buf.getvalue())
        return code, json.loads(lines[0])

    @property
    def tdir(self):
        root = (
            self.state
            if self.trial_version == VERSION
            else self.state / self.trial_version
        )
        return root / "runs" / RUN

    # -- fixtures for the start path

    def ok_capture(self):
        self.fx.handlers["snapshot:capture"] = proc(
            0, {"capture_id": CAPTURE, "digest": DIGEST, "mode": "pr"}
        )

        def diff(argv):
            tmp = argv[argv.index("--out") + 1]
            Path(tmp).write_text("REVIEWER DIFF\n")
            return proc(0, {"kept": 1, "omitted": [], "out": tmp})

        self.fx.handlers["snapshot:diff"] = diff

    def ok_reserve(self, reviewer):
        self.fx.handlers[f"reserve:{reviewer}"] = proc(
            0, pair_line(reviewer, version=self.trial_version)
        )

    def ok_launch(self, reviewer):
        def launch(argv):
            d = Path(argv[argv.index("--run-dir") + 1])
            d.mkdir(parents=True)
            (d / "launch.json").write_text(
                json.dumps(
                    {
                        "status": "running",
                        "pair_key": pair_line(reviewer, version=self.trial_version)[
                            "pair"
                        ]["pair_key"],
                    }
                )
            )
            return proc(0, {"detached": True, "run_dir": str(d)})

        self.fx.handlers[f"launch:{reviewer}"] = launch

    def start(self, *candidates, extra=()):
        argv = [
            "start",
            "--run-id",
            RUN,
            "--mode",
            "pr",
            "--reviewer-diff",
            str(self.out),
            "--input-part",
            str(self.part),
            "--head",
            "a" * 40,
            "--raw-diff",
            str(self.raw),
            "--config",
            str(self.config),
            "--root",
            str(self.checkout),
            "--reconciler-model",
            PLANNED[self.trial_version],
        ]
        for c in candidates:
            argv += ["--candidate", c]
        if self.trial_version != VERSION:
            argv += ["--trial-version", self.trial_version]
        return self.main(*argv, *extra)

    def enroll(self, *reviewers):
        self.ok_capture()
        for r in reviewers:
            self.ok_reserve(r)
            self.ok_launch(r)
        code, out = self.start(*reviewers)
        self.assertEqual(code, 0, out)
        return out

    def finish_diff(
        self, reviewer, disposition="ran", body="a.py:1 bug\n", ended_at=None
    ):
        d = self.tdir / reviewer
        (d / "diff.out").write_text(body)
        record = {"child": "diff", "disposition": disposition}
        if ended_at is not None:
            record["timings"] = {"ended_at": ended_at}
        (d / "diff.done").write_text(json.dumps(record))

    def classify(self, reviewer, line="DISPOSITION: ran agent={r} verdict=FINDINGS"):
        self.fx.handlers[f"classify:{reviewer}"] = proc(
            0, line.format(r=reviewer) + "\n"
        )

    def wait(self, reviewer, *extra):
        return self.main("wait-diff", "--run-id", RUN, "--reviewer", reviewer, *extra)

    def ran(self, reviewer):
        """Enrolled reviewer whose diff child ran and classified ran."""
        self.finish_diff(reviewer)
        self.classify(reviewer)
        code, out = self.wait(reviewer)
        self.assertEqual(code, 0, out)
        return out


# --- candidates -------------------------------------------------------------------


class CandidatesTests(DriverCase):
    def setUp(self):
        super().setUp()
        # Every `candidates` starts with it, and ignores the answer.
        self.fx.handlers["detect"] = proc(0, "")

    def candidates(
        self,
        *extra,
        mode="pr",
        repo="owner/name",
        reconciler="claude-opus-5-5",
        available="yes",
    ):
        argv = ["candidates", "--mode", mode]
        if repo is not None:
            argv += ["--repo", repo]
        argv += ["--review-mode", "unattended", "--reconciler-model", reconciler]
        if available is not None:
            argv += ["--reconciler-available", available]
        argv += ["--root", str(self.checkout)]
        return self.main(*argv, *extra)

    def test_codex_coordinator_with_available_opus_reconciler(self):
        # A Codex coordinator that plans an Opus reconciler passes the plan,
        # never its own model: eligible sees only the planned reconciler.
        self.fx.handlers.update(
            {
                "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                "gate:codex": proc(0, {"gate": "open", "missing": []}),
            }
        )
        code, out = self.candidates("--reviewer", "codex")
        self.assertEqual(code, 0)
        self.assertTrue(out["candidates"][0]["candidate"])
        el = dict(self.fx.calls)["eligible:codex"]
        self.assertEqual(el[el.index("--reconciler-model") + 1], "claude-opus-5-5")

    def test_unavailable_reconciler_path_runs_nothing(self):
        # The Opus path is unavailable, so no reviewer is a candidate and,
        # past detection, neither eligible nor gate runs: nothing can reach reservation.
        code, out = self.candidates(
            "--reviewer", "codex", "--reviewer", "agy", available="no"
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.fx.keys(), ["detect"])
        self.assertEqual(
            [c["reason"] for c in out["candidates"]],
            ["planned reconciler claude-opus-5-5 unavailable"] * 2,
        )

    def test_reconciler_availability_is_required(self):
        code, out = self.candidates("--reviewer", "codex", available=None)
        self.assertEqual(code, 2)
        self.assertIn("--reconciler-available", out["error"])
        self.assertEqual(self.fx.calls, [])

    def test_eligible_then_gate(self):
        self.fx.handlers.update(
            {
                "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                "gate:codex": proc(0, {"gate": "open", "missing": []}),
                "eligible:agy": proc(1, {"eligible": "no", "reasons": ["no-consent"]}),
            }
        )
        code, out = self.candidates("--reviewer", "codex", "--reviewer", "agy")
        self.assertEqual(code, 0)
        by = {c["reviewer"]: c for c in out["candidates"]}
        self.assertTrue(by["codex"]["candidate"])
        self.assertFalse(by["agy"]["candidate"])
        self.assertEqual(by["agy"]["reason"], "not eligible: no-consent")
        # gate runs only after eligible exits 0, and without --protocol.
        self.assertNotIn("gate:agy", self.fx.keys())
        gate_argv = dict(self.fx.calls)["gate:codex"]
        self.assertNotIn("--protocol", gate_argv)
        el = dict(self.fx.calls)["eligible:codex"]
        for flag in ("--own-repo", "--selected"):
            self.assertIn(flag, el)
        self.assertNotIn("--model", el)
        self.assertEqual(el[el.index("--mode") + 1], "unattended")
        self.assertEqual(el[el.index("--repo") + 1], "owner/name")

    def test_gate_closed_and_errors_are_reasons_not_failures(self):
        self.fx.handlers.update(
            {
                "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                "gate:codex": proc(
                    1, {"gate": "closed", "missing": ["store", "frozen"]}
                ),
                "eligible:agy": proc(2, {"error": "consent.json: malformed JSON"}),
            }
        )
        code, out = self.candidates("--reviewer", "codex", "--reviewer", "agy")
        self.assertEqual(code, 1)
        by = {c["reviewer"]: c for c in out["candidates"]}
        self.assertEqual(by["codex"]["reason"], "gate closed: store, frozen")
        self.assertEqual(
            by["agy"]["reason"], "eligible error: consent.json: malformed JSON"
        )

    def test_a_named_cause_replaces_the_missing_records(self):
        cli = ["cli_verification"]
        for cause, missing, want in (
            ("verification_pending", cli, "verification_pending"),
            ("key_mismatch", ["store", "key_commitment"], "key_mismatch"),
            ("store", ["store", "frozen"], "store, frozen"),
            ("cli_verification", cli, "cli_verification"),
        ):
            with self.subTest(cause):
                line = {"gate": "closed", "missing": missing, "cause": cause}
                self.fx.handlers.update(
                    {
                        "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                        "gate:codex": proc(1, line),
                    }
                )
                code, out = self.candidates("--reviewer", "codex")
                self.assertEqual(code, 1)
                by = {c["reviewer"]: c for c in out["candidates"]}
                self.assertEqual(by["codex"]["reason"], f"gate closed: {want}")

    def test_a_new_cli_version_is_looked_for_even_when_nothing_is_eligible(self):
        no = proc(1, {"eligible": "no", "reasons": ["no-consent"]})
        self.fx.handlers.update({"eligible:codex": no, "eligible:agy": no})
        for reconciler in ("claude-opus-5-5", ASTRA_RECONCILER):
            with self.subTest(reconciler):
                self.fx.calls.clear()
                code, _ = self.candidates(
                    "--reviewer",
                    "codex",
                    "--reviewer",
                    "agy",
                    reconciler=reconciler,
                )
                self.assertEqual(code, 1)
                self.assertEqual(
                    self.fx.keys(), ["detect", "eligible:codex", "eligible:agy"]
                )
                # Every registered version, whichever this review picked.
                self.assertEqual(self.fx.calls[0][1][2:], ["detect"])

    def test_a_failed_detection_changes_nothing(self):
        self.fx.handlers.update(
            {
                "detect": proc(driver.TIMED_OUT, "", "timed out"),
                "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                "gate:codex": proc(0, {"gate": "open", "missing": []}),
            }
        )
        code, out = self.candidates("--reviewer", "codex")
        self.assertEqual(code, 0)
        self.assertTrue(out["candidates"][0]["candidate"])

    def test_gate_error(self):
        self.fx.handlers.update(
            {
                "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                "gate:codex": proc(2, {"error": "protocol unreadable"}),
            }
        )
        code, out = self.candidates("--reviewer", "codex")
        self.assertEqual(code, 1)
        self.assertEqual(
            out["candidates"][0]["reason"], "gate error: protocol unreadable"
        )

    def test_unselected_reviewer_runs_nothing(self):
        code, out = self.candidates()
        self.assertEqual(code, 1)
        self.assertEqual(self.fx.keys(), ["detect"])
        self.assertEqual(
            [c["reason"] for c in out["candidates"]], ["not selected", "not selected"]
        )

    def test_local_derives_repo_from_origin(self):
        self.fx.handlers.update(
            {
                "git": proc(0, "git@github.com:someone/proj.git\n"),
                "eligible:codex": proc(0, {"eligible": "yes", "reasons": []}),
                "gate:codex": proc(0, {"gate": "open", "missing": []}),
            }
        )
        code, out = self.candidates("--reviewer", "codex", mode="local", repo=None)
        self.assertEqual(code, 0)
        self.assertEqual(out["repo"], "someone/proj")
        el = dict(self.fx.calls)["eligible:codex"]
        self.assertEqual(el[el.index("--repo") + 1], "someone/proj")

    def test_local_https_origin(self):
        self.assertEqual(
            driver.GITHUB_RE.match("https://github.com/a/b").groups(), ("a", "b")
        )
        self.assertEqual(
            driver.GITHUB_RE.match("ssh://git@github.com/a/b.git").groups(), ("a", "b")
        )

    def test_local_without_github_origin_has_no_candidate(self):
        self.fx.handlers["git"] = proc(0, "https://gitlab.com/a/b.git\n")
        code, out = self.candidates("--reviewer", "codex", mode="local", repo=None)
        self.assertEqual(code, 1)
        self.assertIsNone(out["repo"])
        self.assertEqual(out["candidates"][0]["reason"], "no GitHub origin")
        self.assertEqual(self.fx.keys(), ["git", "detect"])

    def test_local_with_no_origin(self):
        self.fx.handlers["git"] = proc(2, "", "error: No such remote 'origin'")
        code, out = self.candidates("--reviewer", "agy", mode="local", repo=None)
        self.assertEqual(code, 1)
        self.assertEqual(out["candidates"][1]["reason"], "no GitHub origin")

    def test_pr_mode_needs_repo(self):
        code, out = self.candidates("--reviewer", "codex", repo=None)
        self.assertEqual(code, 2)
        self.assertIn("--repo", out["error"])

    def test_bad_reviewer_spec(self):
        for bad in (("=m",), ("codex", "--reviewer", "codex=m")):
            code, out = self.candidates("--reviewer", *bad)
            self.assertEqual(code, 2)
        code, out = self.candidates("--reviewer", "devin=m")
        self.assertEqual(code, 2)
        self.assertIn("devin", out["error"])

    def test_the_model_is_resolved_once_between_eligible_and_gate(self):
        yes = proc(0, {"eligible": "yes", "reasons": []})

        def gate(argv):
            self.assertEqual(self.resolve.call_count, 1)
            return proc(0, {"gate": "open", "missing": []})

        self.fx.handlers.update(
            {"eligible:codex": yes, "eligible:agy": yes, "gate:codex": gate}
        )
        self.agy_pin = AGY_PIN
        # A model after the `=` is not read.
        code, out = self.candidates("--reviewer", "codex=x", "--reviewer", "agy=y")
        self.assertEqual(code, 0)
        by = {c["reviewer"]: c for c in out["candidates"]}
        self.assertEqual(by["codex"]["model"], CODEX_MODEL)
        self.assertEqual(
            by["agy"],
            {
                "reviewer": "agy",
                "candidate": False,
                "reason": f"model_unavailable: {AGY_PIN_REASON}",
                "eligible": {"eligible": "yes", "reasons": []},
                "model": None,
                "gate": None,
            },
        )
        # Neither call names a codex_home, so the operator's effort is read.
        self.assertEqual(
            self.resolve.call_args_list, [mock.call("codex"), mock.call("agy")]
        )
        self.assertNotIn("gate:agy", self.fx.keys())

    def test_an_ineligible_reviewer_is_never_resolved(self):
        no = proc(1, {"eligible": "no", "reasons": ["no-consent"]})
        self.fx.handlers.update({"eligible:codex": no, "eligible:agy": no})
        self.candidates("--reviewer", "codex", "--reviewer", "agy")
        self.resolve.assert_not_called()

    def test_a_resolver_refusal_is_a_reason(self):
        self.fx.handlers["eligible:codex"] = proc(0, {"eligible": "yes"})
        self.resolve.side_effect = driver._DISPATCH.Refused("cannot resolve codex")
        code, out = self.candidates("--reviewer", "codex")
        self.assertEqual(code, 1)
        self.assertEqual(
            out["candidates"][0]["reason"], "resolve error: cannot resolve codex"
        )


# --- start --------------------------------------------------------------------------


class StartTests(DriverCase):
    def test_input_parts_end_where_the_ordinary_input_ends_them(self):
        # A part with no final newline (a request file, say) must not run
        # into the next part: the trial and the ordinary input share one
        # assembly, so the two inputs differ by nothing but their parts.
        self.part.write_bytes(b"REQUEST WITHOUT NEWLINE")
        self.enroll("codex")
        data = (self.tdir / "codex.input").read_bytes()
        self.assertEqual(
            data, PROMPT + b"REQUEST WITHOUT NEWLINE\n" + b"REVIEWER DIFF\n"
        )
        self.assertEqual(
            data,
            driver._DISPATCH.assemble(
                PROMPT, [b"REQUEST WITHOUT NEWLINE"], b"REVIEWER DIFF\n"
            ),
        )

    def test_enrolls_every_candidate(self):
        out = self.enroll("codex", "agy")
        self.assertEqual(
            [(r["reviewer"], r["status"]) for r in out["reviewers"]],
            [("codex", "enrolled"), ("agy", "enrolled")],
        )
        self.assertEqual(out["capture"], {"capture_id": CAPTURE, "digest": DIGEST})
        self.assertEqual(self.out.read_text(), "REVIEWER DIFF\n")
        # The report's own `out` named the temporary file.
        self.assertEqual(
            out["reviewer_diff"],
            {
                "written": True,
                "path": str(self.out),
                "exit": 0,
                "report": {"kept": 1, "omitted": []},
            },
        )
        # One capture for every candidate, then reserve before launch.
        keys = self.fx.keys()
        self.assertEqual(keys.count("snapshot:capture"), 1)
        self.assertLess(keys.index("reserve:codex"), keys.index("launch:codex"))
        # The input opens with review_prompt.md, then the parts, then OUT.
        self.assertEqual(
            (self.tdir / "codex.input").read_bytes(),
            PROMPT + b"CONVENTIONS\n" + b"REVIEWER DIFF\n",
        )
        self.assertEqual((self.tdir / "codex.time").read_text(), f"{int(T0)}\n")
        launch = dict(self.fx.calls)["launch:codex"]
        pair_file = Path(launch[launch.index("--pair") + 1])
        self.assertEqual(json.loads(pair_file.read_text())["outcome"], "reserved")
        self.assertEqual(launch[launch.index("--capture") + 1], CAPTURE)
        res = dict(self.fx.calls)["reserve:codex"]
        self.assertEqual(res[res.index("--capture-digest") + 1], DIGEST)
        diff = dict(self.fx.calls)["snapshot:diff"]
        for flag in ("--config", "--root", "--json"):
            self.assertIn(flag, diff)
        state = json.loads((self.tdir / "start.json").read_text())
        self.assertEqual(state["reviewers"][0]["pair_key"]["reviewer"], "codex")

    def test_capture_failure_enrolls_nobody_and_leaves_out_unwritten(self):
        self.fx.handlers["snapshot:capture"] = proc(
            1, "", "capture: input changed during capture"
        )
        code, out = self.start("codex", "agy")
        self.assertEqual(code, 1)
        self.assertFalse(self.out.exists())
        self.assertFalse(out["reviewer_diff"]["written"])
        self.assertEqual(self.fx.keys(), ["snapshot:capture"])
        for r in out["reviewers"]:
            self.assertEqual(r["status"], "fallback")
            self.assertEqual(r["stage"], "capture")
            self.assertFalse(r["reserved"])
            self.assertIn("input changed during capture", r["reason"])

    def test_capture_with_an_unusable_receipt_enrolls_nobody(self):
        self.fx.handlers["snapshot:capture"] = proc(0, {"capture_id": "../x"})
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        self.assertEqual(out["reviewers"][0]["stage"], "capture")
        self.assertFalse(self.out.exists())

    def test_diff_failure_leaves_out_unwritten(self):
        self.ok_capture()

        def bad_diff(argv):
            Path(argv[argv.index("--out") + 1]).write_text("partial")
            return proc(1, "", "corrupt capture")

        self.fx.handlers["snapshot:diff"] = bad_diff
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.tmp.glob(".reviewer.diff.*")), [])
        self.assertEqual(out["reviewers"][0]["stage"], "diff")
        self.assertNotIn("reserve:codex", self.fx.keys())

    def test_empty_diff_enrolls_nobody(self):
        self.ok_capture()
        self.fx.handlers["snapshot:diff"] = proc(3, {"kept": 0, "omitted": []})
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        self.assertEqual(out["reviewer_diff"]["exit"], 3)
        self.assertEqual(out["reviewers"][0]["reason"], "the reviewer diff is empty")
        self.assertNotIn("reserve:codex", self.fx.keys())

    def test_a_reviewer_without_a_usable_model_reserves_nothing(self):
        # Only the first case reaches the pin; the resolver fails the others.
        self.agy_pin = AGY_PIN
        dispatch = driver._DISPATCH
        for result, reason in (
            (AGY_MODEL, f"model_unavailable: {AGY_PIN_REASON}"),
            (dispatch.Unresolvable("no roster"), "model_unavailable: no roster"),
            (dispatch.Refused("no"), "resolve error: no"),
        ):
            with self.subTest(reason=reason):
                self.setUp()
                self.ok_capture()
                self.ok_reserve("codex")
                self.ok_launch("codex")
                self.resolve.side_effect = [CODEX_MODEL, result]
                code, out = self.start("codex", "agy")
                self.assertEqual(code, 0)
                self.assertEqual(out["reviewers"][0]["status"], "enrolled")
                self.assertEqual(
                    out["reviewers"][1],
                    {
                        "reviewer": "agy",
                        "status": "fallback",
                        "stage": "resolve",
                        "reason": reason,
                        "reserved": False,
                    },
                )
                self.assertNotIn("reserve:agy", self.fx.keys())

    def test_reserve_is_given_the_resolved_model(self):
        self.enroll("codex")
        res = dict(self.fx.calls)["reserve:codex"]
        for flag, field in (
            ("--model-id", "model_id"),
            ("--model-family", "model_family"),
            ("--effort", "effort"),
        ):
            self.assertEqual(res[res.index(flag) + 1], CODEX_MODEL[field])

    def test_every_reserve_exit_code_falls_back_without_launching(self):
        cases = [
            (
                proc(1, pair_line("agy", "refused") | {"pair": None}),
                "reserve refused (target reached)",
            ),
            (proc(1, "", "Traceback ...\nKeyError: x"), "reserve failed: KeyError: x"),
            (
                proc(2, {"error": "launch-slot key: absent"}),
                "reserve error: launch-slot key: absent",
            ),
            (proc(3, {"outcome": "unreachable", "pair": None}), "reserve unreachable"),
            (proc(4, {"outcome": "contended", "pair": None}), "reserve contended"),
            (
                proc(5, {"outcome": "verification_pending", "reason": "agy x: not"}),
                "reserve verification_pending",
            ),
            (
                proc(124, "", "timed out after 300.0s"),
                "reserve failed: timed out after 300.0s",
            ),
        ]
        for response, reason in cases:
            with self.subTest(reason=reason):
                self.setUp()
                self.ok_capture()
                self.ok_reserve("codex")
                self.ok_launch("codex")
                self.fx.handlers["reserve:agy"] = response
                code, out = self.start("codex", "agy")
                self.assertEqual(code, 0)
                by = {r["reviewer"]: r for r in out["reviewers"]}
                self.assertEqual(by["codex"]["status"], "enrolled")
                self.assertEqual(by["agy"]["status"], "fallback")
                self.assertEqual(by["agy"]["stage"], "reserve")
                self.assertEqual(by["agy"]["reason"], reason)
                self.assertFalse(by["agy"]["reserved"])
                self.assertNotIn("launch:agy", self.fx.keys())
                self.assertFalse((self.tdir / "agy.time").exists())

    def test_existing_reservation_launches(self):
        self.ok_capture()
        self.fx.handlers["reserve:codex"] = proc(0, pair_line("codex", "existing"))
        self.ok_launch("codex")
        code, out = self.start("codex")
        self.assertEqual(code, 0)
        self.assertEqual(out["reviewers"][0]["outcome"], "existing")

    def test_reserve_without_a_pair_consumes_the_slot(self):
        self.ok_capture()
        self.fx.handlers["reserve:codex"] = proc(0, {"outcome": "reserved"})
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        r = out["reviewers"][0]
        self.assertEqual((r["stage"], r["reserved"]), ("reserve", True))
        self.assertNotIn("launch:codex", self.fx.keys())

    def test_a_refused_launch_is_abandoned_and_a_possibly_detached_one_is_not(self):
        cases = [
            (
                proc(2, {"error": "input does not open with review_prompt.md"}),
                "launch error: input does not open with review_prompt.md",
                True,
            ),
            (proc(1, "", "Killed"), "launch failed: Killed", True),
            # Exit 0 may have detached, and a timeout may have detached after
            # the kill: either launcher can still record its children.
            (proc(0, {"detached": True}), "launch failed: exit 0", None),
            (
                proc(124, "", "timed out after 120.0s"),
                "launch failed: timed out after 120.0s",
                None,
            ),
        ]
        for response, reason, abandoned in cases:
            with self.subTest(reason=reason):
                self.setUp()
                self.ok_capture()
                self.ok_reserve("codex")
                self.fx.handlers["launch:codex"] = response
                code, out = self.start("codex")
                self.assertEqual(code, 1)
                r = out["reviewers"][0]
                self.assertEqual(
                    (r["status"], r["stage"], r["reason"], r["reserved"]),
                    ("fallback", "launch", reason, True),
                )
                self.assertEqual(r.get("abandoned"), abandoned)
                pk = pair_line("codex")["pair"]["pair_key"]
                want = [(pk, "launch", reason)] if abandoned else []
                self.assertEqual(self.abandoned, want)
                saved = json.loads((self.tdir / "start.json").read_text())
                self.assertEqual(saved["reviewers"][0].get("abandoned"), abandoned)
                # No other child process runs.
                self.assertEqual(self.fx.keys()[-1], "launch:codex")

    def test_a_launch_that_wrote_launch_json_is_never_abandoned(self):
        self.ok_capture()
        self.ok_reserve("codex")

        def launch(argv):
            d = Path(argv[argv.index("--run-dir") + 1])
            d.mkdir(parents=True)
            (d / "launch.json").write_text("{}")
            return proc(1, "", "crashed after starting")

        self.fx.handlers["launch:codex"] = launch
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        self.assertNotIn("abandoned", out["reviewers"][0])
        self.assertEqual(self.abandoned, [])

    def test_a_failed_abandon_is_noted_and_never_fatal(self):
        def fail(pk, stage, reason):
            raise RuntimeError("outbox unwritable")

        def failing_env():
            return dataclasses.replace(self.make_env(), abandon=fail)

        self.ok_capture()
        self.ok_reserve("codex")
        self.ok_reserve("agy")
        self.ok_launch("agy")
        self.fx.handlers["launch:codex"] = proc(2, {"error": "refused"})
        with mock.patch.object(trial, "make_env", failing_env):
            code, out = self.start("codex", "agy")
        self.assertEqual(code, 0)
        by = {r["reviewer"]: r for r in out["reviewers"]}
        self.assertIs(by["codex"]["abandoned"], False)
        self.assertEqual(
            by["codex"]["reason"],
            "launch error: refused; not recorded abandoned: outbox unwritable",
        )
        self.assertEqual(by["agy"]["status"], "enrolled")

    def test_a_refused_launch_of_a_pair_that_moved_on_is_not_abandoned(self):
        # A retried reservation can return a pair an earlier launch already
        # took past `reserved`; that launch owns its outcome.
        self.ok_capture()
        self.fx.handlers["reserve:codex"] = proc(
            0, pair_line("codex", "existing", repo="launched")
        )
        self.fx.handlers["launch:codex"] = proc(2, {"error": "refused"})
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        r = out["reviewers"][0]
        self.assertIs(r["abandoned"], False)
        self.assertEqual(
            r["reason"],
            "launch error: refused; not recorded abandoned: repo not reserved",
        )
        self.assertEqual(self.abandoned, [])

    def test_input_failure_after_reserve_is_abandoned(self):
        self.ok_capture()
        self.ok_reserve("codex")
        self.part.unlink()
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        r = out["reviewers"][0]
        self.assertEqual(
            (r["stage"], r["reserved"], r["abandoned"]), ("input", True, True)
        )
        self.assertNotIn("launch:codex", self.fx.keys())
        self.assertEqual([a[1] for a in self.abandoned], ["input"])

    def test_a_fallback_before_reservation_spends_no_slot(self):
        # A refused reserve and a capture failure both happen before any
        # slot exists: the reviewer dispatches on its own route, unrecorded.
        self.ok_capture()
        self.fx.handlers["reserve:codex"] = proc(3, {"outcome": "unreachable"})
        code, out = self.start("codex")
        self.assertEqual(code, 1)
        r = out["reviewers"][0]
        self.assertEqual((r["status"], r["reserved"]), ("fallback", False))
        self.assertNotIn("abandoned", r)
        self.assertEqual(self.abandoned, [])

    def test_a_run_starts_once(self):
        self.enroll("codex")
        code, out = self.start("codex")
        self.assertEqual(code, 2)
        self.assertIn("already started", out["error"])

    def test_local_mode_captures_from_the_base(self):
        self.ok_capture()
        self.ok_reserve("codex")
        self.ok_launch("codex")
        code, out = self.main(
            "start", "--run-id", RUN, "--mode", "local", "--base", "b" * 40,
            "--reviewer-diff", str(self.out), "--input-part", str(self.part),
            "--config", str(self.config), "--root", str(self.checkout),
            "--candidate", "codex", "--reconciler-model", OPUS,
        )  # fmt: skip
        self.assertEqual(code, 0, out)
        self.assertEqual(out["reviewers"][0]["status"], "enrolled")
        cap = dict(self.fx.calls)["snapshot:capture"]
        self.assertEqual(cap[cap.index("--mode") + 1], "local")
        self.assertEqual(cap[cap.index("--base") + 1], "b" * 40)
        self.assertNotIn("--head", cap)
        self.assertNotIn("--raw-diff", cap)
        state = json.loads((self.tdir / "start.json").read_text())
        self.assertEqual(state["mode"], "local")
        self.assertEqual(state["planned_reconciler"], OPUS)
        self.assertEqual(self.out.read_text(), "REVIEWER DIFF\n")

    def test_argument_checks(self):
        code, out = self.start("codex", extra=("--base", "b" * 40))
        self.assertEqual(code, 2)
        code, out = self.start()
        self.assertEqual(code, 2)
        code, out = self.start("devin")
        self.assertEqual(code, 2)
        code, out = self.main(
            "start", "--run-id", "../x", "--mode", "local", "--base", "b",
            "--reviewer-diff", str(self.out), "--config", str(self.config),
            "--root", str(self.checkout), "--candidate", "codex",
            "--reconciler-model", OPUS,
        )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertIn("run", out["error"])

    def test_the_planned_reconciler_is_required(self):
        argv = (
            "start", "--run-id", RUN, "--mode", "local", "--base", "b" * 40,
            "--reviewer-diff", str(self.out), "--config", str(self.config),
            "--root", str(self.checkout), "--candidate", "codex",
        )  # fmt: skip
        for extra in ((), ("--reconciler-model", "")):
            with self.subTest(extra):
                code, out = self.main(*argv, *extra)
                self.assertEqual(code, 2)
                self.assertIn("--reconciler-model", out["error"])
        self.assertEqual(self.fx.calls, [])


# --- wait-diff ----------------------------------------------------------------------


class WaitDiffTests(DriverCase):
    def setUp(self):
        super().setUp()
        self.enroll("codex", "agy")

    def stamps(self, reviewer):
        return (self.tdir / f"{reviewer}.time").read_text().splitlines()

    def test_done_then_classified(self):
        self.classify("codex")
        self.fx.at(T0 + 30, lambda: self.finish_diff("codex"))
        code, out = self.wait("codex")
        self.assertEqual(code, 0)
        self.assertEqual(out["disposition"], "ran")
        self.assertEqual(out["record"], "ran")
        self.assertEqual(out["output"], str(self.tdir / "codex" / "diff.out"))
        self.assertEqual(out["ready_at"], int(T0 + 30))
        self.assertEqual(out["duration_s"], 30)
        self.assertEqual(self.stamps("codex"), [str(int(T0)), str(int(T0 + 30))])
        argv = dict(self.fx.calls)["classify:codex"]
        self.assertEqual(
            argv[argv.index("--stamps") + 1], str(self.tdir / "codex.time")
        )
        self.assertEqual(out["classify"]["verdict"], "FINDINGS")

    def test_ready_at_is_when_the_child_finished_not_when_it_was_seen(self):
        for disposition, ended_at, want in (
            # The caller looked 300 s in, long after the child had finished.
            ("ran", T0 + 89.7, int(T0) + 89),
            ("failed", T0 + 89.7, int(T0) + 89),
            # Not earlier than the look, or no usable time: the look.
            ("ran", T0 + 301, int(T0) + 300),
            ("ran", T0 - 1, int(T0) + 300),
            ("ran", "soon", int(T0) + 300),
            ("ran", None, int(T0) + 300),
        ):
            with self.subTest(disposition=disposition, ended_at=ended_at):
                self.setUp()
                self.classify("codex")
                self.finish_diff("codex", disposition, ended_at=ended_at)
                self.fx.t = T0 + 300
                _, out = self.wait("codex")
                self.assertEqual(out["ready_at"], want)
                self.assertEqual(out["duration_s"], want - int(T0))
                # The closing stamp stays the call's own.
                self.assertEqual(self.stamps("codex")[1], str(int(T0) + 300))

    def test_times_out_at_the_shared_deadline_plus_grace(self):
        code, out = self.wait("codex")
        self.assertEqual(code, 1)
        self.assertEqual(out["disposition"], "timed-out")
        self.assertEqual(out["record"], "timed-out")
        self.assertIsNone(out["output"])
        self.assertIsNone(out["classify"])
        self.assertEqual(out["ready_at"], int(T0) + SHARED + 60)
        self.assertEqual(out["duration_s"], SHARED + 60)
        self.assertEqual(self.fx.t, T0 + SHARED + 60)
        self.assertNotIn("classify:codex", self.fx.keys())

    def test_done_just_before_the_bound_is_not_a_timeout(self):
        self.classify("codex")
        self.fx.at(T0 + SHARED + 59, lambda: self.finish_diff("codex"))
        code, out = self.wait("codex")
        self.assertEqual(code, 0)
        self.assertEqual(out["disposition"], "ran")

    def test_a_failed_child_is_never_classified(self):
        for disposition in ("failed", "timed-out", "abandoned"):
            with self.subTest(disposition=disposition):
                self.setUp()
                self.finish_diff("codex", disposition, body="REVIEW_COMPLETE: PASS\n")
                code, out = self.wait("codex")
                self.assertEqual(code, 1)
                self.assertEqual(out["disposition"], disposition)
                self.assertEqual(
                    out["record"],
                    "timed-out" if disposition == "timed-out" else "failed",
                )
                self.assertIsNone(out["output"])
                self.assertNotIn("classify:codex", self.fx.keys())

    def test_trial_startup_error_overrides_a_successful_childs_pass(self):
        self.finish_diff("codex", body="REVIEW_COMPLETE: PASS\n")
        child = self.tdir / "codex"
        err = child / "diff.err"
        err.write_text("Warning: failed to load skill: fixture\n")
        for capture in (child / "diff.out", err):
            os.utime(capture, (T0, T0))

        def real_gate(argv):
            argv = [
                sys.executable,
                str(ROOT / "scripts/coreview-reviewer-gate.py"),
                *argv[2:],
            ]
            result = subprocess.run(argv, capture_output=True, text=True, check=False)
            return proc(result.returncode, result.stdout, result.stderr)

        self.fx.handlers["classify:codex"] = real_gate
        code, out = self.wait("codex")
        self.assertEqual(code, 1)
        self.assertEqual(out["record"], "failed")
        self.assertIsNone(out["output"])
        self.assertIn("startup failed", out["classify"]["reason"])

    def test_classify_rejecting_a_ran_output(self):
        for line, disposition in (
            (
                "DISPOSITION: stale agent={r} reason=output predates the dispatch",
                "stale",
            ),
            (
                "DISPOSITION: failed agent={r} class=auth reason=login required",
                "failed",
            ),
        ):
            with self.subTest(disposition=disposition):
                self.setUp()
                self.finish_diff("codex")
                self.classify("codex", line)
                code, out = self.wait("codex")
                self.assertEqual(code, 1)
                self.assertEqual(out["disposition"], "ran")
                self.assertEqual(out["classify"]["disposition"], disposition)
                self.assertEqual(out["record"], "failed")
                self.assertIsNone(out["output"])

    def test_a_child_the_launcher_rejected_reads_as_it_did_before(self):
        # The launcher now ends such a child `failed` in the store. The live
        # review still reads one that ran, with classify's rejection.
        line = "DISPOSITION: failed agent={r} class=auth reason=login required"
        results = []
        for extra in (None, {"class": "auth", "reason": "login required"}):
            self.setUp()
            self.finish_diff("codex")
            if extra is not None:
                path = self.tdir / "codex" / "diff.done"
                done = json.loads(path.read_text())
                done.update(
                    disposition="failed", reason="output rejected: auth", rejected=extra
                )
                path.write_text(json.dumps(done))
            self.classify("codex", line)
            results.append(self.wait("codex"))
        before, after = results
        self.assertEqual(before[0], 1)
        self.assertEqual(after, before)

    def test_missing_verdict_still_runs(self):
        self.finish_diff("codex")
        self.classify("codex", "DISPOSITION: ran agent={r} verdict=missing")
        code, out = self.wait("codex")
        self.assertEqual(code, 0)
        self.assertEqual(out["classify"]["verdict"], "missing")

    def test_classify_printing_nothing_is_a_failure(self):
        self.finish_diff("codex")
        self.fx.handlers["classify:codex"] = proc(2, "", "usage: ...")
        code, out = self.wait("codex")
        self.assertEqual(code, 1)
        self.assertEqual(out["classify"]["disposition"], "failed")

    def test_unreadable_done(self):
        (self.tdir / "codex" / "diff.done").write_text("{not json")
        code, out = self.wait("codex")
        self.assertEqual(code, 1)
        self.assertEqual(
            (out["disposition"], out["reason"]), ("failed", "diff.done unreadable")
        )

    def test_max_wait_returns_pending_and_resumes(self):
        code, out = self.wait("codex", "--max-wait", "5")
        self.assertEqual((code, out), (3, {"reviewer": "codex", "pending": True}))
        self.assertEqual(len(self.stamps("codex")), 1)
        self.classify("codex")
        self.finish_diff("codex")
        code, out = self.wait("codex", "--max-wait", "5")
        self.assertEqual(code, 0)

    def test_a_repeat_call_never_stamps_again(self):
        self.finish_diff("codex")
        self.classify("codex")
        first = self.wait("codex")
        second = self.wait("codex")
        self.assertEqual(first, second)
        self.assertEqual(len(self.stamps("codex")), 2)
        self.assertEqual(self.fx.keys().count("classify:codex"), 1)

    def test_a_failed_save_is_an_error_and_the_retry_reuses_its_stamp(self):
        self.classify("codex")
        self.fx.at(T0 + 30, lambda: self.finish_diff("codex"))
        self.failing_write("codex.wait.json")
        code, out = self.wait("codex")
        self.assertEqual(code, 2)
        self.assertIn("No space left on device", out["error"])
        self.assertEqual(self.stamps("codex"), [str(int(T0)), str(int(T0 + 30))])
        self.fx.t += 500
        code, out = self.wait("codex")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stamps("codex"), [str(int(T0)), str(int(T0 + 30))])
        self.assertEqual((out["ready_at"], out["duration_s"]), (int(T0 + 30), 30))

    def test_a_retry_counts_a_diff_done_written_after_the_stamp_as_late(self):
        self.failing_write("codex.wait.json")
        code, out = self.wait("codex")
        self.assertEqual(code, 2)
        closing = int(T0) + SHARED + 60
        self.assertEqual(self.stamps("codex"), [str(int(T0)), str(closing)])
        # The child finishes after the deadline closed the wait.
        self.classify("codex")
        self.finish_diff("codex")
        done = self.tdir / "codex" / "diff.done"
        os.utime(done, (closing + 30, closing + 30))
        code, out = self.wait("codex")
        self.assertEqual(code, 1, out)
        self.assertEqual((out["disposition"], out["output"]), ("timed-out", None))
        self.assertNotIn("classify:codex", self.fx.keys())

    def test_an_unenrolled_reviewer(self):
        code, out = self.main("wait-diff", "--run-id", "other", "--reviewer", "codex")
        self.assertEqual(code, 2)


# --- submit -------------------------------------------------------------------------


class SubmitCase(DriverCase):
    def write_inputs(self, sources, findings=None):
        s = self.tmp / "sources.json"
        f = self.tmp / "recon.json"
        s.write_text(json.dumps(sources))
        f.write_text(json.dumps(findings if findings is not None else []))
        return s, f

    def submit(self, sources, findings=None, reconciler=("--reconciler-model", OPUS)):
        s, f = self.write_inputs(sources, findings)
        return self.main(
            "submit", "--run-id", RUN, "--sources", str(s), "--findings", str(f),
            *reconciler,
        )  # fmt: skip

    def rows(self):
        path = self.home / ".claude" / "co-review" / "trial-repo-access.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text().splitlines()]


class SubmitTests(SubmitCase):
    def test_graded_reviewers_start_grade_once(self):
        self.enroll("codex", "agy")
        self.ran("codex")
        self.ran("agy")
        sources = [
            {"label": "Reviewer A", "findings": "mine"},
            {"label": "Reviewer B", "findings": "a.py:1 bug\n", "reviewer": "codex"},
            {"label": "Reviewer C", "findings": "a.py:1 bug\n", "reviewer": "agy"},
        ]
        findings = [
            {
                "file": "a.py",
                "line": 1,
                "issue": "bug",
                "verdict": "high",
                "sources": ["Reviewer B"],
            },
            {"file": "b.py", "line": "n/a", "issue": "nit", "verdict": "medium"},
        ]
        code, out = self.submit(sources, findings)
        self.assertEqual(code, 0, out)
        self.assertEqual((out["started"], out["skipped_line"]), (True, None))
        self.assertEqual(out["enrolled"], ["codex", "agy"])
        grade_dir = self.tdir / "grade"
        self.assertEqual(self.spawned, [grade_dir])
        packet = json.loads((grade_dir / "grade.json").read_text())
        self.assertEqual(packet["capture"], CAPTURE)
        self.assertEqual(packet["host"], HOST)
        self.assertEqual(packet["live"]["diff"], "REVIEWER DIFF\n")
        # The tag never reaches grade.json.
        self.assertEqual(
            packet["live"]["sources"],
            [{k: s[k] for k in ("label", "findings")} for s in sources],
        )
        self.assertEqual(
            [(e["reviewer"], e["label"]) for e in packet["enrolled"]],
            [("codex", "Reviewer B"), ("agy", "Reviewer C")],
        )
        self.assertTrue(os.path.isabs(packet["enrolled"][0]["launch_dir"]))
        self.assertEqual(
            json.loads((grade_dir / "live-findings.json").read_text()),
            [
                {"file": "a.py", "line": 1, "issue": "bug", "severity": "high"},
                {"file": "b.py", "line": None, "issue": "nit", "severity": "medium"},
            ],
        )
        # grade.json is what grade's own parser accepts.
        trial.check_grade_input(packet)
        state = json.loads((self.tdir / "submit.json").read_text())
        self.assertEqual(state["shown_at"], T0)
        self.assertEqual(self.rows(), [])

        code, again = self.submit(sources, findings)
        self.assertEqual(code, 2)
        self.assertIn("grade never runs twice", again["error"])
        self.assertEqual(len(self.spawned), 1)

    def test_no_enrolled_reviewer_left_records_the_skip_and_starts_nothing(self):
        # Both diff children gave a review, and the live packet has neither.
        self.enroll("codex", "agy")
        self.ran("codex")
        self.ran("agy")
        code, out = self.submit([{"label": "Reviewer A", "findings": "mine"}])
        self.assertEqual(code, 1)
        self.assertFalse(out["started"])
        self.assertEqual(
            out["skipped_line"],
            "➖ skipped — codex's diff.out did not reach the reconciler; agy's "
            "diff.out did not reach the reconciler",
        )
        self.assertEqual(self.spawned, [])
        self.assertFalse((self.tdir / "grade").exists())
        rows = self.rows()
        self.assertEqual([r["target"] for r in rows], ["codex", "agy"])
        self.assertTrue(all(r["status"] == "no-input" for r in rows))
        self.assertEqual(rows[0]["pair_keys"]["codex"]["run_id"], RUN)

        # The owner's audit now sees both ungraded repo halves.
        folded = accounting.fold_rows(rows, VERSION, 0)
        result, _ = accounting.audit(
            trial.load_protocol(trial.DEFAULT_PROTOCOL),
            {"codex": [], "agy": []},
            folded,
            {},
            [],
            self.tmp / "gradings",
            self.tmp / "captures",
            T0,
            frozenset(),
        )
        self.assertEqual([n["target"] for n in result["no_input"]], ["agy", "codex"])
        self.assertEqual(result["counts"]["codex"]["repo"]["no_input"], 1)
        self.assertEqual(result["counts"]["agy"]["repo"]["no_input"], 1)

    def entries(self):
        packet = json.loads((self.tdir / "grade" / "grade.json").read_text())
        trial.check_grade_input(packet)
        return [(e["reviewer"], e["label"], e["live"]) for e in packet["enrolled"]]

    def test_a_failed_diff_child_is_graded_under_the_next_label(self):
        self.enroll("codex", "agy")
        self.finish_diff("codex", "timed-out")
        self.wait("codex")
        self.ran("agy")
        code, out = self.submit(
            [
                {"label": "Reviewer A", "findings": "mine"},
                {"label": "Reviewer B", "findings": "x", "reviewer": "agy"},
                {"label": "Reviewer C", "findings": "a commenter"},
            ]
        )
        self.assertEqual(code, 0, out)
        self.assertEqual((out["enrolled"], out["not_enrolled"]), (["codex", "agy"], []))
        self.assertEqual(
            out["diff_failed"],
            [{"reviewer": "codex", "reason": "codex's diff child timed-out"}],
        )
        self.assertEqual(
            self.entries(),
            [("codex", "Reviewer D", False), ("agy", "Reviewer B", True)],
        )
        self.assertEqual(self.rows(), [])

    def test_with_every_diff_child_failed_grade_still_starts(self):
        for sources, label in (
            ([{"label": "Reviewer A", "findings": "mine"}], "Reviewer B"),
            ([], "Reviewer A"),
        ):
            with self.subTest(label):
                self.setUp()
                self.enroll("codex", "agy")
                self.finish_diff("codex", "failed")
                self.wait("codex")
                self.finish_diff("agy")
                self.classify(
                    "agy",
                    "DISPOSITION: failed agent={r} class=error reason=empty output",
                )
                self.wait("agy")
                code, out = self.submit(sources)
                self.assertEqual(code, 0, out)
                self.assertEqual(len(self.spawned), 1)
                self.assertEqual(
                    self.entries(), [("codex", label, False), ("agy", label, False)]
                )
                self.assertEqual(self.rows(), [])

    def test_a_tagged_source_for_a_reviewer_with_no_diff_output_is_refused(self):
        """Its section would tell the base packet's grader a review failed."""
        refused = "DISPOSITION: failed agent={r} class=error reason=empty output"
        for name, disposition, line, why in (
            ("failed", "failed", None, "codex's diff child failed"),
            ("timed out", "timed-out", None, "codex's diff child timed-out"),
            ("rejected", "ran", refused, "classify said failed (empty output)"),
            ("never waited on", None, None, "never waited on"),
        ):
            for findings in ("", "a.py:1 bug\n"):
                with self.subTest(name, findings=findings):
                    self.setUp()
                    self.enroll("codex", "agy")
                    if disposition:
                        self.finish_diff("codex", disposition)
                        if line:
                            self.classify("codex", line)
                        self.wait("codex")
                    self.ran("agy")
                    source = {"findings": findings, "reviewer": "codex"}
                    code, out = self.submit(
                        [
                            {"label": "Reviewer A", "findings": "x", "reviewer": "agy"},
                            dict(source, label="Reviewer B"),
                        ]
                    )
                    self.assertEqual(code, 2, out)
                    self.assertIn("'Reviewer B' is tagged codex", out["error"])
                    self.assertIn(why, out["error"])
                    self.assertEqual((self.rows(), self.spawned), ([], []))
                    self.assertFalse((self.tdir / "submit.json").exists())
                    self.assertFalse((self.tdir / "grade").exists())

    def test_the_next_label(self):
        for labels, want in (
            ([], "Reviewer A"),
            (["Reviewer A", "Reviewer B"], "Reviewer C"),
            (["Reviewer C", "Reviewer A"], "Reviewer D"),
            (["Reviewer Z"], "Reviewer AA"),
            (["Reviewer Z", "Reviewer AA"], "Reviewer AB"),
            (["Reviewer AZ"], "Reviewer BA"),
        ):
            with self.subTest(labels):
                self.assertEqual(driver.next_label(labels), want)

    def test_a_live_finding_may_name_no_file(self):
        self.enroll("codex")
        self.ran("codex")
        finding = {"file": None, "line": None, "issue": "no tests", "verdict": "high"}
        code, out = self.submit(
            [{"label": "Reviewer A", "findings": "x", "reviewer": "codex"}], [finding]
        )
        self.assertEqual(code, 0, out)
        live = json.loads((self.tdir / "grade" / "live-findings.json").read_text())
        self.assertEqual(
            live,
            [{"file": None, "line": None, "issue": "no tests", "severity": "high"}],
        )

    def test_an_ungraded_sibling_is_recorded_beside_a_graded_one(self):
        self.enroll("codex", "agy")
        self.ran("codex")
        self.ran("agy")
        code, out = self.submit(
            [
                {"label": "Reviewer A", "findings": "mine"},
                {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(out["enrolled"], ["codex"])
        self.assertEqual(
            out["not_enrolled"],
            [
                {
                    "reviewer": "agy",
                    "reason": "agy's diff.out did not reach the reconciler",
                }
            ],
        )
        self.assertEqual([r["target"] for r in self.rows()], ["agy"])
        self.assertEqual(len(self.spawned), 1)

    def test_a_never_waited_reviewer(self):
        self.enroll("codex")
        code, out = self.submit([{"label": "Reviewer A", "findings": "mine"}])
        self.assertEqual(code, 1)
        self.assertEqual(
            out["skipped_line"], "➖ skipped — codex's diff child was never waited on"
        )

    def test_nothing_launched(self):
        self.fx.handlers["snapshot:capture"] = proc(1, "", "boom")
        self.start("codex")
        code, out = self.submit([{"label": "Reviewer A", "findings": "mine"}])
        self.assertEqual(code, 1)
        self.assertEqual(out["skipped_line"], driver.NONE_ENROLLED)
        self.assertEqual((out["enrolled"], out["not_enrolled"]), ([], []))
        self.assertEqual(self.rows(), [])

    def test_a_packet_grade_would_reject_starts_nothing(self):
        self.enroll("codex")
        self.ran("codex")
        code, out = self.submit(
            [
                {"label": "Same", "findings": "a"},
                {"label": "Same", "findings": "b", "reviewer": "codex"},
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("duplicate label", out["error"])
        self.assertEqual(self.spawned, [])
        self.assertFalse((self.tdir / "submit.json").exists())

    def test_a_failed_submit_records_no_skip_row_until_the_retry(self):
        self.enroll("codex", "agy")
        self.ran("codex")
        self.ran("agy")  # and no source carries its tag
        bad = [
            {"label": "Same", "findings": "a"},
            {"label": "Same", "findings": "b", "reviewer": "codex"},
        ]
        code, _ = self.submit(bad)
        self.assertEqual(code, 2)
        self.assertEqual(self.rows(), [])
        self.assertFalse((self.tdir / "submit.json").exists())

        good = [
            {"label": "Reviewer A", "findings": "a"},
            {"label": "Reviewer B", "findings": "b", "reviewer": "codex"},
        ]
        code, out = self.submit(good)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["not_enrolled"][0]["reviewer"], "agy")
        self.assertEqual([r["target"] for r in self.rows()], ["agy"])
        self.assertEqual(len(self.spawned), 1)

    def substituted(self, reconciler):
        self.enroll("codex")
        self.ran("codex")
        sources = [
            {"label": "Reviewer A", "findings": "mine"},
            {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
        ]
        code, out = self.submit(sources, reconciler=reconciler)
        self.assertEqual(code, 0, out)
        # A substituted reconciler never drops the pair: grade still starts.
        self.assertEqual(out["enrolled"], ["codex"])
        self.assertEqual(len(self.spawned), 1)
        state = json.loads((self.tdir / "submit.json").read_text())
        self.assertEqual(state["reconciler"], out["reconciler"])
        return out["reconciler"], accounting.reconciler_flags(self.tdir.parent)

    def test_the_planned_reconciler_is_not_flagged(self):
        rec, flags = self.substituted(("--reconciler-model", OPUS))
        self.assertEqual(
            rec,
            {
                "planned": OPUS,
                "actual": OPUS,
                "substituted": False,
                "changed": False,
            },
        )
        self.assertEqual(
            flags,
            {
                "reconciler_substituted": [],
                "reconciler_changed": [],
                "unreadable_runs": [],
            },
        )
        packet = json.loads((self.tdir / "grade" / "grade.json").read_text())
        self.assertEqual(packet["reconciler"], {"planned": OPUS, "actual": OPUS})

    def test_a_substituted_reconciler_is_recorded_and_flagged(self):
        rec, flags = self.substituted(
            ("--reconciler-model", "gpt-5.5", "--reconciler-reason", "opus failed")
        )
        self.assertEqual(
            rec,
            {
                "planned": OPUS,
                "actual": "gpt-5.5",
                "substituted": True,
                "changed": False,
                "reason": "opus failed",
            },
        )
        self.assertEqual(flags["reconciler_changed"], [])
        [flag] = flags["reconciler_substituted"]
        self.assertEqual(
            (flag["run_id"], flag["planned"], flag["actual"], flag["reason"]),
            (RUN, OPUS, "gpt-5.5", "opus failed"),
        )
        self.assertEqual(flag["pair_keys"]["codex"]["run_id"], RUN)

    def test_an_unknown_reconciler_counts_as_substituted(self):
        rec, flags = self.substituted(("--reconciler-unknown",))
        self.assertEqual((rec["actual"], rec["substituted"]), (None, True))
        self.assertEqual(len(flags["reconciler_substituted"]), 1)

    def test_the_reconciler_that_ran_is_required(self):
        self.enroll("codex")
        code, out = self.submit([], reconciler=())
        self.assertEqual(code, 2)
        self.assertIn("--reconciler-model", out["error"])
        self.assertFalse((self.tdir / "submit.json").exists())

    def test_diff_flag_replaces_the_reviewer_diff(self):
        self.enroll("codex")
        self.ran("codex")
        other = self.tmp / "live.diff"
        other.write_text("LIVE DIFF\n")
        s, f = self.write_inputs(
            [
                {"label": "Reviewer A", "findings": "mine"},
                {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
            ]
        )
        code, out = self.main(
            "submit", "--run-id", RUN, "--sources", str(s), "--findings", str(f),
            "--diff", str(other), "--reconciler-model", OPUS,
        )  # fmt: skip
        self.assertEqual(code, 0, out)
        packet = json.loads((self.tdir / "grade" / "grade.json").read_text())
        self.assertEqual(packet["live"]["diff"], "LIVE DIFF\n")

    def test_grade_that_cannot_start_is_a_skip_not_a_wait(self):
        self.enroll("codex", "agy")
        self.ran("codex")
        self.ran("agy")  # and no source carries its tag

        def no_fork(grade_dir):
            raise OSError(11, "Resource temporarily unavailable")

        sources = [
            {"label": "Reviewer A", "findings": "mine"},
            {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
        ]
        with mock.patch.object(self, "spawned", mock.Mock(append=no_fork)):
            code, out = self.submit(sources)
        self.assertEqual(code, 1, out)
        self.assertFalse(out["started"])
        self.assertIn("grade did not start", out["skipped_line"])
        self.assertIn("Resource temporarily unavailable", out["skipped_line"])
        state = json.loads((self.tdir / "submit.json").read_text())
        self.assertFalse(state["started"])
        self.assertNotIn("grade_started_at", state)
        # Both repo halves are recorded once: agy's, and codex's that no
        # grading will name.
        self.assertEqual([r["target"] for r in self.rows()], ["agy", "codex"])
        self.assertIn("grade did not start", self.rows()[1]["reason"])

        sleeps = self.fx.sleeps
        code, app = self.main("appendix", "--run-id", RUN)
        self.assertEqual(code, 0)
        self.assertEqual(
            (app["outcome"], app["summary"]), ("skipped", out["skipped_line"])
        )
        self.assertEqual(self.fx.sleeps, sleeps)

        code, again = self.submit(sources)
        self.assertEqual(code, 2)
        self.assertEqual(len(self.rows()), 2)

    def test_a_failed_rewrite_after_a_failed_start_leaves_no_started_marker(self):
        self.enroll("codex")
        self.ran("codex")
        real = driver.write_json
        writes = []

        def write(path, obj):
            if Path(path).name == "submit.json":
                writes.append(dict(obj))
                if len(writes) == 2:
                    raise OSError(28, "No space left on device", str(path))
            real(path, obj)

        def no_fork(grade_dir):
            raise OSError(11, "Resource temporarily unavailable")

        sources = [
            {"label": "Reviewer A", "findings": "mine"},
            {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
        ]
        with (
            mock.patch.object(driver, "write_json", write),
            mock.patch.object(self, "spawned", mock.Mock(append=no_fork)),
        ):
            code, out = self.submit(sources)
        self.assertEqual(code, 2, out)
        self.assertFalse((self.tdir / "submit.json").exists())
        # appendix fails at once rather than waiting for a grade that never ran.
        sleeps = self.fx.sleeps
        code, _ = self.main("appendix", "--run-id", RUN)
        self.assertEqual((code, self.fx.sleeps), (2, sleeps))
        # And submit can run again.
        code, out = self.submit(sources)
        self.assertEqual(code, 0, out)

    def test_a_marker_write_failure_is_exit_2_and_appends_no_row(self):
        self.enroll("codex", "agy")
        self.ran("codex")
        self.ran("agy")  # and no source carries its tag
        self.failing_write("submit.json")
        sources = [
            {"label": "Reviewer A", "findings": "mine"},
            {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
        ]
        code, out = self.submit(sources)
        self.assertEqual(code, 2)
        self.assertIn("No space left on device", out["error"])
        self.assertEqual((self.rows(), self.spawned), ([], []))
        code, out = self.submit(sources)
        self.assertEqual(code, 0, out)
        self.assertEqual([r["target"] for r in self.rows()], ["agy"])

    def test_a_skip_marker_write_failure_appends_no_row_until_the_retry(self):
        self.enroll("codex")
        self.ran("codex")
        self.failing_write("submit.json")
        code, _ = self.submit([{"label": "Reviewer A", "findings": "mine"}])
        self.assertEqual(code, 2)
        self.assertEqual(self.rows(), [])
        code, _ = self.submit([{"label": "Reviewer A", "findings": "mine"}])
        self.assertEqual(code, 1)
        self.assertEqual([r["target"] for r in self.rows()], ["codex"])

    def test_a_lost_shown_at_still_reports_grade_started(self):
        self.enroll("codex")
        self.ran("codex")
        # The first marker write succeeds; the shown_at rewrite fails.
        real = driver.write_json
        writes = []

        def write(path, obj):
            if Path(path).name == "submit.json":
                writes.append(dict(obj))
                if len(writes) == 2:
                    raise OSError(28, "No space left on device", str(path))
            real(path, obj)

        with mock.patch.object(driver, "write_json", write):
            code, out = self.submit(
                [
                    {"label": "Reviewer A", "findings": "mine"},
                    {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
                ]
            )
        self.assertEqual(code, 0, out)
        self.assertTrue(out["started"])
        self.assertIn("No space left on device", out["shown_at_error"])
        self.assertEqual(len(self.spawned), 1)
        state = json.loads((self.tdir / "submit.json").read_text())
        self.assertNotIn("shown_at", state)
        (self.tdir / "grade" / "appendix.json").write_text(
            json.dumps({"grading_id": "g", "findings": []})
        )
        (self.tdir / "grade" / "grade.exit").write_text("0\n")
        self.fx.t += 40
        code, app = self.main("appendix", "--run-id", RUN)
        self.assertEqual((code, app["extra_time_s"]), (0, 40))

    def test_a_tag_naming_an_unlaunched_reviewer(self):
        self.enroll("codex")
        self.ran("codex")
        code, out = self.submit(
            [
                {"label": "Reviewer A", "findings": "mine", "reviewer": "agy"},
                {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("agy", out["error"])
        self.assertEqual(self.spawned, [])
        self.assertFalse((self.tdir / "submit.json").exists())

    def test_malformed_inputs(self):
        self.enroll("codex")
        code, _ = self.submit({"not": "a list"})
        self.assertEqual(code, 2)
        code, _ = self.submit([{"label": "A", "findings": "x"}], [{"file": 1}])
        self.assertEqual(code, 2)
        code, _ = self.submit(
            [
                {"label": "A", "findings": "x", "reviewer": "codex"},
                {"label": "B", "findings": "y", "reviewer": "codex"},
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.spawned, [])


# --- appendix -----------------------------------------------------------------------


class CohortSubmitCase(SubmitCase):
    """`submit` and `audit` for a run in a cohort other than the default."""

    def submit_as(self, *reconciler):
        self.enroll("codex")
        self.ran("codex")
        return self.resubmit(*reconciler)

    def resubmit(self, *reconciler):
        sources = [
            {"label": "Reviewer A", "findings": "mine"},
            {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
        ]
        code, out = self.submit(sources, reconciler=reconciler)
        self.assertEqual(code, 0, out)
        # The change never drops the pair: it keeps its slot and is graded.
        self.assertEqual(out["enrolled"], ["codex"])
        self.assertEqual(len(self.spawned), 1)
        state = json.loads((self.tdir / "submit.json").read_text())
        self.assertEqual(state["reconciler"], out["reconciler"])
        return out["reconciler"]

    def forget_the_plan(self):
        """Rewrite start.json as a run started before it recorded a plan."""
        path = self.tdir / "start.json"
        state = json.loads(path.read_text())
        del state["planned_reconciler"]
        path.write_text(json.dumps(state))

    def audit(self, *argv):
        # The store is a live fetch; an empty one leaves only the run flags.
        def no_pairs(proto):
            return {r: [] for r in proto["reviewers"]}

        with mock.patch.object(trial, "store_pairs", no_pairs):
            _, out = self.main("audit", *argv)
        return out


class AstraSubstitutionTests(CohortSubmitCase):
    """A reconciler change after reservation in the astra cohort (#2078).
    `submit` finds the run under the astra root, so the change is measured
    against astra's planned reconciler, not v3's Opus."""

    trial_version = ASTRA

    def test_a_change_to_opus_is_recorded_and_flagged(self):
        rec = self.submit_as(
            "--reconciler-model", OPUS, "--reconciler-reason", "astra unavailable"
        )
        self.assertEqual(
            rec,
            {
                "planned": ASTRA_RECONCILER,
                "actual": OPUS,
                "substituted": True,
                "changed": False,
                "reason": "astra unavailable",
            },
        )
        [flag] = self.audit("--trial-version", ASTRA)["reconciler_substituted"]
        self.assertEqual(
            (flag["run_id"], flag["planned"], flag["actual"], flag["reason"]),
            (RUN, ASTRA_RECONCILER, OPUS, "astra unavailable"),
        )
        self.assertEqual(flag["pair_keys"]["codex"]["trial_version"], ASTRA)
        # v3's audit reads its own root and never sees an astra run.
        self.assertEqual(self.audit()["reconciler_substituted"], [])

    def test_the_planned_astra_reconciler_is_not_flagged(self):
        rec = self.submit_as("--reconciler-model", ASTRA_RECONCILER)
        self.assertEqual(
            rec,
            {
                "planned": ASTRA_RECONCILER,
                "actual": ASTRA_RECONCILER,
                "substituted": False,
                "changed": False,
            },
        )
        out = self.audit("--trial-version", ASTRA)
        self.assertEqual(
            (out["reconciler_substituted"], out["unreadable_runs"]), ([], [])
        )


class VendorReconcilerTests(CohortSubmitCase):
    """v3's rule is `reconciler_vendor`: another model of the vendor is a
    change, not a substitution."""

    def test_another_model_of_the_vendor_is_changed(self):
        rec = self.submit_as("--reconciler-model", "claude-opus-5-6")
        self.assertEqual(
            rec,
            {
                "planned": OPUS,
                "actual": "claude-opus-5-6",
                "substituted": False,
                "changed": True,
            },
        )
        # The shipped log is the owner's to write, and `clean` reads it too.
        with mock.patch.object(trial, "amendment_log_problems", return_value=[]):
            out = self.audit()
        [flag] = out["reconciler_changed"]
        self.assertEqual(
            (flag["run_id"], flag["planned"], flag["actual"]),
            (RUN, OPUS, "claude-opus-5-6"),
        )
        self.assertEqual(flag["pair_keys"]["codex"]["trial_version"], VERSION)
        self.assertEqual(out["reconciler_substituted"], [])
        self.assertIs(out["clean"], True)

    def test_another_vendor_or_an_unknown_model_is_substituted(self):
        self.enroll("codex")
        self.ran("codex")
        env = trial.make_env()
        state = {"planned_reconciler": OPUS}
        for actual in (ASTRA_RECONCILER, None):
            with self.subTest(actual):
                rec = driver.reconciler_record(env, state, actual, None)
                self.assertEqual((rec["substituted"], rec["changed"]), (True, False))

    def test_a_run_started_before_the_plan_was_recorded(self):
        # No plan and no exact model: nothing to have changed from.
        self.enroll("codex")
        self.ran("codex")
        self.forget_the_plan()
        rec = self.resubmit("--reconciler-model", "claude-opus-5-6")
        self.assertEqual(
            (rec["planned"], rec["substituted"], rec["changed"]), (None, False, False)
        )


class ExactReconcilerTests(CohortSubmitCase):
    """A cohort whose rule is one exact model, as the retired versions' is."""

    trial_version = EXACT

    def setUp(self):
        super().setUp()
        protocols = self.tmp / "protocols"
        protocols.mkdir()
        data = json.loads((trial.PROTOCOL_DIR / "repo-access-v2.json").read_text())
        del data["superseded_by"]
        data["trial_version"] = EXACT
        (protocols / "exact.json").write_text(json.dumps(data))
        patch = mock.patch.object(trial, "PROTOCOL_DIR", protocols)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_run_started_before_the_plan_was_recorded(self):
        # The plan is then the version's exact model.
        self.enroll("codex")
        self.ran("codex")
        self.forget_the_plan()
        rec = self.resubmit("--reconciler-model", OPUS)
        self.assertEqual(
            (rec["planned"], rec["substituted"], rec["changed"]), (OPUS, False, False)
        )


class AppendixTests(SubmitCase):
    def setUp(self):
        super().setUp()
        self.enroll("codex")
        self.ran("codex")
        self.submit(
            [
                {"label": "Reviewer A", "findings": "mine"},
                {"label": "Reviewer B", "findings": "x", "reviewer": "codex"},
            ]
        )
        self.grade_dir = self.tdir / "grade"
        self.started = self.fx.t
        self.calls_before = len(self.fx.calls)

    def appendix(self, *extra):
        code, out = self.main("appendix", "--run-id", RUN, *extra)
        # appendix never starts or re-runs grade, and runs no child at all.
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(len(self.fx.calls), self.calls_before)
        return code, out

    def grade_exits(self, status, appendix=None, stdout=""):
        if appendix is not None:
            (self.grade_dir / "appendix.json").write_text(json.dumps(appendix))
        (self.grade_dir / "grade.out").write_text(stdout)
        (self.grade_dir / "grade.exit").write_text(f"{status}\n")

    def test_findings(self):
        self.fx.at(
            self.started + 100,
            lambda: self.grade_exits(
                0,
                {
                    "grading_id": "g",
                    "findings": [
                        {
                            "file": "a.py",
                            "line": 3,
                            "issue": "off by one",
                            "recommended_fix": "use <=",
                            "raised_by": ["codex"],
                        },
                        {
                            "file": "b.py",
                            "line": None,
                            "issue": "leak",
                            "recommended_fix": "close it",
                            "raised_by": ["codex", "agy"],
                        },
                    ],
                },
            ),
        )
        code, out = self.appendix()
        self.assertEqual(code, 0)
        self.assertEqual(out["outcome"], "findings")
        self.assertEqual(out["summary"], "2 judgment calls, never fixes:")
        self.assertEqual(out["extra_time_s"], 100)
        self.assertEqual(
            out["findings"][1],
            {
                "file": "b.py",
                "line": None,
                "issue": "leak",
                "severity": "high",
                "recommended_fix": "close it",
                "raised_by": ["agy", "codex"],
            },
        )
        md = out["markdown"]
        self.assertIn(
            "- ❓ <label>: off by one — `a.py:3` · raised by codex · fix: use <=", md
        )
        self.assertIn(
            "- ❓ <label>: leak — `b.py` · raised by agy, codex · fix: close it", md
        )
        self.assertTrue(md.startswith("## Repo-access appendix\n"))
        self.assertTrue(
            md.endswith(
                "\n\n**Extra time:** 100s after the live report, apart from its latency\n"
            )
        )

    def test_a_finding_may_name_no_file_but_must_say_so(self):
        finding = {
            "file": None,
            "line": None,
            "issue": "title vague",
            "recommended_fix": "reword",
            "raised_by": ["codex"],
        }
        self.grade_exits(0, {"grading_id": "g", "findings": [finding]})
        code, out = self.appendix()
        self.assertEqual((code, out["outcome"]), (0, "findings"))
        self.assertIsNone(out["findings"][0]["file"])
        self.assertIn(
            "- ❓ <label>: title vague — no file · raised by codex · fix: reword\n",
            out["markdown"],
        )
        del finding["file"]
        self.grade_exits(0, {"grading_id": "g", "findings": [finding]})
        self.assertEqual(self.appendix()[1]["outcome"], "grading-failed")

    def test_no_findings(self):
        self.grade_exits(0, {"grading_id": "g", "findings": []})
        code, out = self.appendix()
        self.assertEqual(
            (out["outcome"], out["summary"]),
            ("no-findings", "➖ none — no extra findings"),
        )
        self.assertEqual(out["extra_time_s"], 0)

    def test_a_reviewer_whose_swap_did_not_grade_is_named(self):
        finding = {
            "file": "a.py",
            "line": 3,
            "issue": "off by one",
            "recommended_fix": "use <=",
            "raised_by": ["agy"],
        }
        state = self.tdir / "submit.json"
        state.write_text(
            json.dumps(dict(json.loads(state.read_text()), enrolled=["codex", "agy"]))
        )

        def missing(**statuses):
            return [
                {"reviewer": r, "status": s, "reason": "exit 1"}
                for r, s in statuses.items()
            ]

        for findings, ungraded, outcome, summary, named in (
            (
                [finding],
                missing(codex="invalid"),
                "findings",
                "1 judgment call, never fixes:",
                "codex (the grader's answer was invalid)",
            ),
            (
                [],
                missing(codex="missing"),
                "swaps-ungraded",
                "➖ incomplete — the swaps that graded add nothing",
                "codex (grading did not finish)",
            ),
            (
                [],
                missing(codex="invalid", agy="no-input"),
                "swaps-ungraded",
                "➖ unknown — no reviewer's swap graded",
                "codex (the grader's answer was invalid); "
                "agy (its repo review gave no output to grade)",
            ),
        ):
            with self.subTest(summary=summary):
                self.grade_exits(
                    1,
                    {"grading_id": "g", "findings": findings, "ungraded": ungraded},
                )
                code, out = self.appendix()
                self.assertEqual(code, 0)
                self.assertEqual((out["outcome"], out["summary"]), (outcome, summary))
                self.assertEqual(
                    [u["reviewer"] for u in out["ungraded"]],
                    [u["reviewer"] for u in ungraded],
                )
                md = out["markdown"]
                self.assertIn(
                    f"\n\n**Not graded, extra findings unknown:** {named}\n", md
                )
                self.assertNotIn("no extra findings", md)
                self.assertEqual("off by one" in md, bool(findings))

    def test_skipped_appendix(self):
        self.grade_exits(1, {"skipped": "matcher not frozen"})
        code, out = self.appendix()
        self.assertEqual(out["summary"], "➖ skipped — matcher not frozen")
        self.assertIsNotNone(out["extra_time"])

    def test_failed_with_no_file_names_the_error(self):
        self.grade_exits(
            2, stdout=json.dumps({"error": "appendix.json: cannot write"}) + "\n"
        )
        code, out = self.appendix()
        self.assertEqual(out["outcome"], "grading-failed")
        self.assertEqual(
            out["summary"], "➖ skipped — grading failed: appendix.json: cannot write"
        )

    def test_failed_with_no_file_and_no_error_names_the_status(self):
        self.grade_exits(137)
        code, out = self.appendix()
        self.assertEqual(out["summary"], "➖ skipped — grading failed: exit status 137")

    def test_grading_deadline_leaves_grade_running(self):
        code, out = self.appendix()
        self.assertEqual(out["outcome"], "grading-deadline")
        self.assertEqual(out["summary"], "➖ skipped — grading deadline")
        self.assertEqual(self.fx.t, self.started + SHARED + GRADING)
        self.assertEqual(out["extra_time_s"], SHARED + GRADING)

    def test_deadline_with_appendix_written_reads_it(self):
        (self.grade_dir / "appendix.json").write_text(
            json.dumps({"grading_id": "g", "findings": []})
        )
        code, out = self.appendix()
        self.assertEqual(out["outcome"], "no-findings")

    def test_malformed_appendix(self):
        for bad in (
            {"findings": [{"file": "a.py"}]},
            {"findings": [], "ungraded": ["codex"]},
        ):
            with self.subTest(bad):
                self.grade_exits(0, dict(bad, grading_id="g"))
                code, out = self.appendix()
                self.assertEqual(out["outcome"], "grading-failed")

    def test_max_wait(self):
        code, out = self.appendix("--max-wait", "10")
        self.assertEqual((code, out), (3, {"pending": True}))

    def test_a_second_appendix_call_reads_the_same_file(self):
        self.grade_exits(0, {"grading_id": "g", "findings": []})
        first = self.appendix()[1]
        second = self.appendix()[1]
        self.assertEqual(first["summary"], second["summary"])


class AppendixWithoutGradeTests(SubmitCase):
    def test_no_reviewer_enrolled(self):
        code, out = self.main("appendix", "--run-id", RUN)
        self.assertEqual(code, 0)
        self.assertEqual(out["summary"], driver.NONE_ENROLLED)
        self.assertIsNone(out["extra_time"])

    def test_submit_skip_is_the_whole_section(self):
        self.enroll("codex")
        self.ran("codex")
        self.submit([{"label": "Reviewer A", "findings": "mine"}])
        sleeps = self.fx.sleeps
        code, out = self.main("appendix", "--run-id", RUN)
        self.assertEqual(code, 0)
        self.assertEqual(
            out["summary"],
            "➖ skipped — codex's diff.out did not reach the reconciler",
        )
        self.assertIsNone(out["extra_time"])
        self.assertNotIn("Extra time", out["markdown"])
        self.assertEqual(self.fx.sleeps, sleeps)
        self.assertEqual(self.spawned, [])

    def test_before_submit_is_an_error(self):
        self.enroll("codex")
        code, out = self.main("appendix", "--run-id", RUN)
        self.assertEqual(code, 2)


# --- the real detached grade wrapper -------------------------------------------------


class SpawnGradeTests(unittest.TestCase):
    def test_wrapper_records_stdout_and_exit_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake = tmp_path / "fake-trial.py"
            fake.write_text(
                "import json, sys\n"
                "assert sys.argv[1:3] == ['grade', '--run-dir'], sys.argv\n"
                "print(json.dumps({'error': 'grade.json: not found'}))\n"
                "sys.exit(2)\n"
            )
            grade_dir = tmp_path / "grade dir"
            grade_dir.mkdir()
            driver.spawn_grade_process(sys.executable, fake, grade_dir)
            deadline = time.monotonic() + 20
            while not (grade_dir / "grade.exit").exists():
                self.assertLess(time.monotonic(), deadline, "wrapper never exited")
                time.sleep(0.05)
            self.assertEqual((grade_dir / "grade.exit").read_text().strip(), "2")
            self.assertEqual(driver._grade_failure(grade_dir), "grade.json: not found")

    def test_wrapper_passes_the_version_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake = tmp_path / "fake-trial.py"
            fake.write_text(
                "import json, sys\n"
                "assert sys.argv[1:3] == ['grade', '--run-dir'], sys.argv\n"
                "assert sys.argv[4:] == ['--trial-version', 'v x'], sys.argv\n"
                "print(json.dumps({}))\n"
            )
            grade_dir = tmp_path / "grade dir"
            grade_dir.mkdir()
            driver.spawn_grade_process(
                sys.executable, fake, grade_dir, "--trial-version", "v x"
            )
            deadline = time.monotonic() + 20
            while not (grade_dir / "grade.exit").exists():
                self.assertLess(time.monotonic(), deadline, "wrapper never exited")
                time.sleep(0.05)
            self.assertEqual((grade_dir / "grade.exit").read_text().strip(), "0")


class CliTests(unittest.TestCase):
    def test_usage_documents_every_driver_subcommand(self):
        doc = trial.__doc__ or ""
        for sub in ("candidates", "start", "wait-diff", "submit", "appendix"):
            self.assertIn(f"co-review-trial.py {sub} ", doc)
            self.assertIn(f"- `{sub}`", doc)

    def test_subprocess_usage_error_is_one_json_line(self):
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "wait-diff", "--run-id", RUN],
            capture_output=True,
            text=True,
            env=dict(os.environ, HOME=tempfile.gettempdir()),
        )
        self.assertEqual(out.returncode, 2)
        self.assertIn("error", json.loads(out.stdout))


if __name__ == "__main__":
    unittest.main()
