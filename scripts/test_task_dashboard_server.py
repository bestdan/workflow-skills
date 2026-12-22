#!/usr/bin/env python3
"""Hermetic tests for scripts/task-dashboard/server.py.

Each case starts the real server in-process on an ephemeral 127.0.0.1 port,
over a temp DB, with a fake sync function in place of acli and gh. Requests go
through http.client so the Host and Origin headers can be forged. Needs Python
3.11: run via scripts/test-task-dashboard-server.sh.

HeaderScriptTest runs the header's sync script under jsdom, through
test_task_dashboard_header_dom.js. The repo vendors no npm packages, so it runs
only with TASK_DASHBOARD_JSDOM naming a node_modules that holds jsdom (and node
on PATH, or TASK_DASHBOARD_NODE), and skips otherwise.
"""

import contextlib
import copy
import http.client
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "scripts" / "task-dashboard"
sys.path.insert(0, str(PKG))

# mypy checks this file without scripts/task-dashboard on its path; the
# modules themselves are type-checked in their own group (scripts/typecheck.sh).
import config  # type: ignore[import-not-found]  # noqa: E402
import db  # type: ignore[import-not-found]  # noqa: E402
import freshness  # type: ignore[import-not-found]  # noqa: E402
import github_fleet  # type: ignore[import-not-found]  # noqa: E402
import overlay  # type: ignore[import-not-found]  # noqa: E402
import server  # type: ignore[import-not-found]  # noqa: E402
import sync  # type: ignore[import-not-found]  # noqa: E402

USER_CONFIG = {
    "jira": {
        "site": "example.invalid",
        "board_ids": [77],
        "fields": {"sprint": "customfield_10303", "flagged": "customfield_10007"},
    },
    "github": {"enabled": False},
}

TS = "%Y-%m-%dT%H:%M:%SZ"


def make_config(**server_cfg):
    cfg = config.deep_merge(config.DEFAULTS, USER_CONFIG)
    cfg["server"].update(server_cfg)
    return cfg


class FakeSync:
    """Records each run's mode; a run blocks until `release` is set."""

    def __init__(self):
        self.modes = []
        self.started = threading.Semaphore(0)
        self.release = threading.Event()
        self.release.set()

    def __call__(self, mode):
        self.modes.append(mode)
        self.started.release()
        assert self.release.wait(10), "fake run never released"


# A fixture sprint covering every section the jira tracker can reach, plus two
# rows that must not appear: an issue outside the active sprint and a non-Jira
# row in the shared table.
ISSUES = [
    # key, status_category, labels, priority, created
    ("ABC-1", "new", [], "Medium", "2026-10-01T00:00:00Z"),
    ("ABC-2", "new", ["human-approval-requested"], "High", "2026-10-02T00:00:00Z"),
    ("ABC-3", "new", ["auto-eligible"], "Low", "2026-10-03T00:00:00Z"),
    ("ABC-4", "indeterminate", [], "Highest", "2026-10-04T00:00:00Z"),
    ("ABC-5", "indeterminate", ["blocked"], None, "2026-10-05T00:00:00Z"),
    ("ABC-6", "indeterminate", ["needs-review"], "Medium", "2026-10-06T00:00:00Z"),
    ("ABC-7", "done", ["blocked"], "Medium", "2026-10-07T00:00:00Z"),
    ("ABC-8", "indeterminate", [], "Low", "2026-10-08T00:00:00Z"),
    ("ABC-9", "indeterminate", [], "Highest", "2026-10-09T00:00:00Z"),
]


def seed(conn, *, issues=ISSUES):
    conn.execute(
        "INSERT INTO sprints (id, board_id, name, state) VALUES (5, 77, 'Sprint 5', 'active')"
    )
    for key, cat, labels, prio, created in issues:
        conn.execute(
            "INSERT INTO issues (source, kind, key, summary, status_name,"
            " status_category, priority, labels, created, sprint_id, sprint_name,"
            " sprint_state, scope) VALUES ('jira', 'ticket', ?, ?, 'Status', ?, ?,"
            " ?, ?, 5, 'Sprint 5', 'active', 'search')",
            (key, f"summary {key}", cat, prio, json.dumps(labels), created),
        )
    conn.execute(
        "INSERT INTO issues (source, kind, key, summary, status_category, labels,"
        " sprint_state) VALUES ('jira', 'ticket', 'ABC-99', 'old sprint', 'new',"
        " '[]', 'closed')"
    )
    conn.execute(
        "INSERT INTO issues (source, kind, key, summary, status_category, labels,"
        " sprint_state) VALUES ('machine:mini', 'session', 'ABC-98', 'not jira',"
        " 'new', '[]', 'active')"
    )
    conn.commit()


def add_run(conn, outcome, finished, error=None, kind="incremental", counts=None):
    conn.execute(
        "INSERT INTO sync_runs (kind, started_at, finished_at, outcome, error,"
        " counts) VALUES (?, ?, ?, ?, ?, ?)",
        (kind, finished.strftime(TS), finished.strftime(TS), outcome, error,
         None if counts is None else json.dumps(counts)),
    )  # fmt: skip
    conn.commit()


class ServerCase(unittest.TestCase):
    extra_hosts: list = []
    hostname = ""
    fleet = False  # github.enabled on and github.scope "owner" when True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "dashboard.db"
        self.cfg = make_config(extra_allowed_hosts=list(self.extra_hosts))
        if self.hostname:
            self.cfg["server"]["hostname"] = self.hostname
        if self.fleet:
            self.cfg["github"].update(enabled=True, scope="owner")
        self.fake = FakeSync()
        self.httpd, self.syncer = server.build(
            self.cfg, self.db_path, 0, self.fake, run_at_start=False
        )
        self.port = self.httpd.server_address[1]
        self.token = self.httpd.app.token
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.syncer.start()

    def tearDown(self):
        self.fake.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.syncer.stop()
        self.tmp.cleanup()

    def conn(self):
        return sqlite3.connect(self.db_path)

    def request(self, method, path, *, host=None, origin=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.port}" if host is None else host}
        if origin is not None:
            headers["Origin"] = origin
        data = None
        if body is not None:
            data = urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        # skip_host: http.client would otherwise send its own Host header.
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in headers.items():
            c.putheader(k, v)
        c.putheader("Content-Length", str(len(data or b"")))
        c.endheaders(data)
        resp = c.getresponse()
        out = resp.status, resp.read().decode()
        c.close()
        return out

    def post_sync(self, mode="incremental", **kw):
        origin = kw.pop("origin", f"http://127.0.0.1:{self.port}")
        body = {"mode": mode, "token": kw.pop("token", self.token)}
        return self.request("POST", "/sync", origin=origin, body=body, **kw)


