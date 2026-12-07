#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-trial.py.

HOME points at a temp dir for every case, so the state root is a fixture.
The gate's CLI probe goes through the module's run_version() seam, which the
in-process cases replace; one case runs the script as a subprocess with HOME
set, so the argparse and exit-code wiring is exercised for real.
"""

import builtins
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"
SHIPPED = ROOT / "scripts" / "co-review-trial" / "repo-access-v1.json"

_spec = importlib.util.spec_from_file_location("co_review_trial", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
trial = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trial)

VERSION = "repo-access-v1"
REPO = "owner/name"
CLI_PIN = "0.174.0"
REMOTE = "ssh://store.example/trial"
KEY = b"trial secret key bytes"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data)
    else:
        path.write_text(json.dumps(data))


class TrialCase(unittest.TestCase):
    """Temp HOME, temp plugin root and a frozen all-present fixture."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state = self.home / ".claude" / "co-review-trial"
        self.plugin = self.tmp / "plugin"
        for name, patch in (
            ("HOME", mock.patch.dict(os.environ, {"HOME": str(self.home)})),
            ("PLUGIN_ROOT", mock.patch.object(trial, "PLUGIN_ROOT", self.plugin)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.version_calls = []
        self.installed = "codex-cli " + CLI_PIN
        seam = mock.patch.object(trial, "run_version", self.fake_run_version)
        seam.start()
        self.addCleanup(seam.stop)

        shipped = json.loads(SHIPPED.read_text())
        self.proto = copy.deepcopy(shipped)
        self.proto["frozen"] = True
        self.proto["reservation_store"]["remote"] = REMOTE
        self.proto["launch_slots"]["key_commitment"] = hashlib.sha256(KEY).hexdigest()
        self.proto["cli"]["codex"]["version"] = CLI_PIN
        pins = {}
        for rel in ("skills/co-review/review_prompt.md", "scripts/co-review-trial.py"):
            body = f"pinned {rel}\n".encode()
            write(self.plugin / rel, body)
            pins[rel] = hashlib.sha256(body).hexdigest()
        self.proto["pinned_files"] = pins
        self.protocol_path = self.tmp / "protocol.json"
        self.save_protocol()

        write(self.state / "consent.json", {REPO: ["codex", "agy"]})
        write(
            self.state / "cohorts.json",
            {
                "codex": {"status": "open", "enrolled": 0},
                "agy": {"status": "open", "enrolled": 0},
            },
        )
        write(
            self.state / "store.json",
            {
                "trial_version": VERSION,
                "remote": REMOTE,
                "reachable": True,
                "checked_at": "2026-12-06T00:00:00Z",
            },
        )
        write(self.state / "hmac.key", KEY)
        write(
            self.state / "verification" / "codex.json",
            {
                "trial_version": VERSION,
                "reviewer": "codex",
                "cli_version": CLI_PIN,
                "passed": True,
            },
        )
        write(
            self.state / "permissions" / "codex.json",
            {"trial_version": VERSION, "reviewer": "codex", "passed": True},
        )

    def save_protocol(self):
        write(self.protocol_path, self.proto)

    def fake_run_version(self, argv):
        self.version_calls.append(argv)
        return self.installed

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = trial.main(list(argv))
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, f"expected one JSON line, got {lines!r}")
        return code, json.loads(lines[0])

    def gate(self, reviewer="codex"):
        return self.run_main("gate", reviewer, "--protocol", str(self.protocol_path))

    def eligible(self, **over):
        opts = {
            "reviewer": "codex",
            "repo": REPO,
            "mode": "interactive",
            "reconciler_model": "claude-opus-5-5",
            "model": "gpt-5.6-terra",
            "own_repo": True,
            "selected": True,
            "skipped": False,
        }
        opts.update(over)
        argv = [
            "eligible",
            opts["reviewer"],
            "--repo",
            opts["repo"],
            "--mode",
            opts["mode"],
            "--reconciler-model",
            opts["reconciler_model"],
            "--model",
            opts["model"],
            "--protocol",
            str(self.protocol_path),
        ]
        for flag in ("own_repo", "selected", "skipped"):
            if opts[flag]:
                argv.append("--" + flag.replace("_", "-"))
        return self.run_main(*argv)


class EligibleTests(TrialCase):
    def test_baseline_is_yes(self):
        code, out = self.eligible()
        self.assertEqual(
            (code, out), (0, {"reviewer": "codex", "eligible": "yes", "reasons": []})
        )

    def test_agy_baseline_is_yes(self):
        code, out = self.eligible(reviewer="agy", model="Gemini 4 Hydrogen (High)")
        self.assertEqual((code, out["eligible"]), (0, "yes"))

    def test_unattended_is_eligible(self):
        self.assertEqual(self.eligible(mode="unattended")[0], 0)

    def test_each_exclusion_flips_to_no(self):
        def cohort(status="open", enrolled=0):
            return lambda: write(
                self.state / "cohorts.json",
                {"codex": {"status": status, "enrolled": enrolled}},
            )

        cases: list = [
            (
                "unenrolled reviewer",
                {"reviewer": "copilot"},
                None,
                "reviewer-not-enrolled",
            ),
            ("post", {"mode": "post"}, None, "post-excluded"),
            ("not own repo", {"own_repo": False}, None, "not-own-repo"),
            (
                "reconciler",
                {"reconciler_model": "claude-fable-5-2"},
                None,
                "reconciler-model-mismatch",
            ),
            ("unselected", {"selected": False}, None, "not-selected"),
            ("skipped", {"skipped": True}, None, "skipped"),
            ("model", {"model": "gpt-6-astra"}, None, "model-mismatch"),
            ("other repo", {"repo": "owner/other"}, None, "no-consent"),
            (
                "consent lacks reviewer",
                {},
                lambda: write(self.state / "consent.json", {REPO: ["agy"]}),
                "no-consent",
            ),
            (
                "no consent file",
                {},
                lambda: (self.state / "consent.json").unlink(),
                "no-consent",
            ),
            ("paused", {}, cohort("paused"), "cohort-not-open"),
            ("closed", {}, cohort("closed"), "cohort-not-open"),
            (
                "no cohorts file",
                {},
                lambda: (self.state / "cohorts.json").unlink(),
                "cohort-not-open",
            ),
            (
                "reviewer absent from cohorts",
                {},
                lambda: write(
                    self.state / "cohorts.json",
                    {"agy": {"status": "open", "enrolled": 0}},
                ),
                "cohort-not-open",
            ),
            ("full", {}, cohort(enrolled=285), "cohort-full"),
            ("past full", {}, cohort(enrolled=300), "cohort-full"),
            # bool is an int subclass; false must not read as an empty cohort.
            ("bool count", {}, cohort(enrolled=False), "cohort-full"),
            ("negative count", {}, cohort(enrolled=-1), "cohort-full"),
        ]
        for name, over, mutate, reason in cases:
            with self.subTest(name):
                self.setUp()
                if mutate:
                    mutate()
                code, out = self.eligible(**over)
                self.assertEqual(code, 1)
                self.assertEqual(out["eligible"], "no")
                self.assertEqual(out["reasons"], [reason])

    def test_one_below_target_is_not_full(self):
        write(
            self.state / "cohorts.json", {"codex": {"status": "open", "enrolled": 284}}
        )
        self.assertEqual(self.eligible()[0], 0)

    def test_lists_every_failing_reason(self):
        code, out = self.eligible(own_repo=False, skipped=True, model="x")
        self.assertEqual(code, 1)
        self.assertEqual(out["reasons"], ["not-own-repo", "skipped", "model-mismatch"])

    def test_does_not_evaluate_the_gate(self):
        (self.state / "store.json").unlink()
        self.assertEqual(self.eligible()[0], 0)
        self.assertEqual(self.version_calls, [])


class GateTests(TrialCase):
    def test_open_with_every_record(self):
        code, out = self.gate()
        self.assertEqual(
            (code, out),
            (
                0,
                {
                    "reviewer": "codex",
                    "gate": "open",
                    "missing": [],
                    "trial_version": VERSION,
                },
            ),
        )
        self.assertEqual(self.version_calls, [["codex", "--version"]])

    def test_closed_with_each_single_record_missing(self):
        def stale(name):
            return lambda: write(
                self.state / name,
                dict(
                    json.loads((self.state / name).read_text()), trial_version="old-v0"
                ),
            )

        def proto(mutate):
            def apply():
                mutate(self.proto)
                self.save_protocol()

            return apply

        def set_installed(value):
            return lambda: setattr(self, "installed", value)

        cases: list = [
            ("consent", lambda: (self.state / "consent.json").unlink()),
            ("consent", lambda: write(self.state / "consent.json", {REPO: ["agy"]})),
            ("store", lambda: (self.state / "store.json").unlink()),
            ("store", stale("store.json")),
            (
                "store",
                lambda: write(
                    self.state / "store.json",
                    {"trial_version": VERSION, "remote": REMOTE, "reachable": False},
                ),
            ),
            (
                "store",
                lambda: write(
                    self.state / "store.json",
                    {
                        "trial_version": VERSION,
                        "remote": "ssh://elsewhere",
                        "reachable": True,
                    },
                ),
            ),
            ("store", proto(lambda p: p["reservation_store"].update(remote=None))),
            ("key_commitment", lambda: (self.state / "hmac.key").unlink()),
            ("key_commitment", lambda: write(self.state / "hmac.key", b"another key")),
            (
                "key_commitment",
                proto(lambda p: p["launch_slots"].update(key_commitment=None)),
            ),
            (
                "cli_verification",
                lambda: (self.state / "verification" / "codex.json").unlink(),
            ),
            ("cli_verification", stale("verification/codex.json")),
            (
                "cli_verification",
                lambda: write(
                    self.state / "verification" / "codex.json",
                    {
                        "trial_version": VERSION,
                        "reviewer": "codex",
                        "cli_version": CLI_PIN,
                        "passed": False,
                    },
                ),
            ),
            # The verified version differs from the pin.
            (
                "cli_verification",
                lambda: write(
                    self.state / "verification" / "codex.json",
                    {
                        "trial_version": VERSION,
                        "reviewer": "codex",
                        "cli_version": "0.173.0",
                        "passed": True,
                    },
                ),
            ),
            # The installed CLI differs from the verified (and pinned) one.
            ("cli_verification", set_installed("codex-cli 0.175.0")),
            ("cli_verification", set_installed(None)),
            (
                "cli_verification",
                proto(lambda p: p["cli"]["codex"].update(version=None)),
            ),
            (
                "permissions",
                lambda: (self.state / "permissions" / "codex.json").unlink(),
            ),
            ("permissions", stale("permissions/codex.json")),
            ("frozen", proto(lambda p: p.update(frozen=False))),
            (
                "frozen",
                proto(
                    lambda p: p["pinned_files"].update(
                        {"skills/co-review/review_prompt.md": None}
                    )
                ),
            ),
            (
                "frozen",
                lambda: write(
                    self.plugin / "scripts" / "co-review-trial.py", "edited\n"
                ),
            ),
            (
                "frozen",
                lambda: (self.plugin / "scripts" / "co-review-trial.py").unlink(),
            ),
            (
                "frozen",
                proto(lambda p: p["pinned_files"].update({"../outside": "0" * 64})),
            ),
            ("frozen", proto(lambda p: p.update(pinned_files={}))),
        ]
        for i, (missing, mutate) in enumerate(cases):
            with self.subTest(f"{i}: {missing}"):
                self.setUp()
                mutate()
                code, out = self.gate()
                self.assertEqual(code, 1)
                self.assertEqual(out["gate"], "closed")
                self.assertEqual(out["missing"], [missing])

    def test_null_pin_never_runs_the_cli(self):
        self.proto["cli"]["codex"]["version"] = None
        self.save_protocol()
        self.gate()
        self.assertEqual(self.version_calls, [])

    def test_agy_uses_its_own_records(self):
        code, out = self.gate("agy")
        self.assertEqual(code, 1)
        self.assertEqual(out["missing"], ["cli_verification", "permissions"])

    def test_unknown_reviewer_is_an_error(self):
        code, out = self.gate("copilot")
        self.assertEqual(code, 2)
        self.assertIn("error", out)


class ShippedProtocolTests(TrialCase):
    def test_fixed_values(self):
        p = json.loads(SHIPPED.read_text())
        self.assertEqual(p["trial_version"], VERSION)
        self.assertIs(p["frozen"], False)
        self.assertEqual(p["reviewers"], ["codex", "agy"])
        self.assertEqual(p["allocation"]["target_pairs"], {"codex": 285, "agy": 100})
        self.assertEqual(p["deadlines"]["shared_deadline_seconds"], 900)
        self.assertEqual(p["deadlines"]["grading_deadline_seconds"], 1200)
        self.assertEqual(p["snapshot_policy"]["capture_recovery_window_days"], 14)
        self.assertEqual(p["snapshot_policy"]["export_lease_seconds"], 1800)
        look = p["stopping"]["safety_look"]
        self.assertEqual(
            (
                look["first_enrolled_pairs"],
                look["pause_if_treatment_exceeds_control_by_pp"],
            ),
            (50, 10),
        )
        self.assertEqual(
            p["thresholds"],
            {
                "primary_wrong_share_diff_upper_bound_below": 0,
                "high_per_assignment_diff_lower_bound_above": -0.1,
                "observed_operational_failure_increase_max_pp": 5,
            },
        )
        a = p["analysis"]
        self.assertEqual(
            (a["bootstrap_resamples"], a["bootstrap_seed"], a["interval"]),
            (10000, 20261206, "percentile"),
        )
        self.assertEqual(
            a["operational_failure_interval"], "newcombe-paired-score-method-10"
        )
        self.assertEqual(
            p["models"]["reviewers"],
            {"codex": "gpt-5.6-terra", "agy": "Gemini 4 Hydrogen (High)"},
        )
        self.assertEqual(p["models"]["grader"], "claude-opus-5-5")
        self.assertEqual(p["eligibility"]["reconciler_model"], "claude-opus-5-5")
        self.assertEqual(
            p["launch_slots"]["message"],
            ["trial_version", "host", "run_id", "reviewer"],
        )

    def test_grade_labels_match_the_recorder(self):
        spec = importlib.util.spec_from_file_location(
            "co_review_record", ROOT / "scripts" / "co-review-record.py"
        )
        assert spec is not None and spec.loader is not None
        record = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(record)
        labels = json.loads(SHIPPED.read_text())["grade_mapping"]["labels"]
        self.assertEqual(set(labels), record.VERDICTS)

    def test_freeze_time_values_are_null(self):
        p = json.loads(SHIPPED.read_text())
        for reviewer in ("codex", "agy"):
            self.assertIsNone(p["cli"][reviewer]["version"])
            self.assertEqual(
                p["cli"][reviewer]["invocations"], {"diff": None, "repo": None}
            )
        self.assertIsNone(p["reservation_store"]["remote"])
        self.assertIsNone(p["launch_slots"]["key_commitment"])
        self.assertIsNone(p["models"]["matcher"])
        self.assertIsNone(p["models"]["matcher_prompt_sha256"])
        self.assertTrue(p["pinned_files"])
        self.assertTrue(all(v is None for v in p["pinned_files"].values()))

    def test_shipped_gate_is_closed_with_no_state(self):
        shutil.rmtree(self.state)
        for reviewer in ("codex", "agy"):
            code, out = self.run_main("gate", reviewer)
            self.assertEqual(code, 1)
            self.assertEqual(out["missing"], list(trial.GATE_RECORDS))
        self.assertEqual(self.version_calls, [])


class ErrorTests(TrialCase):
    def test_malformed_consent_is_an_error(self):
        for body in ("{not json", json.dumps({REPO: "codex"}), json.dumps(["codex"])):
            with self.subTest(body):
                write(self.state / "consent.json", body)
                self.assertEqual(self.eligible()[0], 2)
                self.assertEqual(self.gate()[0], 2)

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0, "root reads mode-000 files"
    )
    def test_unreadable_key_is_an_error(self):
        key = self.state / "hmac.key"
        key.chmod(0)
        self.addCleanup(key.chmod, 0o600)
        self.assertEqual(self.gate()[0], 2)

    def test_malformed_protocol_is_an_error(self):
        write(self.protocol_path, "{")
        self.assertEqual(self.gate()[0], 2)
        write(self.protocol_path, {"reviewers": ["codex"]})
        self.assertEqual(self.gate()[0], 2)
        self.protocol_path.unlink()
        self.assertEqual(self.eligible()[0], 2)

    def test_bad_arguments_are_errors(self):
        for argv in (
            [],
            ["reserve", "codex"],
            ["gate"],
            ["gate", "codex", "--bogus"],
            ["eligible", "codex", "--repo", REPO],
            [
                "eligible",
                "codex",
                "--repo",
                REPO,
                "--mode",
                "batch",
                "--reconciler-model",
                "m",
                "--model",
                "m",
            ],
            [
                "eligible",
                "codex",
                "--repo",
                "noslash",
                "--mode",
                "interactive",
                "--reconciler-model",
                "m",
                "--model",
                "m",
            ],
            [
                "eligible",
                "codex",
                "--repo",
                REPO + "\n",
                "--mode",
                "interactive",
                "--reconciler-model",
                "m",
                "--model",
                "m",
            ],
        ):
            with self.subTest(argv):
                code, out = self.run_main(*argv)
                self.assertEqual(code, 2)
                self.assertIn("error", out)


