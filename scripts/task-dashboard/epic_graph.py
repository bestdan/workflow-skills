"""One epic's blocking graph: pure functions, no I/O, no HTML.

dev_docs/designs/2026-11-30-epic-blocking-graph.md ("Epic level" and
"Semantics the builder must pin down") is the spec. build() takes one epic's
tasks and the open Blocks edges touching them and returns a JSON-ready record
that the page and the agent view both read.

A task is a dict with `key`, `summary`, `status`, `status_category` (`new`,
`indeterminate` or `done`), `priority`, `points` (None when unset), `ignored`
and `blocked_by_signals`: score.is_blocked's label, Flagged and blocked-status
signals, without its link test, because the edges here carry that. An edge is
a `(blocker, blocked)` key pair for an open Blocks link. `outside` maps an
outside blocker's key to the `summary` and `status` its stub card shows. A
task or an `outside` entry may also carry the CARD_FIELDS its node passes
through: `url` is where its box links and `ref` the short name the box
shows, which an adapter sets because a key need not be either.
"""

from typing import Any

READY = "ready"
IN_PROGRESS = "in_progress"
BLOCKED = "blocked"
STUB = "stub"

# Passed through from a task, or an outside blocker's entry, to its node for
# the page's hover card.
CARD_FIELDS = (
    "url",
    "ref",
    "issue_type",
    "assignee",
    "labels",
    "due_date",
    "created",
    "updated",
    "description",
    # The open PRs standing for the task (workstream_prs.mark), else None.
    "prs",
)

# Joins a long edge's ends and row into the id of its pass-through slot; no
# Jira key contains it.
SLOT = "~"
# Ordering passes per starting order; each alternates direction.
SWEEPS = 8


