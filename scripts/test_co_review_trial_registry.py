#!/usr/bin/env python3
"""Tests for co-review-trial.py's protocol registry and per-version state
roots (#2052).

A second protocol is registered beside a copy of the shipped one, in a temp
protocol dir, and HOME is a temp dir, so T is a fixture. The cases show that
the second version's verification, permissions, key, outbox and runs live
under T/<trial_version>/, that the default's records at T are untouched,
and that the shared consent file stays at T. No network: both protocols
have reservation_store.remote unset.
"""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"
VERIFY = ROOT / "scripts" / "co-review-trial-verify.py"
SHIPPED = ROOT / "scripts" / "co-review-trial" / "repo-access-v2.json"
SHIPPED_ASTRA = ROOT / "scripts" / "co-review-trial" / "repo-access-astra-v1.json"

DEFAULT = "repo-access-v2"
ASTRA = "repo-access-astra-v1"
ASTRA_RECONCILER = "gpt-6.3-astra"
OTHER = "repo-access-other-v1"
OTHER_RECONCILER = "other-reconciler-model"
REHEARSAL = "repo-access-other-v1-rehearsal"
V3_REHEARSAL = "repo-access-v3-rehearsal"
ASTRA_REHEARSAL = "repo-access-astra-v2-rehearsal"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    # dataclasses resolve a class's module through sys.modules.
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


trial = load("co_review_trial_registry_under_test", SCRIPT)
verify = load("co_review_trial_verify_registry_under_test", VERIFY)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def split_protocol(version):
    """The shipped v2 as a (core, ops) pair under `version`."""
    core = json.loads(SHIPPED.read_text())
    models = core["models"]
    del models["reviewers"]
    ops = {
        "trial_version": version,
        "models": {k: models.pop(k) for k in ("grader", "matcher")},
        "reservation_store": {"remote": None},
        "pinned_files": {},
    }
    del core["reservation_store"]["remote"]
    core["trial_version"] = version
    core["eligibility"]["reconciler_model"] = "split-reconciler-model"
    core["model_requirements"] = list(trial.MODEL_REQUIREMENTS)
    core["amendment_rule"] = {
        "fields": {
            "models.grader": "reported_by:grader_model",
            "models.matcher": "reported_by:matcher_model",
            "reservation_store.remote": "recorded",
            "pinned_files": "recorded",
        }
    }
    return core, ops


class RegistryCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.t = self.home / ".claude" / "co-review-trial"
        self.protocols = self.tmp / "protocols"
        shipped = json.loads(SHIPPED.read_text())
        shipped["reservation_store"]["remote"] = None
        self.default_path = self.protocols / "repo-access-v2.json"
        write_json(self.default_path, shipped)
        other = copy.deepcopy(shipped)
        other["trial_version"] = OTHER
        other["eligibility"]["reconciler_model"] = OTHER_RECONCILER
        other["launch_slots"]["key_commitment"] = None
        self.other_path = self.protocols / "repo-access-other-v1.json"
        write_json(self.other_path, other)
        for mod in (trial, verify.trial):
            for name, value in (
                ("DEFAULT_PROTOCOL", self.default_path),
                ("PROTOCOL_DIR", self.protocols),
            ):
                patch = mock.patch.object(mod, name, value)
                patch.start()
                self.addCleanup(patch.stop)
        for env_patch in (
            mock.patch.dict(
                os.environ,
                {
                    "HOME": str(self.home),
                    "CO_REVIEW_TRIAL_HOME": str(self.t),
                    "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_CONFIG_NOSYSTEM": "1",
                },
            ),
            mock.patch.object(verify, "PROTOCOL", self.default_path),
        ):
            env_patch.start()
            self.addCleanup(env_patch.stop)
        self.addCleanup(trial.activate, None)
        self.addCleanup(verify.trial.activate, None)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = trial.main(list(argv))
        return code, out.getvalue().splitlines()

    def run_json(self, *argv):
        code, lines = self.run_main(*argv)
        self.assertEqual(len(lines), 1, f"expected one JSON line, got {lines!r}")
        return code, json.loads(lines[0])


