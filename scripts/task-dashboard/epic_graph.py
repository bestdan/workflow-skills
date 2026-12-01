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
through.
"""

from typing import Any

READY = "ready"
IN_PROGRESS = "in_progress"
BLOCKED = "blocked"
STUB = "stub"

# Passed through from a task, or an outside blocker's entry, to its node for
# the page's hover card.
CARD_FIELDS = (
    "issue_type",
    "assignee",
    "labels",
    "due_date",
    "created",
    "updated",
    "description",
)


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
    rows = _order_rows(row, preds)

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
                    "unlocks": _descendants(key, all_succs, open_tasks),
                    "blockers": blockers_of.get(key, []),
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
            {"from": b, "to": d, "broken": (b, d) in broken}
            for b, d in sorted(all_edges)
        ],
        "rows": rows,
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


def _order_rows(row: dict[str, int], preds: dict[str, list[str]]) -> list[list[str]]:
    """Barycenter ordering: each row sorted by the mean centred position of a
    node's blockers in the rows above; ties, and nodes with none, by key."""
    by_row: dict[int, list[str]] = {}
    for key, r in row.items():
        by_row.setdefault(r, []).append(key)
    x: dict[str, float] = {}
    rows: list[list[str]] = []
    for r in range(max(by_row, default=-1) + 1):

        def sort_key(k: str) -> tuple[int, float, str]:
            placed = [x[p] for p in preds.get(k, []) if p in x]
            return (0, sum(placed) / len(placed), k) if placed else (1, 0.0, k)

        keys = sorted(by_row.get(r, []), key=sort_key)
        centre = (len(keys) - 1) / 2
        for i, k in enumerate(keys):
            x[k] = i - centre
        rows.append(keys)
    return rows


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
