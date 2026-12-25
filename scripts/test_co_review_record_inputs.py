#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-record-inputs.py.

Builds the recorder's three input files from the fixtures under
test/fixtures/co-review-record-inputs/ in a temp directory, then hands them to
the real co-review-record.py --check (#1947) as a subprocess. No network; the
only ledger touched is a temp path, and the check must not create it.
"""

import contextlib
import fcntl
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test" / "fixtures" / "co-review-record-inputs"
RECORDER = ROOT / "scripts" / "co-review-record.py"

spec = importlib.util.spec_from_file_location(
    "co_review_record_inputs", ROOT / "scripts" / "co-review-record-inputs.py"
)
assert spec is not None and spec.loader is not None
inputs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inputs)

RUN = "2026-12-13T15-02-11Z-a3f9"
OTHER = "2026-12-13T15-02-11Z-0bb0"
HEAD = "b" * 40
BASE = "a" * 40


class InputsCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.dir = self.tmp / "record"

    def tearDown(self):
        self._tmp.cleanup()

    def cli(self, *argv, run_id=RUN):
        args = [argv[0], "--dir", str(self.dir)]
        if run_id is not None:
            args += ["--run-id", run_id]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = inputs.main([*args, *argv[1:]])
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv, run_id=RUN):
        code, out, err = self.cli(*argv, run_id=run_id)
        self.assertEqual(code, 0, err)
        return out

    def init(self, run_id=RUN, metadata=None, *extra, coordinator="claude-opus-5-5"):
        return self.ok(
            "init",
            "--repo",
            "bestdan/workflow-skills",
            "--pr",
            "42",
            "--metadata",
            str(metadata or FIXTURES / "pr-view.json"),
            "--head-sha",
            HEAD,
            "--coordinator-model",
            coordinator,
            "--non-interactive",
            "--invoked-at",
            "1765666700",
            *extra,
            run_id=run_id,
        )

    def decide(self, run_id=RUN, *flags):
        """Every decision a run makes, in the order a run makes them."""
        self.init(run_id, None, *flags)
        self.ok(
            "reviewer",
            "--name",
            "claude",
            "--disposition",
            "ran",
            "--model",
            "claude-opus-5-5",
            "--stamps",
            str(FIXTURES / "claude.time"),
            run_id=run_id,
        )
        self.ok(
            "reviewer",
            "--name",
            "codex",
            "--disposition",
            "ran",
            "--model",
            "gpt-5.5",
            "--duration-s",
            "120",
            "--ready-at",
            "1765666920",
            "--ready-disposition",
            "ran",
            run_id=run_id,
        )
        self.ok(
            "reviewer",
            "--name",
            "agy",
            "--disposition",
            "skipped",
            "--reason",
            "auth probe failed",
            run_id=run_id,
        )
        self.ok("label", "--label", "Reviewer A", "--reviewer", "claude", run_id=run_id)
        self.ok(
            "label",
            "--label",
            "Reviewer B",
            "--reviewer",
            "codex",
            "--context",
            "diff",
            run_id=run_id,
        )
        self.ok("label", "--label", "Reviewer C", "--human", run_id=run_id)
        self.ok(
            "findings", "--findings", str(FIXTURES / "reconciler.json"), run_id=run_id
        )
        self.ok("reconciler", "--model", "claude-opus-5-5", run_id=run_id)
        self.ok("timing", "--reconciled-at", "1765667000", run_id=run_id)

    def outputs(self, run_id=RUN):
        return {
            k: self.dir / f"{run_id}.{k}.json" for k in ("run", "findings", "mapping")
        }

    def record(self, run_id=RUN, *extra):
        out = self.outputs(run_id)
        return subprocess.run(
            [
                sys.executable,
                str(RECORDER),
                "--run",
                str(out["run"]),
                "--findings",
                str(out["findings"]),
                "--mapping",
                str(out["mapping"]),
                "--ledger",
                str(self.tmp / "ledger.jsonl"),
                *extra,
            ],
            capture_output=True,
            text=True,
        )


class HandoffTests(InputsCase):
    def setUp(self):
        super().setUp()
        gh = patch.object(
            inputs._carry.stamp_mod, "gh", return_value='{"baseRefName":"main"}'
        )
        self.gh = gh.start()
        self.addCleanup(gh.stop)

    def check_handoff(self, run_id=RUN, *, pr="42", head=HEAD):
        return self.cli(
            "handoff",
            "--repo",
            "bestdan/workflow-skills",
            "--pr",
            pr,
            "--head-sha",
            head,
            run_id=run_id,
        )

    def plan(self, run_id):
        self.ok(
            "plan",
            "--reviewer",
            "claude",
            "--reviewer",
            "codex",
            "--reviewer",
            "agy",
            run_id=run_id,
        )

    def test_latest_round_must_validate_even_when_coverage_and_prior_round_pass(self):
        self.decide()
        self.plan(RUN)
        self.assertEqual(self.check_handoff()[0], 0)
        self.decide(OTHER)
        self.plan(OTHER)
        coverage = json.loads(self.ok("completion", run_id=OTHER))
        self.assertEqual(coverage["state"], "success")

        saved = self.dir / f"{OTHER}.inputs" / "findings.json"
        saved.unlink()
        code, _, err = self.check_handoff(OTHER)
        self.assertEqual(code, 1)
        self.assertIn("no reconciler array saved", err)

        grades = json.loads((FIXTURES / "reconciler.json").read_text())
        grades[0]["rationale"] = "Static evidence without a citation"
        saved.write_text(json.dumps(grades))
        code, _, err = self.check_handoff(OTHER)
        self.assertEqual(code, 1)
        self.assertIn("needs a file:line citation", err)

        saved.write_text("[]")
        mapping = saved.with_name("mapping.json")
        labels = json.loads(mapping.read_text())
        del labels["Reviewer B"]
        mapping.write_text(json.dumps(labels))
        code, _, err = self.check_handoff(OTHER)
        self.assertEqual(code, 1)
        self.assertIn("missing blind labels for: codex", err)
        self.assertTrue(all(not path.exists() for path in self.outputs(OTHER).values()))

    def test_handoff_rejects_failed_coverage_or_different_target(self):
        self.decide()
        self.plan(RUN)
        self.assertIn("saved repo and PR", self.check_handoff(pr="43")[2])
        self.assertIn("mismatched head", self.check_handoff(head=BASE)[2])
        self.ok(
            "reviewer",
            "--name",
            "agy",
            "--disposition",
            "timed-out",
            "--reason",
            "host review deadline elapsed",
            "--replace",
        )
        code, _, err = self.check_handoff()
        self.assertEqual(code, 1)
        self.assertIn("agy timed-out", err)

    def test_handoff_rejects_same_head_retarget(self):
        self.decide()
        self.plan(RUN)
        self.gh.return_value = json.dumps(
            {"headRefOid": HEAD, "baseRefName": "release"}
        )
        code, _, err = self.check_handoff()
        self.assertEqual(code, 1)
        self.assertIn(
            "stale PR base branch: expected main, GitHub reports release", err
        )

    def test_handoff_accepts_carried_fix_head_and_advanced_base_tip(self):
        self.decide()
        self.plan(RUN)
        self.gh.return_value = json.dumps(
            {"headRefOid": "c" * 40, "baseRefOid": "d" * 40, "baseRefName": "main"}
        )
        code, _, err = self.check_handoff()
        self.assertEqual(code, 0, err)
        self.gh.assert_called_once_with(
            [
                "pr",
                "view",
                "42",
                "--repo",
                "bestdan/workflow-skills",
                "--json",
                "baseRefName",
            ]
        )

    def test_handoff_rejects_missing_or_invalid_live_base(self):
        self.decide()
        self.plan(RUN)
        for metadata in ("{}", '{"baseRefName":null}', '{"baseRefName":" "}', "[]"):
            with self.subTest(metadata=metadata):
                self.gh.return_value = metadata
                code, _, err = self.check_handoff()
                self.assertEqual(code, 1)
                self.assertRegex(err, "missing PR base branch|invalid PR metadata")

    def test_status_checks_pr_target_and_keeps_the_run_locked_until_publication(self):
        self.decide()
        self.plan(RUN)
        lock = self.dir / f"{RUN}.inputs" / ".lock"

        def assert_locked():
            with lock.open("r+") as handle:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def check_target(run, head):
            assert_locked()
            self.assertEqual((run["pr"], run["base_branch"], head), (42, "main", HEAD))

        with patch.object(
            inputs, "require_run_pr_target", side_effect=check_target
        ) as target:
            with inputs.status_from_run(
                self.dir, RUN, "bestdan/workflow-skills", HEAD
            ) as result:
                self.assertEqual(result["state"], "success")
                assert_locked()
        target.assert_called_once()


class ActionsTests(InputsCase):
    def test_only_reconciled_unchanged_actions_review_can_publish(self):
        repo = "bestdan/workflow-skills"
        live = json.loads((FIXTURES / "pr-view.json").read_text())
        live.update(
            url=f"https://github.com/{repo}/pull/42",
            state="OPEN",
            author={"login": "app/github-actions", "is_bot": True},
            headRepository={"nameWithOwner": repo},
        )
        gh = self.tmp / "gh"
        gh.write_text("""#!/bin/sh
case "$1 $2" in
    'api user') echo bestdan-bot ;;
    'pr view') echo "$LIVE_PR" ;;
    'api --paginate') exit 0 ;;
    'api --method') cat > "$OUT/$4.json" || exit 1; echo '{}' ;;
    *) exit 1 ;;
