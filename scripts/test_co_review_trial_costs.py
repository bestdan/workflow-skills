#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's cost outcomes
(scripts/co-review-trial/costs.py). Every expected number is computed by hand
in the test's docstring. co-review-stats.py --trial's rendering of them is
tested in scripts/test_co_review_trial_records.py, beside the rest of that
report.
"""

import importlib.util
import sys
import unittest
from fractions import Fraction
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


tc = _load("co_review_trial_costs", ROOT / "scripts" / "co-review-trial" / "costs.py")
an = tc._analysis()
DRAWS, SEED = 200, an.BOOTSTRAP_SEED


def child(disposition: str = "ran", **data: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"condition": "", "disposition": disposition}
    if data:
        out["data"] = data
    return out


def pair(
    diff: Dict[str, Any], repo: Dict[str, Any], run_id: str = "r"
) -> Dict[str, Any]:
    return {
        "pair_key": {"trial_version": "v", "host": "h", "run_id": run_id,
                     "reviewer": "codex"},
        "children": {"diff": diff, "repo": repo},
    }  # fmt: skip


def timed(elapsed: Optional[float], prep: Optional[float] = None,
          dispatch: Optional[float] = None, disposition: str = "ran") -> Dict[str, Any]:  # fmt: skip
    data: Dict[str, Any] = {}
    for key, value in (
        ("elapsed_s", elapsed),
        ("prep_s", prep),
        ("dispatch_s", dispatch),
    ):
        if value is not None:
            data[key] = value
    return child(disposition, **data)


def usage(status: Optional[str], inp: Any = None, cached: Any = None,
          out: Any = None, disposition: str = "ran") -> Dict[str, Any]:  # fmt: skip
    if status is None:
        return child(disposition, elapsed_s=1.0)
    return child(disposition, usage=status, input_tokens=inp,
                 cached_input_tokens=cached, output_tokens=out)  # fmt: skip


def elapsed_pairs():
    """P1 both ran; P2 repo timed out; P3 diff ran with no elapsed_s
    (missing); P4 diff failed (no report) and repo has no prep_s; P5 diff not
    terminal."""
    return [
        pair(timed(100, 10, 80), timed(130, 20, 100), "p1"),
        pair(timed(200, 12, 170), timed(900, 15, 885, "timed-out"), "p2"),
        pair(timed(None, 11), timed(160, 30, 120), "p3"),
        pair(timed(50, 5, 40, "failed"), timed(150, None, 110), "p4"),
        pair(child("launched"), timed(300, 25, 260), "p5"),
    ]


class ByEffortTests(unittest.TestCase):
    def test_groups_keep_order_with_unknown_last(self):
        p = elapsed_pairs()
        got = tc.by_effort(p, ["low", None, "high", "low", None])
        self.assertEqual(
            got, [("high", [p[2]]), ("low", [p[0], p[3]]), (None, [p[1], p[4]])]
        )
        with self.assertRaises(ValueError):
            tc.by_effort(p, ["low"])


class ElapsedTests(unittest.TestCase):
    def test_per_arm_percentiles_cover_only_timed_children(self):
        """diff timed: p1 100, p2 200 -> median rank ceil(1) = 100, p90 rank
        ceil(1.8) = 2 -> 200; prep [10, 12]; dispatch [80, 170].
        repo timed: p1 130, p3 160, p4 150, p5 300 -> sorted [130, 150, 160,
        300], median rank 2 = 150, p90 rank ceil(3.6) = 4 = 300; prep [20,
        30, 25] (p4 has none) -> [20, 25, 30], median rank 2 = 25, p90 rank 3
        = 30; dispatch [100, 120, 110, 260] -> median 110, p90 260."""
        s = tc.elapsed_summary(elapsed_pairs(), DRAWS, SEED)
        d, r = s.arms["diff"], s.arms["repo"]
        self.assertEqual(
            (d.elapsed.n, d.elapsed.median, d.elapsed.p90), (2, 100.0, 200.0)
        )
        self.assertEqual((d.prep.median, d.prep.p90), (10.0, 12.0))
        self.assertEqual((d.dispatch.median, d.dispatch.p90), (80.0, 170.0))
        self.assertEqual(
            (r.elapsed.n, r.elapsed.median, r.elapsed.p90), (4, 150.0, 300.0)
        )
        self.assertEqual((r.prep.n, r.prep.median, r.prep.p90), (3, 25.0, 30.0))
        self.assertEqual((r.dispatch.median, r.dispatch.p90), (110.0, 260.0))

    def test_timeout_missing_timing_and_no_report_are_counted_apart(self):
        """diff: p3 missing, p4 no report, p5 not terminal; 4 terminal.
        repo: p2 timed out (its 900 s never reaches the percentiles); 5
        terminal."""
        s = tc.elapsed_summary(elapsed_pairs(), DRAWS, SEED)
        self.assertEqual(
            s.arms["diff"].apart,
            {"timed out": 0, "no report": 1, "missing": 1, "not terminal": 1},
        )
        self.assertEqual(s.arms["diff"].assignments, 4)
        self.assertEqual(
            s.arms["repo"].apart,
            {"timed out": 1, "no report": 0, "missing": 0, "not terminal": 0},
        )
        self.assertEqual(s.arms["repo"].assignments, 5)

    def test_within_pair_difference_uses_only_pairs_with_both_timed(self):
        """Only p1 has both children timed: 130 - 100 = +30, so every
        resample is [30] and the interval is [30, 30]."""
        s = tc.elapsed_summary(elapsed_pairs(), DRAWS, SEED)
        self.assertEqual((s.within_pair.n, s.within_pair.median), (1, 30.0))
        self.assertEqual(
            (s.within_pair_interval.lower, s.within_pair_interval.upper), (30.0, 30.0)
        )

    def test_no_timed_pair_leaves_the_interval_undefined(self):
        s = tc.elapsed_summary([pair(timed(None), timed(5))], DRAWS, SEED)
        self.assertEqual(s.within_pair.n, 0)
        self.assertIsNone(s.within_pair.median)
        self.assertFalse(s.within_pair_interval.defined)


def token_pairs():
    """q1 both reported; q2 diff verified zero, repo's cached input null; q3
    diff unknown; q4 repo has no usage at all and failed; q5 diff not
    terminal."""
    return [
        pair(
            usage("reported", 1000, 400, 200), usage("reported", 3000, 1000, 300), "q1"
        ),
        pair(usage("zero", 0, 0, 0), usage("reported", 2000, None, 100), "q2"),
        pair(usage("unknown"), usage("reported", 4000, 0, 500), "q3"),
        pair(usage("reported", 1200, 0, 260), usage(None, disposition="failed"), "q4"),
        pair(child("launched"), usage("reported", 1000, 0, 50), "q5"),
    ]


class TokenTests(unittest.TestCase):
    def test_partial_means_carry_their_coverage(self):
        """diff, 4 terminal: input known 1000, 0, 1200 -> 2200/3, 3 of 4;
        cached 400, 0, 0 -> 400/3; output 200, 0, 260 -> 460/3.
        repo, 5 terminal: input 3000, 2000, 4000, 1000 -> 2500, 4 of 5;
        cached 1000, 0, 0 (q2 null) -> 1000/3, 3 of 5; output 300, 100, 500,
        50 -> 950/4."""
        s = tc.token_summary(token_pairs(), DRAWS, SEED)
        d, r = s.arms["diff"], s.arms["repo"]
        self.assertEqual((d.assignments, d.reported, d.zero, d.unknown), (4, 2, 1, 1))
        self.assertEqual((r.assignments, r.reported, r.zero, r.unknown), (5, 4, 0, 1))
        m = d.means["input_tokens"]
        self.assertEqual((m.value, m.known, m.assignments, m.partial),
                         (Fraction(2200, 3), 3, 4, True))  # fmt: skip
        self.assertEqual(d.means["cached_input_tokens"].value, Fraction(400, 3))
        self.assertEqual(d.means["output_tokens"].value, Fraction(460, 3))
        self.assertEqual(r.means["input_tokens"].value, Fraction(2500))
        self.assertEqual(
            (r.means["input_tokens"].known, r.means["input_tokens"].assignments), (4, 5)
        )
        c = r.means["cached_input_tokens"]
        self.assertEqual((c.value, c.known, c.partial), (Fraction(1000, 3), 3, True))
        self.assertEqual(r.means["output_tokens"].value, Fraction(950, 4))

    def test_full_coverage_is_not_partial(self):
        s = tc.token_summary(
            [pair(usage("reported", 10, 0, 1), usage("zero", 0, 0, 0))], DRAWS, SEED
        )
        self.assertFalse(s.arms["diff"].means["input_tokens"].partial)
        self.assertFalse(s.arms["repo"].means["output_tokens"].partial)

    def test_paired_difference_and_reviewer_total(self):
        """Both input counts known in q1 (1000, 3000) and q2 (0, 2000):
        differences 2000, 2000 -> mean 2000, interval [2000, 2000]; totals
        4000, 2000 -> 3000. Output: q1 (200, 300), q2 (0, 100) -> difference
        100, total (500 + 100) / 2 = 300."""
        s = tc.token_summary(token_pairs(), DRAWS, SEED)
        i, o = s.paired["input_tokens"], s.paired["output_tokens"]
        self.assertEqual(
            (i.pairs, i.difference, i.total), (2, Fraction(2000), Fraction(3000))
        )
        self.assertEqual((i.interval.lower, i.interval.upper), (2000, 2000))
        self.assertEqual(
            (o.pairs, o.difference, o.total), (2, Fraction(100), Fraction(300))
        )

    def test_interval_is_drawn_from_the_analysis_resamples(self):
        """Differences 0 and 10: the interval is the analysis module's
        percentile interval of the mean over its own bootstrap_indices."""
        pairs = [
            pair(usage("reported", 5, 0, 0), usage("reported", 5, 0, 0), "a"),
            pair(usage("reported", 5, 0, 0), usage("reported", 15, 0, 0), "b"),
        ]
        got = tc.token_summary(pairs, DRAWS, SEED).paired["input_tokens"].interval
        diffs = [0, 10]
        want = an.percentile_interval([
            Fraction(sum(diffs[k] for k in draw), 2)
            for draw in an.bootstrap_indices(2, DRAWS, SEED)
        ])  # fmt: skip
        self.assertEqual((got.lower, got.upper), (want.lower, want.upper))
        self.assertEqual((got.lower, got.upper), (0, 10))

    def test_a_negative_or_boolean_count_is_unknown(self):
        c = usage("reported", -1, True, 3)
        self.assertIsNone(tc.token_count(c, "input_tokens"))
        self.assertIsNone(tc.token_count(c, "cached_input_tokens"))
        self.assertEqual(tc.token_count(c, "output_tokens"), 3)


class LiveTimeTests(unittest.TestCase):
    def test_spread_over_stamped_runs_with_the_rest_counted_apart(self):
        """p1 300 s, p2 120 s, p3 60 s; p4 has no row; p5 lacks
        reconciled_at; p6 reconciled before it was invoked. Over [60, 120,
        300]: median the ceil(1.5) = 2nd, 120; p90 the ceil(2.7) = 3rd, 300."""
        rows = {
            ("h", "p1"): {"invoked_at": 1000, "reconciled_at": 1300},
            ("h", "p2"): {"invoked_at": 0, "reconciled_at": 120.0},
            ("h", "p3"): {"invoked_at": 40, "reconciled_at": 100},
            ("h", "p5"): {"invoked_at": 40},
            ("h", "p6"): {"invoked_at": 100, "reconciled_at": 40},
        }
        pairs = [pair(child(), child(), f"p{i}") for i in range(1, 7)]
        got = tc.live_time(pairs, rows)
        self.assertEqual((got.pairs, got.spread.n), (6, 3))
        self.assertEqual((got.spread.median, got.spread.p90), (120.0, 300.0))
        self.assertEqual(got.apart, {"run row not found": 1, "not stamped": 2})


class GradingCostTests(unittest.TestCase):
    @staticmethod
    def usage(enrolled: int, *counts: Optional[int]) -> Dict[str, Any]:
        return dict(zip(tc.GRADING_FIELDS, counts), enrolled=enrolled)

    def test_each_pair_takes_an_equal_share_of_its_grading(self):
        """g1 (2 enrolled): grader 9000/1000, matcher 2000/400 -> a share of
        4500/500 and 1000/200 for each of its two pairs. g2 (1 enrolled):
        grader 3000/300, matcher 0/0. Over the three known pairs: grader
        input (4500 + 4500 + 3000) / 3 = 4000; input in total (5500 + 5500 +
        3000) / 3 = 14000/3; output (700 + 700 + 300) / 3 = 1700/3. A pair
        with no grading, and one whose grader count is unknown, are not
        known."""
        g1 = self.usage(2, 9000, 1000, 2000, 400)
        g2 = self.usage(1, 3000, 300, 0, 0)
        unknown = self.usage(1, None, 300, 0, 0)
        got = tc.grading_cost([g1, g1, g2, None, unknown])
        self.assertEqual((got.pairs, got.known), (5, 3))
        self.assertEqual(got.means["grader_input_tokens"], 4000)
        self.assertEqual(got.input, Fraction(14000, 3))
        self.assertEqual(got.output, Fraction(1700, 3))

    def test_no_known_pair_leaves_the_means_undefined(self):
        got = tc.grading_cost([None, self.usage(0, 1, 1, 1, 1)])
        self.assertEqual((got.pairs, got.known, got.input), (2, 0, None))


if __name__ == "__main__":
    unittest.main()