class HostGuardTest(ServerCase):
    def test_foreign_host_is_refused(self):
        status, _ = self.request("GET", "/", host=f"evil.example:{self.port}")
        self.assertEqual(status, 403)
        status, _ = self.request("GET", "/status", host=f"evil.example:{self.port}")
        self.assertEqual(status, 403)

    def test_loopback_hosts_are_served(self):
        for host in (
            f"127.0.0.1:{self.port}",
            f"localhost:{self.port}",
            f"workstreams.localhost:{self.port}",
            f"Workstreams.Localhost:{self.port}",
        ):
            status, _ = self.request("GET", "/", host=host)
            self.assertEqual(status, 200, host)

    def test_wrong_port_and_bare_host_are_refused(self):
        for host in (
            f"127.0.0.1:{self.port + 1}",
            "127.0.0.1",
            "localhost",
            "workstreams.localhost",
            f"workstreams.localhost:{self.port + 1}",
            "",
        ):
            status, _ = self.request("GET", "/", host=host)
            self.assertEqual(status, 403, host)

    def test_extra_host_is_refused_unless_configured(self):
        status, _ = self.request("GET", "/", host="mini.tail0.ts.net:8765")
        self.assertEqual(status, 403)

    def test_post_with_foreign_host_is_refused(self):
        status, _ = self.post_sync(host=f"evil.example:{self.port}")
        self.assertEqual(status, 403)
        self.assertEqual(self.fake.modes, [])


class CustomHostnameTest(ServerCase):
    hostname = "tasks.localhost"

    def test_the_configured_hostname_replaces_the_default(self):
        status, _ = self.request("GET", "/", host=f"tasks.localhost:{self.port}")
        self.assertEqual(status, 200)
        status, _ = self.request("GET", "/", host=f"workstreams.localhost:{self.port}")
        self.assertEqual(status, 403)


class ExtraHostTest(ServerCase):
    extra_hosts = ["Mini.Tail0.ts.net:8765"]

    def test_configured_extra_host_is_served_and_may_post(self):
        status, _ = self.request("GET", "/", host="mini.tail0.ts.net:8765")
        self.assertEqual(status, 200)
        status, _ = self.post_sync(
            host="mini.tail0.ts.net:8765", origin="https://mini.tail0.ts.net:8765"
        )
        self.assertEqual(status, 202)

    def test_origin_must_match_the_request_host(self):
        status, _ = self.post_sync(
            host="mini.tail0.ts.net:8765", origin=f"http://127.0.0.1:{self.port}"
        )
        self.assertEqual(status, 403)


class PostGuardTest(ServerCase):
    def test_post_without_token_is_refused(self):
        status, _ = self.post_sync(token="")
        self.assertEqual(status, 403)
        status, _ = self.post_sync(token="nope")
        self.assertEqual(status, 403)
        self.assertEqual(self.fake.modes, [])

    def test_post_with_foreign_or_missing_origin_is_refused(self):
        for origin in ("http://evil.example", f"http://evil.example:{self.port}", ""):
            status, _ = self.post_sync(origin=origin)
            self.assertEqual(status, 403, origin)
        status, _ = self.request(
            "POST", "/sync", body={"mode": "incremental", "token": self.token}
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.fake.modes, [])

    def test_valid_post_returns_202_with_run_state(self):
        self.fake.release.clear()
        status, body = self.post_sync()
        self.assertEqual(status, 202)
        state = json.loads(body)
        self.assertTrue(state["busy"])
        self.assertIn("age_seconds", state)
        self.fake.release.set()
        self.assertTrue(self.syncer.wait_idle(5))
        self.assertEqual(self.fake.modes, ["incremental"])

    def test_bad_mode_is_400(self):
        status, _ = self.post_sync(mode="full")
        self.assertEqual(status, 400)

    def test_token_is_minted_once_and_kept_in_meta(self):
        conn = db.connect(self.db_path)
        try:
            self.assertEqual(server.ensure_token(conn), self.token)
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (server.TOKEN_KEY,)
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], self.token)
        self.assertIn(f'content="{self.token}"', self.request("GET", "/")[1])


class SingleFlightTest(ServerCase):
    def start_blocked(self, mode):
        self.fake.release.clear()
        self.assertEqual(self.post_sync(mode)[0], 202)
        self.assertTrue(self.fake.started.acquire(timeout=5), "run never started")

    def test_two_posts_during_one_run_start_one_run(self):
        self.start_blocked("incremental")
        self.assertEqual(self.post_sync()[0], 202)
        self.assertEqual(self.post_sync()[0], 202)
        self.fake.release.set()
        self.assertTrue(self.syncer.wait_idle(5))
        self.assertEqual(self.fake.modes, ["incremental"])

    def test_reconcile_during_incremental_runs_once_after_it(self):
        self.start_blocked("incremental")
        _, body = self.post_sync("reconcile")
        self.assertTrue(json.loads(body)["pending_reconcile"])
        self.assertEqual(self.post_sync("reconcile")[0], 202)
        self.assertEqual(self.post_sync("incremental")[0], 202)
        self.fake.release.set()
        self.assertTrue(self.syncer.wait_idle(5))
        self.assertEqual(self.fake.modes, ["incremental", "reconcile"])

    def test_reconcile_during_reconcile_joins_it(self):
        self.start_blocked("reconcile")
        self.assertEqual(self.post_sync("reconcile")[0], 202)
        self.assertEqual(self.post_sync("incremental")[0], 202)
        self.fake.release.set()
        self.assertTrue(self.syncer.wait_idle(5))
        self.assertEqual(self.fake.modes, ["reconcile"])

    def test_status_reports_running(self):
        self.start_blocked("incremental")
        status, body = self.request("GET", "/status")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertTrue(state["running"])
        self.assertEqual(state["mode"], "incremental")
        self.assertIn("Syncing", self.request("GET", "/")[1])


