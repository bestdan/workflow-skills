#!/usr/bin/env python3
"""Hermetic tests for scripts/task-dashboard/workstreams.py and linear_api.py.

The mirror is seeded through the real writers (github_fleet.write, the `prs`
table as the Jira sync's GitHub step writes it), then the `workstreams` sync
step runs with a fake `gh` runner (the open-milestones read) and a fake Linear
runner, which records every request. Nothing reaches GitHub or Linear, and
every owner, repo, team and project here is invented. Needs Python 3.11: run
via scripts/test-task-dashboard-workstreams.sh.
"""

import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "scripts" / "task-dashboard"
sys.path.insert(0, str(PKG))
sys.path.insert(0, str(ROOT / "scripts"))

import agent_view  # type: ignore[import-not-found]  # noqa: E402
import config  # type: ignore[import-not-found]  # noqa: E402
import db  # type: ignore[import-not-found]  # noqa: E402
import fleet_now  # type: ignore[import-not-found]  # noqa: E402
import github_fleet  # type: ignore[import-not-found]  # noqa: E402
import lane_tabs  # type: ignore[import-not-found]  # noqa: E402
import linear_api  # type: ignore[import-not-found]  # noqa: E402
import linear_issues  # type: ignore[import-not-found]  # noqa: E402
import sync  # type: ignore[import-not-found]  # noqa: E402
import themes  # type: ignore[import-not-found]  # noqa: E402
import views  # type: ignore[import-not-found]  # noqa: E402
import whynot  # type: ignore[import-not-found]  # noqa: E402
import workstream_github  # type: ignore[import-not-found]  # noqa: E402
import workstream_linear  # type: ignore[import-not-found]  # noqa: E402
import workstream_model  # type: ignore[import-not-found]  # noqa: E402
import workstream_prs  # type: ignore[import-not-found]  # noqa: E402
import workstreams  # type: ignore[import-not-found]  # noqa: E402
import overlay  # type: ignore[import-not-found]  # noqa: E402
import test_task_dashboard_server as server_harness  # noqa: E402

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)
REPO = "acme/widgets"


def ts(days_ago):
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def pr_url(n):
    return f"https://github.com/{REPO}/pull/{n}"


def issue_url(n):
    return f"https://github.com/{REPO}/issues/{n}"


def issue(n, *labels, milestone=None, title=None, updated=1, blocked_by=()):
    return {
        "kind": "issue", "key": issue_url(n), "url": issue_url(n), "repo": REPO,
        "number": n, "title": title or f"issue {n}", "labels": list(labels),
        "milestone": {"number": milestone, "title": f"m{milestone}"} if milestone else None,
        "created": ts(30), "updated": ts(updated),
        "blocked_by_keys": list(blocked_by) or None,
    }  # fmt: skip


def awaiting(n, title, *, closes=(), role="author", updated=1):
    return {
        "kind": "pr", "key": pr_url(n), "url": pr_url(n), "repo": REPO,
        "number": n, "title": title, "head_ref": f"feat/{n}", "role": role,
        "ci_state": "success", "in_queue": False, "queue_misses": ["co_review"],
        "review_decision": None, "created": ts(5), "updated": ts(updated),
        "closes": [{"repo": REPO, "number": i, "milestone": m} for i, m in closes],
    }  # fmt: skip


DESIGN = {
    "kind": "design",
    "key": f"https://github.com/{REPO}/blob/main/dev_docs/designs/2026-10-01-sync.md",
    "url": f"https://github.com/{REPO}/blob/main/dev_docs/designs/2026-10-01-sync.md",
    "repo": REPO,
    "path": "dev_docs/designs/2026-10-01-sync.md",
    "title": "Two-way sync",
    "status": "proposed",
    "created": "2026-10-01",
    "refs": [{"repo": REPO, "number": 13}],
}

ROWS = [
    issue(10, "status:3_started", milestone=3),
    issue(11, milestone=4),
    issue(12, "status:2_ready", milestone=5, updated=20),
    issue(13, title="Track WID-9 rollout"),
    issue(14, title="unrelated"),
    awaiting(20, "feat: export csv [WID-7]", closes=[(10, 3)]),
    awaiting(21, "fix: a thing WID-8"),
    awaiting(22, "chore: bump", role="others"),
    DESIGN,
]

MILESTONES = [
    # number, title, description, open, closed, updated days ago
    (3, "Export", "Ship CSV export.\napproved: yes", 2, 3, 2),
    (4, "Bulk import", "Not yet agreed.", 1, 0, 2),
    (5, "Cleanup", "approved: yes", 1, 1, 25),
]

PROJECTS = [
    {"id": "p-1", "name": "Widget export API", "status": "started", "progress": 0.4},
    {"id": "p-2", "name": "Import pipeline", "status": "planned", "progress": 0.0},
    {"id": "p-3", "name": "Finished", "status": "completed", "progress": 1.0},
    {"id": "p-4", "name": "Ideas", "status": "backlog", "progress": 0.0},
]

ISSUES = {"WID-7": "p-1", "WID-8": None, "WID-9": "p-2"}


class FakeGh:
    """Answers the open-milestones read; records each argv."""

    def __init__(self, milestones=MILESTONES):
        self.calls = []
        self.milestones = milestones

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        assert any("repositoryOwner" in a for a in argv), argv
        # A milestone is (number, title, description, open, closed,
        # updated days ago[, repo]); the repo defaults to REPO.
        by_repo: dict = {}
        for n, t, d, o, c, u, *rest in self.milestones:
            repo = rest[0] if rest else REPO
            by_repo.setdefault(repo, []).append(
                {
                    "number": n, "title": t, "description": d, "dueOn": None,
                    "url": f"https://github.com/{repo}/milestone/{n}",
                    "updatedAt": ts(u),
                    "open": {"totalCount": o}, "closed": {"totalCount": c},
                }
            )  # fmt: skip
        repos = {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [
                {"nameWithOwner": r, "milestones": {"nodes": nodes}}
                for r, nodes in by_repo.items()
            ],
        }
        return 0, json.dumps({"data": {"repositoryOwner": {"repositories": repos}}}), ""


class FakeLinear:
    """Answers linear_api's two queries; records each request body and key."""

    def __init__(self, fail=None, projects=None, issues=None):
        self.calls = []
        self.fail = fail
        self.projects: list = PROJECTS if projects is None else projects
        self.issues: dict = ISSUES if issues is None else issues

    def __call__(self, body, key, timeout):
        self.calls.append((body, key))
        if self.fail:
            raise self.fail
        page = {"hasNextPage": False, "endCursor": None}
        if "projects(" in body["query"]:
            nodes = [
                {
                    "id": p["id"], "name": p["name"],
                    "url": f"https://linear.app/acme/project/{p['id']}",
                    "progress": p["progress"], "targetDate": None,
                    "updatedAt": ts(1),
                    "status": {"name": p["status"].title(), "type": p["status"]},
                    "teams": {"nodes": [{"key": "WID"}]},
                    "initiatives": {"nodes": p.get("initiatives", [])},
                }
                for p in self.projects
            ]  # fmt: skip
            return {"data": {"projects": {"pageInfo": page, "nodes": nodes}}}
        assert "issues(" in body["query"], body
        nodes = [
            {"identifier": k, "project": {"id": p} if p else None}
            for k, p in self.issues.items()
        ]
        return {"data": {"issues": {"pageInfo": page, "nodes": nodes}}}


def seed(conn, rows=ROWS):
    github_fleet.write(conn, rows, NOW)
    conn.execute(
        "INSERT INTO prs (url, repo, number, title, head_ref, is_draft,"
        " review_decision, ci_state, role, updated, raw_json)"
        " VALUES (?, ?, ?, ?, ?, 0, NULL, 'success', 'author', ?, ?)",
        (pr_url(20), REPO, 20, "feat: export csv [WID-7]", "feat/20", ts(1),
         json.dumps({"createdAt": ts(5)})),
    )  # fmt: skip
    conn.execute(
        "INSERT INTO sync_runs (kind, started_at, finished_at, outcome, counts)"
        " VALUES (?, ?, ?, 'ok', '{}')",
        (github_fleet.RUN_KIND, ts(0), ts(0)),
    )
    conn.commit()


def fleet_cfg(**linear):
    cfg = config.deep_merge(config.DEFAULTS, server_harness.USER_CONFIG)
    cfg["github"].update(enabled=True, scope="owner", orgs=["acme"])
    cfg["linear"].update(linear)
    return cfg


def section(page, name):
    m = re.search(
        rf'<section class="lane" data-section="{name}"[^>]*>(.*?)</section>', page, re.S
    )
    assert m, f"no section {name}"
    return m.group(1)


def keys(text):
    return re.findall(r'data-key="([^"]+)"', text)


def card(page, key):
    """The work card for `key` on a theme page, up to the next card."""
    assert f'data-epic="{key}"' in page, f"no card {key}"
    return page.split(f'data-epic="{key}"')[1].split('<div class="eg-card ')[0]


