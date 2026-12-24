#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's records and report
(scripts/co-review-trial/records.py, and co-review-stats.py --trial).

The store is a local directory laid out as the store repo is, and the synced
trial files are written in the shapes co-review-ledger-sync.py pushes
(dev_docs/designs/2026-10-18-co-review-ledger-sync.md, "The trial's grading
data"). No network, no HOME: every path is passed in.
"""

import contextlib
import dataclasses
import hashlib
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
TRIAL = ROOT / "scripts" / "co-review-trial"


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rec = _load("co_review_trial_records", TRIAL / "records.py")
stats = _load("co_review_stats_for_records", ROOT / "scripts" / "co-review-stats.py")
ledger_sync = _load(
    "co_review_ledger_sync", ROOT / "scripts" / "co-review-ledger-sync.py"
)
an = sys.modules["co_review_trial_analysis"]
store = rec._store()

TV = "repo-access-v2"
LABEL = {"codex": "Reviewer C", "agy": "Reviewer A"}


def pk(host: str, run_id: str, reviewer: str) -> Dict[str, str]:
    return {"trial_version": TV, "host": host, "run_id": run_id, "reviewer": reviewer}


class Fixture:
    """A store directory and a trial directory, filled in the real shapes."""

    def __init__(self, root: Path) -> None:
        self.store = root / "store"
        self.trial = root / "trial"
        self.trial.mkdir()
        self.events: Dict[str, List[Dict[str, Any]]] = {}
        self.lines: Dict[str, List[Dict[str, Any]]] = {}
        self.ledger = root / "ledger.jsonl"
        self.runs: List[Dict[str, Any]] = []
        # This host's own files, which the descriptive section reads: the
        # rows file R (the unredacted rows of the hosts in local_hosts), the
        # live runs' label mappings and the gradings' run dirs.
        self.rows_file = root / "rows.jsonl"
        self.record_dir = root / "record"
        self.runs_dir = root / "runs"
        self.local_hosts: List[str] = []
        self.local: List[Dict[str, Any]] = []

    # the reservation store -------------------------------------------------

    def enroll(
        self,
        host: str,
        run_id: str,
        reviewer: str,
        diff: str = "ran",
        repo: str = "ran",
        diff_reason: Optional[str] = None,
        repo_reason: Optional[str] = None,
        diff_end: Optional[float] = None,
        repo_end: Optional[float] = None,
        diff_data: Optional[Dict[str, Any]] = None,
        repo_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        key = pk(host, run_id, reviewer)
        events = self.events.setdefault(reviewer, [])
        events.append(
            {
                "type": "reserve",
                "pair_key": key,
                "position": sum(1 for e in events if e["type"] == "reserve") + 1,
                "target": 999,
                "capture_digest": "0" * 64,
                "reserved_at": "2026-12-10T00:00:00Z",
                "slot_order": ["diff", "repo"],
                "children": {
                    c: {"condition": c, "deadline": "2026-12-10T00:15:00Z",
                        "disposition": "reserved"}
                    for c in ("diff", "repo")
                },
            }
        )  # fmt: skip
        for child, disposition, reason, end, extra in (
            ("diff", diff, diff_reason, diff_end, diff_data),
            ("repo", repo, repo_reason, repo_end, repo_data),
        ):
            steps = ["launched"] + ([disposition] if disposition != "launched" else [])
            for step in steps:
                event = {
                    "type": "child",
                    "pair_key": key,
                    "child": child,
                    "disposition": step,
                    "at": "2026-12-10T00:05:00Z",
                }
                data: Dict[str, Any] = {}
                if step != "launched" and reason:
                    data["reason"] = reason
                if step != "launched" and end is not None:
                    data["ended_at"] = end
                if step != "launched" and extra:
                    data.update(extra)
                if data:
                    event["data"] = data
                events.append(event)
        return key

    # the synced trial files ------------------------------------------------

    def manifest(self, host: str, gid: str, run_id: str, reviewers: List[str],
                 runs: List[Dict[str, Any]], **models: Any) -> None:  # fmt: skip
        """One grading's manifest; `models` adds grader_model, matcher_model
        and reconciler_model, which an older manifest lacks."""
        self.lines.setdefault(host, []).append(
            {
                "type": "manifest",
                "schema": 1,
                "trial_version": TV,
                "host": host,
                "run_id": run_id,
                "grading_id": gid,
                "enrolled": [
                    {"reviewer": r, "label": LABEL[r], "pair_key": pk(host, run_id, r)}
                    for r in reviewers
                ],
                "runs": runs,
                **models,
            }
        )

    def row(self, host: str, gid: str, run_id: str, reviewers: List[str],
            packet: str, target: Optional[str], index: Optional[int],
            status: str = "graded", sources: Optional[List[str]] = None,
            verdict: Optional[str] = None, diff_no_output: Optional[List[str]] = None,
            contexts: Optional[Dict[str, Any]] = None,
            recovered: bool = False, file: Optional[str] = None,
            line: Optional[int] = None, issue: Optional[str] = None,
            omitted: bool = False) -> None:  # fmt: skip
        row = {
            "type": "grade",
            "schema": 1,
            "trial_version": TV,
            "host": host,
            "run_id": run_id,
            "grading_id": gid,
            "packet": packet,
            "target": target,
            "dispatch_index": index,
            "status": status,
            "pair_keys": {r: pk(host, run_id, r) for r in reviewers},
            "source_contexts": contexts or {},
            "sources": sources,
            "verdict": verdict,
            "omitted_path": False if verdict else None,
            "base_matches_live": True,
            "diff_no_output": diff_no_output or [],
            "graded_at": "2026-12-10T00:20:00Z" if status == "graded" else None,
        }
        if recovered:
            row["recovered"] = True
        self.lines.setdefault(host, []).append(row)
        if host in self.local_hosts:
            # The sync drops file, line and issue; R keeps them.
            full = {k: v for k, v in row.items() if k != "type"}
            full.update(file=file, line=line, issue=issue,
                        omitted_path=omitted if verdict else None)  # fmt: skip
            self.local.append(full)

    # the live run rows, as co-review-record.py writes them ----------------

    def run(self, host: str, run_id: str, prereqs: float,
            ready: Dict[str, Any], **timing: Any) -> None:  # fmt: skip
        """One ledger run row; `ready` maps a reviewer to its ready_at, or to
        (ready_at, ready_disposition), or to None for a skipped reviewer;
        `timing` adds invoked_at and reconciled_at, or the repo and pr."""
        reviewers: List[Dict[str, Any]] = []
        for name, value in ready.items():
            if value is None:
                reviewers.append({"name": name, "disposition": "skipped",
                                  "duration_s": None})  # fmt: skip
                continue
            at, disp = value if isinstance(value, tuple) else (value, "ran")
            reviewers.append({"name": name, "disposition": "ran", "duration_s": 1,
                              "ready_at": at, "ready_disposition": disp})  # fmt: skip
        self.runs.append({"type": "run", "schema": 1, "run_id": run_id,
                          "host": host, "prereqs_ready_at": prereqs,
                          "reviewers": reviewers, **timing})  # fmt: skip

    def write(self) -> None:
        for reviewer, events in self.events.items():
            path = self.store / "pairs" / TV / f"{reviewer}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(store.dumps(e) + "\n" for e in events))
        for host, lines in self.lines.items():
            (self.trial / f"{host}.jsonl").write_text(
                "".join(json.dumps(line) + "\n" for line in lines)
            )
        self.ledger.write_text("".join(json.dumps(r) + "\n" for r in self.runs))
        self.rows_file.write_text("".join(json.dumps(r) + "\n" for r in self.local))

    def records(self, reviewers=("codex", "agy")) -> Dict[str, Any]:
        self.write()
        pairs = rec.store_pairs_from_dir(self.store, TV, list(reviewers))
        files = rec.read_trial_files(self.trial)
        folded = rec.fold_grades(files.grades, TV)
        manifests, _ = rec.index_manifests(files.manifests, TV)
        return rec.build(pairs, folded, manifests, store.TERMINAL)


def two_reviewer_grading(fx: Fixture, host: str = "h1", run_id: str = "r1",
                         gid: str = "g1", dno: Optional[List[str]] = None,
                         cli: Optional[str] = None) -> None:  # fmt: skip
    """One review with codex and agy enrolled: a base packet and a swap per
    reviewer, graded. Expected, by hand:
      base: C high; A wrong; C+A high (a duplicate both labels carry).
      swap codex (C = repo, A = "diff"): C wrong; A high  -> codex repo [wrong]
      swap agy   (A = repo, C = "diff"): A high; C high   -> agy repo [high]
      codex diff [high, high]; agy diff [wrong, high].
    """
    both = ["codex", "agy"]
    C, A = LABEL["codex"], LABEL["agy"]
    stamp = {"cli_version": cli} if cli else None
    fx.enroll(host, run_id, "codex", diff_data=stamp, repo_data=stamp)
    fx.enroll(host, run_id, "agy")
    fx.manifest(host, gid, run_id, both, [
        {"dispatch_index": 0, "packet": "swap", "target": "agy", "labels": [C, A],
         "labels_with_findings": [C, A], "contexts": {C: "diff", A: "repo"}},
        {"dispatch_index": 1, "packet": "base", "target": None, "labels": [C, A],
         "labels_with_findings": [C, A], "contexts": {C: "diff", A: "diff"}},
        {"dispatch_index": 2, "packet": "swap", "target": "codex", "labels": [C, A],
         "labels_with_findings": [C, A], "contexts": {C: "repo", A: "diff"}},
    ])  # fmt: skip
    base: Dict[str, Any] = {C: "diff", A: "diff"}
    fx.row(host, gid, run_id, both, "swap", "agy", 0, sources=[A], verdict="high",
           contexts={C: "diff", A: "repo"}, diff_no_output=dno)  # fmt: skip
    fx.row(host, gid, run_id, both, "swap", "agy", 0, sources=[C], verdict="high",
           contexts={C: "diff", A: "repo"}, diff_no_output=dno)  # fmt: skip
    fx.row(host, gid, run_id, both, "base", None, 1, sources=[C], verdict="high",
           contexts=base, diff_no_output=dno)  # fmt: skip
    fx.row(host, gid, run_id, both, "base", None, 1, sources=[A], verdict="wrong",
           contexts=base, diff_no_output=dno)  # fmt: skip
    fx.row(host, gid, run_id, both, "base", None, 1, sources=[C, A], verdict="high",
           contexts=base, diff_no_output=dno)  # fmt: skip
    fx.row(host, gid, run_id, both, "swap", "codex", 2, sources=[C], verdict="wrong",
           contexts={C: "repo", A: "diff"}, diff_no_output=dno)  # fmt: skip
    fx.row(host, gid, run_id, both, "swap", "codex", 2, sources=[A], verdict="high",
           contexts={C: "repo", A: "diff"}, diff_no_output=dno)  # fmt: skip


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fx = Fixture(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_stats(
        self,
        *args: str,
        targets: Optional[Dict[str, int]] = None,
        reconciler: Optional[str] = None,
    ):
        self.fx.write()
        proto = json.loads((TRIAL / "repo-access-v2.json").read_text())
        if targets is not None:
            proto["allocation"]["target_pairs"] = targets
        if reconciler is not None:
            proto["eligibility"]["reconciler_model"] = reconciler
        path = self.root / "protocol.json"
        path.write_text(json.dumps(proto))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stats.main([
                "--trial", "repo-access", "--protocol", str(path),
                "--store-dir", str(self.fx.store), "--trial-dir", str(self.fx.trial),
                "--ledger", str(self.fx.ledger),
                "--rows-file", str(self.fx.rows_file),
                "--record-dir", str(self.fx.record_dir),
                "--runs-dir", str(self.fx.runs_dir), *args,
            ])  # fmt: skip
        return code, out.getvalue(), err.getvalue()


class AttributionTests(Case):
    def test_base_and_swap_credit_the_right_reviewer_and_arm(self):
        two_reviewer_grading(self.fx)
        recs = self.fx.records()
        codex, agy = recs["codex"].analysed, recs["agy"].analysed
        self.assertEqual(len(codex), 1)
        self.assertEqual(sorted(codex[0]["diff"]["grades"]), ["high", "high"])
        self.assertEqual(codex[0]["repo"]["grades"], ["wrong"])
        self.assertEqual(sorted(agy[0]["diff"]["grades"]), ["high", "wrong"])
        # The swap-codex packet's "high" under agy's "diff" label is not
        # counted again, for agy or anyone.
        self.assertEqual(agy[0]["repo"]["grades"], ["high"])
        for p in codex + agy:
            for arm in ("diff", "repo"):
                self.assertEqual(p[arm]["outcome"], "ok")
                self.assertTrue(p[arm]["terminal"])
            an.pair_from_dict(p)  # the analysis accepts the record as built

    def test_live_findings_that_stood_in_are_never_the_diff_childs(self):
        # The base packet graded codex's live findings (two highs), since its
        # diff child left no output. Whether that child failed is the store's
        # to say.
        two_reviewer_grading(self.fx, dno=[LABEL["codex"]])
        recs = self.fx.records()
        self.assertEqual(recs["codex"].missing, {("diff", "not in the base run"): 1})
        self.assertEqual(recs["codex"].all_pairs[0]["diff"]["grades"], [])
        for event in self.fx.events["codex"]:
            if event.get("child") == "diff" and event["disposition"] == "ran":
                event["disposition"] = "timed-out"
        recs = self.fx.records()
        diff = recs["codex"].analysed[0]["diff"]
        self.assertEqual((diff["outcome"], diff["grades"]), ("timed_out", []))
        self.assertEqual(recs["codex"].analysed[0]["repo"]["grades"], ["wrong"])
        self.assertEqual(
            sorted(recs["agy"].analysed[0]["diff"]["grades"]), ["high", "wrong"]
        )
        m = an.arm_metrics([an.pair_from_dict(recs["codex"].analysed[0])], "diff")
        self.assertEqual((m.failures, m.grades), (1, 0))

    def test_store_failure_keeps_its_reason_and_crossover_maps_to_failed(self):
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex", diff="timed-out", repo="crossed-over",
                       diff_reason="deadline", repo_reason="ran diff-only")  # fmt: skip
        self.fx.enroll("h1", "r3", "codex", diff="ran", repo="abandoned")
        # r2/r3 have no grading at all; r3's diff child ran, so its findings
        # are missing, while r2's two children are known failures.
        recs = self.fx.records(["codex"])["codex"]
        by_id = {p["pair_id"]: p for p in recs.all_pairs}
        r2 = by_id["h1/r2/codex"]
        self.assertEqual(
            (r2["diff"]["outcome"], r2["diff"]["reason"]), ("timed_out", "deadline")
        )
        self.assertEqual(
            (r2["repo"]["outcome"], r2["repo"]["reason"]),
            ("failed", "crossed-over: ran diff-only"),
        )
        self.assertIn(r2, recs.analysed)
        r3 = by_id["h1/r3/codex"]
        self.assertNotIn(r3, recs.analysed)
        self.assertEqual(recs.missing, {("diff", "no synced manifest"): 1})
        self.assertEqual(
            (r3["repo"]["outcome"], r3["repo"]["reason"]), ("abandoned", "abandoned")
        )

    def test_a_driver_skip_row_is_never_a_childs_failure(self):
        # The driver graded nothing for codex, so it left one no-input row
        # under a grading of its own, with no manifest.
        gap = "no synced manifest"
        for i, (diff, repo, missing) in enumerate((
            ("timed-out", "ran", {("repo", gap): 1}),
            ("ran", "timed-out", {("diff", gap): 1}),
            ("ran", "ran", {("diff", gap): 1, ("repo", gap): 1}),
            ("timed-out", "failed", {}),
        )):  # fmt: skip
            with self.subTest(diff=diff, repo=repo):
                root = self.root / str(i)
                root.mkdir()
                fx = Fixture(root)
                fx.enroll("h1", "r1", "codex", diff=diff, repo=repo)
                fx.row(
                    "h1", "gx", "r1", ["codex"], "swap", "codex", None,
                    status="no-input",
                )  # fmt: skip
                recs = fx.records(["codex"])["codex"]
                self.assertEqual(recs.missing, missing)
                names = {"ran": "ok", "timed-out": "timed_out", "failed": "failed"}
                p = recs.all_pairs[0]
                self.assertEqual(
                    (p["diff"]["outcome"], p["repo"]["outcome"]),
                    (names[diff], names[repo]),
                )

    def test_a_no_input_swap_is_a_failure_only_when_the_store_says_so(self):
        both = ["codex"]
        C = LABEL["codex"]
        self.fx.enroll("h1", "r1", "codex")
        self.fx.enroll("h1", "r2", "codex", repo="failed")
        for gid, run_id in (("g1", "r1"), ("g2", "r2")):
            self.fx.manifest("h1", gid, run_id, both, [
                {"dispatch_index": 0, "packet": "base", "target": None, "labels": [C],
                 "labels_with_findings": [C], "contexts": {C: "diff"}},
            ])  # fmt: skip
            self.fx.row(
                "h1", gid, run_id, both, "base", None, 0, sources=[C], verdict="high"
            )
            self.fx.row(
                "h1", gid, run_id, both, "swap", "codex", None, status="no-input"
            )
        recs = self.fx.records(["codex"])["codex"]
        self.assertEqual(recs.missing, {("repo", "no swap run"): 1})
        ran, failed = recs.all_pairs
        for p, outcome in ((ran, "ok"), (failed, "failed")):
            self.assertEqual(p["diff"]["grades"], ["high"])
            self.assertEqual((p["repo"]["outcome"], p["repo"]["grades"]), (outcome, []))

    def test_two_gradings_for_one_pair_is_missing(self):
        two_reviewer_grading(self.fx, gid="g1")
        C = LABEL["codex"]
        self.fx.manifest("h1", "g2", "r1", ["codex"], [
            {"dispatch_index": 0, "packet": "base", "target": None, "labels": [C],
             "labels_with_findings": [], "contexts": {C: "diff"}},
        ])  # fmt: skip
        recs = self.fx.records(["codex"])["codex"]
        self.assertEqual(recs.analysed, [])
        self.assertEqual(
            recs.missing, {("diff", "two gradings"): 1, ("repo", "two gradings"): 1}
        )

    def test_missing_base_run_is_missing_data_for_the_diff_arm(self):
        two_reviewer_grading(self.fx)
        self.fx.lines["h1"] = [
            r for r in self.fx.lines["h1"]
            if not (r["type"] == "grade" and r["packet"] == "base")
        ]  # fmt: skip
        recs = self.fx.records(["codex"])["codex"]
        self.assertEqual(recs.missing, {("diff", "base run has no record"): 1})

    def test_findings_no_verdict_names_are_missing_not_zero(self):
        # The base run lists agy's label with findings, but the grader lost
        # every verdict naming it: agy's diff arm is missing, not empty.
        two_reviewer_grading(self.fx)
        A = LABEL["agy"]
        self.fx.lines["h1"] = [
            r for r in self.fx.lines["h1"]
            if not (r["type"] == "grade" and r["packet"] == "base"
                    and A in (r["sources"] or []))
        ]  # fmt: skip
        recs = self.fx.records()
        self.assertEqual(recs["agy"].missing, {("diff", "ungraded findings"): 1})
        self.assertEqual(recs["agy"].analysed, [])
        self.assertEqual(recs["codex"].missing_pairs, 0)


class LoadingTests(Case):
    def test_two_hosts_load_together_and_a_recovered_row_grades_the_run(self):
        two_reviewer_grading(self.fx, host="h1", run_id="r1", gid="g1")
        # Host h2: codex alone; its swap run first lost (missing), then
        # recovered, appended after the missing row as R records it.
        C = LABEL["codex"]
        self.fx.enroll("h2", "r9", "codex")
        self.fx.manifest("h2", "g9", "r9", ["codex"], [
            {"dispatch_index": 0, "packet": "base", "target": None, "labels": [C],
             "labels_with_findings": [C], "contexts": {C: "diff"}},
            {"dispatch_index": 1, "packet": "swap", "target": "codex", "labels": [C],
             "labels_with_findings": [C], "contexts": {C: "repo"}},
        ])  # fmt: skip
        self.fx.row(
            "h2", "g9", "r9", ["codex"], "base", None, 0, sources=[C], verdict="wrong"
        )
        self.fx.row("h2", "g9", "r9", ["codex"], "swap", "codex", 1, status="missing")
        recs = self.fx.records(["codex"])["codex"]
        self.assertEqual(recs.missing, {("repo", "swap run missing"): 1})
        self.fx.row("h2", "g9", "r9", ["codex"], "swap", "codex", 1, sources=[C],
                    verdict="high", recovered=True)  # fmt: skip
        recs = self.fx.records(["codex"])["codex"]
        self.assertEqual(recs.missing_pairs, 0)
        self.assertEqual(
            [p["pair_id"] for p in recs.analysed], ["h1/r1/codex", "h2/r9/codex"]
        )
        self.assertEqual(recs.analysed[1]["repo"]["grades"], ["high"])
        self.assertEqual(recs.analysed[1]["diff"]["grades"], ["wrong"])

    def test_other_trial_versions_and_torn_lines_are_ignored(self):
        two_reviewer_grading(self.fx)
        manifest, swap_codex = self.fx.lines["h1"][0], self.fx.lines["h1"][-2]
        assert swap_codex["target"] == "codex" and swap_codex["sources"] == [
            LABEL["codex"]
        ]
        # A v0 manifest ahead of the v1 one (the first copy wins) that runs no
        # codex swap, and a v0 grade for codex's swap run: each would change
        # codex's repo arm if its trial_version filter were gone.
        self.fx.lines["h1"].insert(0, dict(manifest, trial_version="v0", runs=[
            r for r in manifest["runs"] if r["target"] != "codex"]))  # fmt: skip
        self.fx.write()
        with (self.fx.trial / "h1.jsonl").open("a") as fh:
            fh.write(json.dumps(dict(swap_codex, trial_version="v0", status="missing",
                                     sources=None, verdict=None)) + "\n")  # fmt: skip
            fh.write('{"type": "grade", "torn\n')
        files = rec.read_trial_files(self.fx.trial)
        self.assertEqual(files.skipped, 1)
        folded = rec.fold_grades(files.grades, TV)
        manifests, bad = rec.index_manifests(files.manifests, TV)
        pairs = rec.store_pairs_from_dir(self.fx.store, TV, ["codex"])
        out = rec.build(pairs, folded, manifests, store.TERMINAL)["codex"]
        self.assertEqual(out.missing_pairs, 0)
        self.assertEqual(out.analysed[0]["repo"]["grades"], ["wrong"])


class ReportTests(Case):
    def test_no_synced_manifest_is_missing_by_arm_and_withholds_the_decision(self):
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex")  # ran, ran; no grading synced
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("enrolled 2 of 2 pairs; analysed 1", out)
        self.assertIn(
            "missing data: 1 pair(s) (diff: no synced manifest 1; repo: no synced manifest 1)",
            out,
        )
        self.assertIn("decision: undefined", out)
        self.assertIn("missing data: a child is non-terminal or a grade is lost", out)
        self.assertIn(
            "estimates cover the 1 analysed pairs only; 1 pair(s) with missing data are excluded.",
            out,
        )

    def test_non_terminal_child_at_target_is_not_reported_as_no_missing_data(self):
        two_reviewer_grading(self.fx)
        self.fx.enroll(
            "h1", "r2", "codex", diff="launched", repo="launched"
        )  # still running
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("analysed 2; non-terminal children 2", out)
        self.assertIn(
            "missing data: none recorded; 2 non-terminal child(ren) withhold the decision",
            out,
        )
        self.assertNotIn("missing data: none\n", out)
        self.assertIn("decision: undefined", out)
        # The sensitivity section repeats the caveat over its own pairs.
        self.assertIn(
            "  2 non-terminal child(ren) among them count as assignments", out
        )

    def test_a_known_failure_counts_when_its_pair_lost_a_grade(self):
        # Ten pairs; in the tenth the repo child timed out and the base run
        # lost its grade, so nine are analysed and none of those failed.
        for i in range(10):
            two_reviewer_grading(self.fx, run_id=f"r{i}", gid=f"g{i}")
        for event in self.fx.events["codex"]:
            if (event["pair_key"]["run_id"], event.get("child")) == ("r9", "repo"):
                if event["disposition"] == "ran":
                    event.update(disposition="timed-out", data={"reason": "deadline"})
        for row in self.fx.lines["h1"]:
            if row["grading_id"] == "g9" and row.get("packet") == "base":
                row.update(status="missing", verdict=None, sources=None)
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 10, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("analysed 9;", out)
        self.assertIn(
            "failures and failure rates cover the 10 pairs whose two outcomes "
            "are known.",
            out,
        )
        self.assertIn(
            "failures by pair: neither 9, diff only 0, repo only 1, both 0", out
        )
        self.assertIn("  repo  timed_out  deadline: 1", out)
        self.assertRegex(out, r"(?m)^repo\s+9\s.*\s1\s+10\.0%$")
        # 1/10 repo, 0/10 diff. P(no failure in a draw) = 0.9^10 = 35%, so the
        # bootstrap's lower bound is 0.
        self.assertRegex(out, r"failure rate \(pp\)\s+\+10\.0\s+\[?\+?0\.0")
        low, high = an.failure_difference_interval(an.FailureTable(9, 0, 1, 0))
        self.assertIn(stats.interval(low, high, stats.pp), out)
        # Lost data still withholds adoption.
        self.assertIn("decision: undefined", out)

    def test_a_non_terminal_pair_has_no_known_outcomes(self):
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex", diff="launched", repo="launched")
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("failures and failure rates cover the 1 pairs", out)
        self.assertIn("failures by pair: neither 1,", out)

    def test_estimates_wait_for_the_target(self):
        two_reviewer_grading(self.fx)
        code, out, _ = self.run_stats(
            "--reviewer", "agy", targets={"codex": 5, "agy": 5}
        )
        self.assertEqual(code, 0)
        self.assertIn("enrolled 1 of 5 pairs", out)
        self.assertIn("estimates withheld until the target is enrolled", out)
        self.assertNotIn("decision:", out)

    def test_full_report_at_target(self):
        two_reviewer_grading(self.fx)
        code, out, _ = self.run_stats(targets={"codex": 1, "agy": 1})
        self.assertEqual(code, 0, out)
        self.assertIn("repo-access trial (repo-access-v2): agy", out)
        self.assertIn("repo-access trial (repo-access-v2): codex", out)
        # codex: diff 2 grades (0 wrong), repo 1 grade (1 wrong) -> +100.0 pp.
        self.assertRegex(out, r"wrong share \(pp\)\s+\+100\.0")
        self.assertIn("missing data: none", out)
        self.assertIn("decision: ", out)

    def test_unreadable_store_is_exit_2(self):
        self.fx.write()
        (self.fx.store / "pairs" / TV).mkdir(parents=True, exist_ok=True)
        (self.fx.store / "pairs" / TV / "codex.jsonl").write_text("not json\n")
        code, _, err = self.run_stats("--reviewer", "codex")
        self.assertEqual(code, 2)
        self.assertIn("reservation store (codex)", err)

    def test_unset_store_remote_is_exit_2(self):
        proto = json.loads((TRIAL / "repo-access-v2.json").read_text())
        proto["reservation_store"]["remote"] = None
        path = self.root / "protocol.json"
        path.write_text(json.dumps(proto))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stats.main(
                [
                    "--trial",
                    "repo-access",
                    "--protocol",
                    str(path),
                    "--trial-dir",
                    str(self.fx.trial),
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("no reservation_store.remote", err.getvalue())

    def test_reviewer_without_trial_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                stats.main(["--reviewer", "codex"])
        self.assertEqual(cm.exception.code, 2)


class WaitReplayReportTests(Case):
    def test_replay_section_at_target(self):
        """r1 (two_reviewer_grading) has no child end times, so it is not
        analysed. r2, by hand: observed claude 100, agy 130, codex 160,
        prereqs 90 -> codex last, gap 30, exclusive 30. codex's repo child
        ended 50 s before its diff child, so it replays at 110 -> agy last,
        gap 20, exclusive 20; reconciliation 160 -> 130, shift -30."""
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex", diff_end=1000.0, repo_end=950.0)
        self.fx.run("h1", "r1", 90, {"claude": 100, "codex": 160, "agy": 130})
        self.fx.run("h1", "r2", 90, {"claude": 100, "codex": 160, "agy": 130,
                                     "copilot": None})  # fmt: skip
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("wait replay (codex): 1 of 2 pairs analysed", out)
        self.assertIn("not analysed: diff finish not recorded 1", out)
        self.assertIn(
            "last finisher changed in 1 of 1; reconciliation start, replayed − "
            "observed: mean -30.0 s, median -30.0 s",
            out,
        )
        observed = out.split("  observed")[1].split("  replayed")[0]
        replayed = out.split("  replayed")[1].split("timeout waits")[0]
        self.assertRegex(
            observed, r"codex\s+1\s+1\s+100\.0%\s+1\s+30\.0\s+30\.0\s+30\.0"
        )
        self.assertRegex(observed, r"agy\s+1\s+0\s+0\.0%\s+0\s+—\s+—\s+0\.0")
        self.assertRegex(replayed, r"agy\s+1\s+1\s+100\.0%\s+1\s+20\.0\s+20\.0\s+20\.0")
        self.assertRegex(replayed, r"codex\s+1\s+0\s+0\.0%\s+0\s+—\s+—\s+0\.0")
        self.assertNotIn("copilot", observed)
        self.assertIn("runs in the observed table: 1 of 1;", out)
        self.assertIn("timeout waits, observed: none", out)
        self.assertIn("run rows: 2 from 1 ledger file(s)", out)

    def test_replay_waits_for_the_target(self):
        two_reviewer_grading(self.fx)
        self.fx.run("h1", "r1", 90, {"claude": 100, "codex": 160})
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 5, "agy": 5}
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("wait replay", out)

    def test_unreadable_ledger_fails_only_once_the_replay_is_due(self):
        two_reviewer_grading(self.fx)
        self.fx.run("h1", "r1", 90, {"claude": 100, "codex": 160})
        bad = self.root / "bad.jsonl"
        bad.write_bytes(b"\xff\xfe not utf-8\n")
        code, out, _ = self.run_stats(
            "--reviewer", "codex", "--ledger", str(bad), targets={"codex": 5, "agy": 5}
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("run rows:", out)
        code, _, err = self.run_stats(
            "--reviewer", "codex", "--ledger", str(bad), targets={"codex": 1, "agy": 1}
        )
        self.assertEqual(code, 2)
        self.assertIn("ledger:", err)

    def test_timeout_wait_is_counted_apart_from_the_table(self):
        """r2, by hand: claude 100, codex timed out at 1000, prereqs 90 ->
        an observed timeout wait, exclusive 1000 - max(90, 100) = 900. codex's
        repo child ran and ended with its diff child, so codex replays at 1000
        as `ran`: replayed codex last, gap 900, in the table."""
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex", diff_end=1000.0, repo_end=1000.0)
        self.fx.run("h1", "r1", 90, {"claude": 100, "codex": 160})
        self.fx.run("h1", "r2", 90, {"claude": 100, "codex": (1000, "timed-out")})
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("runs in the observed table: 0 of 1;", out)
        self.assertIn("runs in the replayed table: 1 of 1;", out)
        self.assertIn(
            "timeout waits, observed: 1 (codex 1), mean exclusive 900.0 s; "
            "left out of the table",
            out,
        )
        self.assertIn("timeout waits, replayed: none", out)

    def test_a_synced_row_from_another_host_replays(self):
        """r2 of test_replay_section_at_target, recorded on h2 and read only
        as the sync's redaction leaves it."""
        self.fx.enroll("h2", "r2", "codex", diff_end=1000.0, repo_end=950.0)
        two_reviewer_grading(self.fx)
        self.fx.run("h2", "r2", 90, {"claude": 100, "codex": 160, "agy": 130}, pr=7)
        self.fx.runs = [ledger_sync.redact(r) for r in self.fx.runs]
        self.assertNotIn("pr", self.fx.runs[0])
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("wait replay (codex): 1 of 2 pairs analysed", out)
        self.assertIn("not analysed: run row not found 1", out)
        self.assertNotIn("no readiness fields", out)

    def test_row_without_readiness_is_named(self):
        two_reviewer_grading(self.fx)
        self.fx.runs.append({"type": "run", "schema": 1, "run_id": "r1",
                             "host": "h1", "reviewers": []})  # fmt: skip
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 1, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("wait replay (codex): 0 of 1 pairs analysed", out)
        self.assertIn("not analysed: no readiness fields 1", out)


def stamp_usage(fx: Fixture, gid: str, attempt: str, *counts: Any,
                recovered: Optional[bool] = None) -> None:  # fmt: skip
    """Give every grade row of `gid` (only its recovery rows, or only its
    originals, when `recovered` says) one attempt's usage fields."""
    for lines in fx.lines.values():
        for row in lines:
            if row["type"] != "grade" or row["grading_id"] != gid:
                continue
            if recovered is not None and row.get("recovered", False) != recovered:
                continue
            row.update(dict(zip(rec.USAGE_FIELDS, counts), usage_attempt=attempt))


class GradingUsageTests(Case):
    def usage(self) -> Dict[Any, Any]:
        self.fx.write()
        files = rec.read_trial_files(self.fx.trial)
        manifests, _ = rec.index_manifests(files.manifests, TV)
        return rec.grading_usage(files.grades, manifests, TV)

    def test_a_recovery_adds_its_attempt_to_the_original(self):
        """g1's original rows: grader 9000/1000, matcher 2000/400. A recovery
        of its base run: grader 500/50, matcher 0/0. Sum 9500/1050, 2000/400;
        g1 enrolled codex and agy."""
        two_reviewer_grading(self.fx)
        stamp_usage(self.fx, "g1", "a1", 9000, 1000, 2000, 400)
        self.fx.row("h1", "g1", "r1", ["codex", "agy"], "base", None, 1,
                    status="missing", recovered=True)  # fmt: skip
        stamp_usage(self.fx, "g1", "a2", 500, 50, 0, 0, recovered=True)
        self.assertEqual(
            self.usage()[("h1", "g1")],
            {"grader_input_tokens": 9500, "grader_output_tokens": 1050,
             "matcher_input_tokens": 2000, "matcher_output_tokens": 400,
             "enrolled": 2},
        )  # fmt: skip

    def test_an_unknown_count_or_a_row_without_the_fields_is_unknown(self):
        """An attempt whose grader count is null leaves the grader unknown
        and the matcher known; rows that predate the fields leave every
        count unknown, never zero."""
        two_reviewer_grading(self.fx)
        stamp_usage(self.fx, "g1", "a1", None, None, 2000, 400)
        got = self.usage()[("h1", "g1")]
        self.assertIsNone(got["grader_input_tokens"])
        self.assertEqual(got["matcher_input_tokens"], 2000)

        self.fx.lines["h1"].clear()
        two_reviewer_grading(self.fx, run_id="r2", gid="g2")
        self.assertEqual(
            [k for k, v in self.usage()[("h1", "g2")].items() if v is not None],
            ["enrolled"],
        )


class CostReportTests(Case):
    def cost_fixture(self) -> None:
        """r1 (two_reviewer_grading) carries no timings or usage. r2: both
        codex children ran, diff 100 s (prep 10, dispatch 80) with usage
        1000/400/200, repo 160 s (prep 20, dispatch 130) with 3000/1000/300.
        r3: diff ran with no timing and verified zero usage; repo timed out.
        By hand, codex: diff timed [100], repo timed [160]; within pair
        +60 over 1 of 3 pairs. Tokens, diff: 3 terminal, input known 1000
        and 0 -> 500.0 (partial: 2 of 3); repo: input known 3000 -> 3000.0
        (partial: 1 of 3). Paired input: r2 only, +2000, total 4000."""
        two_reviewer_grading(self.fx)

        def usage(i: int, c: int, o: int) -> Dict[str, Any]:
            return {"usage": "reported", "input_tokens": i,
                    "cached_input_tokens": c, "output_tokens": o}  # fmt: skip

        self.fx.enroll(
            "h1", "r2", "codex",
            diff_data={"elapsed_s": 100.0, "prep_s": 10.0, "dispatch_s": 80.0,
                       **usage(1000, 400, 200)},
            repo_data={"elapsed_s": 160.0, "prep_s": 20.0, "dispatch_s": 130.0,
                       **usage(3000, 1000, 300)},
        )  # fmt: skip
        self.fx.enroll(
            "h1", "r3", "codex", repo="timed-out",
            diff_data={"usage": "zero", "input_tokens": 0,
                       "cached_input_tokens": 0, "output_tokens": 0},
            repo_data={"elapsed_s": 900.0},
        )  # fmt: skip

    def test_cost_section_at_target(self):
        """Live time, by hand: r1 300 s, r2 120 s, r3 unstamped; over [120,
        300] the median is the 1st, p90 the ceil(1.8) = 2nd. Grading usage:
        g1 (codex and agy enrolled) grader 9000/1000, matcher 2000/400, so
        r1's codex pair is charged half of each; r2 and r3 have no grading."""
        self.cost_fixture()
        self.fx.run("h1", "r1", 0, {}, invoked_at=1000, reconciled_at=1300)
        self.fx.run("h1", "r2", 0, {}, invoked_at=0, reconciled_at=120)
        self.fx.run("h1", "r3", 0, {})
        stamp_usage(self.fx, "g1", "a1", 9000, 1000, 2000, 400)
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 3, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("elapsed (codex):", out)
        self.assertRegex(
            out, r"diff\s+1\s+100\.0\s+100\.0\s+10\.0\s+10\.0\s+80\.0\s+80\.0"
        )
        self.assertRegex(
            out, r"repo\s+1\s+160\.0\s+160\.0\s+20\.0\s+20\.0\s+130\.0\s+130\.0"
        )
        self.assertIn(
            "counted apart, diff: timed out 0, no report 0, missing 2, not terminal 0",
            out,
        )
        self.assertIn(
            "counted apart, repo: timed out 1, no report 0, missing 1, not terminal 0",
            out,
        )
        self.assertIn(
            "within pair, repo − diff: 1 of 3 pairs with both children timed; "
            "median +60.0 s [+60.0, +60.0], p90 +60.0 s",
            out,
        )
        self.assertIn(
            "live co-review, invocation to first reconciled report: 2 of 3 runs "
            "stamped; median 120.0 s, p90 300.0 s; counted apart: run row not "
            "found 0, not stamped 1",
            out,
        )
        self.assertIn("500.0 (partial: 2 of 3)", out)
        self.assertIn("3000.0 (partial: 1 of 3)", out)
        self.assertIn(
            "input, 1 of 3 pairs with both counts known: repo − diff +2000.0 "
            "[+2000.0, +2000.0]; reviewer total per pair 4000.0",
            out,
        )
        self.assertIn(
            "grading usage per pair, apart from the reviewer's: 1 of 3 pairs "
            "known; input 5500.0, output 700.0 (grader 4500.0/500.0, matcher "
            "1000.0/200.0)",
            out,
        )

    def test_partial_prep_and_dispatch_coverage_is_labelled(self):
        """r2's repo child ran with an elapsed_s but no prep_s: prep covers 0
        of its 1 timed child, dispatch 1 of 1. The diff arm is fully covered,
        so it gets no line."""
        two_reviewer_grading(self.fx)
        self.fx.enroll(
            "h1", "r2", "codex",
            diff_data={"elapsed_s": 100.0, "prep_s": 10.0, "dispatch_s": 80.0},
            repo_data={"elapsed_s": 160.0, "dispatch_s": 130.0},
        )  # fmt: skip
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn(
            "partial coverage, repo: prep over 0 of 1 timed, dispatch over 1 of 1",
            out,
        )
        self.assertNotIn("partial coverage, diff", out)

    def test_costs_wait_for_the_target(self):
        self.cost_fixture()
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 5, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("elapsed (codex)", out)
        self.assertNotIn("tokens (codex)", out)


class UniqueHighTests(Case):
    def test_unique_high_counts_the_reviewers_own_high_findings(self):
        """In two_reviewer_grading, base: C high alone, A wrong alone, C+A
        high together; swap agy: A high alone, C high alone (C is the diff
        label there); swap codex: C wrong alone, A high alone. codex diff
        credits C: one high alone (the C+A one is shared) -> 1; codex repo:
        C wrong -> 0. agy diff: A wrong, C+A shared -> 0; agy repo: A high
        alone -> 1. The sidecar covers every store pair, with its run."""
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex")
        got = self.fx.records()
        self.assertEqual(got["codex"].unique_high["h1/r1/codex"],
                         {"diff": 1, "repo": 0})  # fmt: skip
        self.assertEqual(got["agy"].unique_high["h1/r1/agy"],
                         {"diff": 0, "repo": 1})  # fmt: skip
        self.assertEqual(got["codex"].unique_high["h1/r2/codex"],
                         {"diff": 0, "repo": 0})  # fmt: skip
        self.assertEqual(got["codex"].pair_runs["h1/r2/codex"], ("h1", "r2"))
        self.assertEqual(set(got["codex"].pair_runs), set(got["codex"].unique_high))
        for pair in got["codex"].all_pairs:  # the pair dicts keep their form
            an.pair_from_dict(pair)

    def test_cli_versions_come_from_both_childrens_stamps(self):
        self.fx.enroll("h1", "r1", "codex",
                       diff_data={"cli_version": "0.177.4"},
                       repo_data={"cli_version": "0.177.4"})  # fmt: skip
        self.fx.enroll("h1", "r2", "codex",
                       diff_data={"cli_version": "0.177.4"},
                       repo_data={"cli_version": "0.178.0"})  # fmt: skip
        self.fx.enroll("h1", "r3", "codex")
        got = self.fx.records()["codex"].cli_versions
        # Matching stamps give the version; a mismatch or none is None.
        self.assertEqual(
            got,
            {"h1/r1/codex": "0.177.4", "h1/r2/codex": None, "h1/r3/codex": None},
        )

    def test_strata_come_from_the_children_that_recorded_a_model(self):
        ran = {"model_family": "m1", "effort": "high"}
        setup = {"cli_version": "0.177.4"}  # failed before the builder returned
        want = {
            "agreed": (ran, ran, ("m1", "high")),
            "diff-setup-failed": (setup, ran, ("m1", "high")),
            "repo-setup-failed": (ran, None, ("m1", "high")),
            "no-fields": (setup, setup, None),
            "no-data": (None, None, None),
            "null-effort": (ran, dict(ran, effort=None), None),
            "empty-family": (dict(ran, model_family=""), None, None),
            "efforts-differ": (ran, dict(ran, effort="low"), None),
        }
        for run_id, (diff, repo, _) in want.items():
            self.fx.enroll("h1", run_id, "codex", diff_data=diff, repo_data=repo)
        self.assertEqual(
            self.fx.records()["codex"].strata,
            {f"h1/{run_id}/codex": w[2] for run_id, w in want.items()},
        )

    def test_model_ids_and_plugin_versions(self):
        ran = {"model_id": "m1-high", "plugin_version": "2.1.0"}
        setup = {"plugin_version": "2.1.0"}  # failed before the builder returned
        # run_id: (diff data, repo data, model_id, plugin version)
        want = {
            "agreed": (ran, ran, "m1-high", "2.1.0"),
            "setup-failed": (setup, ran, "m1-high", "2.1.0"),
            "no-fields": (None, None, None, None),
            "null": (ran, {"model_id": None, "plugin_version": None}, None, None),
            "empty": (ran, {"model_id": "", "plugin_version": ""}, None, None),
            "differ": (ran, {"model_id": "m2", "plugin_version": "2.2.0"}, None, None),
            # Every launched child is stamped, so one without a stamp decides.
            "one-stamp": (ran, {"model_id": "m1-high"}, "m1-high", None),
        }
        for run_id, (diff, repo, _, _) in want.items():
            self.fx.enroll("h1", run_id, "codex", diff_data=diff, repo_data=repo)
        got = self.fx.records()["codex"]
        for name, at in (("model_ids", 2), ("plugin_versions", 3)):
            with self.subTest(sidecar=name):
                self.assertEqual(
                    getattr(got, name),
                    {f"h1/{run_id}/codex": w[at] for run_id, w in want.items()},
                )

    def test_grading_models_come_from_the_pairs_one_manifest(self):
        models = {"grader_model": "g", "matcher_model": "mt", "reconciler_model": "rc"}
        gradings: Dict[str, List[Dict[str, Any]]] = {
            "recorded": [models],
            "no-fields": [{}],
            "null": [{k: None for k in models}],
            "malformed": [{k: ["g"] for k in models}],
            "two-gradings": [models, models],
            "no-grading": [],
        }
        for run_id, manifests in gradings.items():
            self.fx.enroll("h1", run_id, "codex")
            for i, fields in enumerate(manifests):
                self.fx.manifest("h1", f"{run_id}-{i}", run_id, ["codex"], [], **fields)
        got = self.fx.records()["codex"]
        for name, value in (
            ("graders", "g"),
            ("matchers", "mt"),
            ("reconcilers", "rc"),
        ):
            with self.subTest(sidecar=name):
                self.assertEqual(
                    getattr(got, name),
                    {
                        f"h1/{run_id}/codex": value if run_id == "recorded" else None
                        for run_id in gradings
                    },
                )
        self.assertEqual(
            got.manifested,
            {f"h1/{r}/codex" for r in ("recorded", "no-fields", "null", "malformed")},
        )


def codex_grading(fx: Fixture, run_id: str, model: Dict[str, Any],
                  diff: List[str], repo: List[str],
                  repo_data: Optional[Dict[str, Any]] = None,
                  **grading: Any) -> None:  # fmt: skip
    """One review with codex alone enrolled on `model`: its diff child holds
    the grades `diff`, its repo child `repo`. `model` is both children's store
    data, `repo_data` more for the repo child; `grading` is the manifest's
    model fields."""
    C, who = LABEL["codex"], ["codex"]
    fx.enroll("h1", run_id, "codex", diff_data=dict(model),
              repo_data={**model, **(repo_data or {})})  # fmt: skip
    fx.manifest("h1", run_id, run_id, who, [
        {"dispatch_index": 0, "packet": "base", "target": None, "labels": [C],
         "labels_with_findings": [C] if diff else [], "contexts": {C: "diff"}},
        {"dispatch_index": 1, "packet": "swap", "target": "codex", "labels": [C],
         "labels_with_findings": [C] if repo else [], "contexts": {C: "repo"}},
    ], **grading)  # fmt: skip
    if not diff:
        fx.row("h1", run_id, run_id, who, "base", None, 0)
    if not repo:
        fx.row("h1", run_id, run_id, who, "swap", "codex", 1)
    for verdict in diff:
        fx.row("h1", run_id, run_id, who, "base", None, 0, sources=[C],
               verdict=verdict, contexts={C: "diff"})  # fmt: skip
    for verdict in repo:
        fx.row("h1", run_id, run_id, who, "swap", "codex", 1, sources=[C],
               verdict=verdict, contexts={C: "repo"})  # fmt: skip


class StratifiedReportTests(Case):
    def report(self, *groups: Any) -> str:
        """The codex report at target over (family, effort, pairs, diff grades,
        repo grades) groups, one review a pair. The first two reviews share a
        PR; each other review has its own."""
        n = 0
        for family, effort, pairs, diff, repo in groups:
            for _ in range(pairs):
                n += 1
                codex_grading(
                    self.fx, f"r{n}", {"model_family": family, "effort": effort},
                    diff, repo,
                )  # fmt: skip
                self.fx.run("h1", f"r{n}", 0, {}, repo="A", pr=max(n, 2))
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": n, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        return out

    def test_strata_and_residual_at_target(self):
        """m1/high (15): all wrong in both arms, 1 finding against 3 -> 0.
        m1/low (15): all high in both -> 0. m2/high (8) and m2/low (7) merge
        into a residual of 15: diff 0/15, repo 15/15 -> +100. Primary: 15/45 =
        +33.3 pp, in every draw. (Pooled: diff 15/45, repo 60/75 = +46.7.)

        The first two reviews share a PR, so the first-review check has 14
        m1/high pairs, which now merge too: a residual of 29, diff 14/29, repo
        57/57 -> +15/29, and m1/low at 0. Primary: 15/44 = +34.1 pp. (Pooled
        over those 44: diff 14/44, repo 57/72 = +47.3.)"""
        out = self.report(
            ("m1", "high", 15, ["wrong"], ["wrong"] * 3),
            ("m1", "low", 15, ["high"], ["high"]),
            ("m2", "high", 8, ["high"], ["wrong"]),
            ("m2", "low", 7, ["high"], ["wrong"]),
        )
        self.assertRegex(out, r"wrong share \(pp\)\s+\+33\.3\s+\[\+33\.3, \+33\.3\]")
        for line in (
            "  strata in the estimate: m1 / high (15 pairs), m1 / low (15 pairs), "
            "residual (15 pairs)",
            "  the arm table's wrong shares are pooled over every stratum, so this "
            "row need not equal their difference",
            "  residual stratum: 15 of 45 pairs (33.3%), pooled over",
            "    m2 / high: 8 pairs; wrong of grades: diff 0 of 8, repo 8 of 8",
            "    m2 / low: 7 pairs; wrong of grades: diff 0 of 7, repo 7 of 7",
            "  left out: none",
            "  draws that dropped a stratum: 0 of 10000; undefined draws: 0",
            "nearest-rank percentiles; the wrong share resamples pairs within "
            "strata, the other bootstrap rows over all pairs; the Newcombe row is "
            "a paired score interval",
            "  first review per PR: kept 44 of 45 analysed pairs; dropped 1 repeat",
            "    primary, repo − diff, wrong share: +34.1 pp [",
            "    strata formed again over the kept pairs; 44 of 44 are in a stratum "
            "the estimate uses",
        ):
            self.assertIn("\n" + line if line.startswith(" ") else line, out)

    def test_first_review_check_says_when_a_stratum_drops_out(self):
        # Dropping one repeat review leaves m1/high 14 pairs: a residual under
        # 15, which the check leaves out.
        out = self.report(
            ("m1", "high", 15, ["wrong"], ["wrong"]),
            ("m1", "low", 15, ["high"], ["high"]),
        )
        self.assertIn(
            "\n    strata formed again over the kept pairs; 15 of 29 are in a "
            "stratum the estimate uses",
            out,
        )

    def test_first_review_check_is_silent_about_strata_when_there_is_one(self):
        out = self.report(("m1", "high", 3, ["wrong"], ["wrong"]))
        self.assertIn("\n  first review per PR: kept 2 of 3", out)
        self.assertNotIn("strata formed again", out)
        self.assertNotIn("pooled over every stratum", out)

    def test_left_out_strata_are_listed_with_their_counts(self):
        ok = ("ok", None, True)
        for graded, repo, why in (
            (("wrong",), "repo 3 of 3", "under 15 pairs"),
            ((), "repo 0 of 0", "no grades in an arm, under 15 pairs"),
        ):
            pairs = [
                an.Pair(f"{key}{i}", "codex", an.Child(("high",), *ok),
                        an.Child(() if key == "a" else graded, *ok))
                for key, n in (("a", 15), ("b", 3)) for i in range(n)
            ]  # fmt: skip
            strata = {p.pair_id: ("m1", p.pair_id[0]) for p in pairs}
            lines = stats.render_strata(an.stratified_primary(pairs, strata, 20))
            with self.subTest(why=why):
                self.assertIn(
                    "  strata in the estimate: none, so there is no estimate", lines
                )
                at = lines.index("  left out of the estimate and the draws:")
                self.assertEqual(
                    lines[at + 1 :],
                    [
                        "    m1 / a: 15 pairs; wrong of grades: diff 0 of 15, repo 0 "
                        "of 0 (no grades in an arm)",
                        "    residual: 3 pairs; wrong of grades: diff 0 of 3, "
                        f"{repo} ({why})",
                        "  draws that dropped a stratum: 20 of 20; undefined draws: 20",
                    ],
                )


TERRA, SOL, ASTRA_M = "gpt-6.1-terra", "gpt-6.3-sol", "gpt-6.3-astra"


class SecondaryReportTests(Case):
    def test_each_dimension_estimates_fifteen_pairs_and_counts_fourteen(self):
        """15 reviews with one value in every dimension (diff right, repo
        wrong: +100 in every draw), then 14 with another."""
        for i in range(29):
            k = "1" if i < 15 else "2"
            codex_grading(
                self.fx, f"r{i:02d}",
                {"model_id": f"id{k}", "model_family": f"m{k}", "effort": f"e{k}",
                 "plugin_version": f"2.{k}.0"},
                ["high"], ["wrong"],
                grader_model=f"g{k}", matcher_model=f"mt{k}", reconciler_model=f"rc{k}",
            )  # fmt: skip
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 29})
        self.assertEqual(code, 0, out)
        for heading, big, small in (
            ("model family", "m1", "m2"),
            ("effort within model family", "m1 / e1", "m2 / e2"),
            ("reconciler", "rc1", "rc2"),
            ("grader, the model asked for", "g1", "g2"),
            ("matcher, the model asked for", "mt1", "mt2"),
            ("plugin version", "2.1.0", "2.2.0"),
        ):
            with self.subTest(dimension=heading):
                self.assertIn(
                    f"\n  by {heading} (analysed pairs):\n"
                    f"    {big}: +100.0 pp [+100.0, +100.0]; estimate over 15 of 15 "
                    "pairs, 1 stratum\n"
                    f"    under 15 pairs, counted only: {small} 14\n",
                    out,
                )

        # The decision is given the same inputs with and without them.
        rec_ = self.fx.records(["codex"])["codex"]
        bare = dataclasses.replace(
            rec_, model_ids={}, plugin_versions={}, graders={}, matchers={},
            reconcilers={}, manifested=set(),
        )  # fmt: skip
        calls = []
        for given in (rec_, bare):
            with mock.patch.object(an, "decide", wraps=an.decide) as decide:
                lines = stats.render_trial(given, 29, TV)
            at = next(i for i, v in enumerate(lines) if v.startswith("decision: "))
            calls.append((decide.call_args_list, lines[at : lines.index("", at)]))
        self.assertEqual(len(calls[0][0]), 1)
        self.assertEqual(calls[0], calls[1])

    def test_multi_dimension_report(self):
        """69 reviews in this order, one finding an arm except astra's repo
        child, which has none (T = terra, S = sol, A = astra):

          pairs  model     diff   repo   grader  plugin
          15     T / high  wrong  wrong  g1      2.1.0
          10     T / low   high   wrong  g1      2.1.0
           5     S / high  high   high   g1      2.1.0
          10     S / low   high   wrong  g2      2.2.0
          10     T / low   high   wrong  g2      2.2.0
           4     S / high  high   high   -       -
          15     A / high  high   -      g4      2.1.0

        g1 (30): T / high 0 (15 pairs), a residual of 15 with diff 0/15, repo
        10/15 -> (0 + 66.7) / 2 = +33.3. g2 (20): one residual of 20, +100.
        g4: astra alone, no repo grades. The one matcher (69): T / high 0
        (15), T / low +100 (20), residual sol 0/19 against 10/19 (19) ->
        (20 + 10) / 54 = +55.6; astra left out. Off target: 19 + 15 = 34 of
        69. Seconds: high 100 -> 150, low 200 -> 260; 39 pairs ran high."""
        n = 0
        for count, family, effort, diff, repo, grader, version in (
            (15, TERRA, "high", ["wrong"], ["wrong"], "g1", "2.1.0"),
            (10, TERRA, "low", ["high"], ["wrong"], "g1", "2.1.0"),
            (5, SOL, "high", ["high"], ["high"], "g1", "2.1.0"),
            (10, SOL, "low", ["high"], ["wrong"], "g2", "2.2.0"),
            (10, TERRA, "low", ["high"], ["wrong"], "g2", "2.2.0"),
            (4, SOL, "high", ["high"], ["high"], None, None),
            (15, ASTRA_M, "high", ["high"], [], "g4", "2.1.0"),
        ):
            high = effort == "high"
            for _ in range(count):
                n += 1
                data = {
                    "model_id": family, "model_family": family, "effort": effort,
                    "elapsed_s": 100 if high else 200, "usage": "reported",
                    "input_tokens": 1000 if high else 3000,
                    "cached_input_tokens": 0, "output_tokens": 10,
                }  # fmt: skip
                if version:
                    data["plugin_version"] = version
                codex_grading(
                    self.fx, f"r{n:02d}", data, diff, repo,
                    {"elapsed_s": 150 if high else 260,
                     "input_tokens": 1500 if high else 4000},
                    matcher_model="mt1", reconciler_model="rc1",
                    **({"grader_model": grader} if grader else {}),
                )  # fmt: skip
        self.assertEqual(n, 69)
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 69})
        self.assertEqual(code, 0, out)
        left_out = (
            f"      left out: {ASTRA_M} / high: 15 pairs; wrong of grades: diff 0 of "
            "15, repo 0 of 0 (no grades in an arm)"
        )
        for pattern in (
            # The secondary cells.
            r"    g1: \+33\.3 pp \[\+\d+\.\d, \+\d+\.\d\]; estimate over 30 of 30 "
            r"pairs, 2 strata; residual share 50\.0% of the cell\n",
            r"    g2: \+100\.0 pp \[\+100\.0, \+100\.0\]; estimate over 20 of 20 "
            r"pairs, 1 stratum; residual share 100\.0% of the cell\n",
            r"    g4: no estimate over its 15 pairs\n"
            + left_out.replace("(", r"\(").replace(")", r"\)")
            + "\n",
            r"    under 15 pairs, counted only: unknown 4 \(grader not recorded 4\)\n",
            r"    mt1: \+55\.6 pp \[\+\d+\.\d, \+\d+\.\d\]; estimate over 54 of 69 "
            r"pairs, 3 strata; residual share 27\.5% of the cell\n"
            + left_out.replace("(", r"\(").replace(")", r"\)")
            + "\n",
            r"    under 15 pairs, counted only: unknown 4\n",
            # Reviewer by grader.
            r"  reviewer model by grader, counts of the 69 store pairs:\n",
            rf"    {TERRA}\s+g1\s+25\n    {TERRA}\s+g2\s+10\n",
            rf"    {SOL}\s+g1\s+5\n    {SOL}\s+g2\s+10\n"
            rf"    {SOL}\s+unknown \(grader not recorded\)\s+4\n",
            # Cost within effort, the pooled figure first.
            r"  elapsed seconds by reviewer effort \(store pairs\):\n.*\n.*\n"
            r"    pooled\s+69\s+69\s+100\.0\s+200\.0\s+69\s+150\.0\s+260\.0\s+69"
            r"\s+\+50\.0\s+\[\+50\.0, \+60\.0\]\n"
            r"    high\s+39\s+39\s+100\.0\s+100\.0\s+39\s+150\.0\s+150\.0\s+39"
            r"\s+\+50\.0\s+\[\+50\.0, \+50\.0\]\n"
            r"    low\s+30\s+30\s+200\.0\s+200\.0\s+30\s+260\.0\s+260\.0\s+30"
            r"\s+\+60\.0\s+\[\+60\.0, \+60\.0\]\n",
            r"  tokens by reviewer effort \(store pairs\), mean per assignment:\n"
            r".*\n.*\n    pooled\s+69\s+1869\.6\s+2587\.0\s+\+717\.4\s.*\n"
            r"    high\s+39\s+1000\.0\s+1500\.0\s+\+500\.0\s.*\n"
            r"    low\s+30\s+3000\.0\s+4000\.0\s+\+1000\.0\s",
            # Drift.
            r"  drift, counts of the 69 store pairs:\n",
            rf"    {TERRA}\s+35\n    {ASTRA_M}\s+15\n    {SOL}\s+19\n",
            r"    2\.1\.0\s+45\n    2\.2\.0\s+20\n    unknown\s+4\n",
            rf"    enrollment order\s+{TERRA}\s+{ASTRA_M}\s+{SOL}\n.*\n"
            r"    1-50\s+35\s+0\s+15\n    51-69\s+0\s+15\s+4\n",
            # Off target.
            rf"\noff target: 34 of 69 store pairs \(49\.3%\) did not run {TERRA} at "
            r"any effort, which the pair target was sized on\n",
        ):
            self.assertRegex(out, pattern)

    def test_a_sparse_cell_says_why_its_interval_is_undefined(self):
        """15 reviews whose repo child graded a finding in the first alone, so a
        draw without that pair has no repo grades."""
        for i in range(15):
            codex_grading(
                self.fx, f"r{i:02d}", {"model_family": "m1", "effort": "e1"},
                ["high"], [] if i else ["wrong"], grader_model="g1",
            )  # fmt: skip
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 15})
        self.assertEqual(code, 0, out)
        found = re.search(
            r"    g1: \+100\.0 pp undefined; estimate over 15 of 15 pairs, 1 "
            r"stratum; draws that dropped a stratum: (\d+) of 10000, undefined (\d+)\n",
            out,
        )
        assert found is not None, out
        self.assertGreater(int(found[1]), 0)
        self.assertEqual(found[1], found[2])

    def test_an_unknown_grader_says_whether_the_pair_was_graded(self):
        codex_grading(self.fx, "r1", {}, ["high"], ["high"])
        self.fx.enroll("h1", "r2", "codex", diff="failed", repo="failed")
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn("unknown 2 (grader not recorded 1, not graded 1)", out)
        self.assertRegex(out, r"unknown\s+unknown \(grader not recorded\)\s+1\n")
        self.assertRegex(out, r"unknown\s+unknown \(not graded\)\s+1\n")
        # Neither pair recorded a model, so nothing is known to be off target.
        self.assertNotIn("off target", out)

    def test_off_target_note(self):
        hydrogen, terra = ("gemini-4-hydrogen", "high"), (TERRA, "xhigh")
        for reviewer, on, off, n_off, n_unknown, noted in (
            ("agy", hydrogen, ("gemini-4-hydrogen", "low"), 21, 0, True),
            ("agy", hydrogen, ("gemini-4-hydrogen", "low"), 20, 0, False),
            ("codex", terra, (SOL, "high"), 21, 0, True),
            ("codex", terra, (SOL, "high"), 20, 0, False),
            ("codex", terra, (SOL, "high"), 21, 79, True),
            ("codex", terra, (SOL, "high"), 0, 100, False),
        ):
            with self.subTest(reviewer=reviewer, off=n_off, unknown=n_unknown):
                ran = [off] * n_off + [None] * n_unknown
                ran += [on] * (100 - len(ran))
                ids = [f"p{i}" for i in range(100)]
                given = rec.ReviewerRecords(
                    reviewer, 100, [], [{"pair_id": i} for i in ids], {}, 0,
                    strata=dict(zip(ids, ran)),
                )  # fmt: skip
                lines = stats.render_off_target(given)
                self.assertEqual(len(lines), int(noted))
                if noted:
                    self.assertIn("off target: 21 of 100 store pairs (21.0%)", lines[0])
                    self.assertEqual(
                        "79 more are of unknown model or effort" in lines[0],
                        n_unknown == 79,
                    )