class SyncerTest(unittest.TestCase):
    """The loop on its own, with a fake clock where timing matters."""

    def test_manual_run_resets_the_interval_timer(self):
        clock = [1000.0]
        fake = FakeSync()

        def fn(mode):
            fake(mode)
            clock[0] += 7.0  # the run takes 7s of fake time

        s = server.Syncer(fn, 300.0, run_at_start=False, clock=lambda: clock[0])
        self.assertEqual(s.next_due, 1300.0)
        s.start()
        try:
            clock[0] = 1200.0
            s.request("incremental")
            self.assertTrue(s.wait_idle(5))
        finally:
            s.stop()
        self.assertEqual(fake.modes, ["incremental"])
        self.assertEqual(s.next_due, 1207.0 + 300.0)

    def test_interval_fires_and_reconcile_when_due(self):
        clock = [0.0]
        fake = FakeSync()
        s = server.Syncer(fake, 0.05, 100.0, run_at_start=True, clock=lambda: clock[0])
        s.start()
        try:
            self.assertTrue(fake.started.acquire(timeout=5))
            self.assertTrue(s.wait_idle(5))
            clock[0] = 100.0
            s._wake.set()
            self.assertTrue(fake.started.acquire(timeout=5))
            self.assertTrue(s.wait_idle(5))
        finally:
            s.stop()
        self.assertEqual(fake.modes[:2], ["incremental", "reconcile"])

    def test_a_failing_run_does_not_kill_the_thread(self):
        modes = []

        def fn(mode):
            modes.append(mode)
            if len(modes) == 1:
                raise RuntimeError("boom")

        s = server.Syncer(fn, 3600.0, run_at_start=False)
        s.start()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                s.request("incremental")
                self.assertTrue(s.wait_idle(5))
                s.request("reconcile")
                self.assertTrue(s.wait_idle(5))
            finally:
                s.stop()
        self.assertEqual(modes, ["incremental", "reconcile"])
        self.assertIn("RuntimeError: boom", err.getvalue())


class HeaderCase(ServerCase):
    def now(self):
        return datetime.now(timezone.utc)

    def header(self):
        page = self.request("GET", "/")[1]
        match = re.search(r"<header.*?</header>", page, re.S)
        assert match is not None, "page has no header"
        return match.group(0)


class HeaderTest(HeaderCase):
    def test_auth_failed_names_acli_login(self):
        conn = self.conn()
        add_run(conn, "ok", self.now() - timedelta(minutes=1))
        add_run(
            conn,
            "auth_failed",
            self.now(),
            "acli: unauthorized (fix: run `acli jira auth login`)",
        )
        conn.close()
        self.assertIn("acli jira auth login", self.header())

    def test_twg_auth_failed_names_twg_login(self):
        conn = self.conn()
        add_run(
            conn,
            "auth_failed",
            self.now(),
            "twg: AUTH_REQUIRED (fix: run `twg login --force`)",
        )
        conn.close()
        header = self.header()
        self.assertIn("twg login --force", header)
        self.assertNotIn("acli jira auth login", header)

    def test_gh_auth_failed_names_gh_login(self):
        conn = self.conn()
        add_run(conn, "auth_failed", self.now(), "gh: 401 (fix: run `gh auth login`)")
        conn.close()
        header = self.header()
        self.assertIn("gh auth login", header)
        self.assertNotIn("acli jira auth login", header)

    def test_fresh_sync_is_not_stale(self):
        conn = self.conn()
        add_run(conn, "ok", self.now() - timedelta(minutes=2))
        conn.close()
        header = self.header()
        self.assertNotIn('class="stale"', header)
        self.assertIn("ago", header)
        self.assertNotIn("alert", header)
        self.assertIn("Sync now", header)

    def test_stale_past_three_intervals(self):
        conn = self.conn()
        add_run(conn, "ok", self.now() - timedelta(minutes=16))  # interval is 5m
        conn.close()
        self.assertIn('class="stale"', self.header())

    def test_never_synced_is_stale(self):
        header = self.header()
        self.assertIn('class="stale"', header)
        self.assertIn("never synced", header)
        # /status warns exactly when the header does.
        fresh = json.loads(self.request("GET", "/status")[1])["freshness"]
        self.assertEqual((fresh["text"], fresh["warn"]), ("never synced", True))

    def test_failed_run_shows_its_error_escaped(self):
        conn = self.conn()
        add_run(conn, "ok", self.now() - timedelta(minutes=1))
        add_run(conn, "failed", self.now(), "AcliError: <boom>\nmore")
        conn.close()
        header = self.header()
        self.assertIn("Last sync failed: AcliError: &lt;boom&gt;", header)
        self.assertNotIn("more", header)

    def test_status_carries_age(self):
        conn = self.conn()
        add_run(conn, "ok", self.now() - timedelta(minutes=3))
        conn.close()
        state = json.loads(self.request("GET", "/status")[1])
        self.assertGreaterEqual(state["age_seconds"], 170)
        self.assertFalse(state["stale"])
        self.assertEqual(state["last_run"]["outcome"], "ok")
        self.assertFalse(state["busy"])


def review_gauge(header):
    """The review gauge's text, tags stripped."""
    m = re.search(
        r'data-gauge="review-queue"[^>]*>(.*?)</span><div class="qbox"><input',
        header,
        re.S,
    )
    assert m is not None, "header has no review-queue gauge"
    return re.sub(r"<[^>]+>", "", m.group(1))


def fleet_rows(queued, awaiting_only):
    """github_fleet rows: `queued` PRs in the queue, `awaiting_only` not, one issue."""
    prs = [
        {
            "kind": "pr",
            "key": f"https://g/pull/{n}",
            "url": f"https://g/pull/{n}",
            "title": "t",
            "in_queue": n < queued,
        }
        for n in range(queued + awaiting_only)
    ]
    return prs + [
        {"kind": "issue", "key": "https://g/issues/9", "title": "i", "labels": []}
    ]


