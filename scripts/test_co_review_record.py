#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-record.py.

Runs the recorder's main() against the fixture inputs under
test/fixtures/co-review-record/ and a ledger in a temp directory. The expected
ledger there was written by the recorder as it stood before `context` and the
readiness fields existed, so the byte comparison is what proves a run that
sends neither still writes the rows it always did.
"""

import contextlib
import copy
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test" / "fixtures" / "co-review-record"


def load(name: str, script: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / script)
    assert spec is not None and spec.loader is not None, f"cannot load {script}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


record = load("co_review_record", "co-review-record.py")
stats = load("co_review_stats", "co-review-stats.py")


def fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


class RecorderCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ledger = self.tmp / "findings.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def run_recorder(self, run, mapping, findings=None, *, check=False):
        paths = {}
        inputs = (
            ("run", run),
            ("mapping", mapping),
            (
                "findings",
                findings if findings is not None else fixture("findings.json"),
            ),
        )
        for key, value in inputs:
            path = self.tmp / f"{key}.json"
            path.write_text(json.dumps(value))
            paths[key] = str(path)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = record.main(
                [
                    "--run",
                    paths["run"],
                    "--findings",
                    paths["findings"],
                    "--mapping",
                    paths["mapping"],
                    "--ledger",
                    str(self.ledger),
                    *(["--check"] if check else []),
                ]
            )
        return code, out.getvalue(), err.getvalue()

    def rows(self):
        return [json.loads(line) for line in self.ledger.read_text().splitlines()]


class OldShape(RecorderCase):
    def test_run_without_new_fields_matches_fixture_bytes(self):
        code, out, _ = self.run_recorder(fixture("run.json"), fixture("mapping.json"))
        self.assertEqual(code, 0)
        self.assertEqual(out, "RECORDED: 2 findings, 3 reviewers\n")
        expected = (FIXTURES / "expected-old-shape.jsonl").read_bytes()
        self.assertEqual(self.ledger.read_bytes(), expected)


class CheckMode(RecorderCase):
    def test_check_never_creates_or_changes_the_ledger(self):
        run = fixture("run.json")
        mapping = fixture("mapping.json")
        bad_findings = fixture("findings.json")
        bad_findings[0]["sources"] = ["A1"]
        self.ledger = self.tmp / "ledger" / "findings.jsonl"
        for findings, expected_code in ((None, 0), (bad_findings, 3)):
            with self.subTest(code=expected_code, existing=False):
                code, out, err = self.run_recorder(run, mapping, findings, check=True)
                self.assertEqual(code, expected_code)
                self.assertEqual(out, "")
                if expected_code:
                    self.assertIn("source 'A1' is not in the mapping", err)
                else:
                    self.assertEqual(err, "")
                self.assertFalse(self.ledger.parent.exists())

        # Even an already-recorded run still reports unmapped findings.
        self.run_recorder(run, mapping)
        original = self.ledger.read_bytes()
        for findings, expected_code in ((None, 0), (bad_findings, 3)):
            with self.subTest(code=expected_code, existing=True):
                code, _, _ = self.run_recorder(run, mapping, findings, check=True)
                self.assertEqual(code, expected_code)
                self.assertEqual(self.ledger.read_bytes(), original)


class NewFields(RecorderCase):
    def new_run(self):
        run = fixture("run.json")
        run["prereqs_ready_at"] = 1796558400
        run.update(invoked_at=1796558390, reconciled_at=1796558700.25)
        run["reviewers"][0].update(ready_at=1796558460.5, ready_disposition="ran")
        run["reviewers"][1].update(ready_at=1796558520, ready_disposition="timed-out")
        return run

    def new_mapping(self):
        mapping = fixture("mapping.json")
        mapping["Reviewer A"]["context"] = None
        mapping["Reviewer B"]["context"] = "diff"
        return mapping

    def test_context_and_readiness_are_written(self):
        code, _, _ = self.run_recorder(self.new_run(), self.new_mapping())
        self.assertEqual(code, 0)
        run, first, second = self.rows()
        self.assertEqual(run["prereqs_ready_at"], 1796558400)
        self.assertEqual(
            (run["invoked_at"], run["reconciled_at"]), (1796558390, 1796558700.25)
        )
        self.assertEqual(run["reviewers"][0]["ready_at"], 1796558460.5)
        self.assertEqual(run["reviewers"][1]["ready_disposition"], "timed-out")
        self.assertEqual(first["source_contexts"], {"claude": None, "codex": "diff"})
        self.assertEqual(second["source_contexts"], {"codex": "diff"})

    def test_context_only_on_rows_whose_sources_carry_it(self):
        mapping = fixture("mapping.json")
        mapping["Reviewer A"]["context"] = "diff"
        self.run_recorder(fixture("run.json"), mapping)
        _, first, second = self.rows()
        self.assertEqual(first["source_contexts"], {"claude": "diff"})
        self.assertNotIn("source_contexts", second)

    def test_reconciler_cannot_supply_source_contexts(self):
        findings = fixture("findings.json")
        findings[0]["source_contexts"] = {"Reviewer A": "repo"}
        self.run_recorder(fixture("run.json"), fixture("mapping.json"), findings)
        self.assertNotIn("source_contexts", self.rows()[1])


class Canonical(RecorderCase):
    BOT = "bot:copilot-pull-request-reviewer"

    def test_bot_aliases_are_written_canonical_and_cli_copilot_is_not(self):
        run = fixture("run.json")
        run["reviewers"] = [
            {"name": "bot:Copilot", "disposition": "ran"},
            {"name": "copilot-bot", "disposition": "ran"},
            {"name": "copilot", "disposition": "ran"},
            {"name": "bot:Copilot[bot]", "disposition": "ran"},
            {"name": "bot:Devin[bot]", "disposition": "ran"},
        ]
        mapping = {
            "A": {"name": "bot:Copilot", "kind": "agent"},
            "B": {"name": "copilot-bot", "kind": "agent"},
            "C": {"name": "copilot", "kind": "agent"},
            "D": {"name": "bot:Copilot[bot]", "kind": "agent"},
            "E": {"name": "bot:Devin[bot]", "kind": "agent"},
        }
        findings = [{"verdict": "high", "sources": ["A", "B", "C", "D", "E"]}]
        code, _, _ = self.run_recorder(run, mapping, findings)
        self.assertEqual(code, 0)
        written_run, finding = self.rows()
        self.assertEqual(
            [r["name"] for r in written_run["reviewers"]],
            [self.BOT, self.BOT, "copilot", self.BOT, "bot:devin"],
        )
        self.assertEqual(finding["sources"], [self.BOT, "copilot", "bot:devin"])

    def test_context_conflict_is_checked_on_canonical_names(self):
        mapping = {
            "A": {"name": "bot:Copilot", "kind": "agent", "context": "diff"},
            "B": {"name": "copilot-bot", "kind": "agent", "context": "repo"},
        }
        code, _, err = self.run_recorder(
            fixture("run.json"), mapping, [{"verdict": "high", "sources": ["A"]}]
        )
        self.assertEqual(code, 1)
        self.assertIn("conflicting contexts", err)


class Rejections(RecorderCase):
    def assert_rejected(self, run, mapping, needle):
        code, out, err = self.run_recorder(run, mapping)
        self.assertEqual(code, 1, err)
        self.assertEqual(out, "")
        self.assertIn(needle, err)
        self.assertFalse(self.ledger.exists(), "an invalid run must write nothing")

    def test_context_both_is_invalid(self):
        mapping = fixture("mapping.json")
        mapping["Reviewer B"]["context"] = "both"
        self.assert_rejected(fixture("run.json"), mapping, "context must be")

    def test_unhashable_context_is_invalid_not_a_crash(self):
        for bad in (["diff"], {"diff": 1}):
            with self.subTest(bad=bad):
                mapping = fixture("mapping.json")
                mapping["Reviewer B"]["context"] = bad
                self.assert_rejected(fixture("run.json"), mapping, "context must be")

    def test_non_string_name_with_context(self):
        mapping = fixture("mapping.json")
        mapping["Reviewer B"].update(name=["codex"], context="diff")
        self.assert_rejected(fixture("run.json"), mapping, "name must be a string")

    def test_conflicting_contexts_for_one_reviewer(self):
        mapping = fixture("mapping.json")
        mapping["Reviewer B"]["context"] = "diff"
        mapping["Reviewer D"] = {"name": "codex", "kind": "agent", "context": "repo"}
        self.assert_rejected(fixture("run.json"), mapping, "conflicting contexts")

    def test_bad_ready_at(self):
        for bad in (-1, "1796558400", True, float("inf")):
            with self.subTest(bad=bad):
                run = fixture("run.json")
                run["reviewers"][1]["ready_at"] = bad
                self.assert_rejected(run, fixture("mapping.json"), "ready_at")

    def test_bad_ready_disposition(self):
        run = fixture("run.json")
        run["reviewers"][1]["ready_disposition"] = "skipped"
        self.assert_rejected(run, fixture("mapping.json"), "ready_disposition")

    def test_unhashable_ready_disposition(self):
        run = fixture("run.json")
        run["reviewers"][1]["ready_disposition"] = ["ran"]
        self.assert_rejected(run, fixture("mapping.json"), "ready_disposition")

    def test_bad_prereqs_ready_at(self):
        run = fixture("run.json")
        run["prereqs_ready_at"] = "soon"
        self.assert_rejected(run, fixture("mapping.json"), "prereqs_ready_at")

    def test_bad_run_timing(self):
        for key in ("invoked_at", "reconciled_at"):
            for bad in (-1, "1796558400", True, float("nan")):
                with self.subTest(key=key, bad=bad):
                    run = fixture("run.json")
                    run[key] = bad
                    self.assert_rejected(run, fixture("mapping.json"), key)


class Models(RecorderCase):
    def test_coordinator_and_reconciler_models_are_written_apart(self):
        run = fixture("run.json")
        run.update(coordinator_model="gpt-6.3-astra", reconciler_model=None)
        code, _, err = self.run_recorder(run, fixture("mapping.json"))
        self.assertEqual(code, 0, err)
        row = self.rows()[0]
        self.assertEqual(
            (row["coordinator_model"], row["reconciler_model"]),
            ("gpt-6.3-astra", None),
        )

    def test_bad_model_values_are_refused(self):
        for key in ("coordinator_model", "reconciler_model"):
            for bad in ("", " ", 5, ["m"]):
                with self.subTest(key=key, bad=bad):
                    run = fixture("run.json")
                    run[key] = bad
                    code, _, err = self.run_recorder(run, fixture("mapping.json"))
                    self.assertEqual(code, 1)
                    self.assertIn(key, err)
                    self.assertFalse(self.ledger.exists())


class StatsOnMixedLedger(RecorderCase):
    SECOND_RUN = "2026-12-06T13-00-00Z-c3d4"

    def render(self, ledger: Path) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = stats.main(["--ledger", str(ledger)])
        self.assertEqual(code, 0)
        return out.getvalue()

    def two_runs(self, second_run, second_mapping) -> Path:
        self.ledger = self.tmp / f"{len(list(self.tmp.glob('*.jsonl')))}.jsonl"
        self.run_recorder(fixture("run.json"), fixture("mapping.json"))
        self.run_recorder(second_run, second_mapping)
        return self.ledger

    def test_new_fields_leave_the_table_unchanged(self):
        old = fixture("run.json")
        old["run_id"] = self.SECOND_RUN
        baseline = self.render(self.two_runs(old, fixture("mapping.json")))

        new = copy.deepcopy(old)
        new["prereqs_ready_at"] = 1796562000
        new["reviewers"][0].update(ready_at=1796562060, ready_disposition="ran")
        new["reviewers"][1].update(ready_at=1796562100, ready_disposition="ran")
        mapping = fixture("mapping.json")
        mapping["Reviewer A"]["context"] = "diff"
        mapping["Reviewer B"]["context"] = "diff"
        mixed = self.render(self.two_runs(new, mapping))

        self.assertIn("codex", baseline)
        self.assertEqual(mixed, baseline)

    def test_runs_without_coordinator_model_still_load(self):
        # The fixture run predates coordinator_model; a ledger mixing it with
        # a run that records both models reads as two runs, like before.
        old = fixture("run.json")
        old["run_id"] = self.SECOND_RUN
        self.assertNotIn("coordinator_model", old)
        baseline = self.render(self.two_runs(old, fixture("mapping.json")))

        new = copy.deepcopy(old)
        new.update(coordinator_model="gpt-6.3-astra", reconciler_model="gpt-6.3-astra")
        mixed = self.render(self.two_runs(new, fixture("mapping.json")))
        self.assertIn("codex", mixed)
        self.assertEqual(mixed, baseline)


if __name__ == "__main__":
    unittest.main()
