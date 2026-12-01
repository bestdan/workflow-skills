#!/usr/bin/env python3
"""Hermetic tests for scripts/task-dashboard/jira_twg.py.

No twg is ever run: every call goes through a fake runner that replays the
fixtures in scripts/task-dashboard/fixtures/twg/.
Needs Python 3.11: run via scripts/test-task-dashboard-twg.sh.
"""

import copy
import importlib.util
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "scripts" / "task-dashboard"
FIXTURES = PKG / "fixtures" / "twg"
ACLI_FIXTURES = PKG / "fixtures" / "acli"

sys.path.insert(0, str(PKG))


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, PKG / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # jira_twg imports jira_acli by name
    spec.loader.exec_module(mod)
    return mod


jira_acli = load_module("jira_acli")
jira_twg = load_module("jira_twg")
views = load_module("views")

FIELD_IDS = {"sprint": "customfield_10303", "flagged": "customfield_10007"}
CONFIG = {
    "jira": {
        "board_ids": [40, 41],
        "fields": FIELD_IDS,
        "site": "example.invalid",
        "twg_path": "/x/twg",
    }
}


def load(name):
    return json.loads((FIXTURES / name).read_text())


def reply(payload, rc=0, stderr=""):
    return rc, json.dumps(payload), stderr


class FakeRunner:
    """Replays queued results in order and records every argv."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        return self.results.pop(0)


def query_page(issues, next_cursor=""):
    return {
        "data": {"issues": issues},
        "pageInfo": {"hasNextPage": bool(next_cursor), "nextCursor": next_cursor},
    }


def option(argv, flag):
    return argv[argv.index(flag) + 1]


class RunnerSeamTests(unittest.TestCase):
    def test_missing_binary_is_data_not_exception(self):
        rc, _, err = jira_twg.run_twg(["/nonexistent/twg-binary"])
        self.assertEqual(rc, 127)
        self.assertIn("twg not found", err)

    def test_timeout_is_data_not_exception(self):
        rc, _, err = jira_twg.run_twg(
            [sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2
        )
        self.assertEqual(rc, 124)
        self.assertIn("twg timed out after 0.2s", err)

    def test_timeout_with_mocked_subprocess(self):
        def expire(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

        with mock.patch.object(jira_twg.subprocess, "run", expire):
            self.assertEqual(jira_twg.run_twg(["twg"], timeout=1)[0], 124)


class ClassifyTests(unittest.TestCase):
    def call(self, rc, stdout, stderr=""):
        runner = FakeRunner((rc, stdout, stderr))
        return jira_twg.query_issues("x", ["summary"], site="s", runner=runner)

    def test_auth_required_fixture(self):
        text = (FIXTURES / "real-error-auth-required.json").read_text()
        with self.assertRaises(jira_acli.AuthError) as ctx:
            self.call(77, text)
        self.assertIn("twg exited 77: AUTH_REQUIRED", str(ctx.exception))

    def test_401_without_auth_code_is_auth(self):
        body = {"ok": False, "error": {"code": "HTTP_ERROR", "statusCode": 401}}
        with self.assertRaises(jira_acli.AuthError):
            self.call(1, json.dumps(body))

    def test_other_envelope_is_not_auth(self):
        body = {"ok": False, "error": {"code": "BAD_JQL", "statusCode": 400,
                                       "message": "bad jql"}}  # fmt: skip
        with self.assertRaises(jira_acli.AcliError) as ctx:
            self.call(1, json.dumps(body))
        self.assertNotIsInstance(ctx.exception, jira_acli.AuthError)
        self.assertIn("twg exited 1: BAD_JQL: bad jql", str(ctx.exception))

    def test_ok_false_fails_even_with_rc_zero(self):
        body = {"ok": False, "error": {"code": "BAD_JQL", "statusCode": 400}}
        with self.assertRaises(jira_acli.AcliError):
            self.call(0, json.dumps(body))

    def test_non_json_is_acli_error_naming_twg(self):
        cases = [
            (124, "", "twg timed out after 120s"),
            (127, "", "twg not found: twg"),
            (1, "Traceback (most recent call last):\n  File x", ""),
            (0, "not json", ""),
        ]
        for rc, out, err in cases:
            with self.subTest(rc=rc, out=out):
                with self.assertRaises(jira_acli.AcliError) as ctx:
                    self.call(rc, out, err)
                self.assertNotIsInstance(ctx.exception, jira_acli.AuthError)
                self.assertIn("twg", str(ctx.exception))
                self.assertNotIn("acli", str(ctx.exception))

    def test_stack_trace_mentioning_unauthorized_is_not_auth(self):
        with self.assertRaises(jira_acli.AcliError) as ctx:
            self.call(1, "Traceback: unauthorized 401")
        self.assertNotIsInstance(ctx.exception, jira_acli.AuthError)


class QueryTests(unittest.TestCase):
    def test_argv_frame(self):
        runner = FakeRunner(reply(query_page([])))
        jira_twg.query_issues(
            "assignee = currentUser()",
            ["summary", "status"],
            twg="/x/twg",
            site="example.invalid",
            runner=runner,
        )
        argv = runner.calls[0]
        self.assertEqual(
            argv[:7],
            ["/x/twg", "--mode", "agent", "--site", "example.invalid", "jira", "workitem"],
        )  # fmt: skip
        self.assertEqual(argv[-4:], ["-o", "json", "--output-summary", "none"])
        self.assertEqual(option(argv, "--jql"), "assignee = currentUser()")
        self.assertEqual(option(argv, "--fields"), "summary,status")
        self.assertEqual(option(argv, "--limit"), str(jira_twg.PAGE_SIZE))
        self.assertNotIn("--after", argv)

    def test_empty_site_omits_the_flag(self):
        runner = FakeRunner(reply(query_page([])))
        jira_twg.query_issues("key = DEMO-1", ["summary"], site="", runner=runner)
        self.assertEqual(runner.calls[0][:4], ["twg", "--mode", "agent", "jira"])

    def test_stops_on_empty_cursor(self):
        page = load("real-query-page-1.json")
        page["pageInfo"] = {"hasNextPage": True, "nextCursor": ""}
        runner = FakeRunner(reply(page))
        issues = jira_twg.query_issues("x", ["summary"], site="s", runner=runner)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(len(issues), len(page["data"]["issues"]))

    def test_repeated_cursor_raises(self):
        page = load("real-query-page-1.json")
        runner = FakeRunner(*[reply(page)] * 5)
        with self.assertRaises(jira_acli.AcliError) as ctx:
            jira_twg.query_issues("x", ["summary"], site="s", runner=runner)
        self.assertIn("cursor-1", str(ctx.exception))
        self.assertEqual(len(runner.calls), 2)

    def test_two_pages_in_order_deduped(self):
        one = load("real-query-page-1.json")
        two = load("real-query-page-2.json")
        two["pageInfo"] = {"hasNextPage": False, "nextCursor": ""}
        two["data"]["issues"].append(copy.deepcopy(one["data"]["issues"][0]))
        runner = FakeRunner(reply(one), reply(two))
        issues = jira_twg.query_issues("x", ["summary"], site="s", runner=runner)
        self.assertEqual(len(runner.calls), 2)
        self.assertEqual(option(runner.calls[1], "--after"), "cursor-1")
        want = [i["key"] for i in one["data"]["issues"] + two["data"]["issues"][:-1]]
        self.assertEqual([i["key"] for i in issues], want)
        self.assertEqual(len(want), len(set(want)))

    def test_missing_issues_array_raises(self):
        runner = FakeRunner(reply({"data": {}, "pageInfo": {}}))
        with self.assertRaises(jira_acli.AcliError):
            jira_twg.query_issues("x", ["summary"], site="s", runner=runner)


class SprintTests(unittest.TestCase):
    def test_real_fixture(self):
        text = (FIXTURES / "real-sprints-active.json").read_text()
        runner = FakeRunner((0, text, ""))
        sprints = jira_twg.active_sprints(40, twg="/x/twg", site="s", runner=runner)
        self.assertTrue(sprints)
        for s in sprints:
            self.assertEqual(set(s), {"id", "name", "startDate", "endDate"})
            self.assertIsInstance(s["id"], int)
        self.assertEqual(sprints[0]["id"], 504)
        argv = runner.calls[0]
        self.assertEqual(argv[6:10], ["board", "sprints", "query", "--id"])
        self.assertEqual(option(argv, "--id"), "40")
        self.assertEqual(option(argv, "--state"), "active")

    def test_non_active_is_filtered(self):
        payload = {"data": {"sprints": [{"id": 1, "state": "closed"},
                                        {"id": "2", "state": "active"}]}}  # fmt: skip
        runner = FakeRunner(reply(payload))
        got = jira_twg.active_sprints(1, site="s", runner=runner)
        self.assertEqual([s["id"] for s in got], [2])


class ParseTests(unittest.TestCase):
    def test_parity_with_acli_fixture(self):
        acli_raw = json.loads(
            (ACLI_FIXTURES / "real-view-links-both-ways.json").read_text()
        )
        if isinstance(acli_raw, list):
            acli_raw = acli_raw[0]
        issue = load("derived-query-links-both-ways.json")["data"]["issues"][0]
        source = jira_twg.TwgJiraSource(CONFIG, FakeRunner(), key_chunk=50)
        got = source.parse(issue)
        want = jira_acli.parse_issue(acli_raw, FIELD_IDS)
        self.assertEqual(got["issue"], want["issue"])
        self.assertEqual(got["links"], want["links"])
        self.assertTrue(got["links"])

    def test_to_view_shape_drops_envelope(self):
        issue = load("real-query-links-sprints-flagged-parent.json")["data"]["issues"][
            0
        ]
        shaped = jira_twg.to_view_shape(issue)
        self.assertEqual(set(shaped), {"key", "fields"})
        for k in ("self", "expand", "url", "id", "key"):
            self.assertNotIn(k, shaped["fields"])
        self.assertEqual(shaped["key"], issue["key"])

    def test_epic_name_matches_acli(self):
        acli_raw = json.loads(
            (ACLI_FIXTURES / "real-view-links-both-ways.json").read_text()
        )
        if isinstance(acli_raw, list):
            acli_raw = acli_raw[0]
        issue = load("derived-query-links-both-ways.json")["data"]["issues"][0]
        source = jira_twg.TwgJiraSource(CONFIG, FakeRunner(), key_chunk=50)
        twg_row = source.parse(issue)["issue"]
        acli_row = jira_acli.parse_issue(acli_raw, FIELD_IDS)["issue"]
        self.assertEqual(views.epic_name(twg_row), views.epic_name(acli_row))
        self.assertTrue(views.epic_name(twg_row))

    def test_recorded_parent_keeps_nested_fields(self):
        issue = load("real-query-links-sprints-flagged-parent.json")["data"]["issues"][
            0
        ]
        self.assertEqual(issue["key"], "BETA-109")
        row = jira_twg.TwgJiraSource(CONFIG, FakeRunner(), key_chunk=50).parse(issue)
        raw = json.loads(row["issue"]["raw_json"])
        self.assertIsInstance(raw["fields"]["parent"]["fields"], dict)
        self.assertEqual(
            views.epic_name(row["issue"]), issue["parent"]["fields"]["summary"]
        )
        self.assertIs(row["issue"]["flagged"], True)
        self.assertEqual(row["issue"]["sprint_state"], "active")

    def test_issue_type_and_story_points_read_back(self):
        issue = load("derived-query-links-both-ways.json")["data"]["issues"][0]
        issue = copy.deepcopy(issue)
        issue["issuetype"] = {"name": "Epic"}
        issue["customfield_10300"] = 3
        row = jira_twg.TwgJiraSource(CONFIG, FakeRunner(), key_chunk=50).parse(issue)
        self.assertEqual(views.issue_type(row["issue"]), "Epic")
        self.assertEqual(views.story_points(row["issue"]), 3)

    def test_description_lands_as_an_excerpt(self):
        issue = copy.deepcopy(
            load("derived-query-links-both-ways.json")["data"]["issues"][0]
        )
        issue["description"] = {
            "type": "doc",
            "version": 1,
            "content": [
                {"type": "paragraph", "content": [
                    {"type": "text", "text": "Move the queue "},
                    {"type": "mention", "attrs": {"text": "@someone"}},
                    {"type": "text", "text": "before <Friday>."},
                ]},
            ],
        }  # fmt: skip
        row = jira_twg.TwgJiraSource(CONFIG, FakeRunner(), key_chunk=50).parse(issue)
        raw = json.loads(row["issue"]["raw_json"])
        want = "Move the queue before <Friday>."
        self.assertEqual(raw["fields"]["description"], want)
        self.assertEqual(views.description(row["issue"]), want)
        self.assertIsNone(views.description({"raw_json": "{}"}))

    def test_issue_type_and_story_points_missing_read_none(self):
        for fields in ({}, {"issuetype": "Epic", "customfield_10300": True},
                       {"issuetype": {"name": ""}, "customfield_10300": "3"}):  # fmt: skip
            with self.subTest(fields=fields):
                row = {"raw_json": json.dumps({"fields": fields})}
                self.assertIsNone(views.issue_type(row))
                self.assertIsNone(views.story_points(row))
        for raw in ("not json", None, "[]"):
            with self.subTest(raw=raw):
                self.assertIsNone(views.issue_type({"raw_json": raw}))
                self.assertIsNone(views.story_points({"raw_json": raw}))


class SourceTests(unittest.TestCase):
    def source(self, *results, key_chunk=2):
        runner = FakeRunner(*results)
        return jira_twg.TwgJiraSource(CONFIG, runner, key_chunk=key_chunk), runner

    def test_search_requests_full_field_list(self):
        page = load("real-query-page-1.json")
        page["pageInfo"] = {"hasNextPage": False, "nextCursor": ""}
        source, runner = self.source(reply(page))
        keys = source.search("assignee = currentUser()")
        self.assertEqual(keys, [i["key"] for i in page["data"]["issues"]])
        fields = option(runner.calls[0], "--fields").split(",")
        self.assertEqual(
            fields,
            [*jira_acli.VIEW_FIELDS, "customfield_10303", "customfield_10007"],
        )
        self.assertEqual(runner.calls[0][3:5], ["--site", "example.invalid"])
        self.assertEqual(runner.calls[0][0], "/x/twg")

    def test_view_serves_cache_and_queries_rest_unscoped(self):
        page = load("real-query-page-1.json")
        page["pageInfo"] = {"hasNextPage": False, "nextCursor": ""}
        issues = page["data"]["issues"]
        cached = [i["key"] for i in issues]
        other = copy.deepcopy(issues[0])
        other["key"] = "BETA-900"
        source, runner = self.source(reply(query_page([other])))
        source._cache.update({i["key"]: i for i in issues})
        res = source.view(cached + ["BETA-900", "BETA-901", cached[0]])
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(
            option(runner.calls[0], "--jql"), "key in (BETA-900, BETA-901)"
        )
        self.assertEqual(list(res.issues), cached + ["BETA-900"])
        self.assertEqual(res.failed, ["BETA-901"])
        self.assertIn("BETA-901", res.errors["BETA-901"])
        self.assertEqual(res.issues["BETA-900"]["key"], "BETA-900")

    def test_view_after_search_makes_no_call(self):
        page = query_page([{"key": "BETA-1", "summary": "s"}])
        source, runner = self.source(reply(page))
        keys = source.search("x")
        res = source.view(keys)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(res.failed, [])
        self.assertEqual(source.parse(res.issues["BETA-1"])["issue"]["key"], "BETA-1")

    def test_view_chunks_and_follows_pages(self):
        first = query_page([{"key": "BETA-1"}], "c1")
        second = query_page([{"key": "BETA-2"}])
        third = query_page([{"key": "BETA-3"}])
        source, runner = self.source(reply(first), reply(second), reply(third))
        res = source.view(["BETA-1", "BETA-2", "BETA-3"])
        self.assertEqual(len(runner.calls), 3)
        self.assertEqual(option(runner.calls[1], "--after"), "c1")
        self.assertEqual(option(runner.calls[2], "--jql"), "key in (BETA-3)")
        self.assertEqual(list(res.issues), ["BETA-1", "BETA-2", "BETA-3"])

    def test_view_keeps_a_failed_chunk_apart_from_a_good_one(self):
        boom = (1, "", "boom")
        source, runner = self.source(boom, reply(query_page([{"key": "BETA-3"}])))
        res = source.view(["BETA-1", "BETA-2", "BETA-3"])
        self.assertEqual(list(res.issues), ["BETA-3"])
        self.assertEqual(res.failed, ["BETA-1", "BETA-2"])
        self.assertIn("boom", res.errors["BETA-1"])
        self.assertIn("boom", res.errors["BETA-2"])

    def test_view_still_raises_auth(self):
        auth = (77, (FIXTURES / "real-error-auth-required.json").read_text(), "")
        source, _ = self.source(auth)
        with self.assertRaises(jira_acli.AuthError):
            source.view(["BETA-1"])

    def test_active_sprints_adds_board_id(self):
        text = (FIXTURES / "real-sprints-active.json").read_text()
        source, runner = self.source((0, text, ""), (0, text, ""))
        sprints = source.active_sprints()
        self.assertEqual({s["board_id"] for s in sprints}, {40, 41})
        self.assertEqual(len(runner.calls), 2)

    def test_site_and_twg_path_default(self):
        cfg = {"jira": {"board_ids": [], "fields": FIELD_IDS}}
        source = jira_twg.TwgJiraSource(cfg, key_chunk=5)
        self.assertEqual(source.twg, "twg")
        self.assertEqual(source.site, "")


class TwgReadyTests(unittest.TestCase):
    def test_argv_and_success(self):
        runner = FakeRunner(reply({"data": {"accountId": "x"}}))
        self.assertTrue(jira_twg.twg_ready("/x/twg", "example.invalid", runner))
        self.assertEqual(
            runner.calls[0],
            ["/x/twg", "--mode", "agent", "--site", "example.invalid", "whoami",
             "-o", "json", "--output-summary", "none"],
        )  # fmt: skip

    def test_empty_site_omits_the_flag(self):
        runner = FakeRunner(reply({"data": {"accountId": "x"}}))
        jira_twg.twg_ready("twg", "", runner)
        self.assertEqual(runner.calls[0][:4], ["twg", "--mode", "agent", "whoami"])

    def test_not_ready_cases(self):
        for result in (
            (1, json.dumps({"data": {"accountId": "x"}}), ""),
            reply({"data": {}}),
            (0, "not json", ""),
            (127, "", "twg not found"),
        ):
            with self.subTest(result=result):
                self.assertFalse(jira_twg.twg_ready("twg", "s", FakeRunner(result)))

    def test_probe_uses_the_short_timeout(self):
        seen = []

        def runner(argv, timeout):
            seen.append(timeout)
            return reply({"data": {"accountId": "x"}})

        jira_twg.twg_ready("twg", "s", runner)
        self.assertEqual(seen, [jira_twg.PROBE_TIMEOUT])
        self.assertLess(jira_twg.PROBE_TIMEOUT, jira_twg.DEFAULT_TIMEOUT)

    def test_a_raising_runner_is_not_ready(self):
        def boom(argv, timeout):
            raise OSError("no")

        self.assertFalse(jira_twg.twg_ready("twg", "s", boom))


PSEUDONYM_PROJECTS = {"DEMO", "ALPHA", "BETA", "OTHR"}
ISSUE_KEY = re.compile(r"\b([A-Z][A-Z0-9]*)-\d+\b")


class FixtureHygieneTests(unittest.TestCase):
    """Keeps real recordings safe: no email, account id, site domain or real key."""

    def test_no_identifying_text(self):
        files = [p for p in FIXTURES.rglob("*") if p.is_file()]
        self.assertTrue(files)
        for path in files:
            text = path.read_text()
            with self.subTest(path.name):
                self.assertNotIn("@", text)
                self.assertNotIn("atlassian.net", text.lower())
                self.assertNotIn("accountid", text.lower())
                self.assertNotIn("emailaddress", text.lower())
                unlisted = set(ISSUE_KEY.findall(text)) - PSEUDONYM_PROJECTS
                self.assertTrue(not unlisted, "issue key outside PSEUDONYM_PROJECTS")


if __name__ == "__main__":
    unittest.main()