class FleetStatusTest(HeaderCase):
    """/status, the header alert and the review-queue gauge with github.scope "owner"."""

    fleet = True

    def state(self):
        return json.loads(self.request("GET", "/status")[1])

    def gauge(self):
        return review_gauge(self.header())

    def test_fleet_run_does_not_freshen_a_failing_jira_sync(self):
        conn = self.conn()
        add_run(conn, "failed", self.now() - timedelta(minutes=20), "AcliError: x")
        add_run(conn, "ok", self.now(), kind="github_fleet")
        conn.close()
        state = json.loads(self.request("GET", "/status")[1])
        self.assertTrue(state["stale"])
        self.assertIsNone(state["last_ok_at"])
        self.assertEqual(state["last_run"]["kind"], "incremental")
        self.assertEqual(state["fleet_run"]["outcome"], "ok")
        self.assertIn("Last sync failed: AcliError: x", self.header())

    def test_fleet_auth_failure_names_gh_login_beside_the_jira_state(self):
        conn = self.conn()
        add_run(conn, "ok", self.now())
        add_run(
            conn, "auth_failed", self.now(), "gh: 401 (fix: run `gh auth login`)",
            kind="github_fleet",
        )  # fmt: skip
        conn.close()
        header = self.header()
        self.assertIn("gh auth login", header)
        self.assertNotIn('class="stale"', header)

    def test_fleet_failure_is_labelled(self):
        conn = self.conn()
        add_run(conn, "ok", self.now())
        add_run(conn, "failed", self.now(), "GhError: 502", kind="github_fleet")
        conn.close()
        self.assertIn("GitHub fleet sync failed: GhError: 502", self.header())

    def test_status_and_gauge_agree_from_never_synced_to_counted(self):
        # Before any successful fleet run: unknown in both, even with rows.
        conn = self.conn()
        github_fleet.write(conn, fleet_rows(1, 1), self.now())
        add_run(conn, "failed", self.now(), "GhError: 502", kind="github_fleet")
        conn.close()
        self.assertIsNone(self.state()["review_queue"])
        self.assertEqual(self.gauge(), "Review: — ready · — waiting")
        # A successful run that found nothing reads 0 in both.
        conn = self.conn()
        github_fleet.write(conn, [], self.now())
        add_run(conn, "ok", self.now(), kind="github_fleet")
        conn.close()
        self.assertEqual(
            self.state()["review_queue"], {"queue": 0, "awaiting": 0, "others": 0}
        )
        self.assertEqual(self.gauge(), "Review: 0 ready · 0 waiting")
        # Then the rows' counts, again in both.
        conn = self.conn()
        github_fleet.write(conn, fleet_rows(6, 2), self.now())
        conn.close()
        self.assertEqual(
            self.state()["review_queue"], {"queue": 6, "awaiting": 8, "others": 0}
        )
        self.assertEqual(self.gauge(), "Review: 6 ready · 2 waiting")
        header = self.header()
        self.assertIn('class="gauge over"', header)  # past the cap of 5
        self.assertIn('href="/prs?lane=ready"', header)
        self.assertIn('href="/prs?lane=waiting"', header)

    def test_waiting_is_the_waiting_lanes_count(self):
        conn = self.conn()
        github_fleet.write(conn, fleet_rows(0, 3), self.now())
        add_run(conn, "ok", self.now(), kind="github_fleet")
        conn.close()
        self.assertEqual(self.gauge(), "Review: 0 ready · 3 waiting")
        prs = self.request("GET", "/prs")[1]
        m = re.search(r'data-section="waiting"[^>]*><h2>([^<]*)</h2>', prs)
        assert m is not None, "no Waiting lane"
        self.assertEqual(m.group(1), "Waiting on you (3)")
        # A snoozed PR leaves the lane, and so leaves the count.
        conn = db.connect(self.db_path)
        until = (self.now() + timedelta(days=2)).strftime("%Y-%m-%d")
        overlay.snooze(conn, ("github", "https://g/pull/0"), until)
        conn.close()
        self.assertEqual(self.gauge(), "Review: 0 ready · 2 waiting")


class FleetOffStatusTest(HeaderCase):
    """github.scope not "owner": leftover fleet rows and runs are not reported."""

    def test_leftover_rows_and_failed_run_are_not_reported(self):
        conn = self.conn()
        add_run(conn, "ok", self.now() - timedelta(minutes=1), kind="github_fleet")
        github_fleet.write(conn, fleet_rows(3, 2), self.now())
        add_run(conn, "ok", self.now())
        add_run(conn, "failed", self.now(), "GhError: 502", kind="github_fleet")
        conn.close()
        state = json.loads(self.request("GET", "/status")[1])
        self.assertIsNone(state["review_queue"])
        self.assertIsNone(state["fleet_run"])
        self.assertEqual(state["last_run"]["outcome"], "ok")
        header = self.header()
        self.assertNotIn("GitHub fleet sync failed", header)
        self.assertEqual(review_gauge(header), "Review: — ready · — waiting")
        self.assertNotIn("/prs?lane=", header)

    def test_leftover_workstreams_run_is_not_in_the_panel(self):
        conn = self.conn()
        add_run(conn, "ok", self.now())
        add_run(conn, "failed", self.now(), "GhError: 502", kind="workstreams",
                counts={"linear": "no key"})  # fmt: skip
        conn.close()
        header = self.header()
        self.assertEqual(list(panel_rows(header)), ["sync"])
        self.assertNotIn('class="fresh warn"', header)
        fresh = json.loads(self.request("GET", "/status")[1])["freshness"]
        self.assertEqual([s["id"] for s in fresh["sources"]], ["sync"])


def add_machine(conn, host, taken, scan_errors=0):
    conn.execute(
        "INSERT INTO machines (host, last_snapshot_at, received_at, counts)"
        " VALUES (?, ?, ?, ?)",
        (host, taken.strftime(TS), taken.strftime(TS),
         json.dumps({"scan_errors": scan_errors})),
    )  # fmt: skip
    conn.commit()


def panel_rows(header):
    """{source id: (cells..., warn)} from the freshness panel, in page order."""
    out = {}
    for sid, attrs, body in re.findall(
        r'<tr data-source="([^"]+)"([^>]*)>(.*?)</tr>', header, re.S
    ):
        cells = [
            re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", body)
        ]
        out[sid] = (*cells, 'class="warn"' in attrs)
    return out


def indicator(header):
    m = re.search(
        r'<button type="button" class="fresh-btn"[^>]*>(.*?)</button>', header
    )
    assert m is not None, "header has no freshness indicator"
    return re.sub(r"<[^>]+>", "", m.group(1))


