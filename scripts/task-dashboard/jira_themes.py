"""The Jira adapter for the epic graph: initiatives as themes, their epics as
works, and the epics the mirror cannot place under any initiative.

themes.py states the model every adapter returns; this module fills it from a
views.Mirror. dev_docs/designs/2026-11-30-epic-blocking-graph.md ("Initiative
level" and "Semantics the builder must pin down") is the spec for what the
Jira levels hold. Each epic's blocking graph comes from epic_graph.build().

An epic is placed under an initiative by its own `parent_key`, when that
parent's type is Initiative. The sync's parent pass fetches each epic a
mirrored row names as its parent, and that epic's initiative. An epic still
known only as someone's parent (its view failed) has no parent of its own, so
it lands in `unattached` with every other epic whose initiative is unknown.
Ignored items stay in, flagged `ignored`, unlike views.epics(). A done or
canceled epic is left out, however recently it closed. Done children count
only inside `sync.done_window_days`, judged by `resolution_date` (else
`status_category_changed`); a done child with neither date is left out.

A theme's `section` is the overview heading it sits under: the name of its
Jira space when `[initiatives] spaces` lists that space, "Other spaces" when
it lists others, and None when it lists none. The model's `sections` lists
those headings in the order the overview draws them.
"""

from datetime import datetime, timedelta
from typing import Any

import epic_graph
import score
import themes
import views

EPIC = "Epic"
INITIATIVE = "Initiative"
TRACKER = "jira"
OTHER_SPACES = "Other spaces"
# What a theme and its works are called, and the catch-all theme's words.
THEME_LABEL = "initiative"
WORK_LABEL = "epic"
UNATTACHED = "No initiative"
UNATTACHED_NOTE = "epics the mirror places under no initiative"


def build(m: views.Mirror) -> dict[str, Any]:
    window_days = int(m.cfg["sync"]["done_window_days"])
    since = m.now - timedelta(days=window_days)

    refs = _parent_refs(m)
    children: dict[str, list[dict[str, Any]]] = {}
    for issue in m.issues.values():
        if issue.get("parent_key"):
            children.setdefault(issue["parent_key"], []).append(issue)

    epic_keys = {k for k, i in m.issues.items() if views.issue_type(i) == EPIC}
    epic_keys |= {k for k, r in refs.items() if r["type"] == EPIC}
    initiative_keys = {
        k for k, i in m.issues.items() if views.issue_type(i) == INITIATIVE
    }
    initiative_keys |= {k for k, r in refs.items() if r["type"] == INITIATIVE}

    epic_of = {
        key: issue["parent_key"]
        for key, issue in m.issues.items()
        if issue.get("parent_key") in epic_keys
    }
    initiative_of: dict[str, str] = {}
    for key in epic_keys:
        parent = (m.issues.get(key) or {}).get("parent_key")
        if parent in initiative_keys:
            initiative_of[key] = parent

    summaries = {
        key: _epic_summary(m, key, refs, children.get(key, []), since)
        for key in epic_keys
        if not _is_done_epic(m, key, refs)
    }
    for key, s in summaries.items():
        s["waits_on"] = _waits_on(m, key, children.get(key, []), epic_of, initiative_of)

    out = []
    for key in sorted(initiative_keys):
        works = [
            summaries[e]
            for e, i in initiative_of.items()
            if i == key and e in summaries
        ]
        out.append(
            {
                **_head(m, key, refs),
                "section": _section(m.cfg["initiatives"], key),
                "theme_label": THEME_LABEL,
                "work_label": WORK_LABEL,
                "works": themes.by_open_work(works),
            }
        )
    unattached = [s for k, s in summaries.items() if k not in initiative_of]
    return {
        "done_window_days": window_days,
        "sections": _sections(m.cfg["initiatives"]),
        "theme_label": THEME_LABEL,
        "themes": out,
        "unattached": {
            "summary": UNATTACHED,
            "note": UNATTACHED_NOTE,
            "work_label": WORK_LABEL,
            "count": len(unattached),
            "works": themes.by_open_work(unattached),
        },
    }


def _sections(cfg: dict[str, Any]) -> list[str]:
    """The overview's headings in order: each configured space, then "Other
    spaces"; none when no space is configured."""
    order = list(dict.fromkeys(cfg["spaces"]))
    if not order:
        return []
    return [cfg["space_names"].get(s, s) for s in order] + [OTHER_SPACES]


def _section(cfg: dict[str, Any], key: str) -> "str | None":
    spaces = cfg["spaces"]
    if not spaces:
        return None
    space = key.split("-")[0]
    if space not in spaces:
        return OTHER_SPACES
    return cfg["space_names"].get(space, space)


def _parent_refs(m: views.Mirror) -> dict[str, dict[str, Any]]:
    """Every parent a mirrored child names but the mirror holds no row for,
    with the type, summary, status and priority its children's raw `parent`
    field carries."""
    refs: dict[str, dict[str, Any]] = {}
    for issue in m.issues.values():
        key = issue.get("parent_key")
        if not key or key in m.issues or key in refs:
            continue
        parent = views._raw_fields(issue).get("parent")
        fields = parent.get("fields") if isinstance(parent, dict) else None
        fields = fields if isinstance(fields, dict) else {}
        status = fields.get("status")
        status = status if isinstance(status, dict) else {}
        refs[key] = {
            "type": _name(fields.get("issuetype")),
            "summary": fields.get("summary"),
            "status": _name(status),
            "status_category": _name(status.get("statusCategory"), "key"),
            "priority": _name(fields.get("priority")),
        }
    return refs


def _name(value: Any, field: str = "name") -> "str | None":
    found = value.get(field) if isinstance(value, dict) else None
    return found if isinstance(found, str) and found else None


