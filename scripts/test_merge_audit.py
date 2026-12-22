#!/usr/bin/env python3
"""Hermetic tests for scripts/merge-audit.py, both modes.

`gh` is replaced by FakeGh, which answers from recorded JSON shaped like the
real `gh pr list`, commit-status, rule-suite, comment and commit responses.
"""

import contextlib
import datetime as dt
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "merge_audit", ROOT / "scripts" / "merge-audit.py"
)
assert _spec is not None and _spec.loader is not None
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)
land = audit.land

REPO = "acme/widgets"
SINCE = (dt.date.today() - dt.timedelta(days=7)).isoformat()
POLICY_300 = """\
auto:
  - "scripts/**"
allowed_types: [chore, fix, feat]
"""
POLICY_400 = POLICY_300 + "size_cap: 400\n"


def sha(n):
    return f"{n:x}".rjust(40, "a")


def pr(
    number,
    merged,
    title="fix(scripts): tidy",
    body="",
    head=None,
    merge=None,
    merged_by="acme-bot",
):
    return {
        "number": number,
        "title": title,
        "body": body,
        "url": f"https://github.com/{REPO}/pull/{number}",
        "mergedAt": merged,
        "headRefOid": head or sha(number),
        "baseRefName": "main",
        "mergeCommit": {"oid": merge or sha(1000 + number)},
        "labels": [],
        "mergedBy": {"login": merged_by},
    }


def lander_comment(verdict, head, reasons, cid=1):
    lines = [
        land.MARKER,
        f"**land-pr** dry run on `{head[:7]}`: would land: **{verdict}**",
        "",
    ]
    lines += [f"- {r}" for r in reasons]
    return {"id": cid, "body": "\n".join(lines)}


