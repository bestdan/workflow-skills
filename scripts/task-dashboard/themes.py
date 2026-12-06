"""The tracker-neutral half of the epic graph's model: what every adapter
returns, and the ordering and selection the page and the agent view apply to
it.

dev_docs/designs/2026-12-03-unified-workstreams-view.md ("Three levels, one
adapter per tracker") is the spec. An adapter (jira_themes.py) returns:

    {themes: [{key, ref, summary, status, priority, url, tracker, section,
               work_label, ignored, works: [work]}],
     unattached: {summary, note, work_label, count, works: [work]},
     sections: [heading],
     done_window_days}

A theme is the top level (a Jira initiative); a work is one body of work
under it (a Jira epic) carrying its task counts and blocking graph, and
`key, ref, url, tracker, kind_label` of its own; every node of that graph
carries its own `url` and `ref` (epic_graph.CARD_FIELDS). `ref` is the short
name a page shows and `url` where it links; the key need not be either.
`unattached` holds the works no theme holds, drawn as one more theme titled
by its `summary`. `section` is the overview heading a theme sits under, and
`sections` orders those headings; a theme in none of them goes last, under
no heading. `work_label` names a theme's works ("epic"). This module imports
nothing from the dashboard, so any module may import it at load time.
"""

from typing import Any


def open_tasks(theme: dict[str, Any]) -> int:
    return sum(w["open"] for w in theme["works"])


def select(model: dict[str, Any], key: "str | None" = None) -> "dict[str, Any] | None":
    """The theme a page's `?initiative=<key>` opens on: the one with that key
    (None when the model has none), else the one with the most open tasks,
    ties by key (None when there are no themes)."""
    themes = model["themes"]
    if key is not None:
        return next((t for t in themes if t["key"] == key), None)
    return min(themes, key=lambda t: (-open_tasks(t), t["key"]), default=None)


def by_open_work(works: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Works, most open tasks first, ties by key."""
    return sorted(works, key=lambda w: (-w["open"], w["key"]))
