"""The tracker-neutral half of the epic graph's model: what every adapter
returns, and the ordering and selection the page and the agent view apply to
it.

dev_docs/designs/2026-12-03-unified-workstreams-view.md ("Three levels, one
adapter per tracker") is the spec. An adapter (jira_themes.py) returns:

    {themes: [{key, summary, status, priority, url, tracker, section,
               ignored, works: [work]}],
     unattached: {count, works: [work]},
     done_window_days}

A theme is the top level (a Jira initiative); a work is one body of work
under it (a Jira epic) carrying its task counts and blocking graph.
`unattached` holds the works no theme holds. This module imports nothing from
the dashboard, so any module may import it at load time.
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