def build(
    tasks: list[dict[str, Any]],
    edges: list[tuple[str, str]],
    outside: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    outside = outside or {}
    in_epic = {t["key"] for t in tasks}
    open_tasks = {t["key"]: t for t in tasks if t["status_category"] != "done"}
    done = len(tasks) - len(open_tasks)

    all_edges: set[tuple[str, str]] = set()
    for blocker, blocked in edges:
        if blocked not in open_tasks or blocker == blocked:
            continue
        if blocker in in_epic and blocker not in open_tasks:
            continue
        all_edges.add((blocker, blocked))
    stubs = sorted({b for b, _ in all_edges if b not in in_epic})

    broken = _break_cycles(sorted(open_tasks), all_edges)
    dag = all_edges - broken
    preds = _adjacency(dag, reverse=True)
    succs = _adjacency(dag, reverse=False)

    depth: dict[str, int] = {s: 0 for s in stubs}
    for key in sorted(open_tasks):
        _longest(key, preds, depth)
    internal_preds = {k: [p for p in v if p in open_tasks] for k, v in preds.items()}
    internal: dict[str, int] = {}
    for key in sorted(open_tasks):
        _longest(key, internal_preds, internal)

    blockers_of = _adjacency(all_edges, reverse=True)
    all_succs = _adjacency(all_edges, reverse=False)
    state: dict[str, str] = {s: STUB for s in stubs}
    for key, task in open_tasks.items():
        if blockers_of.get(key) or task.get("blocked_by_signals"):
            state[key] = BLOCKED
        elif task["status_category"] == "indeterminate":
            state[key] = IN_PROGRESS
        else:
            state[key] = READY

    row = dict(depth)
    for s in stubs:
        row[s] = max(0, min(depth[d] for d in succs[s]) - 1)
    unlocks = {k: _descendants(k, all_succs, open_tasks) for k in row}
    below: dict[str, int] = {}
    for key in sorted(row):
        _longest(key, succs, below)
    weight = {k: (unlocks[k], len(all_succs.get(k, []))) for k in row}
    rows, lanes, via = _order_rows(row, dag, weight)

    nodes = []
    for r, keys in enumerate(rows):
        for i, key in enumerate(keys):
            is_stub = key not in open_tasks
            src = outside.get(key, {}) if is_stub else open_tasks[key]
            nodes.append(
                {
                    "key": key,
                    "summary": src.get("summary"),
                    "status": src.get("status"),
                    "status_category": src.get("status_category"),
                    "priority": src.get("priority"),
                    "points": src.get("points"),
                    "ignored": bool(src.get("ignored")),
                    "stub": is_stub,
                    "state": state[key],
                    "depth": depth[key],
                    "internal_depth": None if is_stub else internal[key],
                    "row": r,
                    "order": i,
                    "unlocks": unlocks[key],
                    "blocks": len(all_succs.get(key, [])),
                    "blockers": blockers_of.get(key, []),
                    "unblocks": all_succs.get(key, []),
                    "below": below[key],
                    **{f: src.get(f) for f in CARD_FIELDS},
                }
            )

    counts = {
        s: sum(1 for k in open_tasks if state[k] == s)
        for s in (READY, IN_PROGRESS, BLOCKED)
    }
    return {
        "nodes": nodes,
        "edges": [
            {
                "from": b,
                "to": d,
                "broken": (b, d) in broken,
                "via": via.get((b, d), []),
            }
            for b, d in sorted(all_edges)
        ],
        "rows": rows,
        "lanes": lanes,
        "counts": {
            "open": len(open_tasks),
            "done": done,
            "stubs": len(stubs),
            **counts,
        },
        "chain_depth": max(internal.values()) + 1 if internal else 0,
        "cyclic": bool(broken),
    }


def _adjacency(edges: set[tuple[str, str]], reverse: bool) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for b, d in sorted(edges):
        src, dst = (d, b) if reverse else (b, d)
        out.setdefault(src, []).append(dst)
    return out


def _break_cycles(keys: list[str], edges: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """Remove one edge per cycle until none is left: the edge into the
    lexically smallest key on the first cycle a sorted DFS finds."""
    broken: set[tuple[str, str]] = set()
    while True:
        cycle = _find_cycle(keys, edges - broken)
        if not cycle:
            return broken
        target = min(cycle)
        i = cycle.index(target)
        broken.add((cycle[i - 1], target))


def _find_cycle(keys: list[str], edges: set[tuple[str, str]]) -> list[str]:
    succs = _adjacency(edges, reverse=False)
    colour: dict[str, int] = {}
    for start in keys:
        if start in colour:
            continue
        colour[start] = 1
        path = [start]
        stack = [iter(succs.get(start, []))]
        while stack:
            nxt = next(stack[-1], None)
            if nxt is None:
                colour[path.pop()] = 2
                stack.pop()
            elif colour.get(nxt) == 1:
                return path[path.index(nxt) :]
            elif nxt not in colour:
                colour[nxt] = 1
                path.append(nxt)
                stack.append(iter(succs.get(nxt, [])))
    return []


def _longest(key: str, preds: dict[str, list[str]], memo: dict[str, int]) -> None:
    """Longest-path depth over an acyclic predecessor map, iteratively so a
    long chain cannot hit the recursion limit."""
    stack = [key]
    while stack:
        node = stack[-1]
        if node in memo:
            stack.pop()
            continue
        pending = [p for p in preds.get(node, []) if p not in memo]
        if pending:
            stack.extend(pending)
            continue
        memo[node] = 1 + max((memo[p] for p in preds.get(node, [])), default=-1)
        stack.pop()


def _order_rows(
    row: dict[str, int],
    dag: set[tuple[str, str]],
    weight: dict[str, tuple[int, int]],
) -> tuple[list[list[str]], list[list[str]], dict[tuple[str, str], list[str]]]:
    """Order each row to cross as few edges as the heuristic finds.

    Sugiyama-style: an edge spanning several rows gets a pass-through slot in
    each row between, so it has room of its own; rows are then reordered by
    alternating down and up weighted-median sweeps with adjacent swaps
    (Gansner et al. 1993, as Graphviz dot does), from more than one starting
    order, keeping the ordering with the fewest crossings. One start is not
    enough: a node sometimes has to jump past several others at once, which
    no single sweep or swap does. Then neighbours swap where that takes an
    item out from under a bar it is not on, at no cost in crossings.

    Crossings come first; after them, heavy blockers go left and free tasks
    right, so what to start on reads from the left. `weight` is each key's
    (open items downstream, items it blocks directly): the first start
    sorts a row's unanchored items by it, heaviest first, and of an ordering
    and its mirror image, the one listing heavier items first wins, the
    first row that differs deciding, then key string order. Returns the rows
    of keys, the same rows with the slots in place, and each long edge's
    slots from top to bottom.
    """
    level = dict(row)
    unit: set[tuple[str, str]] = set()
    via: dict[tuple[str, str], list[str]] = {}
    for b, d in sorted(dag):
        prev = b
        for r in range(row[b] + 1, row[d]):
            slot = f"{b}{SLOT}{d}{SLOT}{r}"
            level[slot] = r
            via.setdefault((b, d), []).append(slot)
            unit.add((prev, slot))
            prev = slot
        unit.add((prev, d))
    up = _adjacency(unit, reverse=True)
    down = _adjacency(unit, reverse=False)
    first = _barycenter(level, up, weight)
    best: tuple[int, list[list[str]]] | None = None
    for start in (first, [list(reversed(keys)) for keys in first]):
        layers = [list(keys) for keys in start]
        for i in range(SWEEPS + 1):
            if i:
                downward = i % 2 == 1
                _sweep(layers, up if downward else down, downward, i % 4 >= 2)
                _transpose(layers, up, down)
            c = _crossings(layers, down)
            if best is None or c < best[0]:
                best = (c, [list(keys) for keys in layers])
            if best[0] == 0:
                break
        if best and best[0] == 0:
            break
    lanes = best[1] if best else []
    _clear_bars(lanes, up, down)
    mirror = [list(reversed(keys)) for keys in lanes]
    if _heavy_left(mirror, weight) < _heavy_left(lanes, weight):
        lanes = mirror
    return _real(lanes), lanes, via


def _clear_bars(
    layers: list[list[str]], up: dict[str, list[str]], down: dict[str, list[str]]
) -> None:
    """Swap neighbours in a row while a swap takes a card or lane out from
    under a bar it is not part of, without adding a crossing. Orderings with
    the same crossings can still differ here: a task between two siblings
    sits under their parent's bar, though nothing links it to that parent."""
    for _ in range(SWEEPS):
        improved = False
        for keys in layers:
            for i in range(len(keys) - 1):
                before = (_crossings(layers, down), _intruders(layers, up, down))
                keys[i], keys[i + 1] = keys[i + 1], keys[i]
                after = (_crossings(layers, down), _intruders(layers, up, down))
                if after[0] <= before[0] and after[1] < before[1]:
                    improved = True
                else:
                    keys[i], keys[i + 1] = keys[i + 1], keys[i]
        if not improved:
            return


def _intruders(
    layers: list[list[str]], up: dict[str, list[str]], down: dict[str, list[str]]
) -> int:
    """Items sitting between the ends of a bar they are not on: between two
    children of one parent, or between two parents of one child."""
    pos = {k: i for keys in layers for i, k in enumerate(keys)}
    row_of = {k: r for r, keys in enumerate(layers) for k in keys}
    total = 0
    for k, side in [(k, s) for k in pos for s in (down, up)]:
        ends = side.get(k, [])
        if len(ends) < 2:
            continue
        row = layers[row_of[ends[0]]]
        lo, hi = min(pos[e] for e in ends), max(pos[e] for e in ends)
        total += sum(1 for x in row[lo + 1 : hi] if x not in ends)
    return total


def _real(lanes: list[list[str]]) -> list[list[str]]:
    """The rows without their slots."""
    return [[k for k in keys if SLOT not in k] for keys in lanes]


def _heavy_left(
    lanes: list[list[str]], weight: dict[str, tuple[int, int]]
) -> list[list[tuple[int, int, str]]]:
    """The tie-break between an ordering and its mirror image, which cross
    the same edges: the rows without their slots, each item as a sort key
    that puts heavier blockers first, then key string order. The smaller
    listing wins, decided by the first row that differs."""
    return [[_heavy_first(k, weight) for k in keys] for keys in _real(lanes)]


def _heavy_first(k: str, weight: dict[str, tuple[int, int]]) -> tuple[int, int, str]:
    unlocks, blocks = weight.get(k, (0, 0))
    return (-unlocks, -blocks, k)


def _barycenter(
    level: dict[str, int],
    up: dict[str, list[str]],
    weight: dict[str, tuple[int, int]],
) -> list[list[str]]:
    """One top-down pass: each row sorted by the mean centred position of a
    node's blockers in the row above; ties, and nodes with none, heaviest
    blocker first (_heavy_first), then by key."""
    by_row: dict[int, list[str]] = {}
    for key, r in level.items():
        by_row.setdefault(r, []).append(key)
    x: dict[str, float] = {}
    rows: list[list[str]] = []
    for r in range(max(by_row, default=-1) + 1):

        def sort_key(k: str) -> tuple[int, float, tuple[int, int, str]]:
            placed = [x[p] for p in up.get(k, []) if p in x]
            if placed:
                return (0, sum(placed) / len(placed), _heavy_first(k, weight))
            return (1, 0.0, _heavy_first(k, weight))

        keys = sorted(by_row.get(r, []), key=sort_key)
        centre = (len(keys) - 1) / 2
        for i, k in enumerate(keys):
            x[k] = i - centre
        rows.append(keys)
    return rows


def _median(vals: list[int]) -> float:
    """Gansner et al.'s weighted median, which leans toward the side where
    the neighbours sit closer together."""
    vals = sorted(vals)
    m = len(vals) // 2
    if len(vals) % 2:
        return float(vals[m])
    if len(vals) == 2:
        return (vals[0] + vals[1]) / 2
    left, right = vals[m - 1] - vals[0], vals[-1] - vals[m]
    if left + right == 0:
        return (vals[m - 1] + vals[m]) / 2
    return (vals[m - 1] * right + vals[m] * left) / (left + right)


def _sweep(
    layers: list[list[str]],
    nbrs: dict[str, list[str]],
    downward: bool,
    flip_ties: bool,
) -> None:
    """Reorder each row by the median position of its neighbours in the row
    just placed. A node with none there keeps its slot; ties keep their
    order, or reverse it when flip_ties is set."""
    order = range(1, len(layers)) if downward else range(len(layers) - 2, -1, -1)
    for r in order:
        ref = {k: i for i, k in enumerate(layers[r - 1 if downward else r + 1])}
        movable = []
        for i, k in enumerate(layers[r]):
            placed = [ref[n] for n in nbrs.get(k, []) if n in ref]
            if placed:
                movable.append((_median(placed), -i if flip_ties else i, k))
        moved = iter(k for _, _, k in sorted(movable))
        fixed = {k for _, _, k in movable}
        layers[r] = [next(moved) if k in fixed else k for k in layers[r]]


def _pair_crossings(
    v: str, w: str, pos: dict[str, int], *sides: dict[str, list[str]]
) -> int:
    """Crossings between v's and w's edges when v sits left of w."""
    return sum(
        1
        for side in sides
        for a in side.get(v, [])
        for b in side.get(w, [])
        if pos[a] > pos[b]
    )


def _transpose(
    layers: list[list[str]], up: dict[str, list[str]], down: dict[str, list[str]]
) -> None:
    """Swap neighbours in a row while any swap lowers the crossings."""
    for _ in range(SWEEPS):
        pos = {k: i for keys in layers for i, k in enumerate(keys)}
        improved = False
        for keys in layers:
            for i in range(len(keys) - 1):
                v, w = keys[i], keys[i + 1]
                if _pair_crossings(w, v, pos, up, down) < _pair_crossings(
                    v, w, pos, up, down
                ):
                    keys[i], keys[i + 1] = w, v
                    pos[v], pos[w] = i + 1, i
                    improved = True
        if not improved:
            return


def _crossings(layers: list[list[str]], down: dict[str, list[str]]) -> int:
    pos = {k: i for keys in layers for i, k in enumerate(keys)}
    total = 0
    for keys in layers:
        ends = [(pos[a], pos[b]) for a in keys for b in down.get(a, [])]
        total += sum(
            1
            for i, (a1, b1) in enumerate(ends)
            for a2, b2 in ends[i + 1 :]
            if (a1 - a2) * (b1 - b2) < 0
        )
    return total


def _descendants(
    key: str, succs: dict[str, list[str]], open_tasks: dict[str, Any]
) -> int:
    seen: set[str] = set()
    stack = list(succs.get(key, []))
    while stack:
        node = stack.pop()
        if node not in seen:
            seen.add(node)
            stack.extend(succs.get(node, []))
    return sum(1 for k in seen if k in open_tasks and k != key)