class RegistryTests(RegistryCase):
    def test_lists_the_default_first_then_the_others(self):
        self.assertEqual(
            trial.registry(),
            {DEFAULT: self.default_path, OTHER: self.other_path},
        )

    def test_a_superseded_protocol_is_not_registered(self):
        data = json.loads(self.other_path.read_text())
        data["superseded_by"] = DEFAULT
        write_json(self.other_path, data)
        self.assertEqual(list(trial.registry()), [DEFAULT])
        with self.assertRaisesRegex(trial.TrialError, "not registered"):
            trial.activate(OTHER)

    def test_shipped_dir_registers_the_cohorts_and_no_rehearsal(self):
        with (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", SHIPPED),
            mock.patch.object(trial, "PROTOCOL_DIR", SHIPPED.parent),
        ):
            self.assertEqual(list(trial.registry()), [DEFAULT, ASTRA])
            self.assertEqual(list(trial.live_registry()), [DEFAULT, ASTRA])
            self.assertEqual(trial.protocol_for_reconciler(ASTRA_RECONCILER), ASTRA)
            self.assertEqual(trial.protocol_for_reconciler("claude-opus-5-5"), DEFAULT)
            self.assertIsNone(trial.protocol_for_reconciler("claude-opus-5-6"))

    def test_every_shipped_split_protocol_has_its_key_and_its_log(self):
        with (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", SHIPPED),
            mock.patch.object(trial, "PROTOCOL_DIR", SHIPPED.parent),
        ):
            shipped = dict(trial.registry())
        # Retired, but their records are still read under these files.
        for version in (V3_REHEARSAL, ASTRA_REHEARSAL):
            shipped[version] = SHIPPED.parent / f"{version}.core.json"
        commitments = []
        for version, path in shipped.items():
            files = trial.protocol_files(path)
            if files["ops"] is None:
                continue
            with self.subTest(version):
                proto = trial.load_protocol(path)
                self.assertIs(proto["frozen"], True)
                commitment = proto["launch_slots"]["key_commitment"]
                self.assertRegex(str(commitment), r"\A[0-9a-f]{64}\Z")
                commitments.append(commitment)
                # A log that is missing, or behind the operations file, is one.
                self.assertEqual(trial.amendment_log_problems(proto, files), [])
        self.assertEqual(len(set(commitments)), len(commitments))

    def test_a_split_protocol_registers_once_by_its_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            protocols = Path(tmp)
            for shipped in (SHIPPED, SHIPPED_ASTRA):
                (protocols / shipped.name).write_bytes(shipped.read_bytes())
            core, ops = split_protocol("repo-access-split-v1")
            write_json(protocols / "split.core.json", core)
            write_json(protocols / "split.ops.json", ops)
            (protocols / "split.amendments.jsonl").write_text("{}\n")
            with (
                mock.patch.object(trial, "DEFAULT_PROTOCOL", protocols / SHIPPED.name),
                mock.patch.object(trial, "PROTOCOL_DIR", protocols),
            ):
                self.assertEqual(
                    trial.registry(),
                    {
                        DEFAULT: protocols / SHIPPED.name,
                        ASTRA: protocols / SHIPPED_ASTRA.name,
                        "repo-access-split-v1": protocols / "split.core.json",
                    },
                )
                # The active protocol is the merged one.
                trial.activate("repo-access-split-v1")
                self.assertEqual(
                    trial.active_protocol()["models"]["grader"],
                    ops["models"]["grader"],
                )

    def test_an_operations_file_without_its_core_is_an_error(self):
        write_json(self.protocols / "y.ops.json", {"trial_version": "y"})
        with self.assertRaisesRegex(trial.TrialError, "y.ops.json: .*no y.core.json"):
            trial.registry()

    def test_looks_up_by_reconciler_model(self):
        self.assertEqual(trial.protocol_for_reconciler("claude-opus-5-5"), DEFAULT)
        self.assertEqual(trial.protocol_for_reconciler(OTHER_RECONCILER), OTHER)
        self.assertIsNone(trial.protocol_for_reconciler("no-such-model"))

    def test_two_versions_claiming_one_reconciler_is_an_error(self):
        data = json.loads(self.other_path.read_text())
        data["eligibility"]["reconciler_model"] = "claude-opus-5-5"
        write_json(self.other_path, data)
        with self.assertRaisesRegex(trial.TrialError, "claimed by"):
            trial.protocol_for_reconciler("claude-opus-5-5")

    def vendor_versions(self, **patterns):
        """Register a version per keyword whose rule is only that vendor
        pattern, in place of the exact-model `other`."""
        self.other_path.unlink(missing_ok=True)
        for name, pattern in patterns.items():
            data = json.loads(self.default_path.read_text())
            data["trial_version"] = f"repo-access-{name}-v1"
            del data["eligibility"]["reconciler_model"]
            data["eligibility"]["reconciler_vendor"] = pattern
            write_json(self.protocols / f"{name}.json", data)

    def test_a_vendor_pattern_takes_any_model_of_that_vendor(self):
        self.vendor_versions(claude="^claude-", gpt="^gpt-")
        for model, want in (
            ("claude-opus-5-6", "repo-access-claude-v1"),
            ("gpt-6.4-astra", "repo-access-gpt-v1"),
            ("gemini-4-hydrogen-high", None),
        ):
            with self.subTest(model):
                self.assertEqual(trial.protocol_for_reconciler(model), want)
        # v2's exact model is the claude pattern's too.
        with self.assertRaisesRegex(trial.TrialError, "claimed by"):
            trial.protocol_for_reconciler("claude-opus-5-5")

    def test_an_unusable_vendor_pattern_names_its_version(self):
        # A model no other version claims: "" would match it, not collide.
        for bad in ("(", "", 5, None):
            with self.subTest(bad):
                self.vendor_versions(bad=bad)
                with self.assertRaisesRegex(trial.TrialError, "repo-access-bad-v1"):
                    trial.protocol_for_reconciler("gemini-4-hydrogen-high")

    def test_a_duplicate_version_is_an_error(self):
        write_json(
            self.protocols / "zz-copy.json", json.loads(self.other_path.read_text())
        )
        with self.assertRaisesRegex(trial.TrialError, "already registered"):
            trial.registry()

    def test_a_version_naming_a_state_entry_is_an_error(self):
        for bad in ("runs", "store.json", "../x", ".hidden"):
            data = json.loads(self.other_path.read_text())
            data["trial_version"] = bad
            write_json(self.other_path, data)
            with self.assertRaisesRegex(trial.TrialError, "cannot name a state root"):
                trial.registry()

    def test_state_roots(self):
        trial.activate(None)
        self.assertEqual(trial.state_root(), self.t)
        trial.activate(DEFAULT)
        self.assertEqual(trial.state_root(), self.t)
        self.assertEqual(trial.active_protocol()["trial_version"], DEFAULT)
        trial.activate(OTHER)
        self.assertEqual(trial.state_root(), self.t / OTHER)
        self.assertEqual(trial.active_protocol()["trial_version"], OTHER)
        with self.assertRaisesRegex(trial.TrialError, "not registered"):
            trial.activate("repo-access-v9")

    def test_unknown_version_is_exit_2(self):
        code, out = self.run_json("check-key", "--trial-version", "repo-access-v9")
        self.assertEqual(code, 2)
        self.assertIn("not registered", out["error"])


