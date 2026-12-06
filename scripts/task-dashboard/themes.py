"""The tracker-neutral half of the epic graph's model: what every adapter
returns, and the ordering and selection the page and the agent view apply to
it.

dev_docs/designs/2026-12-03-unified-workstreams-view.md ("Three levels, one
adapter per tracker") is the spec. An adapter (jira_themes.py,
workstream_github.py) returns:

    {themes: [{key, ref, summary, status, priority, url, tracker, section,
               theme_label, work_label, ignored, works: [work]}],
     unattached: {summary, note, work_label, count, works: [work]},
     sections: [heading],
     theme_label,
     done_window_days}

A theme is the top level (a Jira initiative, a GitHub repo); a work is one
body of work under it (a Jira epic, a GitHub milestone) carrying its task
counts and blocking graph, and `key, ref, url, tracker, kind_label` of its
own; every node of that graph carries its own `url` and `ref`
(epic_graph.CARD_FIELDS). `ref` is the short name a page shows and `url`
where it links; the key need not be either.
`unattached` holds the works no theme holds, drawn as one more theme titled
by its `summary`. `section` is the overview heading a theme sits under, and
`sections` orders those headings; a theme in none of them goes last, under
no heading. `work_label` names a theme's works ("epic") and `theme_label` the
theme itself ("initiative"); a theme marked `complete` (a Completed Linear
initiative) sorts after the others in its section; the model's own
`theme_label` names its themes as a whole, for the page's "All initiatives". A work's `waits_on` entries
name the other work and its blocking items by key (`epic`, `items`) and by
what a page prints for them (`epic_ref`, `item_refs`).

A work may also carry what the Workstreams cards showed, which the page draws
where it is set: `lane` (workstreams.py's, or None for a Jira epic) and
`lane_title`, the name its pill shows, and `next`, with `todo` saying whether `next` is something to do;
`last_activity`, an ISO timestamp; `designs`, each {name, url}; `filters`,
the Pull requests and Issues pages filtered to its members, each {href,
count}; `progress`, a line standing in for the bar where the work has no
task counts, or beneath it (a Linear project's "40% done"); `note`, what
its graph cannot show (a Linear project's holds only the mirror's open
issues); `also_in`, the other themes the work is also in (a Linear project
in several initiatives); and `item`, the overlay's
(source, key) for the card's pin, snooze and ignore, when that is not
(`tracker`, `key`). This module imports nothing from the dashboard, so any
module may import it at load time.
"""

from typing import Any

# A work in this lane is finished, and sorts last within its theme.
COMPLETE = "complete"
# A work in this lane has gone quiet, and its pill carries the warning style.
STALLED = "stalled"


def open_tasks(theme: dict[str, Any]) -> int:
    return sum(w["open"] for w in theme["works"])


def select(model: dict[str, Any], key: "str | None" = None) -> "dict[str, Any] | None":
    """The theme a page's `?theme=<key>` opens on: the one with that key
    (None when the model has none), else the one with the most open tasks,
    ties by key (None when there are no themes)."""
    themes = model["themes"]
    if key is not None:
        return next((t for t in themes if t["key"] == key), None)
    return min(themes, key=lambda t: (-open_tasks(t), t["key"]), default=None)


def by_open_work(works: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Works, most open tasks first, ties by key; a Complete work last."""
    return sorted(
        works, key=lambda w: (w.get("lane") == COMPLETE, -w["open"], w["key"])
    )


def rank(theme: dict[str, Any]) -> "tuple[bool, int, str]":
    """A theme's place among its section's: a `complete` one last, then most
    open tasks first, ties by key."""
    return (bool(theme.get("complete")), -open_tasks(theme), theme["key"])


def in_page_order(model: dict[str, Any]) -> list[dict[str, Any]]:
    """The themes as a page's overview draws them: by the model's `sections`
    in order, then those under none of them; within each, by `rank`."""
    order = {s: i for i, s in enumerate(model["sections"])}
    return sorted(
        model["themes"],
        key=lambda t: (order.get(t.get("section") or "", len(order)), *rank(t)),
    )


def merge(*models: dict[str, Any]) -> dict[str, Any]:
    """One model of several adapters' (each themes.py's shape): their themes
    and sections in the order given. The first model's `theme_label`,
    `unattached` and `done_window_days` stand for all; an adapter whose works
    all have a theme leaves its `unattached` empty."""
    first = models[0]
    sections: list[str] = []
    for m in models:
        sections += [s for s in m["sections"] if s not in sections]
    return {
        **first,
        "sections": sections,
        "themes": [t for m in models for t in m["themes"]],
    }