class NoLedgerReadTests(TrialCase):
    def test_never_opens_the_ordinary_ledger_dir(self):
        ledger = self.home / ".claude" / "co-review"
        write(ledger / "findings.jsonl", "{}\n")
        seen = []

        def recorder(real):
            def wrapper(target, *args, **kwargs):
                seen.append(
                    Path(os.fsdecode(target))
                    if isinstance(target, (str, bytes, os.PathLike))
                    else None
                )
                return real(target, *args, **kwargs)

            return wrapper

        real_open = builtins.open
        patches = [
            mock.patch("builtins.open", recorder(real_open)),
            mock.patch("io.open", recorder(io.open)),
            mock.patch.object(Path, "read_text", recorder(Path.read_text)),
            mock.patch.object(Path, "read_bytes", recorder(Path.read_bytes)),
            mock.patch.object(Path, "open", recorder(Path.open)),
        ]
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            self.assertEqual(self.eligible()[0], 0)
            self.assertEqual(self.gate()[0], 0)
        paths = [seen_path for seen_path in seen if seen_path is not None]
        # The wrappers must actually observe the script's reads, or the
        # assertion below proves nothing.
        self.assertIn(self.state / "consent.json", paths)
        self.assertIn(self.state / "hmac.key", paths)
        ledger_root = ledger.resolve()
        for opened in paths:
            self.assertNotIn(
                ledger_root,
                [opened.resolve(), *opened.resolve().parents],
                f"opened {opened}",
            )