class ShippedAstraTests(RegistryCase):
    def test_is_v2_with_its_own_reconciler_key_and_store(self):
        v2 = json.loads(SHIPPED.read_text())
        astra = json.loads(SHIPPED_ASTRA.read_text())
        self.assertEqual(astra["trial_version"], ASTRA)
        self.assertEqual(astra["eligibility"]["reconciler_model"], ASTRA_RECONCILER)
        self.assertEqual(
            astra["allocation"]["target_pairs"], {"codex": 285, "agy": 100}
        )
        # Frozen, with its own launch-slot key and its own reservation store.
        self.assertIs(astra["frozen"], True)
        commitment = astra["launch_slots"]["key_commitment"]
        self.assertRegex(commitment, r"\A[0-9a-f]{64}\Z")
        self.assertNotEqual(commitment, v2["launch_slots"]["key_commitment"])
        remote = astra["reservation_store"]["remote"]
        self.assertTrue(remote)
        self.assertNotEqual(remote, v2["reservation_store"]["remote"])
        self.assertNotIn("superseded_by", astra)
        # Its live reconciler is not the grader's model, so its harness text
        # names model difference as well; v2's does not.
        self.assertIn("model difference", astra["grading_packets"]["harness"])
        self.assertNotIn("model difference", v2["grading_packets"]["harness"])
        for proto in (v2, astra):
            del proto["grading_packets"]["harness"]
            del proto["trial_version"], proto["frozen"]
            del proto["eligibility"]["reconciler_model"]
            del proto["launch_slots"]["key_commitment"]
            del proto["reservation_store"]["remote"]
        self.assertEqual(astra, v2)

    def test_its_gate_is_closed(self):
        with (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", SHIPPED),
            mock.patch.object(trial, "PROTOCOL_DIR", SHIPPED.parent),
            mock.patch.object(trial, "PLUGIN_ROOT", ROOT),
        ):
            for reviewer in ("codex", "agy"):
                code, out = self.run_json("gate", reviewer, "--trial-version", ASTRA)
                self.assertEqual(code, 1)
                # The shipped pins hold, so only this host's records are
                # missing: here, no key under the astra root.
                self.assertNotIn("frozen", out["missing"])
                self.assertIn("key_commitment", out["missing"])
                self.assertIn("store", out["missing"])


