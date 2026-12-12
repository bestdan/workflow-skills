#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's secondary outcomes and
robustness checks (scripts/co-review-trial/sensitivity.py). Every expected
number is computed by hand in a comment beside it, and written as an exact
Fraction. co-review-stats.py --trial's rendering of them is tested in
scripts/test_co_review_trial_records.py, beside the rest of that report.
"""

import importlib.util
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path
from typing import Any, Dict, List, Optional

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


ts = _load(
    "co_review_trial_sensitivity",
    ROOT / "scripts" / "co-review-trial" / "sensitivity.py",
)
an = ts._analysis()


def child(*grades: str, failed: bool = False) -> Dict[str, Any]:
    return {
        "grades": list(grades),
        "outcome": "failed" if failed else "ok",
        "reason": "boom" if failed else None,
        "terminal": True,
    }


def pair(pair_id: str, diff: Dict[str, Any], repo: Dict[str, Any]) -> Any:
    return an.pair_from_dict(
        {"pair_id": pair_id, "reviewer": "codex", "diff": diff, "repo": repo}
    )


W, H, NA, OOS = "wrong", "high", "not-applicable", "out-of-scope"


class SecondaryTests(unittest.TestCase):
    def pairs(self) -> List[Any]:
        return [
            pair("p1", child(H, NA, W), child(H, OOS, NA, H)),
            pair("p2", child(), child(OOS, W)),
        ]

    UNIQUE = {"p1": {"diff": 1, "repo": 2}, "p2": {"diff": 0, "repo": 0}}

    def test_arm_counts_shares_and_unique_high_per_assignment(self):
        """diff: 2 assignments; grades 3 + 0 = 3; not-applicable 1 (1/3 of
        grades); out-of-scope 0; findings 3/2; unique-high 1 + 0 = 1, 1/2 per
        assignment. repo: grades 4 + 2 = 6; not-applicable 1 (1/6);
        out-of-scope 1 + 1 = 2 (2/6 = 1/3); findings 6/2 = 3; unique-high
        2 + 0 = 2, 2/2 = 1 per assignment."""
        got = ts.secondary_summary(self.pairs(), self.UNIQUE, [(0, 1)])
        d, r = got.arms["diff"], got.arms["repo"]
        self.assertEqual(
            (d.assignments, d.grades, d.not_applicable, d.out_of_scope, d.unique_high),
            (2, 3, 1, 0, 1),
        )
        self.assertEqual(d.not_applicable_share, F(1, 3))
        self.assertEqual(d.out_of_scope_share, F(0))
        self.assertEqual(d.findings, F(3, 2))
        self.assertEqual(d.unique_high_per_assignment, F(1, 2))
        self.assertEqual(
            (r.assignments, r.grades, r.not_applicable, r.out_of_scope, r.unique_high),
            (2, 6, 1, 2, 2),
        )
        self.assertEqual(r.not_applicable_share, F(1, 6))
        self.assertEqual(r.out_of_scope_share, F(1, 3))
        self.assertEqual(r.findings, F(3))
        self.assertEqual(r.unique_high_per_assignment, F(1))

    def test_contrasts_and_their_intervals_from_given_draws(self):
        """Point, repo − diff: not-applicable share 1/6 − 1/3 = −1/6;
        out-of-scope share 1/3 − 0 = 1/3; findings 3 − 3/2 = 3/2; unique-high
        1 − 1/2 = 1/2. Draws (0, 1) is the sample itself; (0, 0) doubles p1
        (diff grades 6, n/a 2, uh 2; repo grades 8, n/a 2, oos 2, uh 4):
        n/a 2/8 − 2/6 = −1/12, oos 2/8 − 0 = 1/4, findings 8/2 − 6/2 = 1, uh
        4/2 − 2/2 = 1; (1, 1) doubles p2 (diff has no grades, repo grades 4,
        uh 0): both shares are undefined, findings 4/2 − 0 = 2, uh 0 − 0 = 0.
        Findings draws {3/2, 1, 2}: nearest-rank bounds are the 1st and 3rd
        smallest, [1, 2]; unique-high draws {1/2, 1, 0}: [0, 1]. A share with
        an undefined draw has an undefined interval."""
        got = ts.secondary_summary(self.pairs(), self.UNIQUE, [(0, 1), (0, 0), (1, 1)])
        c = got.contrasts
        self.assertEqual(c["not_applicable_share"].point, F(-1, 6))
        self.assertEqual(c["out_of_scope_share"].point, F(1, 3))
        self.assertEqual(c["findings"].point, F(3, 2))
        self.assertEqual(c["unique_high"].point, F(1, 2))
        for name in ("not_applicable_share", "out_of_scope_share"):
            self.assertFalse(c[name].interval.defined)
            self.assertEqual(c[name].interval.undefined_draws, 1)
        self.assertEqual((c["findings"].interval.lower, c["findings"].interval.upper),
                         (F(1), F(2)))  # fmt: skip
        self.assertEqual((c["unique_high"].interval.lower, c["unique_high"].interval.upper),
                         (F(0), F(1)))  # fmt: skip

    def test_a_pair_without_a_unique_high_count_is_refused(self):
        with self.assertRaises(ValueError):
            ts.secondary_summary(self.pairs(), {"p1": self.UNIQUE["p1"]}, [(0, 1)])

    def test_no_pairs_is_undefined_not_an_error(self):
        got = ts.secondary_summary([], {}, ts.draw_indices(0, 10, 1))
        self.assertEqual(got.pairs, 0)
        self.assertIsNone(got.arms["repo"].findings)
        self.assertIsNone(got.contrasts["findings"].point)
        self.assertFalse(got.contrasts["findings"].interval.defined)


class RepoTests(unittest.TestCase):
    def fixture(self):
        """Repo A has two analysed pairs, B one. Enrolled mix: A 3, B 1 (one
        more A pair is missing data and so not analysed)."""
        pairs = [
            pair("a1", child(W, H, W), child(H, H)),
            pair("a2", child(H), child(W, H)),
            pair("b1", child(W), child(H, H, W, W)),
        ]
        repo_of = {"a1": "A", "a2": "A", "b1": "B"}
        return pairs, repo_of, {"A": 3, "B": 1}

    def test_standardization_matches_the_hand_computation(self):
        """A: diff grades 3 + 1 = 4, wrong 2 -> 1/2; repo grades 2 + 2 = 4,
        wrong 0 + 1 = 1 -> 1/4. B: diff 1 grade, 1 wrong -> 1; repo 4 grades,
        2 wrong -> 1/2. Weights A 3, B 1, total 4.
        diff  (3 * 1/2 + 1 * 1) / 4 = (3/2 + 1) / 4 = 5/8
        repo  (3 * 1/4 + 1 * 1/2) / 4 = (3/4 + 1/2) / 4 = 5/16
        repo − diff = 5/16 − 10/16 = −5/16. The pooled contrast differs:
        diff 3/5, repo 3/8, 3/8 − 3/5 = −9/40."""
        pairs, repo_of, weights = self.fixture()
        got = ts.standardized_primary(pairs, repo_of, weights, [(0, 1, 2)])
        self.assertEqual(got.diff, F(5, 8))
        self.assertEqual(got.repo, F(5, 16))
        self.assertEqual(got.contrast, F(-5, 16))
        self.assertEqual(got.eligible, ("A", "B"))
        self.assertEqual(got.excluded, ())
        self.assertEqual(got.coverage, F(1))
        self.assertEqual(an.contrasts(pairs).primary, F(-9, 40))

    def test_bootstrap_reevaluates_eligibility_with_fixed_weights(self):
        """Draw (0, 1, 2) is the sample: −5/16. Draw (0, 0, 0), only a1: A diff
        2/3, repo 0 grades-wrong 0/2 = 0; B absent, so only A is eligible and
        the weight total is 3: 2/3 vs 0 = −2/3. Draw (2, 2, 2), only b1: diff
        3/3 = 1, repo 6/12 = 1/2: −1/2. Draw (1, 1, 1), only a2: diff 0/3 = 0,
        repo 3/6 = 1/2: +1/2. Sorted {−2/3, −1/2, −5/16, 1/2}: the 1st and the
        ceil(39/40 * 4) = 4th."""
        pairs, repo_of, weights = self.fixture()
        got = ts.standardized_primary(
            pairs, repo_of, weights, [(0, 1, 2), (0, 0, 0), (2, 2, 2), (1, 1, 1)]
        )
        self.assertEqual((got.interval.lower, got.interval.upper), (F(-2, 3), F(1, 2)))

    def test_a_repo_where_one_arm_has_no_grades_is_excluded(self):
        """C (weight 2) has one pair whose diff child found nothing, so it is
        not eligible: the standardized figures are unchanged (A and B, total
        weight 4) and the coverage is the eligible weight over the known
        weight, 4 / (3 + 1 + 2) = 2/3. u1 has an unknown repo and is left out
        and counted. A draw of c1 alone has no eligible repo: undefined."""
        pairs, repo_of, weights = self.fixture()
        pairs += [pair("c1", child(), child(W)), pair("u1", child(W), child(H))]
        repo_of.update({"c1": "C", "u1": None})
        weights["C"] = 2
        got = ts.standardized_primary(pairs, repo_of, weights, [(0, 1, 2), (3, 3)])
        self.assertEqual(got.contrast, F(-5, 16))
        self.assertEqual(got.eligible, ("A", "B"))
        self.assertEqual(got.excluded, ("C",))
        self.assertEqual(got.coverage, F(2, 3))
        self.assertEqual(got.unknown_pairs, 1)
        self.assertFalse(got.interval.defined)
        self.assertEqual(got.interval.undefined_draws, 1)

    def test_no_eligible_repo_is_undefined(self):
        got = ts.standardized_primary([], {}, {"A": 1}, [])
        self.assertIsNone(got.contrast)
        self.assertEqual(got.excluded, ("A",))
        self.assertEqual(got.coverage, F(0))
        self.assertFalse(got.interval.defined)

    def test_counts_by_repo_sort_by_name_with_unknown_last(self):
        """beta: a1 and a2 -> pairs 2; diff grades 4, wrong 2, high 2;
        repo grades 4, wrong 1, high 3; no failures. alpha: b1 -> diff 1, 1,
        0; repo 4, 2, high 2, and its repo child failed: 1. unknown: u1 (no
        run row) -> diff 1 grade wrong; repo 1 grade high."""
        pairs, _, _ = self.fixture()
        pairs[2] = pair("b1", child(W), child(H, H, W, W, failed=True))
        pairs.append(pair("u1", child(W), child(H)))
        repo_of = {"a1": "beta", "a2": "beta", "b1": "alpha"}
        rows = ts.repo_counts(pairs, repo_of)
        self.assertEqual([r.repo for r in rows], ["alpha", "beta", "unknown"])
        self.assertEqual([r.pairs for r in rows], [1, 2, 1])
        self.assertEqual(rows[1].arms["diff"], ts.ArmCounts(4, 2, 2, 0))
        self.assertEqual(rows[1].arms["repo"], ts.ArmCounts(4, 1, 3, 0))
        self.assertEqual(rows[0].arms["diff"], ts.ArmCounts(1, 1, 0, 0))
        self.assertEqual(rows[0].arms["repo"], ts.ArmCounts(4, 2, 2, 1))
        self.assertEqual(rows[2].arms["repo"], ts.ArmCounts(1, 0, 1, 0))


class IdentityTests(unittest.TestCase):
    def test_a_pr_is_an_integer_and_a_repo_a_non_empty_string(self):
        self.assertEqual(ts.run_identity({"repo": "r", "pr": 7}), ("r", 7))
        self.assertEqual(ts.run_identity({"repo": "r"}), ("r", None))
        self.assertEqual(ts.run_identity({"repo": "r", "pr": True}), ("r", None))
        self.assertEqual(ts.run_identity({"repo": "r", "pr": "7"}), ("r", None))
        self.assertEqual(ts.run_identity({"repo": "", "pr": 7}), (None, 7))
        self.assertEqual(ts.run_identity(None), (None, None))

    def test_identities_key_pairs_through_their_run_rows(self):
        runs = {"p1": ("h", "r1"), "p2": ("h", "r2"), "p3": ("h", "r3"),
                "p4": ("g", "r1")}  # fmt: skip
        rows = {("h", "r1"): {"repo": "A", "pr": 5}, ("h", "r2"): {"repo": "A"},
                ("h", "r3"): {"pr": 9}}  # fmt: skip
        repo_of, pr_of = ts.identities(runs, rows)
        self.assertEqual(repo_of, {"p1": "A", "p2": "A", "p3": None, "p4": None})
        self.assertEqual(pr_of, {"p1": ("A", 5), "p2": None, "p3": None, "p4": None})
        self.assertEqual(ts.repo_mix(["p1", "p2", "p3", "p4"], repo_of), {"A": 2})


class FirstReviewTests(unittest.TestCase):
    def test_repeat_reviews_are_dropped_and_unidentifiable_pairs_kept(self):
        """p3 and p6 repeat (A, 1), which p1 reviewed first, so both are
        dropped; (B, 1) is another PR; p4 and p7 are unidentifiable and kept.
        Kept: p1 p2 p4 p5 p7 -> 5 kept, 2 dropped, 2 unidentifiable.
        Primary on the kept pairs: diff grades 5, wrong p1 + p4 = 2 -> 2/5;
        repo grades 5, wrong p4 + p5 = 2 -> 2/5; repo − diff 0. On all seven
        pairs: diff grades 8, wrong 1 + 2 + 1 + 1 = 5 -> 5/8; repo grades 8,
        wrong p4 + p5 + p6 = 3 -> 3/8; 3/8 − 5/8 = −1/4."""
        pairs = [
            pair("p1", child(W), child(H)),
            pair("p2", child(H), child(H)),
            pair("p3", child(W, W), child(H, H)),
            pair("p4", child(W), child(W)),
            pair("p5", child(H), child(W)),
            pair("p6", child(W), child(W)),
            pair("p7", child(H), child(H)),
        ]
        who: Dict[str, Optional[Any]] = {
            "p1": ("A", 1), "p2": ("A", 2), "p3": ("A", 1), "p4": None,
            "p5": ("B", 1), "p6": ("A", 1), "p7": None,
        }  # fmt: skip
        got = ts.first_review_per_pr(pairs, who)
        self.assertEqual([p.pair_id for p in got.pairs],
                         ["p1", "p2", "p4", "p5", "p7"])  # fmt: skip
        self.assertEqual((got.kept, got.dropped, got.unidentifiable), (5, 2, 2))
        self.assertEqual(an.contrasts(got.pairs).primary, F(0))
        self.assertEqual(an.contrasts(pairs).primary, F(-1, 4))

    def test_a_repeat_is_dropped_when_the_first_enrolled_review_is_missing(self):
        """p0 is (A, 1)'s first enrolled review but has missing data, so it is
        not among the analysed pairs; p1 repeats (A, 1) and is dropped rather
        than promoted. p2 is (A, 2)'s first and is kept. Kept 1, dropped 1."""
        pairs = [pair("p1", child(W), child(H)), pair("p2", child(H), child(H))]
        who: Dict[str, Optional[Any]] = {
            "p0": ("A", 1), "p1": ("A", 1), "p2": ("A", 2),
        }  # fmt: skip
        got = ts.first_review_per_pr(pairs, who, ["p0", "p1", "p2"])
        self.assertEqual([p.pair_id for p in got.pairs], ["p2"])
        self.assertEqual((got.kept, got.dropped, got.unidentifiable), (1, 1, 0))

    def test_a_pair_the_map_does_not_name_is_unidentifiable(self):
        got = ts.first_review_per_pr([pair("p1", child(W), child(H))], {})
        self.assertEqual((got.kept, got.dropped, got.unidentifiable), (1, 0, 1))


if __name__ == "__main__":
    unittest.main()
