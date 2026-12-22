#!/usr/bin/env python3
"""Tests for co-review-trial.py's protocol loader: a single file, and a
<stem>.core.json merged with its <stem>.ops.json (#2130), and for the
amendment log beside them: `amend`, the gate and `audit` (#2131).

The split fixture is test_co_review_trial.py's frozen, all-present protocol
cut in two, in a temp dir. The gate cases reuse that file's TrialCase, so
HOME and the plugin root are fixtures. No network.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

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


class SplitTrialCase(base.TrialCase):
    """TrialCase's open fixture, saved as a core and an operations file that
    each pin some of its files. setUp() leaves the amendment log unwritten."""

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
        core["operations"] = {
            "initial_ops_sha256": hashlib.sha256(json.dumps(ops).encode()).hexdigest()
        }
        core["amendment_rule"] = {
            "fields": {
                "models": "reported_by:grader_model",
                "reservation_store.remote": "recorded",
                "pinned_files": "recorded",
            }
        }
        self.protocol_path = self.tmp / "split.core.json"
        self.ops_path = self.tmp / "split.ops.json"
        self.log_path = self.tmp / "split.amendments.jsonl"
        base.write(self.protocol_path, core)
        base.write(self.ops_path, ops)

    def edit(self, path, change):
        """`change` applied to the JSON object at `path`."""
        data = json.loads(path.read_text())
        change(data)
        base.write(path, data)

    def edit_grader(self, model="another-grader"):
        self.edit(self.ops_path, lambda ops: ops["models"].update(grader=model))

    def cli(self, *argv):
        with mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path):
            return self.run_main(*argv)

    def amend(self, reason):
        code, out = self.cli("amend", "--reason", reason)
        self.assertEqual(code, 0, out)
        return out

    def refuses(self, pattern, reason="x"):
        """`amend` refuses, and leaves the log as it was."""
        before = self.log_path.read_bytes() if self.log_path.exists() else None
        code, out = self.cli("amend", "--reason", reason)
        self.assertEqual(code, 2, out)
        self.assertRegex(out["error"], pattern)
        after = self.log_path.read_bytes() if self.log_path.exists() else None
        self.assertEqual(after, before)

    def entries(self):
        return [json.loads(line) for line in self.log_path.read_text().splitlines()]

    def write_log(self, entries):
        base.write(self.log_path, "".join(json.dumps(e) + "\n" for e in entries))

    def audit(self, pairs=None):
        """`audit` over `pairs` of codex, in a stubbed store."""

        def stub(proto):
            return {"codex": pairs or [], "agy": []}

        with mock.patch.object(trial, "store_pairs", stub):
            return self.cli("audit")


class SplitGateTests(SplitTrialCase):
    def setUp(self):
        super().setUp()
        self.amend("freeze")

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
        self.edit(self.ops_path, lambda ops: ops.pop("pinned_files"))
        self.amend("drop the pins")  # so only the empty pin set closes the gate
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["frozen"]))
        self.assertEqual(self.audit()[1]["amendment_log"], [])

    def test_closed_on_an_ops_edit_until_amend_logs_it(self):
        self.edit_grader()
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["frozen"]))
        entry = self.amend("the grader was retired")
        self.assertEqual(entry["changed"], [["models", "grader"]])
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (0, []))

    def test_closed_on_a_broken_log(self):
        self.edit_grader()
        self.amend("x")
        self.edit_grader("a-third-grader")
        self.amend("y")
        good = self.entries()

        def break_entry(index, **fields):
            entries = copy.deepcopy(good)
            entries[index].update(fields)
            self.write_log(entries)

        def drop_the_initial_hash():
            self.edit(self.protocol_path, lambda core: core.pop("operations"))

        cases = (
            (
                "previous_ops_sha256 is not",
                lambda: break_entry(1, previous_ops_sha256="0" * 64),
            ),
            ("changed is not", lambda: break_entry(1, changed=[])),
            ("changed is not", lambda: break_entry(0, changed=[["models"]])),
            ("seq is 3", lambda: break_entry(2, seq=3)),
            ("entry 0: reason is 'x'", lambda: break_entry(0, reason="x")),
            ("line 2 is not", lambda: break_entry(1, date="yesterday")),
            ("the last entry's ops is not", lambda: break_entry(2, ops=good[1]["ops"])),
            ("not the last entry's", lambda: self.write_log(good[:2])),
            ("line 1 is not", lambda: self.write_log([])),
            ("line 4 is not", lambda: self.write_log(good + ["torn"])),
            ("not found", self.log_path.unlink),
            ("has no operations.initial_ops_sha256", drop_the_initial_hash),
        )
        for pattern, damage in cases:
            with self.subTest(pattern):
                self.write_log(good)
                self.assertEqual(self.gate()[1]["missing"], [])
                damage()
                code, out = self.gate()
                self.assertEqual((code, out["missing"]), (1, ["frozen"]))
                code, out = self.audit()
                self.assertEqual((code, out["clean"]), (1, False))
                self.assertRegex("\n".join(out["amendment_log"]), pattern)

    def test_closed_when_entry_0_is_not_the_frozen_file(self):
        self.edit(
            self.protocol_path,
            lambda core: core["operations"].update(initial_ops_sha256="0" * 64),
        )
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["frozen"]))
        self.assertEqual(
            self.audit()[1]["amendment_log"],
            ["entry 0 is not the core's operations.initial_ops_sha256"],
        )

    def test_closed_when_the_caller_names_no_files(self):
        proto = trial.load_protocol(self.protocol_path)
        self.assertEqual(trial.gate_missing("codex", proto, self.plugin), ["frozen"])


class AmendTests(SplitTrialCase):
    def test_freeze_writes_entry_0(self):
        printed = self.amend("freeze")
        date = printed.pop("date")
        self.assertRegex(date, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        data = self.ops_path.read_bytes()
        self.assertEqual(
            printed,
            {
                "seq": 0,
                "reason": "freeze",
                "ops": json.loads(data),
                "ops_sha256": hashlib.sha256(data).hexdigest(),
                "previous_ops_sha256": None,
                "changed": [],
            },
        )
        self.assertEqual(self.entries(), [dict(printed, date=date)])

    def test_an_entry_is_appended_after_the_earlier_bytes(self):
        self.amend("freeze")
        before = self.log_path.read_bytes()
        self.edit_grader()
        entry = self.amend("x")
        self.assertTrue(self.log_path.read_bytes().startswith(before))
        first, second = self.entries()
        self.assertEqual(second, entry)
        self.assertEqual(second["seq"], 1)
        self.assertEqual(second["previous_ops_sha256"], first["ops_sha256"])

    def test_a_pinned_path_is_one_key(self):
        self.amend("freeze")
        self.edit(
            self.ops_path,
            lambda ops: ops["pinned_files"].update({self.OPS_PIN: "0" * 64}),
        )
        self.assertEqual(
            self.amend("x")["changed"],
            [["pinned_files", "scripts/coreview-dispatch.py"]],
        )

    def test_refusals_with_no_log(self):
        self.refuses("not found; start it with --reason freeze")
        self.edit_grader()
        self.refuses("not the core's operations.initial_ops_sha256", "freeze")

    def test_refusals_with_a_log(self):
        self.amend("freeze")
        self.refuses("unchanged since the log's last entry")
        self.edit_grader()
        self.refuses("--reason is empty", " ")
        self.refuses("already frozen", "freeze")
        self.edit(self.ops_path, lambda ops: ops.update(thresholds={"max": 1}))
        self.refuses("thresholds.max is not in the core's amendment_rule.fields")

    def test_a_broken_log_is_not_appended_to(self):
        self.amend("freeze")
        self.write_log([dict(self.entries()[0], seq=1)])
        self.edit_grader()
        self.refuses("broken: entry 0: seq is 1")

    def test_a_single_file_protocol_is_refused(self):
        with mock.patch.object(trial, "DEFAULT_PROTOCOL", base.SHIPPED):
            code, out = self.run_main("amend", "--reason", "x")
        self.assertEqual(code, 2)
        self.assertIn("repo-access-v2 is a single file", out["error"])


class ChangedLeavesTests(unittest.TestCase):
    def test_a_value_of_another_type_is_a_change(self):
        # Python calls these equal; the operations file does not.
        changed = trial.accounting.changed_leaves
        self.assertEqual(changed({"a": 1}, {"a": True}), [("a",)])
        self.assertEqual(changed({"a": [1]}, {"a": [1.0]}), [("a",)])
        self.assertEqual(changed({"a": {"y": 1, "x": 2}}, {"a": {"x": 2, "y": 1}}), [])

    def test_an_emptied_object_is_a_leaf(self):
        self.assertEqual(
            trial.accounting.changed_leaves({"a": {"b.c": 1}}, {"a": {}}),
            [("a",), ("a", "b.c")],
        )


class SplitAuditTests(SplitTrialCase):
    LOOK = 1_796_601_600  # 2026-12-07T00:00:00Z

    def test_a_past_entry_outside_the_rule_is_unanticipated(self):
        """The merge refuses such a file while it is live, so the log is
        written by hand: entry 1 adds the leaf and entry 2 takes it out."""
        self.amend("freeze")
        first = self.entries()[0]

        def after(entry, ops, changed):
            return dict(
                entry,
                seq=entry["seq"] + 1,
                reason="by hand",
                ops=ops,
                ops_sha256=hashlib.sha256(json.dumps(ops).encode()).hexdigest(),
                previous_ops_sha256=entry["ops_sha256"],
                changed=changed,
            )

        leaf = ["thresholds", "max"]
        second = after(first, dict(first["ops"], thresholds={"max": 1}), [leaf])
        third = after(second, first["ops"], [leaf])
        self.write_log([first, second, third])
        code, out = self.audit()
        self.assertEqual((code, out["clean"], out["amendment_log"]), (1, False, []))
        self.assertEqual(
            [(e["seq"], e["reason"], e["uncovered"]) for e in out["unanticipated"]],
            [(1, "by hand", [leaf]), (2, "by hand", [leaf])],
        )
        self.assertEqual([e["seq"] for e in out["amendments"]], [0, 1, 2])

    def test_a_trial_version_change_is_not_unanticipated(self):
        self.amend("freeze")
        entries = self.entries()
        old = dict(entries[0]["ops"], trial_version="an-earlier-name")
        proto = trial.load_protocol(self.protocol_path)
        out = trial.accounting.amendment_checks(
            proto, [dict(entries[0], ops=old), dict(entries[0], seq=1)], {}, ()
        )
        self.assertEqual(out["amendments"][1]["changed"], [["trial_version"]])
        self.assertEqual(out["unanticipated"], [])

    def pairs(self, count):
        """`count` pairs, all ended; the last child ends at LOOK."""
        return [
            {
                "pair_key": {"run_id": f"r{i}"},
                "children": {
                    arm: {
                        "disposition": "ran",
                        "data": {"ended_at": self.LOOK - i - (arm == "repo")},
                    }
                    for arm in ("diff", "repo")
                },
            }
            for i in range(count)
        ]

    def flagged(self, pairs, offset):
        """`after_safety_look` with one amendment, made LOOK + offset."""
        self.log_path.unlink(missing_ok=True)
        self.save_protocol()
        with mock.patch.object(trial, "now_s", return_value=self.LOOK - 999):
            self.amend("freeze")
        self.edit_grader()
        with mock.patch.object(trial, "now_s", return_value=self.LOOK + offset):
            self.amend_date = self.amend("x")["date"]
        _, out = self.audit(pairs)
        self.assertEqual(out["amendment_log"], [])
        return out["after_safety_look"]

    def test_an_entry_after_the_safety_look_is_listed(self):
        flagged = self.flagged(self.pairs(50), 60)
        self.assertEqual(
            flagged,
            [
                {
                    "seq": 1,
                    "date": self.amend_date,
                    "reason": "x",
                    "reviewers": ["codex"],
                }
            ],
        )
        self.assertEqual(self.amend_date, "2026-12-07T00:01:00Z")

    def test_a_listing_does_not_fail_the_audit(self):
        self.assertTrue(self.flagged(self.pairs(50), 60))
        code, out = self.audit(self.pairs(50))
        self.assertEqual((code, out["clean"]), (0, True), out)

    def test_an_entry_before_the_safety_look_is_not_listed(self):
        self.assertEqual(self.flagged(self.pairs(50), -60), [])

    def test_a_pair_past_the_first_50_does_not_move_the_look(self):
        late = self.pairs(51)
        late[50]["children"]["diff"]["data"]["ended_at"] = self.LOOK + 9999
        self.assertEqual(len(self.flagged(late, 60)), 1)

    def test_no_safety_look_no_listing(self):
        running, never_ran = self.pairs(50), self.pairs(50)
        running[9]["children"]["repo"]["disposition"] = "launched"
        for pair in never_ran:
            self.abandon(pair)
        for name, pairs in (
            ("49 pairs", self.pairs(49)),
            ("a child not terminal", running),
            ("no child with an ended_at", never_ran),
        ):
            with self.subTest(name):
                self.assertEqual(self.flagged(pairs, 60), [])

    def abandon(self, pair):
        """`pair` as abandon_pair() leaves it: terminal, with no `ended_at`."""
        for arm in pair["children"]:
            pair["children"][arm] = {
                "disposition": "abandoned",
                "data": {"aborted_stage": "launch", "usage": "zero"},
            }

    def test_a_pair_abandoned_before_launch_is_passed_over(self):
        pairs = self.pairs(50)
        self.abandon(pairs[9])
        self.assertEqual(len(self.flagged(pairs, 60)), 1)
        self.assertEqual(self.flagged(pairs, -60), [])

    def test_a_single_file_protocol_has_no_log(self):
        self.protocol_path = base.SHIPPED
        code, out = self.audit()
        self.assertEqual((code, out["amendments"]), (0, None))
        for key in ("unanticipated", "after_safety_look", "amendment_log"):
            self.assertNotIn(key, out)


if __name__ == "__main__":
    unittest.main()