def set_leaves(proto):
    """Every leaf of `proto` by its key path."""
    out = {}
    for path in trial.accounting.leaves(proto):
        value = proto
        for key in path:
            value = value[key]
        out[path] = value
    return out


class ShippedRehearsalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v2 = json.loads(SHIPPED.read_text())
        cls.paths = {
            version: SHIPPED.parent / f"{version}.core.json"
            for version in (V3_REHEARSAL, ASTRA_REHEARSAL)
        }
        cls.protos = {v: trial.load_protocol(p) for v, p in cls.paths.items()}
        cls.analysis = load(
            "co_review_trial_analysis_registry_under_test",
            ROOT / "scripts" / "co-review-trial" / "analysis.py",
        )

    def test_they_differ_only_in_what_separates_the_cohorts(self):
        v3, astra = (
            set_leaves(self.protos[v]) for v in (V3_REHEARSAL, ASTRA_REHEARSAL)
        )
        differ = {k for k in set(v3) | set(astra) if v3.get(k) != astra.get(k)}
        self.assertEqual(
            differ,
            {
                ("trial_version",),
                ("superseded_by",),
                ("eligibility", "reconciler_vendor"),
                ("launch_slots", "key_commitment"),
                ("operations", "initial_ops_sha256"),
            },
        )

    def test_each_takes_its_own_vendor(self):
        for version, takes, refuses in (
            (V3_REHEARSAL, "claude-opus-5-6", "gpt-6.4-astra"),
            (ASTRA_REHEARSAL, "gpt-6.4-astra", "claude-opus-5-6"),
        ):
            with self.subTest(version):
                proto = self.protos[version]
                self.assertTrue(trial.reconciler_matches(proto, takes))
                self.assertFalse(trial.reconciler_matches(proto, refuses))

    def test_only_the_rehearsals_accept_fewer_agy_exclusions(self):
        pinned = {p.stem: trial.load_protocol(p) for p in (SHIPPED, SHIPPED_ASTRA)}
        record = {"reviewer": "agy", "passed": True, "cli_version": "1.6.1"}
        for version, proto in {**pinned, **self.protos}.items():
            listed = proto["snapshot_policy"]["agy_extra_exclusions"]
            for found, accepted in (
                (listed, True),
                (listed[:1], version not in pinned),
                ([], version not in pinned),
                ([*listed, "CLAUDE.md"], False),
            ):
                with self.subTest(version, found=found):
                    self.assertEqual(
                        trial.agy_exclusions(
                            proto, dict(record, extra_exclusions=found)
                        ),
                        listed if accepted else None,
                    )

    def test_each_is_retired_for_the_protocol_it_rehearsed(self):
        # Its pins name the files it ran on, so they no longer match.
        self.assertEqual(
            {v: p["superseded_by"] for v, p in self.protos.items()},
            {V3_REHEARSAL: "repo-access-v3", ASTRA_REHEARSAL: "repo-access-astra-v2"},
        )

    def test_the_frozen_inputs_are_split_in_two(self):
        for version, proto in self.protos.items():
            with self.subTest(version):
                self.assertIs(proto["frozen"], True)
                sides = (proto["pinned_files_core"], proto["pinned_files_ops"])
                self.assertEqual([len(side) for side in sides], [25, 11])
                self.assertEqual(
                    set(proto["pinned_files"]), set(self.v2["pinned_files"])
                )

    def test_the_core_describes_the_analysis_that_runs(self):
        run = self.analysis
        verdicts = load(
            "co_review_verdicts_registry_under_test",
            ROOT / "scripts" / "co_review_verdicts.py",
        )
        for version, proto in self.protos.items():
            with self.subTest(version):
                said = proto["analysis"]
                self.assertEqual(said["bootstrap_resamples"], run.BOOTSTRAP_DRAWS)
                self.assertEqual(said["bootstrap_seed"], run.BOOTSTRAP_SEED)
                for floor in (
                    said["primary"]["stratum_min_pairs"],
                    said["secondary"]["cell_min_pairs"],
                ):
                    self.assertEqual(floor, run.STRATUM_MIN_PAIRS)
                note = said["off_target_note"]
                self.assertEqual(
                    {
                        reviewer: (model["model_family"], model.get("effort"))
                        for reviewer, model in note["compared_with"].items()
                    },
                    run.TARGET_SIZED_ON,
                )
                self.assertEqual(
                    Fraction(str(note["given_when_share_above"])), run.OFF_TARGET_ABOVE
                )
                look = proto["stopping"]["safety_look"]
                self.assertEqual(look["first_enrolled_pairs"], run.SAFETY_LOOK_PAIRS)
                self.assertEqual(
                    Fraction(look["pause_if_treatment_exceeds_control_by_pp"], 100),
                    run.SAFETY_PAUSE_EXCESS,
                )
                self.assertEqual(
                    [Fraction(str(v)) for v in proto["thresholds"].values()],
                    [
                        run.PRIMARY_UPPER_BELOW,
                        run.YIELD_LOWER_ABOVE,
                        run.FAILURE_INCREASE_MAX * 100,
                    ],
                )
                self.assertEqual(
                    proto["grade_mapping"]["labels"], list(verdicts.VERDICTS)
                )

    def test_every_reported_field_is_a_secondary_analysis(self):
        for version, proto in self.protos.items():
            with self.subTest(version):
                kinds = proto["amendment_rule"]["fields"].values()
                reported = {k.split(":", 1)[1] for k in kinds if ":" in k}
                self.assertLessEqual(
                    reported, set(proto["analysis"]["secondary"]["cells"])
                )