class SensitivityReportTests(Case):
    def sensitivity_fixture(self, **second: Any) -> None:
        """r1 and r2 are two_reviewer_grading reviews of the same PR, repo A:
        in each codex's diff child holds [high, high] and its repo child
        [wrong]."""
        two_reviewer_grading(self.fx)
        two_reviewer_grading(self.fx, run_id="r2", gid="g2")
        self.fx.run("h1", "r1", 0, {}, repo="A", pr=5)
        self.fx.run("h1", "r2", 0, {}, repo="A", **{"pr": 5, **second})

    def test_sensitivity_section_at_target(self):
        """Both pairs are analysed. diff: 2 assignments, 4 grades (all high),
        no not-applicable or out-of-scope, 2 per assignment, unique-high 1 + 1
        = 2 (1 per assignment); repo: 2 grades (2 wrong), unique-high 0. Both
        pairs are repo A (enrolled mix A 2): diff wrong 0/4, repo wrong 2/2,
        standardized +100 pp. The PR repeats, so the first-review check keeps
        r1 alone: diff 0/2, repo 1/1, +100 pp."""
        self.sensitivity_fixture()
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn(
            "sensitivity (codex): secondary outcomes and robustness checks over the "
            "2 analysed pairs",
            out,
        )
        self.assertRegex(
            out, r"diff\s+2\s+4\s+0 \(0\.0%\)\s+0 \(0\.0%\)\s+2\.000\s+2\s+1\.000"
        )
        self.assertRegex(
            out, r"repo\s+2\s+2\s+0 \(0\.0%\)\s+0 \(0\.0%\)\s+1\.000\s+0\s+0\.000"
        )
        self.assertIn(
            "findings on stubbed generated paths: not recorded (the grade rows "
            "carry no generated-path field)",
            out,
        )
        self.assertRegex(out, r"A\s+2\s+4\s+0\s+4\s+0\s+2\s+2\s+0\s+0")
        self.assertIn("diff 0.0%, repo 100.0%, +100.0 pp [+100.0, +100.0]", out)
        self.assertIn(
            "eligible repos (grades in both arms): A; excluded: none; covers 100.0% "
            "of the enrolled mix; 0 analysed pair(s) with an unknown repo left out",
            out,
        )
        self.assertIn(
            "first review per PR: kept 1 of 2 analysed pairs; dropped 1 repeat "
            "review(s); 0 not identifiable by repo and PR, all kept",
            out,
        )
        self.assertIn(
            "primary, repo − diff, wrong share: +100.0 pp [+100.0, +100.0]", out
        )

    def test_counts_by_cli_version(self):
        """The two reviews ran on different codex versions, so each version
        row holds one pair: diff [high, high], repo [wrong]."""
        two_reviewer_grading(self.fx, cli="0.177.4")
        two_reviewer_grading(self.fx, run_id="r2", gid="g2", cli="0.178.0")
        self.fx.run("h1", "r1", 0, {}, repo="A", pr=5)
        self.fx.run("h1", "r2", 0, {}, repo="A", pr=6)
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn("counts by codex CLI version (from the store):", out)
        self.assertRegex(out, r"0\.177\.4\s+1\s+2\s+0\s+2\s+0\s+1\s+1\s+0\s+0")
        self.assertRegex(out, r"0\.178\.0\s+1\s+2\s+0\s+2\s+0\s+1\s+1\s+0\s+0")

    def test_a_synced_row_without_a_pr_is_not_identifiable(self):
        """r2's row has no pr (the sync drops it), so neither pair is
        identifiable and both stay."""
        two_reviewer_grading(self.fx)
        two_reviewer_grading(self.fx, run_id="r2", gid="g2")
        self.fx.run("h1", "r1", 0, {}, repo="A")
        self.fx.run("h1", "r2", 0, {}, repo="A")
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertIn(
            "kept 2 of 2 analysed pairs; dropped 0 repeat review(s); 2 not "
            "identifiable by repo and PR, all kept",
            out,
        )

    def test_a_run_with_no_row_is_counted_unknown(self):
        two_reviewer_grading(self.fx)
        two_reviewer_grading(self.fx, run_id="r2", gid="g2")
        self.fx.run("h1", "r1", 0, {}, repo="A", pr=5)
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"unknown\s+1\s+2\s+0\s+2\s+0\s+1\s+1\s+0\s+0")
        self.assertIn("1 analysed pair(s) with an unknown repo left out", out)
        self.assertNotIn("non-terminal child(ren) among them", out)
        # A resample of the unknown pair alone has no eligible repo.
        self.assertIn("+100.0 pp undefined", out)

    def test_sensitivity_waits_for_the_target(self):
        self.sensitivity_fixture()
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 5, "agy": 1}
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("sensitivity (codex)", out)