class FreshnessTest(HeaderCase):
    """One indicator, the oldest source's age; a panel row per source."""

    fleet = True

    def setUp(self):
        super().setUp()
        # An ingesting instance: the sessions step runs, and hosts report.
        self.httpd.app.cfg["ingest"]["machines"] = {"mini": "sha256:" + "0" * 64}

    def seed(self, *, fleet_fails=False, mini_minutes=45, linear="off"):
        now = self.now()
        conn = self.conn()
        add_run(conn, "ok", now - timedelta(minutes=3))
        add_run(conn, "ok", now - timedelta(minutes=9), kind="github_fleet")
        if fleet_fails:
            add_run(conn, "failed", now - timedelta(minutes=2), "GhError: 502",
                    kind="github_fleet")  # fmt: skip
        # The scheduled sync runs the workstreams step right after the fleet's.
        add_run(conn, "ok", now - timedelta(minutes=8), kind="workstreams",
                counts={"workstreams": 2, "linear": linear})  # fmt: skip
        # Listed only with Linear on (freshness.steps), so harmless when off.
        add_run(conn, "ok", now - timedelta(minutes=4), kind="linear_issues")
        add_run(conn, "ok", now - timedelta(minutes=2), kind="sessions")
        add_machine(conn, "lindev", now - timedelta(minutes=2), 1)
        add_machine(conn, "mini", now - timedelta(minutes=mini_minutes))
        conn.close()

    def test_the_panel_lists_every_source_with_age_outcome_and_next_run(self):
        self.seed(fleet_fails=True)
        header = self.header()
        rows = panel_rows(header)
        self.assertEqual(
            list(rows),
            ["sync", "github_fleet", "workstreams", "sessions", "machine:lindev",
             "machine:mini"],
        )  # fmt: skip
        self.assertEqual(
            rows["sync"], ("Jira + GitHub sync", "3m", "ok", "in 5m", False)
        )
        self.assertEqual(
            rows["github_fleet"],
            ("GitHub fleet", "9m", "failed: GhError: 502", "in 5m", True),
        )
        # Linear is off by default, so the row says nothing about it.
        self.assertEqual(
            rows["workstreams"], ("Workstreams", "8m", "ok", "in 5m", False)
        )
        self.assertEqual(rows["sessions"], ("Sessions", "2m", "ok", "in 5m", False))
        self.assertEqual(
            rows["machine:lindev"],
            ("lindev", "2m", "1 repo scan failed", "expected in 3m", False),
        )
        self.assertEqual(rows["machine:mini"], ("mini", "45m", "ok", "overdue", True))
        # The oldest source sets the age; a failed or stale one warns.
        self.assertEqual(indicator(header), "⚠ 45m ago")
        # A screen reader hears the whole line the button shortens.
        self.assertIn('aria-label="⚠ Updated 45m ago"', header)
        self.assertIn('class="fresh warn"', header)
        # The old split lines are gone.
        self.assertNotIn("synced ", header)
        self.assertNotIn('class="machines"', header)

    def test_status_returns_the_same_sources(self):
        self.seed(fleet_fails=True)
        fresh = json.loads(self.request("GET", "/status")[1])["freshness"]
        self.assertEqual(fresh["text"], "Updated 45m ago")
        self.assertTrue(fresh["warn"])
        self.assertEqual(
            [s["id"] for s in fresh["sources"]],
            ["sync", "github_fleet", "workstreams", "sessions", "machine:lindev",
             "machine:mini"],
        )  # fmt: skip
        by_id = {s["id"]: s for s in fresh["sources"]}
        self.assertEqual(by_id["github_fleet"]["outcome"], "failed")

    def test_all_fresh_is_no_warning(self):
        self.seed(mini_minutes=6)
        header = self.header()
        self.assertEqual(indicator(header), "9m ago")
        self.assertNotIn("warn", header.split('<div class="fresh-panel"', 1)[0])
        self.assertNotIn('role="alert"', header)

    def test_a_host_asleep_past_a_day_is_listed_but_does_not_set_the_age(self):
        self.seed(mini_minutes=3 * 24 * 60)  # lindev fresh, mini 3 days quiet
        header = self.header()
        # The headline follows the sync (its oldest step, 9m), not mini's 3d.
        self.assertEqual(indicator(header), "9m ago")
        self.assertNotIn('class="fresh warn"', header)
        rows = panel_rows(header)
        self.assertEqual(
            rows["machine:lindev"],
            ("lindev", "2m", "1 repo scan failed", "expected in 3m", False),
        )
        label, age, detail, nxt, warn = rows["machine:mini"]
        self.assertEqual((label, age, nxt, warn), ("mini", "3d", "—", False))
        self.assertRegex(detail, r"^asleep since \d{4}-\d\d-\d\d \d\d:\d\d UTC$")
        self.assertIn(
            '<tr data-source="machine:mini" data-outcome="ok" class="asleep">', header
        )
        fresh = json.loads(self.request("GET", "/status")[1])["freshness"]
        self.assertEqual((fresh["text"], fresh["warn"]), ("Updated 9m ago", False))
        self.assertEqual(
            [s["id"] for s in fresh["sources"] if s["asleep"]], ["machine:mini"]
        )

    def test_a_failed_workstreams_run_warns(self):
        self.seed(mini_minutes=6)
        conn = self.conn()
        add_run(conn, "failed", self.now() - timedelta(minutes=1), "GhError: 502",
                kind="workstreams")  # fmt: skip
        conn.close()
        header = self.header()
        self.assertEqual(
            panel_rows(header)["workstreams"],
            ("Workstreams", "8m", "failed: GhError: 502", "in 5m", True),
        )
        self.assertEqual(indicator(header), "\u26a0 9m ago")

    def test_linear_on_shows_its_outcome_and_warns_with_no_key(self):
        self.httpd.app.cfg["linear"]["enabled"] = True
        self.seed(mini_minutes=6, linear="no key")
        header = self.header()
        self.assertEqual(
            panel_rows(header)["workstreams"],
            ("Workstreams", "8m", "ok; Linear: no key", "in 5m", True),
        )
        self.assertEqual(indicator(header), "\u26a0 9m ago")
        fresh = json.loads(self.request("GET", "/status")[1])["freshness"]
        self.assertTrue(fresh["warn"])

    def test_linear_on_and_read_is_shown_without_a_warning(self):
        self.httpd.app.cfg["linear"]["enabled"] = True
        self.seed(mini_minutes=6, linear="ok")
        header = self.header()
        self.assertEqual(
            panel_rows(header)["workstreams"],
            ("Workstreams", "8m", "ok; Linear: ok", "in 5m", False),
        )
        self.assertEqual(indicator(header), "9m ago")

    def test_a_failed_linear_read_warns_and_names_why(self):
        self.httpd.app.cfg["linear"]["enabled"] = True
        self.seed(mini_minutes=6)
        conn = self.conn()
        # Two minutes, not one: a slow runner read 60s as 61s.
        add_run(conn, "ok", self.now() - timedelta(minutes=2),
                "LinearAuthError: 401", kind="workstreams",
                counts={"linear": "auth failed"})  # fmt: skip
        conn.close()
        self.assertEqual(
            panel_rows(self.header())["workstreams"],
            ("Workstreams", "2m","ok; Linear: auth failed: LinearAuthError: 401",
             "in 5m", True),
        )  # fmt: skip

    def test_linear_off_never_warns_for_an_old_no_key(self):
        # A run from when Linear was on, read after it was switched off.
        self.seed(mini_minutes=6, linear="no key")
        header = self.header()
        self.assertEqual(
            panel_rows(header)["workstreams"],
            ("Workstreams", "8m", "ok", "in 5m", False),
        )
        self.assertEqual(indicator(header), "9m ago")

    def test_a_host_quiet_under_a_day_still_warns(self):
        self.seed(mini_minutes=23 * 60)
        header = self.header()
        self.assertEqual(indicator(header), "\u26a0 23h ago")
        self.assertTrue(panel_rows(header)["machine:mini"][4])