class CandidatesCase(RegistryCase):
    """`candidates` with astra registered too. `eligible` runs for real, in
    process; `gate` is a fixture that reports open."""

    def setUp(self):
        super().setUp()
        astra = json.loads(SHIPPED_ASTRA.read_text())
        astra["reservation_store"]["remote"] = None
        write_json(self.protocols / "repo-access-astra-v1.json", astra)
        write_json(self.t / "consent.json", {"owner/name": ["codex"]})
        self.calls = []
        real_env = trial.make_env

        def make_env():
            import dataclasses

            return dataclasses.replace(real_env(), run=self.run_child)

        resolved = {"model_id": "gpt-6.1-terra", "model_family": "f", "effort": "e"}
        for patch in (
            mock.patch.object(trial, "make_env", make_env),
            mock.patch.object(
                trial.driver._DISPATCH, "resolve_reviewer", return_value=resolved
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def cohort(self, version, status):
        root = self.t if version == DEFAULT else self.t / version
        write_json(root / "cohorts.json", {"codex": {"status": status, "enrolled": 0}})

    def run_child(self, argv, timeout):
        self.calls.append(argv[2:])
        if argv[2] == "detect":
            return trial.driver.Proc(0, "", "")
        if argv[2] == "gate":
            return trial.driver.Proc(0, '{"gate": "open", "missing": []}\n', "")
        assert argv[2] == "eligible", argv
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = trial.main(argv[2:])
        return trial.driver.Proc(code, out.getvalue(), "")

    def candidates(self, reconciler, *extra):
        return self.run_json(
            "candidates",
            "--mode",
            "pr",
            "--repo",
            "owner/name",
            "--review-mode",
            "unattended",
            "--reconciler-model",
            reconciler,
            "--reconciler-available",
            "yes",
            "--reviewer",
            "codex",
            *extra,
        )


class CandidatesVersionTests(CandidatesCase):
    """`candidates` picks the cohort from the planned reconciler."""

    def test_astra_reconciler_enrolls_under_astra(self):
        # The default's cohort is closed, so only astra's own root can pass.
        self.cohort(DEFAULT, "closed")
        self.cohort(ASTRA, "open")
        code, out = self.candidates(ASTRA_RECONCILER)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["trial_version"], ASTRA)
        codex = out["candidates"][0]
        self.assertTrue(codex["candidate"])
        self.assertEqual(codex["eligible"]["reasons"], [])
        self.assertEqual([c[0] for c in self.calls], ["detect", "eligible", "gate"])
        for argv in self.calls[1:]:
            self.assertEqual(argv[-2:], ["--trial-version", ASTRA])

    def test_opus_reconciler_stays_on_the_default(self):
        self.cohort(DEFAULT, "open")
        self.cohort(ASTRA, "closed")
        code, out = self.candidates("claude-opus-5-5")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["trial_version"], DEFAULT)
        self.assertTrue(out["candidates"][0]["candidate"])
        for argv in self.calls:
            self.assertNotIn("--trial-version", argv)

    def test_a_vendor_cohort_takes_a_newer_model(self):
        data = json.loads(self.other_path.read_text())
        data["eligibility"]["reconciler_vendor"] = "^claude-"
        write_json(self.other_path, data)
        self.cohort(DEFAULT, "closed")
        self.cohort(OTHER, "open")
        code, out = self.candidates("claude-opus-5-6")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["trial_version"], OTHER)
        self.assertEqual(out["candidates"][0]["eligible"]["reasons"], [])

    def test_an_unclaimed_reconciler_is_a_mismatch(self):
        self.cohort(DEFAULT, "open")
        self.cohort(ASTRA, "open")
        code, out = self.candidates("no-such-model")
        self.assertEqual(code, 1, out)
        self.assertEqual(out["trial_version"], DEFAULT)
        codex = out["candidates"][0]
        self.assertFalse(codex["candidate"])
        self.assertEqual(codex["eligible"]["reasons"], ["reconciler-vendor-mismatch"])
        self.assertEqual([c[0] for c in self.calls], ["detect", "eligible"])


