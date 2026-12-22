"""The Initiatives and Workstreams tabs, in three levels: every theme (a Jira
initiative, a GitHub repo) as a card, one theme's works (epics, milestones,
design docs, Linear projects) as cards, and one work's open tasks as a
top-down blocking graph drawn in inline SVG.

dev_docs/designs/2026-11-30-epic-blocking-graph.md is the spec, except that
each level is its own page. The facts come from the tracker-neutral model
themes.py describes, which the caller's adapter builds; this module only
draws it, and reads no tracker's names: every link is a node's, work's or
theme's own `url`, every key it prints is that item's `ref` (a graph box drops
the owner and repo most of its work's tasks share, as box_labels says; the hover
card keeps the whole `ref`), and every word
naming a theme is the model's `theme_label`.

With no parameters the page shows the theme cards, grouped under the model's
`sections` in order, most open tasks first within each group, and a last
catch-all card, titled by the model, holding the works no theme holds.
`?theme=<KEY>` (`none` for that last card) shows its works, and
`?work=<KEY>` that work's graph; each card links one level down. A work with
no open task in the graph links to its own `url` instead, and one with no
task at all shows an empty bar and "no tasks yet".

A work card also shows whatever of themes.py's optional work fields the work
carries: its `lane` as a pill beside its status (Stalled in the warning
style), its `next` under the counts, its last activity, its design docs and
its filtered Pull requests and Issues links. Every work card carries the
shared card's pin and snooze controls (overlay.card_controls) beside its
ignore control, all acting on the work's overlay `item`.

Width is a task's story points when it has them and a fixed width otherwise.
A box's corner shows the task's points, and ↓N, the open tasks it holds up,
only where it fans out to two or more. A row wider than the page scrolls
sideways rather than wrapping, so a row stays one blocking depth.

Ignored initiatives and epics are left off the card levels, as other tabs
leave ignored items off, and a note says how many; `?ignored=1` shows them,
dimmed. An ignored task stays in its graph, dimmed, because taking it out
would cut the chains through it. Every card, page heading and in-epic task
box has an ignore (or unignore) control, which the overlay's script posts.
"""

import html
import re
from collections import Counter
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import epic_graph
import epic_graph_layout
import cards
import icons
import include
import overlay
import query_box
import score
import themes
import views

_e = html.escape

NODE_H = epic_graph_layout.NODE_H
# Room on the left for the row labels.
GUTTER = 96
FIXED_W = 170
MIN_W = 130
MAX_W = 250
PER_POINT = 12
# A chain at least this deep is highlighted on its card.
DEEP_CHAIN = 8
# A task holding up at least this many open items has its ↓N emphasised.
MANY_UNLOCKS = 5
REF = ' class="ref"'
# The page's own query parameters: the theme it opens on, and the work.
THEME = "theme"
WORK = "work"
# The key of the overview's catch-all group, the works no theme holds; no
# adapter's key is this bare lowercase word.
NO_INITIATIVE = "none"
# An initiative card lists this many of its epics, most open work first.
INI_EPICS_SHOWN = 4
# `?ignored=1` shows ignored initiatives and epics on the card levels.
SHOW_IGNORED = "ignored"
# The graph's ignore control: a square this many pixels a side, inset this
# far from the box's bottom-right corner.
IGN_SIZE = 18
IGN_INSET = 4
# About how wide one character of the graph's 12px type draws, on average,
# in the inherited sans font: a run of wide glyphs can draw a little wider.
CHAR_W = 7
# The corner badge: what joins its parts, and how far in from the box's
# right edge it ends.
CORNER_SEP = " · "
CORNER_INSET = 8
PIN_TIP = "Pin: mark it pinned"

_PRIORITY_CLASS = {"urgent": "p-urgent", "high": "p-high", "medium": "p-medium"}


def _priority_class(name: "str | None") -> str:
    level = score.jira_priority(name)
    return _PRIORITY_CLASS.get(level or "", "p-low" if level else "p-none")


def _q(bits: "list[Any]") -> str:
    """The text the header's filter box matches, as a data-q attribute."""
    text = " ".join(str(b) for b in bits if b).lower()
    return f' data-q="{_e(text)}"'


def _qitem(e: dict[str, Any], key: bool = True, scope: str = "") -> str:
    """A work's query-box fields (query_box.py), marked as an element the box
    filters and sorts; `data-key`, which sorts it by key, is left to `_item`
    where the element already has one. A `scope` aims only that scope's
    qualifiers at it (`epic-status:` for an initiative's epic rows)."""
    data = query_box.fields(
        status=e.get("status"),
        category=e.get("status_category"),
        kind=e.get("kind_label"),
        priority=e.get("priority"),
        updated=e.get("last_activity"),
        flags=["ignored"] if e.get("ignored") else [],
    )
    ref = f' data-key="{_e(e["key"])}"' if key else ""
    sc = f' data-qscope="{_e(scope)}"' if scope else ""
    return f" data-qitem{ref}{sc}{query_box.attrs(data)}"


def _ref(n: dict[str, Any]) -> str:
    """What a node's box and hover card call it: its `ref`, else its key, as
    for an outside blocker the adapter told nothing about."""
    return n.get("ref") or n["key"]


def _ext(href: "str | None", inner: str, attrs: str = "") -> str:
    """A link out to the tracker; the bare text where there is no URL."""
    if not href:
        return f"<span{attrs}>{inner}</span>"
    return f'<a href="{_e(href)}" target="_blank" rel="noopener"{attrs}>{inner}</a>'


def _width(points: Any) -> int:
    if not isinstance(points, (int, float)) or isinstance(points, bool):
        return FIXED_W
    return int(max(MIN_W, min(MAX_W, MIN_W + PER_POINT * points)))


