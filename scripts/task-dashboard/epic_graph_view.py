"""The Epic graph tab, in two views: one initiative's epics as summary
cards, and one epic's open tasks as a top-down blocking graph drawn in inline
SVG.

dev_docs/designs/2026-11-30-epic-blocking-graph.md is the spec, except that
the cards and the graph are separate pages (#1607); the facts come from
epic_initiatives.build() and epic_graph.build(), and this module only draws
them.

The initiative is `?initiative=<KEY>`, else the one whose epics hold the
most open tasks. `?epic=<KEY>` swaps the cards for that one epic's graph,
and each card links there. Width is a task's story points when it has them
and a fixed width otherwise. A box's corner shows the task's points, and
↓N, the open tasks it holds up, only where it fans out to two or more. A row wider than the page scrolls sideways
rather than wrapping, so a row stays one blocking depth.
"""

import html
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import epic_graph
import epic_initiatives
import include
import score
import views

_e = html.escape

NODE_H = 52
ROW_GAP = 44
COL_GAP = 16
GUTTER = 96
PAD = 12
FIXED_W = 170
MIN_W = 130
MAX_W = 250
PER_POINT = 12
# A long edge's pass-through column.
SLOT_W = 12
# A chain at least this deep is highlighted on its card.
DEEP_CHAIN = 8
# A task holding up at least this many open items has its ↓N emphasised.
MANY_UNLOCKS = 5
REF = ' class="ref"'

_PRIORITY_CLASS = {"urgent": "p-urgent", "high": "p-high", "medium": "p-medium"}


def _priority_class(name: "str | None") -> str:
    level = score.jira_priority(name)
    return _PRIORITY_CLASS.get(level or "", "p-low" if level else "p-none")


def _q(bits: "list[Any]") -> str:
    """The text the header's filter box matches, as a data-q attribute."""
    text = " ".join(str(b) for b in bits if b).lower()
    return f' data-q="{_e(text)}"'


def _jira(m: views.Mirror, key: str) -> str:
    return f"https://{m.cfg['jira']['site']}/browse/{key}"


def _ext(href: str, inner: str, attrs: str = "") -> str:
    return f'<a href="{_e(href)}" target="_blank" rel="noopener"{attrs}>{inner}</a>'


def _width(points: Any) -> int:
    if not isinstance(points, (int, float)) or isinstance(points, bool):
        return FIXED_W
    return int(max(MIN_W, min(MAX_W, MIN_W + PER_POINT * points)))