def work_keys(page):
    """The work cards on a theme page, in order."""
    return re.findall(r'<div class="eg-card [^"]*" data-epic="([^"]+)"', page)


MS3, MS4, MS5 = (workstreams.ms_id(REPO, n) for n in (3, 4, 5))
P1, P2, P4 = (workstreams.linear_id(p) for p in ("p-1", "p-2", "p-4"))
DOC = workstreams.design_id(REPO, DESIGN["path"])
THEME = workstream_github.theme_key(REPO)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "d.db")
        seed(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def step(self, cfg, linear=None, key="lin_test_not_a_key", gh=None):
        self.gh = gh or FakeGh()
        self.linear = linear or FakeLinear()

        def resolve():
            if key is None:
                raise linear_api.NoKey("unconfigured", "no Linear key is configured")
            return key

        return sync.run_workstreams(
            cfg, self.conn, NOW, runner=self.gh, linear_runner=self.linear,
            resolve_key=resolve, clock=lambda: NOW,
        )  # fmt: skip

    def page(self, cfg, path="/workstreams", query=None):
        body = views.render(path, self.conn, cfg, NOW, None, query or {})
        return lane_tabs.tabify(body, path.lstrip("/"), path, query or {})

    def by_id(self, cfg):
        return {c.id: c for c in workstreams.cards(self.conn, cfg, NOW)}

    def theme_page(self, cfg, theme=THEME):
        return self.page(cfg, query={"theme": [theme]})


class SourcesTests(Case):
    def test_each_source_lands_in_its_lane_with_progress_and_members(self):
        cfg = fleet_cfg(enabled=True)
        run = self.step(cfg)
        self.assertEqual((run["kind"], run["outcome"]), ("workstreams", "ok"))
        lanes: dict = {}
        for c in workstreams.cards(self.conn, cfg, NOW):
            lanes.setdefault(c.lane, []).append(c.id)
        self.assertEqual(
            {lane: sorted(ids) for lane, ids in lanes.items()},
            {
                "in-progress": sorted([MS3, P1]),
                "planned": sorted([MS4, P2]),
                "design": sorted([P4, DOC]),
                "stalled": [MS5],
            },
        )
        cards = self.by_id(cfg)
        # A completed project is not a workstream.
        self.assertNotIn(workstreams.linear_id("p-3"), cards)
        ms3 = cards[MS3]
        self.assertEqual((ms3.done, ms3.total), (3, 5))
        self.assertEqual((ms3.prs, ms3.issues), (1, 1))
        self.assertEqual((ms3.open_prs, ms3.waiting), (1, 1))
        self.assertEqual(ms3.next, "1 PR waiting on you")
        self.assertEqual(
            {m["item_key"]: m["via"] for m in ms3.members},
            {issue_url(10): "milestone", pr_url(20): "closes #10"},
        )
        p1 = cards[P1]
        self.assertEqual((p1.percent, [m["item_key"] for m in p1.members]),
                         (40, [pr_url(20)]))  # fmt: skip
        doc = cards[DOC]
        self.assertEqual((doc.done, doc.total), (0, 1))
        self.assertEqual([m["item_key"] for m in doc.members], [issue_url(13)])
        self.assertEqual(doc.next, "decide the design")
        self.assertEqual(cards[MS4].next,
                         "approve the milestone: add `approved: yes` to its description")  # fmt: skip
        self.assertEqual(cards[P4].next, "plan the project")

    def test_a_linear_key_in_a_title_joins_its_project_in_one_batched_lookup(self):
        cfg = fleet_cfg(enabled=True)
        self.step(cfg)
        bodies = [b for b, _ in self.linear.calls]
        self.assertEqual(len(bodies), 2)  # the projects, then one key lookup
        lookups = [b for b in bodies if "issues(" in b["query"]]
        self.assertEqual(len(lookups), 1)
        self.assertEqual(
            lookups[0]["variables"]["filter"],
            {"or": [{"team": {"key": {"eq": "WID"}}, "number": {"in": [7, 8, 9]}}]},
        )
        cards = self.by_id(cfg)
        self.assertEqual([m["item_key"] for m in cards[P2].members], [issue_url(13)])
        # PR 21's key names an issue in no project, so the PR joins nothing.
        everywhere = {m["item_key"] for c in cards.values() for m in c.members}
        self.assertNotIn(pr_url(21), everywhere)
        self.assertEqual({k for _, k in self.linear.calls}, {"lin_test_not_a_key"})

    def test_linear_off_makes_no_call_and_the_tab_renders(self):
        cfg = fleet_cfg(enabled=False)
        run = self.step(cfg, linear=FakeLinear(fail=AssertionError("called")))
        self.assertEqual(run["outcome"], "ok")
        self.assertEqual(self.linear.calls, [])
        self.assertEqual(json.loads(run["counts"])["linear"], "off")
        self.assertIn(MS3, work_keys(self.theme_page(cfg)))
        self.assertFalse([k for k in keys(self.page(cfg)) if k.startswith("linear:")])

    def test_no_key_makes_no_call_and_says_so(self):
        cfg = fleet_cfg(enabled=True)
        run = self.step(cfg, linear=FakeLinear(fail=AssertionError("called")), key=None)
        self.assertEqual(self.linear.calls, [])
        self.assertEqual(run["outcome"], "ok")
        self.assertEqual(json.loads(run["counts"])["linear"], "no key")
        self.assertIn('data-linear="no key"', self.page(cfg))
        self.assertIn(MS3, work_keys(self.theme_page(cfg)))

    def test_a_failed_linear_read_keeps_the_last_good_projects(self):
        cfg = fleet_cfg(enabled=True)
        self.step(cfg)
        run = self.step(cfg, linear=FakeLinear(fail=linear_api.LinearError("HTTP 502")))
        self.assertEqual(run["outcome"], "ok")
        self.assertEqual(json.loads(run["counts"])["linear"], "failed")
        self.assertIn("502", run["error"])
        cards = self.by_id(cfg)
        self.assertIn(P1, cards)
        self.assertEqual([m["item_key"] for m in cards[P1].members], [pr_url(20)])

    def test_a_refused_key_says_so_and_keeps_the_last_good_projects(self):
        cfg = fleet_cfg(enabled=True)
        self.step(cfg)
        refused = FakeLinear(fail=linear_api.AuthError("Linear refused the key"))
        run = self.step(cfg, linear=refused)
        self.assertEqual(run["outcome"], "ok")
        self.assertEqual(json.loads(run["counts"])["linear"], "auth failed")
        self.assertIn(P1, self.by_id(cfg))
        self.assertIn('data-linear="auth failed"', self.page(cfg))

    def test_a_resolver_that_will_not_load_skips_only_linear(self):
        cfg = fleet_cfg(enabled=True)
        missing = Path(self.tmp.name) / "no-such" / "_secret_resolve.py"
        env = {"LINEAR_API_KEY_REF": "op://TestVault/Item With Spaces/credential"}
        no_file = Path(self.tmp.name) / "no-key-file"
        with mock.patch.object(linear_api, "_SECRET_RESOLVE", missing):
            with self.assertRaises(linear_api.NoKey) as caught:
                linear_api.resolve_key(env, no_file)
            self.assertEqual(caught.exception.category, "missing")
            self.gh, self.linear = FakeGh(), FakeLinear(fail=AssertionError("called"))
            run = sync.run_workstreams(
                cfg, self.conn, NOW, runner=self.gh, linear_runner=self.linear,
                resolve_key=lambda: linear_api.resolve_key(env, no_file),
                clock=lambda: NOW,
            )  # fmt: skip
        self.assertEqual(run["outcome"], "ok")
        self.assertEqual(json.loads(run["counts"])["linear"], "no key (missing)")
        self.assertEqual(self.linear.calls, [])
        self.assertIn(MS3, self.by_id(cfg))

    def test_a_paused_project_is_stalled_whatever_its_activity(self):
        cfg = fleet_cfg(enabled=True)
        paused = [{"id": "p-9", "name": "On hold", "status": "paused", "progress": 0.5}]
        self.step(cfg, linear=FakeLinear(projects=paused))
        c = self.by_id(cfg)[workstreams.linear_id("p-9")]
        self.assertEqual(
            (c.lane, c.next, c.todo),
            ("stalled", "the project is paused: resume or close it", True),
        )

    def test_a_failed_milestone_read_fails_the_step_and_keeps_the_rows(self):
        cfg = fleet_cfg(enabled=False)
        self.step(cfg)
        before = sorted(self.by_id(cfg))

        def broken(argv, timeout):
            return 1, "", "HTTP 502: bad gateway"

        run = self.step(cfg, gh=broken)
        self.assertEqual(run["outcome"], "failed")
        self.assertEqual(sorted(self.by_id(cfg)), before)

    def test_fleet_off_runs_no_step_and_the_tab_says_so(self):
        cfg = fleet_cfg()
        cfg["github"]["scope"] = "me"
        cfg["ingest"]["machines"] = {"box": "sha256:" + "0" * 64}
        rows = sync.run_all(
            "full", cfg, self.conn, NOW,
            jira=sync.NoJiraSource(), github=None, clock=lambda: NOW,
            fleet_runner=FakeGh(), linear_runner=FakeLinear(fail=AssertionError()),
        )  # fmt: skip
        self.assertNotIn("workstreams", [r["kind"] for r in rows])
        self.assertIn(
            'github.scope is not "owner"',
            workstreams.notes(cfg, workstreams.status(self.conn, cfg)),
        )
        # The page says so even with the Tasks switch off.
        page = self.page(cfg, query={"include": ["prs"]})
        self.assertIn('github.scope is not "owner"', page)


class StalledTests(Case):
    def test_no_member_activity_for_the_window_is_stalled(self):
        cfg = fleet_cfg()
        self.step(cfg)
        c = self.by_id(cfg)[MS5]
        self.assertEqual((c.lane, c.next), ("stalled", "no activity for 20d"))
        stalled = card(self.theme_page(cfg), MS5)
        self.assertIn("no activity for 20d", stalled)
        # The lane is a pill beside the status, Stalled in the warning style.
        self.assertIn(
            '<span class="eg-pill eg-lane eg-warn" data-lane="stalled">Stalled</span>',
            stalled,
        )
        self.assertNotIn("eg-warn", card(self.theme_page(cfg), MS4).split("eg-bar")[0])

    def test_the_window_is_configurable(self):
        cfg = fleet_cfg()
        cfg["workstreams"]["stalled_days"] = 30
        self.step(cfg)
        self.assertEqual(self.by_id(cfg)[MS5].lane, "planned")

    def test_a_workstream_with_no_members_uses_its_own_activity(self):
        cfg = fleet_cfg()
        self.step(cfg, gh=FakeGh([(9, "Empty", "approved: yes", 0, 0, 40)]))
        self.assertEqual(self.by_id(cfg)[workstreams.ms_id(REPO, 9)].lane, "stalled")


def design(repo, path, title, refs=()):
    url = f"https://github.com/{repo}/blob/main/{path}"
    return {
        "kind": "design", "key": url, "url": url, "repo": repo, "path": path,
        "title": title, "status": "proposed", "created": "2026-10-01",
        "refs": [{"repo": r, "number": n} for r, n in refs],
    }  # fmt: skip


class LaneRuleTests(Case):
    def test_a_milestone_with_every_issue_closed_is_complete(self):
        cfg = fleet_cfg()
        done = workstreams.ms_id(REPO, 6)
        self.step(cfg, gh=FakeGh(MILESTONES + [(6, "Done", "approved: yes", 0, 5, 30)]))
        c = self.by_id(cfg)[done]
        self.assertEqual(
            (c.lane, c.next, c.todo), ("complete", "close the milestone", True)
        )
        self.assertEqual(workstreams.progress_text(c), "all 5 issues closed")
        page = self.theme_page(cfg)
        # Complete sorts last within its theme, and its next action shows.
        self.assertEqual(work_keys(page)[-1], done)
        self.assertIn('data-lane="complete">Complete</span>', card(page, done))
        self.assertIn("close the milestone", card(page, done))
        doc = agent_view.build(self.conn, cfg, "workstreams", NOW)
        item = next(
            i for lane in doc["lanes"] for i in lane["items"] if i["key"] == done
        )
        self.assertEqual(
            (item["lane"], item["workstream_lane"], item["action"]),
            (THEME, "complete", {"review": "close the milestone"}),
        )

    def test_a_closed_milestone_with_an_open_pr_is_still_in_progress(self):
        cfg = fleet_cfg()
        github_fleet.write(
            self.conn,
            ROWS + [awaiting(30, "fix: follow-up", closes=[(99, 6)], role="others")],
            NOW,
        )
        self.step(cfg, gh=FakeGh(MILESTONES + [(6, "Done", "approved: yes", 0, 5, 30)]))
        c = self.by_id(cfg)[workstreams.ms_id(REPO, 6)]
        self.assertEqual((c.lane, c.open_prs), ("in-progress", 1))
        self.assertEqual(c.next, "1 open PR, none waiting on you")

    def test_an_unapproved_milestone_with_open_issues_is_planned_or_stalled(self):
        cfg = fleet_cfg()
        idle, fresh, empty = (workstreams.ms_id(REPO, n) for n in (7, 8, 9))
        self.step(cfg, gh=FakeGh(MILESTONES + [
            (7, "Old backlog", "Not agreed.", 3, 2, 40),
            (8, "New backlog", "", 2, 0, 2),
            (9, "Idea", "", 0, 0, 1),
        ]))  # fmt: skip
        cards = self.by_id(cfg)
        approve = "approve the milestone: add `approved: yes` to its description"
        self.assertEqual((cards[idle].lane, cards[idle].next, cards[idle].todo),
                         ("stalled", approve + ", or close it", True))  # fmt: skip
        self.assertEqual((cards[fresh].lane, cards[fresh].next), ("planned", approve))
        self.assertIn("not approved", workstreams.meta_parts(cards[fresh], NOW))
        self.assertIn("not approved", card(self.theme_page(cfg), fresh))
        self.assertEqual(cards[empty].lane, "design")


class FoldTests(Case):
    def fold(self, *docs, milestones=MILESTONES, rows=ROWS):
        github_fleet.write(self.conn, rows + list(docs), NOW)
        cfg = fleet_cfg()
        self.step(cfg, gh=FakeGh(milestones))
        return cfg

    def designs_of(self, cfg, ws):
        return [d["id"] for d in self.by_id(cfg)[ws].ws.get("designs") or []]

    def test_a_doc_titled_as_a_milestone_folds_into_it(self):
        cfg = self.fold(
            design(REPO, "dev_docs/designs/2026-09-01-export.md", "Export!")
        )
        cards = self.by_id(cfg)
        folded = workstreams.design_id(REPO, "dev_docs/designs/2026-09-01-export.md")
        self.assertNotIn(folded, cards)
        self.assertEqual([d["name"] for d in cards[MS3].ws["designs"]],
                         ["2026-09-01-export.md"])  # fmt: skip
        ms3 = card(self.theme_page(cfg), MS3)
        self.assertIn(">design: 2026-09-01-export.md</a>", ms3)
        doc = agent_view.build(self.conn, cfg, "workstreams", NOW)
        ms3 = next(i for lane in doc["lanes"] for i in lane["items"] if i["key"] == MS3)
        self.assertEqual(ms3["designs"][0]["name"], "2026-09-01-export.md")
        self.assertNotIn(
            folded, [i["key"] for lane in doc["lanes"] for i in lane["items"]]
        )

    def test_a_doc_whose_refs_are_a_milestones_issues_folds_into_it(self):
        cfg = self.fold(
            design(REPO, "dev_docs/designs/bulk.md", "Importing in bulk", [(REPO, 11)])
        )
        cards = self.by_id(cfg)
        self.assertNotIn(workstreams.design_id(REPO, "dev_docs/designs/bulk.md"), cards)
        self.assertEqual([d["name"] for d in cards[MS4].ws["designs"]], ["bulk.md"])
        # The doc that names a milestoneless issue stays a design.
        self.assertEqual(cards[DOC].lane, "design")

    def test_a_filename_in_two_repos_is_listed_once(self):
        path = "dev_docs/designs/2026-09-02-export.md"
        cfg = self.fold(
            design("acme/tools", path, "Export"), design(REPO, path, "Export")
        )
        cards = self.by_id(cfg)
        self.assertFalse([c for c in cards if c.endswith(path)])
        self.assertEqual([d["id"] for d in cards[MS3].ws["designs"]],
                         [workstreams.design_id(REPO, path)])  # fmt: skip

    def test_an_unmatched_doc_in_two_repos_stays_in_design_once(self):
        path = "dev_docs/designs/2026-09-03-later.md"
        cfg = self.fold(
            design("acme/tools", path, "Later"), design(REPO, path, "Later")
        )
        model = workstream_model.build(self.conn, cfg, NOW)
        works = [w["key"] for t in model["themes"] for w in t["works"]]
        tools = workstreams.design_id("acme/tools", path)
        self.assertEqual([k for k in works if k.endswith(path)], [tools])
        # A design doc with no milestone and no member has no graph: an
        # empty bar, "no tasks yet", and its title links to the doc.
        doc = card(
            self.theme_page(cfg, workstream_github.theme_key("acme/tools")), tools
        )
        self.assertIn('<div class="eg-bar eg-empty"></div>', doc)
        self.assertIn("no tasks yet", doc)
        self.assertIn(
            f'<a href="https://github.com/acme/tools/blob/main/{path}" target="_blank"'
            ' rel="noopener" class="eg-title">Later</a>',
            doc,
        )

    def test_the_milestone_with_the_most_refs_wins(self):
        path = "dev_docs/designs/split.md"
        cfg = self.fold(
            design(REPO, path, "Split", [(REPO, 10), (REPO, 11), (REPO, 15)]),
            rows=ROWS + [issue(15, milestone=4)],
        )
        self.assertEqual(self.designs_of(cfg, MS4), [workstreams.design_id(REPO, path)])
        self.assertEqual(self.designs_of(cfg, MS3), [])

    def test_a_tie_goes_to_the_docs_own_repo_then_the_lowest_id(self):
        shared = MILESTONES + [
            (1, "Shared", "approved: yes", 1, 0, 1, "acme/tools"),
            (7, "Shared", "approved: yes", 1, 0, 1),
        ]
        tools, widgets = workstreams.ms_id("acme/tools", 1), workstreams.ms_id(REPO, 7)
        own = design(REPO, "dev_docs/designs/own.md", "Shared")
        other = design("acme/other", "dev_docs/designs/other.md", "Shared")
        cfg = self.fold(own, other, milestones=shared)
        self.assertEqual(self.designs_of(cfg, widgets),
                         [workstreams.design_id(REPO, "dev_docs/designs/own.md")])  # fmt: skip
        self.assertEqual(self.designs_of(cfg, tools),
                         [workstreams.design_id("acme/other", "dev_docs/designs/other.md")])  # fmt: skip

    def test_the_first_copy_is_kept_when_the_milestones_repo_has_none(self):
        path = "dev_docs/designs/2026-09-04-shared.md"
        cfg = self.fold(
            design("acme/zzz", path, "Export"), design("acme/other", path, "Export")
        )
        self.assertEqual(self.designs_of(cfg, MS3),
                         [workstreams.design_id("acme/other", path)])  # fmt: skip

    def test_titles_normalize_across_scripts_and_an_empty_one_never_folds(self):
        self.assertEqual(workstreams.normalize_title("Café_Ünï — v2!"), "café ünï v2")
        cfg = self.fold(
            design(REPO, "dev_docs/designs/cafe.md", "CAFÉ"),
            design(REPO, "dev_docs/designs/marks.md", "???"),
            milestones=MILESTONES + [
                (6, "café", "approved: yes", 1, 0, 1),
                (7, "!!!", "approved: yes", 1, 0, 1),
            ],
        )  # fmt: skip
        self.assertEqual(self.designs_of(cfg, workstreams.ms_id(REPO, 6)),
                         [workstreams.design_id(REPO, "dev_docs/designs/cafe.md")])  # fmt: skip
        self.assertEqual(self.designs_of(cfg, workstreams.ms_id(REPO, 7)), [])
        marks = workstreams.design_id(REPO, "dev_docs/designs/marks.md")
        self.assertEqual(self.by_id(cfg)[marks].lane, "design")


class FilterTests(Case):
    def test_ws_filters_pull_requests_and_issues_to_the_members(self):
        cfg = fleet_cfg()
        self.step(cfg)
        q = {"ws": [MS3]}
        prs = self.page(cfg, "/prs", q)
        self.assertIn(pr_url(20), keys(prs))
        self.assertNotIn(pr_url(21), keys(prs))
        self.assertNotIn(pr_url(22), keys(prs))
        self.assertIn('data-ws="ms:acme/widgets#3"', prs)
        issues = self.page(cfg, "/issues", q)
        self.assertEqual(sorted(k for k in keys(issues) if "/issues/" in k),
                         [issue_url(10)])  # fmt: skip
        # A lane tab keeps the filter.
        self.assertIn("ws=ms%3Aacme%2Fwidgets%233", issues)
        # Unfiltered, the others are back.
        self.assertIn(pr_url(21), keys(self.page(cfg, "/prs")))

    def test_an_unknown_ws_filters_to_nothing_and_says_so(self):
        cfg = fleet_cfg()
        self.step(cfg)
        prs = self.page(cfg, "/prs", {"ws": ["ms:nope#1"]})
        self.assertIn("No workstream ms:nope#1", prs)
        self.assertEqual([k for k in keys(prs) if k.startswith("https://")], [])

    def test_cards_link_to_the_filtered_pages(self):
        cfg = fleet_cfg()
        self.step(cfg)
        ms3 = card(self.theme_page(cfg), MS3)
        self.assertIn('href="/prs?ws=ms%3Aacme%2Fwidgets%233">Pull requests (1)', ms3)
        self.assertIn('href="/issues?ws=ms%3Aacme%2Fwidgets%233">Issues (1)', ms3)
        # The shared card's pin and snooze, and the page's own ignore, all
        # acting on the workstream's own overlay item.
        self.assertIn('data-source="workstream" data-key="ms:acme/widgets#3"', ms3)
        for act in ('data-ov="pin"', 'data-ov="snooze"', 'data-ov="ignore"'):
            self.assertIn(act, ms3)
        self.assertIn("last activity 24h", ms3)


class AgentViewTests(Case):
    def test_view_workstreams_json_matches_the_page(self):
        cfg = fleet_cfg(enabled=True)
        self.step(cfg)
        self.assertIn("workstreams", agent_view.available(cfg))
        doc = agent_view.build(self.conn, cfg, "workstreams", NOW)
        page = self.page(cfg)
        # A lane per theme, in the overview's order, each listing the works
        # its theme page shows.
        self.assertEqual(
            [lane["id"] for lane in doc["lanes"]],
            re.findall(r'eg-ini-card[^"]*" data-initiative="([^"]+)"', page),
        )
        for lane in doc["lanes"]:
            self.assertEqual(
                [i["key"] for i in lane["items"]],
                work_keys(self.theme_page(cfg, lane["id"])),
            )
        ms3 = next(i for lane in doc["lanes"] for i in lane["items"] if i["key"] == MS3)
        self.assertEqual(ms3["progress"], {"done": 3, "total": 5, "percent": None})
        self.assertEqual(
            sorted((m["key"], m["via"]) for m in ms3["members"]),
            [(issue_url(10), "milestone"), (pr_url(20), "closes #10")],
        )
        self.assertEqual(ms3["filters"]["prs"], "/prs?ws=ms%3Aacme%2Fwidgets%233")
        self.assertEqual(ms3["action"], {"review": "1 PR waiting on you"})
        # A status line is evidence, never an action.
        ms5 = next(i for lane in doc["lanes"] for i in lane["items"] if i["key"] == MS5)
        self.assertIsNone(ms5["action"])
        self.assertEqual(ms5["evidence"], "no activity for 20d")
        self.assertNotIn("→", card(self.theme_page(cfg), MS5).split("eg-next")[1])
        self.assertEqual(doc["notes"]["linear"], "ok")

    def test_the_nav_names_workstreams_after_issues(self):
        cfg = fleet_cfg()
        nav = views.nav("/workstreams", cfg)
        names = re.findall(r'<a href="(/[a-z-]+)"', nav)
        self.assertEqual(names[names.index("/issues") + 1], "/workstreams")
        self.assertNotIn("/workstreams", views.nav("/board", config.DEFAULTS))


# Milestone 7: issue 30 blocks 31 blocks 32, all open; 32 is also blocked by
# 33 in milestone 8, and by an issue in a repo the mirror does not hold. The
# milestone counts 4 open issues, so one is not in the mirror.
OUTSIDE = "https://github.com/other/repo/issues/5"
CHAIN_ROWS = ROWS + [
    issue(30, "prio:1", "est:3", milestone=7),
    issue(31, "status:3_started", milestone=7, blocked_by=[issue_url(30)]),
    issue(
        32, "blocked", milestone=7, blocked_by=[issue_url(31), issue_url(33), OUTSIDE]
    ),
    issue(33, milestone=8, title="the other milestone's issue"),
]
CHAIN_MILESTONES = MILESTONES + [
    (7, "Chain", "approved: yes", 4, 2, 1),
    (8, "Other", "approved: yes", 1, 0, 1),
]
MS7, MS8 = (workstreams.ms_id(REPO, n) for n in (7, 8))


class GithubAdapterTests(Case):
    """workstream_github.build: repos as themes, workstreams as works, open
    issue members as the graph's nodes."""

    def setUp(self):
        super().setUp()
        github_fleet.write(self.conn, CHAIN_ROWS, NOW)
        self.cfg = fleet_cfg(enabled=True)
        self.step(self.cfg, gh=FakeGh(CHAIN_MILESTONES))
        self.model = workstream_github.build(self.conn, self.cfg, NOW)

    def work(self, key):
        found = workstream_github.find_work(self.model, key)
        assert found, key
        return found[1]

    def test_a_theme_per_repo_holding_its_milestones_and_design_docs(self):
        [theme] = self.model["themes"]
        self.assertEqual(
            {k: theme[k] for k in ("key", "ref", "url", "tracker", "section",
                                   "theme_label", "work_label")},
            {"key": "repo:acme/widgets", "ref": REPO,
             "url": f"https://github.com/{REPO}", "tracker": "github",
             "section": "GitHub", "theme_label": "repo",
             "work_label": "workstream"},
        )  # fmt: skip
        self.assertEqual(self.model["sections"], ["GitHub"])
        self.assertEqual(self.model["theme_label"], "repo")
        kinds = {w["key"]: w["kind_label"] for w in theme["works"]}
        self.assertEqual(kinds[MS7], "milestone")
        # The design doc that folds into no milestone is a work of its own;
        # Linear projects are not this adapter's.
        self.assertEqual(kinds[DOC], "design doc")
        self.assertFalse([k for k in kinds if k.startswith("linear:")])

    def test_a_three_issue_chain_is_three_levels(self):
        ms7 = self.work(MS7)
        graph = ms7["graph"]
        a, b, c = issue_url(30), issue_url(31), issue_url(32)
        nodes = {n["key"]: n for n in graph["nodes"]}
        self.assertEqual(len(graph["rows"]), 3)
        self.assertEqual([nodes[k]["row"] for k in (a, b, c)], [0, 1, 2])
        self.assertEqual([nodes[k]["internal_depth"] for k in (a, b, c)], [0, 1, 2])
        # chain_depth counts the chain's levels, as a Jira epic's does.
        self.assertEqual(ms7["chain_depth"], 3)
        self.assertEqual(
            (nodes[a]["state"], nodes[b]["state"], nodes[c]["state"]),
            ("ready", "blocked", "blocked"),
        )
        self.assertEqual(
            (
                nodes[a]["ref"],
                nodes[a]["url"],
                nodes[a]["points"],
                nodes[a]["priority"],
            ),
            (f"{REPO}#30", a, 3, "High"),
        )
        self.assertEqual(nodes[b]["status_category"], "indeterminate")

    def test_blockers_outside_the_work_are_stubs_named_by_ref(self):
        nodes = {n["key"]: n for n in self.work(MS7)["graph"]["nodes"]}
        self.assertTrue(nodes[issue_url(33)]["stub"])
        self.assertEqual(nodes[issue_url(33)]["summary"], "the other milestone's issue")
        self.assertEqual(nodes[issue_url(33)]["ref"], f"{REPO}#33")
        self.assertTrue(nodes[OUTSIDE]["stub"])
        self.assertEqual((nodes[OUTSIDE]["ref"], nodes[OUTSIDE]["url"]),
                         ("other/repo#5", OUTSIDE))  # fmt: skip

    def test_counts_come_from_the_row_and_say_what_the_graph_could_not_place(self):
        ms7 = self.work(MS7)
        self.assertEqual(
            {k: ms7[k] for k in ("total", "done", "doing", "to_do", "open", "unplaced",
                                 "ready", "in_progress", "blocked")},
            {"total": 6, "done": 2, "doing": 1, "to_do": 3, "open": 3, "unplaced": 1,
             "ready": 1, "in_progress": 0, "blocked": 2},
        )  # fmt: skip
        self.assertEqual(ms7["graph"]["counts"]["done"], 0)

    def test_waits_on_names_the_other_work_and_its_blockers_by_ref(self):
        self.assertEqual(
            self.work(MS7)["waits_on"],
            [{"epic": MS8, "items": [issue_url(33)], "epic_ref": "Other",
              "item_refs": [f"{REPO}#33"]}],
        )  # fmt: skip
        self.assertEqual(self.work(MS8)["waits_on"], [])

    def test_lane_and_next_are_the_workstream_cards(self):
        ms5 = self.work(MS5)
        self.assertEqual((ms5["lane"], ms5["next"], ms5["todo"]),
                         ("stalled", "no activity for 20d", False))  # fmt: skip
        ms4 = self.work(MS4)
        self.assertEqual(ms4["lane"], "planned")
        self.assertTrue(ms4["todo"])
        self.assertIn("approve the milestone", ms4["next"])

    def test_ignores_hold_under_the_tracker_and_the_lane_cards_item(self):
        overlay.apply(self.conn, "ignore", {"source": [workstreams.KIND], "key": [MS4]})
        overlay.apply(
            self.conn, "ignore", {"source": ["github"], "key": [issue_url(30)]}
        )
        self.model = workstream_github.build(self.conn, self.cfg, NOW)
        self.assertTrue(self.work(MS4)["ignored"])
        nodes = {n["key"]: n for n in self.work(MS7)["graph"]["nodes"]}
        self.assertTrue(nodes[issue_url(30)]["ignored"])

    def test_empty_until_the_step_has_run(self):
        conn = db.connect(Path(self.tmp.name) / "fresh.db")
        self.addCleanup(conn.close)
        model = workstream_github.build(conn, self.cfg, NOW)
        self.assertEqual((model["themes"], model["sections"]), ([], []))

    def test_view_workstreams_theme_and_work_levels(self):
        doc = agent_view.build(self.conn, self.cfg, "workstreams", NOW, work=MS7)
        [lane] = doc["lanes"]
        self.assertEqual((lane["id"], lane["work"]["chain_depth"]), (MS7, 3))
        self.assertNotIn("graph", lane["work"])
        self.assertEqual(len(lane["levels"]), 3)
        self.assertEqual(lane["levels"][2], [issue_url(32)])
        a = next(i for i in lane["items"] if i["key"] == issue_url(30))
        self.assertEqual(
            (a["source"], a["kind"], a["ref"], a["url"], a["state"], a["level"]),
            ("github", "issue", f"{REPO}#30", issue_url(30), "ready", 0),
        )
        self.assertEqual(doc["notes"]["theme"]["key"], "repo:acme/widgets")
        self.assertEqual(doc["notes"]["work"]["key"], MS7)
        doc = agent_view.build(
            self.conn, self.cfg, "workstreams", NOW, theme="repo:acme/widgets"
        )
        self.assertIn(MS7, [lane["id"] for lane in doc["lanes"]])
        self.assertNotIn("work", doc["notes"])
        for bad in ({"work": "ms:acme/widgets#99"}, {"theme": "repo:nope/nope"},
                    {"theme": "repo:nope/nope", "work": MS7}):  # fmt: skip
            with self.assertRaises(agent_view.ViewError):
                agent_view.build(self.conn, self.cfg, "workstreams", NOW, **bad)

    def test_view_workstreams_default_lists_each_theme_with_its_works(self):
        doc = agent_view.build(self.conn, self.cfg, "workstreams", NOW)
        self.assertEqual(
            [lane["id"] for lane in doc["lanes"]],
            ["repo:acme/widgets", workstream_linear.THEME_KEY],
        )
        by_key = {i["key"]: i for lane in doc["lanes"] for i in lane["items"]}
        self.assertEqual(by_key[MS5]["workstream_lane"], "stalled")
        # Linear projects are works of the Linear theme.
        self.assertEqual(by_key[P1]["lane"], workstream_linear.THEME_KEY)
        # An ignored work leaves the list, as it leaves the page.
        overlay.apply(self.conn, "ignore", {"source": [workstreams.KIND], "key": [MS4]})
        doc = agent_view.build(self.conn, self.cfg, "workstreams", NOW)
        self.assertNotIn(
            MS4, [i["key"] for lane in doc["lanes"] for i in lane["items"]]
        )
        theme = doc["notes"]["themes"][0]
        self.assertEqual(theme["key"], "repo:acme/widgets")
        ms7 = next(w for w in theme["works"] if w["key"] == MS7)
        self.assertNotIn("graph", ms7)
        # Issue 31 is started, so the milestone is in progress.
        self.assertEqual((ms7["lane"], ms7["unplaced"]), ("in-progress", 1))

    def test_themes_come_in_the_pages_order(self):
        def theme(key, section, n):
            return {"key": key, "section": section, "works": [{"open": n}]}

        model = {
            "sections": ["GitHub", "Linear"],
            "themes": [
                theme("linear:none", "Linear", 9),
                theme("repo:a/one", "GitHub", 1),
                theme("loose", None, 5),
                theme("repo:a/two", "GitHub", 3),
            ],
        }
        self.assertEqual(
            [t["key"] for t in themes.in_page_order(model)],
            ["repo:a/two", "repo:a/one", "linear:none", "loose"],
        )


class PullRequestNodeTests(Case):
    """Pull requests on the graph (workstream_prs.py): a PR closing a node
    issue marks that node; one closing no node issue is a node of its own."""

    def setUp(self):
        super().setUp()
        rows = CHAIN_ROWS + [
            awaiting(60, "feat: the first link", closes=[(30, 7)]),
            # Issue 99 is in milestone 7 but outside the mirror.
            awaiting(61, "fix: a lost issue", closes=[(99, 7)]),
        ]
        github_fleet.write(self.conn, rows, NOW)
        self.cfg = fleet_cfg()
        self.step(self.cfg, gh=FakeGh(CHAIN_MILESTONES))
        model = workstream_github.build(self.conn, self.cfg, NOW)
        found = workstream_github.find_work(model, MS7)
        assert found
        self.ms7 = found[1]
        self.nodes = {n["key"]: n for n in self.ms7["graph"]["nodes"]}

    def test_a_pr_closing_a_node_issue_marks_it_and_adds_no_node(self):
        self.assertNotIn(pr_url(60), self.nodes)
        first = self.nodes[issue_url(30)]
        self.assertEqual(
            first["prs"],
            [{"url": pr_url(60), "ref": f"{REPO}#60", "title": "feat: the first link",
              "readiness": "open", "updated": ts(1)}],
        )  # fmt: skip
        # Ready until a PR closed it; now in progress, and tinted so.
        self.assertEqual((first["status_category"], first["state"]),
                         ("indeterminate", "in_progress"))  # fmt: skip
        self.assertIsNone(self.nodes[issue_url(32)]["prs"])

    def test_a_pr_closing_no_member_issue_is_a_node(self):
        lost = self.nodes[pr_url(61)]
        self.assertEqual(
            (lost["ref"], lost["url"], lost["summary"], lost["issue_type"],
             lost["status"], lost["state"], lost["stub"]),
            (f"{REPO}#61", pr_url(61), "fix: a lost issue", "pull request",
             "open", "in_progress", False),
        )  # fmt: skip
        # It stands in for no placed issue, so the issue it closes is still
        # counted as unplaced.
        self.assertEqual(self.ms7["unplaced"], 1)

    def test_the_hover_card_names_the_pr_and_its_readiness(self):
        page = self.page(self.cfg, query={"theme": [THEME], "work": [MS7]})
        nodes = re.findall(r'<g class="eg-node[^"]*" data-key="([^"]+)"', page)
        self.assertNotIn(pr_url(60), nodes)
        self.assertIn(pr_url(61), nodes)
        hc = page.split(f'data-for="{issue_url(30)}"')[1].split("</div></div>")[0]
        self.assertIn(
            f'Pull request <a href="{pr_url(60)}" target="_blank" rel="noopener">'
            f"{REPO}#60</a> · open",
            hc,
        )
        started = re.search(
            rf'<g class="([^"]*)" data-key="{re.escape(issue_url(30))}"', page
        )
        assert started
        self.assertIn("eg-started", started.group(1))

    def test_view_workstreams_names_a_pr_node_and_the_prs_marking_a_node(self):
        doc = agent_view.build(self.conn, self.cfg, "workstreams", NOW, work=MS7)
        by_key = {i["key"]: i for i in doc["lanes"][0]["items"]}
        self.assertEqual((by_key[pr_url(61)]["source"], by_key[pr_url(61)]["kind"]),
                         ("github", "pr"))  # fmt: skip
        self.assertEqual(
            [p["ref"] for p in by_key[issue_url(30)]["prs"]], [f"{REPO}#60"]
        )

    def test_mark_is_tracker_neutral(self):
        pr = {"url": "u2", "ref": "o/r#2", "title": "t", "readiness": "draft",
              "updated": None}  # fmt: skip
        tasks = [
            {"key": "WID-1", "status_category": "new"},
            {"key": "WID-2", "status_category": "done"},
            {"key": "WID-3", "status_category": "new"},
        ]
        marked = workstream_prs.mark(tasks, {"WID-1": [pr, pr], "WID-2": [pr]})
        self.assertEqual(marked, {"WID-1", "WID-2"})
        self.assertEqual(
            [(t["status_category"], t.get("prs")) for t in tasks],
            [("indeterminate", [pr]), ("done", [pr]), ("new", None)],
        )


def linear(key, project="p-1", state_type="unstarted", state="Todo", **kw):
    """A linear_api issue dict, as linear_issues.write takes it."""
    out = {
        "key": key, "title": f"title {key}",
        "url": f"https://linear.app/acme/issue/{key.lower()}", "state": state,
        "state_type": state_type, "priority": 0, "priority_label": "No priority",
        "due": None, "estimate": None, "created": ts(10), "updated": ts(1),
        "started": None, "team": "WID", "labels": [], "cycle": None,
        "cycle_end": None, "cycle_active": False, "project": None,
        "project_id": project, "assignee": None, "assignee_email": None,
        "assignee_is_me": False, "blocked_by": [], "blocks": [],
        "truncated": False,
    }  # fmt: skip
    out.update(kw)
    return out


# Project p-1: WID-1 blocks WID-2 blocks WID-3. Project p-2: WID-6 waits on
# WID-3 and on WID-40, which the mirror does not hold. PR 62 names WID-2;
# PR 20 names WID-7, in p-1 but not in the mirror.
LINEAR_CHAIN = [
    linear("WID-1", estimate=3, priority_label="Urgent", state_type="started",
           state="In Progress", assignee="Ana"),
    linear("WID-2", blocked_by=["WID-1"]),
    linear("WID-3", blocked_by=["WID-2"]),
    linear("WID-6", project="p-2", state_type="backlog", state="Backlog",
           blocked_by=["WID-3", "WID-40"]),
]  # fmt: skip
LINEAR_KEYS = {**ISSUES, "WID-2": "p-1", "WID-6": "p-2"}


class LinearAdapterTests(Case):
    """workstream_linear.build: each open project a work, its mirrored
    issues the graph's nodes, and a PR naming a node's key marking it."""

    def setUp(self):
        super().setUp()
        github_fleet.write(
            self.conn, ROWS + [awaiting(62, "feat: the middle link [WID-2]")], NOW
        )
        linear_issues.write(self.conn, LINEAR_CHAIN, NOW)
        self.cfg = fleet_cfg(enabled=True)
        self.step(self.cfg, linear=FakeLinear(issues=LINEAR_KEYS))
        self.model = workstream_linear.build(self.conn, self.cfg, NOW)

    def work(self, key):
        found = workstream_github.find_work(self.model, key)
        assert found, key
        return found[1]

    def nodes(self, key):
        return {n["key"]: n for n in self.work(key)["graph"]["nodes"]}

    def test_a_three_issue_chain_is_three_rows_and_a_pr_marks_the_middle(self):
        p1 = self.work(P1)
        nodes = self.nodes(P1)
        self.assertEqual(len(p1["graph"]["rows"]), 3)
        self.assertEqual([nodes[k]["row"] for k in ("WID-1", "WID-2", "WID-3")],
                         [0, 1, 2])  # fmt: skip
        self.assertEqual(p1["chain_depth"], 3)
        middle = nodes["WID-2"]
        self.assertEqual(
            [(p["ref"], p["url"]) for p in middle["prs"]],
            [(f"{REPO}#62", pr_url(62))],
        )
        self.assertEqual(middle["status_category"], "indeterminate")
        self.assertNotIn(pr_url(62), nodes)
        self.assertIsNone(nodes["WID-1"]["prs"])
        self.assertIsNone(nodes["WID-3"]["prs"])

    def test_the_graph_page_draws_three_rows_and_the_hover_card_names_the_pr(self):
        page = self.page(
            self.cfg, query={"theme": [workstream_linear.THEME_KEY], "work": [P1]}
        )
        self.assertEqual(page.count('<section class="eg-graph"'), 1)
        self.assertEqual(
            len(re.findall(r'<text class="eg-row" x="8" y="\d+">', page)), 3
        )
        hc = page.split('data-for="WID-2"')[1].split("</div></div>")[0]
        self.assertIn(f'<a href="{pr_url(62)}" target="_blank" rel="noopener">', hc)
        self.assertIn("The graph shows open issues from the mirror", page)

    def test_a_node_is_the_linear_issue_its_width_the_estimate(self):
        nodes = self.nodes(P1)
        first = nodes["WID-1"]
        self.assertEqual(
            (first["ref"], first["url"], first["points"], first["priority"],
             first["status"], first["assignee"], first["state"]),
            ("WID-1", "https://linear.app/acme/issue/wid-1", 3, "Highest",
             "In Progress", "Ana", "in_progress"),
        )  # fmt: skip
        self.assertIsNone(nodes["WID-3"]["points"])
        self.assertEqual(nodes["WID-3"]["state"], "blocked")

    def test_a_pr_naming_no_node_is_a_node_of_its_own(self):
        lost = self.nodes(P1)[pr_url(20)]
        self.assertEqual(
            (lost["ref"], lost["issue_type"], lost["state"], lost["stub"]),
            (f"{REPO}#20", "pull request", "in_progress", False),
        )

    def test_the_bar_comes_from_progress_and_the_counts_from_the_nodes(self):
        p1 = self.work(P1)
        self.assertEqual(
            {k: p1[k] for k in ("total", "done", "doing", "to_do", "open",
                                "unplaced", "ready", "in_progress", "blocked")},
            # 3 open issues at 40% done is a bar of 5, 2 of it done; the open
            # count adds PR 20's node.
            {"total": 5, "done": 2, "doing": 2, "to_do": 1, "open": 4,
             "unplaced": 0, "ready": 0, "in_progress": 2, "blocked": 2},
        )  # fmt: skip
        self.assertEqual((p1["progress"], p1["note"]),
                         ("40% done", workstream_linear.NOTE))  # fmt: skip
        # p-2 is 0% done: its bar is its one open issue.
        p2 = self.work(P2)
        self.assertEqual((p2["total"], p2["done"]), (1, 0))

    def test_blockers_elsewhere_are_stubs_and_another_project_is_waited_on(self):
        nodes = self.nodes(P2)
        self.assertTrue(nodes["WID-3"]["stub"])
        self.assertEqual(nodes["WID-3"]["summary"], "title WID-3")
        self.assertTrue(nodes["WID-40"]["stub"])
        self.assertEqual((nodes["WID-40"]["ref"], nodes["WID-40"]["url"]),
                         ("WID-40", None))  # fmt: skip
        self.assertEqual(
            self.work(P2)["waits_on"],
            [{"epic": P1, "items": ["WID-3"], "epic_ref": "Widget export API",
              "item_refs": ["WID-3"]}],
        )  # fmt: skip
        self.assertEqual(self.work(P1)["waits_on"], [])

    def test_ignores_hold_under_the_lane_cards_item_and_the_ticket(self):
        overlay.apply(self.conn, "ignore", {"source": [workstreams.KIND], "key": [P2]})
        overlay.apply(self.conn, "ignore", {"source": ["linear"], "key": ["WID-3"]})
        self.model = workstream_linear.build(self.conn, self.cfg, NOW)
        self.assertTrue(self.work(P2)["ignored"])
        self.assertTrue(self.nodes(P1)["WID-3"]["ignored"])

    def test_view_workstreams_json_holds_the_linear_graph(self):
        doc = agent_view.build(self.conn, self.cfg, "workstreams", NOW, work=P1)
        [lane] = doc["lanes"]
        self.assertEqual((lane["id"], lane["work"]["chain_depth"]), (P1, 3))
        self.assertEqual(lane["work"]["note"], workstream_linear.NOTE)
        self.assertEqual(len(lane["levels"]), 3)
        middle = next(i for i in lane["items"] if i["key"] == "WID-2")
        self.assertEqual((middle["source"], middle["ref"]), ("linear", "WID-2"))
        self.assertEqual([p["ref"] for p in middle["prs"]], [f"{REPO}#62"])


def initiative(iid, name, status="Active"):
    """A Linear initiative node, as the projects query returns it."""
    url = f"https://linear.app/acme/initiative/{iid}"
    return {"id": iid, "name": name, "url": url, "status": status}


ALPHA = initiative("i-a", "Alpha")
BETA = initiative("i-b", "beta")
DONE = initiative("i-d", "Done work", "Completed")
ZETA = initiative("i-z", "Zeta", "Planned")
# p-1 and p-2 share Alpha; p-4 is in Alpha and beta, so it goes under Alpha
# (first by name) and says "also in 1 other"; p-5 is only in a Completed
# initiative; p-6 is in a Completed one and Zeta, so it goes under Zeta;
# p-7 is in none.
INITIATIVE_PROJECTS = [
    {**PROJECTS[0], "initiatives": [ALPHA]},
    {**PROJECTS[1], "initiatives": [ALPHA]},
    {**PROJECTS[3], "initiatives": [BETA, ALPHA]},
    {"id": "p-5", "name": "Legacy", "status": "started", "progress": 0.5,
     "initiatives": [DONE]},
    {"id": "p-6", "name": "Revival", "status": "planned", "progress": 0.0,
     "initiatives": [DONE, ZETA]},
    {"id": "p-7", "name": "Loose", "status": "planned", "progress": 0.0},
]  # fmt: skip
P5, P6, P7 = (workstreams.linear_id(p) for p in ("p-5", "p-6", "p-7"))


class LinearInitiativeTests(Case):
    """Linear projects grouped by Linear initiative (workstream_linear.py,
    design "Data gaps" item 3)."""

    def setUp(self):
        super().setUp()
        self.cfg = fleet_cfg(enabled=True)
        self.step(self.cfg, linear=FakeLinear(projects=INITIATIVE_PROJECTS))
        self.model = workstream_linear.build(self.conn, self.cfg, NOW)
        self.themes = {t["key"]: t for t in self.model["themes"]}

    def works(self, theme):
        return sorted(w["key"] for w in self.themes[theme]["works"])

    def test_the_projects_query_asks_for_initiatives_and_sorts_them_by_name(self):
        [body, _] = self.linear.calls[0]
        self.assertIn("initiatives(first: 10) { nodes { id name url status } }",
                      body["query"])  # fmt: skip
        got = linear_api.projects("k", FakeLinear(projects=INITIATIVE_PROJECTS))
        p4 = next(p for p in got if p["id"] == "p-4")
        self.assertEqual([i["name"] for i in p4["initiatives"]], ["Alpha", "beta"])
        self.assertEqual(next(p for p in got if p["id"] == "p-7")["initiatives"], [])

    def test_two_projects_in_one_initiative_share_one_theme(self):
        alpha = self.themes[workstream_linear.initiative_key("i-a")]
        self.assertEqual(self.works(alpha["key"]), sorted([P1, P2, P4]))
        self.assertEqual(
            (alpha["summary"], alpha["url"], alpha["status"], alpha["section"]),
            ("Alpha", ALPHA["url"], "Active", "Linear"),
        )
        self.assertFalse(alpha["complete"])
        self.assertEqual(self.works(workstream_linear.THEME_KEY), [P7])

    def test_a_project_in_two_initiatives_is_drawn_once_saying_also_in_one(self):
        every = [w["key"] for t in self.model["themes"] for w in t["works"]]
        self.assertEqual(every.count(P4), 1)
        self.assertNotIn(workstream_linear.initiative_key("i-b"), self.themes)
        p4 = workstream_github.find_work(self.model, P4)[1]
        self.assertEqual(p4["also_in"], "also in 1 other initiative: beta")
        self.assertNotIn("also_in", workstream_github.find_work(self.model, P1)[1])
        page = self.theme_page(self.cfg, workstream_linear.initiative_key("i-a"))
        self.assertIn("also in 1 other initiative: beta", card(page, P4))
        self.assertNotIn("also in", card(page, P1))

    def test_a_completed_initiative_shows_but_sorts_last(self):
        done = workstream_linear.initiative_key("i-d")
        zeta = workstream_linear.initiative_key("i-z")
        self.assertEqual(self.works(done), [P5])
        self.assertTrue(self.themes[done]["complete"])
        # A project also in an open initiative goes under that one.
        self.assertEqual(self.works(zeta), [P6])
        order = [t["key"] for t in themes.in_page_order(self.model)]
        self.assertEqual(order[-1], done)
        overview = self.page(self.cfg)
        cards = re.findall(r'eg-ini-card[^"]*" data-initiative="([^"]+)"', overview)
        linear_cards = [k for k in cards if k.startswith("linear:")]
        self.assertEqual(linear_cards[-1], done)
        self.assertEqual(
            sorted(linear_cards),
            sorted([workstream_linear.initiative_key("i-a"), zeta, done,
                    workstream_linear.THEME_KEY]),
        )  # fmt: skip
        self.assertIn("Linear (4)", overview)

    def test_a_row_synced_before_initiatives_stays_under_no_initiative(self):
        self.conn.execute(
            "UPDATE workstreams SET raw_json = json_remove(raw_json, '$.initiatives')"
            " WHERE source = 'linear'"
        )
        self.conn.commit()
        model = workstream_linear.build(self.conn, self.cfg, NOW)
        self.assertEqual([t["key"] for t in model["themes"]],
                         [workstream_linear.THEME_KEY])  # fmt: skip


class GraphPageTests(Case):
    """/workstreams drawn by the epic graph renderer (epic_graph_view.py)."""

    def test_a_milestone_with_one_issue_blocking_another_is_a_two_row_graph(self):
        rows = ROWS + [
            issue(40, milestone=9, title="first"),
            issue(41, milestone=9, title="second", blocked_by=[issue_url(40)]),
        ]
        github_fleet.write(self.conn, rows, NOW)
        cfg = fleet_cfg()
        self.step(cfg, gh=FakeGh(MILESTONES + [(9, "Pair", "approved: yes", 2, 0, 1)]))
        ms9 = workstreams.ms_id(REPO, 9)
        page = self.page(cfg, query={"theme": [THEME], "work": [ms9]})
        self.assertEqual(page.count('<section class="eg-graph"'), 1)
        self.assertEqual(
            re.findall(r'<text class="eg-row" x="8" y="\d+">([^<]+)</text>', page),
            ["Ready", "Depth 1"],
        )
        self.assertEqual(
            re.findall(r'<g class="eg-node[^"]*" data-key="([^"]+)"', page),
            [issue_url(40), issue_url(41)],
        )
        # The theme page's card links down to that graph.
        self.assertIn(
            'href="?theme=repo%3Aacme%2Fwidgets&amp;work=ms%3Aacme%2Fwidgets%239"',
            card(self.theme_page(cfg), ms9),
        )

    def test_linear_projects_are_works_under_a_linear_section(self):
        cfg = fleet_cfg(enabled=True)
        self.step(cfg)
        overview = self.page(cfg)
        self.assertEqual(
            re.findall(r'<h2 class="eg-group">([^<]+)</h2>', overview),
            ["GitHub (1)", "Linear (1)"],
        )
        page = self.theme_page(cfg, workstream_linear.THEME_KEY)
        self.assertEqual(sorted(work_keys(page)), sorted([P1, P2, P4]))
        p1 = card(page, P1)
        self.assertIn("40% done", p1)
        self.assertIn("The graph shows open issues from the mirror", p1)
        self.assertIn('data-lane="in-progress">In progress</span>', p1)
        # PR 20 names WID-7, which the mirror does not hold, so it is p-1's
        # one node, and the card's title opens p-1's graph.
        self.assertIn(
            '<a class="eg-title" href="?theme=linear%3Anone&amp;work=linear%3Ap-1">'
            "Widget export API</a>",
            p1,
        )
        self.assertIn('href="/prs?ws=linear%3Ap-1">Pull requests (1)', p1)
        # A project with no node still links out to Linear.
        p4 = card(page, P4)
        self.assertIn("no tasks yet", p4)
        self.assertIn(
            '<a href="https://linear.app/acme/project/p-4" target="_blank"'
            ' rel="noopener" class="eg-title">Ideas</a>',
            p4,
        )

    def test_page_parameters_are_theme_and_work_and_name_the_work_word(self):
        cfg = fleet_cfg()
        self.step(cfg)
        page = self.page(cfg, query={"work": ["ms:nope#1"]})
        self.assertIn("No workstream ms:nope#1 in the mirror.", page)
        self.assertNotIn("No epic", page)
        self.assertIn('href="/workstreams"', self.theme_page(cfg))

    def test_two_design_docs_sharing_a_blocker_are_each_waited_on(self):
        a = design(REPO, "dev_docs/designs/a.md", "Plan A", [(REPO, 50)])
        b = design(REPO, "dev_docs/designs/b.md", "Plan B", [(REPO, 50)])
        rows = ROWS + [
            issue(50, title="shared"),
            issue(51, milestone=3, blocked_by=[issue_url(50)]),
            a,
            b,
        ]
        github_fleet.write(self.conn, rows, NOW)
        cfg = fleet_cfg()
        self.step(cfg)
        model = workstream_github.build(self.conn, cfg, NOW)
        ms3 = workstream_github.find_work(model, MS3)
        assert ms3 is not None
        self.assertEqual(
            [w["epic"] for w in ms3[1]["waits_on"]],
            [workstreams.design_id(REPO, "dev_docs/designs/a.md"),
             workstreams.design_id(REPO, "dev_docs/designs/b.md")],
        )  # fmt: skip


class ServerTests(server_harness.ServerCase):
    """The pages over HTTP, from the in-process server on a free port."""

    fleet = True

    def test_the_tab_and_the_filter_are_served(self):
        conn = db.connect(self.db_path)
        try:
            seed(conn)
            cfg = fleet_cfg()
            sync.run_workstreams(
                cfg, conn, NOW, runner=FakeGh(), clock=lambda: NOW,
                linear_runner=FakeLinear(fail=AssertionError("called")),
            )  # fmt: skip
        finally:
            conn.close()
        status, page = self.request("GET", "/workstreams")
        self.assertEqual(status, 200)
        self.assertIn('href="/workstreams" aria-current=page>Workstreams', page)
        self.assertIn('id="epic-graph"', page)
        self.assertIn(f'data-initiative="{THEME}"', page)
        status, works = self.request("GET", "/workstreams?theme=repo%3Aacme%2Fwidgets")
        self.assertEqual(status, 200)
        self.assertIn(MS3, work_keys(works))
        status, prs = self.request("GET", "/prs?ws=" + MS3.replace("#", "%23"))
        self.assertEqual(status, 200)
        self.assertIn(pr_url(20), keys(prs))
        self.assertNotIn(pr_url(21), keys(prs))


class TuneFeatureTests(Case):
    def test_now_records_an_items_workstream_as_an_unscored_feature(self):
        cfg = fleet_cfg()
        self.step(cfg)
        ranked = {r.need.item[1]: r for r in fleet_now.candidates(self.conn, cfg, NOW)}
        r = ranked[issue_url(10)]
        self.assertEqual(whynot.features(r, NOW)["workstream"], "Export")
        self.assertIn("workstream", whynot.FEATURES)
        self.assertNotIn("workstream", whynot.SCORED_BY)


class DesignRefTests(unittest.TestCase):
    def test_urls_long_and_bare_refs_and_nothing_else(self):
        text = (
            "Follows #12 and acme/tools#3, see"
            " https://github.com/acme/widgets/pull/99. Not issue#5, &#39;, ## h,"
            " or #123abc. #12 again."
        )
        self.assertEqual(
            github_fleet.design_refs(text, REPO),
            [
                {"repo": REPO, "number": 99},
                {"repo": REPO, "number": 12},
                {"repo": "acme/tools", "number": 3},
            ],
        )


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "linear_api_key"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_environment_wins(self):
        self.file.write_text("from-file\n")
        os.chmod(self.file, 0o600)
        env = {"LINEAR_API_KEY": "from-env"}
        self.assertEqual(linear_api.resolve_key(env, self.file), "from-env")

    def test_a_private_key_file_is_read(self):
        self.file.write_text("from-file\n")
        os.chmod(self.file, 0o600)
        self.assertEqual(linear_api.resolve_key({}, self.file), "from-file")

    def test_a_key_file_others_can_read_is_refused_without_echoing_it(self):
        self.file.write_text("secret-value\n")
        os.chmod(self.file, 0o644)
        with self.assertRaises(linear_api.NoKey) as caught:
            linear_api.resolve_key({}, self.file)
        self.assertEqual(caught.exception.category, "key-file-mode")
        self.assertNotIn("secret-value", str(caught.exception))
        self.assertIn("chmod 600", str(caught.exception))

    def test_nothing_configured_is_unconfigured(self):
        with self.assertRaises(linear_api.NoKey) as caught:
            linear_api.resolve_key({}, self.file)
        self.assertEqual(caught.exception.category, "unconfigured")

    def test_a_reference_goes_through_the_plugins_resolver(self):
        ref = "op://TestVault/Item With Spaces/credential"
        env = {"LINEAR_API_KEY_REF": ref, "LINEAR_API_KEY_RESOLVER": "nope"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("LINEAR_API_KEY", None)
            with self.assertRaises(linear_api.NoKey) as caught:
                linear_api.resolve_key(dict(os.environ), self.file)
        self.assertEqual(caught.exception.category, "unknown-resolver")
        self.assertNotIn("Item With Spaces", str(caught.exception))

    def test_config_refuses_a_key_in_the_linear_table(self):
        p = Path(self.tmp.name) / "config.toml"
        p.write_text('[jira]\nenabled = false\n[linear]\napi_key = "x"\n')
        with self.assertRaises(config.ConfigError) as caught:
            config.load(p)
        self.assertIn("never in config", str(caught.exception))
        p.write_text("[jira]\nenabled = false\n")
        cfg = config.load(p)
        self.assertEqual((cfg["linear"]["enabled"], cfg["workstreams"]["stalled_days"]),
                         (False, 14))  # fmt: skip


class LinearApiTests(unittest.TestCase):
    def test_graphql_errors_and_auth(self):
        def answer(payload):
            return lambda body, key, timeout: payload

        auth = {
            "errors": [
                {"message": "bad", "extensions": {"code": "AUTHENTICATION_ERROR"}}
            ]
        }
        with self.assertRaises(linear_api.AuthError):
            linear_api.projects("k", answer(auth))
        with self.assertRaises(linear_api.LinearError):
            linear_api.projects("k", answer({"errors": [{"message": "nope"}]}))
        with self.assertRaises(linear_api.LinearError):
            linear_api.projects("k", answer(["not", "an", "object"]))

    def test_no_keys_means_no_lookup(self):
        def never(body, key, timeout):
            raise AssertionError("called")

        self.assertEqual(linear_api.project_of_keys([], "k", never), {})

    def test_keys_are_taken_only_for_known_teams(self):
        self.assertEqual(
            linear_api.keys_in("WID-7 and OTHER-3 and WID-07, wid-8", {"WID"}),
            ["WID-7"],
        )


if __name__ == "__main__":
    unittest.main()