class KeyTests(TrialCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_keygen_writes_a_private_key_and_refuses_to_overwrite(self):
        key = self.state / "hmac.key"
        key.unlink()
        code, out = self.run_main("keygen")
        self.assertEqual(code, 0)
        body = key.read_bytes()
        self.assertEqual(len(body), 32)
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            out, {"commitment": hashlib.sha256(body).hexdigest(), "path": str(key)}
        )
        code, out = self.run_main("keygen")
        self.assertEqual(code, 2)
        self.assertIn("error", out)
        self.assertEqual(key.read_bytes(), body)

    def test_keygen_failed_write_leaves_no_key_behind(self):
        key = self.state / "hmac.key"
        key.unlink()
        for fake in (
            mock.Mock(side_effect=OSError(28, "No space left on device")),
            mock.Mock(return_value=5),  # a short write
        ):
            with mock.patch.object(trial.os, "write", fake):
                code, out = self.run_main("keygen")
            self.assertEqual(code, 2)
            self.assertIn("cannot write", out["error"])
            self.assertFalse(key.exists())
        # Nothing stranded, so a retry succeeds.
        self.assertEqual(self.run_main("keygen")[0], 0)
        self.assertEqual(len(key.read_bytes()), 32)

    def test_check_key(self):
        code, out = self.run_main("check-key")
        self.assertEqual((code, out["key"]), (0, "match"))
        write(self.state / "hmac.key", b"another key")
        self.assertEqual(self.run_main("check-key")[1]["key"], "mismatch")
        (self.state / "hmac.key").unlink()
        code, out = self.run_main("check-key")
        self.assertEqual((code, out["key"]), (1, "absent"))
        self.proto["launch_slots"]["key_commitment"] = None
        self.save_protocol()
        code, out = self.run_main("check-key")
        self.assertEqual((code, out["key"]), (1, "no-commitment"))

    def test_gate_uses_the_shared_key_check(self):
        with mock.patch.object(trial, "key_status", wraps=trial.key_status) as spy:
            self.assertEqual(self.gate()[0], 0)
        self.assertEqual(spy.call_count, 1)
        with mock.patch.object(trial, "key_status", return_value="mismatch"):
            code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["key_commitment"]))