class FakeGh:
    def __init__(self):
        self.prs = []
        self.statuses = {}  # head -> {context: state}
        self.runs = {}  # head -> [check run]
        self.rules = []  # rule suites
        self.comments = {}  # pr -> [comment]
        self.commits = {}  # pr -> [commit]
        self.files = {}  # pr -> [file]
        self.messages = {}  # merge sha -> commit message
        self.fail = set()  # endpoint substrings that fail
        self.fail_err = "HTTP 500"  # the stderr a failing call returns

    def __call__(self, args, stdin=None):
        joined = " ".join(args)
        for bad in self.fail:
            if bad in joined:
                return 1, "", self.fail_err
        if args[:2] == ["pr", "list"]:
            return 0, json.dumps(self.prs), ""
        endpoint = next(a for a in args if a.startswith("repos/"))
        if "/status" in endpoint:
            head = endpoint.split("/commits/")[1].split("/")[0]
            ctx = self.statuses.get(head, {})
            return (
                0,
                json.dumps(
                    [{"statuses": [{"context": c, "state": s} for c, s in ctx.items()]}]
                ),
                "",
            )
        if endpoint.endswith("/check-runs"):
            head = endpoint.split("/commits/")[1].split("/")[0]
            return 0, json.dumps([{"check_runs": self.runs.get(head, [])}]), ""
        if "rule-suites" in endpoint:
            return 0, json.dumps([self.rules]), ""
        if "/commits/" in endpoint:  # one commit's message, read with --jq
            return 0, self.messages.get(endpoint.split("/commits/")[1], "x\n"), ""
        number = int(endpoint.split("/")[4])
        if "/comments" in endpoint:
            return 0, json.dumps([self.comments.get(number, [])]), ""
        if endpoint.endswith("/commits"):
            return 0, json.dumps([self.commits.get(number, [])]), ""
        if endpoint.endswith("/files"):
            return 0, json.dumps([self.files.get(number, [])]), ""
        raise AssertionError(f"unexpected gh call: {joined}")


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGh()
        original = land.run_gh
        land.run_gh = self.fake
        self.addCleanup(setattr, land, "run_gh", original)

    def run_audit(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = audit.main(["--repo", REPO, "--since", SINCE, *extra])
        return code, out.getvalue().splitlines()


class ReviewTests(Base):
    def test_lists_only_prs_without_success_and_names_each(self):
        ok, bypassed, ungated, unknown = (
            pr(1, "2026-11-02T10:00:00Z"),
            pr(2, "2026-11-02T11:00:00Z"),
            pr(3, "2026-11-02T12:00:00Z"),
            pr(4, "2026-11-02T13:00:00Z"),
        )
        self.fake.prs = [ok, bypassed, ungated, unknown]
        self.fake.statuses = {
            sha(1): {"co-review": "success"},
            sha(2): {"co-review": "pending"},
            sha(3): {"ci": "success"},
        }
        self.fake.rules = [
            {"after_sha": sha(1002), "result": "bypass", "actor_name": "mallory"},
            {"after_sha": sha(1003), "result": "pass", "actor_name": "acme-bot"},
        ]
        code, lines = self.run_audit("--mode", "review")
        self.assertEqual(code, 0)
        self.assertFalse(any(line.startswith("#1 ") for line in lines))
        self.assertTrue(
            any(
                line.startswith("#2 bypass")
                and "pending" in line
                and "bypassed by mallory" in line
                for line in lines
            )
        )
        self.assertTrue(
            any(
                line.startswith("#3 ungated")
                and "missing" in line
                and "merged by acme-bot" in line
                for line in lines
            )
        )
        self.assertTrue(any(line.startswith("#4 unknown") for line in lines))
        self.assertEqual(
            lines[-1],
            "AUDIT: review merged=4 lacking=3 owner=0 bypass=1 ungated=1 unknown=1",
        )

    def test_a_bypass_by_the_owner_is_owner_not_an_alarm(self):
        # The default owner is the repo's owner segment, matched case-blind.
        self.fake.prs = [pr(7, "2026-11-02T10:00:00Z", merged_by="Acme")]
        self.fake.rules = [
            {"after_sha": sha(1007), "result": "bypass", "actor_name": "Acme"}
        ]
        code, lines = self.run_audit("--mode", "review")
        self.assertEqual(code, 0)
        self.assertTrue(lines[0].startswith("#7 owner"))
        self.assertIn("bypassed by Acme", lines[0])
        self.assertIn("owner=1 bypass=0", lines[-1])

    def test_owner_flag_names_the_expected_bypasser(self):
        self.fake.prs = [pr(8, "2026-11-02T10:00:00Z")]
        self.fake.rules = [
            {"after_sha": sha(1008), "result": "bypass", "actor_name": "jane"}
        ]
        _, lines = self.run_audit("--mode", "review", "--owner", "jane")
        self.assertTrue(lines[0].startswith("#8 owner"))
        _, lines = self.run_audit("--mode", "review")
        self.assertTrue(lines[0].startswith("#8 bypass"))

    def test_a_bypass_with_no_actor_falls_back_to_merged_by(self):
        self.fake.prs = [pr(9, "2026-11-02T10:00:00Z", merged_by="acme")]
        self.fake.rules = [{"after_sha": sha(1009), "result": "bypass"}]
        _, lines = self.run_audit("--mode", "review")
        self.assertTrue(lines[0].startswith("#9 owner"))
        self.assertIn("bypassed by acme (from mergedBy)", lines[0])

    def test_a_bypass_with_no_actor_and_no_merged_by_says_unknown_actor(self):
        self.fake.prs = [pr(9, "2026-11-02T10:00:00Z", merged_by=None)]
        self.fake.rules = [{"after_sha": sha(1009), "result": "bypass"}]
        _, lines = self.run_audit("--mode", "review")
        self.assertTrue(lines[0].startswith("#9 bypass"))
        self.assertIn("bypassed by an unknown actor", lines[0])
        self.assertNotIn("from mergedBy", lines[0])

    def test_unreadable_rule_suites_are_unknown_not_a_crash(self):
        self.fake.prs = [pr(5, "2026-11-02T10:00:00Z")]
        self.fake.fail = {"rule-suites"}
        self.fake.fail_err = "Not Found (HTTP 404)"
        code, lines = self.run_audit("--mode", "review")
        self.assertEqual(code, 0)
        self.assertTrue(lines[0].startswith("note: cannot read rule suites"))
        self.assertIn("needs Administration read", lines[0])
        self.assertTrue(lines[1].startswith("#5 unknown"))
        self.assertIn("merged by acme-bot", lines[1])
        self.assertIn("rule suites unreadable", lines[1])
        self.assertTrue(lines[-1].endswith("unknown=1"))

    def test_a_non_404_rule_suite_failure_names_no_permission(self):
        self.fake.prs = [pr(5, "2026-11-02T10:00:00Z")]
        self.fake.fail = {"rule-suites"}
        _, lines = self.run_audit("--mode", "review")
        self.assertTrue(lines[0].startswith("note: cannot read rule suites"))
        self.assertNotIn("Administration", lines[0])

    def test_unreadable_rule_suites_are_noted_once_per_base(self):
        self.fake.prs = [pr(n, "2026-11-02T10:00:00Z") for n in (5, 6)]
        self.fake.fail = {"rule-suites"}
        _, lines = self.run_audit("--mode", "review")
        notes = [line for line in lines if line.startswith("note: cannot read")]
        self.assertEqual(len(notes), 1)
        self.assertTrue(lines[-1].endswith("unknown=2"))

    def write_suites(self, data):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = Path(d) / "suites.json"
        path.write_text(json.dumps(data))
        return str(path)

    def test_a_saved_rule_suites_file_replaces_the_api_read(self):
        # The API read fails, as it does for a Write-role bot; the file wins.
        self.fake.prs = [pr(7, "2026-11-02T10:00:00Z"), pr(8, "2026-11-02T11:00:00Z")]
        self.fake.fail = {"rule-suites"}
        suite = {"repository_name": "widgets", "result": "bypass"}
        slurped = [
            [{**suite, "after_sha": sha(1007), "actor_name": "acme"}],
            [{**suite, "after_sha": sha(1008), "actor_name": "mallory"}],
        ]
        for data in (slurped, slurped[0] + slurped[1]):
            with self.subTest(shape="slurped" if data is slurped else "one page"):
                path = self.write_suites(data)
                code, lines = self.run_audit("--mode", "review", "--rule-suites", path)
                self.assertEqual(code, 0)
                self.assertFalse(any(line.startswith("note:") for line in lines))
                self.assertTrue(lines[0].startswith("#7 owner"))
                self.assertTrue(lines[1].startswith("#8 bypass"))
                self.assertIn("owner=1 bypass=1", lines[-1])

    def test_a_rule_suites_file_counts_only_the_base_branch(self):
        # A pass on another branch for the same sha must not hide main's bypass.
        self.fake.prs = [pr(7, "2026-11-02T10:00:00Z")]
        self.fake.fail = {"rule-suites"}
        suite = {"repository_name": "widgets", "after_sha": sha(1007)}
        path = self.write_suites(
            [
                {**suite, "ref": "refs/heads/release", "result": "pass"},
                {
                    **suite,
                    "ref": "refs/heads/main",
                    "result": "bypass",
                    "actor_name": "mallory",
                },
            ]
        )
        _, lines = self.run_audit("--mode", "review", "--rule-suites", path)
        self.assertTrue(lines[0].startswith("#7 bypass"))
        self.assertIn("bypassed by mallory", lines[0])

    def test_an_owner_named_unknown_is_not_credited_with_an_unknown_bypass(self):
        self.fake.prs = [pr(9, "2026-11-02T10:00:00Z", merged_by=None)]
        self.fake.rules = [{"after_sha": sha(1009), "result": "bypass"}]
        _, lines = self.run_audit("--mode", "review", "--owner", "unknown")
        self.assertTrue(lines[0].startswith("#9 bypass"))

    def test_a_rule_suites_file_from_another_repo_is_a_usage_error(self):
        path = self.write_suites(
            [{"repository_name": "gadgets", "after_sha": sha(1), "result": "bypass"}]
        )
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as cm:
                self.run_audit("--mode", "review", "--rule-suites", path)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("gadgets", err.getvalue())

    def test_unreadable_statuses_are_unknown_not_a_crash(self):
        self.fake.prs = [pr(6, "2026-11-02T10:00:00Z")]
        self.fake.fail = {"/status"}
        code, lines = self.run_audit("--mode", "review")
        self.assertEqual(code, 0)
        self.assertIn("cannot read statuses", lines[0])
        self.assertIn("merged by acme-bot", lines[0])
        self.assertTrue(lines[-1].endswith("unknown=1"))

    def test_a_result_at_the_search_limit_is_an_error_not_a_short_count(self):
        self.fake.prs = [pr(n, "2026-11-02T10:00:00Z") for n in range(audit.PR_LIMIT)]
        code, lines = self.run_audit("--mode", "review")
        self.assertEqual(code, 1)
        self.assertIn("search limit", lines[-1])

    def test_a_window_older_than_the_rule_suites_says_so(self):
        self.fake.prs = []
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            audit.main(["--repo", REPO, "--since", "2020-01-01", "--mode", "review"])
        self.assertTrue(out.getvalue().startswith("note: rule suites cover"))

    def test_unreadable_pr_list_exits_1(self):
        self.fake.fail = {"pr list"}
        code, lines = self.run_audit("--mode", "review")
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("AUDIT: error"))


