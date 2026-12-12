"""Pixel geometry for one epic's blocking graph: pure functions, no HTML.

epic_graph.build() decides which row each task sits in and the order within
each row, including the pass-through slot every long edge has in the rows it
crosses. plan() turns that into positions and edge paths:

- Every card and every long edge's slot sits in a column of one grid, as wide
  as the widest card plus a gap, so cards line up in strict columns and each
  long edge runs as one straight vertical line down its own column. Columns
  come from Brandes and Köpf's "Fast and Simple Horizontal Coordinate
  Assignment" (GD 2001) in whole-column units: compacted to the left and to
  the right, upward and downward, then each item's median two averaged and
  rounded down. Rounding down the average of two placements that keep
  neighbours a column apart still keeps them a column apart. An item lines
  up with its leftmost neighbour; among orderings with equally few
  crossings, epic_graph puts heavier blockers left, so the chain that gates
  the most work usually runs straight down the left edge.
- In each gap between two rows, horizontal runs get tracks. Runs leaving one
  blocker or entering one task share a track as a single bar; any other two
  runs that would meet get different tracks, so each blocker's line can be
  followed to its task. A gap grows when it needs more tracks.
"""

from dataclasses import dataclass
from typing import Any

from epic_graph import SLOT

NODE_H = 52
ROW_GAP = 44
CARD_GAP = 40
TRACK = 10
PAD = 12


@dataclass(frozen=True)
class Plan:
    """Where everything goes. `pos` maps each node and slot to its left x,
    top y and width; `paths` maps each edge's (from, to) to its SVG path."""

    pos: dict[str, tuple[int, int, int]]
    row_y: list[int]
    paths: dict[tuple[str, str], str]
    width: int
    height: int


