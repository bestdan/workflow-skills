#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-carry.py.

One fake `gh` answers the three things the script reads or writes: the PR's
comment thread (the FakeGh from test_co_review_stamp.py), each commit's
`co-review` statuses, and GitHub's compare of the reviewed head against the
fix commit. The carried record is read back with co-review-evidence.py, so the
round trip covers the body the lander will actually parse.
"""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stamp_tests = _load(
    "test_co_review_stamp", ROOT / "scripts" / "test_co_review_stamp.py"
)
carry = _load("co_review_carry", ROOT / "scripts" / "co-review-carry.py")
reader = _load("co_review_evidence", ROOT / "scripts" / "co-review-evidence.py")
REPO, PR = stamp_tests.REPO, stamp_tests.PR
REVIEWED, FIX = stamp_tests.HEAD_A, stamp_tests.HEAD_B


def record(**overrides):
    rec = {
        "head": REVIEWED,
        "unresolved_findings": 0,
        "verification_open": 1,
        "consult_calls": [],
        "next_round": "no further round",
    }
    rec.update(overrides)
    return rec


# Loaded at runtime, so mypy cannot see the class; Any lets it be a base.
ThreadFake: Any = stamp_tests.FakeGh


class FakeGh(ThreadFake):
    """The comment thread, plus per-commit statuses and one compare answer."""

    def __init__(self):
        super().__init__()
        self.statuses = {REVIEWED: ["success"]}  # newest first
        self.ahead_behind = (1, 0)
        self.files: Any = ["scripts/thing.py"]  # the compare's file list
        self.posted = []  # (sha, payload)
        self.fail_status_post = False
        # When set, the statuses read returns this text as-is: one line per
        # page, as `--paginate` with a per-page `--jq` prints it.
        self.status_pages = None

    def run_gh(self, args, stdin=None):
        path = next((a for a in args if a.startswith("repos/")), "")
        if "/statuses/" in path and "--method" in args:
            self.calls.append(args)
            if self.fail_status_post:
                return 1, "", "HTTP 422: Validation Failed"
            payload = json.loads(stdin)
            self.posted.append((path.rsplit("/", 1)[1], payload))
            return 0, json.dumps({"target_url": payload.get("target_url")}), ""
        if path.endswith("/statuses"):
            self.calls.append(args)
            if self.status_pages is not None:
                return 0, self.status_pages, ""
            sha = path.split("/")[-2]
            states = self.statuses.get(sha, [])
            return 0, (states[0] + "\n") if states else "", ""
        if "/compare/" in path:
            self.calls.append(args)
            ahead, behind = self.ahead_behind
            # A bare string is shorthand for an entry with only `filename`.
            files = self.files
            if isinstance(files, list):
                files = [{"filename": f} if isinstance(f, str) else f for f in files]
            body = {
                "status": "ahead",
                "ahead_by": ahead,
                "behind_by": behind,
                "files": files,
            }
            return 0, json.dumps(body), ""
        return super().run_gh(args, stdin)


class HelpTests(unittest.TestCase):
    def test_cli_help_describes_full_shas_and_supported_enums(self):
        stamp = stamp_tests.stamp_mod
        for cli in (stamp, carry, reader):
            with self.subTest(cli=cli.__name__):
                out = io.StringIO()
                with (
                    contextlib.redirect_stdout(out),
                    self.assertRaises(SystemExit) as exit_,
                ):
                    cli.main(["--help"])
                self.assertEqual(exit_.exception.code, 0)
                help_text = " ".join(out.getvalue().split())
                self.assertIn("full 40-character lowercase hex commit SHA", help_text)
                for label, choices in (
                    ("next_round", stamp.NEXT_ROUNDS),
                    ("consult_calls kind", stamp.CALL_KINDS),
                ):
                    self.assertIn(f"{label}: {', '.join(choices)}", help_text)
                if cli is carry:
                    self.assertIn("{" + ",".join(carry.VERDICTS) + "}", help_text)


class CarryTests(unittest.TestCase):
    def setUp(self):
        owners = carry.status_mod.OWNERS_ENV
        env = {k: v for k, v in os.environ.items() if k != owners}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fake = FakeGh()
        for mod in (carry, reader.stamp):
            orig = mod.run_gh
            mod.run_gh = self.fake.run_gh
            self.addCleanup(setattr, mod, "run_gh", orig)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_main(
        self,
        rec=None,
        verdict="pass",
        applied_blocking="0",
        head=FIX,
        extra=(),
        findings=None,
    ):
        path = self.tmp / "evidence.json"
        path.write_text(json.dumps(record() if rec is None else rec))
        if findings is None:
            inputs = ["--verdict", verdict, "--applied-blocking", applied_blocking]
        else:
            saved = self.tmp / "final-findings.json"
            saved.write_text(json.dumps(findings))
            inputs = ["--findings", str(saved)]
        argv = [
            "--repo", REPO, "--pr", str(PR), "--reviewed", REVIEWED, "--head", head,
            *inputs,
            "--evidence", str(path), "--summary", "claude ✅ · codex ✅ — 4 fixes",
            "--target-url", f"https://github.com/{REPO}/pull/{PR}", *extra,
        ]  # fmt: skip
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = carry.main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, reason, **kwargs):
        code, out, _ = self.run_main(**kwargs)
        self.assertEqual(code, carry.REFUSED, out)
        self.assertTrue(out.startswith("CARRY: refused reason="), out)
        self.assertIn(reason, out)
        self.assertEqual(self.fake.posted, [])
        self.assertEqual(self.fake.stamps(), [])

    def test_carry_checks_base_branch_at_live_fix_head(self):
        options = ("--check-current-head", "--expect-base-branch", "main")
        self.fake.base_branch = "release"
        code, out, _ = self.run_main(extra=options)
        self.assertEqual(code, 1)
        self.assertIn("stale PR base branch", out)
        self.assertEqual(self.fake.writes(), [])
        self.fake.base_branch = "main"
        self.fake.base_tip = "c" * 40
        code, out, err = self.run_main(extra=options)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.fake.posted[0][0], FIX)
        self.assertEqual(stamp_tests.stamped_head(self.fake.stamps()[0]["body"]), FIX)

    def test_saved_applied_blocking_fix_refuses_carry(self):
        self.assert_refused(
            "1 applied fix(es) were blocking",
            findings=[
                {"verdict": "high", "disposition": "fixed", "decoration": "blocking"}
            ],
        )

    def test_saved_optional_high_left_unfixed_still_carries(self):
        # A non-blocking or if-minor finding never holds the lander,
        # whatever its verdict, so it does not stop the carry either.
        medium = {
            "verdict": "medium",
            "disposition": "deferred",
            "decoration": "non-blocking",
        }
        for disposition in ("deferred", "dropped"):
            with self.subTest(disposition=disposition):
                self.fake.posted.clear()
                code, out, _ = self.run_main(
                    findings=[
                        medium,
                        {
                            **medium,
                            "verdict": "high",
                            "disposition": disposition,
                            "decoration": "if-minor",
                        },
                    ],
                    extra=("--applied-behavioural", "0"),
                )
                self.assertEqual(code, 0, out)
                ((_, payload),) = self.fake.posted
                self.assertTrue(
                    payload["description"].startswith(
                        f"carried from {REVIEWED[:7]}, 2 suggestion(s) deferred"
                    ),
                    payload["description"],
                )

    def test_saved_deferred_medium_carries_with_explicit_behavioural_judgment(self):
        findings = [
            {
                "verdict": "medium",
                "disposition": "deferred",
                "decoration": "non-blocking",
            }
        ]
        rec = record()
        self.assert_refused("needs --applied-behavioural", rec=rec, findings=findings)
        self.assert_refused(
            "changed behaviour",
            rec=rec,
            findings=findings,
            extra=("--applied-behavioural", "1"),
        )
        self.fake.files = ["docs/guide.md"]
        code, out, err = self.run_main(
            rec=rec, findings=findings, extra=("--applied-behavioural", "1")
        )
        self.assertEqual(code, 0, out)
        self.assertIn("eligible (pass with suggestions)", err)
        self.assertEqual(reader.read_evidence(REPO, PR, FIX)["unresolved_findings"], 0)

    def test_saved_dropped_optional_finding_still_needs_wording_only_fixes(self):
        findings = [
            {"verdict": "high", "disposition": "fixed", "decoration": "non-blocking"},
            {
                "verdict": "medium",
                "disposition": "dropped",
                "decoration": "non-blocking",
            },
        ]
        self.assert_refused("needs --applied-behavioural", findings=findings)
        self.assert_refused(
            "changed behaviour",
            findings=findings,
            extra=("--applied-behavioural", "1"),
        )

    def test_saved_dropped_blocker_refuses_even_with_a_deferred_suggestion(self):
        self.assert_refused(
            "1 dropped blocking finding(s) unresolved",
            rec=record(unresolved_findings=1),
            findings=[
                {
                    "verdict": "medium",
                    "disposition": "dropped",
                    "decoration": "blocking",
                },
                {
                    "verdict": "medium",
                    "disposition": "deferred",
                    "decoration": "non-blocking",
                },
            ],
            extra=("--applied-behavioural", "0"),
        )

    def test_saved_findings_reject_mixed_inputs_before_github(self):
        for extra in (
            ("--verdict", "pass"),
            ("--applied-blocking", "0"),
        ):
            with self.subTest(extra=extra):
                code, _, err = self.run_main(findings=[], extra=extra)
                self.assertEqual(code, 2)
                self.assertIn("cannot be combined", err)
                self.assertEqual(self.fake.calls, [])

    def test_saved_findings_reject_invalid_or_inconsistent_inputs_before_github(self):
        for findings, rec, message in (
            (
                [{"disposition": "fixed", "decoration": "blocking"}],
                record(),
                "expected only",
            ),
            ([], record(unresolved_findings=1), "unresolved count differs"),
        ):
            with self.subTest(message=message):
                code, _, err = self.run_main(findings=findings, rec=rec)
                self.assertEqual(code, 2)
                self.assertIn(message, err)
                self.assertEqual(self.fake.calls, [])

    def test_a_passing_round_carries_success_and_evidence_to_the_fix(self):
        code, out, _ = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertTrue(
            out.startswith(f"CARRY: carried from={REVIEWED[:7]} to={FIX[:7]} "), out
        )
        ((sha, payload),) = self.fake.posted
        self.assertEqual(sha, FIX)
        self.assertEqual(payload["state"], "success")
        self.assertEqual(payload["context"], "co-review")
        self.assertTrue(
            payload["description"].startswith(f"carried from {REVIEWED[:7]}")
        )
        got = reader.read_evidence(REPO, PR, FIX)
        self.assertEqual(got, {**record(), "head": FIX, "carried_from": REVIEWED})
        body = self.fake.stamps()[0]["body"]
        self.assertEqual(stamp_tests.stamped_head(body), FIX)
        self.assertIn(f"reviewed `{REVIEWED[:7]}`; its pass was carried", body)

    def test_the_stamp_is_written_before_the_status(self):
        self.run_main()
        writes = self.fake.writes()
        self.assertIn("issues", writes[0][3])
        self.assertIn("/statuses/", writes[-1][3])

    def suggestions(self, behavioural="0", **kwargs):
        extra = ("--applied-behavioural", behavioural)
        return {"verdict": "pass with suggestions", "extra": extra, **kwargs}

    def test_suggestions_with_wording_fixes_carry(self):
        code, out, _ = self.run_main(**self.suggestions())
        self.assertEqual(code, 0, out)
        ((sha, payload),) = self.fake.posted
        self.assertEqual(sha, FIX)
        self.assertTrue(
            payload["description"].startswith(f"carried from {REVIEWED[:7]} — "),
            payload["description"],
        )
        got = reader.read_evidence(REPO, PR, FIX)
        self.assertEqual(got["unresolved_findings"], 0)
        self.assertEqual(got["carried_from"], REVIEWED)

    def test_suggestions_with_a_behavioural_fix_are_refused(self):
        self.assert_refused("changed behaviour", **self.suggestions(behavioural="1"))

    def test_a_prose_only_fix_commit_carries_whatever_count_was_passed(self):
        self.fake.files = [
            "dev_docs/designs/plan.md",
            "README.md",
            "CHANGELOG.md",
            "docs/guide/x.md",
        ]
        code, out, err = self.run_main(**self.suggestions(behavioural="4"))
        self.assertEqual(code, 0, out)
        self.assertIn("--applied-behavioural 4 overridden", err)
        ((sha, _),) = self.fake.posted
        self.assertEqual(sha, FIX)

    def test_a_fix_commit_touching_loaded_text_or_code_keeps_the_count(self):
        for path in (
            "skills/co-review/SKILL.md",
            "skills/co-review/references/status.md",
            "commands/co-review.md",
            "agents/reviewer.md",
            "plugin/skills/x/notes.md",
            ".claude/rules.md",
            ".github/copilot-instructions.md",
            "AGENTS.md",
            "sub/CLAUDE.md",
            "scripts/check.sh",
            "dev_docs_not/x.py",
            "dev_docs/research/check.py",
            "dev_docs/AGENTS.md",
            "scripts/agent-host-t3.md",
            "scripts/co-review-trial/matcher-prompt.md",
            "writing_about_code.md",
            "sub/README.md",
            "docs/skills/x.md",
            "docs/Skills/x.md",
            "dev_docs/.Claude/rules.md",
        ):
            self.fake.files = ["dev_docs/plan.md", path]
            self.assert_refused(
                "changed behaviour", **self.suggestions(behavioural="1")
            )

    def test_a_rename_out_of_loaded_text_keeps_the_count(self):
        self.fake.files = [
            {"filename": "dev_docs/x.md", "previous_filename": "skills/x/notes.md"}
        ]
        self.assert_refused("changed behaviour", **self.suggestions(behavioural="1"))

    def test_changed_paths_reads_renames_and_refuses_odd_entries(self):
        entries = [
            {"filename": "a.md", "patch": "@@"},
            {"filename": "b.md", "previous_filename": "skills/b.md"},
        ]
        self.assertEqual(carry.changed_paths(entries), ["a.md", "b.md", "skills/b.md"])
        bad_inputs: list[Any] = [
            None,
            ["a.md"],
            [{}],
            [{"filename": "a", "previous_filename": 1}],
        ]
        for bad in bad_inputs:
            self.assertIsNone(carry.changed_paths(bad))

    def test_the_compare_call_keeps_the_rename_field(self):
        self.run_main()
        compares = [c for c in self.fake.calls if "/compare/" in " ".join(c)]
        (jq,) = [c[c.index("--jq") + 1] for c in compares]
        # The fake ignores the jq, so pin it: each file entry passes through
        # whole bar its patch, and previous_filename reaches changed_paths.
        self.assertIn("[(.files // [])[] | del(.patch)]", jq)

    def test_the_paths_never_lower_a_count_they_cannot_vouch_for(self):
        for files in ([], None, ["dev_docs/x.md"] * carry.COMPARE_FILE_CAP):
            self.fake.files = files
            self.assert_refused(
                "changed behaviour", **self.suggestions(behavioural="1")
            )

    def test_a_prose_only_commit_does_not_lift_a_plain_pass_refusal(self):
        self.fake.files = ["dev_docs/plan.md"]
        self.assert_refused("blocking", applied_blocking="1")

    def test_suggestions_with_an_unresolved_blocking_finding_are_refused(self):
        self.assert_refused(
            "1 blocking finding(s) unresolved",
            **self.suggestions(rec=record(unresolved_findings=1)),
        )

    def test_suggestions_without_the_counts_are_refused(self):
        self.assert_refused(
            "needs --applied-behavioural", verdict="pass with suggestions"
        )

    def test_suggestions_recommending_another_round_are_refused(self):
        rec = record(unresolved_findings=1, next_round="another round")
        self.assert_refused("another round", **self.suggestions(rec=rec))

    def test_blocking_is_refused(self):
        self.assert_refused(
            "verdict is blocking", **self.suggestions(verdict="blocking")
        )

    def test_an_applied_blocking_fix_is_refused(self):
        self.assert_refused("blocking", applied_blocking="1")

    def test_another_round_is_refused(self):
        self.assert_refused(
            "the round recommends another round. "
            "Retrying with unchanged evidence will be refused again. "
            "Run a new co-review on the fix commit.",
            rec=record(next_round="another round"),
        )
        self.assertEqual(self.fake.calls, [])

    def test_an_unresolved_finding_is_refused_even_on_pass(self):
        self.assert_refused(
            "1 blocking finding(s) unresolved", rec=record(unresolved_findings=1)
        )

    def test_a_page_without_a_co_review_status_is_skipped(self):
        self.fake.status_pages = "\n\nsuccess\n"
        code, out, _ = self.run_main()
        self.assertEqual(code, 0, out)

    def test_the_newest_page_decides(self):
        self.fake.status_pages = "\nfailure\nsuccess\n"
        self.assert_refused("is failure, not success")

    def test_a_reviewed_head_without_success_is_refused(self):
        self.fake.statuses[REVIEWED] = ["failure", "success"]
        self.assert_refused("is failure, not success")
        self.fake.statuses[REVIEWED] = []
        self.assert_refused("is missing, not success")

    def test_an_owner_outside_the_status_list_is_refused_before_any_gh_call(self):
        with mock.patch.dict(os.environ, {carry.status_mod.OWNERS_ENV: "someone"}):
            self.assert_refused("is not in WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS")
        self.assertEqual(self.fake.calls, [])

    def test_more_than_the_fix_commit_is_refused(self):
        self.fake.ahead_behind = (2, 0)
        self.assert_refused("not one commit on top")
        self.fake.ahead_behind = (1, 1)
        self.assert_refused("not one commit on top")

    def test_a_failed_status_post_is_exit_1_and_names_the_stamp(self):
        self.fake.fail_status_post = True
        code, out, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("CARRY: error reason=stamp created, status not posted", out)

    def test_usage_errors_exit_2_before_any_gh_call(self):
        for kwargs in (
            {"head": REVIEWED},
            {"head": "abc"},
            {"rec": record(head=FIX)},
            {"rec": record(carried_from="c" * 40)},
            {"applied_blocking": "-1"},
            {"extra": ("--applied-behavioural", "-1")},
        ):
            code, _, _ = self.run_main(**kwargs)
            self.assertEqual(code, 2, kwargs)
        self.assertEqual(self.fake.calls, [])


if __name__ == "__main__":
    unittest.main()