class ShadowTests(Base):
    def test_would_land_pr_lists_later_owner_commit_and_follow_up(self):
        landed = pr(10, "2026-11-02T10:00:00Z", head=sha(12))
        fix = pr(
            11,
            "2026-11-05T10:00:00Z",
            title="fix(scripts): undo the tidy",
            body="Follow-up to #10.",
        )
        late = pr(
            13, "2026-11-12T10:00:00Z", title="fix(scripts): more", body="See #10."
        )
        unrelated = pr(
            14, "2026-11-03T10:00:00Z", title="fix(scripts): other", body="See #100."
        )
        self.fake.prs = [landed, fix, late, unrelated]
        self.fake.comments = {10: [lander_comment("yes", sha(11), ["checks green"])]}
        self.fake.commits = {
            10: [
                {
                    "sha": sha(11),
                    "author": {"login": "agent"},
                    "commit": {"message": "fix: tidy"},
                },
                {
                    "sha": sha(12),
                    "author": {"login": "owner"},
                    "commit": {"message": "tweak the wording\n\nbody"},
                },
            ]
        }
        code, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn("#10 would-land, owner-call", text)
        self.assertIn(f"later commit {sha(12)[:7]} by owner: tweak the wording", text)
        self.assertIn("follow-up #11", text)
        self.assertNotIn("follow-up #13", text)  # past 7 days
        self.assertNotIn("follow-up #14", text)  # cites #100, not #10
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=1 unknown=0 would-land=0/30",
        )

    def test_only_a_citation_that_links_the_pr_is_a_follow_up(self):
        landed = pr(10, "2026-11-02T10:00:00Z")
        cites = [
            ("fix(scripts): a", "Fixes #10.", "fix"),
            ("fix(scripts): b", "Follow-up to #10: the wording.", "fix"),
            ("fix(scripts): c", "A regression from #10.", "fix"),
            ("fix(scripts): d", f"Reverts {REPO}#10", "fix"),
            ("fix(scripts): n", "Undo #10.", "fix"),
            ("revert: tidy", "See #10.", "fix"),
            ("fix(scripts): g", "Fixing #10's wording.", "fix"),
            ("fix(scripts): h", "Rolls back #10.", "fix"),
            ("fix(scripts): i", "A fix for #10.", "fix"),
            ("fix(scripts): j", "Undoes #10.", "fix"),
            ("fix(scripts): e", "Same approach as #10.", "mention"),
            ("fix(scripts): f", "See #10 for background.", "mention"),
            ("fix(scripts): k", "Fixes #11. Same approach as #10.", "mention"),
            ("fix(scripts): l", f"Same approach as {REPO}#10.", "mention"),
            ("fix(scripts): m", "Fixes other/repo#10.", None),
            ("fix(scripts): o", "Fixes #9, #10.", "mention"),
            ("fix(scripts): p", "Revert of #10.", "mention"),
        ]
        for title, body, want in cites:
            with self.subTest(body):
                self.fake.prs = [
                    landed,
                    pr(11, "2026-11-03T10:00:00Z", title=title, body=body),
                ]
                self.fake.comments = {10: [lander_comment("yes", sha(10), [])]}
                self.fake.commits = {10: [{"sha": sha(10), "commit": {"message": "x"}}]}
                _, lines = self.run_audit("--mode", "shadow")
                text = "\n".join(lines)
                self.assertEqual("    follow-up #11" in text, want == "fix", text)
                self.assertEqual("    mention #11" in text, want == "mention", text)
                kind = "owner-call" if want == "fix" else "clean"
                self.assertIn(f"#10 would-land, {kind}", text)

    def test_a_judged_head_missing_from_the_commits_is_said_and_is_an_owner_call(self):
        self.fake.prs = [pr(40, "2026-11-02T10:00:00Z")]
        self.fake.comments = {40: [lander_comment("yes", "b" * 40, ["checks green"])]}
        self.fake.commits = {40: [{"sha": sha(40), "commit": {"message": "x"}}]}
        _, lines = self.run_audit("--mode", "shadow")
        self.assertTrue(any("is not among the PR's commits" in line for line in lines))
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=1 unknown=0 would-land=0/30",
        )

    def test_a_later_co_review_fix_commit_leaves_the_pr_clean(self):
        self.fake.prs = [pr(41, "2026-11-02T10:00:00Z")]
        self.fake.comments = {41: [lander_comment("yes", sha(41), ["checks green"])]}
        self.fake.commits = {
            41: [
                {"sha": sha(41), "commit": {"message": "feat: x"}},
                {
                    "sha": sha(42),
                    "author": {"login": "agent"},
                    "commit": {"message": "Apply co-review fixes"},
                },
            ]
        }
        _, lines = self.run_audit("--mode", "shadow")
        self.assertIn("#41 would-land, clean", "\n".join(lines))
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=1 owner-call=0 unknown=0 would-land=1/30",
        )

    def test_a_co_review_fix_beside_an_owner_commit_is_an_owner_call(self):
        self.fake.prs = [pr(46, "2026-11-02T10:00:00Z")]
        self.fake.comments = {46: [lander_comment("yes", sha(46), ["checks green"])]}
        self.fake.commits = {
            46: [
                {"sha": sha(46), "commit": {"message": "feat: x"}},
                {
                    "sha": sha(47),
                    "author": {"login": "agent"},
                    "commit": {"message": "Apply co-review fixes"},
                },
                {
                    "sha": sha(48),
                    "author": {"login": "owner"},
                    "commit": {"message": "tweak the wording"},
                },
            ]
        }
        _, lines = self.run_audit("--mode", "shadow")
        text = "\n".join(lines)
        self.assertIn("#46 would-land, owner-call", text)
        self.assertIn(f"later commit {sha(48)[:7]} by owner", text)
        self.assertNotIn("co-review fixes", text)
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=1 unknown=0 would-land=0/30",
        )

    def test_unreadable_comments_are_unknown_though_not_shadowed(self):
        self.fake.prs = [pr(49, "2026-11-02T10:00:00Z")]
        self.fake.fail = {"issues/49/comments"}
        _, lines = self.run_audit("--mode", "shadow")
        self.assertIn("#49 unknown  cannot read comments:", lines[0])
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=0 clean=0 owner-call=0 unknown=1 would-land=0/30",
        )

    def test_unreadable_commits_are_unknown_and_not_counted(self):
        self.fake.prs = [pr(45, "2026-11-02T10:00:00Z")]
        self.fake.comments = {45: [lander_comment("yes", sha(45), ["checks green"])]}
        self.fake.fail = {"pulls/45/commits"}
        _, lines = self.run_audit("--mode", "shadow")
        self.assertTrue(any("commits: unknown" in line for line in lines))
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=1 would-land=0/30",
        )

    def test_a_follow_up_alone_makes_an_owner_call(self):
        self.fake.prs = [
            pr(43, "2026-11-02T10:00:00Z"),
            pr(44, "2026-11-03T10:00:00Z", title="fix(scripts): a", body="Fixes #43."),
        ]
        self.fake.comments = {43: [lander_comment("yes", sha(43), ["checks green"])]}
        self.fake.commits = {43: [{"sha": sha(43), "commit": {"message": "feat: x"}}]}
        _, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=1 unknown=0 would-land=0/30",
        )

    def test_hold_verdict_is_not_counted_and_unshadowed_prs_are_skipped(self):
        self.fake.prs = [pr(20, "2026-11-02T10:00:00Z"), pr(21, "2026-11-02T11:00:00Z")]
        self.fake.comments = {
            20: [
                lander_comment(
                    "no", sha(20), ["no co-review evidence for head aaaaaaa"]
                )
            ]
        }
        code, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )

    def test_posted_holds_that_shadow_assumes_away_or_ci_has_since_settled(self):
        off = "tier human: AGENT_LAND=off: agent landing is switched off"
        pending = "check `gate` is pending"
        passed = {"name": "gate", "status": "completed", "conclusion": "success"}
        failed = {"name": "gate", "status": "completed", "conclusion": "failure"}
        late = {"name": "late", "status": "completed", "conclusion": "failure"}
        late_ok = {"name": "late", "status": "completed", "conclusion": "success"}
        rows = [
            ("only AGENT_LAND", [off], [], {}, 1),
            ("pending check since passed", [off, pending], [passed], {}, 1),
            ("pending check since failed", [off, pending], [failed], {}, 0),
            ("pending check no longer reports", [off, pending], [], {}, 0),
            (
                "pending status since passed",
                [off, pending],
                [],
                {"gate": "success"},
                1,
            ),
            ("pending status since failed", [off, pending], [], {"gate": "failure"}, 0),
            ("a check created after the comment, failing", [off], [late], {}, 0),
            (
                "a late check failing beside a settled pending one",
                [off, pending],
                [passed, late],
                {},
                0,
            ),
            ("a late status failing", [off], [], {"late": "failure"}, 0),
            ("a late check that passed", [off], [late_ok], {}, 1),
            (
                "a real tier hold beside AGENT_LAND",
                [off, "tier human: README.md matches no auto glob"],
                [],
                {},
                0,
            ),
            (
                "a failed check whose name contains AGENT_LAND",
                [off, "check `AGENT_LAND-lint` is failure"],
                [],
                {},
                0,
            ),
            ("a no with no parsed reasons", [], [], {}, 0),
        ]
        for label, reasons, runs, statuses, want in rows:
            with self.subTest(label):
                self.fake.prs = [pr(60, "2026-11-02T10:00:00Z")]
                self.fake.comments = {60: [lander_comment("no", sha(60), reasons)]}
                self.fake.commits = {60: [{"sha": sha(60), "commit": {"message": "x"}}]}
                self.fake.runs = {sha(60): runs}
                self.fake.statuses = {sha(60): statuses}
                _, lines = self.run_audit("--mode", "shadow")
                self.assertEqual(
                    lines[-1],
                    f"AUDIT: shadow shadowed=1 clean={want} owner-call=0 unknown=0 would-land={want}/30",
                )

    def test_a_yes_verdict_is_held_by_a_check_that_failed_after_it(self):
        self.fake.prs = [pr(61, "2026-11-02T10:00:00Z")]
        self.fake.comments = {61: [lander_comment("yes", sha(61), [])]}
        self.fake.runs = {
            sha(61): [{"name": "late", "status": "completed", "conclusion": "failure"}]
        }
        _, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )

    def test_unreadable_checks_on_a_pending_hold_are_unknown(self):
        self.fake.prs = [pr(60, "2026-11-02T10:00:00Z")]
        self.fake.comments = {
            60: [lander_comment("no", sha(60), ["check `gate` is pending"])]
        }
        self.fake.fail = {"check-runs"}
        _, lines = self.run_audit("--mode", "shadow")
        self.assertIn("#60 unknown  cannot re-read checks:", lines[0])
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=1 would-land=0/30",
        )

    def _sized_pr(self):
        self.fake.prs = [pr(30, "2026-11-02T10:00:00Z")]
        self.fake.comments = {
            30: [
                lander_comment(
                    "no",
                    sha(30),
                    ["tier human: size 350 changed lines over size_cap 300"],
                )
            ]
        }
        self.fake.files = {
            30: [
                {
                    "filename": "scripts/a.py",
                    "additions": 300,
                    "deletions": 50,
                    "status": "modified",
                }
            ]
        }
        self.fake.commits = {30: [{"sha": sha(30), "commit": {"message": "x"}}]}

    def run_with_policy(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as fh:
            fh.write(text)
        self.addCleanup(Path(fh.name).unlink)
        return self.run_audit("--mode", "shadow", "--policy", fh.name)

    def test_an_unreadable_re_tier_is_unknown(self):
        self._sized_pr()
        self.fake.fail = {"pulls/30/files"}
        _, lines = self.run_with_policy(POLICY_400)
        self.assertIn("#30 unknown  cannot re-tier:", lines[0])
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=1 would-land=0/30",
        )

    def test_350_line_pr_counts_under_a_400_cap_policy(self):
        self._sized_pr()
        _, lines = self.run_with_policy(POLICY_400)
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=1 owner-call=0 unknown=0 would-land=1/30",
        )

    def test_350_line_pr_does_not_count_under_the_default_300(self):
        self._sized_pr()
        _, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )
        _, lines = self.run_with_policy(POLICY_300)
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )

    def test_policy_does_not_override_a_non_tier_hold(self):
        self._sized_pr()
        self.fake.comments[30] = [
            lander_comment(
                "no",
                sha(30),
                [
                    "tier human: size 350 changed lines over size_cap 300",
                    "`co-review` status on aaaaaaa is missing, not success",
                ],
            )
        ]
        _, lines = self.run_with_policy(POLICY_400)
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )

    def test_policy_does_not_override_a_late_failing_check(self):
        self._sized_pr()
        self.fake.runs = {
            sha(30): [{"name": "late", "status": "completed", "conclusion": "failure"}]
        }
        _, lines = self.run_with_policy(POLICY_400)
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )

    def test_a_hold_only_for_being_a_draft_counts(self):
        self.fake.prs = [pr(60, "2026-11-02T10:00:00Z")]
        self.fake.comments = {60: [lander_comment("no", sha(60), ["PR is a draft"])]}
        self.fake.commits = {60: [{"sha": sha(60), "commit": {"message": "x"}}]}
        _, lines = self.run_audit("--mode", "shadow")
        self.assertIn("#60 would-land, clean (held only as a draft)", "\n".join(lines))
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=1 owner-call=0 unknown=0 would-land=1/30",
        )

    def test_a_draft_hold_beside_another_hold_does_not_count(self):
        self.fake.prs = [pr(61, "2026-11-02T10:00:00Z")]
        self.fake.comments = {
            61: [
                lander_comment(
                    "no",
                    sha(61),
                    ["PR is a draft", "no co-review evidence for head aaaaaaa"],
                )
            ]
        }
        _, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=0 owner-call=0 unknown=0 would-land=0/30",
        )

    def test_a_draft_hold_is_ignored_under_a_policy(self):
        self._sized_pr()
        self.fake.comments[30] = [
            lander_comment(
                "no",
                sha(30),
                [
                    "PR is a draft",
                    "tier human: size 350 changed lines over size_cap 300",
                ],
            )
        ]
        _, lines = self.run_with_policy(POLICY_400)
        self.assertEqual(
            lines[-1],
            "AUDIT: shadow shadowed=1 clean=1 owner-call=0 unknown=0 would-land=1/30",
        )


