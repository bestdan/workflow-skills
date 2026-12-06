"""The Linear adapter for the Workstreams page, until Linear has a graph: each
open Linear project a work with no nodes, all under one theme.

themes.py states the model every adapter returns; this module fills it from
the `linear:` rows the `workstreams` sync step writes (workstreams.py).
dev_docs/designs/2026-12-03-unified-workstreams-view.md ("Three levels, one
adapter per tracker", its Linear column) is the spec, less what the mirror
does not hold yet: a project's issues (#1678) and its Linear initiative
(#1680). Until then every project sits under one "No initiative" theme in
the "Linear" section, and its card has no graph: its bar is empty, its
`progress` is the project's percent done, and its title links to the project
in Linear.

A work's `lane`, `next` and the rest are workstreams.work_fields', as the
GitHub adapter's are. A work is `ignored` when the overlay ignores it under
the Workstreams card's own (workstream, id) item, which is what its ignore
control writes; the theme, under (linear, its key).
"""

import sqlite3
from datetime import datetime
from typing import Any

import epic_graph
import overlay
import themes
import workstreams

TRACKER = "linear"
SECTION = "Linear"
THEME_KEY = "linear:none"
THEME_LABEL = "initiative"
KIND_LABEL = "project"
SOURCE = "linear"


def build(
    conn: sqlite3.Connection, cfg: dict[str, Any], now: datetime
) -> dict[str, Any]:
    """The model (themes.py) of every open Linear project the last
    `workstreams` sync wrote: one theme, or none when there is no project."""
    ignored = overlay.load(conn).ignored
    works = [
        _work(c, ignored)
        for c in workstreams.shown_cards(conn, cfg, now)
        if c.ws["source"] == SOURCE
    ]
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


def _work(c: workstreams.Card, ignored: "set[tuple[str, str]]") -> dict[str, Any]:
    ws = c.ws
    graph = epic_graph.build([], [], {})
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
        "total": 0,
        "done": 0,
        "doing": 0,
        "to_do": 0,
        "open": 0,
        "unplaced": 0,
        "ready": 0,
        "in_progress": 0,
        "blocked": 0,
        "chain_depth": 0,
        "cyclic": False,
        "graph": graph,
        "waits_on": [],
    }
