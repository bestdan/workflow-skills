"""The task dashboard's query box (task-dashboard/query_box.py).

The Python half is tested directly: the `data-f-*` fields cards carry. The
JavaScript half's pure part (parse, check, matching and sorting) runs under
node with a stand-in for the few DOM calls it makes, so it needs node on PATH
(or TASK_DASHBOARD_NODE) and skips otherwise; no jsdom.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "task-dashboard"))

import query_box  # type: ignore[import-not-found]  # noqa: E402

NODE = os.environ.get("TASK_DASHBOARD_NODE") or shutil.which("node") or ""

# The first IIFE defines window.dashQuery and touches no DOM at load.
LIBRARY = query_box.JS.split("})();", 1)[0] + "})();"

# Elements are plain objects; a parent holds `children` and supports the one
# call order() makes, replaceChild.
HARNESS = """
var window = {};
var document = { createComment: function () { return { comment: true }; } };
function el(attrs, parent) {
  var e = { attrs: attrs, dataset: {}, parentNode: parent,
    getAttribute: function (k) { return k in this.attrs ? this.attrs[k] : null; } };
  parent.children.push(e);
  return e;
}
function parent() {
  return { children: [], replaceChild: function (n, old) {
    var i = this.children.indexOf(old);
    this.children[i] = n;
    n.parentNode = this;
  } };
}
%s
var Q = window.dashQuery;
var input = JSON.parse(process.argv[1]);
var out = {};
%s
process.stdout.write(JSON.stringify(out));
"""


def run(body: str, **inputs) -> dict:
    script = HARNESS % (LIBRARY, body)
    done = subprocess.run(
        [NODE, "-e", script, json.dumps(inputs)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(done.stdout)


class HiddenWinsTest(unittest.TestCase):
    def test_hidden_beats_a_display_rule_on_a_row(self):
        # Initiative rows are display:flex, which beats the browser's own
        # [hidden] rule, so filtered-out epics stayed on screen.
        self.assertIn("[hidden] { display:none !important; }", query_box.CSS)


class BoardCardTest(unittest.TestCase):
    def test_a_board_card_carries_its_issue_type(self):
        import server  # type: ignore[import-not-found]

        row = {
            "id": "AB-1",
            "summary": "s",
            "category": "new",
            "status_name": "To Do",
            "issue_type": "Story",
        }
        self.assertIn('data-f-type="story"', server._card(row, "example.invalid"))


class FieldsTest(unittest.TestCase):
    def test_a_jira_row_carries_its_status_and_category(self):
        row = {
            "status_name": "Needs Refinement",
            "status_category": "new",
            "assignee": "Pat",
            "priority": "High",
            "labels": '["api", "q4"]',
            "updated": "2026-12-01T00:00:00Z",
        }
        self.assertEqual(
            query_box.from_row(row, "epic", ["blocked"]),
            {
                "f-status": "Needs Refinement",
                "f-assignee": "Pat",
                "f-type": "epic",
                "f-priority": "High",
                "f-label": "api|q4",
                "f-updated": "2026-12-01T00:00:00Z",
                "f-is": "todo|blocked",
            },
        )

    def test_a_board_row_reads_category_and_priority_name(self):
        row = {"category": "indeterminate", "priority_name": "Low", "is_draft": 0}
        self.assertEqual(
            query_box.from_row(row),
            {"f-priority": "Low", "f-is": "in-progress"},
        )

    def test_a_draft_pr_is_draft(self):
        got = query_box.from_row({"repo": "o/r", "is_draft": 1}, "pr")
        self.assertEqual(got, {"f-type": "pr", "f-repo": "o/r", "f-is": "draft"})

    def test_add_flag_keeps_the_card_s_own(self):
        data = {"f-is": "todo"}
        query_box.add_flag(data, "pinned")
        query_box.add_flag(data, "pinned")
        self.assertEqual(data["f-is"], "todo|pinned")

    def test_only_epic_pages_default_to_a_status_sort(self):
        self.assertIn(
            'data-default="sort:status"', query_box.page_defaults("/epics", "Pat")
        )
        self.assertIn(
            'data-default="sort:status"', query_box.page_defaults("/initiatives", None)
        )
        self.assertIn('data-default=""', query_box.page_defaults("/now", None))


@unittest.skipUnless(NODE, "needs node on PATH, or TASK_DASHBOARD_NODE")
class ParseTest(unittest.TestCase):
    def parse(self, text, me=""):
        return run("out = Q.parse(input.text, input.me);", text=text, me=me)

    def test_a_quoted_status_and_a_sort(self):
        q = self.parse('status:"Needs Refinement" sort:status')
        self.assertEqual(q["terms"][0]["alts"][0]["field"], "status")
        self.assertEqual(q["terms"][0]["alts"][0]["value"], "needs refinement")
        self.assertEqual(q["sort"], {"key": "status", "desc": False})

    def test_status_takes_a_category_as_a_shortcut_for_is(self):
        for text in ("status:todo", "status:not-started", "is:new"):
            with self.subTest(text):
                alt = self.parse(text)["terms"][0]["alts"][0]
                self.assertEqual((alt["field"], alt["value"]), ("is", "todo"))
        alt = self.parse("status:in-progress")["terms"][0]["alts"][0]
        self.assertEqual((alt["field"], alt["value"]), ("is", "in-progress"))

    def test_commas_are_or_outside_quotes_only(self):
        q = self.parse('status:Done,"In Progress" label:"a, b"')
        self.assertEqual(
            [a["value"] for a in q["terms"][0]["alts"]], ["done", "in progress"]
        )
        self.assertEqual([a["value"] for a in q["terms"][1]["alts"]], ["a, b"])

    def test_negation_and_assignee_me(self):
        q = self.parse("-assignee:me -wip", me="Pat")
        self.assertTrue(q["terms"][0]["neg"])
        self.assertEqual(q["terms"][0]["alts"][0]["value"], "pat")
        self.assertEqual(q["words"], [{"text": "wip", "neg": True}])

    def test_bad_qualifiers_and_sorts_are_errors_not_terms(self):
        q = self.parse("owner:me sort:bogus words")
        self.assertEqual(q["terms"], [])
        self.assertIsNone(q["sort"])
        self.assertEqual(len(q["errors"]), 2)
        self.assertIn("unknown qualifier: owner:", q["errors"][0])

    def test_updated_sorts_newest_first_unless_asc(self):
        self.assertTrue(self.parse("sort:updated")["sort"]["desc"])
        self.assertFalse(self.parse("sort:updated-asc")["sort"]["desc"])
        self.assertTrue(self.parse("sort:status-desc")["sort"]["desc"])

    def test_a_half_typed_term_is_not_a_term(self):
        self.assertEqual(self.parse("status:")["terms"], [])

    def test_an_epic_prefix_scopes_the_term(self):
        q = self.parse("epic-status:todo epic-priority:high status:discovery")
        self.assertEqual(
            [
                (t["scope"], t["alts"][0]["field"], t["alts"][0]["value"])
                for t in q["terms"]
            ],
            [
                ("epic", "is", "todo"),
                ("epic", "priority", "high"),
                ("", "status", "discovery"),
            ],
        )
        self.assertIn(
            "unknown qualifier: epic-owner:", self.parse("epic-owner:x")["errors"][0]
        )


@unittest.skipUnless(NODE, "needs node on PATH, or TASK_DASHBOARD_NODE")
class MatchAndSortTest(unittest.TestCase):
    # Four cards in one lane: (key, status, category).
    CARDS = [
        ["EP-1", "Discovery", "todo"],
        ["EP-2", "In Progress", "in-progress"],
        ["EP-3", "Done", "done"],
        ["EP-4", None, None],
    ]
    SETUP = """