def _clip(text: str, width: int) -> str:
    room = max(4, (width - 20) // 7)
    return text if len(text) <= room else text[: room - 1] + "…"


def render(m: views.Mirror, inc: include.Include) -> str:
    if not inc.has(views.TICKETS):
        return views._lane("epic-graph", None, [], "", views.TICKETS, inc)
    model = epic_initiatives.build(m)
    asked = _param(m.query, "initiative")
    ini = epic_initiatives.select(model, asked) if asked else None
    if ini is None:
        ini = epic_initiatives.select(model)
    asked_epic = _param(m.query, "epic")
    if asked_epic:
        epic = _find_epic(model, ini, asked_epic)
        if epic is not None:
            return f'<div id="epic-graph">{_epic_page(m, epic, model["done_window_days"])}</div>'
    out = ['<div id="epic-graph">']
    if asked and (ini is None or ini["key"] != asked):
        out.append(f'<p class="note">No initiative {_e(asked)} in the mirror.</p>')
    if asked_epic:
        out.append(f'<p class="note">No epic {_e(asked_epic)} in the mirror.</p>')
    out.append(_picker(model, ini, m.query))
    epics = list(ini["epics"]) if ini else []
    unattached = model["unattached"]
    shown = epics + unattached["epics"]
    scale = max((e["total"] for e in shown), default=0)
    window = model["done_window_days"]
    to_epic = _epic_href(m.query, ini)
    if ini is not None:
        out.append(_initiative_head(m, ini))
        if epics:
            cards = "".join(_card(m, e, scale, window, to_epic) for e in epics)
            out.append(f'<div class="eg-grid">{cards}</div>')
        else:
            out.append('<p class="empty">The mirror places no epic under it.</p>')
    if unattached["count"]:
        n = unattached["count"]
        out.append(
            f'<p class="note eg-unattached-note">{n} epic{"s" if n != 1 else ""}'
            f" in the mirror {'have' if n != 1 else 'has'} no known initiative;"
            " see Unattached epics.</p>"
        )
        cards = "".join(
            _card(m, e, scale, window, to_epic) for e in unattached["epics"]
        )
        out.append(
            f'<h2 class="eg-group">Unattached epics ({n})</h2>'
            f'<div class="eg-grid">{cards}</div>'
        )
    if not shown:
        out.append('<p class="empty">The mirror holds no epic.</p>')
    else:
        out.append('<p class="empty eg-nomatch" hidden>No epic matches the filter.</p>')
    out.append("</div>")
    return "".join(out)


def _param(query: "dict[str, list[str]]", name: str) -> "str | None":
    return (query.get(name) or [""])[0].strip() or None


def _find_epic(
    model: dict[str, Any], ini: "dict[str, Any] | None", key: str
) -> "dict[str, Any] | None":
    """The selected initiative's epic first, then any other the model holds."""
    groups = ([ini] if ini else []) + model["initiatives"] + [model["unattached"]]
    for group in groups:
        for e in group["epics"]:
            if e["key"] == key:
                return e
    return None


def _kept(query: "dict[str, list[str]]", *drop: str) -> list[tuple[str, str]]:
    return [(k, v) for k, vs in query.items() if k not in drop for v in vs]


def _href(pairs: list[tuple[str, str]]) -> str:
    return "?" + urlencode(pairs, safe=",") if pairs else "/epic-graph"


def _epic_href(
    query: "dict[str, list[str]]", ini: "dict[str, Any] | None"
) -> "Callable[[str], str]":
    """A card's link to its epic page: the request's other query parameters,
    then the initiative shown, then the epic."""
    kept = _kept(query, "initiative", "epic")
    if ini is not None:
        kept.append(("initiative", ini["key"]))
    return lambda key: _href(kept + [("epic", key)])


def _picker(
    model: dict[str, Any],
    ini: "dict[str, Any] | None",
    query: "dict[str, list[str]]",
) -> str:
    """Links to the other initiatives, keeping the request's other query
    parameters (a URL `?include=` among them), as include.href does."""
    others = [i for i in model["initiatives"] if ini is None or i["key"] != ini["key"]]
    if not others:
        return ""
    kept = _kept(query, "initiative", "epic")
    links = " · ".join(
        f'<a href="{_e(_href(kept + [("initiative", i["key"])]))}">{_e(i["key"])}</a>'
        f' <span class="note">{_e(i["summary"] or "")}</span>'
        for i in others
    )
    return f'<p class="eg-picker">Other initiatives: {links}</p>'


def _epic_page(m: views.Mirror, e: dict[str, Any], window: int) -> str:
    key = e["key"]
    back = _href(_kept(m.query, "epic"))
    status = f' <span class="note">{_e(e["status"])}</span>' if e["status"] else ""
    return (
        f'<p class="eg-back"><a href="{_e(back)}">← All epics</a></p>'
        f'<h2 class="eg-epic">{_e(e["summary"] or key)} '
        f"{_ext(_jira(m, key), _e(key), REF)}{status}</h2>"
        f"{_counts(e, window)}{_graph(m, e)}"
    )


def _initiative_head(m: views.Mirror, ini: dict[str, Any]) -> str:
    status = f' <span class="note">{_e(ini["status"])}</span>' if ini["status"] else ""
    return (
        f'<h2 class="eg-ini">{_e(ini["summary"] or ini["key"])} '
        f"{_ext(_jira(m, ini['key']), _e(ini['key']), REF)}{status}</h2>"
    )


def _counts(e: dict[str, Any], window: int) -> str:
    done = f"{e['done']} done in the last {window} days"
    deep = " eg-deep" if e["chain_depth"] >= DEEP_CHAIN else ""
    notes = []
    for w in e.get("waits_on") or []:
        notes.append(f"waits on {_e(', '.join(w['items']))} ({_e(w['epic'])})")
    if e["cyclic"]:
        notes.append("has a blocking cycle")
    note = "".join(f'<div class="note eg-warn">{n}</div>' for n in notes)
    return (
        f'<div class="eg-counts">{e["total"]} tasks · {done}'
        f" · {e['doing']} doing · {e['to_do']} to do</div>"
        f'<div class="eg-counts">{e["ready"]} ready · {e["blocked"]} blocked'
        f' · <span class="eg-chain{deep}">chain {e["chain_depth"]} deep</span></div>'
        f"{note}"
    )


def _card(
    m: views.Mirror,
    e: dict[str, Any],
    scale: int,
    window: int,
    to_epic: "Callable[[str], str]",
) -> str:
    key = e["key"]
    pct = 100 * e["total"] / scale if scale else 0
    segs = "".join(
        f'<span class="{cls}" style="flex:{n}"></span>'
        for cls, n in (
            ("s-done", e["done"]),
            ("s-doing", e["doing"]),
            ("s-todo", e["to_do"]),
        )
        if n
    )
    status = f" · {_e(e['status'])}" if e["status"] else ""
    ignored = " ignored" if e["ignored"] else ""
    waits = [
        f"waits on {', '.join(w['items'])} {w['epic']}" for w in e.get("waits_on") or []
    ]
    return (
        f'<div class="eg-card {_priority_class(e["priority"])}{ignored}"'
        f' data-epic="{_e(key)}"{_q([key, e["summary"], *waits])}>'
        f'<a class="eg-title" href="{_e(to_epic(key))}">{_e(e["summary"] or key)}</a>'
        f'<div class="note">{_ext(_jira(m, key), _e(key), REF)}{status}</div>'
        f'<div class="eg-bar" style="width:{pct:.1f}%">{segs}</div>'
        f"{_counts(e, window)}</div>"
    )


def _graph(m: views.Mirror, e: dict[str, Any]) -> str:
    g = e["graph"]
    head = (
        f'<h3>Blocking graph <span class="note">{g["counts"]["open"]} open'
        f" · {g['counts']['done']} done hidden</span></h3>"
    )
    attrs = f'class="eg-graph" data-epic="{_e(e["key"])}"'
    if not g["nodes"]:
        return f'<section {attrs}>{head}<p class="empty">No open tasks.</p></section>'
    cards = "".join(hover_card(n) for n in g["nodes"])
    return (
        f'<section {attrs}>{head}<div class="eg-scroll">{svg(m, g)}</div>'
        f'<div class="eg-hcs">{cards}</div></section>'
    )


def _card_id(key: str) -> str:
    return f"eg-hc-{key}"


def _day(value: Any) -> "str | None":
    return value[:10] if isinstance(value, str) and value else None


def hover_card(n: dict[str, Any]) -> str:
    """A task's hover card, hidden until its box is hovered or focused.

    Every value is escaped here; the page's script only shows and places it.
    """
    key = n["key"]
    head = " · ".join(_e(s) for s in (key, n.get("issue_type")) if s)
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
    if n["blockers"]:
        rows.append(_row(["Blocked by: " + ", ".join(n["blockers"])]))
    rows.append(_row([f"Unlocks {n['unlocks']}"]))
    rows.append(_row(dates))
    if n["stub"]:
        rows.append(_row(["Outside this epic"]))
    if n.get("description"):
        rows.append(f'<div class="eg-hc-desc">{_e(n["description"])}</div>')
    return (
        f'<div class="eg-hc" id="{_e(_card_id(key))}" data-for="{_e(key)}"'
        f' role="tooltip" hidden>{"".join(rows)}</div>'
    )


def _row(bits: "list[Any]") -> str:
    shown = [_e(str(b)) for b in bits if b]
    return f'<div class="eg-hc-row">{" · ".join(shown)}</div>' if shown else ""


def layout(g: dict[str, Any]) -> tuple[dict[str, tuple[int, int, int]], int, int]:
    """Each node's (x, y, width), and the drawing's width and height.

    Rows stack down from the top; each row is centred in the widest one. A
    long edge's pass-through slot takes a narrow column of its own.
    """
    widths = {n["key"]: _width(n["points"]) for n in g["nodes"]}
    for lane in g["lanes"]:
        widths.update((k, SLOT_W) for k in lane if k not in widths)
    row_w = [
        sum(widths[k] for k in row) + COL_GAP * max(0, len(row) - 1)
        for row in g["lanes"]
    ]
    inner = max(row_w, default=0)
    pos: dict[str, tuple[int, int, int]] = {}
    for r, row in enumerate(g["lanes"]):
        x = GUTTER + (inner - row_w[r]) // 2
        y = PAD + r * (NODE_H + ROW_GAP)
        for k in row:
            pos[k] = (x, y, widths[k])
            x += widths[k] + COL_GAP
    height = PAD * 2 + len(g["rows"]) * NODE_H + max(0, len(g["rows"]) - 1) * ROW_GAP
    return pos, GUTTER + inner + PAD, height


def svg(m: views.Mirror, g: dict[str, Any]) -> str:
    pos, width, height = layout(g)
    parts = [
        f'<svg class="eg-svg" width="{width}" height="{height}"'
        f' viewBox="0 0 {width} {height}">'
    ]
    for r, row in enumerate(g["rows"]):
        y = PAD + r * (NODE_H + ROW_GAP) + NODE_H // 2
        label = "Ready" if r == 0 else f"Depth {r}"
        parts.append(
            f'<text class="eg-row" x="8" y="{y}">{label}</text>'
            f'<text class="eg-row eg-n" x="8" y="{y + 14}">{len(row)}'
            f" item{'s' if len(row) != 1 else ''}</text>"
        )
    for edge in g["edges"]:
        x1, y1, w1 = pos[edge["from"]]
        d = f"M{x1 + w1 // 2} {y1 + NODE_H}"
        for slot in edge["via"]:
            x, y, w = pos[slot]
            d += f" V{y - ROW_GAP // 2} H{x + w // 2} V{y + NODE_H}"
        x2, y2, w2 = pos[edge["to"]]
        tx, ty = x2 + w2 // 2, y2
        cls = "eg-edge eg-broken" if edge["broken"] else "eg-edge"
        parts.append(
            f'<g class="{cls}" data-from="{_e(edge["from"])}" data-to="{_e(edge["to"])}">'
            f'<path d="{d} V{ty - ROW_GAP // 2} H{tx} V{ty - 3}"/>'
            f'<circle cx="{tx}" cy="{ty - 3}" r="3"/></g>'
        )
    for n in g["nodes"]:
        parts.append(_node(m, n, pos[n["key"]]))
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


def _node(m: views.Mirror, n: dict[str, Any], at: tuple[int, int, int]) -> str:
    x, y, w = at
    key = n["key"]
    classes = ["eg-node", f"eg-{n['state'].replace('_', '-')}"]
    if n["ignored"]:
        classes.append("ignored")
    if n["state"] == epic_graph.IN_PROGRESS or (
        not n["stub"] and n["status_category"] == "indeterminate"
    ):
        classes.append("eg-started")
    summary = n["summary"] or ""
    badge = ""
    parts = corner(n)
    if parts:
        spans = '<tspan class="eg-sep"> · </tspan>'.join(
            f'<tspan class="{cls}">{_e(text)}</tspan>' for text, cls in parts
        )
        badge = (
            f'<text class="eg-corner" x="{x + w - 8}" y="{y + 18}"'
            f' text-anchor="end">{spans}</text>'
        )
    described = f' aria-describedby="{_e(_card_id(key))}"'
    labels = n.get("labels") or []
    inner = (
        f'<rect class="eg-box" x="{x}" y="{y}" width="{w}" height="{NODE_H}" rx="6"/>'
        f'<rect class="eg-prio {_priority_class(n["priority"])}" x="{x}" y="{y}"'
        f' width="4" height="{NODE_H}" rx="2"/>'
        f'<text class="eg-key" x="{x + 12}" y="{y + 18}">{_e(key)}</text>'
        f"{badge}"
        f'<text class="eg-sum" x="{x + 12}" y="{y + 38}">{_e(_clip(summary, w))}</text>'
    )
    return (
        f'<g class="{" ".join(classes)}" data-key="{_e(key)}"'
        f"{_q([key, summary, n.get('status'), n.get('assignee'), *labels])}>"
        f"{_ext(_jira(m, key), inner, described)}</g>"
    )


CSS = """
#epic-graph .eg-picker { font-size:12px; }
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
  // The header's filter box (server.py) calls this with its lower-cased
  // query: the cards page hides what misses, the epic page only dims it.
  function filter(q) {
    var cards = root.querySelectorAll('.eg-card'), shown = 0;
    for (var i = 0; i < cards.length; i++) {
      var hit = !q || (cards[i].getAttribute('data-q') || '').indexOf(q) !== -1;
      cards[i].hidden = !hit;
      if (hit) shown++;
    }
    var grids = root.querySelectorAll('.eg-grid');
    for (var g = 0; g < grids.length; g++) {
      var n = grids[g].querySelectorAll('.eg-card:not([hidden])').length;
      grids[g].hidden = !!q && n === 0;
      var h = grids[g].previousElementSibling;
      if (h && h.classList.contains('eg-group')) {
        if (!h.dataset.base) h.dataset.base = h.textContent.replace(/\\s*\\(\\d+\\)$/, '');
        h.textContent = h.dataset.base + ' (' + n + ')';
      }
    }
    var none = root.querySelector('.eg-nomatch');
    if (none) none.hidden = !(q && cards.length && shown === 0);
    var svgs = root.querySelectorAll('.eg-svg');
    for (var s = 0; s < svgs.length; s++) {
      var hits = {}, nodes = svgs[s].querySelectorAll('.eg-node');
      for (var j = 0; j < nodes.length; j++) {
        var on = !!q && (nodes[j].getAttribute('data-q') || '').indexOf(q) !== -1;
        nodes[j].classList.toggle('hit', on);
        if (on) hits[nodes[j].getAttribute('data-key')] = true;
      }
      var edges = svgs[s].querySelectorAll('.eg-edge');
      for (var k = 0; k < edges.length; k++) {
        edges[k].classList.toggle('hit', !!(hits[edges[k].getAttribute('data-from')]
          && hits[edges[k].getAttribute('data-to')]));
      }
      svgs[s].classList.toggle('filtering', !!q);
    }
  }
  (window.filterHooks = window.filterHooks || []).push(filter);
  var box = document.getElementById('filter');
  if (box && box.value.trim() && window.cardFilter) window.cardFilter.apply();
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
  root.addEventListener('focusout', function (e) {
    var node = e.target.closest('.eg-node');
    if (node) clear(node.closest('svg'));
  });
})();
"""
