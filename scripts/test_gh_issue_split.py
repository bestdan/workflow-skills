#!/usr/bin/env python3
"""Hermetic tests for commands/handlers/assets/gh-issue-split.py.

Stubs the module's run_gh() seam so nothing shells out to `gh`. Covers what
fails silently when wrong: the sub-issue POST carries the child's DATABASE id,
existing links past page one are not re-added, a 422 (child already has another
parent) is recorded and the batch continues, and `inspect` reports a parent
rollup so the skill can refuse it.
"""

import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "commands" / "handlers" / "assets" / "gh-issue-split.py"

_spec = importlib.util.spec_from_file_location("gh_issue_split", ASSET)
assert _spec is not None and _spec.loader is not None, f"cannot load {ASSET}"
gh_issue_split = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gh_issue_split)

REPO = "bestdan/scratch"


def entry(ref):
    """An API list entry. An int is a local issue; `owner/name#n` is foreign."""
    if isinstance(ref, int):
        return {
            "number": ref,
            "state": "open",
            "repository_url": f"https://api.github.com/repos/{REPO}",
        }
    owner, number = ref.split("#")
    return {
        "number": int(number),
        "state": "open",
        "repository_url": f"https://api.github.com/repos/{owner}",
    }


def pages(refs, size):
    items = [entry(r) for r in refs]
    return [items[i : i + size] for i in range(0, len(items), size)] or [[]]


class FakeRepo:
    def __init__(self, ids, lists=None, page_size=100, refuse=(), post_error=None):
        self.ids = dict(ids)
        self.lists = dict(lists or {})  # (issue, tail) -> [numbers]
        self.page_size = page_size
        self.refuse = set(refuse)
        self.post_error = post_error
        self.posts = []

    def run_gh(self, args, stdin=None):
        if args[:3] == ["api", "--method", "POST"]:
            parent = int(args[3].split("/issues/")[1].split("/")[0])
            if self.post_error:
                return 1, "", self.post_error
            child_id = json.loads(stdin)["sub_issue_id"]
            child = next(n for n, i in self.ids.items() if i == child_id)
            if child in self.refuse:
                return 1, "", "gh: Validation Failed (HTTP 422)"
            self.posts.append((parent, json.loads(stdin)))
            return 0, "{}", ""
        if args[:3] == ["api", "--paginate", "--slurp"]:
            path = args[3]
            issue = int(path.split("/issues/")[1].split("/")[0])
            tail = path.split(f"/issues/{issue}/")[1]
            return (
                0,
                json.dumps(pages(self.lists.get((issue, tail), []), self.page_size)),
                "",
            )
        if args[0] == "api":
            issue = int(args[1].rsplit("/", 1)[1])
            if issue not in self.ids:
                return 1, "", "gh: Not Found (HTTP 404)"
            return (
                0,
                json.dumps(
                    {
                        "id": self.ids[issue],
                        "title": f"issue {issue}",
                        "state": "open",
                        "labels": [{"name": "status:2_ready"}],
                        "milestone": {"title": "M1"},
                    }
                ),
                "",
            )
        raise AssertionError(f"unexpected gh call: {args}")


class Base(unittest.TestCase):
    def use(self, fake):
        original = gh_issue_split.run_gh
        gh_issue_split.run_gh = fake.run_gh
        self.addCleanup(setattr, gh_issue_split, "run_gh", original)
        return fake


