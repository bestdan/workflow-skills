#!/usr/bin/env python3
"""Tests for co-review-trial.py's protocol loader: a single file, and a
<stem>.core.json merged with its <stem>.ops.json (#2130).

The split fixture is test_co_review_trial.py's frozen, all-present protocol
cut in two, in a temp dir. The gate cases reuse that file's TrialCase, so
HOME and the plugin root are fixtures. No network.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import test_co_review_trial as base  # noqa: E402

trial = base.trial
TRIAL_DIR = ROOT / "scripts" / "co-review-trial"

_spec = importlib.util.spec_from_file_location(
    "co_review_stats_protocol_under_test", ROOT / "scripts" / "co-review-stats.py"
)
assert _spec is not None and _spec.loader is not None
stats = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stats)

CORE: Dict[str, Any] = {
    "trial_version": "split-v1",
    "frozen": True,
    "reviewers": ["codex"],
    "models": {"matcher_prompt_sha256": "abc"},
    "reservation_store": {"branch": "main"},
    "model_requirements": [
        "same_model_and_effort_per_pair",
        "exact_models_recorded",
        "one_grader_per_pair",
        "isolation_verified_before_enrollment",
    ],
    "amendment_rule": {
        "fields": {
            "models.grader": "reported_by:grader_model",
            "reservation_store.remote": "recorded",
            "verifier": "recorded",
            "pinned_files": "recorded",
        }
    },
    "pinned_files": {"a.py": "1" * 64},
}
OPS: Dict[str, Any] = {
    "trial_version": "split-v1",
    "models": {"grader": "any-model"},
    "reservation_store": {"remote": "https://example.test/store.git"},
    "verifier": {"retry": {"seconds": 5}, "hosts": ["h1"]},
    "pinned_files": {"b.py": "2" * 64},
}


class SplitCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "x.core.json"
        self.core = copy.deepcopy(CORE)
        self.ops = copy.deepcopy(OPS)

    def load(self):
        self.path.write_text(json.dumps(self.core))
        self.path.with_name("x.ops.json").write_text(json.dumps(self.ops))
        return trial.load_protocol(self.path)

    def refuses(self, pattern):
        with self.assertRaisesRegex(trial.TrialError, pattern):
            self.load()


class LoadTests(SplitCase):
    def test_a_single_file_loads_as_its_own_json(self):
        for name in ("repo-access-v2.json", "repo-access-astra-v1.json"):
            path = TRIAL_DIR / name
            self.assertEqual(trial.load_protocol(path), json.loads(path.read_text()))
            self.assertEqual(
                trial.protocol_files(path), {"core": path, "ops": None, "log": None}
            )

    def test_a_split_protocol_loads_merged(self):
        expected = {
            **CORE,
            "models": {"matcher_prompt_sha256": "abc", "grader": "any-model"},
            "reservation_store": {
                "branch": "main",
                "remote": "https://example.test/store.git",
            },
            "verifier": {"retry": {"seconds": 5}, "hosts": ["h1"]},
            "pinned_files": {"a.py": "1" * 64, "b.py": "2" * 64},
            "pinned_files_core": {"a.py": "1" * 64},
            "pinned_files_ops": {"b.py": "2" * 64},
        }
        self.assertEqual(self.load(), expected)
        self.assertEqual(
            trial.protocol_files(self.path),
            {
                "core": self.path,
                "ops": self.path.with_name("x.ops.json"),
                "log": self.path.with_name("x.amendments.jsonl"),
            },
        )

    def test_the_trial_report_reads_the_same_merge(self):
        self.assertEqual(self.load(), stats.read_protocol(self.path))
        self.path.with_name("x.ops.json").unlink()
        with self.assertRaisesRegex(stats.TrialInputError, "x.ops.json"):
            stats.read_protocol(self.path)


class RefusalTests(SplitCase):
    def test_a_missing_operations_file(self):
        self.load()
        self.path.with_name("x.ops.json").unlink()
        with self.assertRaisesRegex(trial.TrialError, "x.ops.json: .*not found"):
            trial.load_protocol(self.path)

    def test_different_trial_versions(self):
        self.ops["trial_version"] = "split-v2"
        self.refuses("'split-v2' is not the core's 'split-v1'")

    def test_a_leaf_in_both_files(self):
        self.core["verifier"] = {"retry": {"seconds": 5}}
        self.refuses("verifier.retry.seconds is also set in the core")

    def test_a_leaf_in_one_file_over_an_object_in_the_other(self):
        self.core["verifier"] = {"retry": 5}
        self.refuses("verifier.retry is also set in the core")
        self.core["verifier"] = {"hosts": {"h1": 1}}
        self.refuses("verifier.hosts is also set in the core")
        # An empty object in the core is a leaf too.
        self.core["verifier"] = {}
        self.refuses("verifier is also set in the core")

    def test_an_operations_leaf_outside_the_amendable_fields(self):
        for leaf, extra in (
            ("thresholds.max", {"thresholds": {"max": 1}}),
            # A prefix matches whole keys, not text.
            ("verifier_x", {"verifier_x": 1}),
            ("models.grader_x", {"models": {"grader_x": "m"}}),
            # An empty object is a leaf, not nothing.
            ("thresholds", {"thresholds": {}}),
        ):
            with self.subTest(leaf):
                self.ops = {**copy.deepcopy(OPS), **extra}
                self.refuses(f"{leaf} is not in the core's amendment_rule.fields")

    def test_operations_pins_need_a_prefix_too(self):
        del self.core["amendment_rule"]["fields"]["pinned_files"]
        self.refuses("pinned_files.b.py is not in the core's")

    def test_overlapping_pin_sets(self):
        self.ops["pinned_files"]["a.py"] = "1" * 64
        self.refuses("pinned in the core too: a.py")

    def test_reviewer_models_in_either_file(self):
        self.core["amendment_rule"]["fields"]["models"] = "recorded"
        for name in ("core", "ops"):
            with self.subTest(name):
                self.core["models"].pop("reviewers", None)
                getattr(self, name)["models"]["reviewers"] = {"codex": "m"}
                self.refuses(f"x.{name}.json: models.reviewers")

    def test_an_operations_field_in_the_core(self):
        for section, key in (
            ("models", "grader"),
            ("models", "matcher"),
            ("reservation_store", "remote"),
        ):
            with self.subTest(key):
                self.core = copy.deepcopy(CORE)
                self.core[section][key] = None  # set, even to null
                self.refuses(f"{section}.{key} belongs in the operations file")

    def test_model_requirements_are_exactly_the_four(self):
        four = CORE["model_requirements"]
        bads: List[Any] = [None, four[:3], four + ["another"], four + four[:1], {}]
        for bad in bads:
            with self.subTest(bad):
                self.core["model_requirements"] = bad
                self.refuses("model_requirements must be exactly")
        self.core["model_requirements"] = four[::-1]
        self.load()

    def test_amendment_fields_shape(self):
        for bad, pattern in (
            (None, "must be an object"),
            (["models.grader"], "must be an object"),
            ({"models..grader": "recorded"}, "bad path"),
            ({"models.grader": "reported_by:"}, "must be"),
            ({"models.grader": True}, "must be"),
        ):
            with self.subTest(bad):
                self.core["amendment_rule"] = {"fields": bad}
                self.refuses(pattern)


class SplitGateTests(base.TrialCase):
    """The gate on TrialCase's open fixture, saved as a core and an
    operations file that each pin some of its files."""

    OPS_PIN = "scripts/coreview-dispatch.py"

    def save_protocol(self):
        core = copy.deepcopy(self.proto)
        del core["models"]["reviewers"]
        pins = core["pinned_files"]
        ops = {
            "trial_version": core["trial_version"],
            "models": {k: core["models"].pop(k) for k in ("grader", "matcher")},
            "reservation_store": {"remote": core["reservation_store"].pop("remote")},
            "pinned_files": {self.OPS_PIN: pins.pop(self.OPS_PIN)},
        }
        core["model_requirements"] = CORE["model_requirements"]
        core["amendment_rule"] = {
            "fields": {
                "models": "reported_by:grader_model",
                "reservation_store.remote": "recorded",
                "pinned_files": "recorded",
            }
        }
        self.protocol_path = self.tmp / "split.core.json"
        self.ops_path = self.tmp / "split.ops.json"
        base.write(self.protocol_path, core)
        base.write(self.ops_path, ops)

    def test_open_when_both_pin_sets_hold(self):
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (0, []))

    def test_closed_when_a_pinned_file_of_either_side_changes(self):
        for rel in (self.OPS_PIN, "scripts/co-review-trial.py"):
            with self.subTest(rel):
                path = self.plugin / rel
                body = path.read_bytes()
                path.write_bytes(body + b"\n")
                code, out = self.gate()
                self.assertEqual((code, out["missing"]), (1, ["frozen"]))
                path.write_bytes(body)

    def test_closed_when_one_side_pins_nothing(self):
        ops = json.loads(self.ops_path.read_text())
        del ops["pinned_files"]
        base.write(self.ops_path, ops)
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["frozen"]))


if __name__ == "__main__":
    unittest.main()