def _url(m: views.Mirror, key: str) -> str:
    return f"https://{m.cfg['jira']['site']}/browse/{key}"


def _head(m: views.Mirror, key: str, refs: dict[str, dict[str, Any]]) -> dict:
    row = m.issues.get(key)
    if row is None:
        ref = refs[key]
        return {
            "key": key,
            "url": _url(m, key),
            "ref": key,
            "tracker": TRACKER,
            "summary": ref["summary"],
            "status": ref["status"],
            "status_category": ref["status_category"],
            "priority": ref["priority"],
            "mirrored": False,
            "ignored": key in m.ignored,
        }
    return {
        "key": key,
        "url": _url(m, key),
        "ref": key,
        "tracker": TRACKER,
        "summary": row.get("summary"),
        "status": row.get("status_name"),
        "status_category": row.get("status_category"),
        "priority": row.get("priority"),
        "mirrored": True,
        "ignored": m.is_ignored(row),
    }


def _is_done_epic(m: views.Mirror, key: str, refs: dict[str, dict[str, Any]]) -> bool:
    row = m.issues.get(key)
    category = (row if row is not None else refs[key])["status_category"]
    return score.is_done(category)


def _in_window(issue: dict[str, Any], since: datetime) -> bool:
    when = score.parse_ts(issue.get("resolution_date")) or score.parse_ts(
        issue.get("status_category_changed")
    )
    return when is not None and when >= since


def _epic_summary(
    m: views.Mirror,
    key: str,
    refs: dict[str, dict[str, Any]],
    kids: list[dict[str, Any]],
    since: datetime,
) -> dict[str, Any]:
    tasks = []
    edges: list[tuple[str, str]] = []
    outside: dict[str, dict[str, Any]] = {}
    for kid in kids:
        done = score.is_done(kid["status_category"])
        if done and not _in_window(kid, since):
            continue
        signals = [s for s in m.blocked[kid["key"]][1] if s != "link"]
        tasks.append(
            {
                "key": kid["key"],
                "summary": kid.get("summary"),
                "status": kid.get("status_name"),
                "status_category": kid.get("status_category"),
                "priority": kid.get("priority"),
                "points": views.story_points(kid),
                "ignored": m.is_ignored(kid),
                "blocked_by_signals": bool(signals),
                "url": _url(m, kid["key"]),
                "ref": kid["key"],
                **_card_facts(kid),
            }
        )
        if done:
            continue
        for link in m.links.get(kid["key"], []):
            blocker = link["linked_key"]
            if blocker not in score.unresolved_blockers([link]):
                continue
            edges.append((blocker, kid["key"]))
            row = m.issues.get(blocker) or {}
            outside[blocker] = {
                "summary": row.get("summary"),
                "status": link.get("linked_status_name"),
                "status_category": link.get("linked_status_category"),
                "priority": row.get("priority"),
                "url": _url(m, blocker),
                "ref": blocker,
                **_card_facts(row),
            }
    graph = epic_graph.build(tasks, edges, outside)
    by_category = {"new": 0, "indeterminate": 0, "done": 0}
    for t in tasks:
        cat = (t["status_category"] or "new").lower()
        by_category[cat if cat in by_category else "new"] += 1
    counts = graph["counts"]
    return {
        **_head(m, key, refs),
        "kind_label": WORK_LABEL,
        "lane": None,
        "next": None,
        "last_activity": _last_activity(m.issues.get(key), kids),
        "total": len(tasks),
        "done": by_category["done"],
        "doing": by_category["indeterminate"],
        "to_do": by_category["new"],
        "open": counts["open"],
        "ready": counts[epic_graph.READY],
        "in_progress": counts[epic_graph.IN_PROGRESS],
        "blocked": counts[epic_graph.BLOCKED],
        "chain_depth": graph["chain_depth"],
        "cyclic": graph["cyclic"],
        "graph": graph,
    }


def _last_activity(
    row: "dict[str, Any] | None", kids: list[dict[str, Any]]
) -> "str | None":
    """The newest `updated` of the epic and its children, as stored."""
    stamps = [r.get("updated") for r in [row or {}, *kids]]
    dated = [(t, score.parse_ts(t)) for t in stamps]
    known = [(at, t) for t, at in dated if at is not None]
    return max(known)[1] if known else None


def _card_facts(row: dict[str, Any]) -> dict[str, Any]:
    """What a task's hover card shows beyond the graph's own fields; empty
    for an outside blocker the mirror holds no row for."""
    return {
        "issue_type": views.issue_type(row),
        "assignee": row.get("assignee"),
        "labels": score.labels_of(row),
        "due_date": row.get("due_date"),
        "created": row.get("created"),
        "updated": row.get("updated"),
        "description": views.description(row),
    }


def _waits_on(
    m: views.Mirror,
    epic: str,
    kids: list[dict[str, Any]],
    epic_of: dict[str, str],
    initiative_of: dict[str, str],
) -> list[dict[str, Any]]:
    """Other epics of the same initiative holding an open blocker of an open
    item in this one, each with the blocking items. A Jira key is its own
    ref, so `epic_ref` and `item_refs` repeat the keys."""
    initiative = initiative_of.get(epic)
    if initiative is None:
        return []
    found: dict[str, set[str]] = {}
    for kid in kids:
        if score.is_done(kid["status_category"]):
            continue
        for blocker in score.unresolved_blockers(m.links.get(kid["key"], [])):
            other = epic_of.get(blocker)
            if other and other != epic and initiative_of.get(other) == initiative:
                found.setdefault(other, set()).add(blocker)
    return [
        {
            "epic": e,
            "items": sorted(found[e]),
            "epic_ref": e,
            "item_refs": sorted(found[e]),
        }
        for e in sorted(found)
    ]
