"""The Linear adapter for the Workstreams page: each open Linear project a
work, all under one theme, and the project's mirrored issues as its graph.

themes.py states the model every adapter returns; this module fills it from
the `linear:` rows the `workstreams` sync step writes (workstreams.py) and
the Linear issues linear_issues.py mirrors. It is shaped as
workstream_github.py is. dev_docs/designs/2026-12-03-unified-workstreams-
view.md ("Three levels, one adapter per tracker", its Linear column, and
"Pull requests on the graph") is the spec, less the project's Linear
initiative, which the mirror does not hold (#1680): every project sits under
one "No initiative" theme in the "Linear" section.

A WORK is one `linear:` workstream. Its `lane`, `next` and the rest are
workstreams.work_fields', as the GitHub adapter's are; `progress` is the
project's percent done, the line under its bar.

Its NODES are the mirrored Linear issues whose `project_id` is the project,
through epic_graph.build(), with an edge from each key in an issue's
`blocked_by`. A node's width is its Linear `estimate`, else the fixed width.
A blocker in no node of the work is an outside stub, named from its mirrored
row when there is one, else by its key. The mirror holds only open issues
(linear_issues.py: backlog, unstarted and started), so a graph has no done
node, and every Linear card carries a `note` saying its graph shows the open
issues the mirror holds.

Its BAR comes from the project's `progress` (0..1), which counts what is
done; the mirror counts what is open. `total` is the open issues scaled up
by that share, so `done` is the done part of the bar: 3 open issues at 40%
is a bar of 5, 2 of them done. A project with no open issue in the mirror
has an empty bar and says so ("no tasks yet"), its percent still beneath.
`unplaced` is 0: Linear's progress is no issue count, so nothing says how
many issues the graph could not place.

Its open PR members (the PRs naming a Linear key of the project, which is
what makes them members: workstreams.build) mark each node whose key they
name, through workstream_prs.mark. The keys are read again from the PR's
title and branch, so a PR naming two of the project's issues marks both,
though its member row records only the first. A PR naming no node of the
work, because the issue it names is not in the mirror (a triage issue, or
one past the mirror's last read), is a node of its own, as a GitHub PR
closing no node issue is. `waits_on` lists the other projects holding an
open blocker of an open issue in this one.

A work is `ignored` when the overlay ignores it under the Workstreams card's
own (workstream, id) item, which is what its ignore control writes; the
theme, under (linear, its key); a node, as Now ignores its ticket: (linear,
its key).
"""

import sqlite3
from datetime import datetime
from typing import Any

import epic_graph
import github_fleet
import linear_api
import linear_issues
import overlay
import themes
import workstream_prs
import workstreams

TRACKER = "linear"
SECTION = "Linear"
THEME_KEY = "linear:none"
THEME_LABEL = "initiative"
KIND_LABEL = "project"
SOURCE = "linear"
# What every Linear card says of its graph: the mirror's limit, plainly.
NOTE = "the graph shows open issues from the mirror; done issues are not in it"
# A Linear state type as the graph's status category; the mirror holds no
# done one today, but a done issue is never open.
_CATEGORY = {"started": "indeterminate", "completed": "done", "canceled": "done"}
# Linear's priority label as the priority name the page colours
# (score.jira_priority); "No priority" has none.
PRIORITY = {"Urgent": "Highest", "High": "High", "Medium": "Medium", "Low": "Low"}
_VIA = "linear:"