var lane = parent(), els = input.cards.map(function (c) {
  var a = { 'data-key': c[0], 'data-q': c[0].toLowerCase() };
  if (c[1]) a['data-f-status'] = c[1];
  if (c[2]) a['data-f-is'] = c[2];
  return el(a, lane);
});
function keys() { return lane.children.map(function (e) { return e.attrs['data-key']; }); }
function run(text) {
  var q = Q.check(Q.parse(text, ''), Q.index(els));
  return { shown: els.filter(function (e) { return Q.matches(e, q); })
             .map(function (e) { return e.attrs['data-key']; }),
           errors: q.errors, q: q };
}
"""

    def js(self, body):
        return run(self.SETUP + body, cards=self.CARDS)

    def test_sort_status_puts_not_started_last(self):
        out = self.js("Q.order(els, run('sort:status').q.sort); out.keys = keys();")
        self.assertEqual(out["keys"], ["EP-2", "EP-3", "EP-4", "EP-1"])

    def test_no_sort_restores_the_server_order(self):
        out = self.js(
            "Q.order(els, run('sort:status-desc').q.sort);"
            " out.desc = keys(); Q.order(els, null); out.keys = keys();"
        )
        self.assertEqual(out["desc"], ["EP-1", "EP-4", "EP-3", "EP-2"])
        self.assertEqual(out["keys"], ["EP-1", "EP-2", "EP-3", "EP-4"])

    def test_filters_by_name_by_category_and_by_negation(self):
        out = self.js(
            "out.name = run('status:\"in progress\"').shown;"
            " out.cat = run('status:todo').shown;"
            " out.neg = run('-is:done').shown;"
            " out.word = run('ep-3').shown;"
        )
        self.assertEqual(out["name"], ["EP-2"])
        self.assertEqual(out["cat"], ["EP-1"])
        self.assertEqual(out["neg"], ["EP-1", "EP-2", "EP-4"])
        self.assertEqual(out["word"], ["EP-3"])

    def test_a_value_no_card_has_is_dropped_with_a_note(self):
        out = self.js("out.r = run('status:Blocked'); out.r.q = null;")
        self.assertEqual(out["r"]["shown"], ["EP-1", "EP-2", "EP-3", "EP-4"])
        self.assertEqual(out["r"]["errors"], ["no card here has status:blocked"])


@unittest.skipUnless(NODE, "needs node on PATH, or TASK_DASHBOARD_NODE")
class ScopeTest(unittest.TestCase):
    """On Initiatives, status: picks the initiative cards and epic-status:
    the epic rows (data-qscope="epic") on them."""

    BODY = """