class ShadowHoldTests(Base):
    def setUp(self):
        super().setUp()
        size = "tier human: size 350 changed lines over size_cap 300"
        path = "tier human: scripts/typecheck.sh matches always_human"
        self.fake.prs = [
            pr(70, "2026-11-02T10:00:00Z"),
            pr(71, "2026-11-02T11:00:00Z"),
            pr(72, "2026-11-02T12:00:00Z"),
            pr(73, "2026-11-02T13:00:00Z"),
        ]
        self.fake.comments = {
            70: [
                lander_comment(
                    "no",
                    sha(70),
                    [size, path, path, "evidence: 2 unresolved finding(s)"],
                )
            ],
            71: [lander_comment("no", sha(71), ["evidence: a preference call"])],
            72: [lander_comment("no", sha(72), [])],
            73: [lander_comment("yes", sha(73), [])],
        }
        self.fake.commits = {73: [{"sha": sha(73), "commit": {"message": "x"}}]}

    def test_holds_are_tallied_once_per_category_with_only_counts(self):
        _, lines = self.run_audit("--mode", "shadow")
        self.assertEqual(
            lines[-2],
            "HOLDS: held=3 tier-size=1/0 tier-always-human=1/0 tier-no-auto-glob=0/0"
            " tier-other=0/0 evidence-findings=1/0 evidence-verification=0/0"
            " evidence-preference=1/1 evidence-stack=0/0 evidence-consult=0/0"
            " evidence-round=0/0 no-evidence=0/0 co-review-status=0/0 checks=0/0"
            " other=0/0 unparsed=1/1",
        )
        self.assertFalse(any("held:" in line for line in lines))

    def test_holds_flag_lists_each_held_pr(self):
        _, lines = self.run_audit("--mode", "shadow", "--holds")
        text = "\n".join(lines)
        self.assertIn("#70 held: tier-size, tier-always-human, evidence-findings", text)
        self.assertIn("    evidence: 2 unresolved finding(s)", text)
        self.assertIn("#72 held: unparsed", text)
        self.assertNotIn("#73 held", text)

    def test_each_hold_line_lands_in_its_category(self):
        rows = [
            # The wording before v2.325.0, still in older comments.
            ("evidence: 2 unresolved finding(s)", "evidence-findings"),
            ("no co-review evidence for head abcdef0", "no-evidence"),
            ("evidence unreadable: bad json", "no-evidence"),
            (
                "`co-review` status on abcdef0 is missing, not success",
                "co-review-status",
            ),
            ("PR is closed", "other"),
        ]
        for reason, want in rows:
            with self.subTest(reason):
                self.assertEqual(audit.hold_category(reason), want)

    # The next three take the lander's own lines, so rewording one there fails
    # here instead of moving its PRs to `other` or `tier-other`.

    def test_each_tier_hold_the_lander_writes_has_a_category(self):
        files = [
            {"path": path, "additions": 100, "deletions": 0, "status": "modified"}
            for path in (
                "README.md",
                "notes/always_human.md",
                "scripts/land-pr.py",
                "docs/a.md",
            )
        ]
        policy = POLICY_300 + 'always_human:\n  - "docs/**"\n'
        _, reasons, _, _ = land.tier({"title": "tidy"}, files, policy, "on")
        _, invalid, _, _ = land.tier({}, files, "always_human: docs\n", "on")
        self.assertEqual(
            [audit.hold_category(f"tier human: {r}") for r in reasons + invalid],
            [
                "tier-other",  # the title
                "tier-no-auto-glob",
                "tier-no-auto-glob",  # a path naming another category
                "tier-always-human",
                "tier-always-human",
                "tier-size",
                "tier-other",  # an invalid policy naming another category
            ],
            reasons + invalid,
        )

    def test_each_check_hold_the_lander_writes_has_a_category(self):
        holds = land.check_holds({}, [], {"gate"}) + land.check_holds(
            {"lint": "pending", "unit": "failure"}, [], set()
        )
        self.assertEqual(len(holds), 4, holds)
        self.assertEqual({audit.hold_category(h) for h in holds}, {"checks"}, holds)

    def test_each_evidence_hold_the_lander_writes_has_a_category(self):
        record = {
            "unresolved_findings": 2,
            "verification_open": 1,
            "consult_calls": [
                {"confidence": 100, "kind": "preference"},
                {"confidence": 0, "kind": "stack"},
                {"confidence": 60, "kind": "technical"},
            ],
            "next_round": "another round",
        }
        self.assertEqual(
            [audit.hold_category(h) for h in land.evidence_holds(record, 85)],
            [
                "evidence-findings",
                "evidence-verification",
                "evidence-preference",
                "evidence-stack",
                "evidence-consult",
                "evidence-round",
            ],
        )

    def test_a_policy_re_tier_supplies_the_tier_hold(self):
        self.fake.prs = [pr(30, "2026-11-02T10:00:00Z")]
        self.fake.comments = {
            30: [
                lander_comment(
                    "no",
                    sha(30),
                    ["tier human: title is not a Conventional Commit"],
                )
            ]
        }
        self.fake.files = {
            30: [
                {
                    "filename": "scripts/a.py",
                    "additions": 300,
                    "deletions": 50,
                    "status": "modified",
                }
            ]
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as fh:
            fh.write(POLICY_300)
        self.addCleanup(Path(fh.name).unlink)
        _, lines = self.run_audit("--mode", "shadow", "--policy", fh.name)
        self.assertTrue(lines[-2].startswith("HOLDS: held=1 tier-size=1/1 "), lines[-2])
        self.assertIn(" tier-other=0/0 ", lines[-2])


LANDED_MESSAGE = (
    "fix(scripts): tidy (#50)\n\nLanded-by: land-pr.sh\nCo-review-head: abc\n"
)


class LandedTests(Base):
    def test_lists_trailer_merges_with_follow_ups_and_missing_labels(self):
        labelled = pr(50, "2026-11-02T10:00:00Z")
        labelled["labels"] = [{"name": "landed-by-agent"}]
        unlabelled = pr(51, "2026-11-02T11:00:00Z")
        by_hand = pr(52, "2026-11-02T12:00:00Z")
        revert = pr(
            53,
            "2026-11-04T10:00:00Z",
            title="fix: revert #50 (fix(scripts): tidy)",
        )
        late = pr(
            54, "2026-11-12T10:00:00Z", title="fix(scripts): again", body="See #51."
        )
        self.fake.prs = [labelled, unlabelled, by_hand, revert, late]
        self.fake.messages = {sha(1050): LANDED_MESSAGE, sha(1051): LANDED_MESSAGE}
        code, lines = self.run_audit("--mode", "landed")
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn("#50 landed 2026-11-02", text)
        self.assertIn("#51 landed 2026-11-02", text)
        self.assertNotIn("#52 landed", text)
        self.assertIn("follow-up #53", text)
        self.assertNotIn("follow-up #54", text)  # past 7 days
        self.assertEqual(text.count("lacks the `landed-by-agent` label"), 1)
        self.assertEqual(
            lines[-1], "AUDIT: landed landed=2 followed-up=1 unlabeled=1 unknown=0"
        )

    def test_a_mention_is_listed_but_not_a_follow_up(self):
        mention = pr(
            57,
            "2026-11-03T10:00:00Z",
            title="fix(scripts): other",
            body="Same approach as #50.",
        )
        self.fake.prs = [pr(50, "2026-11-02T10:00:00Z"), mention]
        self.fake.messages = {sha(1050): LANDED_MESSAGE}
        _, lines = self.run_audit("--mode", "landed")
        text = "\n".join(lines)
        self.assertIn("    mention #57", text)
        self.assertNotIn("follow-up #57", text)
        self.assertEqual(
            lines[-1], "AUDIT: landed landed=1 followed-up=0 unlabeled=1 unknown=0"
        )

    def test_a_trailer_quoted_mid_line_is_not_a_landing(self):
        self.fake.prs = [pr(55, "2026-11-02T10:00:00Z")]
        self.fake.messages = {
            sha(1055): "docs: say `Landed-by: land-pr.sh` is the trailer\n"
        }
        _, lines = self.run_audit("--mode", "landed")
        self.assertEqual(
            lines[-1], "AUDIT: landed landed=0 followed-up=0 unlabeled=0 unknown=0"
        )

    def test_an_unreadable_merge_commit_is_unknown_not_a_crash(self):
        self.fake.prs = [pr(56, "2026-11-02T10:00:00Z")]
        self.fake.fail = {"/commits/"}
        code, lines = self.run_audit("--mode", "landed")
        self.assertEqual(code, 0)
        self.assertIn("#56 unknown", lines[0])
        self.assertTrue(lines[-1].endswith("unknown=1"))


class BackfillTests(Base):
    def run_backfill(self):
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as fh:
            fh.write(POLICY_300)
        self.addCleanup(Path(fh.name).unlink)
        return self.run_audit("--mode", "backfill", "--policy", fh.name)

    def test_each_verdict_after_the_fact(self):
        green = {"name": "gate", "status": "completed", "conclusion": "success"}
        red = {"name": "gate", "status": "completed", "conclusion": "failure"}
        first, head = sha(71), sha(72)

        def commit(s, message):
            return {"sha": s, "commit": {"message": message}}

        rows = [
            # (label, path, head co-review, head run, commits, follow-up,
            #  unreadable endpoint, summary, a line the output must carry)
            (
                "clean",
                "scripts/a.py",
                "success",
                green,
                [commit(head, "fix: tidy")],
                False,
                None,
                "clean=1 owner-call=0 unknown=0 would-land=1/30",
                "#70 clean",
            ),
            (
                "a round's commit with a Co-review: body line is still clean",
                "scripts/a.py",
                "success",
                green,
                [
                    commit(first, "fix: tidy"),
                    commit(head, "fix: keep it a bool\n\nCo-review: it held a path."),
                ],
                False,
                None,
                "clean=1 owner-call=0 unknown=0 would-land=1/30",
                "#70 clean",
            ),
            (
                "an Apply co-review fixes commit is still clean",
                "scripts/a.py",
                "success",
                green,
                [commit(first, "fix: tidy"), commit(head, "Apply co-review fixes")],
                False,
                None,
                "clean=1 owner-call=0 unknown=0 would-land=1/30",
                "#70 clean",
            ),
            (
                "a co-review scope alone is an owner call",
                "scripts/a.py",
                "success",
                green,
                [
                    commit(first, "fix: tidy"),
                    commit(head, "fix(co-review): drop the gate"),
                ],
                False,
                None,
                "clean=0 owner-call=1 unknown=0 would-land=0/30",
                f"    after review passed: {head[:7]} fix(co-review): drop the gate",
            ),
            (
                "any other commit after review passed is an owner call",
                "scripts/a.py",
                "success",
                green,
                [commit(first, "fix: tidy"), commit(head, "reword the error")],
                False,
                None,
                "clean=0 owner-call=1 unknown=0 would-land=0/30",
                f"    after review passed: {head[:7]} reword the error",
            ),
            (
                "a follow-up fix is an owner call",
                "scripts/a.py",
                "success",
                green,
                [commit(head, "fix: tidy")],
                True,
                None,
                "clean=0 owner-call=1 unknown=0 would-land=0/30",
                "    follow-up #80: fix(scripts): undo",
            ),
            (
                "a fix that only mentions it is clean, and listed",
                "scripts/a.py",
                "success",
                green,
                [commit(head, "fix: tidy")],
                "Same approach as #70.",
                None,
                "clean=1 owner-call=0 unknown=0 would-land=1/30",
                "    mention #80 merged 2026-11-04: fix(scripts): undo"
                " (cites it without saying it fixes or reverts it; not counted)",
            ),
            (
                "no co-review success on the merged head",
                "scripts/a.py",
                "pending",
                green,
                [commit(head, "fix: tidy")],
                False,
                None,
                "clean=0 owner-call=0 unknown=0 would-land=0/30",
                "1 ineligible: no co-review success on the merged head",
            ),
            (
                "a red check on the merged head",
                "scripts/a.py",
                "success",
                red,
                [commit(head, "fix: tidy")],
                False,
                None,
                "clean=0 owner-call=0 unknown=0 would-land=0/30",
                "1 ineligible: checks on the merged head not green",
            ),
            (
                "not auto under the policy",
                "skills/x/SKILL.md",
                "success",
                green,
                [commit(head, "fix: tidy")],
                False,
                None,
                "clean=0 owner-call=0 unknown=0 would-land=0/30",
                "1 ineligible: not auto",
            ),
            (
                "an unreadable read is unknown, not a crash",
                "scripts/a.py",
                "success",
                green,
                [commit(head, "fix: tidy")],
                False,
                "/commits",
                "clean=0 owner-call=0 unknown=1 would-land=0/30",
                "#70 unknown",
            ),
        ]
        for label, path, review, run, commits, follow, bad, summary, line in rows:
            with self.subTest(label):
                self.fake.prs = [pr(70, "2026-11-02T10:00:00Z", head=head)]
                if follow:
                    self.fake.prs.append(
                        pr(
                            80,
                            "2026-11-04T10:00:00Z",
                            title="fix(scripts): undo",
                            body=follow if isinstance(follow, str) else "Fixes #70.",
                        )
                    )
                self.fake.files = {
                    70: [
                        {
                            "filename": path,
                            "additions": 5,
                            "deletions": 0,
                            "status": "modified",
                        }
                    ],
                    80: [
                        {
                            "filename": "scripts/a.py",
                            "additions": 1,
                            "deletions": 0,
                            "status": "modified",
                        }
                    ],
                }
                self.fake.statuses = {
                    first: {"co-review": "success"},
                    head: {"co-review": review},
                }
                self.fake.runs = {head: [run]}
                self.fake.commits = {70: commits}
                self.fake.fail = {bad} if bad else set()
                _, lines = self.run_backfill()
                self.assertEqual(lines[-1], f"AUDIT: backfill {summary}")
                if line.startswith("#70 "):
                    self.assertTrue(lines[0].startswith(line), lines)
                else:
                    self.assertIn(line, lines)


class UsageTests(Base):
    def test_bad_since_and_policy_outside_shadow_are_usage_errors(self):
        for argv in (
            ["--repo", REPO, "--since", "11/01/2026", "--mode", "review"],
            ["--repo", REPO, "--since", SINCE, "--mode", "review", "--policy", "x.yml"],
            ["--repo", REPO, "--since", SINCE, "--mode", "landed", "--owner", "x"],
            ["--repo", REPO, "--since", SINCE, "--mode", "landed", "--holds"],
            [
                "--repo",
                REPO,
                "--since",
                SINCE,
                "--mode",
                "shadow",
                "--rule-suites",
                "x",
            ],
            [
                "--repo",
                REPO,
                "--since",
                SINCE,
                "--mode",
                "review",
                "--rule-suites",
                "/nonexistent/x.json",
            ],
            ["--repo", "widgets", "--since", SINCE, "--mode", "review"],
            ["--repo", REPO, "--since", SINCE, "--mode", "backfill"],
        ):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    audit.main(argv)
                self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