class DescriptiveReportTests(Case):
    def descriptive_fixture(self) -> None:
        """codex alone, two reviews. r1 graded here (h1), with claude as
        Reviewer B; r2 graded on h2, whose rows this host does not hold.

        r1 base run, against the live grade the ledger holds:
          [B] f.py:1 high          live [claude] high   -> same grade
          [C] f.py:10 high         live [codex] medium  -> differs
          [C] gen/x.py:3 wrong     live [codex] high    -> omitted path
          [C] k.py:3 high          live [codex] high    -> same grade
        r1 swap run (codex): [B] f.py:1 high; [C] f.py:10 high; [C] h.py:1 high.
        """
        C, B = LABEL["codex"], "Reviewer B"
        self.fx.local_hosts = ["h1"]
        for host, run_id, gid in (("h1", "r1", "g1"), ("h2", "r2", "g2")):
            self.fx.enroll(host, run_id, "codex")
            self.fx.manifest(host, gid, run_id, ["codex"], [
                {"dispatch_index": 0, "packet": "base", "target": None,
                 "labels": [B, C], "labels_with_findings": [B, C],
                 "contexts": {B: None, C: "diff"}},
                {"dispatch_index": 1, "packet": "swap", "target": "codex",
                 "labels": [B, C], "labels_with_findings": [B, C],
                 "contexts": {B: None, C: "repo"}},
            ])  # fmt: skip
            for packet, index, rows in (
                ("base", 0, [([B], "f.py", 1, "high", "b-f1", False),
                             ([C], "f.py", 10, "high", "null deref", False),
                             ([C], "gen/x.py", 3, "wrong", "gen", True),
                             ([C], "k.py", 3, "high", "overflow", False)]),
                ("swap", 1, [([B], "f.py", 1, "high", "b-f1", False),
                             ([C], "f.py", 10, "high", "null deref here", False),
                             ([C], "h.py", 1, "high", "leak", False)]),
            ):  # fmt: skip
                target = "codex" if packet == "swap" else None
                for sources, file, line, verdict, issue, omitted in rows:
                    self.fx.row(host, gid, run_id, ["codex"], packet, target, index,
                                sources=sources, verdict=verdict, file=file,
                                line=line, issue=issue, omitted=omitted)  # fmt: skip
            self.fx.run(host, run_id, 0, {})
        for sources, file, line, verdict in (
            (["claude"], "f.py", 1, "high"),
            (["codex"], "f.py", 10, "medium"),
            (["codex"], "gen/x.py", 3, "high"),
            (["codex"], "k.py", 3, "high"),
        ):
            self.fx.runs.append({"type": "finding", "run_id": "r1", "host": "h1",
                                 "sources": sources, "human_corroborated": False,
                                 "file": file, "line": line, "verdict": verdict,
                                 "issue": "live"})  # fmt: skip
        self.fx.record_dir.mkdir()
        (self.fx.record_dir / "r1.mapping.json").write_text(json.dumps(
            {B: {"name": "claude", "kind": "agent"}, C: {"name": "codex", "kind": "agent"}}
        ))  # fmt: skip
        grade_dir = self.fx.runs_dir / "r1" / "grade"
        grade_dir.mkdir(parents=True)
        live = [{"file": "f.py", "line": 1, "issue": "live b-f1", "severity": "high"},
                {"file": "f.py", "line": 10, "issue": "live deref", "severity": "medium"},
                {"file": "k.py", "line": 3, "issue": "live overflow", "severity": "high"},
                {"file": "gen/x.py", "line": 3, "issue": "live gen", "severity": "high"}]  # fmt: skip
        (grade_dir / "live-findings.json").write_text(json.dumps(live))
        # The call grade.match made for codex: a = its repo highs with a
        # same-file candidate (f.py:10); b = the live report and the base
        # verdicts naming C that share f.py. It matched the repo high to the
        # live entry and to the diff instance's f.py:10 high.
        call = {"grading_id": "g1", "call": 1, "purpose": "live:codex",
                "input": {"a": [{"id": 0, "file": "f.py", "line": 10,
                                 "issue": "null deref here"}],
                          "b": [{"id": 0, "file": "f.py", "line": 1, "issue": "live b-f1"},
                                {"id": 1, "file": "f.py", "line": 10, "issue": "live deref"},
                                {"id": 2, "file": "f.py", "line": 10, "issue": "null deref"}]},
                "output": '{"pairs": [[0, 1], [0, 2]]}'}  # fmt: skip
        (grade_dir / "matcher.jsonl").write_text(json.dumps(call) + "\n")

    def test_descriptive_section_at_target(self):
        """Grader noise over r1 (r2 is h2's): compared f.py:1, f.py:10, k.py:3
        = 3, same grade f.py:1 and k.py:3 = 2 (66.7%); gen/x.py:3 cites an
        omitted path, left out; live medium -> base high once. Overlap over
        the 2 analysed pairs, r1 compared: diff highs f.py:10, k.py:3; repo
        highs f.py:10, h.py:1; the record pairs f.py:10 with f.py:10, so 1
        issue both, k.py:3 diff only, h.py:1 repo only. r2 is not covered."""
        self.descriptive_fixture()
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        for line in (
            "descriptive (codex): grader noise and high-finding overlap; neither "
            "changes a grade",
            "grader noise (harness difference plus noise): live grade versus "
            "base-run grade of the same finding (sources and location)",
            "gradings: 1 covered on this host; not covered: not in this host's "
            "rows file 1; base packet not the live input: 0, left out",
            "same grade: 2 of 3 matched findings (66.7%)",
            "left out: 1 citing an omitted path, 0 human-only, 0 with an unmapped "
            "label, 0 sharing an identity; live findings left out: 0 with an "
            "unmapped source, 0 sharing an identity; unpartnered: 0 base-only, "
            "0 live-only",
            "different grade (live -> base): medium -> high 1",
            "overlap of high findings over the 2 analysed pairs (the grading's "
            "recorded matcher calls, replayed):",
            "compared: 1 pair(s) (2 diff highs, 2 repo highs); not compared: "
            "none; not covered: not in this host's rows file 1",
            "issues found by both instances: 1; by the diff instance only: 1; by "
            "the repo instance only: 1",
        ):
            self.assertIn(line, out)

    def test_grader_noise_label_names_model_difference_when_models_differ(self):
        # The rendered report, not noise_sources() alone: a live reconciler
        # that is not the grader's model (astra's) adds model difference.
        self.descriptive_fixture()
        code, out, _ = self.run_stats(
            "--reviewer", "codex", targets={"codex": 2}, reconciler="gpt-6.3-astra"
        )
        self.assertEqual(code, 0, out)
        self.assertIn(
            "grader noise (model difference plus harness difference plus noise): "
            "live grade versus base-run grade",
            out,
        )
        self.assertNotIn("grader noise (harness difference plus noise)", out)

    def plan_grader(self, model: str) -> None:
        for line in self.fx.lines["h1"]:
            if line["type"] == "manifest":
                line["grader_model"] = model

    def test_grader_noise_label_follows_the_models_each_row_records(self):
        """A v2 cohort, whose protocol names one model for both: the rows'
        own fields and the manifest's planned grader decide."""
        self.descriptive_fixture()
        self.plan_grader("model-a")
        base = [r for r in self.fx.local if r["packet"] == "base"]
        harness = "grader noise (harness difference plus noise)"
        model = "grader noise (model difference plus harness difference plus noise)"
        for live, graders, want in (
            ("model-a", ["model-a"], harness),
            ("model-a", ["model-b"], model),
            # An extra model beside the planned grader changes nothing, and is
            # never the one compared.
            ("model-a", ["a-helper", "model-a"], harness),
            ("model-b", ["model-a"], model),
            ("model-b", ["model-a", "model-b"], model),
            # The live reconciler ran, but not the planned grader.
            ("model-b", ["model-b"], model),
            ("model-a", None, model),
            (None, ["model-a"], model),
        ):
            with self.subTest(live=live, graders=graders):
                for r in base:
                    r.update(reconciler_model=live, grader_models=graders)
                code, out, _ = self.run_stats(
                    "--reviewer", "codex", targets={"codex": 2}
                )
                self.assertEqual(code, 0, out)
                self.assertIn(want, out)

    def test_a_manifest_without_a_grader_takes_the_protocols(self):
        self.descriptive_fixture()
        pinned = json.loads((TRIAL / "repo-access-v2.json").read_text())["models"][
            "grader"
        ]
        for r in self.fx.local:
            r.update(reconciler_model=pinned, grader_models=["a-helper", pinned])
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn("grader noise (harness difference plus noise)", out)

    def test_one_differing_row_is_enough_for_model_difference(self):
        self.descriptive_fixture()
        self.plan_grader("model-a")
        for r in self.fx.local:
            r.update(reconciler_model="model-a", grader_models=["model-a"])
        last = [r for r in self.fx.local if r["packet"] == "base"][-1]
        last["grader_models"] = ["model-b"]
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn("grader noise (model difference plus", out)

    def test_without_the_mapping_only_enrolled_labels_are_known(self):
        """With r1's mapping gone, Reviewer B (claude) is unmapped: f.py:1
        leaves the comparison, so 1 of 2 (50.0%)."""
        self.descriptive_fixture()
        (self.fx.record_dir / "r1.mapping.json").unlink()
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn("same grade: 1 of 2 matched findings (50.0%)", out)
        self.assertIn("0 human-only, 1 with an unmapped label", out)
        # The live claude finding at f.py:1 has no mapped source left.
        self.assertIn("live findings left out: 1 with an unmapped source", out)
        self.assertIn("unpartnered: 0 base-only, 0 live-only", out)

    def test_base_packet_not_the_live_input_is_left_out(self):
        """r1's rows say its base packet was not the live input: the one
        covered grading is left out whole, so nothing is compared."""
        self.descriptive_fixture()
        for row in self.fx.local:
            row["base_matches_live"] = False
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn("base packet not the live input: 1, left out", out)
        self.assertIn("same grade: 0 of 0 matched findings", out)

    def test_live_run_absent_or_synced_is_not_covered(self):
        """r1's ledger rows without a file (a synced copy), then with no run
        row at all: r1 joins r2 as not covered, under its own reason."""
        self.descriptive_fixture()
        for row in self.fx.runs:
            if row.get("type") == "finding":
                row.pop("file")
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn(
            "gradings: 0 covered on this host; not covered: ledger rows carry no "
            "location (a synced copy) 1, not in this host's rows file 1",
            out,
        )
        self.fx.runs[:] = [r for r in self.fx.runs
                           if (r.get("host"), r.get("run_id")) != ("h1", "r1")]  # fmt: skip
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn(
            "not covered: live run not in the ledger 1, not in this host's rows file 1",
            out,
        )

    def test_a_diff_arm_without_output_is_not_compared(self):
        """r1's rows list codex's label in diff_no_output: its pair has no
        diff instance to compare, so overlap compares nothing."""
        self.descriptive_fixture()
        for row in self.fx.local:
            row["diff_no_output"] = [LABEL["codex"]]
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 2})
        self.assertEqual(code, 0, out)
        self.assertIn(
            "compared: 0 pair(s) (0 diff highs, 0 repo highs); not compared: an "
            "arm has no graded output 1; not covered: not in this host's rows "
            "file 1",
            out,
        )

    def test_a_list_valued_host_is_skipped_and_the_report_renders(self):
        """A row whose host is a list, in R and in the ledger, changes no line
        of the descriptive section."""

        def section() -> str:
            code, out, err = self.run_stats("--reviewer", "codex", targets={"codex": 2})
            self.assertEqual(code, 0, out + err)
            start = out.index("descriptive (codex)")
            return out[start : out.index("trial files:", start)]

        self.descriptive_fixture()
        clean = section()
        self.fx.local.append(dict(self.fx.local[0], host=["h1"]))
        for row in [r for r in self.fx.runs if r["host"] == "h1"]:
            self.fx.runs.append(dict(row, host=["h1"]))
        self.assertEqual(section(), clean)

    def test_descriptive_waits_for_the_target(self):
        self.descriptive_fixture()
        code, out, _ = self.run_stats("--reviewer", "codex", targets={"codex": 5})
        self.assertEqual(code, 0, out)
        self.assertNotIn("descriptive (codex)", out)