class RehearsalTests(CandidatesCase):
    """A protocol marked `"rehearsal": true` acts only when a command names it.
    The fixture is `other` under its own version, so the two share a
    reconciler."""

    def setUp(self):
        super().setUp()
        # `detect` stops here: no CLI is asked for its version, no run starts.
        patch = mock.patch.object(trial, "reverifiable_version", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def register(self, marker=True):
        data = json.loads(self.other_path.read_text())
        data["trial_version"] = REHEARSAL
        data["rehearsal"] = marker
        path = self.protocols / f"{REHEARSAL}.json"
        write_json(path, data)
        return path

    def test_registering_it_changes_nothing_without_the_flag(self):
        self.cohort(OTHER, "open")
        commands = {
            "candidates": lambda: self.candidates(OTHER_RECONCILER),
            "detect": lambda: self.run_main("detect"),
            "store-check": lambda: self.run_main("store-check"),
        }
        before = {name: run() for name, run in commands.items()}
        self.assertEqual(before["candidates"][1]["trial_version"], OTHER)
        self.register()
        self.assertIn(REHEARSAL, trial.registry())
        for name, run in commands.items():
            with self.subTest(name):
                self.assertEqual(run(), before[name])

    def test_candidates_acts_for_the_named_rehearsal(self):
        self.register()
        self.cohort(OTHER, "closed")
        self.cohort(REHEARSAL, "open")
        code, out = self.candidates(OTHER_RECONCILER, "--trial-version", REHEARSAL)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["trial_version"], REHEARSAL)
        self.assertTrue(out["candidates"][0]["candidate"])
        self.assertEqual([c[0] for c in self.calls], ["detect", "eligible", "gate"])
        for argv in self.calls[1:]:
            self.assertEqual(argv[-2:], ["--trial-version", REHEARSAL])

    def test_a_later_hook_finds_its_run(self):
        self.register()
        (self.t / REHEARSAL / "runs" / "r1").mkdir(parents=True)
        trial.activate_run("r1")
        self.assertEqual(trial.state_root(), self.t / REHEARSAL)

    def test_a_named_version_never_falls_through_to_another(self):
        # The default accepts this reconciler and is open; neither named
        # version does, a rehearsal or a live cohort.
        self.register()
        for version in (DEFAULT, OTHER, REHEARSAL):
            self.cohort(version, "open")
        for version in (OTHER, REHEARSAL):
            with self.subTest(version):
                code, out = self.candidates(
                    "claude-opus-5-5", "--trial-version", version
                )
                self.assertEqual(code, 1, out)
                self.assertEqual(out["trial_version"], version)
                self.assertEqual(
                    out["candidates"][0]["eligible"]["reasons"],
                    ["reconciler-vendor-mismatch"],
                )

    def test_candidates_refuses_an_unregistered_version(self):
        code, out = self.candidates(OTHER_RECONCILER, "--trial-version", REHEARSAL)
        self.assertEqual(code, 2)
        self.assertIn("not registered", out["error"])

    def test_store_check_and_detect_reach_it_by_name(self):
        self.register()
        code, lines = self.run_main("store-check", "--trial-version", REHEARSAL)
        self.assertEqual((code, len(lines)), (0, 1), lines)
        self.assertIn(f"({REHEARSAL})", lines[0])
        code, lines = self.run_main("detect", "--trial-version", REHEARSAL)
        self.assertEqual(code, 0)
        self.assertEqual(
            [(d["trial_version"], d["reviewer"]) for d in map(json.loads, lines)],
            [(REHEARSAL, "codex"), (REHEARSAL, "agy")],
        )

    def test_a_marker_that_is_not_a_boolean_is_an_error(self):
        for bad in ("yes", 1, None):
            with self.subTest(bad):
                path = self.register(bad)
                with self.assertRaisesRegex(trial.TrialError, f"{path}: rehearsal"):
                    trial.registry()

    def test_the_default_cannot_be_a_rehearsal(self):
        data = json.loads(self.default_path.read_text())
        data["rehearsal"] = True
        write_json(self.default_path, data)
        named = ("--trial-version", DEFAULT)
        for run in (
            lambda: self.candidates("claude-opus-5-5"),
            lambda: self.candidates("claude-opus-5-5", *named),
            lambda: self.run_json("detect"),
            lambda: self.run_json("detect", *named),
            lambda: self.run_json("check-key"),
        ):
            code, out = run()
            self.assertEqual(code, 2, out)
            self.assertIn(f"{self.default_path}: the default cannot", out["error"])
        # store-check never exits 2: its line names the file.
        for argv in ((), named):
            code, lines = self.run_main("store-check", *argv)
            self.assertEqual((code, len(lines)), (1, 1), lines)
            self.assertIn(f"{self.default_path}: the default cannot", lines[0])