var box = parent();
var ini = el({ 'data-f-status': 'Discovery', 'data-f-is': 'todo' }, box);
var live = el({ 'data-f-status': 'In Execution', 'data-f-is': 'in-progress' }, box);
var row = el({ 'data-qscope': 'epic', 'data-f-status': 'In Execution',
  'data-f-is': 'in-progress' }, box);
var idx = Q.index([ini, live, row]);
out.keys = Object.keys(idx).sort();
function hits(text) {
  var q = Q.check(Q.parse(text, ''), idx);
  return { ini: Q.matches(ini, q), live: Q.matches(live, q),
    row: Q.matches(row, q), errors: q.errors };
}
out.own = hits('status:discovery');
out.rows = hits('epic-status:"in execution"');
out.cat = hits('epic-status:in-progress');
out.miss = hits('status:"in execution"');
"""

    def test_each_scope_answers_only_its_own_terms(self):
        out = run(self.BODY)
        self.assertIn("epic-status", out["keys"])
        self.assertIn("status", out["keys"])
        both = {"ini": True, "live": True, "row": True, "errors": []}
        self.assertEqual(out["own"], {**both, "live": False})
        self.assertEqual(out["rows"], both)
        self.assertEqual(out["cat"], both)
        # The row is In Execution too, but status: is the initiative's own.
        self.assertEqual(out["miss"], {**both, "ini": False})


if __name__ == "__main__":
    unittest.main()