def plan(
    lanes: list[list[str]],
    edges: list[dict[str, Any]],
    widths: dict[str, int],
    left: int = 0,
) -> Plan:
    """Lay out `lanes` (each row's keys and slots, left to right) with each
    node at the width `widths` gives it, starting `left` pixels in."""
    col = _place(lanes, edges)
    widest = max((widths.get(k, 0) for row in lanes for k in row), default=0)
    pitch = widest + CARD_GAP
    width_of = {k: widths.get(k, 0) for k in col}
    row_of = {k: r for r, row in enumerate(lanes) for k in row}
    mid = {k: left + col[k] * pitch + widest // 2 for k in col}
    x_of = {k: mid[k] - width_of[k] // 2 for k in col}

    runs = [_run(e) for e in edges if not e["broken"]]
    tracks = _tracks(runs, mid, row_of)
    counts = _track_counts(tracks, len(lanes))
    gap_h = [max(ROW_GAP, (n + 1) * TRACK) for n in counts]
    row_y = [PAD]
    for gap in gap_h[: max(0, len(lanes) - 1)]:
        row_y.append(row_y[-1] + NODE_H + gap)

    pos = {k: (x_of[k], row_y[row_of[k]], width_of[k]) for k in col}
    paths: dict[tuple[str, str], str] = {}
    for e in edges:
        key = (e["from"], e["to"])
        if e["broken"]:
            paths[key] = _broken_path(pos[e["from"]], pos[e["to"]])
        else:
            paths[key] = _path(_run(e), pos, row_of, row_y, gap_h, counts, tracks)
    height = (row_y[-1] + NODE_H + PAD) if lanes else 2 * PAD
    right = left + (max(col.values()) * pitch + widest if col else 0)
    return Plan(pos, row_y, paths, right + PAD, height)


def _place(lanes: list[list[str]], edges: list[dict[str, Any]]) -> dict[str, int]:
    """Each item's column, by Brandes and Köpf: four placements, aligned
    upward or downward and packed to the left or the right, then each item's
    median two averaged and rounded down. Alignment is computed once per
    vertical direction, on the rows as `lanes` orders them, and both packs
    share it: a task lines up with its leftmost blocker in `lanes`, which
    the row order makes the heaviest it can, unless that would cross
    another line, so lanes run straight and the median usually keeps a
    task under that blocker."""
    up: dict[str, list[str]] = {}
    down: dict[str, list[str]] = {}
    for e in edges:
        if e["broken"]:
            continue
        run = _run(e)
        for a, b in zip(run, run[1:]):
            up.setdefault(b, []).append(a)
            down.setdefault(a, []).append(b)
    marked = _conflicts(lanes, down)
    layouts = []
    for upward in (True, False):
        walk = lanes if upward else lanes[::-1]
        block = _align(walk, up if upward else down, marked, upward)
        for leftward in (True, False):
            rows = [row if leftward else row[::-1] for row in walk]
            x = _pack(rows, block)
            layouts.append((leftward, x if leftward else {k: -v for k, v in x.items()}))

    extent = [
        (min(x.values(), default=0), max(x.values(), default=0)) for _, x in layouts
    ]
    narrow = min(range(4), key=lambda i: extent[i][1] - extent[i][0])
    shifted = []
    for (leftward, x), (lo, hi) in zip(layouts, extent):
        by = extent[narrow][0] - lo if leftward else extent[narrow][1] - hi
        shifted.append({k: v + by for k, v in x.items()})
    col = {}
    for k in shifted[0]:
        v = sorted(x[k] for x in shifted)
        col[k] = (v[1] + v[2]) // 2
    lo = min(col.values(), default=0)
    return {k: v - lo for k, v in col.items()}


def _conflicts(
    lanes: list[list[str]], down: dict[str, list[str]]
) -> set[tuple[str, str]]:
    """Segments that cross a long edge's inner segment (slot to slot). They
    may not be used to align, so the long edge keeps its straight line."""
    pos = {k: i for row in lanes for i, k in enumerate(row)}
    marked: set[tuple[str, str]] = set()
    for row in lanes:
        segs = [(a, b) for a in row for b in down.get(a, [])]
        inner = [(a, b) for a, b in segs if SLOT in a and SLOT in b]
        for a, b in segs:
            if SLOT in a and SLOT in b:
                continue
            for c, d in inner:
                if (pos[a] - pos[c]) * (pos[b] - pos[d]) < 0:
                    marked.add((a, b))
    return marked


def _align(
    rows: list[list[str]],
    nbrs: dict[str, list[str]],
    marked: set[tuple[str, str]],
    upward: bool,
) -> dict[str, str]:
    """Each item's block: walking the rows in order, left to right, line an
    item up with its leftmost neighbour in the row before, unless that
    crosses a line already drawn or a long edge's inner segment. Walking
    downward the item is a blocker and its neighbours are the tasks it
    blocks; it takes one only when it is that task's leftmost blocker, so
    both walks pair a task with its leftmost blocker. There is no fallback
    to the next neighbour: an item lines up with its leftmost neighbour or
    with none."""
    pos = {k: i for row in rows for i, k in enumerate(row)}
    root = {k: k for row in rows for k in row}
    first: dict[str, str] = {}
    if not upward:
        for v in sorted(nbrs, key=pos.__getitem__, reverse=True):
            for u in nbrs[v]:
                first[u] = v
    for row in rows[1:]:
        last = -1
        for v in row:
            ns = sorted(nbrs.get(v, []), key=pos.__getitem__)
            ns = [u for u in ns if upward or first.get(u) == v]
            for u in ns[:1]:
                seg = (u, v) if upward else (v, u)
                if root[v] == v and seg not in marked and pos[u] > last:
                    root[v] = root[u]
                    last = pos[u]
    return root


def _pack(rows: list[list[str]], block: dict[str, str]) -> dict[str, int]:
    """Pack blocks as far left as each row's order allows, one column apart."""
    order, succ = _constraints(rows, block)
    if order is None:
        block = {k: k for k in block}
        order, succ = _constraints(rows, block)
    x = {b: 0 for b in block.values()}
    for b in order or []:
        for c in succ.get(b, set()):
            x[c] = max(x[c], x[b] + 1)
    return {k: x[block[k]] for k in block}


def _constraints(
    lanes: list[list[str]], block: dict[str, str]
) -> tuple["list[str] | None", dict[str, set[str]]]:
    """The left-of constraints between blocks, and a topological order of
    the blocks, or None when the alignment made the constraints cyclic."""
    blocks = set(block.values())
    succ: dict[str, set[str]] = {}
    indegree = dict.fromkeys(blocks, 0)
    for row in lanes:
        for a, b in zip(row, row[1:]):
            ba, bb = block[a], block[b]
            if bb not in succ.setdefault(ba, set()):
                succ[ba].add(bb)
                indegree[bb] += 1
    ready = sorted(b for b, n in indegree.items() if n == 0)
    order: list[str] = []
    while ready:
        b = ready.pop(0)
        order.append(b)
        for c in sorted(succ.get(b, set())):
            indegree[c] -= 1
            if indegree[c] == 0:
                ready.append(c)
        ready.sort()
    return (order if len(order) == len(blocks) else None), succ


def _run(e: dict[str, Any]) -> list[str]:
    """The items an edge passes through, top to bottom: its blocker, its
    slots, the task it blocks."""
    return [e["from"], *e["via"], e["to"]]


def _tracks(
    runs: list[list[str]], mid: dict[str, int], row_of: dict[str, int]
) -> dict[tuple[str, str, int], int]:
    """A track for each horizontal run, keyed by (from, to, gap), where gap r
    lies below row r. Runs leaving the same item or entering the same item
    may share a track, as one bar; runs whose spans overlap or touch and
    share neither end get different tracks, so no bar joins two unrelated
    lines."""
    Span = tuple[int, int, str, str]
    by_gap: dict[int, list[tuple[int, int, str, str, str, str]]] = {}
    for run in runs:
        for a, b in zip(run, run[1:]):
            xa, xb = mid[a], mid[b]
            if xa != xb:
                by_gap.setdefault(row_of[a], []).append(
                    (min(xa, xb), max(xa, xb), a, b, run[0], run[-1])
                )
    out: dict[tuple[str, str, int], int] = {}
    for gap, spans in by_gap.items():
        tracks: list[list[Span]] = []
        for lo, hi, a, b, src, dst in sorted(spans):
            fits = (
                i
                for i, held in enumerate(tracks)
                if all(h < lo or hi < s or a == ha or b == hb for s, h, ha, hb in held)
            )
            track = next(fits, len(tracks))
            if track == len(tracks):
                tracks.append([])
            tracks[track].append((lo, hi, a, b))
            out[(src, dst, gap)] = track
    return out


def _track_counts(tracks: dict[tuple[str, str, int], int], rows: int) -> list[int]:
    """How many tracks each gap needs."""
    counts = [0] * max(0, rows - 1)
    for (_, _, gap), track in tracks.items():
        counts[gap] = max(counts[gap], track + 1)
    return counts


def _path(
    run: list[str],
    pos: dict[str, tuple[int, int, int]],
    row_of: dict[str, int],
    row_y: list[int],
    gap_h: list[int],
    counts: list[int],
    tracks: dict[tuple[str, str, int], int],
) -> str:
    """Down from the blocker, across on this edge's track in each gap it
    changes x in, and straight down through its slots to the task."""
    x, y, w = pos[run[0]]
    here = x + w // 2
    d = f"M{here} {y + NODE_H}"
    for a, b in zip(run, run[1:]):
        bx, top, bw = pos[b]
        there = bx + bw // 2
        if there != here:
            gap = row_of[a]
            track = tracks[(run[0], run[-1], gap)]
            ty = row_y[gap] + NODE_H + (track + 1) * gap_h[gap] // (counts[gap] + 1)
            d += f" V{ty} H{there}"
            here = there
        d += f" V{top - 3}" if b == run[-1] else f" V{top + NODE_H}"
    return d


def _broken_path(src: tuple[int, int, int], dst: tuple[int, int, int]) -> str:
    """An edge the cycle breaker set aside: it can point back up, so it gets
    no track; dashed in the page, it only has to be visible."""
    sx, sy, sw = src
    tx, ty, tw = dst
    mid = ty - ROW_GAP // 2
    return f"M{sx + sw // 2} {sy + NODE_H} V{mid} H{tx + tw // 2} V{ty - 3}"
