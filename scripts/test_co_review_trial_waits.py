#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's wait replay
(scripts/co-review-trial/waits.py). Every expected number is computed by hand
in the test's comment. co-review-stats.py --trial's rendering of it is tested
in scripts/test_co_review_trial_records.py, beside the rest of that report.
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


tw = _load("co_review_trial_waits", ROOT / "scripts" / "co-review-trial" / "waits.py")
Finish = tw.Finish


def reviewer(name: str, ready_at: Any, disposition: str = "ran") -> Dict[str, Any]:
    return {
        "name": name,
        "disposition": disposition if disposition != "timed-out" else "failed",
        "duration_s": 10,
        "ready_at": ready_at,
        "ready_disposition": disposition,
    }


def run_row(
    prereqs: Any, *reviewers: Dict[str, Any], run_id: str = "r1"
) -> Dict[str, Any]:
    return {
        "type": "run",
        "schema": 1,
        "run_id": run_id,
        "host": "h1",
        "prereqs_ready_at": prereqs,
        "reviewers": list(reviewers),
    }


def pair(
    reviewer_name: str = "codex",
    diff_end: Optional[float] = 1000.0,
    repo_end: Optional[float] = 1000.0,
    repo: str = "ran",
    run_id: str = "r1",
) -> Dict[str, Any]:
    def child(disposition: str, end: Optional[float]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"condition": "", "disposition": disposition}
        if end is not None:
            out["data"] = {"ended_at": end}
        return out

    return {
        "pair_key": {"trial_version": "v", "host": "h1", "run_id": run_id,
                     "reviewer": reviewer_name},
        "children": {"diff": child("ran", diff_end), "repo": child(repo, repo_end)},
    }  # fmt: skip


class RankTests(unittest.TestCase):
    def test_unique_last_finisher(self):
        # 100, 130, 160; prereqs 120. Last codex; gap 160 - 130 = 30;
        # exclusive 160 - max(120, 130) = 30; reconciliation at 160.
        w = tw.rank(
            [Finish("claude", 100, "ran"), Finish("codex", 160, "ran"),
             Finish("agy", 130, "ran")], 120,
        )  # fmt: skip
        self.assertEqual(w.last, ("codex",))
        self.assertEqual((w.gap, w.exclusive, w.reconcile_at), (30, 30, 160))
        self.assertFalse(w.timeout)

    def test_prerequisites_after_the_runner_up_shorten_the_exclusive_wait(self):
        # Same finishes, prereqs 150: gap still 30; exclusive 160 - 150 = 10.
        w = tw.rank(
            [Finish("claude", 100, "ran"), Finish("codex", 160, "ran"),
             Finish("agy", 130, "ran")], 150,
        )  # fmt: skip
        self.assertEqual((w.gap, w.exclusive, w.reconcile_at), (30, 10, 160))

    def test_tie_at_clock_resolution_is_joint_last_with_zero_seconds(self):
        # 160 and 160.4 floor to the same second: joint last, gap 0, exclusive 0.
        w = tw.rank(
            [Finish("claude", 100, "ran"), Finish("codex", 160, "ran"),
             Finish("agy", 160.4, "ran")], 90,
        )  # fmt: skip
        self.assertEqual(w.last, ("agy", "codex"))
        self.assertEqual((w.gap, w.exclusive, w.reconcile_at), (0, 0, 160))

    def test_prerequisite_finishing_last_leaves_no_exclusive_wait(self):
        # codex last at 160, runner-up 100, prereqs 200: gap 60;
        # exclusive max(0, 160 - max(200, 100)) = 0; reconciliation at 200.
        w = tw.rank([Finish("claude", 100, "ran"), Finish("codex", 160, "ran")], 200)
        self.assertEqual(w.last, ("codex",))
        self.assertEqual((w.gap, w.exclusive, w.reconcile_at), (60, 0, 200))

    def test_timed_out_last_finisher_is_a_timeout_wait(self):
        w = tw.rank(
            [Finish("claude", 100, "ran"), Finish("agy", 1000, "timed-out")], 90
        )
        self.assertTrue(w.timeout)
        self.assertEqual((w.gap, w.exclusive), (900, 900))
        self.assertEqual(w.timed_out, ("agy",))

    def test_tie_names_only_the_input_that_timed_out(self):
        # agy timed out at 1000.2, codex ran at 1000.7: joint last in second
        # 1000, a timeout wait, but only agy timed out.
        w = tw.rank(
            [Finish("claude", 100, "ran"), Finish("agy", 1000.2, "timed-out"),
             Finish("codex", 1000.7, "ran")], 90,
        )  # fmt: skip
        self.assertEqual(w.last, ("agy", "codex"))
        self.assertTrue(w.timeout)
        self.assertEqual(w.timed_out, ("agy",))
        s = tw._side([(w, ("agy", "claude", "codex"))])
        self.assertEqual(dict(s.timeouts), {"agy": 1})

    def test_one_input_cannot_be_ranked(self):
        with self.assertRaises(ValueError):
            tw.rank([Finish("claude", 100, "ran")], 90)


