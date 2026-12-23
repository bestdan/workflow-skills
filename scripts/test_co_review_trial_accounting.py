#!/usr/bin/env python3
"""Hermetic tests for trial accounting (scripts/co-review-trial/accounting.py)
and the `audit`, `recover` and `purge` subcommands of co-review-trial.py,
plus the grading record and completion purge in co-review-trial/grade.py.

Built on test_co_review_trial_grade.py's GradeCase: a temp HOME, the fake
grader, and real co-review-snapshot.py captures and exports. The reservation
store is a local bare repo. Nothing here touches the network.
"""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_co_review_trial_grade as gt  # noqa: E402

trial = gt.trial
grade = gt.grade
accounting = trial.accounting
store = trial.store
stats = gt.load(
    "co_review_stats_for_accounting_tests", gt.ROOT / "scripts" / "co-review-stats.py"
)
ledger_sync = gt.load(
    "co_review_ledger_sync_for_accounting_tests",
    gt.ROOT / "scripts" / "co-review-ledger-sync.py",
)
SNAPSHOT = gt.ROOT / "scripts" / "co-review-snapshot.py"
DAY = 86400.0
# GradeCase.capture() writes this created_at.
CREATED = 1796601600.0  # 2026-12-07T00:00:00Z
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


class Case(gt.GradeCase):
    def setUp(self):
        super().setUp()
        # The capture store and the exports follow CO_REVIEW_TRIAL_HOME, so
        # the CLI's default store is the fixture's.
        env = dict(
            GIT_ENV, CO_REVIEW_TRIAL_HOME=str(self.tmp), CO_REVIEW_HOST="testhost"
        )
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)
        self.gradings = self.home / ".claude" / "co-review-trial" / "gradings"

    def cli(self, *argv, now=None):
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(out))
            if now is not None:
                stack.enter_context(mock.patch.object(trial, "now_s", return_value=now))
            code = trial.main(list(argv))
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        return code, json.loads(lines[0])

    def grade_once(self, mode="ok", capture=None, reconciler=None, **arms):
        data = self.write_input(**arms)
        if capture is not None:
            data["capture"] = capture
        if reconciler is not None:
            data["reconciler"] = reconciler
        (self.grade_dir / "grade.json").write_text(json.dumps(data))
        inp = trial.load_grade_input(self.grade_dir, self.proto)
        exporter = gt.launcher.SnapshotExporter(
            inp.capture, 1800, exports=self.exports, store=self.store,
            purpose="grader",
        )  # fmt: skip
        return grade.run_grading(
            inp,
            self.proto,
            exporter,
            gt.ROOT,
            builder=self.builder(mode),
            poll_s=0.02,
            kill_grace=0.5,
        )

    def clear_launches(self):
        """Drop the launch dirs, so another review can be graded."""
        for d in self.tmp.glob("launch-*"):
            for f in d.iterdir():
                f.unlink()
            d.rmdir()

    def manifest(self, gid):
        return json.loads((self.gradings / gid / "manifest.json").read_text())


class GradingRecord(Case):
    def test_the_record_is_written_and_a_complete_grading_purges_its_capture(self):
        result, code = self.grade_once()
        self.assertEqual(code, 0, result)
        gid = result["grading_id"]
        m = self.manifest(gid)
        self.assertEqual((m["seed"], m["capture"]), (result["seed"], capture_id()))
        self.assertEqual(
            sorted((r["packet"], r["target"]) for r in m["runs"]),
            [("base", None), ("swap", "agy"), ("swap", "codex")],
        )
        # Every label carried findings in every packet.
        for r in m["runs"]:
            self.assertEqual(r["labels_with_findings"], r["labels"])
        self.assertEqual(
            {e["reviewer"]: e["label"] for e in m["enrolled"]},
            {"codex": "Reviewer B", "agy": "Reviewer C"},
        )
        self.assertNotIn("print('b')", json.dumps(m))  # metadata only
        # Complete: the capture and packets are gone at once, the manifest stays.
        self.assertEqual(result["purge"], {"capture": "purged", "packets": "purged"})
        self.assertFalse((self.store / capture_id()).exists())
        self.assertFalse((self.gradings / gid / "packets").exists())
        self.assertTrue((self.gradings / gid / "manifest.json").exists())

    def test_an_incomplete_grading_keeps_its_capture_and_packets(self):
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        self.assertEqual(code, 1, result)
        self.assertNotIn("purge", result)
        gid = result["grading_id"]
        self.assertTrue((self.store / capture_id()).is_dir())
        packets = sorted((self.gradings / gid / "packets").iterdir())
        self.assertEqual(len(packets), 3)
        for p in packets:
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.gradings / gid).stat().st_mode & 0o777, 0o700)
        # Each packet holds the exact bytes a grader read.
        seen = {s["packet"].encode() for s in self.seen()}
        self.assertEqual({p.read_bytes() for p in packets}, seen)

    def test_a_graded_run_with_no_verdicts_still_leaves_a_row(self):
        result, code = self.grade_once(mode="empty")
        self.assertEqual(code, 0, result)
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        for r in rows:
            self.assertEqual(r["status"], "graded")
            self.assertIsNone(r["verdict"])
            self.assertNotIn("recovered", r)


def capture_id():
    return "f" * 16 + "-20261207T000000Z-abcdef"


