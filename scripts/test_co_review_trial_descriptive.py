#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's grader noise and overlap of high
findings (scripts/co-review-trial/descriptive.py). Every expected number is
worked out by hand in a comment beside it. co-review-stats.py --trial's
rendering of them, and the readers, are tested in
scripts/test_co_review_trial_records.py, beside the rest of that report.
"""

import importlib.util
import json
import sys
import tempfile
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


td = _load(
    "co_review_trial_descriptive",
    ROOT / "scripts" / "co-review-trial" / "descriptive.py",
)

A, C, H, Z = "Reviewer A", "Reviewer C", "Reviewer H", "Reviewer Z"
NAMES: Dict[str, Optional[str]] = {A: "claude", C: "codex", H: None}


def base(sources: List[str], file: str, line: int, verdict: str,
         omitted: bool = False) -> Dict[str, Any]:  # fmt: skip
    return {"sources": sources, "file": file, "line": line, "verdict": verdict,
            "omitted_path": omitted}  # fmt: skip


def live(sources: List[str], file: str, line: int, verdict: str) -> Dict[str, Any]:
    return {"type": "finding", "sources": sources, "file": file, "line": line,
            "verdict": verdict}  # fmt: skip


class GraderNoiseTests(unittest.TestCase):
    def grading(self, omitted: bool = True) -> Any:
        """One grading, base row by base row:
        b1 [A] f.py:1 high      live [claude] ./f.py:1 high   -> same grade
        b2 [C] g.py:2 medium    live [codex] g.py:2 wrong     -> differs
        b3 [A,C] h.py:3 high    live [codex,claude] h.py:3 wrong
                                -> omitted path, left out when flagged
        b4 [H] x.py:4 wrong     all-human                      -> human-only
        b5 [A,H] f.py:9 wrong   live [claude] f.py:9 wrong    -> same grade
        b6 [Z] y.py:6 high      Z not in the mapping           -> unmapped
        b7 [C] k.py:7 high      no live partner                -> base-only
        b8, b9 [A] n.py:5 high  one identity twice             -> ambiguous 2
        live [claude] m.py:8 medium, no base partner           -> live-only
        """
        return td.NoiseInput(
            ("h1", "g1"),
            [
                base([A], "f.py", 1, "high"),
                base([C], "g.py", 2, "medium"),
                base([A, C], "h.py", 3, "high", omitted=omitted),
                base([H], "x.py", 4, "wrong"),
                base([A, H], "f.py", 9, "wrong"),
                base([Z], "y.py", 6, "high"),
                base([C], "k.py", 7, "high"),
                base([A], "n.py", 5, "high"),
                base([A], "n.py", 5, "high"),
            ],
            [
                live(["claude"], "./f.py", 1, "high"),
                live(["codex"], "g.py", 2, "wrong"),
                live(["codex", "claude"], "h.py", 3, "wrong"),
                live(["claude"], "f.py", 9, "wrong"),
                live(["claude"], "n.py", 5, "high"),
                live(["claude"], "m.py", 8, "medium"),
            ],
            NAMES,
        )

    def test_known_live_base_pair_agreement_excludes_omitted_path(self):
        """Compared: b1, b2, b5 = 3; same grade b1, b5 = 2, so 2/3. b3 cites
        an omitted path and is left out (1), though its grades differ. The
        second grading's base packet was not the live input: left out whole,
        whatever its rows say."""
        other = td.NoiseInput(
            ("h1", "g2"),
            [base([A], "z.py", 1, "high")],
            [live(["claude"], "z.py", 1, "wrong")],
            NAMES,
            base_matches_live=False,
        )
        got = td.grader_noise([self.grading(), other])
        self.assertEqual((got.gradings, got.base_differs), (2, 1))
        self.assertEqual((got.compared, got.agree), (3, 2))
        self.assertEqual(got.agreement, F(2, 3))
        self.assertEqual(got.omitted, 1)
        self.assertEqual(
            (got.human_only, got.unmapped, got.ambiguous, got.base_only, got.live_only),
            (1, 1, 2, 1, 1),
        )
        self.assertEqual(dict(got.disagreements), {("wrong", "medium"): 1})
        # n.py:5 has one live finding under the ambiguous identity.
        self.assertEqual((got.live_unmapped, got.live_ambiguous), (0, 1))

    def test_an_omitted_path_finding_counts_with_or_without_a_partner(self):
        """b1 [A] o.py:1 omitted, no live partner; b2, b3 [A] o.py:2 omitted,
        one identity twice, with one live partner. All three are omitted, none
        base-only or ambiguous, and the o.py:2 live finding is not live-only."""
        g = td.NoiseInput(
            ("h1", "g1"),
            [base([A], "o.py", 1, "high", omitted=True),
             base([A], "o.py", 2, "high", omitted=True),
             base([A], "o.py", 2, "wrong", omitted=True)],
            [live(["claude"], "o.py", 2, "high")],
            NAMES,
        )  # fmt: skip
        got = td.grader_noise([g])
        self.assertEqual(got.omitted, 3)
        self.assertEqual(
            (got.compared, got.base_only, got.ambiguous, got.live_only), (0, 0, 0, 0)
        )

    def test_a_live_finding_from_an_unmapped_source_is_not_live_only(self):
        """Only A is mapped. b1 [A] f.py:1 pairs with live [claude] f.py:1;
        b2 [C] g.py:2 is unmapped, so live [codex] g.py:2 cannot be matched
        and is counted as a live finding with an unmapped source."""
        g = td.NoiseInput(
            ("h1", "g1"),
            [base([A], "f.py", 1, "high"), base([C], "g.py", 2, "high")],
            [live(["claude"], "f.py", 1, "high"), live(["codex"], "g.py", 2, "high")],
            {A: "claude"},
        )
        got = td.grader_noise([g])
        self.assertEqual((got.compared, got.agree, got.unmapped), (1, 1, 1))
        self.assertEqual((got.live_unmapped, got.live_only), (1, 0))

    def test_the_same_finding_off_an_omitted_path_is_compared(self):
        """b3 unflagged joins the comparison: compared 4, same grade still 2,
        so 2/4 = 1/2, and live wrong -> base high is a second disagreement."""
        got = td.grader_noise([self.grading(omitted=False)])
        self.assertEqual((got.compared, got.agree, got.omitted), (4, 2, 0))
        self.assertEqual(got.agreement, F(1, 2))
        self.assertEqual(
            dict(got.disagreements), {("wrong", "medium"): 1, ("wrong", "high"): 1}
        )

    def test_no_compared_finding_has_no_agreement(self):
        got = td.grader_noise([])
        self.assertEqual((got.gradings, got.compared), (0, 0))
        self.assertIsNone(got.agreement)


def high(file: str, line: int, issue: str, verdict: str = "high") -> Dict[str, Any]:
    return {"sources": [C], "file": file, "line": line, "issue": issue,
            "verdict": verdict}  # fmt: skip


# The repo instance's highs, the base verdicts naming the label (the diff
# instance), and the live report.
R0, R1, R2 = (high("f.py", 10, "null deref"), high("g.py", 5, "race"),
              high("h.py", 1, "leak"))  # fmt: skip
S0, S1, S2 = (high("f.py", 10, "null deref in f"),
              high("g.py", 5, "race on x", "medium"),
              high("k.py", 3, "overflow"))  # fmt: skip
L0 = {"file": "f.py", "line": 10, "issue": "deref", "severity": "high"}

# What grade.match sent the matcher for a = [R0, R1, R2], b = [L0, S0, S1, S2]:
# R0 shares f.py with L0 and S0, R1 shares g.py with S1, R2 shares nothing.
# a ids 0, 1 are R0, R1; b ids 0, 1, 2 are L0, S0, S1.
RECORDED_INPUT = {
    "a": [
        {"id": 0, "file": "f.py", "line": 10, "issue": "null deref"},
        {"id": 1, "file": "g.py", "line": 5, "issue": "race"},
    ],
    "b": [
        {"id": 0, "file": "f.py", "line": 10, "issue": "deref"},
        {"id": 1, "file": "f.py", "line": 10, "issue": "null deref in f"},
        {"id": 2, "file": "g.py", "line": 5, "issue": "race on x"},
    ],
}
# R0 = L0, R0 = S0, R1 = S1.
CALL = {"grading_id": "g1", "call": 1, "purpose": "live:codex",
        "input": RECORDED_INPUT, "output": '{"pairs": [[0, 0], [0, 1], [1, 2]]}'}  # fmt: skip


def item(calls: List[Dict[str, Any]], **kw: Any) -> Any:
    args: Dict[str, Any] = dict(pair_id="p1", repo_highs=[R0, R1, R2],
                                sibling=[S0, S1, S2], live=[L0], calls=calls)  # fmt: skip
    args.update(kw)
    return td.OverlapInput(**args)


class OverlapTests(unittest.TestCase):
    def test_splits_highs_found_by_both_from_those_found_by_one(self):
        """Diff highs S0, S2; repo highs R0, R1, R2. The recorded pairs give
        one high-high match, R0 = S0: found by both, 1. R0 = L0 is the live
        report and R1 = S1 is a medium, so neither joins a high to a high.
        Repo only: R1, R2 = 2. Diff only: S2 = 1."""
        got = td.overlap([item([CALL])])
        self.assertEqual((got.pairs, got.compared), (1, 1))
        self.assertEqual((got.both, got.diff_only, got.repo_only), (1, 1, 2))
        self.assertEqual((got.diff_highs, got.repo_highs), (2, 3))
        self.assertEqual(got.per_pair["p1"], td.PairOverlap(1, 1, 2))

    def test_two_highs_matched_to_one_are_one_issue(self):
        """S0 and a second diff high S3 at f.py:10 both pair with R0: one
        issue found by both, not two."""
        s3 = high("f.py", 10, "deref of p")
        recorded = {"a": RECORDED_INPUT["a"],
                    "b": RECORDED_INPUT["b"][:2]
                    + [{"id": 2, "file": "g.py", "line": 5, "issue": "race on x"},
                       {"id": 3, "file": "f.py", "line": 10, "issue": "deref of p"}]}  # fmt: skip
        call = dict(CALL, input=recorded, output='{"pairs": [[0, 1], [0, 3]]}')
        got = td.overlap([item([call], sibling=[S0, S1, S2, s3])])
        # Issues: {R0, S0, S3} both; R1, R2 repo only; S2 diff only.
        self.assertEqual((got.both, got.diff_only, got.repo_only), (1, 1, 2))

    def test_highs_in_different_files_need_no_record(self):
        """R2 (h.py) and S2 (k.py) share no file: no call, 0 both, 1 each."""
        got = td.overlap([item([], repo_highs=[R2], sibling=[S2], live=None)])
        self.assertEqual(got.compared, 1)
        self.assertEqual((got.both, got.diff_only, got.repo_only), (0, 1, 1))

    def test_a_shared_file_without_a_usable_record_is_not_covered(self):
        failed = dict(CALL, output=None, error="grading deadline")
        altered = dict(CALL, input=dict(RECORDED_INPUT, a=RECORDED_INPUT["a"][:1]))
        got = td.overlap(
            [
                item([]),
                item([failed]),
                item([CALL, CALL]),
                item([CALL], live=None),
                item([altered]),
                item([dict(CALL, output="not json")]),
            ],
            not_compared={"an arm has no graded output": 2},
        )
        self.assertEqual((got.pairs, got.compared), (8, 0))
        self.assertEqual(
            dict(got.not_covered),
            {
                "no recorded matcher call": 2,
                "two recorded matcher calls": 1,
                "no live report": 1,
                "matcher record does not match the rows": 1,
                "matcher record unreadable": 1,
            },
        )
        self.assertEqual(dict(got.not_compared), {"an arm has no graded output": 2})


def verdict(sources: List[str], file: str, line: Optional[int], issue: str,
            grade: str = "high") -> Dict[str, Any]:  # fmt: skip
    """One finding as a grader answers it."""
    return {"sources": sources, "file": file, "line": line, "issue": issue,
            "verdict": grade, "evidence": "static", "recommended_fix": "fix",
            "rationale": "because"}  # fmt: skip


class ReplayEndToEndTests(unittest.TestCase):
    def test_a_real_grading_replays_from_its_own_files(self):
        """grade.py matches a codex grading's appendix against the live report
        written here, and writes R and matcher.jsonl; descriptive.py's readers
        then rebuild the matcher's input from those files. If the two sides
        assemble it differently, the pair is not covered.

        Repo highs naming C: "null deref" ./f.py:10, "leak" h.py. Base rows
        naming C: "null deref" f.py:10 high, "race" f.py medium, "overflow"
        k.py high. The matcher joins the two "null deref" highs, so 1 issue
        both, "overflow" diff only, "leak" repo only."""
        grade, records = td._grade(), td._records()
        tv, host, run_id = "repo-access-test", "h1", "r1"
        key = {"trial_version": tv, "host": host, "run_id": run_id,
               "reviewer": "codex"}  # fmt: skip
        base_verdicts = [
            verdict([A], "f.py", 2, "main only"),
            verdict([C], "f.py", 10, "null deref"),
            verdict([A, C], "f.py", None, "race", "medium"),
            verdict([C], "k.py", 3, "overflow"),
        ]
        swap_verdicts = [
            verdict([A], "f.py", 2, "main only"),
            verdict([C], "f.py", 7, "style", "medium"),
            verdict([A, C], "./f.py", 10, "null deref"),
            verdict([C], "h.py", 1, "leak"),
        ]

        def matcher(input_obj: Dict[str, Any], _timeout: float) -> str:
            return json.dumps({"pairs": [
                [x["id"], y["id"]] for x in input_obj["a"] for y in input_obj["b"]
                if x["issue"] == y["issue"]
            ]})  # fmt: skip

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows_file, runs_root = root / "rows.jsonl", root / "runs"
            run_dir = runs_root / run_id / "grade"
            run_dir.mkdir(parents=True)
            (run_dir / grade.LIVE_FINDINGS).write_text(json.dumps([
                {"file": "z.py", "line": 1, "issue": "elsewhere", "severity": "high"},
                {"file": "f.py", "line": 10, "issue": "live deref", "severity": "high"},
            ]))  # fmt: skip
            grading = grade.Grading(
                grade.GradeInput(tv, run_id, host, "cap", "", [],
                                 [grade.Enrolled("codex", C, key, root)]),
                {"models": {"matcher": "m", "matcher_prompt_sha256": "a" * 64}},
                None, None, ROOT, rows_file, lambda: 0.0, lambda _s: None, 0.0, 1,
                0.0, run_dir=run_dir, matcher_backend=matcher,
                gradings=root / "gradings",
            )  # fmt: skip
            contexts = {("base", None): {A: None, C: "diff"},
                        ("swap", "codex"): {A: None, C: "repo"}}  # fmt: skip
            runs = [
                grade._GradeRun(
                    i, grade.Packet(kind, target, "", [A, C], contexts[(kind, target)]),
                    kind, target, status="graded", verdicts=verdicts,
                )
                for i, (kind, target, verdicts) in enumerate(
                    [("base", None, base_verdicts), ("swap", "codex", swap_verdicts)]
                )
            ]  # fmt: skip
            grading._survivors(runs, False)
            grade.append_rows(rows_file, grading._rows(runs, contexts, {}, True))
            manifests, bad = records.index_manifests([grading.manifest(runs)], tv)
            self.assertEqual(bad, 0)
            local, skipped = td.read_local(
                rows_file, [], root / "record", runs_root, tv
            )
        self.assertEqual(skipped, 0)
        pair = {"pair_id": "p1"}
        rec = records.ReviewerRecords(
            "codex", 1, [pair], [pair], {}, 0,
            gradings=[(host, grading.grading_id)], pair_runs={"p1": (host, run_id)},
        )  # fmt: skip
        inputs, left, missed = td.overlap_inputs(rec, manifests, local)
        self.assertEqual((dict(left), dict(missed)), ({}, {}))
        # The pair shares f.py, so it is compared only through a recorded call.
        self.assertEqual([len(i.calls) for i in inputs], [1])
        got = td.overlap(inputs)
        self.assertEqual(dict(got.not_covered), {})
        self.assertEqual((got.pairs, got.compared), (1, 1))
        self.assertEqual((got.both, got.diff_only, got.repo_only), (1, 1, 1))


class ReaderTests(unittest.TestCase):
    def test_only_this_trials_well_formed_runs_are_read_from_the_ledger(self):
        """Of R's rows, one names a run of this trial; the others hold a list
        or dict where a string belongs, or belong to another trial. The ledger
        repeats each of them. Only (h1, r1) is read."""
        runs: List[Dict[str, Any]] = [
            {"host": "h1", "run_id": "r1"},
            {"host": ["h1"], "run_id": "r1"},
            {"host": "h1", "run_id": {"id": "r1"}},
            {"host": "h1", "run_id": "r2"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows_file, ledger = root / "rows.jsonl", root / "ledger.jsonl"
            rows_file.write_text("".join(
                json.dumps(dict(r, trial_version="old" if r["run_id"] == "r2" else "tv")) + "\n"
                for r in runs
            ))  # fmt: skip
            ledger.write_text("".join(
                json.dumps(dict(r, type=kind)) + "\n"
                for r in runs for kind in ("run", "finding")
            ))  # fmt: skip
            local, _ = td.read_local(rows_file, [ledger], root, root, "tv")
        self.assertEqual(
            {k: len(v) for k, v in local.ledger.items()}, {("h1", "r1"): 1}
        )

    def test_mapping_and_ledger_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "m.json").write_text(json.dumps(
                {A: {"name": "claude", "kind": "agent"}, H: {"kind": "human"}}
            ))  # fmt: skip
            self.assertEqual(td.read_mapping(root / "m.json"), {A: "claude", H: None})
            self.assertIsNone(td.read_mapping(root / "absent.json"))
            # The first file holding the run's run row wins; a later synced
            # copy of the same run is not read.
            first, second = root / "a.jsonl", root / "b.jsonl"
            first.write_text(
                json.dumps({"type": "run", "host": "h1", "run_id": "r1"}) + "\n"
                + json.dumps(live(["claude"], "f.py", 1, "high") | {"host": "h1", "run_id": "r1"}) + "\n"
                + "torn\n"
            )  # fmt: skip
            second.write_text(
                json.dumps({"type": "run", "host": "h1", "run_id": "r1"}) + "\n"
                + json.dumps({"type": "finding", "host": "h1", "run_id": "r1", "sources": ["claude"], "verdict": "wrong"}) + "\n"
                + json.dumps({"type": "run", "host": "h2", "run_id": "r9"}) + "\n"
            )  # fmt: skip
            got = td.read_ledger_findings(
                [first, second], {("h1", "r1"), ("h2", "r9"), ("h3", "r0")}
            )
            self.assertEqual(sorted(got), [("h1", "r1"), ("h2", "r9")])
            self.assertEqual([r["verdict"] for r in got[("h1", "r1")]], ["high"])
            self.assertEqual(got[("h2", "r9")], [])

    def test_unreadable_mapping_raises_and_bad_ones_are_none(self):
        """Absent or malformed: None, so the manifest's labels stand in. Any
        other read failure (here a directory) raises, for exit 2."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.json").write_text("{not json")
            self.assertIsNone(td.read_mapping(root / "bad.json"))
            (root / "dir.json").mkdir()
            with self.assertRaises(OSError):
                td.read_mapping(root / "dir.json")

    def test_live_report_absent_or_corrupt_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            grade_dir = Path(tmp)
            self.assertIsNone(td.read_live_report(grade_dir))
            (grade_dir / "live-findings.json").write_text('{"not": "a list"}')
            self.assertIsNone(td.read_live_report(grade_dir))
            report = [{"file": "f.py", "line": 1, "issue": "x", "severity": "high"}]
            (grade_dir / "live-findings.json").write_text(json.dumps(report))
            self.assertEqual(td.read_live_report(grade_dir), report)


if __name__ == "__main__":
    unittest.main()