class SafetyLookTests(Case):
    def fifty(self, repo_failures: int, last_terminal: bool = True) -> None:
        """50 codex pairs, each graded alone on its own run. The first
        `repo_failures` have a repo child that failed in the store, and a
        no-input row in place of its swap run."""
        C = LABEL["codex"]
        for i in range(50):
            run_id = f"r{i:02d}"
            gid = f"g{i:02d}"
            repo = "failed" if i < repo_failures else "ran"
            if i == 49 and not last_terminal:
                repo = "launched"
            self.fx.enroll("h1", run_id, "codex", repo=repo)
            runs = [{"dispatch_index": 0, "packet": "base", "target": None,
                     "labels": [C], "labels_with_findings": [], "contexts": {C: "diff"}}]  # fmt: skip
            if i >= repo_failures:
                runs.append({"dispatch_index": 1, "packet": "swap", "target": "codex",
                             "labels": [C], "labels_with_findings": [],
                             "contexts": {C: "repo"}})  # fmt: skip
            self.fx.manifest("h1", gid, run_id, ["codex"], runs)
            self.fx.row("h1", gid, run_id, ["codex"], "base", None, 0)
            if i >= repo_failures:
                self.fx.row("h1", gid, run_id, ["codex"], "swap", "codex", 1)
            else:
                self.fx.row("h1", gid, run_id, ["codex"], "swap", "codex", None,
                            status="no-input")  # fmt: skip

    def test_refuses_until_all_fifty_pairs_are_terminal(self):
        self.fifty(repo_failures=6, last_terminal=False)
        code, out, _ = self.run_stats("--reviewer", "codex", "--safety-look")
        self.assertEqual(code, 1)
        self.assertIn(
            "refused: 50 of the first 50 pairs enrolled, 1 of their children non-terminal",
            out,
        )
        self.assertNotIn("verdict", out)

    def test_refuses_with_fewer_than_fifty_pairs(self):
        two_reviewer_grading(self.fx)
        code, out, _ = self.run_stats("--reviewer", "codex", "--safety-look")
        self.assertEqual(code, 1)
        self.assertIn("refused: 1 of the first 50 pairs enrolled", out)

    def test_pause_when_repo_exceeds_diff_by_more_than_ten_points(self):
        self.fifty(repo_failures=6)  # 6/50 = 12 points over diff's 0
        code, out, _ = self.run_stats("--reviewer", "codex", "--safety-look")
        self.assertEqual(code, 0, out)
        self.assertIn("repo failures 6 (12.0%)", out)
        self.assertIn("verdict: pause", out)

    def test_exactly_ten_points_continues(self):
        self.fifty(repo_failures=5)
        code, out, _ = self.run_stats("--reviewer", "codex", "--safety-look")
        self.assertEqual(code, 0, out)
        self.assertIn("verdict: continue", out)