class RunRowTests(unittest.TestCase):
    def test_skipped_inputs_are_excluded(self):
        row = run_row(90, reviewer("claude", 100), reviewer("codex", 160),
                      {"name": "agy", "disposition": "skipped", "duration_s": None})  # fmt: skip
        finishes, prereqs, reason = tw.run_finishes(row)
        self.assertIsNone(reason)
        self.assertEqual([f.name for f in finishes], ["claude", "codex"])
        self.assertEqual(prereqs, 90.0)

    def test_row_without_the_stamps_has_no_readiness_fields(self):
        row = {"type": "run", "schema": 1, "run_id": "r1", "host": "h1",
               "reviewers": [{"name": "claude", "disposition": "ran"}]}  # fmt: skip
        self.assertEqual(tw.run_finishes(row)[2], tw.NO_READINESS)

    def test_awaited_input_without_a_stamp_is_incomplete(self):
        row = run_row(90, reviewer("claude", 100), reviewer("codex", None))
        self.assertEqual(tw.run_finishes(row)[2], tw.INCOMPLETE)
        row = run_row(None, reviewer("claude", 100), reviewer("codex", 160))
        self.assertEqual(tw.run_finishes(row)[2], tw.INCOMPLETE)
        bad = reviewer("codex", 160)
        bad["ready_disposition"] = None
        self.assertEqual(tw.run_finishes(run_row(90, reviewer("claude", 100), bad))[2],
                         tw.INCOMPLETE)  # fmt: skip

    def test_single_input_is_labelled_apart(self):
        row = run_row(90, reviewer("claude", 100))
        self.assertEqual(tw.run_finishes(row)[2], tw.SINGLE)


