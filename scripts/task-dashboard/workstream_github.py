"""The GitHub adapter for the epic graph: repos as themes, their milestones and
proposed design docs as works, and each work's open issues as its graph.

themes.py states the model every adapter returns; this module fills it from
the rows the `workstreams` sync step writes (workstreams.py) and the mirror's
open GitHub issues. dev_docs/designs/2026-12-03-unified-workstreams-view.md
("Three levels, one adapter per tracker", its GitHub column, and "Card
counts") is the spec. It lives apart from workstreams.py because views
imports that module at load time and epic_graph_view imports views.

A THEME is a repo holding at least one `ms:` or `design:` workstream, under
the "GitHub" section. Its key is `repo:<owner>/<name>`, prefixed as the
workstream ids are, so no Jira key can collide with it.

A WORK is one such workstream. Its `lane`, `next`, `todo`, `last_activity`,
`designs`, `filters` and overlay `item` are workstreams.work_fields' (the
lane rules, the stall rule and the next action). A
milestone's `done` and `total` are its row's (the milestone's closed and open
issue counts); a design doc's are its members', as its card counts them.

Its NODES are its open issue members, through epic_graph.build(), with an
edge from each key in an issue's `blocked_by_keys` (github_fleet.py). A
blocker the work does not hold is an outside stub, named from its mirrored
row when there is one, else from its URL. The mirror holds no closed GitHub
issue, so a graph has no done node; `unplaced` counts the open issues a
milestone's row has that its graph could not place (outside `github.orgs`,
or past the mirror's cap). An open PR member marks each node issue it
closes (workstream_prs.mark: the in-progress tint, and the PR in the hover
card); one that closes no node issue in the work is a node of its own, so a
milestone PR whose issue the mirror does not hold, or a PR a design doc
names, still shows. `waits_on` lists the repo's other works holding an
open blocker of an open issue in this one, as the Jira adapter lists sibling
epics.

A theme or work is `ignored` when the overlay ignores it under its tracker,
or, for a work, under the Workstreams card's own (workstream, id) item, so an
ignore made on the lane card still holds. A node is ignored as the Issues tab
ignores its issue: (github, URL).
"""

import re
import sqlite3
from datetime import datetime
from typing import Any

import epic_graph
import github_fleet
import overlay
import score
import themes
import workstream_prs
import workstreams

TRACKER = "github"
SECTION = "GitHub"
THEME_LABEL = "repo"
KIND_LABELS = {"milestone": "milestone", "design": "design doc"}
# A theme's works are called this when they are not all milestones.
MIXED_LABEL = "workstream"
SOURCES = tuple(KIND_LABELS)
# A prio: label as the priority name the page colours (score.jira_priority).
PRIORITY = {"prio:0": "Highest", "prio:1": "High", "prio:2": "Medium", "prio:3": "Low"}
_EST = re.compile(r"est:(\d+)$")
_ISSUE_URL = re.compile(r"https://github\.com/([^/]+/[^/]+)/(?:issues|pull)/(\d+)")


def theme_key(repo: str) -> str:
    return f"repo:{repo}"