ASTRA = "repo-access-astra-v1"
V3 = "repo-access-v3"


class CohortTests(Case):
    """v2 and repo-access-astra-v1 are separate cohorts: each is analysed from
    its own records and reported as its own section, and a cohort with no
    enrolled pair leaves the default's report exactly as it was."""

    def protocols(self, targets: Dict[str, int]) -> List[Path]:
        paths = []
        for name in ("repo-access-v2.json", "repo-access-astra-v1.json"):
            proto = json.loads((TRIAL / name).read_text())
            proto["allocation"]["target_pairs"] = targets
            path = self.root / name
            path.write_text(json.dumps(proto))
            paths.append(path)
        return paths

    def stats(self, protocols: List[Path], *args: str):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stats.main(
                ["--trial", "repo-access"]
                + [a for p in protocols for a in ("--protocol", str(p))]
                + [
                    "--store-dir", str(self.fx.store),
                    "--trial-dir", str(self.fx.trial),
                    "--ledger", str(self.fx.ledger),
                    "--rows-file", str(self.fx.rows_file),
                    "--record-dir", str(self.fx.record_dir),
                    "--runs-dir", str(self.fx.runs_dir),
                    *args,
                ]
            )  # fmt: skip
        return code, out.getvalue(), err.getvalue()

    def add_astra(self) -> None:
        """An astra cohort of its own: two pairs per reviewer, graded on another
        host, written beside v2's records as that cohort's store file and
        that host's trial file. Built as a v2 fixture, then relabelled."""
        with tempfile.TemporaryDirectory() as tmp:
            other = Fixture(Path(tmp))
            two_reviewer_grading(other, host="h7", run_id="a1", gid="ga1")
            two_reviewer_grading(other, host="h7", run_id="a2", gid="ga2")
            other.write()
            relabel = lambda text: text.replace(f'"{TV}"', f'"{ASTRA}"')  # noqa: E731
            for path in sorted((other.store / "pairs" / TV).glob("*.jsonl")):
                dest = self.fx.store / "pairs" / ASTRA / path.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(relabel(path.read_text()))
            for path in sorted(other.trial.glob("*.jsonl")):
                (self.fx.trial / path.name).write_text(relabel(path.read_text()))

    def test_shipped_protocols_leave_the_v3_report_unchanged(self):
        # The real cohort list, against the real v3 protocol alone: with no
        # astra pair enrolled, not one byte of the report differs.
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex")
        self.fx.write()
        # The fixture's records are v2's; v3's have the same shape.
        (self.fx.store / "pairs" / TV).rename(self.fx.store / "pairs" / V3)
        for path in (
            *(self.fx.store / "pairs" / V3).glob("*.jsonl"),
            *self.fx.trial.glob("*.jsonl"),
        ):
            path.write_text(path.read_text().replace(f'"{TV}"', f'"{V3}"'))
        shipped = [TRIAL / f"{v}.core.json" for v in (V3, "repo-access-astra-v2")]
        self.assertEqual(list(stats.TRIAL_PROTOCOLS["repo-access"]), shipped)
        alone = self.stats(shipped[:1])
        both = self.stats([])
        self.assertEqual(alone, both)
        self.assertEqual(both[0], 0, both)
        self.assertIn(f"repo-access trial ({V3}): codex", both[1])
        self.assertIn("enrolled 2 of 285 pairs", both[1])
        self.assertNotIn("astra", both[1])

    def test_v2_report_unchanged_at_target_without_astra_pairs(self):
        two_reviewer_grading(self.fx)
        self.fx.write()
        v2, astra = self.protocols({"codex": 1, "agy": 1})
        alone = self.stats([v2])
        both = self.stats([v2, astra])
        self.assertEqual(alone, both)
        self.assertIn("decision: ", both[1])

    def test_cohorts_are_reported_separately_and_never_pooled(self):
        two_reviewer_grading(self.fx)  # v2: one pair per reviewer
        self.fx.write()
        self.add_astra()  # astra: two pairs per reviewer
        v2, astra = self.protocols({"codex": 1, "agy": 1})
        code, out, err = self.stats([v2, astra])
        self.assertEqual(code, 0, err)
        # The v2 section is the v2-only report, byte for byte.
        _, v2_only, _ = self.stats([v2])
        self.assertTrue(out.startswith(v2_only.rstrip("\n") + "\n\n"), out)
        astra_section = out[len(v2_only.rstrip("\n")) + 2 :]
        self.assertTrue(
            astra_section.startswith(f"cohort {ASTRA}: analysed on its own")
        )
        self.assertNotIn(TV + ")", astra_section)
        self.assertNotIn(ASTRA, v2_only)
        for reviewer in ("codex", "agy"):
            self.assertIn(f"repo-access trial ({TV}): {reviewer}", v2_only)
            self.assertIn(f"repo-access trial ({ASTRA}): {reviewer}", astra_section)
        # Each cohort counts its own pairs: 1 in v2, 2 in astra, never 3.
        self.assertIn("enrolled 1 of 1 pairs; analysed 1", v2_only)
        self.assertNotIn("enrolled 2", v2_only)
        self.assertIn("enrolled 2 of 1 pairs; analysed 2", astra_section)
        self.assertNotIn("enrolled 1 ", astra_section)
        self.assertNotIn("enrolled 3", out)
        self.assertNotIn("analysed 3", out)

    def test_reviewer_filter_applies_to_each_cohort(self):
        self.add_astra()
        v2, astra = self.protocols({"codex": 5, "agy": 5})
        code, out, err = self.stats([v2, astra], "--reviewer", "agy")
        self.assertEqual(code, 0, err)
        self.assertIn(f"repo-access trial ({TV}): agy", out)
        self.assertIn(f"repo-access trial ({ASTRA}): agy", out)
        self.assertNotIn("codex", out)

    def test_reviewer_filter_keeps_a_cohort_another_reviewer_started(self):
        two_reviewer_grading(self.fx)
        self.fx.write()
        self.add_astra()
        (self.fx.store / "pairs" / ASTRA / "codex.jsonl").unlink()  # agy only
        v2, astra = self.protocols({"codex": 5, "agy": 5})
        code, out, err = self.stats([v2, astra], "--reviewer", "codex")
        self.assertEqual(code, 0, err)
        self.assertIn(f"repo-access trial ({ASTRA}): codex", out)
        astra_section = out[out.index(f"cohort {ASTRA}") :]
        self.assertIn("enrolled 0 of 5 pairs", astra_section)
        self.assertNotIn("agy", out)

    def protocol_copy(self, name: str, **store: Any) -> Path:
        """A temporary copy of a shipped protocol with reservation_store
        patched, so a test never depends on what the shipped file names."""
        proto = json.loads((TRIAL / name).read_text())
        proto["reservation_store"].update(store)
        path = self.root / "copies" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(proto))
        return path

    def test_astra_without_a_store_remote_is_not_read(self):
        # A cohort whose protocol names no remote, with no local store to
        # stand in, is left out rather than failing the v2 report.
        proto = json.loads((TRIAL / "repo-access-astra-v1.json").read_text())
        proto["reservation_store"]["remote"] = None
        astra = self.root / "repo-access-astra-v1.json"
        astra.write_text(json.dumps(proto))
        args = stats.argparse.Namespace(store_dir=None)
        self.assertIsNone(stats.cohort_report(args, astra, ["codex"], ["codex"], False))

    def test_unreadable_astra_store_dir_keeps_the_v2_report(self):
        two_reviewer_grading(self.fx)
        self.fx.write()
        self.add_astra()
        v2, astra = self.protocols({"codex": 1, "agy": 1})
        alone = self.stats([v2])
        bad = self.fx.store / "pairs" / ASTRA / "codex.jsonl"
        bad.unlink()
        bad.mkdir()  # reading it raises, as an unreadable store copy does
        code, out, err = self.stats([v2, astra])
        self.assertEqual(alone[0], 0, alone)
        self.assertEqual(out, alone[1])  # v2's section, byte for byte
        self.assertNotIn(ASTRA, out)
        self.assertEqual(code, 2)
        self.assertIn("repo-access-astra-v1.json: reservation store (codex)", err)

    def test_unreadable_astra_protocol_keeps_the_v2_report(self):
        two_reviewer_grading(self.fx)
        self.fx.write()
        v2, _ = self.protocols({"codex": 1, "agy": 1})
        alone = self.stats([v2])
        malformed = self.root / "malformed.json"
        malformed.write_text(json.dumps({"trial_version": ASTRA}))  # no reviewers
        for second in (self.root / "missing.json", malformed):
            for args in ((), ("--reviewer", "agy")):
                with self.subTest(protocol=second.name, args=args):
                    code, out, err = self.stats([v2, second], *args)
                    self.assertEqual(out, self.stats([v2], *args)[1])
                    self.assertEqual(code, 2)
                    self.assertIn(f"co-review-stats --trial: {second}", err)
        self.assertEqual(alone[0], 0, alone)

    def unreachable_astra(self, *args: str):
        """v2 and astra read from their remotes, T in a temp dir: v2's remote
        answers with the fixture's pairs, astra's is a path with no repo, so
        its fetch fails for real. Returns the stats result, the state root
        each cohort's store read was given, and T."""
        state = self.root / "T"
        v2 = self.protocol_copy("repo-access-v2.json", remote="unused-v2-remote")
        astra = self.protocol_copy(
            "repo-access-astra-v1.json", remote=str(self.root / "missing.git")
        )
        real = rec.store_pairs_from_remote
        roots: Dict[str, Path] = {}

        def from_remote(remote, tv, reviewers, state_root):
            roots[tv] = Path(state_root)
            if tv == TV:
                return rec.store_pairs_from_dir(self.fx.store, tv, reviewers)
            return real(remote, tv, reviewers, state_root)

        with (
            mock.patch.object(rec, "STATE_ROOT", state),
            mock.patch.object(rec, "store_pairs_from_remote", from_remote),
        ):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stats.main(
                    ["--trial", "repo-access", "--protocol", str(v2),
                     "--protocol", str(astra),
                     "--trial-dir", str(self.fx.trial),
                     "--ledger", str(self.fx.ledger), *args]
                )  # fmt: skip
        return (code, out.getvalue(), err.getvalue()), roots, state

    def test_unreachable_astra_store_keeps_the_v2_report(self):
        two_reviewer_grading(self.fx)
        self.fx.enroll("h1", "r2", "codex")
        self.fx.write()
        for args in ((), ("--reviewer", "codex"), ("--safety-look",)):
            with self.subTest(args=args):
                (code, out, err), _, _ = self.unreachable_astra(*args)
                v2_only = self.stats([TRIAL / "repo-access-v2.json"], *args)
                # The v2 section is exactly the v2-only report.
                self.assertEqual(out, v2_only[1])
                self.assertNotIn(ASTRA, out)
                self.assertEqual(code, 2)
                self.assertTrue(
                    err.startswith(
                        "co-review-stats --trial: repo-access-astra-v1.json: "
                        "reservation store"
                    ),
                    err,
                )

    def test_astra_keeps_its_store_copy_and_run_files_under_its_own_root(self):
        # T/<trial_version>, as co-review-trial.py's version_root puts it:
        # the store clone at T/repo-access-astra-v1/store-clone and the runs
        # at T/repo-access-astra-v1/runs, never v2's T/store-clone or T/runs.
        two_reviewer_grading(self.fx)
        self.fx.write()
        _, roots, state = self.unreachable_astra()
        self.assertEqual(roots, {TV: state, ASTRA: state / ASTRA})
        self.assertTrue((state / ASTRA / "store-clone").exists())
        self.assertFalse((state / "store-clone").exists())
        with mock.patch.object(rec, "STATE_ROOT", state):
            ns = stats.argparse.Namespace(runs_dir=None)
            self.assertEqual(
                stats.cohort_runs_dir(ns, ASTRA, False), state / ASTRA / "runs"
            )
            self.assertEqual(stats.cohort_runs_dir(ns, TV, True), state / "runs")
        override = stats.argparse.Namespace(runs_dir=self.root / "runs")
        self.assertEqual(
            stats.cohort_runs_dir(override, ASTRA, False), self.root / "runs" / ASTRA
        )
        self.assertEqual(stats.cohort_runs_dir(override, TV, True), self.root / "runs")

    def test_grader_noise_names_model_difference_only_for_astra(self):
        v2 = json.loads((TRIAL / "repo-access-v2.json").read_text())
        astra = json.loads((TRIAL / "repo-access-astra-v1.json").read_text())
        # A row from before `reconciler_model` takes the protocol's models,
        # whatever grader it records.
        old = [mock.Mock(base=[{"grader_models": ["another-model"]}])]
        self.assertEqual(
            stats.noise_sources(v2, old, {}), "harness difference plus noise"
        )
        self.assertEqual(
            stats.noise_sources(astra, old, {}),
            "model difference plus harness difference plus noise",
        )

    def test_astra_harness_text_names_model_difference(self):
        v2 = json.loads((TRIAL / "repo-access-v2.json").read_text())
        astra = json.loads((TRIAL / "repo-access-astra-v1.json").read_text())
        text = astra["grading_packets"]["harness"]
        live = astra["eligibility"]["reconciler_model"]
        grader = astra["models"]["grader"]
        self.assertNotEqual(live, grader)
        for part in (live, grader, "model difference", "harness difference", "noise"):
            self.assertIn(part, text)
        self.assertNotIn("model difference", v2["grading_packets"]["harness"])