class LinkTests(Base):
    def test_post_carries_database_id_not_number(self):
        fake = self.use(FakeRepo({40: 9040, 41: 9041, 42: 9042}))
        result = gh_issue_split.link(REPO, 40, [41, 42], apply=True)
        self.assertEqual(
            fake.posts, [(40, {"sub_issue_id": 9041}), (40, {"sub_issue_id": 9042})]
        )
        self.assertEqual([e["child"] for e in result["linked"]], [41, 42])

    def test_dry_run_writes_nothing(self):
        fake = self.use(FakeRepo({40: 1, 41: 2}))
        result = gh_issue_split.link(REPO, 40, [41])
        self.assertEqual(fake.posts, [])
        self.assertFalse(result["applied"])
        self.assertEqual([e["child"] for e in result["linked"]], [41])

    def test_existing_link_past_page_one_is_not_readded(self):
        existing = list(range(100, 135)) + [41]
        ids = {n: n + 9000 for n in existing + [40, 42]}
        fake = self.use(FakeRepo(ids, {(40, "sub_issues"): existing}, page_size=30))
        result = gh_issue_split.link(REPO, 40, [41, 42], apply=True)
        self.assertEqual(result["existing"], [41])
        self.assertEqual(fake.posts, [(40, {"sub_issue_id": 9042})])

    def test_repeated_child_is_linked_once(self):
        fake = self.use(FakeRepo({40: 1, 41: 2}))
        result = gh_issue_split.link(REPO, 40, [41, 41], apply=True)
        self.assertEqual(len(fake.posts), 1)
        self.assertEqual(result["existing"], [41])

    def test_422_is_refused_and_batch_continues(self):
        fake = self.use(FakeRepo({40: 1, 41: 2, 42: 3}, refuse={41}))
        with contextlib.redirect_stderr(io.StringIO()):
            result = gh_issue_split.link(REPO, 40, [41, 42], apply=True)
        self.assertEqual([e["child"] for e in result["refused"]], [41])
        self.assertEqual(fake.posts, [(40, {"sub_issue_id": 3})])

    def test_other_post_failure_is_fatal(self):
        self.use(FakeRepo({40: 1, 41: 2}, post_error="gh: Forbidden (HTTP 403)"))
        with self.assertRaises(SystemExit):
            gh_issue_split.link(REPO, 40, [41], apply=True)

    def test_missing_child_is_fatal(self):
        self.use(FakeRepo({40: 1}))
        with self.assertRaises(SystemExit):
            gh_issue_split.link(REPO, 40, [99], apply=True)

    def test_text_report_names_linked_existing_and_refused(self):
        self.use(
            FakeRepo(
                {40: 1, 41: 2, 42: 3, 43: 4}, {(40, "sub_issues"): [41]}, refuse={42}
            )
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = gh_issue_split.main(
                [
                    "link",
                    "--repo",
                    REPO,
                    "--parent",
                    "40",
                    "--child",
                    "41",
                    "--child",
                    "42",
                    "--child",
                    "43",
                    "--apply",
                ]
            )
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("linked 1 sub-issue(s)\n  #43", text)
        self.assertIn("Already a sub-issue (1):\n  #41", text)
        self.assertIn("Refused by GitHub (1):\n  #42", text)

    def test_self_link_refused_before_any_call(self):
        self.use(FakeRepo({}))
        with contextlib.redirect_stderr(io.StringIO()):
            code = gh_issue_split.main(
                ["link", "--repo", REPO, "--parent", "40", "--child", "#40"]
            )
        self.assertEqual(code, 2)

    def test_other_repo_ref_refused(self):
        self.use(FakeRepo({}))
        with contextlib.redirect_stderr(io.StringIO()):
            code = gh_issue_split.main(
                ["link", "--repo", REPO, "--parent", "40", "--child", "other/repo#41"]
            )
        self.assertEqual(code, 2)


class RefTests(Base):
    def test_repo_prefix_matches_case_insensitively(self):
        self.assertEqual(gh_issue_split.parse_ref("BestDan/Scratch#41", REPO), 41)

    def test_pull_request_is_refused(self):
        class PullRequestRepo(FakeRepo):
            def run_gh(self, args, stdin=None):
                code, out, err = super().run_gh(args, stdin)
                if args == ["api", f"repos/{REPO}/issues/40"]:
                    out = json.dumps({**json.loads(out), "pull_request": {}})
                return code, out, err

        self.use(PullRequestRepo({40: 1}))
        with self.assertRaises(SystemExit) as ctx:
            gh_issue_split.inspect(REPO, 40)
        self.assertIn("is a pull request", str(ctx.exception))


class InspectTests(Base):
    def test_issue_with_no_edges_or_sub_issues(self):
        self.use(FakeRepo({40: 1}))
        data = gh_issue_split.inspect(REPO, 40)
        self.assertEqual(data["blocked_by"], [])
        self.assertEqual(data["blocking"], [])
        self.assertEqual(data["foreign"], [])
        self.assertEqual(data["sub_issues"], 0)

    def test_reports_edges_and_rollup_count(self):
        self.use(
            FakeRepo(
                {40: 1},
                {
                    (40, "dependencies/blocked_by"): [10, "other/repo#7"],
                    (40, "dependencies/blocking"): [50, 51],
                    (40, "sub_issues"): [41],
                },
            )
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gh_issue_split.main(
                ["inspect", "--repo", REPO, "--issue", f"{REPO}#40"]
            )
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual([e["number"] for e in data["blocked_by"]], [10])
        self.assertEqual([e["number"] for e in data["blocking"]], [50, 51])
        self.assertEqual(
            data["foreign"], [{"relation": "blocked_by", "ref": "other/repo#7"}]
        )
        self.assertEqual(data["sub_issues"], 1)
        self.assertEqual(data["milestone"], "M1")
        self.assertEqual(data["labels"], ["status:2_ready"])


if __name__ == "__main__":
    unittest.main()