class PairWaitTests(unittest.TestCase):
    def rows(self, row: Dict[str, Any]) -> Dict[Any, Dict[str, Any]]:
        return {(row["host"], row["run_id"]): row}

    def test_replay_changes_the_last_finisher(self):
        # Observed: claude 100, agy 130, codex 160; prereqs 90.
        #   codex last; gap 30; exclusive 160 - max(90, 130) = 30.
        # codex's repo child ended 50 s before its diff child (950 vs 1000),
        # so codex replays at 160 - 50 = 110: claude 100, codex 110, agy 130.
        #   agy last; gap 130 - 110 = 20; exclusive 130 - max(90, 110) = 20.
        # Reconciliation start moves 160 -> 130: shift -30.
        row = run_row(90, reviewer("claude", 100), reviewer("codex", 160),
                      reviewer("agy", 130))  # fmt: skip
        w = tw.pair_wait(pair(diff_end=1000.0, repo_end=950.0), "codex", self.rows(row))
        self.assertIsNone(w.reason)
        self.assertEqual(w.observed.last, ("codex",))
        self.assertEqual((w.observed.gap, w.observed.exclusive), (30, 30))
        self.assertEqual(w.replayed.last, ("agy",))
        self.assertEqual((w.replayed.gap, w.replayed.exclusive), (20, 20))
        self.assertEqual(w.replayed.reconcile_at - w.observed.reconcile_at, -30)
        self.assertEqual(w.inputs, ("agy", "claude", "codex"))

    def test_replay_takes_the_repo_childs_timeout(self):
        # codex's repo child timed out 800 s after its diff child: 160 + 800 = 960.
        row = run_row(90, reviewer("claude", 100), reviewer("codex", 160))
        w = tw.pair_wait(
            pair(diff_end=1000.0, repo_end=1800.0, repo="timed-out"), "codex",
            self.rows(row),
        )  # fmt: skip
        self.assertFalse(w.observed.timeout)
        self.assertTrue(w.replayed.timeout)
        self.assertEqual((w.replayed.gap, w.replayed.exclusive), (860, 860))

    def test_replay_clears_an_observed_timeout_when_the_repo_child_ran(self):
        # codex timed out at 1000; its repo child ran and ended 900 s before
        # its diff child: 1000 - 900 = 100, tied with claude -> joint last.
        row = run_row(90, reviewer("claude", 100), reviewer("codex", 1000, "timed-out"))
        w = tw.pair_wait(pair(diff_end=1000.0, repo_end=100.0), "codex", self.rows(row))
        self.assertTrue(w.observed.timeout)
        self.assertFalse(w.replayed.timeout)
        self.assertEqual(w.replayed.last, ("claude", "codex"))

    def test_reasons_a_pair_is_not_analysed(self):
        row = run_row(90, reviewer("claude", 100), reviewer("codex", 160))
        rows = self.rows(row)
        self.assertEqual(
            tw.pair_wait(pair(run_id="r9"), "codex", rows).reason, tw.NO_ROW
        )
        self.assertEqual(tw.pair_wait(pair("agy"), "agy", rows).reason, tw.NO_TARGET)
        self.assertEqual(
            tw.pair_wait(pair(repo="launched"), "codex", rows).reason, tw.REPO_OPEN
        )
        self.assertEqual(
            tw.pair_wait(pair(diff_end=None), "codex", rows).reason, tw.NO_DIFF_END
        )
        self.assertEqual(
            tw.pair_wait(pair(repo_end=None, repo="failed"), "codex", rows).reason,
            tw.NO_REPO_END,
        )