class LateAmendmentTests(Case):
    """The report names each amendment dated after a reviewer's safety look.
    50 codex pairs are enrolled, so codex has had its look and agy has not."""

    LOOK = 1_796_601_600  # 2026-12-07T00:00:00Z, when the 50th pair ended

    def setUp(self) -> None:
        super().setUp()
        for i in range(50):
            end = self.LOOK - i
            self.fx.enroll("h1", f"r{i}", "codex", diff_end=end, repo_end=end)
        self.fx.write()
        # v3's own files, under the version the fixture's records name.
        self.core_path = self.root / "split.core.json"
        ops = json.loads((TRIAL / f"{V3}.ops.json").read_text())
        ops["trial_version"] = TV
        self.ops = json.dumps(ops)
        core = json.loads((TRIAL / f"{V3}.core.json").read_text())
        core["trial_version"] = TV
        core["operations"]["initial_ops_sha256"] = self.sha256(self.ops)
        self.core_path.write_text(json.dumps(core))
        self.log: List[Dict[str, Any]] = []
        self.amend("freeze", "2026-12-01T00:00:00Z", self.ops)

    @staticmethod
    def sha256(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    def amend(self, reason: str, date: str, ops: Optional[str] = None) -> None:
        """Log the operations file with a new grader, or `ops`, as `amend`
        does."""
        last = self.log[-1] if self.log else None
        if ops is None:
            data = json.loads(self.ops)
            data["models"]["grader"] = f"grader-{len(self.log)}"
            ops = json.dumps(data)
        self.log.append(
            {
                "seq": len(self.log),
                "date": date,
                "reason": reason,
                "ops": json.loads(ops),
                "ops_sha256": self.sha256(ops),
                "previous_ops_sha256": last and last["ops_sha256"],
                "changed": [["models", "grader"]] if last else [],
            }
        )
        (self.root / "split.ops.json").write_text(ops)
        self.log_path = self.root / "split.amendments.jsonl"
        self.log_path.write_text("".join(json.dumps(e) + "\n" for e in self.log))

    def report(self, *args: str) -> Dict[str, List[str]]:
        """Each reviewer's report, as lines."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stats.main([
                "--trial", "repo-access", "--protocol", str(self.core_path),
                "--store-dir", str(self.fx.store), "--trial-dir", str(self.fx.trial),
                "--ledger", str(self.fx.ledger), *args,
            ])  # fmt: skip
        self.assertEqual(code, 0, err.getvalue())
        sections = out.getvalue().split(f"repo-access trial ({TV}): ")[1:]
        return {part.split("\n", 1)[0]: part.splitlines()[1:] for part in sections}

    def assert_amendments(self, reviewer: str, lines: List[str]) -> None:
        """The reviewer's report is the counts, `lines`, and the withholding
        line: no figure of either arm."""
        # The one footer follows the last reviewer's report.
        report = [
            line
            for line in self.report()[reviewer]
            if line and not line.startswith("trial files: ")
        ]
        self.assertTrue(report[0].startswith("enrolled "), report)
        self.assertTrue(report[1].startswith("missing data: "), report)
        self.assertEqual(report[2:-1], lines)
        self.assertTrue(report[-1].startswith("estimates withheld until"), report)

    def test_none(self) -> None:
        for reviewer in ("codex", "agy"):
            self.assert_amendments(reviewer, ["amendments after the safety look: none"])

    def test_one_before_the_look_is_not_listed(self) -> None:
        self.amend("grader retired", "2026-12-06T23:59:00Z")
        self.assert_amendments("codex", ["amendments after the safety look: none"])

    def test_one_after_the_look_is_listed_with_its_reason(self) -> None:
        self.amend("grader retired", "2026-12-06T23:59:00Z")
        self.amend("grader\nreplaced again", "2026-12-07T00:01:00Z")
        self.assert_amendments(
            "codex",
            [
                "amendments after the safety look: 1",
                "  2026-12-07T00:01:00Z  grader replaced again",
            ],
        )
        # agy has had no look, so nothing is after it.
        self.assert_amendments("agy", ["amendments after the safety look: none"])

    def test_it_lists_what_audit_does(self) -> None:
        self.amend("late", "2026-12-07T00:01:00Z")
        trial = stats._trial_cli()
        proto = trial.load_protocol(self.core_path)
        pairs = rec.store_pairs_from_dir(self.fx.store, TV, ["codex", "agy"])
        entries, _ = trial.read_amendment_log(self.log_path)
        audited = trial.accounting.amendment_checks(
            proto, entries, pairs, store.TERMINAL
        )["after_safety_look"]
        self.assertEqual([e["reviewers"] for e in audited], [["codex"]])
        self.assertEqual(
            stats.late_amendments(self.core_path, proto, pairs), (audited, [])
        )

    def test_a_broken_log_is_said_so(self) -> None:
        self.log_path.unlink()
        self.assert_amendments(
            "codex",
            [
                "amendments after the safety look: none",
                "  amendment log problem: split.amendments.jsonl: not found",
            ],
        )

    def test_a_single_file_protocol_has_no_line(self) -> None:
        code, out, _ = self.run_stats()
        self.assertEqual(code, 0)
        self.assertNotIn("amendment", out)


if __name__ == "__main__":
    unittest.main()