def build(
    conn: sqlite3.Connection, cfg: dict[str, Any], now: datetime
) -> dict[str, Any]:
    """The model (themes.py) of every open Linear project the last
    `workstreams` sync wrote: one theme, or none when there is no project."""
    ignored = overlay.load(conn).ignored
    cards = [
        c for c in workstreams.shown_cards(conn, cfg, now) if c.ws["source"] == SOURCE
    ]
    issues = {str(r["key"]): r for r in _rows(conn) if r.get("key")}
    nodes_of = {c.id: _issues_of(c, issues) for c in cards}
    work_of = {key: ws for ws, keys in nodes_of.items() for key in keys}
    title_of = {c.id: c.ws.get("title") or c.id for c in cards}
    ready = workstream_prs.readiness(conn, cfg)
    pr_items = {
        i["key"]: i for i in workstreams.mirror_items(conn) if i["kind"] == "pr"
    }
    works = []
    for c in cards:
        prs_of, loose = _pr_members(c, nodes_of[c.id], pr_items, ready)
        work = _work(c, nodes_of[c.id], issues, ignored, prs_of, loose)
        work["waits_on"] = _waits_on(c.id, nodes_of[c.id], issues, work_of, title_of)
        works.append(work)
    out = []
    if works:
        out.append(
            {
                "key": THEME_KEY,
                "ref": SECTION,
                "url": None,
                "tracker": TRACKER,
                "summary": "No initiative",
                "status": None,
                "status_category": None,
                "priority": None,
                "mirrored": False,
                "ignored": (TRACKER, THEME_KEY) in ignored,
                "section": SECTION,
                "theme_label": THEME_LABEL,
                "work_label": KIND_LABEL,
                "works": themes.by_open_work(works),
            }
        )
    return {
        "done_window_days": int(cfg["sync"]["done_window_days"]),
        "sections": [SECTION] if out else [],
        "theme_label": THEME_LABEL,
        "themes": out,
        "unattached": {
            "summary": "No initiative",
            "note": "",
            "work_label": KIND_LABEL,
            "count": 0,
            "works": [],
        },
    }


def project_id(c: workstreams.Card) -> str:
    """The Linear project id of a `linear:` workstream's card."""
    return c.id.removeprefix(_VIA)


def _rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every mirrored Linear issue, as linear_api's issue dict."""
    return [
        workstreams._loads(raw)
        for (raw,) in conn.execute(
            "SELECT raw_json FROM issues WHERE source = ? AND kind = ? ORDER BY key",
            (linear_issues.SOURCE, linear_issues.KIND),
        )
    ]


def _issues_of(c: workstreams.Card, issues: dict[str, dict]) -> list[str]:
    """The keys of the mirrored issues in the card's project."""
    pid = project_id(c)
    return sorted(k for k, r in issues.items() if r.get("project_id") == pid)


def _named_keys(item: dict[str, Any], via: str, teams: "set[str]") -> "set[str]":
    """The Linear keys a PR names: those in its title and branch, as
    workstreams.build reads them, plus the one its member row records."""
    text = f"{item.get('title') or ''} {item.get('head_ref') or ''}"
    keys = set(linear_api.keys_in(text, teams))
    if via.startswith(_VIA):
        keys.add(via.removeprefix(_VIA))
    return keys


def _pr_members(
    c: workstreams.Card,
    keys: list[str],
    pr_items: dict[str, dict],
    ready: dict[str, str],
) -> "tuple[dict[str, list[dict]], list[dict]]":
    """The work's open PR members as (node key -> the PRs naming that node's
    key, the PRs naming none), each named from its mirror item."""
    held = set(keys)
    teams = {str(t) for t in c.ws.get("teams") or []}
    prs_of: dict[str, list[dict]] = {}
    loose = []
    for m in c.members:
        if m["kind"] != "pr" or not m["is_open"]:
            continue
        item = pr_items.get(m["item_key"]) or {"key": m["item_key"]}
        other = workstream_prs.READINESS["other"]
        pr = workstream_prs.card(item, ready.get(m["item_key"], other))
        targets = sorted(_named_keys(item, str(m.get("via") or ""), teams) & held)
        for k in targets:
            prs_of.setdefault(k, []).append(pr)
        if not targets:
            loose.append(pr)
    return prs_of, sorted(loose, key=lambda p: p["ref"])


def _points(row: dict[str, Any]) -> "int | float | None":
    """The Linear estimate, the box's width as a Jira task's story points."""
    est = row.get("estimate")
    if isinstance(est, (int, float)) and not isinstance(est, bool) and est > 0:
        return est
    return None