esac
""")
        gh.chmod(0o700)
        target = self.tmp / "repos" / repo
        (target / "statuses").mkdir(parents=True)
        (target / "issues/42").mkdir(parents=True)
        status = target / f"statuses/{HEAD}.json"
        comment = target / "issues/42/comments.json"
        env = patch.dict(
            os.environ,
            PATH=f"{self.tmp}{os.pathsep}{os.environ['PATH']}",
            OUT=str(self.tmp),
            LIVE_PR=json.dumps(live),
            WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS="bestdan",
        )
        env.start()
        self.addCleanup(env.stop)
        self.decide(RUN, "--github-actions")
        finish = (
            "finish",
            "--pr",
            "42",
            "--head-sha",
            HEAD,
            "--ledger",
            str(self.tmp / "ledger"),
            "--verification-open",
            "0",
            "--next-round",
            "another round",
        )
        self.assertIn("reviewer plan", self.cli(*finish)[2])
        self.ok(
            "plan", "--reviewer", "claude", "--reviewer", "codex", "--reviewer", "agy"
        )
        self.assertIn(
            "cannot carry",
            self.cli(*finish, "--fix-head", "c" * 40, "--applied-behavioural", "0")[2],
        )
        (self.dir / f"{RUN}.consult-calls.json").write_text("[]")
        final = self.dir / f"{RUN}.final-findings.json"
        decisions = [
            {"verdict": grade, "disposition": action, "decoration": "non-blocking"}
            for grade, action in (
                ("high", "fixed"),
                ("wrong", "dropped"),
                ("medium", "deferred"),
            )
        ]
        final.write_text(json.dumps(decisions))
        self.assertIn("cannot fix", self.cli(*finish)[2])
        decisions[0]["disposition"] = "deferred"
        final.write_text(json.dumps(decisions))
        self.ok(*finish)
        evidence = self.dir / f"{RUN}.evidence.json"
        self.assertEqual(json.loads(evidence.read_text())["unresolved_findings"], 0)
        stamp_args = [
            "--repo",
            repo,
            "--pr",
            "42",
            "--head",
            HEAD,
            "--expect-current-head",
            HEAD,
            "--expect-base-branch",
            "main",
            "--github-actions",
            live["headRefName"],
            BASE,
            "--summary",
            "reviewed",
            "--evidence",
            str(evidence),
        ]
        status_args = [
            "--repo",
            repo,
            "--sha",
            HEAD,
            "--from-run",
            RUN,
            "--dir",
            str(self.dir),
        ]
        for change in (
            {"headRefOid": "c" * 40},
            {"baseRefOid": "e" * 40},
            {"author": {"login": "bestdan"}},
            {"state": "CLOSED"},
        ):
            with (
                self.subTest(change=change),
                patch.dict(os.environ, LIVE_PR=json.dumps({**live, **change})),
            ):
                self.assertEqual(inputs._carry.stamp_mod.main(stamp_args), 1)
                self.assertEqual(inputs._carry.status_mod.main(status_args), 1)
                self.assertFalse(comment.exists() or status.exists())
        self.assertEqual(inputs._carry.stamp_mod.main(stamp_args), 0)
        self.assertIn(f'"head": "{HEAD}"', json.loads(comment.read_text())["body"])
        self.assertEqual(inputs._carry.status_mod.main(status_args), 0)
        self.assertEqual(json.loads(status.read_text())["state"], "success")


class FinishTests(InputsCase):
    FIX = "c" * 40

    def setUp(self):
        super().setUp()
        self.decide()
        self.evidence = self.dir / f"{RUN}.evidence.json"
        self.ledger = self.tmp / "ledger.jsonl"
        self.final = self.dir / f"{RUN}.final-findings.json"
        self.decisions = [
            {"verdict": "high", "disposition": "fixed", "decoration": "non-blocking"},
            {
                "verdict": "wrong",
                "disposition": "dropped",
                "decoration": "non-blocking",
            },
            {
                "verdict": "medium",
                "disposition": "deferred",
                "decoration": "non-blocking",
            },
        ]
        self.final.write_text(json.dumps(self.decisions))
        (self.dir / f"{RUN}.consult-calls.json").write_text("[]")
        self.remote_head = self.FIX
        self.remote_base_branch = "main"
        self.remote_base_tip = BASE
        self.compare = {"ahead_by": 1, "behind_by": 0}
        self.status_error = False
        gh = patch.object(inputs._carry, "run_gh", side_effect=self.github)
        gh.start()
        self.addCleanup(gh.stop)

    def github(self, args, stdin=None):
        if args[:2] == ["pr", "view"]:
            self.assertEqual(
                args[2:],
                [
                    "42",
                    "--repo",
                    "bestdan/workflow-skills",
                    "--json",
                    "headRefOid,baseRefName",
                ],
            )
            return (
                0,
                json.dumps(
                    {
                        "headRefOid": self.remote_head,
                        "baseRefName": self.remote_base_branch,
                        "baseRefOid": self.remote_base_tip,
                    }
                ),
                "",
            )
        if args[:2] == ["api", "--paginate"] and "/statuses" in args[2]:
            if self.status_error:
                return 1, "", "status unavailable"
            return 0, "success", ""
        if args[:2] == [
            "api",
            f"repos/bestdan/workflow-skills/compare/{HEAD}...{self.FIX}",
        ]:
            return 0, json.dumps(self.compare), ""
        self.fail(f"unexpected GitHub call: {args}")

    def finish(self, *extra):
        return self.cli(
            "finish",
            "--pr",
            "42",
            "--head-sha",
            HEAD,
            "--verification-open",
            "0",
            "--next-round",
            "no further round",
            "--fix-head",
            self.FIX,
            "--applied-behavioural",
            "0",
            "--ledger",
            str(self.ledger),
            *extra,
        )

    def test_interrupted_rebuild_never_records_mixed_outputs(self):
        self.ok("build", "--head-sha", HEAD)
        corrected = json.loads((FIXTURES / "reconciler.json").read_text())
        corrected[0]["issue"] = "corrected finding"
        saved = self.tmp / "corrected.json"
        saved.write_text(json.dumps(corrected))
        self.ok("findings", "--findings", str(saved), "--replace")
        self.ok("timing", "--reconciled-at", "1765667001", "--replace")
        old_findings = self.outputs()["findings"].read_bytes()

        replace = inputs.os.replace

        def interrupted(source, destination):
            if destination == self.outputs()["findings"]:
                raise OSError("interrupted between replacements")
            return replace(source, destination)

        with patch.object(inputs.os, "replace", side_effect=interrupted):
            code, out, err = self.finish()
        self.assertEqual(code, 1)
        self.assertIn("interrupted between replacements", err)
        self.assertEqual(out, "")
        self.assertEqual(self.outputs()["findings"].read_bytes(), old_findings)
        self.assertEqual(
            json.loads(self.outputs()["run"].read_text())["reconciled_at"], 1765667001
        )
        self.assertEqual(self.record(RUN, "--check").returncode, 0)
        self.assertFalse(self.evidence.exists())
        self.assertFalse(self.ledger.exists())

        code, out, err = self.finish()
        self.assertEqual(code, 0, err)
        self.assertIn("RECORDED: 2 findings, 3 reviewers", out)
        self.assertIn(f"EVIDENCE: {self.evidence}", out)
        self.assertIn(
            "CARRY: eligible (pass with suggestions): wording fixes only", out
        )
        self.assertEqual(
            json.loads(self.evidence.read_text())["unresolved_findings"], 0
        )
        self.assertEqual(json.loads(self.outputs()["findings"].read_text()), corrected)
        before = self.ledger.read_text()
        rows = [json.loads(line) for line in before.splitlines()]
        runs = [row for row in rows if row["type"] == "run"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["reconciled_at"], 1765667001)
        self.assertIn("corrected finding", before)
        code, out, err = self.finish()
        self.assertEqual(code, 0, err)
        self.assertIn("RECORDED: duplicate, skipped", out)
        self.assertEqual(self.ledger.read_text(), before)

    def test_invalid_decisions_or_stale_head_cannot_record(self):
        self.decisions[0]["disposition"] = "accepted"
        self.final.write_text(json.dumps(self.decisions))
        self.assertIn("invalid disposition", self.finish()[2])
        self.decisions[0]["disposition"] = "fixed"
        self.final.write_text(json.dumps(self.decisions))
        self.remote_head = BASE
        self.assertIn("stale PR head", self.finish()[2])
        self.remote_head = self.FIX
        mapping = self.dir / f"{RUN}.inputs" / "mapping.json"
        data = json.loads(mapping.read_text())
        del data["Reviewer B"]
        mapping.write_text(json.dumps(data))
        self.assertIn("has no saved label", self.finish()[2])
        self.assertFalse(self.ledger.exists())

    def test_planned_recording_checks_completion_and_new_evidence(self):
        self.ok(
            "plan",
            "--reviewer",
            "claude",
            "--reviewer",
            "codex",
            "--reviewer",
            "agy",
            "--reviewer",
            "book",
        )
        code, _, err = self.finish()
        self.assertEqual(code, 1)
        self.assertIn("reviewer results still outstanding: book", err)
        self.assertFalse(self.ledger.exists())

        findings = json.loads((FIXTURES / "reconciler.json").read_text())
        findings[0].pop("evidence")
        invalid = self.tmp / "without-evidence.json"
        invalid.write_text(json.dumps(findings))
        code, _, err = self.cli("findings", "--findings", str(invalid), "--replace")
        self.assertEqual(code, 1)
        self.assertIn("missing or invalid evidence", err)

        self.ok(
            "reviewer",
            "--name",
            "book",
            "--disposition",
            "failed",
            "--reason",
            "launch error",
        )
        self.assertEqual(json.loads(self.ok("completion"))["state"], "failure")
        self.ok(
            "reviewer",
            "--name",
            "book",
            "--disposition",
            "skipped",
            "--reason",
            "disabled",
            "--replace",
        )
        completion = json.loads(self.ok("completion"))
        self.assertEqual(completion["state"], "success")
        self.assertEqual(completion["skipped"], ["agy", "book"])
        code, _, err = self.finish()
        self.assertEqual(code, 0, err)
        run = json.loads(self.outputs()["run"].read_text())
        codex = next(row for row in run["reviewers"] if row["name"] == "codex")
        self.assertEqual(codex["ready_at"], 1765666920)
        self.assertEqual(codex["ready_disposition"], "ran")

    def test_unrelated_fix_head_is_stale_even_when_carry_would_decline(self):
        self.compare = {"ahead_by": 2, "behind_by": 1}
        code, out, err = self.finish("--next-round", "another round")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("stale reviewed head", err)
        self.assertFalse(self.ledger.exists())

    def test_follow_up_fix_commit_keeps_evidence_but_cannot_carry(self):
        self.compare = {"ahead_by": 2, "behind_by": 0}
        code, out, err = self.finish()
        self.assertEqual(code, 0, err)
        self.assertIn(f"EVIDENCE: {self.evidence}", out)
        self.assertIn("CARRY: refused reason=", out)
        self.assertIn("not one commit on top", out)

    def test_ledger_failure_is_distinct_from_input_failure(self):
        self.ledger.mkdir()
        code, out, err = self.finish()
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn("LEDGER: failed after input preflight", err)

    def test_unavailable_status_leaves_reviewed_evidence_publishable(self):
        self.status_error = True
        code, out, err = self.finish()
        self.assertEqual(code, 0, err)
        self.assertIn(f"EVIDENCE: {self.evidence}", out)
        self.assertIn("CARRY: error reason=", out)
        self.assertIn("status unavailable", out)

    def test_no_fix_retarget_during_publication_wait_withholds_evidence(self):
        self.remote_head = HEAD
        args = (
            "finish",
            "--pr",
            "42",
            "--head-sha",
            HEAD,
            "--ledger",
            str(self.ledger),
        )
        self.ok(*args, "--record-only")
        ledger_before = self.ledger.read_text()
        self.remote_base_branch = "release"
        final = ("--next-round", "another round", "--verification-open", "0")
        code, _, err = self.cli(*args, *final)
        self.assertEqual(code, 1)
        self.assertIn("stale PR base branch", err)
        self.assertFalse(self.evidence.exists())
        self.assertEqual(self.ledger.read_text(), ledger_before)
        self.remote_base_branch = "main"
        self.remote_base_tip = "d" * 40
        self.ok(*args, *final)
        self.assertTrue(self.evidence.exists())

    def test_record_only_then_final_evidence_uses_same_round(self):
        self.remote_head = HEAD
        out = self.ok(
            "finish",
            "--pr",
            "42",
            "--head-sha",
            HEAD,
            "--record-only",
            "--ledger",
            str(self.ledger),
        )
        self.assertIn("RECORDED: 2 findings", out)
        self.assertFalse(self.evidence.exists())
        self.remote_head = self.FIX
        code, out, err = self.finish("--next-round", "another round")
        self.assertEqual(code, 0, err)
        self.assertIn("RECORDED: duplicate, skipped", out)
        self.assertIn("CARRY: refused reason=the round recommends another round", out)


class BuildTests(InputsCase):
    def test_fixture_builds_files_the_recorder_check_accepts(self):
        self.decide()
        printed = self.ok("build", "--head-sha", HEAD)
        self.assertIn("RECORD: python3", printed)
        checked = self.record(RUN, "--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertFalse((self.tmp / "ledger.jsonl").exists())

        run = json.loads(self.outputs()["run"].read_text())
        self.assertEqual(run["ts"], "2026-12-13T15:02:11Z")
        self.assertEqual(
            (run["pr"], run["head_sha"], run["base_sha"]), (42, HEAD, BASE)
        )
        self.assertEqual(run["diff_lines"], 42)
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual(run["co_review_version"], manifest["version"])
        self.assertEqual(run["invoked_at"], 1765666700)
        self.assertEqual(run["reconciled_at"], 1765667000)
        self.assertNotIn("host", run)
        by_name = {r["name"]: r for r in run["reviewers"]}
        self.assertEqual(by_name["claude"]["duration_s"], 94)
        self.assertEqual(by_name["codex"]["duration_s"], 120)
        self.assertIsNone(by_name["agy"]["duration_s"])
        self.assertEqual(
            json.loads(self.outputs()["findings"].read_text()),
            json.loads((FIXTURES / "reconciler.json").read_text()),
        )

    def test_built_files_record_once_and_a_retry_is_a_duplicate(self):
        self.decide()
        self.ok("build", "--head-sha", HEAD)
        first = self.record()
        self.assertEqual(
            (first.returncode, first.stdout.strip()),
            (0, "RECORDED: 2 findings, 3 reviewers"),
        )
        again = self.record()
        self.assertEqual(again.stdout.strip(), "RECORDED: duplicate, skipped")

    def test_local_run_builds_from_explicit_base_and_size(self):
        self.ok(
            "init",
            "--repo",
            "bestdan/workflow-skills",
            "--local",
            "--head-sha",
            HEAD,
            "--base-sha",
            BASE,
            "--diff-lines",
            "7",
            "--coordinator-model",
            "claude-opus-5-5",
        )
        self.ok("reviewer", "--name", "claude", "--disposition", "ran")
        self.ok("label", "--label", "Reviewer A", "--reviewer", "claude")
        (self.tmp / "f.json").write_text(
            json.dumps(
                [
                    dict(
                        json.loads((FIXTURES / "reconciler.json").read_text())[0],
                        sources=["Reviewer A"],
                    )
                ]
            )
        )
        self.ok("findings", "--findings", str(self.tmp / "f.json"))
        self.ok("reconciler", "--model", "claude-opus-5-5")
        self.ok("build", "--head-sha", HEAD)
        run = json.loads(self.outputs()["run"].read_text())
        self.assertEqual(
            (run["pr"], run["diff_lines"], run["mode"]["local"]), (None, 7, True)
        )
        self.assertEqual(self.record(RUN, "--check").returncode, 0)

    def test_short_stamp_file_records_null_not_a_guess(self):
        self.decide()
        self.ok(
            "reviewer",
            "--name",
            "copilot",
            "--disposition",
            "timed-out",
            "--stamps",
            str(FIXTURES / "codex-killed.time"),
        )
        self.ok("build", "--head-sha", HEAD)
        run = json.loads(self.outputs()["run"].read_text())
        copilot = next(r for r in run["reviewers"] if r["name"] == "copilot")
        self.assertIsNone(copilot["duration_s"])


class ModelTests(InputsCase):
    """coordinator_model and reconciler_model are recorded apart (#2051)."""

    CODEX = "gpt-6.3-astra"
    OPUS = "claude-opus-5-5"

    def run_with(self, coordinator, plan, ran, available=True):
        """Decide a whole run under `coordinator`, planning `plan` as the
        reconciler and recording `ran` (None for --unknown) as the model that
        produced the verdicts. Returns the plan and reconciler receipts."""
        self.decide()  # the fixture run, coordinated and reconciled by Opus
        meta = self.dir / f"{RUN}.inputs" / "meta.json"
        saved = json.loads(meta.read_text())
        saved["coordinator_model"] = coordinator
        del saved["reconciler_model"]
        meta.write_text(json.dumps(saved))
        planned = self.ok(
            "reconciler-plan",
            "--model",
            plan,
            "--available" if available else "--unavailable",
        )
        which = ["--unknown"] if ran is None else ["--model", ran]
        recorded = self.ok("reconciler", *which)
        return planned, recorded

    def built_run(self):
        self.ok("build", "--head-sha", HEAD)
        checked = self.record(RUN, "--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        return json.loads(self.outputs()["run"].read_text())

    def test_routed_review_keeps_pin_dispatch_options_and_execution_id(self):
        self.decide()
        args = self.tmp / "args.json"
        args.write_text(json.dumps({"reviewers": [{"name": "agy", "kind": "builtin"}]}))
        provider = {
            "driverKind": "antigravity",
            "providerInstanceId": "agy",
            "canRunChildTask": True,
            "models": [
                {
                    "id": "gemini-4-hydrogen",
                    "label": "Gemini Hydrogen",
                    "options": [{"id": "thought_level", "values": ["low", "high"]}],
                }
            ],
        }
        selection = subprocess.check_output(
            [
                sys.executable,
                str(ROOT / "scripts" / "co-review-route.py"),
                "select",
                "--args",
                str(args),
                "--route",
                "t3",
                "--pin",
                "agy=gemini-4-hydrogen-high",
                "--capabilities",
                "-",
            ],
            input=json.dumps({"providers": [provider]}),
            text=True,
        )
        (target,) = json.loads(selection)["selected"]
        self.ok(
            "reviewer",
            "--name",
            "agy",
            "--disposition",
            "ran",
            "--replace",
            "--route",
            "t3",
            "--requested-model",
            target["requested_model"],
            "--dispatch-model",
            target["model"],
            "--dispatch-options",
            json.dumps(target["options"]),
            "--model",
            "gemini-4-hydrogen-high",
        )
        self.ok("label", "--label", "Reviewer D", "--reviewer", "agy")
        row = next(r for r in self.built_run()["reviewers"] if r["name"] == "agy")
        self.assertEqual(row["requested_model"], "gemini-4-hydrogen-high")
        self.assertEqual(row["dispatch_model"], "gemini-4-hydrogen")
        self.assertEqual(row["dispatch_options"], {"thought_level": "high"})
        self.assertEqual(row["model"], "gemini-4-hydrogen-high")
        # A corrected target must not inherit the previous model's options.
        self.ok(
            "reviewer",
            "--name",
            "agy",
            "--replace",
            "--dispatch-model",
            "other",
            "--model",
            "other",
        )
        corrected = next(r for r in self.built_run()["reviewers"] if r["name"] == "agy")
        self.assertNotIn("dispatch_options", corrected)

    def test_invalid_dispatch_options_are_refused_before_saving(self):
        self.init()
        for options in ('["high"]', '{"thought_level":1}', "null"):
            code, _, err = self.cli(
                "reviewer",
                "--name",
                "agy",
                "--disposition",
                "ran",
                "--dispatch-model",
                "gemini-4-hydrogen",
                "--dispatch-options",
                options,
            )
            self.assertEqual(code, 1)
            self.assertIn("dispatch_options", err)

    def test_codex_coordinator_with_opus_reconciler(self):
        planned, _ = self.run_with(self.CODEX, self.OPUS, self.OPUS)
        self.assertIn(
            f"--reconciler-model {self.OPUS} --reconciler-available yes", planned
        )
        run = self.built_run()
        self.assertEqual(
            (run["coordinator_model"], run["reconciler_model"]),
            (self.CODEX, self.OPUS),
        )
        self.assertNotIn("reconciler_plan", run)

    def test_codex_coordinator_that_reconciles_itself(self):
        self.run_with(self.CODEX, self.CODEX, self.CODEX)
        run = self.built_run()
        self.assertEqual(
            (run["coordinator_model"], run["reconciler_model"]),
            (self.CODEX, self.CODEX),
        )

    def test_fallback_records_the_model_that_ran_not_the_plan(self):
        # Opus was planned, but the Codex coordinator fell back to reconciling
        # itself: the record names Codex, never Opus.
        _, recorded = self.run_with(self.CODEX, self.OPUS, self.CODEX)
        self.assertIn(f"planned {self.OPUS}, recorded as the model that ran", recorded)
        run = self.built_run()
        self.assertEqual(run["reconciler_model"], self.CODEX)
        # The fixture's main review ran on Opus; no run-level field may.
        del run["reviewers"]
        self.assertNotIn(self.OPUS, json.dumps(run))

    def test_unreported_reconciler_model_is_null_not_the_plan(self):
        self.run_with(self.CODEX, self.OPUS, None)
        self.assertIsNone(self.built_run()["reconciler_model"])

    def test_unavailable_plan_is_exposed_for_candidates(self):
        planned, _ = self.run_with(self.CODEX, self.OPUS, self.CODEX, available=False)
        self.assertIn(
            f"--reconciler-model {self.OPUS} --reconciler-available no", planned
        )

    def test_a_plan_never_stands_in_for_the_reconciler(self):
        self.decide()
        meta = self.dir / f"{RUN}.inputs" / "meta.json"
        saved = json.loads(meta.read_text())
        del saved["reconciler_model"]
        meta.write_text(json.dumps(saved))
        self.ok("reconciler-plan", "--model", self.OPUS, "--available")
        code, _, err = self.cli("build", "--head-sha", HEAD)
        self.assertEqual(code, 1)
        self.assertIn("no reconciler model saved", err)

    def test_saved_decisions_need_replace_to_change(self):
        self.decide()
        code, _, err = self.cli("reconciler", "--model", self.CODEX)
        self.assertEqual(code, 1)
        self.assertIn("--replace", err)
        self.ok("reconciler", "--model", self.CODEX, "--replace")
        self.ok("reconciler-plan", "--model", self.OPUS, "--available")
        code, _, err = self.cli(
            "reconciler-plan", "--model", self.OPUS, "--unavailable"
        )
        self.assertEqual(code, 1)
        self.assertIn("--replace", err)

    def test_coordinator_model_is_required_and_non_empty(self):
        with self.assertRaises(SystemExit):
            self.cli(
                "init",
                "--repo",
                "o/n",
                "--local",
                "--head-sha",
                HEAD,
                "--base-sha",
                BASE,
                "--diff-lines",
                "1",
            )
        code, _, err = self.cli(
            "init",
            "--repo",
            "o/n",
            "--local",
            "--head-sha",
            HEAD,
            "--base-sha",
            BASE,
            "--diff-lines",
            "1",
            "--coordinator-model",
            " ",
        )
        self.assertEqual(code, 1)
        self.assertIn("--coordinator-model", err)


class RefusalTests(InputsCase):
    def assert_refused(self, fragment, *argv, run_id=RUN):
        code, _, err = self.cli(*argv, run_id=run_id)
        self.assertEqual(code, 1, err)
        self.assertIn(fragment, err)

    def test_metadata_for_another_head_is_refused_before_any_state(self):
        meta = json.loads((FIXTURES / "pr-view.json").read_text())
        meta["headRefOid"] = "c" * 40
        (self.tmp / "m.json").write_text(json.dumps(meta))
        self.assert_refused(
            "mismatched head",
            "init",
            "--repo",
            "o/n",
            "--pr",
            "42",
            "--metadata",
            str(self.tmp / "m.json"),
            "--head-sha",
            HEAD,
            "--coordinator-model",
            "m",
        )
        self.assertFalse(self.dir.exists())

    def test_build_for_another_head_writes_nothing(self):
        self.decide()
        self.assert_refused("mismatched head", "build", "--head-sha", "c" * 40)
        self.assertFalse(any(p.exists() for p in self.outputs().values()))

    def test_reinit_on_another_head_keeps_the_pinned_one(self):
        self.init()
        meta = json.loads((FIXTURES / "pr-view.json").read_text())
        meta["headRefOid"] = "c" * 40
        (self.tmp / "m.json").write_text(json.dumps(meta))
        self.assert_refused(
            "mismatched head",
            "init",
            "--repo",
            "bestdan/workflow-skills",
            "--pr",
            "42",
            "--metadata",
            str(self.tmp / "m.json"),
            "--head-sha",
            "c" * 40,
            "--coordinator-model",
            "claude-opus-5-5",
        )
        saved = json.loads((self.dir / f"{RUN}.inputs" / "meta.json").read_text())
        self.assertEqual(saved["head_sha"], HEAD)

    def test_short_sha_and_bad_run_id_are_refused(self):
        self.assert_refused("full 40-character", "build", "--head-sha", "bbbbbbb")
        self.assert_refused(
            "must look like", "build", "--head-sha", HEAD, run_id="../escape"
        )

    def test_unmapped_source_fails_before_recording(self):
        self.init()
        self.ok("reviewer", "--name", "claude", "--disposition", "ran")
        self.ok("label", "--label", "Reviewer A", "--reviewer", "claude")
        self.assert_refused(
            "sources outside the packet",
            "findings",
            "--findings",
            str(FIXTURES / "reconciler.json"),
        )
        self.assertFalse(any(p.exists() for p in self.outputs().values()))
        self.assertFalse((self.tmp / "ledger.jsonl").exists())

    def test_label_for_an_agent_that_did_not_run_fails(self):
        self.decide()
        self.ok("label", "--label", "Reviewer D", "--reviewer", "agy")
        self.assert_refused(
            "agy, which has no `ran` reviewer entry", "build", "--head-sha", HEAD
        )

    def test_one_label_for_two_identities_is_ambiguous(self):
        self.init()
        self.ok("label", "--label", "Reviewer A", "--reviewer", "claude")
        self.assert_refused(
            "ambiguous mapping", "label", "--label", "Reviewer A", "--reviewer", "codex"
        )
        self.assert_refused(
            "ambiguous mapping",
            "label",
            "--label",
            "Reviewer A",
            "--reviewer",
            "claude",
            "--context",
            "repo",
        )
        mapping = json.loads((self.dir / f"{RUN}.inputs" / "mapping.json").read_text())
        self.assertEqual(mapping, {"Reviewer A": {"name": "claude", "kind": "agent"}})

    def test_a_codex_context_that_disagrees_with_its_dispatch_is_refused(self):
        self.init()
        saved = self.dir / f"{RUN}.inputs" / "codex-access.json"
        saved.write_text(json.dumps({"context": "repo"}))
        codex = ("label", "--label", "Reviewer A", "--reviewer", "codex")
        self.assert_refused("contradicts codex's dispatch", *codex, "--context", "diff")
        # Another reviewer never had it.
        self.ok("label", "--label", "Reviewer B", "--reviewer", "agy")
        mapping = json.loads((self.dir / f"{RUN}.inputs" / "mapping.json").read_text())
        self.assertEqual(mapping, {"Reviewer B": {"name": "agy", "kind": "agent"}})

    def test_conflicting_contexts_for_one_agent_fail_in_the_recorder_check(self):
        self.decide()
        self.ok(
            "label", "--label", "Reviewer D", "--reviewer", "codex", "--context", "repo"
        )
        self.assert_refused("conflicting contexts", "build", "--head-sha", HEAD)

    def test_a_named_source_is_not_blind(self):
        self.init()
        (self.tmp / "f.json").write_text(
            json.dumps([{"verdict": "high", "sources": ["codex"], "summary": "x"}])
        )
        self.assert_refused(
            "not a neutral label", "findings", "--findings", str(self.tmp / "f.json")
        )
        self.assert_refused(
            "neutral 'Reviewer <A-Z>' label",
            "label",
            "--label",
            "codex",
            "--reviewer",
            "codex",
        )

    def test_current_verdict_and_evidence_are_validated_before_replacement(self):
        self.decide()
        path = self.tmp / "f.json"
        findings = json.loads((FIXTURES / "reconciler.json").read_text())
        findings[0].pop("evidence")
        path.write_text(json.dumps(findings))
        self.assert_refused(
            "missing or invalid evidence",
            "findings",
            "--findings",
            str(path),
            "--replace",
        )
        findings[0]["verdict"] = "great"
        path.write_text(json.dumps(findings))
        self.assert_refused(
            "unknown verdict", "findings", "--findings", str(path), "--replace"
        )

    def test_historical_saved_verdicts_can_resume(self):
        self.decide()
        saved = self.dir / f"{RUN}.inputs" / "findings.json"
        findings = json.loads(saved.read_text())
        for finding in findings:
            finding.pop("evidence")
        saved.write_text(json.dumps(findings))
        self.ok("findings", "--findings", str(saved))
        self.ok("build", "--head-sha", HEAD)
        self.assertEqual(self.record(RUN, "--check").returncode, 0)

    def test_skipped_reviewer_takes_no_duration_and_needs_a_reason(self):
        self.init()
        self.assert_refused(
            "needs --reason", "reviewer", "--name", "agy", "--disposition", "skipped"
        )
        self.assert_refused(
            "no duration",
            "reviewer",
            "--name",
            "agy",
            "--disposition",
            "skipped",
            "--reason",
            "r",
            "--duration-s",
            "3",
        )

    def test_decisions_need_an_initialised_run(self):
        self.assert_refused(
            "run `init` first", "reviewer", "--name", "claude", "--disposition", "ran"
        )


class ResumeTests(InputsCase):
    def test_replaying_the_decisions_rebuilds_identical_files(self):
        self.decide()
        self.ok("build", "--head-sha", HEAD)
        first = {k: p.read_bytes() for k, p in self.outputs().items()}
        self.decide()  # a resumed session re-runs what it can see it did
        self.ok("build", "--head-sha", HEAD)
        self.assertEqual({k: p.read_bytes() for k, p in self.outputs().items()}, first)

    def test_a_conflicting_decision_is_refused_and_the_saved_one_kept(self):
        self.decide()
        code, _, err = self.cli(
            "reviewer", "--name", "codex", "--disposition", "failed", "--reason", "x"
        )
        self.assertEqual(code, 1)
        self.assertIn("pass --replace", err)
        code, _, err = self.cli("findings", "--findings", str(self.tmp / "none.json"))
        self.assertEqual(code, 1)
        (self.tmp / "f.json").write_text("[]")
        code, _, err = self.cli("findings", "--findings", str(self.tmp / "f.json"))
        self.assertEqual(code, 1)
        self.assertIn("already saved", err)
        self.ok("build", "--head-sha", HEAD)
        run = json.loads(self.outputs()["run"].read_text())
        codex = next(r for r in run["reviewers"] if r["name"] == "codex")
        self.assertEqual(codex["disposition"], "ran")
        self.assertEqual(len(json.loads(self.outputs()["findings"].read_text())), 3)

    def test_replace_changes_one_decision_only(self):
        self.decide()
        self.ok("reviewer", "--name", "codex", "--model", "gpt-5.6", "--replace")
        self.ok("build", "--head-sha", HEAD)
        run = json.loads(self.outputs()["run"].read_text())
        codex = next(r for r in run["reviewers"] if r["name"] == "codex")
        self.assertEqual((codex["model"], codex["duration_s"]), ("gpt-5.6", 120))

    def test_a_later_measurement_adds_to_the_saved_entry(self):
        self.init()
        self.ok("reviewer", "--name", "codex", "--disposition", "ran")
        out = self.ok("reviewer", "--name", "codex", "--ready-at", "1765666920")
        self.assertIn("saved", out)
        out = self.ok("reviewer", "--name", "codex", "--ready-at", "1765666920")
        self.assertIn("unchanged", out)

    def test_a_closing_stamp_fills_an_unmeasured_duration(self):
        self.init()
        self.ok(
            "reviewer",
            "--name",
            "codex",
            "--disposition",
            "timed-out",
            "--stamps",
            str(FIXTURES / "codex-killed.time"),
        )
        self.ok(
            "reviewer", "--name", "codex", "--stamps", str(FIXTURES / "claude.time")
        )
        code, _, err = self.cli("reviewer", "--name", "codex", "--duration-s", "5")
        self.assertEqual(code, 1)
        self.assertIn("already saved as 94", err)
        meta = json.loads((self.dir / f"{RUN}.inputs" / "meta.json").read_text())
        self.assertEqual(meta["reviewers"][0]["duration_s"], 94)

    def test_cli_exit_status_preserves_duration(self):
        self.init()
        stamps = self.tmp / "codex.time"
        stamps.write_text("1765666700\n1765666794 exit=17\n")
        self.ok(
            "reviewer",
            "--name",
            "codex",
            "--disposition",
            "failed",
            "--reason",
            "dispatch exited 17",
            "--stamps",
            str(stamps),
        )
        meta = json.loads((self.dir / f"{RUN}.inputs" / "meta.json").read_text())
        self.assertEqual(meta["reviewers"][0]["duration_s"], 94)

    def test_resume_survives_a_plugin_update(self):
        self.init()
        root = self.tmp / "plugin"
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text('{"version": "9.9.9"}')
        out = self.init(RUN, None, "--plugin-root", str(root))
        self.assertIn("resumed", out)
        saved = json.loads((self.dir / f"{RUN}.inputs" / "meta.json").read_text())
        self.assertNotEqual(saved["co_review_version"], "9.9.9")

    def test_another_run_is_left_untouched(self):
        self.decide(OTHER)
        self.ok("build", "--head-sha", HEAD, run_id=OTHER)
        before = {p: p.read_bytes() for p in self.dir.rglob("*") if p.is_file()}
        self.decide(RUN)
        self.ok("reviewer", "--name", "codex", "--model", "x", "--replace")
        self.ok("build", "--head-sha", HEAD)
        after = {p: p.read_bytes() for p in self.dir.rglob("*") if p.is_file()}
        for path, data in before.items():
            self.assertEqual(after[path], data, path)


class MintTests(InputsCase):
    def test_minted_ids_are_accepted_and_distinct(self):
        a = self.ok("mint", run_id=None).strip()
        b = self.ok("mint", run_id=None).strip()
        self.assertNotEqual(a, b)
        inputs.run_id_ts(a)


if __name__ == "__main__":
    unittest.main(verbosity=1)