class DriverVersionTests(RegistryCase):
    def test_children_inherit_the_active_version(self):
        trial.activate(OTHER)
        env = trial.driver_env()
        self.assertEqual(env.state_root, self.t / OTHER)
        self.assertEqual(env.proto["trial_version"], OTHER)
        self.assertEqual(
            env.trial_argv("reserve", "--reviewer", "codex")[-2:],
            ["--trial-version", OTHER],
        )
        trial.activate(None)
        self.assertEqual(trial.driver_env().trial_argv("gate", "codex")[-1], "codex")

    def test_start_and_its_children_take_the_flag(self):
        for argv in (
            ("eligible", "codex", "--repo", "o/n", "--mode", "interactive")
            + ("--reconciler-model", "m"),
            ("gate", "codex"),
            (
                "reserve",
                "--reviewer",
                "codex",
                "--run-id",
                "r",
                "--capture-digest",
                "d",
                "--model-id",
                "m",
                "--model-family",
                "f",
                "--effort",
                "e",
            ),
            (
                "launch",
                "--pair",
                "p",
                "--capture",
                "c",
                "--input",
                "i",
                "--run-dir",
                "d",
            ),
            ("grade", "--run-dir", "d"),
            ("start", "--run-id", "r", "--mode", "pr", "--reviewer-diff", "o")
            + ("--config", "c", "--root", ".", "--reconciler-model", "m"),
        ):
            code, out = self.run_json(*argv, "--trial-version", "repo-access-v9")
            self.assertEqual(code, 2, argv)
            self.assertIn("not registered", out["error"], argv)


class VersionStateTests(RegistryCase):
    def test_keygen_and_check_key_use_the_version_root(self):
        code, out = self.run_json("keygen", "--trial-version", OTHER)
        self.assertEqual(code, 0)
        self.assertEqual(out["path"], str(self.t / OTHER / "hmac.key"))
        self.assertFalse((self.t / "hmac.key").exists())
        # The other protocol has no commitment; the default's key is absent.
        code, out = self.run_json("check-key", "--trial-version", OTHER)
        self.assertEqual(out["key"], "no-commitment")
        code, out = self.run_json("check-key")
        self.assertEqual((code, out["key"]), (1, "absent"))
        self.assertEqual(out["path"], str(self.t / "hmac.key"))

    def test_a_later_call_without_the_flag_is_back_at_t(self):
        self.run_json("keygen", "--trial-version", OTHER)
        code, out = self.run_json("keygen")
        self.assertEqual(code, 0)
        self.assertEqual(out["path"], str(self.t / "hmac.key"))

    def test_permissions_records_are_kept_apart(self):
        default_record = {"trial_version": DEFAULT, "reviewer": "codex", "passed": True}
        write_json(self.t / "permissions" / "codex.json", default_record)
        before = (self.t / "permissions" / "codex.json").read_bytes()

        class Drift:
            @staticmethod
            def load_allow_rules(paths):
                return [], None

            @staticmethod
            def default_settings_paths():
                return []

            @staticmethod
            def analyze_trial(root, rules):
                return {"skill_grant": True, "settings_rule": "missing"}

        with mock.patch.object(trial, "load_drift", lambda: Drift):
            code, out = self.run_json(
                "permissions-check", "codex", "--trial-version", OTHER
            )
        self.assertEqual((code, out["passed"]), (0, True))
        record = json.loads((self.t / OTHER / "permissions" / "codex.json").read_text())
        self.assertEqual(record["trial_version"], OTHER)
        self.assertEqual((self.t / "permissions" / "codex.json").read_bytes(), before)

    def test_verification_goes_to_the_version_root(self):
        verify.use_trial_version(OTHER)
        self.assertEqual(verify.PROTOCOL, self.other_path)
        self.assertEqual(verify.verification_dir(), self.t / OTHER / "verification")
        verify.use_trial_version(None)
        self.assertEqual(verify.verification_dir(), self.t / "verification")

    def test_verify_refuses_an_unknown_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = verify.main(
                ["--reviewer", "codex", "--trial-version", "repo-access-v9"]
            )
        self.assertEqual(code, 2)
        self.assertIn("not registered", json.loads(out.getvalue())["error"])

    def test_flush_locks_the_version_outbox(self):
        code, out = self.run_json("flush", "--trial-version", OTHER)
        # Remote unset: an error, but the lock it took is the version's own.
        self.assertEqual((code, out["outcome"]), (2, "error"))
        self.assertTrue((self.t / OTHER / "outbox.lock").exists())
        self.assertFalse((self.t / "outbox.lock").exists())

    def test_consent_stays_shared(self):
        write_json(self.t / "consent.json", {"owner/name": ["codex"]})
        trial.activate(OTHER)
        self.assertEqual(trial.load_consent(), {"owner/name": ["codex"]})


