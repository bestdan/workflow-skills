#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's statistics
(scripts/co-review-trial/analysis.py).

Pure functions on in-memory records: no files, network or clock. Expected
values are computed by hand in the comments or copied from the published
source they cite, never derived from the implementation.
"""

import importlib.util
import sys
import unittest
from collections import Counter
from fractions import Fraction as F
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_analysis", ROOT / "scripts" / "co-review-trial" / "analysis.py"
)
assert _SPEC is not None and _SPEC.loader is not None
an = importlib.util.module_from_spec(_SPEC)
# dataclasses resolve a class's module through sys.modules.
sys.modules[_SPEC.name] = an
_SPEC.loader.exec_module(an)

REVIEWER = "codex"


def child(*grades, outcome="ok", reason=None, terminal=True):
    return an.Child(tuple(grades), outcome, reason, terminal)


def pair(pid, diff, repo, reviewer=REVIEWER):
    return an.Pair(str(pid), reviewer, diff, repo)


# The six-pair fixture. Figures, by hand:
#
#   pair  diff child                    repo child
#   p1    high, wrong                   high, high
#   p2    wrong, not-applicable         high
#   p3    (empty run, ok)               FAILED "setup", no output
#   p4    high                          wrong, high, out-of-scope
#   p5    TIMED_OUT "deadline", none    high
#   p6    wrong                         (empty run, ok)
#
#   diff: grades 2+2+0+1+0+1 = 6, wrong 1+1+1 (p1,p2,p6) = 3, high 1+1 (p1,p4) = 2,
#         failures 1 (p5). primary 3/6 = 1/2, yield 2/6 = 1/3, failure rate 1/6.
#   repo: grades 2+1+0+3+1+0 = 7, wrong 1 (p4), high 2+1+1+1 (p1,p2,p4,p5) = 5,
#         failures 1 (p3). primary 1/7, yield 5/6, failure rate 1/6.
#   repo - diff: primary 1/7 - 1/2 = -5/14, yield 5/6 - 1/3 = 1/2, failure 0.
#   failure table: p3 repo-only, p5 diff-only, the other four neither.
P3_REPO = child(outcome="failed", reason="setup")
SIX = [
    pair(1, child("high", "wrong"), child("high", "high")),
    pair(2, child("wrong", "not-applicable"), child("high")),
    pair(3, child(), P3_REPO),
    pair(4, child("high"), child("wrong", "high", "out-of-scope")),
    pair(5, child(outcome="timed_out", reason="deadline"), child("high")),
    pair(6, child("wrong"), child()),
]


class RecordTests(unittest.TestCase):
    def test_pair_from_dict(self):
        p = an.pair_from_dict(
            {
                "pair_id": "a",
                "reviewer": "agy",
                "diff": {
                    "grades": ["high"],
                    "outcome": "ok",
                    "reason": None,
                    "terminal": True,
                },
                "repo": {
                    "grades": [],
                    "outcome": "no_result",
                    "reason": "empty output",
                    "terminal": True,
                },
            }
        )
        self.assertEqual(p.diff.grades, ("high",))
        self.assertTrue(p.repo.failed)
        self.assertEqual(p.reviewer, "agy")

    def test_pair_from_dict_rejects_bad_input(self):
        good_child: dict = {
            "grades": [],
            "outcome": "ok",
            "reason": None,
            "terminal": True,
        }

        def mk(**child_over):
            return {
                "pair_id": "a",
                "reviewer": "agy",
                "diff": dict(good_child),
                "repo": dict(good_child, **child_over),
            }

        bad = [
            mk(outcome="crashed", reason="x"),  # unknown outcome
            mk(outcome="failed"),  # failure with no reason
            mk(outcome="failed", reason="  "),  # blank reason
            mk(terminal=1),  # not a bool
            mk(grades="high"),  # not a list
            mk(grades=[""]),  # empty label
            mk(extra=1),  # unknown key
            dict(mk(), extra=1),
            {k: v for k, v in mk().items() if k != "reviewer"},
            dict(mk(), pair_id=""),
            [],
        ]
        for data in bad:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    an.pair_from_dict(data)

    def test_group_by_reviewer(self):
        pairs = [
            pair(1, child(), child(), "codex"),
            pair(2, child(), child(), "agy"),
            pair(3, child(), child(), "codex"),
        ]
        groups = an.group_by_reviewer(pairs)
        self.assertEqual(list(groups), ["agy", "codex"])
        self.assertEqual([p.pair_id for p in groups["codex"]], ["1", "3"])


class MetricsTests(unittest.TestCase):
    def test_six_pair_fixture(self):
        d = an.arm_metrics(SIX, "diff")
        r = an.arm_metrics(SIX, "repo")
        self.assertEqual(
            (d.assignments, d.grades, d.wrong, d.high, d.failures), (6, 6, 3, 2, 1)
        )
        self.assertEqual(
            (d.primary, d.useful_yield, d.failure_rate), (F(1, 2), F(1, 3), F(1, 6))
        )
        self.assertEqual(
            (r.assignments, r.grades, r.wrong, r.high, r.failures), (6, 7, 1, 5, 1)
        )
        self.assertEqual(
            (r.primary, r.useful_yield, r.failure_rate), (F(1, 7), F(5, 6), F(1, 6))
        )
        self.assertEqual(d.failure_reasons, Counter({("timed_out", "deadline"): 1}))
        self.assertEqual(r.failure_reasons, Counter({("failed", "setup"): 1}))
        self.assertEqual((d.nonterminal, r.nonterminal), (0, 0))
        c = an.contrasts(SIX)
        self.assertEqual(
            (c.primary, c.useful_yield, c.failure_rate), (F(-5, 14), F(1, 2), F(0))
        )
        self.assertEqual(an.failure_table(SIX), an.FailureTable(4, 1, 1, 0))

    def test_failed_child_without_output(self):
        # p3's repo child: one failure, zero findings, no primary (0 grades).
        m = an.arm_metrics([SIX[2]], "repo")
        self.assertEqual((m.failures, m.grades, m.wrong, m.high), (1, 0, 0, 0))
        self.assertIsNone(m.primary)
        self.assertEqual(m.useful_yield, F(0))
        self.assertEqual(m.failure_rate, F(1))

    def test_failed_child_with_grades_counts_them(self):
        p = pair(
            1,
            child("wrong"),
            child("wrong", "high", outcome="abandoned", reason="lost"),
        )
        m = an.arm_metrics([p], "repo")
        self.assertEqual((m.grades, m.wrong, m.high, m.failures), (2, 1, 1, 1))

    def test_undefined_contrasts_and_nonterminal(self):
        self.assertEqual(an.contrasts([]), an.Contrasts(None, None, None))
        # repo has no grades: its primary is undefined, so is the contrast.
        p = pair(1, child("wrong"), child(terminal=False))
        self.assertIsNone(an.contrasts([p]).primary)
        self.assertEqual(an.arm_metrics([p], "repo").nonterminal, 1)


class BootstrapTests(unittest.TestCase):
    def test_indices_reproducible(self):
        a = an.bootstrap_indices(6, 200, an.BOOTSTRAP_SEED)
        b = an.bootstrap_indices(6, 200, an.BOOTSTRAP_SEED)
        c = an.bootstrap_indices(6, 200, an.BOOTSTRAP_SEED + 1)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertEqual(len(a), 200)
        self.assertTrue(all(len(d) == 6 and all(0 <= i < 6 for i in d) for d in a))
        with self.assertRaises(ValueError):
            an.bootstrap_indices(0)

    def test_intervals_reproducible_and_match_generic_path(self):
        one = an.bootstrap_intervals(SIX)
        two = an.bootstrap_intervals(SIX)
        self.assertEqual(one, two)
        self.assertEqual((one.draws, one.seed), (10_000, 20261206))
        # The built-in intervals equal the generic statistic path over the
        # exposed draws.
        idx = an.bootstrap_indices(len(SIX))
        for name, stat in (
            ("primary", an.primary_difference),
            ("useful_yield", an.yield_difference),
            ("failure_rate", an.failure_difference),
        ):
            values = an.bootstrap_statistic(SIX, stat, idx)
            self.assertEqual(getattr(one, name), an.percentile_interval(values))

    def test_identical_arms_straddle_zero(self):
        # Each pair's repo child equals its diff child; pairs vary. Every
        # child has a grade, so no draw can lose the primary's denominator.
        # Every resample's contrast is then exactly 0, so the interval must be
        # exactly [0, 0]: the straddle check alone would pass trivially.
        kids = [
            child("high", "wrong"),
            child("wrong"),
            child("not-applicable"),
            child("high", "high", "not-applicable"),
            child("out-of-scope", outcome="failed", reason="setup"),
            child("wrong", "wrong", "high"),
            child("high"),
        ]
        pairs = [pair(i, k, k) for i, k in enumerate(kids)]
        b = an.bootstrap_intervals(pairs)
        for iv in (b.primary, b.useful_yield, b.failure_rate):
            self.assertTrue(iv.defined)
            self.assertLessEqual(iv.lower, 0)
            self.assertGreaterEqual(iv.upper, 0)
            self.assertEqual((iv.lower, iv.upper), (0, 0))

    def test_vanishing_denominator_flags_interval(self):
        # Only p1's repo child has grades; a draw without p1 has no repo
        # denominator. Count those draws by hand from the exposed indices.
        pairs = [
            pair(1, child("wrong"), child("high")),
            pair(2, child("wrong"), child()),
            pair(3, child("high"), child()),
        ]
        idx = an.bootstrap_indices(3)
        expected = sum(1 for d in idx if 0 not in d)
        self.assertGreater(expected, 0)
        b = an.bootstrap_intervals(pairs)
        self.assertFalse(b.primary.defined)
        self.assertIsNone(b.primary.lower)
        self.assertEqual(b.primary.undefined_draws, expected)
        self.assertTrue(b.useful_yield.defined)

    def test_zero_pairs_undefined(self):
        b = an.bootstrap_intervals([])
        for iv in (b.primary, b.useful_yield, b.failure_rate):
            self.assertFalse(iv.defined)
            self.assertEqual(iv.draws, 0)

    def test_nearest_rank_percentiles(self):
        # B = 10,000: the 250th and 9,750th smallest, exactly.
        values = [F(v) for v in range(10_000, 0, -1)]
        iv = an.percentile_interval(values)
        self.assertEqual((iv.lower, iv.upper), (250, 9750))
        self.assertFalse(an.percentile_interval([]).defined)


HIGH, LOW = ("m1", "high"), ("m1", "low")  # two strata: one model, two efforts
OTHER = ("m2", "high")


def cohort(*groups):
    """(pairs, strata) from (stratum, n, diff child, repo child) groups. Pair
    ids are <group>.<position>."""
    pairs, strata = [], {}
    for g, (key, n, diff, repo) in enumerate(groups):
        for i in range(n):
            pairs.append(pair(f"{g}.{i}", diff, repo))
            strata[f"{g}.{i}"] = key
    return pairs, strata


class StratifiedPrimaryTests(unittest.TestCase):
    def test_one_stratum_equals_the_pooled_primary_at_any_size(self):
        # SIX is under STRATUM_MIN_PAIRS, SIX three times over (18) is not, and
        # GAPPY has undefined draws. Known or unknown, one stratum changes
        # nothing.
        eighteen = [
            pair(f"{k}.{p.pair_id}", p.diff, p.repo) for k in range(3) for p in SIX
        ]
        gappy = [
            pair(1, child("wrong"), child("high")),
            pair(2, child("wrong"), child()),
            pair(3, child("high"), child()),
        ]
        for pairs in (SIX, eighteen, gappy):
            for key in (HIGH, None):
                with self.subTest(n=len(pairs), key=key):
                    got = an.stratified_primary(
                        pairs, {p.pair_id: key for p in pairs}, draws=500
                    )
                    old = an.bootstrap_intervals(pairs, draws=500).primary
                    self.assertEqual(got.point, an.contrasts(pairs).primary)
                    self.assertEqual(got.interval, old)
                    self.assertEqual(got.dropped_draws, old.undefined_draws)
                    self.assertEqual((len(got.kept), got.left_out), (1, ()))
                    self.assertIsNone(got.residual)
        self.assertEqual(an.stratified_primary(SIX, {}, draws=500).point, F(-5, 14))

    def test_one_stratum_draws_equal_bootstrap_indices(self):
        for n in (6, 18):
            self.assertEqual(
                [draw[0] for draw in an.stratified_indices([n], 200)],
                an.bootstrap_indices(n, 200),
            )

    def test_indices_differ_between_equal_strata_and_leave_none_empty(self):
        for a, b, c in an.stratified_indices([15, 15, 20], 2_000):
            self.assertNotEqual(a, b)
            self.assertEqual((len(a), len(b), len(c)), (15, 15, 20))
            self.assertTrue(all(0 <= i < 15 for i in a + b))
            self.assertTrue(all(0 <= i < 20 for i in c))
        for sizes, draws in (([], 1), ([3, 0], 1), ([3], 0)):
            with self.assertRaises(ValueError):
                an.stratified_indices(sizes, draws)

    def test_model_mix_alone_does_not_move_the_primary(self):
        # HIGH is wrong in both arms, LOW right in both, so both differences
        # are 0; but repo access triples HIGH's findings. Pooled: diff 15/30,
        # repo 45/60, +1/4. Stratified: 0, in every draw too.
        pairs, strata = cohort(
            (HIGH, 15, child("wrong"), child("wrong", "wrong", "wrong")),
            (LOW, 15, child("high"), child("high")),
        )
        self.assertEqual(an.contrasts(pairs).primary, F(1, 4))
        got = an.stratified_primary(pairs, strata, draws=200)
        self.assertEqual(got.point, 0)
        self.assertEqual(got.interval, an.Interval(F(0), F(0), 200, 0))

    def test_small_strata_merge_into_a_residual(self):
        # 15 LOW pairs at 0; 14 HIGH at +1 and 6 unknown at 0, both under 15,
        # merge into a residual of 20. Its arms are pooled: diff 0/20, repo
        # 14/20, +7/10. Weighted: (15 * 0 + 20 * 7/10) / 35 = 14/35 = 2/5.
        pairs, strata = cohort(
            (HIGH, 14, child("high"), child("wrong")),
            (None, 6, child("high"), child("high")),
            (LOW, 15, child("high"), child("high")),
        )
        got = an.stratified_primary(pairs, strata, draws=50)
        self.assertEqual([s.label for s in got.kept], ["m1 / low", "residual"])
        self.assertEqual([s.pairs for s in got.kept], [15, 20])
        self.assertEqual(got.left_out, ())
        self.assertEqual(got.point, F(2, 5))
        self.assertEqual(got.residual_share, F(20, 35))
        self.assertEqual(
            got.residual_models,
            (
                an.StratumCounts("m1 / high", 14, 14, 0, 14, 14),
                an.StratumCounts("unknown", 6, 6, 0, 6, 0),
            ),
        )

    def test_a_small_residual_is_left_out(self):
        # A 14-pair stratum beside a 15-pair one is a residual under 15: the
        # estimate and the draws are the 15-pair stratum's alone.
        kids = [child("wrong"), child("high"), child("high", "wrong")]
        big = [pair(f"b{i}", kids[i % 3], kids[i % 2]) for i in range(15)]
        small, strata = cohort((HIGH, 14, child("high"), child("wrong")))
        strata.update({p.pair_id: LOW for p in big})
        got = an.stratified_primary(small + big, strata, draws=300)
        self.assertEqual(got.point, an.contrasts(big).primary)
        self.assertEqual(got.interval, an.bootstrap_intervals(big, draws=300).primary)
        self.assertEqual(
            got.left_out, (an.StratumCounts("residual", 14, 14, 0, 14, 14),)
        )
        self.assertIs(got.residual, got.left_out[0])
        self.assertEqual(got.dropped_draws, 0)

    def test_no_primary_when_a_mixed_cohort_is_under_fifteen(self):
        pairs, strata = cohort(
            (HIGH, 8, child("high"), child("wrong")),
            (LOW, 6, child("high"), child("wrong")),
        )
        got = an.stratified_primary(pairs, strata, draws=50)
        self.assertIsNone(got.point)
        self.assertEqual(got.interval, an.Interval(None, None, 50, 50))
        self.assertEqual((got.kept, got.dropped_draws), ((), 50))
        rep = an.reviewer_report(REVIEWER, pairs, draws=50, strata=strata)
        self.assertTrue(rep.bootstrap.primary.defined)
        self.assertEqual(rep.decision.verdict, "undefined")

    def test_a_stratum_with_no_grades_in_an_arm_is_left_out(self):
        # HIGH's repo arm has no grades. LOW alone gives +1, in every draw.
        pairs, strata = cohort(
            (HIGH, 20, child("wrong", "high"), child()),
            (LOW, 15, child("high"), child("wrong")),
        )
        got = an.stratified_primary(pairs, strata, draws=50)
        self.assertEqual(got.point, 1)
        self.assertEqual(got.interval, an.Interval(F(1), F(1), 50, 0))
        self.assertEqual(
            got.left_out, (an.StratumCounts("m1 / high", 20, 40, 20, 0, 0),)
        )
        self.assertIsNone(got.residual)
        self.assertEqual(got.dropped_draws, 0)

    def test_a_draw_drops_a_stratum_and_renormalises(self):
        # Only HIGH's first pair has a repo grade, so HIGH (-1) drops out of a
        # draw without it. LOW is +1. A draw is 0 with HIGH and, reweighted, 1
        # without it (1/2 if the weights were not renormalised).
        pairs, strata = cohort(
            (HIGH, 1, child("wrong"), child("high")),
            (HIGH, 14, child("wrong"), child()),
            (LOW, 15, child("high"), child("wrong")),
        )
        expected = sum(0 not in d[0] for d in an.stratified_indices([15, 15], 400))
        self.assertGreater(expected, 10)  # over 1/40 of the draws
        got = an.stratified_primary(pairs, strata, draws=400)
        self.assertEqual(got.point, 0)
        self.assertEqual(got.dropped_draws, expected)
        self.assertEqual(got.interval, an.Interval(F(0), F(1), 400, 0))

    def test_a_draw_that_drops_every_stratum_is_undefined(self):
        one, none = child("high"), child()
        pairs, strata = cohort(
            (HIGH, 1, one, one), (HIGH, 14, one, none),
            (OTHER, 1, one, one), (OTHER, 14, one, none),
        )  # fmt: skip
        gone = [
            [0 not in stratum for stratum in draw]
            for draw in an.stratified_indices([15, 15], 400)
        ]
        got = an.stratified_primary(pairs, strata, draws=400)
        self.assertGreater(sum(map(all, gone)), 0)
        self.assertEqual(
            got.interval, an.Interval(None, None, 400, sum(map(all, gone)))
        )
        self.assertEqual(got.dropped_draws, sum(map(any, gone)))

    def test_a_lone_stratum_with_no_grades_in_an_arm(self):
        pairs, strata = cohort((HIGH, 15, child("wrong"), child()))
        got = an.stratified_primary(pairs, strata, draws=50)
        self.assertIsNone(got.point)
        self.assertEqual(got.interval, an.bootstrap_intervals(pairs, 50).primary)
        self.assertEqual(got.interval.undefined_draws, 50)
        self.assertEqual(got.left_out[0].pairs, 15)

    def test_no_pairs(self):
        got = an.stratified_primary([], {"p": HIGH})
        self.assertIsNone(got.point)
        self.assertEqual(got.interval, an.UNDEFINED_NO_PAIRS)
        self.assertEqual((got.dropped_draws, got.residual_share), (0, 0))


class SecondaryCellTests(unittest.TestCase):
    def test_a_cell_is_the_primary_of_its_own_pairs(self):
        # Grader g1 has 15 HIGH, 10 LOW and 5 OTHER pairs: HIGH (0) and a
        # residual of 15 (diff 0/15, repo 10/15) average to 1/3. g2 has two
        # strata of 10, both small: one residual, the whole cell. g3 has 14.
        same, worse = (child("wrong"), child("wrong")), (child("high"), child("wrong"))
        right = (child("high"), child("high"))
        pairs, strata = cohort(
            (HIGH, 15, *same), (LOW, 10, *worse), (OTHER, 5, *right),
            (HIGH, 10, *worse), (LOW, 10, *worse), (OTHER, 14, *right),
            (OTHER, 15, *right),
        )  # fmt: skip
        names = ["g1"] * 30 + ["g2"] * 20 + ["g3"] * 14 + [None] * 15
        graders = {p.pair_id: g for p, g in zip(pairs, names)}
        cells = an.secondary_cells(pairs, graders, strata, draws=50)
        self.assertEqual(
            [(c.label, c.pairs) for c in cells],
            [("g1", 30), ("g2", 20), ("g3", 14), ("unknown", 15)],
        )
        g1, g2, g3, unknown = (c.estimate for c in cells)
        self.assertEqual(g1, an.stratified_primary(pairs[:30], strata, 50))
        self.assertEqual(g1.point, F(1, 3))
        self.assertEqual([s.pairs for s in g1.kept], [15, 15])
        self.assertEqual(g1.residual_share, F(1, 2))
        self.assertEqual([s.label for s in g2.kept], ["residual"])
        self.assertEqual((g2.point, g2.residual_share), (1, 1))
        self.assertIsNone(g3)
        self.assertEqual(unknown.point, 0)

    def test_a_whole_cohort_cell_reuses_the_given_primary(self):
        pairs, strata = cohort((HIGH, 15, child("high"), child("wrong")))
        whole = an.stratified_primary(pairs, strata, 50)
        by_stratum = an.secondary_cells(pairs, strata, strata, 50, whole=whole)
        self.assertIs(by_stratum[0].estimate, whole)
        self.assertEqual(by_stratum[0].label, "m1 / high")
        self.assertEqual(by_stratum, an.secondary_cells(pairs, strata, strata, 50))


# Newcombe RG. Improved confidence intervals for the difference between
# binomial proportions based on paired data. Statistics in Medicine
# 1998;17:2635-2650. Table III, pp. 2641-2642, method 10 rows: (e, f, g, h)
# -> printed (lower, upper). Copied from the paper; never computed here.
TABLE_III_METHOD_10 = [
    ((36, 12, 2, 0), (0.0569, 0.3404)),
    ((20, 12, 2, 16), (0.0562, 0.3292)),
    ((18, 12, 2, 18), (0.0562, 0.3290)),
    ((36, 14, 0, 0), (0.1528, 0.4167)),
    ((35, 14, 0, 1), (0.1461, 0.4175)),
    ((18, 14, 0, 18), (0.1441, 0.3963)),
    ((2, 97, 1, 0), (0.8721, 0.9854)),
    ((1, 97, 1, 1), (0.8736, 0.9850)),
    ((0, 29, 1, 0), (0.6666, 0.9882)),
    ((2, 98, 0, 0), (0.9178, 0.9945)),
    ((1, 98, 0, 1), (0.9171, 0.9916)),
    ((0, 30, 0, 0), (0.8395, 1.0)),
    ((54, 0, 0, 0), (-0.0664, 0.0664)),
    ((53, 0, 0, 1), (-0.0729, 0.0729)),
    ((30, 0, 0, 24), (-0.0358, 0.0358)),
    ((29, 0, 0, 25), (-0.0354, 0.0354)),
    ((28, 0, 0, 26), (-0.0352, 0.0352)),
    ((27, 0, 0, 27), (-0.0351, 0.0351)),
]
TOL = 0.0005  # agree to 3 decimal places with the printed 4-decimal values


class NewcombeTests(unittest.TestCase):
    def test_table_iii(self):
        for (e, f, g, h), (lo, hi) in TABLE_III_METHOD_10:
            with self.subTest(row=(e, f, g, h)):
                got = an.newcombe_paired_interval(e, f, g, h)
                assert got is not None
                self.assertLessEqual(abs(got[0] - lo), TOL)
                self.assertLessEqual(abs(got[1] - hi), TOL)

    def test_from_pairs_maps_repo_to_first(self):
        # Row (20, 12, 2, 16): e = both, f = repo_only, g = diff_only, h = neither.
        ok, bad = child(), child(outcome="failed", reason="setup")
        pairs = (
            [pair(f"b{i}", bad, bad) for i in range(20)]
            + [pair(f"r{i}", ok, bad) for i in range(12)]
            + [pair(f"d{i}", bad, ok) for i in range(2)]
            + [pair(f"n{i}", ok, ok) for i in range(16)]
        )
        table = an.failure_table(pairs)
        self.assertEqual(
            table, an.FailureTable(neither=16, diff_only=2, repo_only=12, both=20)
        )
        got = an.failure_difference_interval(table)
        assert got is not None
        self.assertLessEqual(abs(got[0] - 0.0562), TOL)
        self.assertLessEqual(abs(got[1] - 0.3292), TOL)

    def test_empty_and_bad_input(self):
        self.assertIsNone(an.newcombe_paired_interval(0, 0, 0, 0))
        self.assertIsNone(an.failure_difference_interval(an.failure_table([])))
        with self.assertRaises(ValueError):
            an.newcombe_paired_interval(-1, 0, 0, 1)


def iv(lo, hi):
    return an.Interval(F(lo), F(hi), 10_000, 0)


UNDEF = an.Interval(None, None, 10_000, 3)
# A qualifying baseline; each test moves one input across its threshold.
P_OK = iv(F(-3, 10), F(-1, 10))
Y_OK = iv(F(-1, 20), F(1, 5))


class DecisionTests(unittest.TestCase):
    def check(self, primary, yld, fail, verdict, cls=None, missing=False):
        d = an.decide(primary, yld, fail, missing)
        self.assertEqual((d.verdict, d.classification), (verdict, cls), d.reasons)
        if verdict == "qualify":
            self.assertEqual(d.reasons, ())
        else:
            self.assertTrue(d.reasons)

    def test_primary_upper_threshold(self):
        self.check(iv(F(-1, 5), F(-1, 1000)), Y_OK, F(0), "qualify")  # just below 0
        self.check(iv(F(-1, 5), F(0)), Y_OK, F(0), "retain", "inconclusive")  # at 0
        self.check(iv(F(-1, 10), F(1, 100)), Y_OK, F(0), "retain", "inconclusive")
        self.check(
            iv(F(0), F(1, 5)), Y_OK, F(0), "retain", "inconclusive"
        )  # lower at 0
        self.check(iv(F(1, 1000), F(1, 5)), Y_OK, F(0), "retain", "harm")  # lower > 0

    def test_yield_lower_threshold(self):
        self.check(P_OK, iv(F(-99, 1000), F(1, 5)), F(0), "qualify")  # just above -0.1
        self.check(
            P_OK, iv(F(-1, 10), F(1, 5)), F(0), "retain", "inconclusive"
        )  # at -0.1
        self.check(
            P_OK, iv(F(-1, 5), F(0)), F(0), "retain", "inconclusive"
        )  # upper at 0
        self.check(P_OK, iv(F(-1, 5), F(-1, 100)), F(0), "retain", "harm")  # upper < 0

    def test_failure_increase_threshold(self):
        self.check(P_OK, Y_OK, F(1, 20), "qualify")  # exactly 5 points
        self.check(P_OK, Y_OK, F(51, 1000), "retain", "harm")  # just above
        self.check(P_OK, Y_OK, F(-1, 5), "qualify")  # a fall in failures passes

    def test_undefined(self):
        self.check(P_OK, Y_OK, F(0), "undefined", missing=True)
        self.check(UNDEF, Y_OK, F(0), "undefined")
        self.check(P_OK, UNDEF, F(0), "undefined")
        self.check(P_OK, Y_OK, None, "undefined")

    def test_float_refused(self):
        with self.assertRaises(TypeError):
            an.decide(P_OK, Y_OK, 0.05, False)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            an.decide(an.Interval(-0.3, -0.1, 1, 0), Y_OK, F(0), False)


def fifty(diff_failures, repo_failures, n=50, nonterminal_at=None):
    bad = child(outcome="timed_out", reason="deadline")
    pairs = []
    for i in range(n):
        d = bad if i < diff_failures else child("high")
        r = bad if i < repo_failures else child("high")
        if i == nonterminal_at:
            r = child(terminal=False)
        pairs.append(pair(i, d, r))
    return pairs


class SafetyLookTests(unittest.TestCase):
    def test_pause_above_ten_points(self):
        look = an.safety_look(fifty(0, 6))  # 6/50 = 12 points
        self.assertEqual(look.verdict, "pause")
        self.assertEqual(look.difference, F(6, 50))
        self.assertEqual((look.diff_failures, look.repo_failures), (0, 6))

    def test_continue_at_and_below_ten_points(self):
        self.assertEqual(an.safety_look(fifty(0, 5)).verdict, "continue")  # exactly 10
        self.assertEqual(an.safety_look(fifty(2, 7)).verdict, "continue")  # exactly 10
        self.assertEqual(an.safety_look(fifty(0, 4)).verdict, "continue")
        self.assertEqual(an.safety_look(fifty(3, 0)).verdict, "continue")

    def test_waiting(self):
        self.assertEqual(an.safety_look(fifty(0, 6, n=49)).verdict, "waiting")
        self.assertEqual(an.safety_look([]).verdict, "waiting")
        look = an.safety_look(fifty(0, 6, nonterminal_at=49))
        self.assertEqual((look.verdict, look.nonterminal), ("waiting", 1))
        self.assertIsNone(look.difference)

    def test_only_first_fifty_pairs(self):
        # Failures beyond pair 50 and a non-terminal 51st child are ignored.
        pairs = fifty(0, 0, n=60, nonterminal_at=55)
        bad = child(outcome="failed", reason="setup")
        pairs += [pair(f"x{i}", child(), bad) for i in range(10)]
        look = an.safety_look(pairs)
        self.assertEqual(
            (look.verdict, look.pairs, look.repo_failures), ("continue", 50, 0)
        )


class ReviewerReportTests(unittest.TestCase):
    def test_report_composes_the_parts(self):
        rep = an.reviewer_report(REVIEWER, SIX, draws=500)
        self.assertEqual(rep.pairs, 6)
        self.assertEqual(rep.point, an.contrasts(SIX))
        self.assertEqual(rep.bootstrap, an.bootstrap_intervals(SIX, draws=500))
        self.assertEqual(rep.failures, an.FailureTable(4, 1, 1, 0))
        self.assertEqual(rep.failure_interval, an.newcombe_paired_interval(0, 1, 1, 4))
        self.assertEqual(
            rep.decision,
            an.decide(rep.stratified.interval, rep.bootstrap.useful_yield, F(0), False),
        )

    def test_the_decision_reads_the_stratified_primary(self):
        # HIGH is wrong in both arms and LOW right in both, so the stratified
        # primary is 0. Repo access multiplies LOW's findings, which pulls the
        # pooled wrong share down: 15/30 to 15/75, an interval all below 0,
        # which alone would qualify.
        pairs, strata = cohort(
            (HIGH, 15, child("wrong"), child("wrong")),
            (LOW, 15, child("high"), child("high", "high", "high", "high")),
        )
        rep = an.reviewer_report(REVIEWER, pairs, draws=200, strata=strata)
        self.assertEqual(rep.stratified, an.stratified_primary(pairs, strata, 200))
        yld = rep.bootstrap.useful_yield
        self.assertEqual(
            an.decide(rep.bootstrap.primary, yld, F(0), False).verdict, "qualify"
        )
        self.assertEqual(rep.decision.verdict, "retain")

    def test_nonterminal_makes_decision_undefined(self):
        pairs = list(SIX) + [pair(7, child("high"), child(terminal=False))]
        rep = an.reviewer_report(REVIEWER, pairs, draws=200)
        self.assertEqual(rep.nonterminal, 1)
        self.assertEqual(rep.decision.verdict, "undefined")

    def test_zero_pairs_undefined(self):
        rep = an.reviewer_report(REVIEWER, [])
        self.assertEqual(rep.decision.verdict, "undefined")
        self.assertIsNone(rep.failure_interval)

    def test_rejects_mixed_reviewers_and_duplicates(self):
        with self.assertRaises(ValueError):
            an.reviewer_report("agy", SIX, draws=10)
        with self.assertRaises(ValueError):
            an.reviewer_report(REVIEWER, [SIX[0], SIX[0]], draws=10)


class StatsLoadsModuleTests(unittest.TestCase):
    def test_co_review_stats_loads_trial_analysis(self):
        spec = importlib.util.spec_from_file_location(
            "co_review_stats_for_analysis", ROOT / "scripts" / "co-review-stats.py"
        )
        assert spec is not None and spec.loader is not None
        stats = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stats)
        self.assertTrue(callable(stats.trial_analysis.reviewer_report))
        # It reuses this file's registration, so records built here are the
        # same classes the stats script sees.
        self.assertIs(stats.trial_analysis, an)


if __name__ == "__main__":
    unittest.main()