class SyncNoteTest(HeaderCase):
    """A scheduled sync shows a note and leaves the button alone."""

    fleet = True

    def button(self, header):
        m = re.search(r'<button id="sync".*?</button>', header)
        assert m is not None, "no Sync button"
        return m.group(0)

    def note(self, header):
        m = re.search(
            r'<span class="sync-note"[^>]*>(.*?)</span>(?=<span class="new-data")',
            header,
        )
        assert m is not None, "no sync note"
        hidden = " hidden" in m.group(0).split(">", 1)[0]
        return None if hidden else re.sub(r"<[^>]+>", "", m.group(1))

    def start_scheduled(self):
        self.fake.release.clear()
        with self.syncer._state:
            self.syncer.next_due = 0.0  # due now
        self.syncer._wake.set()
        self.assertTrue(self.fake.started.acquire(timeout=5), "run never started")

    def test_a_scheduled_sync_leaves_the_button_enabled_and_names_its_step(self):
        self.start_scheduled()
        state = json.loads(self.request("GET", "/status")[1])
        self.assertEqual(
            (state["running"], state["trigger"], state["step"]),
            (True, "scheduled", "incremental"),
        )
        self.assertEqual(state["step_label"], "Jira + GitHub sync")
        self.assertIsNotNone(state["step_started_at"])
        self.assertIsNotNone(state["started_at"])
        self.assertIsNone(state["next_run_at"])
        header = self.header()
        self.assertEqual(
            self.button(header),
            '<button id="sync" aria-label="Sync now"'
            f' title="Sync now (shift-click for a full reconcile)">{server.SYNC_ICON}'
            "</button>",
        )
        self.assertRegex(self.note(header), r"^syncing Jira \+ GitHub \d+s$")
        # The sync function reports the next step; the panel follows it.
        self.syncer.step("github_fleet")
        state = json.loads(self.request("GET", "/status")[1])
        self.assertEqual(
            (state["step"], state["step_label"]), ("github_fleet", "GitHub fleet")
        )
        header = self.header()
        self.assertRegex(self.note(header), r"^syncing GitHub fleet \d+s$")
        rows = panel_rows(header)
        self.assertEqual(rows["github_fleet"][3], "running now")
        self.assertEqual(rows["sync"][3], "after this run")
        self.fake.release.set()
        self.assertTrue(self.syncer.wait_idle(5))
        state = json.loads(self.request("GET", "/status")[1])
        self.assertEqual((state["trigger"], state["step"]), (None, None))
        self.assertIsNotNone(state["next_run_at"])
        self.assertIsNone(self.note(self.header()))

    def test_a_sync_someone_asked_for_relabels_the_button(self):
        self.fake.release.clear()
        self.assertEqual(self.post_sync()[0], 202)
        self.assertTrue(self.fake.started.acquire(timeout=5))
        state = json.loads(self.request("GET", "/status")[1])
        self.assertEqual(state["trigger"], "manual")
        button = self.button(self.header())
        self.assertIn('aria-label="Syncing…"', button)
        self.assertIn(" disabled>", button)

    def test_the_step_hook_runs_through_every_enabled_step(self):
        steps: list[str] = []
        conn = db.connect(self.db_path)
        try:
            cfg = copy.deepcopy(self.cfg)
            cfg["jira"]["enabled"] = False
            cfg["github"]["enabled"] = False  # no fleet step either
            cfg["ingest"]["machines"] = {"mini": "sha256:" + "0" * 64}
            sync.run_all("incremental", cfg, conn, self.now(), on_step=steps.append)
        finally:
            conn.close()
        self.assertEqual(steps, ["incremental", "sessions"])
        # With Jira and GitHub both off, the sync row names neither.
        self.assertEqual(freshness.main_label(cfg), "Sync")
        cfg["github"]["enabled"] = True
        self.assertEqual(freshness.main_label(cfg), "GitHub sync")

    def test_the_page_script_never_reloads_on_its_own(self):
        self.assertNotIn("location.reload", server.JS)
        self.assertIn("s.trigger === 'manual'", server.JS)


NODE = os.environ.get("TASK_DASHBOARD_NODE") or shutil.which("node") or ""
JSDOM = os.environ.get("TASK_DASHBOARD_JSDOM") or ""
HEADER_JS = ROOT / "scripts" / "test_task_dashboard_header_dom.js"