class StoreCheckTests(RegistryCase):
    def test_reports_every_registered_version(self):
        code, lines = self.run_main("store-check")
        self.assertEqual(code, 0)
        self.assertEqual(
            lines,
            [
                "PASS  co-review trial store — off (reservation_store.remote unset)",
                f"PASS  co-review trial store ({OTHER}) — off"
                " (reservation_store.remote unset)",
            ],
        )

    def test_one_warn_fails_the_check(self):
        queued = self.t / OTHER / "outbox" / "00000000000000000001-1-abcd.json"
        write_json(queued, {})
        code, lines = self.run_main("store-check")
        self.assertEqual(code, 1)
        self.assertTrue(lines[0].startswith("PASS"))
        self.assertTrue(lines[1].startswith(f"WARN  co-review trial store ({OTHER})"))

    def test_one_version(self):
        code, lines = self.run_main("store-check", "--trial-version", OTHER)
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertIn(f"({OTHER})", lines[0])

    def test_unknown_version_is_a_warn(self):
        code, lines = self.run_main("store-check", "--trial-version", "repo-access-v9")
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("WARN  co-review trial store — "))


class RunLookupTests(RegistryCase):
    def seen_by_driver(self, *argv):
        seen = {}

        def fake_run_driver(fn, *args):
            seen["root"] = trial.state_root()
            seen["version"] = trial.active_protocol()["trial_version"]
            trial.emit({})
            return 0

        with mock.patch.object(trial, "run_driver", fake_run_driver):
            self.run_json(*argv)
        return seen

    def test_hooks_find_the_run_in_its_version_root(self):
        (self.t / OTHER / "runs" / "r1").mkdir(parents=True)
        for argv in (
            ("wait-diff", "--run-id", "r1", "--reviewer", "codex"),
            (
                "submit",
                "--run-id",
                "r1",
                "--sources",
                "s",
                "--findings",
                "f",
                "--reconciler-unknown",
            ),  # fmt: skip
            ("appendix", "--run-id", "r1"),
        ):
            self.assertEqual(
                self.seen_by_driver(*argv),
                {"root": self.t / OTHER, "version": OTHER},
                argv,
            )

    def test_a_default_run_and_an_unknown_run_stay_at_t(self):
        (self.t / "runs" / "r1").mkdir(parents=True)
        for run_id in ("r1", "nowhere"):
            self.assertEqual(
                self.seen_by_driver("appendix", "--run-id", run_id),
                {"root": self.t, "version": DEFAULT},
            )

    def test_a_run_under_two_roots_is_exit_2(self):
        (self.t / "runs" / "r1").mkdir(parents=True)
        (self.t / OTHER / "runs" / "r1").mkdir(parents=True)
        code, out = self.run_json("appendix", "--run-id", "r1")
        self.assertEqual(code, 2)
        self.assertIn("exists under", out["error"])


if __name__ == "__main__":
    unittest.main()