def build(
    conn: sqlite3.Connection, cfg: dict[str, Any], now: datetime
) -> dict[str, Any]:
    """The model (themes.py) of every GitHub milestone and proposed design
    doc the last `workstreams` sync wrote. Empty when that step has never
    succeeded or the fleet's GitHub read is off."""
    ignored = overlay.load(conn).ignored
    cards = [
        c for c in workstreams.shown_cards(conn, cfg, now) if c.ws["source"] in SOURCES
    ]
    issues = {
        str(r.get("key") or r.get("url")): r
        for r in _rows(conn)
        if r.get("key") or r.get("url")
    }
    nodes_of = {c.id: _open_issues(c, issues) for c in cards}
    # An issue can be in more than one work (two design docs naming it), so
    # each key maps to every work holding it.
    work_of: dict[str, list[str]] = {}
    for ws, keys in nodes_of.items():
        for key in keys:
            work_of.setdefault(key, []).append(ws)
    ready = workstream_prs.readiness(conn, cfg)
    pr_items = {
        i["key"]: i for i in workstreams.mirror_items(conn) if i["kind"] == "pr"
    }
    key_of = {(r.get("repo"), r.get("number")): k for k, r in issues.items()}
    repo_of = {c.id: c.ws.get("repo") for c in cards}
    title_of = {c.id: c.ws.get("title") or c.id for c in cards}

    by_repo: dict[str, list[dict[str, Any]]] = {}
    for c in cards:
        prs_of, loose = _pr_members(c, nodes_of[c.id], pr_items, ready, key_of)
        work = _work(c, nodes_of[c.id], issues, ignored, prs_of, loose)
        work["waits_on"] = _waits_on(
            c.id, nodes_of[c.id], issues, work_of, repo_of, title_of
        )
        by_repo.setdefault(str(c.ws.get("repo") or ""), []).append(work)

    out = []
    for repo in sorted(by_repo):
        works = by_repo[repo]
        key = theme_key(repo)
        kinds = {w["kind_label"] for w in works}
        out.append(
            {
                "key": key,
                "ref": repo,
                "url": f"https://github.com/{repo}",
                "tracker": TRACKER,
                "summary": repo,
                "status": None,
                "status_category": None,
                "priority": None,
                "mirrored": True,
                "ignored": (TRACKER, key) in ignored,
                "section": SECTION,
                "theme_label": THEME_LABEL,
                "work_label": kinds.pop() if len(kinds) == 1 else MIXED_LABEL,
                "works": themes.by_open_work(works),
            }
        )
    return {
        "done_window_days": int(cfg["sync"]["done_window_days"]),
        "sections": [SECTION] if out else [],
        "theme_label": THEME_LABEL,
        "themes": out,
        "unattached": {
            "summary": "No repo",
            "note": "every milestone and design doc has a repo",
            "work_label": MIXED_LABEL,
            "count": 0,
            "works": [],
        },
    }


def find_work(
    model: dict[str, Any], key: str
) -> "tuple[dict[str, Any], dict[str, Any]] | None":
    """The work with `key` and the theme holding it, or None."""
    for theme in model["themes"]:
        for work in theme["works"]:
            if work["key"] == key:
                return theme, work
    return None


def _rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        workstreams._loads(raw)
        for (raw,) in conn.execute(
            "SELECT raw_json FROM issues WHERE source = ? AND kind = 'issue'"
            " ORDER BY key",
            (github_fleet.SOURCE,),
        )
    ]


def _open_issues(c: workstreams.Card, issues: dict[str, dict]) -> list[str]:
    """The keys of the work's open issue members the mirror holds."""
    return sorted(
        m["item_key"]
        for m in c.members
        if m["kind"] == "issue" and m["is_open"] and m["item_key"] in issues
    )


def _pr_members(
    c: workstreams.Card,
    keys: list[str],
    pr_items: dict[str, dict],
    ready: dict[str, str],
    key_of: dict[tuple[Any, Any], str],
) -> "tuple[dict[str, list[dict]], list[dict]]":
    """The work's open PR members as (node key -> the PRs closing that node
    issue, the PRs closing none), each named from its mirror item."""
    held = set(keys)
    prs_of: dict[str, list[dict]] = {}
    loose = []
    for m in c.members:
        if m["kind"] != "pr" or not m["is_open"]:
            continue
        item = pr_items.get(m["item_key"]) or {"key": m["item_key"]}
        other = workstream_prs.READINESS["other"]
        pr = workstream_prs.card(item, ready.get(m["item_key"], other))
        closes = {
            key_of.get((i.get("repo"), i.get("number")))
            for i in item.get("closes") or []
        }
        targets = sorted(k for k in closes & held if k)
        for k in targets:
            prs_of.setdefault(k, []).append(pr)
        if not targets:
            loose.append(pr)
    return prs_of, sorted(loose, key=lambda p: p["ref"])