def _task(key: str, row: dict[str, Any], ignored: "set[tuple[str, str]]") -> dict:
    return {
        "key": key,
        "summary": row.get("title"),
        "status": row.get("state") or "open",
        "status_category": _CATEGORY.get(str(row.get("state_type") or ""), "new"),
        "priority": PRIORITY.get(str(row.get("priority_label") or "")),
        "points": _points(row),
        "ignored": (TRACKER, key) in ignored,
        "blocked_by_signals": False,
        "url": row.get("url"),
        "ref": key,
        "issue_type": "issue",
        "assignee": row.get("assignee"),
        "labels": [str(x) for x in row.get("labels") or []],
        "due_date": row.get("due"),
        "created": row.get("created"),
        "updated": row.get("updated"),
        "description": None,
    }


def _bar(progress: Any, still_open: int) -> "tuple[int, int]":
    """(total, done) of a bar whose open part is `still_open` and whose done
    share is the project's `progress`; (0, 0) when there is nothing open."""
    share = min(max(float(progress or 0), 0.0), 1.0)
    if not still_open or share >= 1:
        return 0, 0
    total = max(still_open, round(still_open / (1 - share)))
    return total, total - still_open


def _work(
    c: workstreams.Card,
    keys: list[str],
    issues: dict[str, dict],
    ignored: "set[tuple[str, str]]",
    prs_of: "dict[str, list[dict]] | None" = None,
    loose: "list[dict] | None" = None,
) -> dict[str, Any]:
    tasks = [_task(k, issues[k], ignored) for k in keys]
    workstream_prs.mark(tasks, prs_of or {})
    doing = sum(1 for t in tasks if t["status_category"] == "indeterminate")
    still_open = sum(1 for t in tasks if t["status_category"] != "done")
    tasks += [
        workstream_prs.pr_task(p, (github_fleet.SOURCE, p["url"]) in ignored)
        for p in loose or []
    ]
    edges: list[tuple[str, str]] = []
    outside: dict[str, dict[str, Any]] = {}
    held = set(keys)
    for k in keys:
        for blocker in issues[k].get("blocked_by") or []:
            edges.append((blocker, k))
            if blocker in held or blocker in outside:
                continue
            row = issues.get(blocker)
            outside[blocker] = (
                _task(blocker, row, ignored)
                if row
                else {"url": None, "ref": blocker, "status": "open"}
            )
    graph = epic_graph.build(tasks, edges, outside)
    counts = graph["counts"]
    ws = c.ws
    total, done = _bar(ws.get("progress"), still_open)
    return {
        "key": c.id,
        "ref": workstreams.ref(ws),
        "url": ws.get("url"),
        "tracker": TRACKER,
        "summary": ws.get("title"),
        "status": ws.get("status"),
        "status_category": None,
        "priority": None,
        "mirrored": True,
        "ignored": (workstreams.KIND, c.id) in ignored,
        "kind_label": KIND_LABEL,
        **workstreams.work_fields(c),
        "progress": workstreams.progress_text(c),
        "note": NOTE,
        "total": total,
        "done": done,
        "doing": doing if total else 0,
        "to_do": max(0, still_open - doing) if total else 0,
        "open": counts["open"],
        "unplaced": 0,
        "ready": counts[epic_graph.READY],
        "in_progress": counts[epic_graph.IN_PROGRESS],
        "blocked": counts[epic_graph.BLOCKED],
        "chain_depth": graph["chain_depth"],
        "cyclic": graph["cyclic"],
        "graph": graph,
    }


def _waits_on(
    ws: str,
    keys: list[str],
    issues: dict[str, dict],
    work_of: dict[str, str],
    title_of: dict[str, str],
) -> list[dict[str, Any]]:
    """The other projects holding an open blocker of an open issue in this
    one, each with the blocking issues; `epic_ref` and `item_refs` are what a
    page prints for them, the project's name and each issue's key."""
    found: dict[str, set[str]] = {}
    for k in keys:
        for blocker in issues[k].get("blocked_by") or []:
            other = work_of.get(blocker)
            if other and other != ws:
                found.setdefault(other, set()).add(blocker)
    return [
        {
            "epic": other,
            "items": sorted(found[other]),
            "epic_ref": title_of[other],
            "item_refs": sorted(found[other]),
        }
        for other in sorted(found)
    ]