class Audit(Case):
    def setUp(self):
        super().setUp()
        self.remote = str(self.tmp / "store.git")
        subprocess.run(
            ["git", "init", "-q", "--bare", self.remote], check=True,
            capture_output=True,
        )  # fmt: skip
        proto = json.loads(json.dumps(self.proto))
        proto["reservation_store"]["remote"] = self.remote
        self.protocol_path = self.tmp / "protocol.json"
        self.protocol_path.write_text(json.dumps(proto))
        patch = mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path)
        patch.start()
        self.addCleanup(patch.stop)
        self.gs = store.GitStore(self.home / ".claude" / "co-review-trial", self.remote)

    def pair(self, reviewer, diff="ran", repo="ran"):
        """Reserve this review's pair and move each child to its final
        disposition through `launched`."""
        pk = self.pair_key(reviewer)
        out = self.gs.reserve(pk, 10, "ab" * 32, 900, b"key")
        self.assertEqual(out["outcome"], "reserved", out)
        for child, final in (("diff", diff), ("repo", repo)):
            for step in dict.fromkeys(("launched", final)):
                out = self.gs.update_child(pk, child, step)
                self.assertEqual(out["outcome"], "updated", out)
        return pk

    def clean_store(self):
        self.pair("codex")
        self.pair("agy")

    def test_a_clean_store_and_complete_grades_exit_0(self):
        self.clean_store()
        result, code = self.grade_once()
        self.assertEqual(code, 0, result)
        code, out = self.cli("audit")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["clean"])
        self.assertEqual(
            (out["non_terminal"], out["runs"], out["ungraded"]), ([], [], [])
        )
        self.assertEqual(out["counts"]["codex"]["diff"]["ungraded"], 0)

    def test_a_row_another_model_graded_fails_the_audit(self):
        self.clean_store()
        result, code = self.grade_once(mode="models:other-model")
        self.assertEqual(code, 0, result)
        code, out = self.cli("audit")
        # One flag per run, not per verdict row.
        self.assertEqual(
            sorted((f["packet"], f["target"]) for f in out["grader_mismatch"]),
            [("base", None), ("swap", "agy"), ("swap", "codex")],
        )
        for f in out["grader_mismatch"]:
            self.assertEqual(f["grading_id"], result["grading_id"])
            self.assertEqual(f["planned"], self.proto["models"]["grader"])
            self.assertEqual(f["actual"], ["other-model"])
        self.assertEqual(out["grader_unrecorded"], [])
        self.assertEqual((code, out["clean"]), (1, False), out)

    def test_each_grading_is_held_to_the_grader_it_started_with(self):
        """Graded by A, then models.grader changes to B: both gradings are
        clean, and only the one with no recorded grader is held to B."""
        self.clean_store()
        self.proto["models"]["grader"] = "A"
        first, _ = self.grade_once(mode="models:A")
        self.clear_launches()
        self.proto["models"]["grader"] = "B"
        self.grade_once(mode="models:B")
        proto = json.loads(self.protocol_path.read_text())
        proto["models"]["grader"] = "B"
        self.protocol_path.write_text(json.dumps(proto))
        code, out = self.cli("audit")
        self.assertEqual((code, out["clean"]), (0, True), out)
        self.assertEqual(out["grader_mismatch"], [])

        # A manifest from before the field.
        gid = first["grading_id"]
        old = {k: v for k, v in self.manifest(gid).items() if k != "grader_model"}
        (self.gradings / gid / "manifest.json").write_text(json.dumps(old))
        code, out = self.cli("audit")
        self.assertEqual((code, out["clean"]), (1, False), out)
        self.assertEqual(
            {(f["grading_id"], f["planned"], *f["actual"])
             for f in out["grader_mismatch"]},
            {(gid, "B", "A")},
        )  # fmt: skip

    def test_only_a_run_without_the_planned_grader_is_flagged(self):
        pinned = self.proto["models"]["grader"]
        self.clean_store()
        self.grade_once(mode=f"models:{pinned}")
        _, out = self.cli("audit")
        self.assertEqual((out["grader_mismatch"], out["grader_unrecorded"]), ([], []))

        # An earlier row of the base run, superseded by the good ones above.
        early = next(r for r in self.rows() if r["packet"] == "base")
        ledger = self.ledger()
        rows = ledger.read_text()
        for models, flagged in (
            (["a-helper", pinned], []),
            (["a-helper"], [("base", ["a-helper"])]),
        ):
            with self.subTest(models=models):
                ledger.write_text(
                    json.dumps(dict(early, grader_models=models)) + "\n" + rows
                )
                code, out = self.cli("audit")
                self.assertEqual(
                    [(f["packet"], f["actual"]) for f in out["grader_mismatch"]],
                    flagged,
                )
                self.assertEqual(out["grader_unrecorded"], [])
                self.assertEqual(
                    (code, out["clean"]), (int(bool(flagged)), not flagged)
                )

    def test_a_graded_row_that_names_no_model_is_listed_as_unrecorded(self):
        self.clean_store()
        self.grade_once(mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        _, out = self.cli("audit")
        self.assertEqual(out["grader_mismatch"], [])
        # The crashed swap graded nothing, so there is no grade to doubt.
        self.assertEqual(
            sorted((f["packet"], f["target"]) for f in out["grader_unrecorded"]),
            [("base", None), ("swap", "agy")],
        )

    def test_an_invalid_run_another_model_graded_is_flagged_too(self):
        self.clean_store()
        self.grade_once(
            mode="models:other-model", codex=("1. src/a.py:1 prints b\n", "GARBAGE\n")
        )
        _, out = self.cli("audit")
        [flag] = [f for f in out["grader_mismatch"] if f["status"] == "invalid"]
        self.assertEqual((flag["packet"], flag["target"]), ("swap", "codex"))
        self.assertEqual(flag["actual"], ["other-model"])
        self.assertEqual(out["grader_unrecorded"], [])

    def test_a_pair_abandoned_before_launch_is_listed_not_outstanding(self):
        # start's abandon path, end to end: queue, flush, fold, audit.
        pk = self.pair_key("codex")
        out = self.gs.reserve(pk, 10, "ab" * 32, 900, b"key")
        self.assertEqual(out["outcome"], "reserved", out)
        self.pair("agy")
        with mock.patch.object(trial.operations, "spawn_detached_flush") as flush:
            trial.abandon_pair(pk, "launch", "launch error: refused")
        flush.assert_called_once_with()
        self.assertEqual(trial.operations.flush_outbox()["flushed"], 2)
        code, out = self.cli("audit")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["clean"])
        self.assertEqual((out["model_mismatch"], out["model_unrecorded"]), ([], []))
        self.assertEqual(out["non_terminal"], [])
        self.assertEqual(
            sorted((a["pair_key"]["reviewer"], a["child"], a["stage"], a["reason"])
                   for a in out["aborted"]),
            [("codex", c, "launch", "launch error: refused") for c in ("diff", "repo")],
        )  # fmt: skip
        self.assertEqual(out["counts"]["codex"]["diff"]["aborted"], 1)
        self.assertEqual(out["counts"]["codex"]["repo"]["aborted"], 1)
        self.assertEqual(out["counts"]["agy"]["diff"]["aborted"], 0)

    def test_a_launcher_abandoned_child_is_not_aborted(self):
        # A child the launcher itself ended `abandoned` (a signal) has no
        # aborted_stage, so audit does not list it.
        self.pair("codex", repo="abandoned")
        self.pair("agy")
        code, out = self.cli("audit")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["aborted"], [])

    def never_graded(self, later=2 * DAY):
        code, out = self.cli("audit", now=time.time() + later)
        self.assertEqual(out["clean"], code == 0, out)
        self.left = {
            e["pair_key"]["reviewer"]: e["children"] for e in out["never_graded"]
        }
        return code, list(self.left)

    def test_a_finished_pair_no_grading_names_fails_the_audit(self):
        # The review stopped before `submit`. One child's result is enough.
        self.pair("codex")
        self.pair("agy", diff="failed")
        self.assertEqual(self.never_graded(), (1, ["codex", "agy"]))
        # Until a day past the children's deadlines `submit` can still come.
        self.assertEqual(self.never_graded(later=DAY), (0, []))
        # Another host's gradings are not here to look at.
        with mock.patch.dict(os.environ, CO_REVIEW_HOST="another-host"):
            self.assertEqual(self.never_graded(), (0, []))

    def test_a_grade_that_exited_with_no_manifest_is_listed_at_once(self):
        pk = self.pair("codex")
        self.assertEqual(self.never_graded(later=0), (0, []))
        grade_dir = self.home.joinpath(
            ".claude", "co-review-trial", "runs", pk["run_id"], "grade"
        )
        grade_dir.mkdir(parents=True)
        (grade_dir / "grade.exit").write_text("2\n")
        self.assertEqual(self.never_graded(later=0), (1, ["codex"]))

    def test_a_graded_or_resultless_pair_is_not_listed_as_never_graded(self):
        self.pair("codex", diff="timed-out", repo="abandoned")
        self.assertEqual(self.never_graded(), (0, []))
        self.pair("agy")
        result, _ = self.grade_once()
        self.assertEqual(self.never_graded(), (0, []))
        # Its rows still name it when the manifest was never saved.
        (self.gradings / result["grading_id"] / "manifest.json").unlink()
        self.assertEqual(self.never_graded()[1], [])

    def skip(self, pk):
        """The row `submit` writes for a reviewer no grading will name."""
        reviewer = pk["reviewer"]
        row = {
            "trial_version": pk["trial_version"], "grading_id": f"s-{reviewer}",
            "packet": "swap", "target": reviewer, "dispatch_index": None,
            "status": "no-input", "reason": "not graded: x",
            "pair_keys": {reviewer: pk}, "submit_skip": True,
        }  # fmt: skip
        grade.append_rows(self.ledger(), [row])

    def test_a_skipped_pair_is_listed_when_either_child_ran(self):
        for skipped in (True, False):
            with self.subTest(skipped=skipped):
                self.setUp()
                pairs = [
                    self.pair("codex", diff="failed", repo="ran"),
                    self.pair("agy", diff="ran", repo="failed"),
                ]
                for pk in pairs if skipped else ():
                    self.skip(pk)
                self.assertEqual(self.never_graded(), (1, ["codex", "agy"]))
                self.assertEqual(self.left, {"codex": ["repo"], "agy": ["diff"]})
                self.assertEqual(self.never_graded(later=DAY), (0, []))

    def test_a_skipped_pair_with_no_child_that_ran_is_not_listed(self):
        self.skip(self.pair("codex", diff="failed", repo="timed-out"))
        self.skip(self.pair("agy", diff="abandoned", repo="failed"))
        self.assertEqual(self.never_graded(), (0, []))

    def test_a_child_that_ran_and_its_grading_left_out_is_listed(self):
        """The store says both children ran, but the grading was given no output
        of agy's repo child, and codex's live section was not its own."""
        self.pair("codex")
        self.pair("agy")
        result, _ = self.grade_once(
            codex=(None, "1. src/a.py:1 b\n"),
            agy=("- a.py looks fine\n", None),
            codex_live="1. src/a.py:1 prints b\n",
        )
        self.assertIn("grading_id", result)
        self.assertEqual(self.never_graded(), (1, ["codex", "agy"]))
        self.assertEqual(self.left, {"codex": ["diff"], "agy": ["repo"]})

    MODEL = {"model_id": "m-high", "model_family": "m", "effort": "high"}

    def launch(self, reviewer="codex", model=MODEL, **children):
        """A finished pair as `launch` stores it. `children` are changes to an
        arm's data; a None value removes the key."""
        pk = self.pair_key(reviewer)
        out = self.gs.reserve(pk, 10, "ab" * 32, 900, b"key", model)
        self.assertEqual(out["outcome"], "reserved", out)
        for arm in ("diff", "repo"):
            data = dict(self.MODEL, cli_version="1.0.0", started_at=1.0)
            data.update(children.get(arm, {}))
            data = {k: v for k, v in data.items() if v is not None}
            final = "ran" if "started_at" in data else "failed"
            out = self.gs.update_child(pk, arm, final, data)
            self.assertEqual(out["outcome"], "updated", out)
        return pk

    def model_audit(self):
        code, out = self.cli("audit")
        self.assertEqual(out["clean"], code == 0, out)
        return code, out["model_mismatch"], out["model_unrecorded"]

    def test_siblings_on_one_model_and_effort_are_clean(self):
        self.launch()
        self.assertEqual(self.model_audit(), (0, [], []))

    def test_siblings_that_differ_or_lack_a_field_fail_the_audit(self):
        for key in accounting.MODEL_FIELDS:
            for value, reason in (
                ("other", f"{key} differs between the siblings"),
                (None, f"repo: no {key}"),
            ):
                with self.subTest(key=key, value=value):
                    data = dict(self.MODEL, cli_version="1.0.0", started_at=1.0)
                    pair = {
                        "pair_key": "k",
                        "model": self.MODEL,
                        "children": {
                            "diff": {"data": data},
                            "repo": {"data": dict(data, **{key: value})},
                        },
                    }
                    self.assertEqual(
                        accounting.model_checks({"codex": [pair]})["model_mismatch"],
                        [{"pair_key": "k", "reasons": [reason]}],
                    )
        pk = self.launch(repo={"effort": "low"})
        reasons = ["effort differs between the siblings"]
        self.assertEqual(
            self.model_audit(), (1, [{"pair_key": pk, "reasons": reasons}], [])
        )

    def test_a_child_that_never_spawned_needs_no_model(self):
        # It failed in setup, so it got no ChildSpec and made no model call.
        never = dict.fromkeys((*accounting.MODEL_FIELDS, "started_at"))
        self.launch(repo=never)
        self.assertEqual(self.model_audit(), (0, [], []))

    def test_a_spawned_child_is_checked_without_its_sibling(self):
        never = dict.fromkeys((*accounting.MODEL_FIELDS, "started_at"))
        pk = self.launch(repo=never, diff={"model_family": None})
        self.assertEqual(
            self.model_audit(),
            (1, [{"pair_key": pk, "reasons": ["diff: no model_family"]}], []),
        )

    def test_a_reservation_with_no_model_is_listed_and_stays_clean(self):
        pk = self.launch(model=None, repo=dict.fromkeys(accounting.MODEL_FIELDS))
        self.assertEqual(self.model_audit(), (0, [], [{"pair_key": pk}]))

    def test_a_hung_child_and_an_ungraded_finding_exit_1(self):
        self.pair("codex", repo="launched")
        self.pair("agy")
        result, code = self.grade_once()
        self.assertEqual(code, 0, result)
        gid = result["grading_id"]
        # Drop every base verdict naming Reviewer B, and tear the last line.
        kept = [
            r for r in self.rows()
            if not (r["packet"] == "base" and "Reviewer B" in r["sources"])
        ]  # fmt: skip
        text = "".join(json.dumps(r) + "\n" for r in kept)
        self.ledger().write_text(text + '{"schema": 1, "grading_')
        code, out = self.cli("audit")
        self.assertEqual(code, 1, out)
        self.assertFalse(out["clean"])
        self.assertEqual(out["skipped_lines"], 1)
        (hung,) = out["non_terminal"]
        self.assertEqual(
            (hung["pair_key"]["reviewer"], hung["child"], hung["disposition"]),
            ("codex", "repo", "launched"),
        )
        self.assertFalse(hung["past_deadline"])
        (missed,) = out["ungraded"]
        self.assertEqual(
            (missed["grading_id"], missed["packet"], missed["label"]),
            (gid, "base", "Reviewer B"),
        )
        self.assertEqual((missed["reviewer"], missed["arm"]), ("codex", "diff"))
        self.assertEqual(out["counts"]["codex"]["diff"]["ungraded"], 1)
        self.assertEqual(out["counts"]["codex"]["repo"]["non_terminal"], 1)
        self.assertEqual(out["counts"]["agy"]["diff"]["ungraded"], 0)

    def report(self):
        """({reviewer: ReviewerRecords}, the report) over what `grade_once`
        and the store hold, synced as the ledger sync writes it."""
        tv = self.proto["trial_version"]
        trial_dir, clone = self.tmp / "trial", self.tmp / "clone"
        trial_dir.mkdir()
        lines = ledger_sync.read_trial_manifests(self.gradings)
        lines += ledger_sync.read_trial_rows(self.ledger())
        (trial_dir / "testhost.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines)
        )
        subprocess.run(
            ["git", "clone", "-q", "-b", "main", self.remote, str(clone)],
            check=True,
            capture_output=True,
        )
        proto = json.loads(self.protocol_path.read_text())
        proto["allocation"]["target_pairs"] = {"codex": 1, "agy": 1}
        path = self.tmp / "at-target.json"
        path.write_text(json.dumps(proto))
        records = stats.trial_records
        files = records.read_trial_files(trial_dir)
        built = records.build(
            records.store_pairs_from_dir(clone, tv, ["codex", "agy"]),
            records.fold_grades(files.grades, tv),
            records.index_manifests(files.manifests, tv)[0],
            records.terminal_dispositions(),
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = stats.main([
                "--trial", "repo-access", "--protocol", str(path),
                "--store-dir", str(clone), "--trial-dir", str(trial_dir),
                "--ledger", str(self.tmp / "no-ledger.jsonl"),
                "--rows-file", str(self.ledger()),
                "--record-dir", str(self.tmp / "no-record"),
                "--runs-dir", str(self.tmp / "no-runs"),
            ])  # fmt: skip
        self.assertEqual(code, 0, out.getvalue())
        return built, out.getvalue()

    def test_reviewers_that_find_nothing_are_analysed_with_zero_findings(self):
        """codex is clean on the diff arm, agy on both."""
        clean = "REVIEW_COMPLETE: PASS\n"
        found = "1. src/a.py:1 b\nREVIEW_COMPLETE: FINDINGS\n"
        self.clean_store()
        result, code = self.grade_once(
            mode="faithful", codex=(clean, found), agy=(clean, clean)
        )
        self.assertEqual(code, 0, result)
        code, out = self.cli("audit")
        self.assertEqual((code, out["clean"], out["ungraded"]), (0, True, []), out)

        built, text = self.report()
        for reviewer, grades in (
            ("codex", {"diff": [], "repo": ["high"]}),
            ("agy", {"diff": [], "repo": []}),
        ):
            with self.subTest(reviewer=reviewer):
                rec = built[reviewer]
                self.assertEqual((rec.missing, rec.missing_pairs), ({}, 0))
                [pair] = rec.analysed
                self.assertEqual(
                    {arm: pair[arm]["grades"] for arm in accounting.ARMS}, grades
                )
                self.assertEqual(
                    {pair[arm]["outcome"] for arm in accounting.ARMS}, {"ok"}
                )
        self.assertEqual(text.count("analysed 1; non-terminal children 0"), 2, text)
        self.assertEqual(text.count("\nmissing data: none\n"), 2, text)

    def test_a_dropped_verdict_beside_a_clean_arm_is_still_missing(self):
        clean = "REVIEW_COMPLETE: PASS\n"
        lost = "1. src/a.py:1 @drop\nREVIEW_COMPLETE: FINDINGS\n"
        self.clean_store()
        self.grade_once(mode="faithful", codex=(clean, lost), agy=(clean, clean))
        code, out = self.cli("audit")
        self.assertEqual(code, 1, out)
        self.assertEqual(
            [(u["packet"], u["reviewer"], u["arm"]) for u in out["ungraded"]],
            [("swap", "codex", "repo")],
        )
        built, text = self.report()
        self.assertEqual(built["codex"].missing, {("repo", "ungraded findings"): 1})
        self.assertEqual(built["codex"].analysed, [])
        self.assertEqual(built["agy"].missing_pairs, 0)
        self.assertIn("missing data: 1 pair(s) (repo: ungraded findings 1)", text)

    def test_a_label_named_beside_another_counts_as_graded(self):
        self.clean_store()
        result, code = self.grade_once()
        rows = self.rows()
        for r in rows:
            if r["packet"] == "base" and r["sources"] == ["Reviewer A"]:
                r["sources"] = ["Reviewer A", "Reviewer B"]
        rows = [
            r for r in rows
            if not (r["packet"] == "base" and r["sources"] == ["Reviewer B"])
        ]  # fmt: skip
        self.ledger().write_text("".join(json.dumps(r) + "\n" for r in rows))
        code, out = self.cli("audit")
        self.assertEqual(out["ungraded"], [])
        self.assertEqual(code, 0, out)

    def test_missing_runs_are_recoverable_until_their_capture_is_gone(self):
        self.clean_store()
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        self.assertEqual(code, 1)
        code, out = self.cli("audit")
        self.assertEqual(code, 1, out)
        (run,) = out["runs"]
        self.assertEqual((run["target"], run["status"]), ("codex", "invalid"))
        self.assertTrue(run["recoverable"])
        self.assertEqual(out["counts"]["codex"]["repo"]["missing"], 1)
        (self.store / capture_id() / "capture.json").unlink()
        code, out = self.cli("audit")
        (run,) = out["runs"]
        self.assertEqual((run["recoverable"], run["lost"]), (False, "capture gone"))
        self.assertEqual(out["counts"]["codex"]["repo"]["lost"], 1)

    def test_a_grading_that_died_before_its_append_is_missing(self):
        self.clean_store()
        result, code = self.grade_once()
        gid = result["grading_id"]
        self.ledger().unlink()
        # Put the purged content back, as if the grader died before both.
        self.capture()
        packets = self.gradings / gid / "packets"
        packets.mkdir(mode=0o700)
        for r in self.manifest(gid)["runs"]:
            seen = [
                s["packet"] for s in self.seen()
                if hashlib.sha256(s["packet"].encode()).hexdigest() == r["sha256"]
            ]  # fmt: skip
            (packets / f"{r['dispatch_index']}.in").write_text(seen[0])
        code, out = self.cli("audit")
        self.assertEqual(code, 1, out)
        self.assertEqual(
            sorted((r["status"], r["reason"], r["recoverable"]) for r in out["runs"]),
            [("missing", "no row", True)] * 3,
        )
        # A base run counts against every enrolled reviewer's diff arm.
        self.assertEqual(out["counts"]["codex"]["diff"]["missing"], 1)
        self.assertEqual(out["counts"]["agy"]["diff"]["missing"], 1)

    def test_no_input_runs_are_listed_apart_from_grading_loss(self):
        self.clean_store()
        result, code = self.grade_once(agy=("- a.py looks fine\n", None))
        self.assertEqual(code, 0, result)
        code, out = self.cli("audit")
        self.assertEqual(code, 0, out)
        (ni,) = out["no_input"]
        self.assertEqual(ni["target"], "agy")
        self.assertEqual(out["counts"]["agy"]["repo"]["no_input"], 1)

    def test_a_malformed_manifest_is_a_bad_grading_not_a_traceback(self):
        self.clean_store()
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        gid = result["grading_id"]
        path = self.gradings / gid / "manifest.json"
        good = json.loads(path.read_text())

        def run_key(m):
            return m["runs"][0]

        def enrolled(m):
            return m["enrolled"][0]

        corruptions = {
            "trial_version": lambda m: m.update(trial_version=7),
            "run_id": lambda m: m.update(run_id=None),
            "host": lambda m: m.pop("host"),
            "seed": lambda m: m.update(seed="42"),
            "target missing": lambda m: run_key(m).pop("target"),
            "target type": lambda m: run_key(m).update(target=3),
            "label not a string": lambda m: run_key(m)["labels_with_findings"].append(
                [1]
            ),
            "context value": lambda m: run_key(m)["contexts"].update(x="other"),
            "pair_key missing": lambda m: enrolled(m).pop("pair_key"),
            "pair_key not a dict": lambda m: enrolled(m).update(pair_key=None),
            "pair_key foreign": lambda m: enrolled(m)["pair_key"].update(
                run_id="run-9"
            ),
        }
        for name, corrupt in corruptions.items():
            with self.subTest(name):
                m = json.loads(json.dumps(good))
                corrupt(m)
                path.write_text(json.dumps(m))
                code, out = self.cli("audit")
                self.assertEqual(out["bad_gradings"], [gid])
                with mock.patch.object(
                    grade, "default_grader_command", self.builder("ok")
                ):
                    code, out = self.cli("recover", "--all")
                self.assertEqual(out["bad_gradings"], [gid])
                # Nothing is re-run; the invalid run's rows are reported lost.
                self.assertEqual(
                    {(r["status"], r["reason"]) for r in out["runs"]},
                    {("lost", "no grading record")},
                )

    def test_an_unreadable_capture_is_exit_2_not_lost(self):
        self.clean_store()
        self.grade_once(mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        manifest = self.store / capture_id() / "capture.json"
        manifest.unlink()
        manifest.mkdir()  # reading it now fails with an OSError, not "absent"
        code, out = self.cli("audit")
        self.assertEqual(code, 2, out)
        self.assertIn("store unreadable", out["error"])

    def test_an_unset_or_unreachable_store_is_exit_2(self):
        proto = json.loads(self.protocol_path.read_text())
        proto["reservation_store"]["remote"] = None
        self.protocol_path.write_text(json.dumps(proto))
        code, out = self.cli("audit")
        self.assertEqual(code, 2)
        self.assertIn("reservation_store.remote", out["error"])
        proto["reservation_store"]["remote"] = str(self.tmp / "no-such.git")
        self.protocol_path.write_text(json.dumps(proto))
        code, out = self.cli("audit")
        self.assertEqual(code, 2)
        self.assertIn("reservation store", out["error"])


class Recover(Case):
    def local_capture(self):
        repo = self.tmp / "repo"
        repo.mkdir()

        def git(*args):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

        git("init", "-q", "-b", "main")
        (repo / "src").mkdir()
        (repo / "src" / "a.py").write_text("print('a')\n")
        git("add", "-A")
        git("commit", "-q", "--no-verify", "-m", "base")
        (repo / "src" / "a.py").write_text("print('b')\n")
        (repo / "untracked_note.txt").write_text("local only\n")
        p = subprocess.run(
            [sys.executable, str(SNAPSHOT), "capture", "--mode", "local",
             "--base", "HEAD", "--repo", str(repo)],
            capture_output=True, text=True,
        )  # fmt: skip
        self.assertEqual(p.returncode, 0, p.stderr)
        cid = json.loads(p.stdout)["capture_id"]
        self.assertTrue((self.store / cid / "capture.json").is_file())
        return cid

    def test_recover_rebuilds_the_export_and_sends_the_same_packet_bytes(self):
        cid = self.local_capture()
        result, code = self.grade_once(
            mode="crash",
            capture=cid,
            codex=("1. src/a.py:1 prints b\n", "CRASHME\n"),
        )
        self.assertEqual(code, 1, result)
        gid, seed = result["grading_id"], result["seed"]
        (lost,) = [r for r in result["runs"] if r["status"] == "invalid"]
        original = [s for s in self.seen() if "CRASHME" in s["packet"]]
        self.assertEqual(len(original), 1)
        before = len(self.rows())

        with mock.patch.object(grade, "default_grader_command", self.builder("ok")):
            code, out = self.cli("recover", "--all")
        self.assertEqual(code, 0, out)
        (run,) = out["runs"]
        self.assertEqual(
            (run["grading_id"], run["dispatch_index"], run["status"]),
            (gid, lost["dispatch_index"], "graded"),
        )
        again = [s for s in self.seen() if "CRASHME" in s["packet"]]
        self.assertEqual(len(again), 2)
        self.assertEqual(again[1]["packet"].encode(), original[0]["packet"].encode())
        # The export was rebuilt from the --local capture, untracked bytes too.
        self.assertIn("untracked_note.txt", again[1]["listing"])
        self.assertEqual(self.exports_left(), [])
        new = self.rows()[before:]
        self.assertTrue(new)
        for r in new:
            self.assertIs(r["recovered"], True)
            self.assertEqual((r["grading_id"], r["seed"]), (gid, seed))
            self.assertEqual(r["dispatch_index"], lost["dispatch_index"])
            self.assertEqual(r["status"], "graded")
        for r in self.rows()[:before]:
            self.assertNotIn("recovered", r)
        # Complete now: capture and packets purged, manifest kept.
        self.assertEqual(out["purged_captures"], [{"capture": cid, "why": "complete"}])
        self.assertFalse((self.store / cid).exists())
        self.assertFalse((self.gradings / gid / "packets").exists())
        self.assertTrue((self.gradings / gid / "manifest.json").exists())
        # Nothing left to recover.
        code, out = self.cli("recover", "--all")
        self.assertEqual((code, out["runs"]), (0, []))

    def test_a_recovery_gets_the_same_one_correction(self):
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME GARBAGE\n")
        )
        self.assertEqual(code, 1, result)
        before = len(self.rows())
        with mock.patch.object(
            grade, "default_grader_command", self.builder("bad-once")
        ):
            code, out = self.cli("recover", "--all")
        self.assertEqual(code, 0, out)
        [run] = out["runs"]
        self.assertEqual((run["status"], run["correction"]), ("graded", True))
        new = self.rows()[before:]
        self.assertTrue(new)
        for r in new:
            self.assertIs(r["recovered"], True)
            self.assertIs(r["correction"], True)
            self.assertIn("needs a file:line citation", r["rejected_reason"])
            # A recovery has no run dir to keep the reply in.
            self.assertIsNone(r["rejected_reply"])
            # Both calls, and only this attempt's.
            self.assertEqual(r["grader_input_tokens"], 20)

    def test_a_recovery_repeats_the_recorded_transcription_slip(self):
        slip = "1. src/a.py:1 prints b"
        result, code = self.grade_once(
            mode="crash", codex=(slip, "CRASHME\n"), codex_live=slip + "\n"
        )
        self.assertEqual(code, 1, result)
        path = self.gradings / result["grading_id"] / "manifest.json"
        manifest = json.loads(path.read_text())
        # A manifest from before the field has nothing to repeat: unknown.
        old = {k: v for k, v in manifest.items() if k != "live_text_differs"}
        for m, want in ((manifest, ["Reviewer B"]), (old, None)):
            path.write_text(json.dumps(m))
            before = len(self.rows())
            with mock.patch.object(
                grade, "default_grader_command", self.builder("crash")
            ):
                self.cli("recover", "--all")
            new = self.rows()[before:]
            self.assertTrue(new)
            for r in new:
                self.assertIs(r["recovered"], True)
                self.assertIs(r["base_matches_live"], True)
                self.assertEqual(r["live_text_differs"], want)

    def test_a_recovery_repeats_the_live_reconciler(self):
        result, code = self.grade_once(
            mode="crash",
            reconciler={"planned": "live-m", "actual": "live-m"},
            codex=("1. src/a.py:1 prints b\n", "CRASHME\n"),
        )
        self.assertEqual(code, 1, result)
        path = self.gradings / result["grading_id"] / "manifest.json"
        manifest = json.loads(path.read_text())
        # A grading from before the field has rows without it, and so does its
        # recovery: a null there would read as an unknown reconciler.
        old = {k: v for k, v in manifest.items() if k != "reconciler_model"}
        for m, want in ((manifest, "live-m"), (old, "absent")):
            path.write_text(json.dumps(m))
            before = len(self.rows())
            with mock.patch.object(
                grade, "default_grader_command", self.builder("crash")
            ):
                self.cli("recover", "--all")
            new = self.rows()[before:]
            self.assertTrue(new)
            self.assertEqual({r.get("reconciler_model", "absent") for r in new}, {want})

    def test_a_recovery_uses_the_grader_the_grading_started_with(self):
        self.proto["models"]["grader"] = "A"
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        self.assertEqual(code, 1, result)
        path = self.gradings / result["grading_id"] / "manifest.json"
        manifest = json.loads(path.read_text())
        self.assertEqual(manifest["grader_model"], "A")
        changed = json.loads(json.dumps(self.proto))
        changed["models"]["grader"] = "B"
        protocol = self.tmp / "protocol.json"
        protocol.write_text(json.dumps(changed))
        # A manifest from before the field takes the protocol's grader.
        old = {k: v for k, v in manifest.items() if k != "grader_model"}
        for m, want in ((manifest, "A"), (old, "B")):
            path.write_text(json.dumps(m))
            build = self.builder("crash")
            with (
                mock.patch.object(trial, "DEFAULT_PROTOCOL", protocol),
                mock.patch.object(grade, "default_grader_command", build),
            ):
                self.cli("recover", "--all")
            self.assertEqual([c[0] for c in self.calls], [want])

    def test_a_manifest_with_a_malformed_model_is_unreadable(self):
        result, _ = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        path = self.gradings / result["grading_id"] / "manifest.json"
        good = json.loads(path.read_text())
        for bad in ({"grader_model": None}, {"grader_model": 5}, {"matcher_model": ""}):
            with self.subTest(bad):
                path.write_text(json.dumps(dict(good, **bad)))
                self.assertIsNone(grade.read_manifest(path))

    def test_a_tampered_packet_is_lost_not_regraded(self):
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        gid = result["grading_id"]
        (bad,) = [r for r in result["runs"] if r["status"] == "invalid"]
        path = self.gradings / gid / "packets" / f"{bad['dispatch_index']}.in"
        path.write_text(path.read_text() + "tampered\n")
        with mock.patch.object(grade, "default_grader_command", self.builder("ok")):
            code, out = self.cli("recover", "--pair", "testhost/run-1/codex")
        self.assertEqual(code, 1, out)
        (run,) = out["runs"]
        self.assertEqual(
            (run["status"], run["reason"]), ("lost", "packet digest mismatch")
        )
        self.assertTrue((self.store / capture_id()).is_dir())

    def test_all_fails_on_an_unreadable_grading_with_no_rows_and_pair_does_not(self):
        bad = self.gradings / ("0" * 32)
        bad.mkdir(parents=True)
        (bad / "manifest.json").write_text("{not json")
        code, out = self.cli("recover", "--all")
        self.assertEqual((code, out["bad_gradings"], out["runs"]), (1, [bad.name], []))
        code, out = self.cli("recover", "--pair", "testhost/run-1/codex")
        self.assertEqual((code, out["bad_gradings"]), (0, [bad.name]))

    def crash_grading(self, run_id):
        """An incomplete grading whose manifest names `run_id`."""
        self.clear_launches()
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        self.assertEqual(code, 1, result)
        gid = result["grading_id"]
        path = self.gradings / gid / "manifest.json"
        m = self.manifest(gid)
        m["run_id"] = run_id
        for e in m["enrolled"]:
            e["pair_key"]["run_id"] = run_id
        path.write_text(json.dumps(m))
        return gid

    def test_pair_recovers_only_the_grading_it_names(self):
        first = self.crash_grading("run-1")
        second = self.crash_grading("run-2")
        with mock.patch.object(grade, "default_grader_command", self.builder("ok")):
            code, out = self.cli("recover", "--pair", "testhost/run-1/codex")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["gradings"], [first])
        self.assertEqual({r["grading_id"] for r in out["runs"]}, {first})
        self.assertFalse((self.gradings / first / "packets").exists())
        # The other grading is untouched, and still holds the shared capture.
        self.assertTrue((self.gradings / second / "packets").is_dir())
        self.assertTrue((self.store / capture_id()).is_dir())
        self.assertEqual(out["purged_captures"], [])
        # ...and recoverable by its own pair, which then frees the capture.
        with mock.patch.object(grade, "default_grader_command", self.builder("ok")):
            code, out = self.cli("recover", "--pair", "testhost/run-2/codex")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["gradings"], [second])
        self.assertTrue(out["runs"])
        self.assertEqual(
            out["purged_captures"], [{"capture": capture_id(), "why": "complete"}]
        )

    def test_pair_selects_only_its_gradings(self):
        self.grade_once(mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        code, out = self.cli("recover", "--pair", "testhost/run-2/codex")
        self.assertEqual((code, out["gradings"], out["runs"]), (0, [], []))
        for bad in ("testhost/run-1", "a/b/c/d", "host/run 1/codex"):
            code, out = self.cli("recover", "--pair", bad)
            self.assertEqual(code, 2, bad)
        code, out = self.cli("recover", "--pair", "h/r/codex", "--all")
        self.assertEqual(code, 2)


class Purge(Case):
    def test_missing_grades_survive_day_13_and_are_purged_after_day_14(self):
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        gid = result["grading_id"]
        code, out = self.cli("purge", now=CREATED + 13 * DAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["purged_captures"], [])
        self.assertEqual(
            out["kept_captures"], [{"capture": capture_id(), "why": "grades missing"}]
        )
        self.assertTrue((self.store / capture_id()).is_dir())
        self.assertTrue((self.gradings / gid / "packets").is_dir())
        code, out = self.cli("purge", now=CREATED + 15 * DAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(
            out["purged_captures"], [{"capture": capture_id(), "why": "expired"}]
        )
        self.assertEqual(out["purged_packets"], [gid])
        self.assertFalse((self.store / capture_id()).exists())
        self.assertTrue((self.gradings / gid / "manifest.json").exists())
        # Its missing grades are now recorded loss.
        m = self.manifest(gid)
        (r,) = [r for r in m["runs"] if r["target"] == "codex"]
        self.assertEqual(
            accounting.lost_reason(
                gid, m, r["dispatch_index"], self.gradings, self.store
            ),
            "packet gone",
        )

    def test_an_older_trials_orphaned_packets_are_purged(self):
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        gid = result["grading_id"]
        path = self.gradings / gid / "manifest.json"
        m = self.manifest(gid)
        m["trial_version"] = "repo-access-v0"
        for e in m["enrolled"]:
            e["pair_key"]["trial_version"] = "repo-access-v0"
        path.write_text(json.dumps(m))
        (self.store / capture_id() / "capture.json").unlink()
        code, out = self.cli("purge", now=CREATED + DAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["bad_gradings"], [])
        self.assertEqual(out["purged_packets"], [gid])
        self.assertFalse((self.gradings / gid / "packets").exists())
        self.assertTrue(path.exists())

    def test_a_shared_capture_waits_for_every_grading(self):
        first, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        self.assertEqual(code, 1)
        for d in self.tmp.glob("launch-*"):
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
        second, code = self.grade_once()
        self.assertEqual(code, 0, second)
        # The grader cannot know the first grading's state: it leaves the
        # capture to the owner's purge.
        self.assertEqual(second["purge"]["capture"], "shared")
        self.assertTrue((self.store / capture_id()).is_dir())
        code, out = self.cli("purge", now=CREATED + DAY)
        self.assertEqual(out["purged_captures"], [])
        self.assertTrue((self.store / capture_id()).is_dir())
        self.assertFalse((self.gradings / second["grading_id"] / "packets").exists())
        self.assertTrue((self.gradings / first["grading_id"] / "packets").exists())

    def test_a_capture_shared_with_another_trial_version_is_kept(self):
        first, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        path = self.gradings / first["grading_id"] / "manifest.json"
        m = self.manifest(first["grading_id"])
        m["trial_version"] = "repo-access-v0"
        for e in m["enrolled"]:
            e["pair_key"]["trial_version"] = "repo-access-v0"
        path.write_text(json.dumps(m))
        for d in self.tmp.glob("launch-*"):
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
        second, code = self.grade_once()
        self.assertEqual(code, 0, second)
        code, out = self.cli("purge", now=CREATED + DAY)
        self.assertEqual(code, 0, out)
        # The older trial's grading still needs the capture to be recovered.
        self.assertEqual(out["purged_captures"], [])
        self.assertTrue((self.store / capture_id()).is_dir())
        self.assertTrue((self.gradings / first["grading_id"] / "packets").is_dir())

    def test_an_unreadable_capture_never_reads_as_gone(self):
        result, code = self.grade_once(
            mode="crash", codex=("1. src/a.py:1 prints b\n", "CRASHME\n")
        )
        gid = result["grading_id"]
        manifest = self.store / capture_id() / "capture.json"
        manifest.unlink()
        manifest.mkdir()
        self.assertRaises(OSError, accounting.capture_exists, self.store, capture_id())
        self.assertFalse(accounting.capture_exists(self.store, "../not-an-id"))
        code, out = self.cli("purge", now=CREATED + DAY)
        self.assertEqual(code, 1, out)
        self.assertTrue(out["errors"])
        self.assertEqual(out["purged_packets"], [])
        self.assertTrue((self.gradings / gid / "packets").is_dir())

    def test_gate_purges_an_expired_capture_without_changing_its_output(self):
        def gate():
            return self.cli("gate", "codex")

        with mock.patch.object(trial, "now_s", return_value=CREATED + DAY):
            baseline = gate()
            self.capture()
            self.assertEqual(gate(), baseline)
        self.assertTrue((self.store / capture_id()).is_dir())
        with mock.patch.object(trial, "now_s", return_value=CREATED + 15 * DAY):
            self.assertEqual(gate(), baseline)
        self.assertFalse((self.store / capture_id()).exists())
        # A failing purge changes nothing either.
        with mock.patch.object(
            accounting, "purge_expired", side_effect=OSError("disk gone")
        ):
            self.assertEqual(gate(), baseline)

    def test_the_protocol_window_matches_the_capture_expiry(self):
        self.assertEqual(accounting.window_days(self.proto), 14)
        self.assertEqual(
            accounting.window_days(self.proto), accounting._snapshot().RETENTION_DAYS
        )


class Rows(unittest.TestCase):
    def test_torn_and_foreign_lines_are_skipped_and_counted(self):
        good = {
            "trial_version": "v", "grading_id": "g", "packet": "base",
            "target": None, "dispatch_index": 0, "status": "missing",
        }  # fmt: skip
        later = dict(good, status="graded", verdict="high", sources=["A"])
        lines = [
            json.dumps(good),
            "[1, 2]",
            json.dumps(dict(good, packet="other")),
            json.dumps(dict(good, trial_version="w", status="invalid")),
            json.dumps(later),
            # An appendix row is neither a run nor a torn line.
            json.dumps(
                {
                    "trial_version": "v",
                    "grading_id": "g",
                    "appendix": True,
                    "skipped": None,
                    "file": "f",
                    "line": 1,
                }
            ),
            '{"torn',
        ]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rows.jsonl"
            path.write_text("\n".join(lines))
            rows, skipped = accounting.read_rows(path)
        folded = accounting.fold_rows(rows, "v", skipped)
        self.assertEqual(folded.skipped, 3)
        (state,) = folded.states.values()
        self.assertEqual(state.status, "graded")
        self.assertEqual(state.verdict_sources, [["A"]])


if __name__ == "__main__":
    unittest.main()