class SummaryTests(unittest.TestCase):
    def test_per_input_waits_counting_zero_when_another_is_last(self):
        # Three codex pairs, observed:
        #   r1: claude 100, codex 160, prereqs 90  -> codex last, gap 60, excl 60
        #   r2: claude 100, codex 140, prereqs 90  -> codex last, gap 40, excl 40
        #   r3: claude 200, codex 150, prereqs 90  -> claude last, gap 50, excl 50
        # Replayed (codex's repo child +30 s): codex 190, 170, 180.
        #   r1: codex last, gap 90, excl 90; r2: codex last, gap 70, excl 70;
        #   r3: claude last, gap 20, excl 20.
        # Observed codex: 3 runs, last 2, gaps [60, 40], exclusive [60, 40, 0].
        # Observed claude: 3 runs, last 1, gaps [50], exclusive [0, 0, 50].
        # Reconciliation shift: r1 +30, r2 +30, r3 0.
        rows = {}
        pairs = []
        for run_id, claude_at, codex_at in (("r1", 100, 160), ("r2", 100, 140),
                                            ("r3", 200, 150)):  # fmt: skip
            row = run_row(90, reviewer("claude", claude_at),
                          reviewer("codex", codex_at), run_id=run_id)  # fmt: skip
            rows[("h1", run_id)] = row
            pairs.append(pair(diff_end=1000.0, repo_end=1030.0, run_id=run_id))
        pairs.append(pair(run_id="r9"))  # no run row
        s = tw.summarize([tw.pair_wait(p, "codex", rows) for p in pairs])
        self.assertEqual((s.pairs, s.analysed), (4, 3))
        self.assertEqual(dict(s.not_analysed), {tw.NO_ROW: 1})
        codex, claude = s.observed.inputs["codex"], s.observed.inputs["claude"]
        self.assertEqual((codex.runs, codex.last, codex.unique_last), (3, 2, 2))
        self.assertEqual(codex.gaps, [60, 40])
        self.assertEqual(codex.exclusive, [60, 40, 0])
        self.assertEqual(
            (claude.last, claude.gaps, claude.exclusive), (1, [50], [0, 0, 50])
        )
        replayed = s.replayed.inputs["codex"]
        self.assertEqual((replayed.gaps, replayed.exclusive), ([90, 70], [90, 70, 0]))
        self.assertEqual(s.replayed.inputs["claude"].exclusive, [0, 0, 20])
        self.assertEqual(s.changed_last, 0)
        self.assertEqual(s.reconcile_shift, [30, 30, 0])

    def test_replay_subtracts_whole_second_finishes(self):
        # diff ends 100.9 and is saved as 100; repo ends 101.1, second 101.
        # Replayed at 100 + (101 - 100) = 101: one second later, not zero.
        rows = {("h1", "r1"): run_row(80, reviewer("claude", 90),
                                      reviewer("codex", 100))}  # fmt: skip
        w = tw.pair_wait(pair(diff_end=100.9, repo_end=101.1), "codex", rows)
        self.assertEqual((w.observed.reconcile_at, w.replayed.reconcile_at), (100, 101))

    def test_timeout_waits_are_kept_out_of_the_per_input_waits(self):
        rows = {("h1", "r1"): run_row(90, reviewer("claude", 100),
                                      reviewer("codex", 1000, "timed-out"))}  # fmt: skip
        s = tw.summarize([tw.pair_wait(pair(), "codex", rows)])
        self.assertEqual(s.observed.inputs, {})
        self.assertEqual(dict(s.observed.timeouts), {"codex": 1})
        self.assertEqual(s.observed.timeout_exclusive, [900])


class LedgerTests(unittest.TestCase):
    def test_a_row_with_readiness_wins_over_a_synced_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            synced = Path(tmp) / "synced.jsonl"
            local = Path(tmp) / "local.jsonl"
            bare = {"type": "run", "schema": 1, "run_id": "r1", "host": "h1",
                    "reviewers": [{"name": "claude", "disposition": "ran"}]}  # fmt: skip
            full = run_row(90, reviewer("claude", 100), reviewer("codex", 160))
            synced.write_text(json.dumps(bare) + "\n{torn\n")
            local.write_text(
                json.dumps(full) + "\n" + json.dumps({"type": "finding"}) + "\n"
            )
            got = tw.read_run_rows([synced, local])
        self.assertEqual((got.files, got.skipped), (2, 1))
        self.assertIn("prereqs_ready_at", got.rows[("h1", "r1")])

    def test_a_row_with_only_run_timing_wins_over_a_synced_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            synced = Path(tmp) / "synced.jsonl"
            local = Path(tmp) / "local.jsonl"
            bare = {"type": "run", "schema": 1, "run_id": "r1", "host": "h1",
                    "reviewers": [{"name": "claude", "disposition": "ran"}]}  # fmt: skip
            timed = dict(bare, invoked_at=100, reconciled_at=400)
            synced.write_text(json.dumps(bare) + "\n")
            local.write_text(json.dumps(timed) + "\n")
            got = tw.read_run_rows([synced, local])
        self.assertEqual(got.rows[("h1", "r1")].get("invoked_at"), 100)

    def test_the_original_wins_over_a_synced_copy_with_readiness(self):
        # The sync carries the readiness stamps but not the run timing or pr.
        synced = run_row(90, reviewer("claude", 100), reviewer("codex", 160))
        original = dict(synced, pr=7, invoked_at=80, reconciled_at=400)
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.jsonl", Path(tmp) / "b.jsonl"
            a.write_text(json.dumps(synced) + "\n")
            b.write_text(json.dumps(original) + "\n")
            for order in ([a, b], [b, a]):
                got = tw.read_run_rows(order)
                self.assertEqual(got.rows[("h1", "r1")], original)


if __name__ == "__main__":
    unittest.main()