def _ref(url: str, row: "dict[str, Any] | None" = None) -> str:
    """`owner/repo#N`, from the mirrored row, else the URL; the URL when
    neither names one."""
    if row and row.get("repo") and row.get("number") is not None:
        return f"{row['repo']}#{row['number']}"
    m = _ISSUE_URL.match(url)
    return f"{m.group(1)}#{m.group(2)}" if m else url


def _status(labels: list[str]) -> "tuple[str, str]":
    """(status, status_category): the issue's status: rung, else "open"; a
    started rung is in progress, anything else not yet started."""
    rung = next((lb for lb in labels if lb.startswith("status:")), None)
    started = bool(workstreams.STARTED_LABELS & set(labels))
    return (rung or "open", "indeterminate" if started else "new")


def _points(labels: list[str]) -> "int | None":
    """An `est:N` label's N, the box's width as a Jira task's story points."""
    for lb in labels:
        m = _EST.match(lb)
        if m:
            return int(m.group(1))
    return None


def _task(key: str, row: dict[str, Any], ignored: "set[tuple[str, str]]") -> dict:
    labels = score.labels_of(row)
    status, category = _status(labels)
    return {
        "key": key,
        "summary": row.get("title"),
        "status": status,
        "status_category": category,
        "priority": PRIORITY.get(score.prio_of(labels) or ""),
        "points": _points(labels),
        "ignored": (github_fleet.SOURCE, key) in ignored,
        "blocked_by_signals": any(lb.lower() == "blocked" for lb in labels),
        "url": row.get("url") or key,
        "ref": _ref(key, row),
        "issue_type": "issue",
        "assignee": None,
        "labels": labels,
        "due_date": None,
        "created": row.get("created"),
        "updated": row.get("updated"),
        "description": None,
    }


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
    tasks += [
        workstream_prs.pr_task(p, (github_fleet.SOURCE, p["url"]) in ignored)
        for p in loose or []
    ]
    edges: list[tuple[str, str]] = []
    outside: dict[str, dict[str, Any]] = {}
    held = set(keys)
    for k in keys:
        for blocker in issues[k].get("blocked_by_keys") or []:
            edges.append((blocker, k))
            if blocker in held or blocker in outside:
                continue
            row = issues.get(blocker)
            outside[blocker] = (
                _task(blocker, row, ignored)
                if row
                else {"url": blocker, "ref": _ref(blocker), "status": "open"}
            )
    graph = epic_graph.build(tasks, edges, outside)
    counts = graph["counts"]
    ws = c.ws
    done, total = int(c.done or 0), int(c.total or 0)
    doing = sum(1 for t in tasks if t["status_category"] == "indeterminate")
    still_open = max(0, total - done)
    unplaced = max(0, still_open - len(keys)) if ws["source"] == "milestone" else 0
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
        "ignored": (TRACKER, c.id) in ignored or (workstreams.KIND, c.id) in ignored,
        "kind_label": KIND_LABELS[ws["source"]],
        **workstreams.work_fields(c),
        "total": total,
        "done": done,
        "doing": min(doing, still_open),
        "to_do": max(0, still_open - doing),
        "open": counts["open"],
        "unplaced": unplaced,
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
    work_of: dict[str, list[str]],
    repo_of: dict[str, Any],
    title_of: dict[str, str],
) -> list[dict[str, Any]]:
    """The repo's other works holding an open blocker of an open issue in
    this one, each with the blocking issues; `epic_ref` and `item_refs` are
    what a page prints for them, the work's title and each issue's ref."""
    found: dict[str, set[str]] = {}
    for k in keys:
        for blocker in issues[k].get("blocked_by_keys") or []:
            for other in work_of.get(blocker, []):
                if other != ws and repo_of.get(other) == repo_of.get(ws):
                    found.setdefault(other, set()).add(blocker)
    return [
        {
            "epic": other,
            "items": sorted(found[other]),
            "epic_ref": title_of[other],
            "item_refs": [_ref(b, issues.get(b)) for b in sorted(found[other])],
        }
        for other in sorted(found)
    ]
