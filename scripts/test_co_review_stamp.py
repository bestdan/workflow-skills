#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-stamp.py.

Replaces the module's run_gh() seam with a fake `gh` that keeps a PR's issue
comments in memory, so create, update-in-place, duplicate collapse and the
failure path are all exercised without a network. The marker regex below is
the shape the fleet view's parser (scripts/task-dashboard/github_fleet.py)
reads; a change here that breaks it breaks the gauge.
"""

import contextlib
import importlib.util
import io
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-stamp.py"

_spec = importlib.util.spec_from_file_location("co_review_stamp", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
stamp_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stamp_mod)

REPO = "owner/name"
PR = 42
HEAD_A = "a" * 40
HEAD_B = "b" * 40
MARKER_RE = re.compile(r"<!-- co-review-stamp v1 head=([0-9a-f]{40}) -->")


def stamped_head(body):
    match = MARKER_RE.search(body)
    assert match is not None, f"no stamp marker in {body!r}"
    return match.group(1)


class FakeGh:
    """An in-memory PR comment thread behind the `gh api` calls the script makes."""

    def __init__(
        self,
        login="me",
        comments=(),
        fail_on=None,
        fail_path=None,
        failure=(1, "HTTP 403: Resource not accessible by integration"),
    ):
        self.login = login
        self.comments = [dict(c) for c in comments]
        self.head = HEAD_B
        self.base_branch = "main"
        self.base_tip = HEAD_A
        self.next_id = 1000
        self.fail_on = fail_on  # a method ("GET", "POST", ...) that should fail
        # When set, fail_on applies only to calls naming this path fragment, so a
        # test can fail the comment listing while `gh api user` still succeeds.
        self.fail_path = fail_path
        self.failure = failure  # (exit code, stderr) of the failing call
        self.calls = []

    def _url(self, cid):
        return f"https://github.com/{REPO}/pull/{PR}#issuecomment-{cid}"

    def run_gh(self, args, stdin=None):
        self.calls.append(args)
        method = args[args.index("--method") + 1] if "--method" in args else "GET"
        on_path = self.fail_path is None or any(self.fail_path in a for a in args)
        if method == self.fail_on and on_path:
            code, err = self.failure
            return code, "", err
        if args[:2] == ["pr", "view"]:
            if args[-1] == "headRefOid,baseRefName":
                return (
                    0,
                    json.dumps(
                        {
                            "headRefOid": self.head,
                            "baseRefName": self.base_branch,
                            "baseRefOid": self.base_tip,
                        }
                    ),
                    "",
                )
            return 0, self.head, ""
        if args[:2] == ["api", "user"]:
            return 0, self.login + "\n", ""
        if method == "GET":
            lines = [
                json.dumps(
                    {
                        "id": c["id"],
                        "login": c["login"],
                        "body": c["body"],
                        "url": self._url(c["id"]),
                    }
                )
                for c in self.comments
            ]
            return 0, "\n".join(lines) + "\n", ""
        path = args[args.index("--method") + 2]
        if method == "POST":
            cid = self.next_id
            self.next_id += 1
            body = json.loads(stdin)["body"]
            self.comments.append({"id": cid, "login": self.login, "body": body})
            return 0, json.dumps({"html_url": self._url(cid)}), ""
        cid = int(path.rsplit("/", 1)[1])
        if method == "PATCH":
            for c in self.comments:
                if c["id"] == cid:
                    c["body"] = json.loads(stdin)["body"]
            return 0, json.dumps({"html_url": self._url(cid)}), ""
        if method == "DELETE":
            self.comments = [c for c in self.comments if c["id"] != cid]
            return 0, "", ""
        raise AssertionError(f"unexpected gh call {args}")

    def writes(self):
        return [a for a in self.calls if "--method" in a]

    def write_methods(self):
        return [a[a.index("--method") + 1] for a in self.writes()]

    def stamps(self):
        return [c for c in self.comments if MARKER_RE.search(c["body"])]


class StampTests(unittest.TestCase):
    def use(self, fake):
        orig = stamp_mod.run_gh
        stamp_mod.run_gh = fake.run_gh
        self.addCleanup(setattr, stamp_mod, "run_gh", orig)
        return fake

    def run_main(self, head=HEAD_A, summary="claude ✅ ran · 2 findings", extra=()):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--repo", REPO, "--pr", str(PR), "--head", head, "--summary", summary]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stamp_mod.main([*argv, *extra])
        return code, out.getvalue(), err.getvalue()

    def test_initial_stamp_rejects_retarget_and_missing_base(self):
        fake = self.use(FakeGh())
        options = ("--expect-current-head", HEAD_B, "--expect-base-branch", "main")
        for branch, message in (
            ("release", "stale PR base branch"),
            (None, "missing PR base branch"),
        ):
            with self.subTest(branch=branch):
                fake.base_branch = branch
                code, _, err = self.run_main(extra=options)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertEqual(fake.writes(), [])
        fake.base_branch = "main"
        fake.base_tip = "c" * 40
        code, _, err = self.run_main(extra=options)
        self.assertEqual(code, 0, err)
        self.assertEqual(stamped_head(fake.stamps()[0]["body"]), HEAD_A)

    def test_guard_checks_live_head_without_changing_reviewed_stamp_sha(self):
        fake = self.use(FakeGh())
        guard = ("--expect-current-head", HEAD_B)
        code, _, err = self.run_main(extra=guard)
        self.assertEqual(code, 0, err)
        self.assertEqual(stamped_head(fake.stamps()[0]["body"]), HEAD_A)
        fake.calls.clear()
        fake.head = "c" * 40
        code, _, err = self.run_main(summary="stale publication", extra=guard)
        self.assertEqual(code, 1)
        self.assertIn("stale PR head", err)
        self.assertEqual(fake.writes(), [])

    def test_creates_one_stamp_naming_the_head(self):
        fake = self.use(FakeGh())
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("STAMPED: created https://"), out)
        self.assertEqual(len(fake.stamps()), 1)
        body = fake.stamps()[0]["body"]
        self.assertEqual(stamped_head(body), HEAD_A)
        self.assertTrue(body.startswith(f"<!-- co-review-stamp v1 head={HEAD_A} -->\n"))
        # The fake answers any GET, so pin the listing call itself: without
        # --paginate, gh returns one page and a stamp past it would be missed.
        listing = [a for a in fake.calls if f"repos/{REPO}/issues/{PR}/comments" in a]
        self.assertTrue(any("--paginate" in a for a in listing), fake.calls)

    def test_reruns_keep_one_stamp(self):
        fake = self.use(FakeGh())
        self.run_main(head=HEAD_A)
        first_id = fake.stamps()[0]["id"]
        for name, head, outcome, writes in (
            ("same body writes nothing", HEAD_A, "unchanged", []),
            ("new head edits in place", HEAD_B, "updated", ["PATCH"]),
        ):
            with self.subTest(name):
                fake.calls.clear()
                code, out, _ = self.run_main(head=head)
                self.assertEqual(code, 0)
                self.assertTrue(out.startswith(f"STAMPED: {outcome} "), out)
                self.assertEqual(fake.write_methods(), writes)
                self.assertEqual([c["id"] for c in fake.stamps()], [first_id])
                self.assertEqual(stamped_head(fake.stamps()[0]["body"]), head)

    def test_duplicates_collapse_to_the_oldest(self):
        old = stamp_mod.stamp_body(HEAD_A, "x")
        fake = self.use(
            FakeGh(
                comments=[
                    {"id": 5, "login": "me", "body": old},
                    {"id": 9, "login": "me", "body": old},
                ]
            )
        )
        code, _, _ = self.run_main(head=HEAD_B)
        self.assertEqual(code, 0)
        self.assertEqual([c["id"] for c in fake.stamps()], [5])
        self.assertIn(HEAD_B, fake.stamps()[0]["body"])

    def test_other_accounts_and_unrelated_comments_are_left_alone(self):
        theirs = {
            "id": 3,
            "login": "someone",
            "body": stamp_mod.stamp_body(HEAD_A, "x"),
        }
        plain = {"id": 4, "login": "me", "body": "LGTM, mentions co-review-stamp"}
        fake = self.use(FakeGh(comments=[theirs, plain]))
        code, out, _ = self.run_main(head=HEAD_B)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("STAMPED: created "), out)
        self.assertIn(theirs, fake.comments)
        self.assertIn(plain, fake.comments)

    def test_a_failed_gh_call_exits_1_with_one_line_and_changes_nothing(self):
        old = {"id": 5, "login": "me", "body": stamp_mod.stamp_body(HEAD_A, "x")}
        denied = (1, "HTTP 403: Resource not accessible by integration")
        listing = f"repos/{REPO}/issues/{PR}/comments"
        # `call` is what the error must name, so each row fails at its own step.
        for name, comments, on, path, failure, call, writes in (
            ("gh missing", [], "GET", "user", (127, "not found"), "api user", []),
            ("login read denied", [], "GET", "user", denied, "api user", []),
            ("listing denied", [], "GET", listing, denied, listing, []),
            ("create denied", [], "POST", None, denied, "POST", ["POST"]),
            ("update denied", [old], "PATCH", None, denied, "PATCH", ["PATCH"]),
        ):
            with self.subTest(name):
                fake = self.use(
                    FakeGh(
                        comments=comments, fail_on=on, fail_path=path, failure=failure
                    )
                )
                code, out, err = self.run_main(head=HEAD_B)
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("co-review-stamp: "), err)
                self.assertEqual(len(err.strip().splitlines()), 1, err)
                self.assertIn(call, err)
                self.assertIn(f"(rc {failure[0]}): {failure[1]}", err)
                self.assertEqual(fake.write_methods(), writes)
                self.assertEqual(fake.comments, comments)

    def test_a_failed_duplicate_delete_is_a_warning_not_a_failure(self):
        old = stamp_mod.stamp_body(HEAD_A, "x")
        fake = self.use(
            FakeGh(
                comments=[
                    {"id": 5, "login": "me", "body": old},
                    {"id": 9, "login": "me", "body": old},
                ],
                fail_on="DELETE",
            )
        )
        code, out, err = self.run_main(head=HEAD_B)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("STAMPED: updated "), out)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertTrue(err.startswith("co-review-stamp: warning: "), err)
        self.assertIn("9", err)
        kept = [c for c in fake.stamps() if c["id"] == 5][0]
        self.assertEqual(stamped_head(kept["body"]), HEAD_B)

    def test_summary_is_folded_to_one_line(self):
        fake = self.use(FakeGh())
        self.run_main(summary="two\nlines")
        body = fake.stamps()[0]["body"]
        self.assertEqual(len(body.splitlines()), 2)
        self.assertTrue(body.endswith("two lines"))

    def test_short_or_uppercase_sha_is_a_usage_error(self):
        self.use(FakeGh())
        for bad in ("abc1234", "A" * 40):
            with self.subTest(bad=bad), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    stamp_mod.main(
                        ["--repo", REPO, "--pr", "1", "--head", bad, "--summary", "s"]
                    )
                self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