@unittest.skipUnless(
    NODE and JSDOM and (Path(JSDOM) / "jsdom").is_dir(),
    "set TASK_DASHBOARD_JSDOM to a node_modules holding jsdom",
)
class HeaderScriptTest(HeaderCase):
    """The header's sync script, run under jsdom over the real page."""

    def drive(self, **case):
        path = Path(self.tmp.name) / "case.json"
        path.write_text(json.dumps({"page": self.request("GET", "/")[1], **case}))
        out = subprocess.run(
            [NODE, str(HEADER_JS), JSDOM, str(path)],
            capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        self.assertEqual(out.returncode, 0, out.stderr)
        state = json.loads(out.stdout)
        self.assertEqual(state["errors"], [])
        self.assertFalse(state["reloaded"])
        return state

    BUSY = {"busy": True, "running": True, "step": "github_fleet",
            "step_label": "GitHub fleet", "step_elapsed_s": 12,
            "last_finished_at": None}  # fmt: skip

    def idle(self):
        return {"busy": False, "running": False, "trigger": None,
                "last_finished_at": "2099-01-01T00:00:00Z"}  # fmt: skip

    def test_a_scheduled_sync_shows_a_note_then_offers_new_data(self):
        state = self.drive(
            statuses=[{**self.BUSY, "trigger": "scheduled"}, self.idle()],
        )
        busy = state["seen"][1]  # after the first answer
        self.assertEqual(
            busy,
            {"button": "Sync now", "disabled": False,
             "note": "syncing GitHub fleet 12s", "new_data": False},
        )  # fmt: skip
        self.assertEqual(
            state["final"],
            {"button": "Sync now", "disabled": False, "note": None, "new_data": True},
        )

    def test_a_refused_sync_shows_beside_the_icon_until_the_next_poll(self):
        state = self.drive(click=True, post_status=403, post={},
                           statuses=[self.idle(), self.idle()])  # fmt: skip
        self.assertEqual(state["after_post"].strip(), "Sync refused (403)")
        # The next idle poll puts the plain icon back, named Sync now.
        self.assertEqual(state["final_text"].strip(), "")
        self.assertEqual(state["final"]["button"], "Sync now")

    def test_a_sync_the_owner_starts_reads_syncing(self):
        manual = {**self.BUSY, "trigger": "manual"}
        state = self.drive(
            click=True, post=manual, statuses=[manual, manual, manual, self.idle()]
        )
        # Polls during the sync keep the icon node, so its spin runs on.
        self.assertEqual(state["icon_swaps"], 0)
        self.assertEqual(state["calls"][0]["method"], "POST")
        busy = state["seen"][1]
        self.assertEqual((busy["button"], busy["disabled"]), ("Syncing…", True))
        self.assertEqual(
            state["final"],
            {"button": "Sync now", "disabled": False, "note": None, "new_data": True},
        )

    def test_the_same_finish_offers_nothing(self):
        conn = self.conn()
        add_run(conn, "ok", self.now())
        conn.close()
        page = self.request("GET", "/")[1]
        m = re.search(r'data-synced="([^"]*)"', page)
        assert m is not None and m.group(1), "page carries no data-synced"
        synced = m.group(1)
        state = self.drive(statuses=[{**self.idle(), "last_finished_at": synced}])
        self.assertFalse(state["final"]["new_data"])


class BoardTest(ServerCase):
    def setUp(self):
        super().setUp()
        conn = self.conn()
        seed(conn)
        conn.close()

    def sections(self, page):
        return re.findall(r'data-section="([a-z_]+)"', page)

    def test_section_order_matches_kanban_classify(self):
        page = self.request("GET", "/board")[1]
        order = self.sections(page)
        k = server.kanban()
        self.assertEqual(order, list(k.SECTION_ORDER))
        self.assertEqual(len(order), 7)

    def test_rows_land_where_the_classifier_puts_them(self):
        page = self.request("GET", "/")[1]
        lanes = dict(
            re.findall(
                r'data-section="([a-z_]+)"(?: hidden)?>(.*?)</section>', page, re.S
            )
        )
        found = {
            s: re.findall(r"class=\"ref\">(ABC-\d+)<", body)
            for s, body in lanes.items()
        }
        self.assertEqual(found["new"], ["ABC-1"])
        self.assertEqual(found["needs_refinement"], ["ABC-2"])
        self.assertEqual(found["ready"], ["ABC-3"])
        # Priority first, then created: the two Highest rows sort by age.
        self.assertEqual(found["in_progress"], ["ABC-4", "ABC-9", "ABC-8"])
        self.assertEqual(found["blocked"], ["ABC-5"])
        self.assertEqual(found["needs_review"], ["ABC-6"])
        self.assertEqual(found["done"], ["ABC-7"])
        self.assertNotIn("ABC-99", page)  # not in the active sprint
        self.assertNotIn("ABC-98", page)  # not a Jira row
        self.assertIn("Sprint 5", page)
        self.assertIn('href="https://example.invalid/browse/ABC-1"', page)

    def test_empty_sections_are_omitted_in_order(self):
        conn = self.conn()
        conn.execute("DELETE FROM issues WHERE key IN ('ABC-2', 'ABC-5')")
        conn.commit()
        conn.close()
        order = self.sections(self.request("GET", "/")[1])
        expected = list(server.kanban().SECTION_ORDER)
        expected.remove("needs_refinement")
        expected.remove("blocked")
        self.assertEqual(order, expected)

    def add_issue(
        self, key, category, sprint_id, assignee=None, reporter=None, parent=None
    ):
        conn = self.conn()
        conn.execute(
            "INSERT INTO issues (source, kind, key, summary, status_category,"
            " labels, sprint_id, sprint_state, assignee, reporter, parent_key)"
            " VALUES ('jira', 'ticket', ?, 'x', ?, '[]', ?, 'active', ?, ?, ?)",
            (key, category, sprint_id, assignee, reporter, parent),
        )
        conn.commit()
        conn.close()

    def test_another_boards_active_sprint_is_left_out(self):
        self.add_issue("XYZ-1", "indeterminate", 6)  # sprint 6 is not configured
        self.assertNotIn("XYZ-1", self.request("GET", "/")[1])

    def test_my_issue_in_another_boards_sprint_is_kept(self):
        self.add_issue("XYZ-2", "indeterminate", 6, assignee="Pat Example")
        self.add_issue("XYZ-3", "indeterminate", 6, reporter="pat example")
        self.add_issue("XYZ-4", "indeterminate", 6, assignee="Someone Else")
        conn = self.conn()
        try:
            keys = {r["id"] for r in server.board_rows(conn, "Pat Example")}
            unset = {r["id"] for r in server.board_rows(conn, "")}
        finally:
            conn.close()
        self.assertLessEqual({"XYZ-2", "XYZ-3"}, keys)
        self.assertNotIn("XYZ-4", keys)
        self.assertFalse({"XYZ-2", "XYZ-3"} & unset)

    def test_ignored_issues_and_epic_children_leave_the_board(self):
        self.add_issue("ABC-60", "indeterminate", 5, parent="EPIC-9")
        self.add_issue("ABC-61", "indeterminate", 5)
        self.add_issue("ABC-62", "indeterminate", 5, parent="EPIC-8")
        self.add_issue("ABC-63", "indeterminate", 5, parent="ABC-60")  # a sub-task
        conn = self.conn()
        conn.executemany(
            "INSERT INTO ignores (source, item_key) VALUES ('jira', ?)",
            [("EPIC-9",), ("ABC-61",)],
        )
        conn.commit()
        conn.close()
        page = self.request("GET", "/")[1]
        lanes = "".join(
            re.findall(
                r'data-section="[a-z_]+"(?: hidden)?>(.*?)</section>', page, re.S
            )
        )
        self.assertNotIn('ref">ABC-60<', lanes)  # a child of the ignored epic
        self.assertNotIn('ref">ABC-61<', lanes)  # ignored itself
        self.assertNotIn('ref">ABC-63<', lanes)  # under the ignored epic, two down
        self.assertIn('ref">ABC-62<', lanes)
        self.assertIn("Ignored (2)", page)
        self.assertEqual(page.count('data-ov="unignore"'), 2)

    def test_unclassified_rows_get_their_own_last_lane(self):
        self.add_issue("ABC-50", "undefined", 5)
        page = self.request("GET", "/")[1]
        self.assertEqual(self.sections(page)[-1], "unmatched")
        lane = re.search(
            r'data-section="unmatched"(?: hidden)?>(.*?)</section>', page, re.S
        )
        assert lane is not None
        self.assertIn("Unclassified (1)", lane.group(1))
        self.assertIn('ref">ABC-50</span>', lane.group(1))

    def test_summary_is_escaped(self):
        conn = self.conn()
        conn.execute(
            "UPDATE issues SET summary = '<script>alert(1)</script>' WHERE key = 'ABC-1'"
        )
        conn.commit()
        conn.close()
        page = self.request("GET", "/")[1]
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertEqual(page.count("<script>"), 1)  # only the page's own

    def test_responses_carry_nosniff(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        for path in ("/", "/status", "/nope"):
            c.request("GET", path)
            resp = c.getresponse()
            resp.read()
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff", path)
        c.close()

    def test_unknown_path_is_404(self):
        self.assertEqual(self.request("GET", "/nope")[0], 404)
        self.assertEqual(self.request("POST", "/x")[0], 404)


class JiraDisabledTest(ServerCase):
    """`jira.enabled = false`: no Jira-only tab and no `jira.me` note."""

    JIRA_TABS = ('href="/epics"', 'href="/board"', 'href="/initiatives"',
                 'href="/waiting-on-me"', 'href="/waiting-on"')  # fmt: skip

    def setUp(self):
        super().setUp()
        p = Path(self.tmp.name) / "config.toml"
        p.write_text("[jira]\nenabled = false\n[github]\nenabled = false\n")
        self.httpd.app.cfg = config.load(p)

    def pages(self):
        hidden = server.views.hidden_tabs(self.httpd.app.cfg)
        paths = [*server.views.ROUTES, "/board", "/health"]
        out = {}
        for path in paths:
            if path in hidden:
                continue
            status, page = self.request("GET", path)
            self.assertEqual(status, 200, path)
            out[path] = page
        return out

    def test_no_jira_tab_and_no_me_note_on_any_page(self):
        for path, page in self.pages().items():
            nav = page[page.index("<nav>") : page.index("</nav>")]
            for tab in self.JIRA_TABS:
                self.assertNotIn(tab, nav, path)
            self.assertIn('href="/now"', nav, path)
            self.assertIn('href="/stale"', nav, path)
            self.assertNotIn("jira.me is not set", page, path)

    def test_a_hidden_tab_is_a_404_not_an_empty_page(self):
        for path in ("/initiatives", "/epics", "/board", "/needs"):
            self.assertEqual(self.request("GET", path)[0], 404, path)
        self.assertEqual(self.request("GET", "/now")[0], 200)

    def test_jira_enabled_serves_epics(self):
        self.httpd.app.cfg = self.cfg
        self.assertEqual(self.request("GET", "/epics")[0], 200)

    FLEET_TABS = ('href="/prs"', 'href="/issues"')

    def test_a_fleet_instance_drops_every_jira_tab_for_its_own(self):
        self.httpd.app.cfg["github"].update(enabled=True, scope="owner")
        nav = server.views.nav("/now", self.httpd.app.cfg)
        for tab in self.JIRA_TABS:
            self.assertNotIn(tab, nav)
        for tab in self.FLEET_TABS:
            self.assertIn(tab, nav)

    def test_a_fleet_instance_with_jira_keeps_epics_board_and_graph_only(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["github"].update(enabled=True, scope="owner")
        nav = server.views.nav("/now", cfg)
        for tab in self.JIRA_TABS[:3] + self.FLEET_TABS:
            self.assertIn(tab, nav)
        for tab in self.JIRA_TABS[3:]:
            self.assertNotIn(tab, nav)

    def test_jira_enabled_keeps_every_tab_and_the_note(self):
        nav = server.views.nav("/now", self.cfg)
        for tab in self.JIRA_TABS:
            self.assertIn(tab, nav)
        for tab in self.FLEET_TABS:
            self.assertNotIn(tab, nav)
        self.httpd.app.cfg = self.cfg
        self.assertIn("jira.me is not set", self.request("GET", "/now")[1])

    def test_the_initiatives_tab_renders_on_a_jira_instance(self):
        self.httpd.app.cfg = self.cfg
        status, page = self.request("GET", "/initiatives")
        self.assertEqual(status, 200)
        self.assertIn('href="/initiatives" aria-current=page', page)
        self.assertIn('<div id="epic-graph">', page)

    def test_the_initiatives_tab_reads_work_from_the_url(self):
        self.httpd.app.cfg = self.cfg
        status, page = self.request("GET", "/initiatives?work=NOPE-1")
        self.assertEqual(status, 200)
        self.assertIn("No epic NOPE-1 in the mirror.", page)
        self.assertNotIn('<svg class="eg-svg"', page)


class ConfigTest(unittest.TestCase):
    def test_unreadable_config_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(config.ConfigError) as ctx:
                config.load(d)  # a directory, not a file
            self.assertIn("cannot read", str(ctx.exception))

    def test_server_port_must_be_an_integer_port(self):
        base = (
            '[jira]\nsite = "x"\nboard_ids = []\n'
            '[jira.fields]\nsprint = "s"\nflagged = "f"\n'
        )
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            for bad in ('"8765"', "true", "0", "70000", "87.5"):
                p.write_text(base + f"[server]\nport = {bad}\n")
                with self.assertRaises(config.ConfigError, msg=bad) as ctx:
                    config.load(p)
                self.assertIn("server.port", str(ctx.exception))
            p.write_text(base + "[server]\nport = 9000\n")
            self.assertEqual(config.load(p)["server"]["port"], 9000)

    def test_server_hostname_must_be_a_localhost_name(self):
        base = (
            '[jira]\nsite = "x"\nboard_ids = []\n'
            '[jira.fields]\nsprint = "s"\nflagged = "f"\n'
        )
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            for bad in (
                '"evil.example"',
                '"localhost.evil.example"',
                '"a b.localhost"',
                '""',
                "1",
            ):
                p.write_text(base + f"[server]\nhostname = {bad}\n")
                with self.assertRaises(config.ConfigError, msg=bad) as ctx:
                    config.load(p)
                self.assertIn("server.hostname", str(ctx.exception))
            p.write_text(base + '[server]\nhostname = "tasks.localhost"\n')
            self.assertEqual(config.load(p)["server"]["hostname"], "tasks.localhost")

    def test_missing_config_keeps_its_message(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(config.ConfigError) as ctx:
                config.load(Path(d) / "absent.toml")
            self.assertIn("not found", str(ctx.exception))


class FaviconTest(unittest.TestCase):
    def test_page_links_a_well_formed_svg_icon(self) -> None:
        import xml.etree.ElementTree as ET
        from urllib.parse import unquote

        page = server.render_page("t", "", "", "x", False)
        self.assertIn(
            f'<link rel="icon" type="image/svg+xml" href="{server.FAVICON}">', page
        )
        # The href sits in a double-quoted attribute, and a raw `#` would end
        # the data URI at a fragment.
        self.assertNotIn('"', server.FAVICON)
        self.assertNotIn("#", server.FAVICON)
        prefix = "data:image/svg+xml,"
        self.assertTrue(server.FAVICON.startswith(prefix))
        svg = ET.fromstring(unquote(server.FAVICON[len(prefix) :]))
        self.assertEqual(svg.tag, "{http://www.w3.org/2000/svg}svg")


if __name__ == "__main__":
    unittest.main()