def _clip(text: str, width: int) -> str:
    room = max(4, (width - 20) // CHAR_W)
    return text if len(text) <= room else text[: room - 1] + "…"


_OWNER_REPO = re.compile(r"^([^/\s#]+)/([^/\s#]+)#(\S+)$")


def box_labels(nodes: list[dict[str, Any]]) -> dict[str, str]:
    """What each box calls its task: its ref with the owner and repo most of
    the work's own tasks share taken off (`#N`), the owner alone taken off
    for another repo of that owner (`repo#N`), and any other ref whole.
    Outside blockers are left out of that count, so blockers in a sibling
    repo cannot take the home from the work's own; they count only when the
    graph has nothing else. Hover cards keep the full ref."""
    refs = {n["key"]: _ref(n) for n in nodes}
    found = {k: _OWNER_REPO.match(r) for k, r in refs.items()}
    members = {n["key"] for n in nodes if not n.get("stub")} or set(refs)
    homes = Counter(
        f"{m.group(1)}/{m.group(2)}" for k, m in found.items() if m and k in members
    )
    if not homes:
        return refs
    home = min(homes, key=lambda h: (-homes[h], h))
    owner = home.split("/")[0]
    labels = {}
    for k, ref in refs.items():
        m = found[k]
        if m and f"{m.group(1)}/{m.group(2)}" == home:
            labels[k] = f"#{m.group(3)}"
        elif m and m.group(1) == owner:
            labels[k] = f"{m.group(2)}#{m.group(3)}"
        else:
            labels[k] = ref
    return labels


def _fit(text: str, px: int) -> str:
    """`text` cut to about `px` pixels of 12px type. A ref ending in `#N` is
    cut in the middle, keeping `…#N`, since the number is what tells two
    tasks of one repo apart; anything else, or a ref with no room for two
    characters before the `…`, is cut at the end."""
    room = max(2, px // CHAR_W)
    if len(text) <= room:
        return text
    head, sep, tail = text.rpartition("#")
    keep = room - len(tail) - 2
    if sep and keep >= 2:
        return f"{head[:keep]}…#{tail}"
    return text[: room - 1] + "…"


def _plural(label: str) -> str:
    return f"{label}s"


def render(
    m: views.Mirror,
    inc: include.Include,
    build: "Callable[[views.Mirror], dict[str, Any]]",
    path: str = "/initiatives",
    notes: str = "",
) -> str:
    """The page at `path` for `build`'s model (themes.py), which is only
    built when the page shows tickets; `notes` is HTML drawn above it."""
    if not inc.has(views.TICKETS):
        return notes + views._lane(path.strip("/"), None, [], "", views.TICKETS, inc)
    model = build(m)
    window = model["done_window_days"]
    label = model["theme_label"]
    work = model["unattached"]["work_label"]
    groups = _groups(model)
    asked = _param(m.query, THEME)
    asked_work = _param(m.query, WORK)
    show = _showing_ignored(m)
    pg = _Page(m, path, window, label)
    out = ['<div id="epic-graph">', notes]
    if asked_work:
        found = _find_epic(groups, asked, asked_work)
        if found is not None:
            out.append(_epic_page(pg, *found))
            out.append("</div>")
            return "".join(out)
    group = next((g for g in groups if g["key"] == asked), None)
    if asked and group is None:
        out.append(f'<p class="note">No {_e(label)} {_e(asked)} in the mirror.</p>')
    if asked_work:
        out.append(f'<p class="note">No {_e(work)} {_e(asked_work)} in the mirror.</p>')
    if group is not None:
        out.append(_initiative_page(pg, group, show))
    else:
        shown, hidden = _visible(groups, show)
        out.append(_toggle(pg, hidden, show))
        out.append(_overview(pg, model["sections"], shown, work, hidden))
    out.append("</div>")
    return "".join(out)


class _Page:
    """What every level reads besides its model: the request, the tab's
    path, the done window and what the model calls a theme."""

    def __init__(self, m: views.Mirror, path: str, window: int, label: str) -> None:
        self.m = m
        self.path = path
        self.window = window
        self.label = label

    @property
    def query(self) -> "dict[str, list[str]]":
        return self.m.query

    def href(self, pairs: list[tuple[str, str]]) -> str:
        return "?" + urlencode(pairs, safe=",") if pairs else self.path


def _groups(model: dict[str, Any]) -> list[dict[str, Any]]:
    """The overview's cards: each theme in themes.rank order, then the
    works no theme holds as one more group under NO_INITIATIVE."""
    groups = sorted(model["themes"], key=themes.rank)
    unattached = model["unattached"]
    if unattached["works"]:
        groups.append(
            {
                "key": NO_INITIATIVE,
                "summary": unattached["summary"],
                "note": unattached["note"],
                "work_label": unattached["work_label"],
                "status": None,
                "priority": None,
                "ignored": False,
                "works": unattached["works"],
            }
        )
    return groups


def _param(query: "dict[str, list[str]]", name: str) -> "str | None":
    return (query.get(name) or [""])[0].strip() or None


def _showing_ignored(m: views.Mirror) -> bool:
    return _param(m.query, SHOW_IGNORED) == "1"


def _visible(
    groups: list[dict[str, Any]], show: bool
) -> "tuple[list[dict[str, Any]], int]":
    """The overview's groups less the ignored, and how many were left out.

    An ignored initiative goes, and so does each ignored epic (one under an
    ignored initiative is ignored too). A group whose every epic is ignored
    goes with them. With `show`, everything stays and nothing is counted.
    """
    if show:
        return groups, 0
    out, hidden = [], 0
    for g in groups:
        if g["ignored"]:
            hidden += 1
            continue
        epics = _unignored(g["works"])
        hidden += len(g["works"]) - len(epics)
        if g["works"] and not epics:
            continue
        out.append({**g, "works": epics})
    return out, hidden


def _unignored(epics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in epics if not e["ignored"]]


def _toggle(pg: _Page, hidden: int, show: bool) -> str:
    """The note saying how many ignored items the page leaves out, with the
    link that shows them; when showing them, the link back."""
    kept = _kept(pg.query, SHOW_IGNORED)
    if show:
        link = _e(pg.href(kept))
        return f'<p class="note eg-ign-note"><a href="{link}">Hide ignored</a></p>'
    if not hidden:
        return ""
    link = _e(pg.href(kept + [(SHOW_IGNORED, "1")]))
    return (
        f'<p class="note eg-ign-note">{hidden} ignored hidden ·'
        f' <a href="{link}">Show ignored</a></p>'
    )


def _ov_item(item: dict[str, Any]) -> "tuple[str, str]":
    """The overlay's (source, key) for a theme or work: its `item` when the
    adapter sets one, else its tracker and key."""
    source, key = item.get("item") or (item["tracker"], item["key"])
    return str(source), str(key)


def _item(item: dict[str, Any]) -> str:
    """The attributes the overlay's script reads to name the item a control
    acts on (overlay.py, `.ov-item`)."""
    source, key = _ov_item(item)
    return f' data-source="{_e(source)}" data-key="{_e(key)}"'


def _ignore_button(key: str, ignored: bool, what: str) -> str:
    if ignored:
        act, glyph, verb, tip = "unignore", "eye", "Unignore", "Stop ignoring it"
    else:
        act, glyph, verb = "ignore", "eye-off", "Ignore"
        tip = f"Hide this {what} and everything under it"
    return (
        f'<button type="button" class="eg-ov" data-ov="{act}"'
        f' aria-label="{verb} {_e(key)}" title="{_e(tip)}">{icons.svg(glyph)}</button>'
    )


def _find_epic(
    groups: list[dict[str, Any]], asked: "str | None", key: str
) -> "tuple[dict[str, Any], dict[str, Any]] | None":
    """The epic and the group holding it: the asked group first, then any."""
    for group in sorted(groups, key=lambda g: g["key"] != asked):
        for e in group["works"]:
            if e["key"] == key:
                return group, e
    return None


def _rollup(epics: list[dict[str, Any]]) -> dict[str, int]:
    sums = {
        f: sum(e[f] for e in epics)
        for f in (
            "total",
            "done",
            "doing",
            "to_do",
            "open",
            "ready",
            "in_progress",
            "blocked",
        )
    }
    return {**sums, "works": len(epics)}


def _bar(counts: dict[str, Any], scale: int) -> str:
    if not counts["total"]:
        return '<div class="eg-bar eg-empty"></div>'
    pct = 100 * counts["total"] / scale if scale else 0
    segs = "".join(
        f'<span class="{cls}" style="flex:{n}"></span>'
        for cls, n in (
            ("s-done", counts["done"]),
            ("s-doing", counts["doing"]),
            ("s-todo", counts["to_do"]),
        )
        if n
    )
    return f'<div class="eg-bar" style="width:{pct:.1f}%">{segs}</div>'


def _overview(
    pg: _Page,
    order: list[str],
    groups: list[dict[str, Any]],
    work: str,
    hidden: int = 0,
) -> str:
    label = pg.label
    if not groups:
        if hidden:
            return f'<p class="empty">Every {_e(label)} here is ignored.</p>'
        return f'<p class="empty">The mirror holds no {_e(work)}.</p>'
    scale = max(_rollup(g["works"])["total"] for g in groups)
    kept = _kept(pg.query, THEME, WORK)
    out = []
    for title, members in _by_section(order, groups):
        cards = "".join(_ini_card(pg, g, scale, kept) for g in members)
        head = (
            f'<h2 class="eg-group">{_e(title)} ({len(members)})</h2>' if title else ""
        )
        out.append(f'{head}<div class="eg-grid eg-ini-grid">{cards}</div>')
    out.append(
        f'<p class="empty eg-nomatch" hidden>No {_e(label)} matches the filter.</p>'
    )
    return "".join(out)


def _by_section(
    order: list[str], groups: list[dict[str, Any]]
) -> "list[tuple[str | None, list[dict[str, Any]]]]":
    """The overview's sections: one per heading of the model's `sections`, in
    that order, then, under no heading, the groups whose `section` is none of
    them, with the catch-all card last. Each keeps the groups' own order; an
    empty section is left out."""
    named: dict[str, list[dict[str, Any]]] = {s: [] for s in order}
    loose: list[dict[str, Any]] = []
    none: list[dict[str, Any]] = []
    for g in groups:
        if g["key"] == NO_INITIATIVE:
            none.append(g)
        else:
            named.get(g.get("section") or "", loose).append(g)
    sections: "list[tuple[str | None, list[dict[str, Any]]]]" = [
        (s, named[s]) for s in named
    ]
    sections.append((None, loose + none))
    return [(t, gs) for t, gs in sections if gs]


def _ini_card(
    pg: _Page,
    g: dict[str, Any],
    scale: int,
    kept: list[tuple[str, str]],
) -> str:
    key = g["key"]
    r = _rollup(g["works"])
    to_epic = _epic_href(pg, g)
    none = key == NO_INITIATIVE
    if none:
        meta = _e(g["note"][:1].upper() + g["note"][1:])
        control, item = "", ""
    else:
        meta = f"{_ext(g['url'], _e(g['ref']), REF)}{_pill(g['status'])}"
        control = _ignore_button(key, g["ignored"], g["theme_label"])
        item = _item(g)
    # Every work is drawn, past the first INI_EPICS_SHOWN hidden: the query
    # box filters and sorts the rows, then shows the first INI_EPICS_SHOWN
    # left (epic_graph_view.JS).
    dim = ' class="ignored"'
    rows = "".join(
        f"<li{dim if e['ignored'] else ''}{_qitem(e, scope='epic')}"
        f"{_q([e['key'], e['summary']])}{' hidden' if i >= INI_EPICS_SHOWN else ''}>"
        f"{_work_link(e, to_epic, _e(e['summary'] or e['key']))}"
        f'<span class="eg-li-n" title="{e["open"]} open tasks">'
        f"{_icon('open')}{e['open']}</span></li>"
        for i, e in enumerate(g["works"])
    )
    more = len(g["works"]) - INI_EPICS_SHOWN
    if more > 0:
        rows += f'<li class="note eg-more">+{more} more</li>'
    epics = (
        f'<ul class="eg-ini-epics" data-limit="{INI_EPICS_SHOWN}">{rows}</ul>'
        if rows
        else ""
    )
    cls = "eg-none" if none else _priority_class(g["priority"])
    ignored = " ignored" if g["ignored"] else ""
    bits = [key, g["summary"]] + [
        b for e in g["works"] for b in (e["key"], e["summary"])
    ]
    n = r["works"]
    label = g["work_label"]
    lead = _stat(
        "epics", n, f"{n} {_plural(label) if n != 1 else label}", _plural(label)
    )
    return (
        f'<div class="eg-card eg-ini-card {cls}{ignored}{" ov-item" if item else ""}"'
        f' data-initiative="{_e(key)}"{_q(bits)}{item}{_qitem(g, key=False)}>'
        f'<a class="eg-title" href="{_e(pg.href(kept + [(THEME, key)]))}">'
        f"{_e(g['summary'] or key)}</a>"
        f'<div class="note">{meta}</div>{_bar(r, scale)}'
        f"{_stats(r, pg.window, lead)}{epics}{control}</div>"
    )


def _initiative_page(pg: _Page, g: dict[str, Any], show: bool = False) -> str:
    epics = g["works"] if show else _unignored(g["works"])
    work = g["work_label"]
    window = pg.window
    back = pg.href(_kept(pg.query, THEME, WORK))
    out = [
        f'<p class="eg-back"><a href="{_e(back)}">← All {_e(_plural(pg.label))}</a></p>',
        _initiative_head(g),
        _toggle(pg, len(g["works"]) - len(epics), show),
    ]
    if not epics:
        if g["works"]:
            out.append(f'<p class="empty">Every {_e(work)} under it is ignored.</p>')
        else:
            out.append(
                f'<p class="empty">The mirror places no {_e(work)} under it.</p>'
            )
        return "".join(out)
    r = _rollup(epics)
    out.append(
        f'<div class="eg-counts">{r["works"]} {_e(_plural(work))} · {r["total"]} tasks'
        f" · {r['open']} open · {r['done']} done in the last {window} days</div>"
    )
    scale = max(e["total"] for e in epics)
    to_epic = _epic_href(pg, g)
    cards = "".join(_card(pg, e, scale, to_epic) for e in epics)
    out.append(f'<div class="eg-grid">{cards}</div>')
    out.append(
        f'<p class="empty eg-nomatch" hidden>No {_e(work)} matches the filter.</p>'
    )
    return "".join(out)


def _kept(query: "dict[str, list[str]]", *drop: str) -> list[tuple[str, str]]:
    return [(k, v) for k, vs in query.items() if k not in drop for v in vs]


def _epic_href(pg: _Page, group: dict[str, Any]) -> "Callable[[str], str]":
    """A link to a work's page: the request's other query parameters, then
    the group holding it, then the work."""
    kept = _kept(pg.query, THEME, WORK) + [(THEME, group["key"])]
    return lambda key: pg.href(kept + [(WORK, key)])


def _has_graph(e: dict[str, Any]) -> bool:
    return bool(e["graph"]["nodes"])


def _work_link(
    e: dict[str, Any], to_epic: "Callable[[str], str]", inner: str, attrs: str = ""
) -> str:
    """A link to the work's graph page, or, when it has no graph to show, to
    the work itself in its tracker (its doc, milestone or project)."""
    if _has_graph(e) or not e.get("url"):
        return f'<a{attrs} href="{_e(to_epic(e["key"]))}">{inner}</a>'
    return _ext(e["url"], inner, attrs)


def _epic_page(pg: _Page, group: dict[str, Any], e: dict[str, Any]) -> str:
    key = e["key"]
    kept = _kept(pg.query, THEME, WORK)
    top = pg.href(kept)
    up = pg.href(kept + [(THEME, group["key"])])
    status = f' <span class="note">{_e(e["status"])}</span>' if e["status"] else ""
    return (
        f'<p class="eg-back"><a href="{_e(top)}">All {_e(_plural(pg.label))}</a> › '
        f'<a href="{_e(up)}">{_e(group["summary"] or group["key"])}</a></p>'
        f'<h2 class="eg-epic ov-item"{_item(e)}>{_e(e["summary"] or key)} '
        f"{_ext(e['url'], _e(e['ref']), REF)}{status}{_lane_pill(e)}"
        f" {_ignore_button(key, e['ignored'], e['kind_label'])}</h2>"
        f"{_counts(e, pg.window)}{_next(e)}{_limit(e)}{_graph(e)}"
    )


def _initiative_head(ini: dict[str, Any]) -> str:
    if ini["key"] == NO_INITIATIVE:
        return (
            f'<h2 class="eg-ini">{_e(ini["summary"])} <span class="note">'
            f"{_e(ini['note'])}</span></h2>"
        )
    key = ini["key"]
    status = f' <span class="note">{_e(ini["status"])}</span>' if ini["status"] else ""
    return (
        f'<h2 class="eg-ini ov-item"{_item(ini)}>{_e(ini["summary"] or key)} '
        f"{_ext(ini['url'], _e(ini['ref']), REF)}{status}"
        f" {_ignore_button(key, ini['ignored'], ini['theme_label'])}</h2>"
    )


def _counts(e: dict[str, Any], window: int) -> str:
    done = f"{e['done']} done in the last {window} days"
    deep = " eg-deep" if e["chain_depth"] >= DEEP_CHAIN else ""
    return (
        f'<div class="eg-counts">{e["total"]} tasks · {done}'
        f" · {e['doing']} doing · {e['to_do']} to do</div>"
        f'<div class="eg-counts">{e["ready"]} ready · {e["blocked"]} blocked'
        f' · <span class="eg-chain{deep}">chain {e["chain_depth"]} deep</span></div>'
        f"{_warnings(e)}"
    )


def _warnings(e: dict[str, Any]) -> str:
    notes = []
    for w in e.get("waits_on") or []:
        items, epic = _waits_refs(w)
        notes.append(f"waits on {_e(', '.join(items))} ({_e(epic)})")
    if e["cyclic"]:
        notes.append("has a blocking cycle")
    return "".join(f'<div class="note eg-warn">⚠ {n}</div>' for n in notes)


def _waits_refs(w: dict[str, Any]) -> "tuple[list[str], str]":
    """What a `waits_on` entry prints: its items' and work's refs, else their
    keys."""
    return w.get("item_refs") or w["items"], w.get("epic_ref") or w["epic"]


# Inline SVG on a 16px grid, stroked in currentColor; CSS colours each kind.
_ICONS = {
    "epics": '<path d="M8 2.5l5.5 2.7L8 8 2.5 5.2z"/><path d="M2.5 8.2L8 11l5.5-2.8"/>'
    '<path d="M2.5 11L8 13.8l5.5-2.8"/>',
    "open": '<circle cx="8" cy="8" r="5.2"/>',
    "doing": '<circle cx="8" cy="8" r="5.2"/>'
    '<path d="M8 2.8a5.2 5.2 0 0 1 0 10.4z" fill="currentColor"/>',
    "ready": '<path d="M5.5 3.5v9l7-4.5z" fill="currentColor"/>',
    "blocked": '<circle cx="8" cy="8" r="5.2"/><path d="M4.3 11.7l7.4-7.4"/>',
    "done": '<circle cx="8" cy="8" r="5.2"/><path d="M5.6 8.2l1.7 1.7 3.1-3.5"/>',
    "chain": '<path d="M7 9.3a2.4 2.4 0 0 0 3.4 0l2-2a2.4 2.4 0 0 0-3.4-3.4l-.6.6"/>'
    '<path d="M9 6.7a2.4 2.4 0 0 0-3.4 0l-2 2a2.4 2.4 0 0 0 3.4 3.4l.6-.6"/>',
}


def _icon(name: str) -> str:
    return (
        f'<svg class="eg-ico eg-i-{name}" viewBox="0 0 16 16" aria-hidden="true">'
        f"{_ICONS[name]}</svg>"
    )


def _stat(name: str, n: int, tip: str, label: str, extra: str = "") -> str:
    """One count with its icon; the tooltip says what it counts, and the
    label is read aloud in place of the icon."""
    zero = "" if n else " eg-zero"
    return (
        f'<span class="eg-stat{zero}{extra}" title="{_e(tip)}">{_icon(name)}{n}'
        f'<span class="eg-sr"> {_e(label)}</span></span>'
    )


def _stats(c: dict[str, Any], window: int, lead: str = "", tail: str = "") -> str:
    # Ready, in progress and blocked split the open tasks with no overlap
    # (epic_graph.build), so no separate open count is shown.
    kinds = (
        ("ready", "ready", "ready: not started, nothing blocking it"),
        ("doing", "in_progress", "in progress, nothing blocking it"),
        ("blocked", "blocked", "blocked"),
        ("done", "done", f"done in the last {window} days"),
    )
    body = "".join(
        _stat(icon, c[f], f"{c[f]} {tip}", f.replace("_", " "))
        for icon, f, tip in kinds
    )
    return f'<div class="eg-stats">{lead}{body}{tail}</div>'


def _pill(status: "str | None") -> str:
    return f' <span class="eg-pill">{_e(status)}</span>' if status else ""


def _lane_pill(e: dict[str, Any]) -> str:
    """The work's Workstreams lane beside its status; Stalled in the warning
    style the chain-depth and cycle warnings use. None for a Jira epic."""
    lane = e.get("lane")
    if not lane:
        return ""
    warn = " eg-warn" if lane == themes.STALLED else ""
    return (
        f' <span class="eg-pill eg-lane{warn}" data-lane="{_e(lane)}">'
        f"{_e(e.get('lane_title') or lane)}</span>"
    )


def _limit(e: dict[str, Any]) -> str:
    """The work's `note`: what its graph cannot show, where the adapter
    says (a Linear project's graph holds only the mirror's open issues)."""
    text = e.get("note")
    if not text:
        return ""
    return f'<div class="note eg-limit">{_e(text[:1].upper() + text[1:])}.</div>'


def _next(e: dict[str, Any]) -> str:
    """The work's next action, or the status line standing in for one."""
    text = e.get("next")
    if not text:
        return ""
    if e.get("todo"):
        return f'<div class="eg-next">→ <code>{_e(text)}</code></div>'
    return f'<div class="note eg-next">{_e(text)}</div>'


def _meta(pg: _Page, e: dict[str, Any]) -> str:
    """The line of what the work's Workstreams card linked and dated: its
    last activity, Pull requests and Issues filtered to its members, and its
    design docs."""
    bits = []
    since = score.parse_ts(e.get("last_activity"))
    if since is not None:
        age = cards.age_text(since, pg.m.now)
        day = since.date().isoformat()
        bits.append(
            f'<span class="eg-age" title="last activity {day}">'
            f"last activity {_e(age)}</span>"
        )
    filters = e.get("filters") or {}
    for name, title in (("prs", "Pull requests"), ("issues", "Issues")):
        f = filters.get(name)
        if f:
            bits.append(f'<a href="{_e(f["href"])}">{title} ({f["count"]})</a>')
    for d in e.get("designs") or []:
        bits.append(_ext(d.get("url"), _e(f"design: {d['name']}")))
    return f'<div class="note eg-links">{" · ".join(bits)}</div>' if bits else ""


def _controls(pg: _Page, e: dict[str, Any]) -> str:
    """The work's pin and snooze, as the shared card has them, then its
    ignore, which can also undo an ignore."""
    item = _ov_item(e)
    # A work with an overlay item of its own (a workstream) is pinned only
    # here; a tracker item's pin also ranks it on Now and the Board.
    tip = PIN_TIP if e.get("item") else overlay.PIN_TIP
    shared = overlay.card_controls(
        item, pg.m.ov, pg.m.now, reorder=False, ignore=False, pin_tip=tip
    )
    return shared + _ignore_button(e["key"], e["ignored"], e["kind_label"])


def _card(
    pg: _Page,
    e: dict[str, Any],
    scale: int,
    to_epic: "Callable[[str], str]",
) -> str:
    key = e["key"]
    window = pg.window
    snoozed = pg.m.ov.is_snoozed(_ov_item(e), pg.m.now)
    flags = (" ignored" if e["ignored"] else "") + (" snoozed" if snoozed else "")
    waits = [
        f"waits on {', '.join(items)} {epic}"
        for items, epic in map(_waits_refs, e.get("waits_on") or [])
    ]
    if e["total"] or _has_graph(e):
        depth = e["chain_depth"]
        deep = " eg-deep" if depth >= DEEP_CHAIN else ""
        chain = _stat(
            "chain", depth, f"Longest blocking chain: {depth} deep", "deep", deep
        )
        counts = _stats(e, window, tail=chain)
    else:
        counts = '<div class="note eg-none-yet">no tasks yet</div>'
    if e.get("progress"):
        counts += f'<div class="note eg-progress">{_e(e["progress"])}</div>'
    counts += _limit(e)
    if e.get("also_in"):
        counts += f'<div class="note eg-also">{_e(e["also_in"])}</div>'
    q = [key, e["summary"], e.get("lane_title"), e.get("next"), *waits]
    title = _work_link(e, to_epic, _e(e["summary"] or key), ' class="eg-title"')
    return (
        f'<div class="eg-card {_priority_class(e["priority"])}{flags} ov-item"'
        f' data-epic="{_e(key)}"{_q(q)}{_item(e)}{_qitem(e, key=False)}>{title}'
        f'<div class="note">{_ext(e["url"], _e(e["ref"]), REF)}{_pill(e["status"])}'
        f"{_lane_pill(e)}</div>"
        f"{_bar(e, scale)}{counts}{_next(e)}{_warnings(e)}{_meta(pg, e)}"
        f"{_controls(pg, e)}</div>"
    )


def _graph(e: dict[str, Any]) -> str:
    g = e["graph"]
    head = (
        f'<h3>Blocking graph <span class="note">{g["counts"]["open"]} open'
        f" · {g['counts']['done']} done hidden</span></h3>"
    )
    attrs = f'class="eg-graph" data-epic="{_e(e["key"])}"'
    if not g["nodes"]:
        return f'<section {attrs}>{head}<p class="empty">No open tasks.</p></section>'
    refs = {n["key"]: _ref(n) for n in g["nodes"]}
    cards = "".join(hover_card(n, e["kind_label"], refs) for n in g["nodes"])
    return (
        f'<section {attrs}>{head}<div class="eg-scroll">{svg(g, e["tracker"])}</div>'
        f'<div class="eg-hcs">{cards}</div></section>'
    )


def _card_id(key: str) -> str:
    return f"eg-hc-{key}"


def _day(value: Any) -> "str | None":
    return value[:10] if isinstance(value, str) and value else None


def hover_card(
    n: dict[str, Any], work_label: str, refs: "dict[str, str] | None" = None
) -> str:
    """A task's hover card, hidden until its box is hovered or focused;
    `work_label` names the work whose graph holds it, and `refs` maps each
    node's key in that graph to what the page calls it.

    Every value is escaped here; the page's script only shows and places it.
    """
    key = n["key"]
    head = " · ".join(_e(s) for s in (_ref(n), n.get("issue_type")) if s)
    facts = [n.get("status"), n.get("assignee") or "Unassigned", n.get("priority")]
    extra = []
    points = n.get("points")
    if isinstance(points, (int, float)) and not isinstance(points, bool):
        extra.append(f"{points:g} point{'s' if points != 1 else ''}")
    if n.get("labels"):
        extra.append("Labels: " + ", ".join(n["labels"]))
    if n.get("due_date"):
        extra.append(f"Due {n['due_date']}")
    dates = [
        f"{label} {day}"
        for label, day in (
            ("Created", _day(n.get("created"))),
            ("Updated", _day(n.get("updated"))),
        )
        if day
    ]
    rows = [
        f'<div class="eg-hc-head">{head}</div>',
        f'<div class="eg-hc-sum">{_e(n.get("summary") or "")}</div>',
        _row(facts),
        _row(extra),
    ]
    names = refs or {}
    if n["blockers"]:
        blockers = ", ".join(names.get(b, b) for b in n["blockers"])
        rows.append(_row([f"Blocked by: {blockers}"]))
    rows.append(_row([_unlocks(n, names)]))
    rows.append(_row([_place(n)]))
    rows += [_pr_row(pr) for pr in n.get("prs") or []]
    rows.append(_row(dates))
    if n["stub"]:
        rows.append(_row([f"Outside this {work_label}"]))
    if n.get("description"):
        rows.append(f'<div class="eg-hc-desc">{_e(n["description"])}</div>')
    return (
        f'<div class="eg-hc" id="{_e(_card_id(key))}" data-for="{_e(key)}"'
        f' role="tooltip" hidden>{"".join(rows)}</div>'
    )


def _unlocks(n: dict[str, Any], refs: dict[str, str]) -> str:
    """The tasks this one directly unblocks, named as "Blocked by" names
    them, and how many open tasks wait on it in all when the chain runs on."""
    direct = n.get("unblocks") or []
    if not direct:
        return "Unlocks nothing"
    text = "Unlocks: " + ", ".join(refs.get(k, k) for k in direct)
    if n["unlocks"] > len(direct):
        text += f" ({n['unlocks']} in all)"
    return text


def _row_label(r: int) -> str:
    """What the graph calls row `r`, on its row headers and hover cards."""
    return "Ready" if r == 0 else f"Depth {r}"


def _place(n: dict[str, Any]) -> str:
    """The row the task sits in, labelled as the graph labels it, and the
    longest chain of tasks still below it."""
    row = _row_label(n["row"])
    below = n.get("below") or 0
    if not below:
        return f"Row: {row} · nothing below"
    return f"Row: {row} · chain below: {below} deep"


def _pr_row(pr: dict[str, Any]) -> str:
    """A PR standing for the task (workstream_prs.mark): its ref, linked,
    and its readiness."""
    link = _ext(pr.get("url"), _e(pr.get("ref") or pr.get("url") or ""))
    return (
        f'<div class="eg-hc-row eg-hc-pr">Pull request {link}'
        f" · {_e(pr.get('readiness') or '')}</div>"
    )


def _row(bits: "list[Any]") -> str:
    shown = [_e(str(b)) for b in bits if b]
    return f'<div class="eg-hc-row">{" · ".join(shown)}</div>' if shown else ""


def layout(g: dict[str, Any]) -> epic_graph_layout.Plan:
    """Where each card, lane and edge goes; epic_graph_layout has the rules."""
    widths = {n["key"]: _width(n["points"]) for n in g["nodes"]}
    return epic_graph_layout.plan(g["lanes"], g["edges"], widths, left=GUTTER)


def svg(g: dict[str, Any], source: str) -> str:
    """The graph `g` (epic_graph.build) as inline SVG; `source` is the
    tracker its tasks come from, which the overlay's controls name."""
    plan = layout(g)
    pos = plan.pos
    parts = [
        f'<svg class="eg-svg" width="{plan.width}" height="{plan.height}"'
        f' viewBox="0 0 {plan.width} {plan.height}">'
    ]
    for r, row in enumerate(g["rows"]):
        y = plan.row_y[r] + NODE_H // 2
        label = _row_label(r)
        parts.append(
            f'<text class="eg-row" x="8" y="{y}">{label}</text>'
            f'<text class="eg-row eg-n" x="8" y="{y + 14}">{len(row)}'
            f" item{'s' if len(row) != 1 else ''}</text>"
        )
    for edge in g["edges"]:
        x2, y2, w2 = pos[edge["to"]]
        tx, ty = x2 + w2 // 2, y2
        cls = "eg-edge eg-broken" if edge["broken"] else "eg-edge"
        d = plan.paths[(edge["from"], edge["to"])]
        parts.append(
            f'<g class="{cls}" data-from="{_e(edge["from"])}" data-to="{_e(edge["to"])}">'
            f'<path d="{d}"/>'
            f'<circle cx="{tx}" cy="{ty - 3}" r="3"/></g>'
        )
    labels = box_labels(g["nodes"])
    for n in g["nodes"]:
        parts.append(_node(n, pos[n["key"]], source, labels[n["key"]]))
    parts.append("</svg>")
    return "".join(parts)


def corner(n: dict[str, Any]) -> list[tuple[str, str]]:
    """A box's top-right badges, each with its class: ↓N where the task fans
    out to two or more tasks, then its points on every task in the epic.
    Along a straight run ↓N only counts down the chain, so it is left off."""
    parts = []
    if n["blocks"] >= 2:
        many = " eg-many" if n["unlocks"] >= MANY_UNLOCKS else ""
        parts.append((f"↓{n['unlocks']}", f"eg-unlocks{many}"))
    if not n["stub"]:
        points = n.get("points")
        if isinstance(points, (int, float)) and not isinstance(points, bool):
            parts.append((f"{points:g} pt", "eg-points"))
        else:
            parts.append(("– pt", "eg-points eg-unpointed"))
    return parts


def _node(n: dict[str, Any], at: tuple[int, int, int], source: str, label: str) -> str:
    x, y, w = at
    key = n["key"]
    classes = ["eg-node", f"eg-{n['state'].replace('_', '-')}"]
    if n["ignored"]:
        classes.append("ignored")
    if not n["stub"]:
        classes.append("ov-item")
    if n["state"] == epic_graph.IN_PROGRESS or (
        not n["stub"] and n["status_category"] == "indeterminate"
    ):
        classes.append("eg-started")
    summary = n["summary"] or ""
    badge = ""
    parts = corner(n)
    # The label runs from x+12 to a one-character gap before the badge.
    room_px = w - 12 - CORNER_INSET
    if parts:
        badge_chars = sum(len(t) for t, _ in parts)
        badge_chars += len(CORNER_SEP) * (len(parts) - 1)
        room_px -= (badge_chars + 1) * CHAR_W
    label = _fit(label, room_px)
    if parts:
        spans = f'<tspan class="eg-sep">{CORNER_SEP}</tspan>'.join(
            f'<tspan class="{cls}">{_e(text)}</tspan>' for text, cls in parts
        )
        badge = (
            f'<text class="eg-corner" x="{x + w - CORNER_INSET}" y="{y + 18}"'
            f' text-anchor="end">{spans}</text>'
        )
    described = f' aria-describedby="{_e(_card_id(key))}"'
    labels = n.get("labels") or []
    inner = (
        f'<rect class="eg-box" x="{x}" y="{y}" width="{w}" height="{NODE_H}" rx="6"/>'
        f'<rect class="eg-prio {_priority_class(n["priority"])}" x="{x}" y="{y}"'
        f' width="4" height="{NODE_H}" rx="2"/>'
        f'<text class="eg-key" x="{x + 12}" y="{y + 18}">{_e(label)}</text>'
        f"{badge}"
        f'<text class="eg-sum" x="{x + 12}" y="{y + 38}">{_e(_clip(summary, w if n["stub"] else w - IGN_SIZE - IGN_INSET))}</text>'
    )
    control, item = "", ""
    if not n["stub"]:
        control = _node_ignore(key, n["ignored"], x + w, y + NODE_H)
        item = f' data-source="{_e(source)}"'
    return (
        f'<g class="{" ".join(classes)}" data-key="{_e(key)}"'
        f"{_q([key, summary, n.get('status'), n.get('assignee'), *labels])}{item}>"
        f"{_ext(n['url'], inner, described) if n.get('url') else inner}{control}</g>"
    )


def _node_ignore(key: str, ignored: bool, right: int, bottom: int) -> str:
    """A task box's ignore (or unignore) control, at its bottom-right corner
    and outside the box's link, so a click on it does not open the tracker.

    SVG has no <button>, so this is a focusable group with role="button";
    the page's script turns Enter and Space on it into a click.
    """
    if ignored:
        act, glyph, verb = "unignore", "eye", "Unignore"
    else:
        act, glyph, verb = "ignore", "eye-off", "Ignore"
    x, y = right - IGN_INSET - IGN_SIZE, bottom - IGN_INSET - IGN_SIZE
    pad = (IGN_SIZE - 14) / 2
    # Drawn as paths, not a nested <svg>, with no <title>: the box's hover
    # card is its only tooltip, and aria-label names the control.
    return (
        f'<g class="eg-ign" data-ov="{act}" role="button" tabindex="0"'
        f' aria-label="{verb} {_e(key)}" transform="translate({x} {y})">'
        f'<rect width="{IGN_SIZE}" height="{IGN_SIZE}" rx="4"/>'
        f'<g class="eg-ign-glyph" transform="translate({pad:g} {pad:g}) scale({14 / 24:.4g})"'
        ' fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"'
        f' stroke-linejoin="round">{icons.paths(glyph)}</g></g>'
    )


CSS = """
.eg-card { position:relative; }
.eg-ov { display:inline-flex; align-items:center; padding:2px 4px; cursor:pointer;
  border:1px solid var(--line); border-radius:4px; background:var(--bg); color:var(--fg);
  vertical-align:middle; }
.eg-ov:hover { border-color:var(--muted); }
.eg-ov .glyph { display:block; width:14px; height:14px; }
/* As a card's own controls do (overlay.py), a card's ignore control waits at
   its corner until the card is hovered or holds focus, except where it undoes
   an ignore or the screen cannot hover. */
.eg-card > .eg-ov { position:absolute; right:6px; bottom:6px; opacity:0; }
.eg-card:hover > .eg-ov, .eg-card:focus-within > .eg-ov,
.eg-card.ignored > .eg-ov { opacity:1; }
/* The row just above the control keeps clear of it. */
.eg-card.ov-item > :nth-last-child(2) { padding-right:28px; }
.eg-ini-epics li.ignored { opacity:.5; }
/* A work card's pin and snooze (overlay.card_controls), as a shared card
   shows them: at the card's foot, waiting for hover or focus. */
.eg-card .ov { display:flex; gap:6px; align-items:center; margin-top:4px; opacity:0; }
.eg-card:hover .ov, .eg-card:focus-within .ov { opacity:1; }
.eg-card .ov .ov-icon { display:inline-flex; align-items:center; padding:2px 4px;
  cursor:pointer; border:1px solid var(--line); border-radius:4px; background:var(--bg);
  color:var(--fg); }
.eg-card .ov .ov-icon:hover { border-color:var(--muted); }
.eg-card .ov .ov-icon .glyph { display:block; width:14px; height:14px; }
.eg-card .ov .badge { font-size:11px; color:var(--muted); }
.eg-card.snoozed { opacity:.6; }
.eg-pill.eg-lane.eg-warn { border-color:var(--warn); }
.eg-next { margin-top:4px; font-size:12px; }
.eg-next code { white-space:pre-wrap; word-break:break-word; }
.eg-links a { color:var(--accent); }
.eg-bar.eg-empty { width:100%; }
.eg-ign { cursor:pointer; opacity:0; }
.eg-ign rect { fill:var(--bg); stroke:var(--line); }
.eg-ign:hover rect, .eg-ign:focus rect { stroke:var(--muted); }
.eg-ign-glyph { color:var(--fg); }
.eg-node:hover .eg-ign, .eg-node:focus-within .eg-ign,
.eg-node.ignored .eg-ign { opacity:1; }
@media (pointer:coarse) { .eg-card > .eg-ov, .eg-ign, .eg-card .ov { opacity:1; } }
.eg-ini-grid { grid-template-columns:repeat(auto-fill, minmax(320px, 1fr)); }
.eg-ini-card { padding:8px 12px; }
.eg-ini-card a.eg-title { font-size:14px; }
.eg-card.eg-none { border-style:dashed; border-left-color:var(--muted); }
.eg-ini-epics { list-style:none; margin:6px 0 0; padding:6px 0 0;
  border-top:1px solid var(--line); font-size:12px; }
.eg-ini-epics li { display:flex; gap:8px; align-items:center; line-height:1.7; }
.eg-ini-epics li a { flex:1; min-width:0; white-space:nowrap; overflow:hidden;
  text-overflow:ellipsis; }
.eg-li-n { display:inline-flex; gap:3px; align-items:center; color:var(--muted);
  font-variant-numeric:tabular-nums; }
.eg-stats { display:flex; flex-wrap:wrap; gap:4px 12px; margin-top:6px; font-size:12px;
  font-variant-numeric:tabular-nums; }
.eg-stat { display:inline-flex; gap:3px; align-items:center; color:var(--fg); }
.eg-stat.eg-zero { opacity:.4; }
.eg-ico { width:13px; height:13px; flex:none; fill:none; stroke:currentColor;
  stroke-width:1.6; stroke-linecap:round; stroke-linejoin:round; color:var(--muted); }
.eg-i-ready { stroke:none; color:var(--ok); }
.eg-i-blocked { color:var(--bad); }
.eg-i-doing { color:var(--warn); }
.eg-i-done { color:var(--done); }
.eg-stat.eg-deep, .eg-stat.eg-deep .eg-ico { color:var(--bad); font-weight:600; }
.eg-sr { position:absolute; width:1px; height:1px; overflow:hidden;
  clip:rect(0 0 0 0); white-space:nowrap; }
.eg-pill { display:inline-block; margin-left:6px; padding:0 7px; border-radius:9px;
  border:1px solid var(--line); font-size:11px; line-height:16px; color:var(--muted); }
.eg-ini-card .eg-ini-epics a { color:var(--fg); }
.eg-ini-card .eg-ini-epics a:hover { color:var(--accent); text-decoration:underline; }
#epic-graph .eg-ini { font-size:15px; margin:8px 0; }
#epic-graph .eg-group { font-size:13px; text-transform:uppercase; letter-spacing:.04em;
  color:var(--muted); margin:16px 0 6px; }
.eg-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr));
  gap:8px; }
.eg-card { background:var(--card); border:1px solid var(--line); border-left-width:4px;
  border-radius:6px; padding:6px 10px; min-width:0; }
.eg-card.ignored { opacity:.5; }
.eg-card a { color:var(--accent); text-decoration:none; }
.eg-card a.eg-title { display:block; font-weight:600; color:inherit; }
.eg-card a.eg-title:hover { text-decoration:underline; }
#epic-graph .eg-back { font-size:12px; margin:4px 0; }
#epic-graph .eg-back a, #epic-graph .eg-epic a { color:var(--accent); text-decoration:none; }
#epic-graph .eg-epic { font-size:15px; margin:8px 0 4px; }
.eg-counts { font-size:12px; color:var(--muted); }
.eg-chain.eg-deep { color:var(--bad); font-weight:600; }
.eg-warn { color:var(--warn); }
.eg-bar { display:flex; height:6px; margin:4px 0; border-radius:3px; overflow:hidden;
  min-width:2px; background:var(--line); }
.eg-bar .s-done { background:var(--done); }
.eg-bar .s-doing { background:var(--warn); }
.eg-bar .s-todo { background:var(--muted); opacity:.5; }
.eg-card.p-urgent { border-left-color:var(--bad); }
.eg-card.p-high { border-left-color:#e16f24; }
.eg-card.p-medium { border-left-color:var(--accent); }
.eg-card.p-low { border-left-color:var(--muted); }
.eg-graph { margin-top:16px; }
.eg-graph h3 { font-size:14px; margin:0 0 6px; }
.eg-scroll { overflow-x:auto; }
.eg-svg { display:block; font-size:12px; }
.eg-svg a { text-decoration:none; }
.eg-row { fill:var(--muted); font-size:11px; }
.eg-box { fill:var(--card); stroke:var(--line); stroke-width:1; }
.eg-ready .eg-box { stroke:var(--fg); stroke-width:2; }
.eg-blocked .eg-box { stroke:var(--bad); }
.eg-started .eg-box { fill:color-mix(in srgb, var(--warn) 16%, var(--card)); }
.eg-stub .eg-box { fill:var(--bg); stroke-dasharray:4 3; }
.eg-node.ignored { opacity:.45; }
.eg-prio.p-urgent { fill:var(--bad); }
.eg-prio.p-high { fill:#e16f24; }
.eg-prio.p-medium { fill:var(--accent); }
.eg-prio.p-low { fill:var(--muted); }
.eg-prio.p-none { fill:transparent; }
.eg-key { fill:var(--accent); font-weight:600; }
.eg-sum { fill:var(--fg); }
.eg-unlocks { fill:var(--muted); }
.eg-unlocks.eg-many { fill:var(--bad); font-weight:600; }
.eg-points, .eg-sep { fill:var(--muted); }
.eg-unpointed { opacity:.6; }
.eg-edge path { fill:none; stroke:var(--line); stroke-width:1.5; }
.eg-edge circle { fill:var(--line); }
.eg-edge.eg-broken path { stroke:var(--bad); stroke-dasharray:3 3; }
.eg-svg.tracing .eg-node:not(.lit), .eg-svg.tracing .eg-edge:not(.lit) { opacity:.2; }
.eg-edge.lit path { stroke:var(--fg); stroke-width:2; }
.eg-edge.lit circle { fill:var(--fg); }
.eg-svg.filtering:not(.tracing) .eg-node:not(.hit),
.eg-svg.filtering:not(.tracing) .eg-edge:not(.hit) { opacity:.2; }
.eg-card[hidden], .eg-grid[hidden] { display:none; }
.eg-hc { position:fixed; z-index:20; max-width:min(480px, calc(100vw - 16px)); padding:8px 10px;
  background:var(--card); border:1px solid var(--line); border-radius:6px;
  box-shadow:0 4px 14px rgba(0,0,0,.18); font-size:12px; pointer-events:none; }
.eg-hc[hidden] { display:none; }
.eg-hc-head { color:var(--accent); font-weight:600; }
.eg-hc-sum { font-weight:600; margin:2px 0 4px; }
.eg-hc-row { color:var(--muted); }
.eg-hc-desc { margin-top:6px; white-space:pre-line; line-height:1.45;
  max-height:16em; overflow:hidden; }
.eg-hc-desc.eg-clip { -webkit-mask-image:linear-gradient(#000 70%, transparent);
  mask-image:linear-gradient(#000 70%, transparent); }
"""

# Hover over a task, or keyboard focus on its link, dims all but its
# ancestors and descendants, and shows its hover card beside its box.
JS = """
(function () {
  var root = document.getElementById('epic-graph');
  if (!root) return;
  function graphOf(svg) {
    if (svg._eg) return svg._eg;
    var up = {}, down = {}, edges = svg.querySelectorAll('.eg-edge');
    for (var i = 0; i < edges.length; i++) {
      var a = edges[i].getAttribute('data-from'), b = edges[i].getAttribute('data-to');
      (down[a] = down[a] || []).push(b);
      (up[b] = up[b] || []).push(a);
    }
    svg._eg = { up: up, down: down, edges: edges };
    return svg._eg;
  }
  function reach(start, next) {
    var seen = {}, stack = [start];
    seen[start] = true;
    while (stack.length) {
      var n = stack.pop(), out = next[n] || [];
      for (var i = 0; i < out.length; i++) {
        if (!seen[out[i]]) { seen[out[i]] = true; stack.push(out[i]); }
      }
    }
    return seen;
  }
  function hideCards() {
    var shown = root.querySelectorAll('.eg-hc:not([hidden])');
    for (var i = 0; i < shown.length; i++) shown[i].hidden = true;
  }
  function showCard(node) {
    var card = document.getElementById('eg-hc-' + node.getAttribute('data-key'));
    var box = node.querySelector('.eg-box');
    if (!card || !box) return;
    card.style.left = '0px';
    card.style.top = '0px';
    card.hidden = false;
    var desc = card.querySelector('.eg-hc-desc');
    if (desc) desc.classList.toggle('eg-clip', desc.scrollHeight > desc.clientHeight + 1);
    var r = box.getBoundingClientRect(), w = card.offsetWidth, h = card.offsetHeight;
    var vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    var left = r.right + 8;
    if (left + w > vw - 8) left = r.left - w - 8;
    left = Math.max(8, Math.min(left, vw - w - 8));
    var top = Math.max(8, Math.min(r.top, vh - h - 8));
    card.style.left = left + 'px';
    card.style.top = top + 'px';
  }
  function clear(svg) {
    hideCards();
    svg.classList.remove('tracing');
    var lit = svg.querySelectorAll('.lit');
    for (var i = 0; i < lit.length; i++) lit[i].classList.remove('lit');
  }
  function trace(node) {
    var svg = node.closest('svg'), g = graphOf(svg), key = node.getAttribute('data-key');
    var anc = reach(key, g.up), desc = reach(key, g.down);
    clear(svg);
    svg.classList.add('tracing');
    var nodes = svg.querySelectorAll('.eg-node');
    for (var i = 0; i < nodes.length; i++) {
      var k = nodes[i].getAttribute('data-key');
      if (anc[k] || desc[k]) nodes[i].classList.add('lit');
    }
    for (var j = 0; j < g.edges.length; j++) {
      var a = g.edges[j].getAttribute('data-from'), b = g.edges[j].getAttribute('data-to');
      if ((anc[a] && anc[b]) || (desc[a] && desc[b])) g.edges[j].classList.add('lit');
    }
    showCard(node);
  }
  // The header's query box (query_box.py) calls this with the checked query.
  // A card answers the query's words and unscoped terms (an initiative's
  // status: is its own); epic- terms pick the epic rows on an initiative,
  // hiding one none of whose rows answer. The sort orders cards and rows. The epic
  // page's graph only dims what the words miss.
  function filter(q) {
    var Q = window.dashQuery;
    var cards = Array.prototype.slice.call(root.querySelectorAll('.eg-card')), shown = 0;
    var lists = root.querySelectorAll('.eg-ini-epics');
    for (var l = 0; l < lists.length; l++) {
      var limit = +lists[l].dataset.limit || 4;
      var rows = Array.prototype.slice.call(lists[l].querySelectorAll('li[data-qitem]'));
      Q.order(rows, q.sort);
      // order() moves the elements, not this array: read them back sorted.
      rows = Array.prototype.slice.call(lists[l].querySelectorAll('li[data-qitem]'));
      var left = rows.filter(function (li) { return Q.matchFields(li, q); });
      rows.forEach(function (li) {
        var at = left.indexOf(li);
        li.hidden = at < 0 || at >= limit;
      });
      lists[l].dataset.left = left.length;
      var more = lists[l].querySelector('.eg-more'), extra = left.length - limit;
      if (more) {
        more.textContent = '+' + extra + ' more';
        more.hidden = extra <= 0;
      }
    }
    var rowTerms = q.terms.some(function (t) { return t.scope === 'epic'; });
    cards.forEach(function (c) {
      var hit = Q.matches(c, q);
      if (hit && rowTerms && c.classList.contains('eg-ini-card')) {
        var list = c.querySelector('.eg-ini-epics');
        hit = !!list && +list.dataset.left > 0;
      }
      c.hidden = !hit;
      if (hit) shown++;
    });
    Q.order(cards, q.sort);
    var grids = root.querySelectorAll('.eg-grid');
    for (var g = 0; g < grids.length; g++) {
      var n = grids[g].querySelectorAll('.eg-card:not([hidden])').length;
      grids[g].hidden = q.filtering && n === 0;
      var h = grids[g].previousElementSibling;
      if (h && h.classList.contains('eg-group')) {
        if (!h.dataset.base) h.dataset.base = h.textContent.replace(/\\s*\\(\\d+\\)$/, '');
        h.textContent = h.dataset.base + ' (' + n + ')';
        h.hidden = grids[g].hidden;
      }
    }
    var none = root.querySelector('.eg-nomatch');
    if (none) none.hidden = !(q.filtering && cards.length && shown === 0);
    var words = q.words.length > 0;
    var svgs = root.querySelectorAll('.eg-svg');
    for (var s = 0; s < svgs.length; s++) {
      var hits = {}, nodes = svgs[s].querySelectorAll('.eg-node');
      for (var j = 0; j < nodes.length; j++) {
        var on = words && Q.matchText(nodes[j], q);
        nodes[j].classList.toggle('hit', on);
        if (on) hits[nodes[j].getAttribute('data-key')] = true;
      }
      var edges = svgs[s].querySelectorAll('.eg-edge');
      for (var k = 0; k < edges.length; k++) {
        edges[k].classList.toggle('hit', !!(hits[edges[k].getAttribute('data-from')]
          && hits[edges[k].getAttribute('data-to')]));
      }
      svgs[s].classList.toggle('filtering', words);
    }
  }
  (window.filterHooks = window.filterHooks || []).push(filter);
  if (window.cardFilter) window.cardFilter.apply();
  window.addEventListener('scroll', hideCards, true);
  root.addEventListener('mouseover', function (e) {
    var node = e.target.closest('.eg-node');
    if (node) trace(node);
  });
  root.addEventListener('mouseout', function (e) {
    var node = e.target.closest('.eg-node');
    if (!node) return;
    var to = e.relatedTarget;
    if (to && to.closest && to.closest('.eg-node') === node) return;
    clear(node.closest('svg'));
  });
  root.addEventListener('focusin', function (e) {
    var node = e.target.closest('.eg-node');
    if (node) trace(node);
  });
  // The graph's ignore control is an SVG group (_node_ignore), which Enter
  // and Space do not click as they would a button.
  root.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var ign = e.target.closest && e.target.closest('.eg-ign');
    if (!ign) return;
    e.preventDefault();
    ign.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
  root.addEventListener('focusout', function (e) {
    var node = e.target.closest('.eg-node');
    if (node) clear(node.closest('svg'));
  });
})();
"""