class ReserveCliTests(TrialCase):
    def setUp(self):
        super().setUp()
        self.remote = str(self.tmp / "store.git")
        env = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "CO_REVIEW_HOST": "host-a",
        }
        for patch in (
            mock.patch.dict(os.environ, env),
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)
        subprocess.run(
            ["git", "init", "-q", "--bare", self.remote],
            check=True,
            capture_output=True,
        )
        self.set_proto(remote=self.remote)

    def set_proto(self, remote=None, target=None):
        if remote is not None:
            self.proto["reservation_store"]["remote"] = remote
        if target is not None:
            self.proto["allocation"]["target_pairs"]["codex"] = target
        self.save_protocol()

    def reserve(self, run_id="run-1", digest="ab" * 32, reviewer="codex"):
        return self.run_main(
            "reserve", "--reviewer", reviewer, "--run-id", run_id,
            "--capture-digest", digest,
        )  # fmt: skip

    def test_a_filesystem_failure_is_an_error_not_refused(self):
        # Exit 1 means `refused`, so an OSError must not escape as a traceback.
        with mock.patch.object(
            trial.store.GitStore, "locked", side_effect=PermissionError(13, "denied")
        ):
            code, out = self.reserve()
        self.assertEqual(code, 2)
        self.assertIn("reservation store", out["error"])

    def test_reserved_then_existing_then_refused(self):
        code, out = self.reserve()
        self.assertEqual((code, out["outcome"], out["position"]), (0, "reserved", 1))
        self.assertEqual(out["target"], 285)
        self.assertEqual(
            out["pair"]["pair_key"],
            {
                "trial_version": VERSION,
                "host": "host-a",
                "run_id": "run-1",
                "reviewer": "codex",
            },
        )
        self.assertIn(out["slot_order"], (["repo", "diff"], ["diff", "repo"]))
        self.assertEqual(set(out["deadlines"]), {"diff", "repo"})
        code, again = self.reserve()
        self.assertEqual((code, again["outcome"]), (0, "existing"))
        self.assertEqual(again["pair"], out["pair"])
        self.set_proto(target=1)
        code, out = self.reserve("run-2")
        self.assertEqual((code, out["outcome"], out["pair"]), (1, "refused", None))

    def test_unreachable_and_contended_exit_codes(self):
        self.set_proto(remote=str(self.tmp / "missing.git"))
        code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (3, "unreachable"))
        with mock.patch.object(
            trial.store.GitStore, "reserve", return_value={"outcome": "contended"}
        ):
            code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (4, "contended"))

    def test_push_url_mismatch_is_an_error(self):
        self.assertEqual(self.reserve()[0], 0)
        other = str(self.tmp / "other.git")
        subprocess.run(["git", "init", "-q", "--bare", other], check=True)
        clone = self.state / "store-clone"
        subprocess.run(
            ["git", f"--git-dir={clone}", "config", "remote.origin.pushurl", other],
            check=True,
        )
        code, out = self.reserve("run-2")
        self.assertEqual(code, 2)
        self.assertIn("pushurl", out["error"])

    def test_preconditions_are_errors(self):
        def proto(mutate):
            def apply():
                mutate(self.proto)
                self.save_protocol()

            return apply

        cases = [
            ("no key", lambda: (self.state / "hmac.key").unlink(), {}),
            ("wrong key", lambda: write(self.state / "hmac.key", b"x"), {}),
            (
                "no commitment",
                proto(lambda p: p["launch_slots"].update(key_commitment=None)),
                {},
            ),
            (
                "no remote",
                proto(lambda p: p["reservation_store"].update(remote=None)),
                {},
            ),
            (
                "ledger remote",
                lambda: os.environ.update(CO_REVIEW_LEDGER_REMOTE=self.remote),
                {},
            ),
            ("unenrolled", None, {"reviewer": "copilot"}),
            ("bad digest", None, {"digest": "abc"}),
            ("bad run id", None, {"run_id": "../x"}),
        ]
        for name, mutate, over in cases:
            with self.subTest(name):
                self.setUp()
                if mutate:
                    mutate()
                code, out = self.reserve(**over)
                self.assertEqual(code, 2)
                self.assertIn("error", out)
                os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)


class SubprocessTests(unittest.TestCase):
    def test_real_cli_with_home(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            gate = subprocess.run(
                [sys.executable, str(SCRIPT), "gate", "codex"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gate.returncode, 1, gate.stderr)
            self.assertEqual(
                json.loads(gate.stdout)["missing"], list(trial.GATE_RECORDS)
            )

            state = Path(home) / ".claude" / "co-review-trial"
            write(state / "consent.json", {REPO: ["codex"]})
            write(state / "cohorts.json", {"codex": {"status": "open", "enrolled": 3}})
            argv = [
                sys.executable,
                str(SCRIPT),
                "eligible",
                "codex",
                "--repo",
                REPO,
                "--mode",
                "unattended",
                "--reconciler-model",
                "claude-opus-5-5",
                "--model",
                "gpt-5.6-terra",
                "--own-repo",
                "--selected",
            ]
            ok = subprocess.run(argv, env=env, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["eligible"], "yes")

            bad = subprocess.run(
                argv[:3] + ["nope"], env=env, capture_output=True, text=True
            )
            self.assertEqual(bad.returncode, 2)
            self.assertIn("error", json.loads(bad.stdout))


if __name__ == "__main__":
    unittest.main()
