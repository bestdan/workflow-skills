#!/usr/bin/env python3
"""Hermetic tests for scripts/task-dashboard/epic_graph.py.

build() is pure, so every case is a hand-built epic. Needs Python 3.11: run
via scripts/test-task-dashboard-epic-graph.sh.
"""

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "task-dashboard"))

# mypy checks this file without scripts/task-dashboard on its path; the
# modules themselves are type-checked in their own group (scripts/typecheck.sh).
import epic_graph  # type: ignore[import-not-found]  # noqa: E402


def task(key, category="new", **extra):
    return {
        "key": key,
        "summary": f"summary {key}",
        "status": {"new": "To Do", "indeterminate": "In Progress", "done": "Done"}[
            category
        ],
        "status_category": category,
        "priority": "Medium",
        "points": None,
        "ignored": False,
        "blocked_by_signals": False,
        **extra,
    }


def by_key(graph):
    return {n["key"]: n for n in graph["nodes"]}


class Layering(unittest.TestCase):
    def test_chain_gets_depths_zero_to_n(self):
        keys = ["E-1", "E-2", "E-3", "E-4"]
        graph = epic_graph.build([task(k) for k in keys], list(zip(keys, keys[1:])))
        nodes = by_key(graph)
        self.assertEqual([nodes[k]["depth"] for k in keys], [0, 1, 2, 3])
        self.assertEqual(graph["rows"], [[k] for k in keys])
        self.assertEqual(graph["chain_depth"], 4)
        self.assertEqual(nodes["E-1"]["unlocks"], 3)

    def test_fan_in_sits_below_its_deepest_blocker(self):
        tasks = [task(k) for k in ("A-1", "A-2", "A-3", "A-4")]
        edges = [("A-1", "A-2"), ("A-2", "A-3"), ("A-1", "A-4"), ("A-3", "A-4")]
        nodes = by_key(epic_graph.build(tasks, edges))
        self.assertEqual(nodes["A-4"]["depth"], 3)
        self.assertEqual(nodes["A-4"]["blockers"], ["A-1", "A-3"])

    def test_done_tasks_are_counted_not_drawn(self):
        tasks = [task("D-1", "done"), task("D-2")]
        graph = epic_graph.build(tasks, [("D-1", "D-2")])
        self.assertEqual([n["key"] for n in graph["nodes"]], ["D-2"])
        self.assertEqual(graph["counts"]["done"], 1)
        self.assertEqual(by_key(graph)["D-2"]["state"], epic_graph.READY)


class Stubs(unittest.TestCase):
    def test_outside_blocker_is_a_depth_zero_stub_never_ready(self):
        tasks = [task("S-1"), task("S-2")]
        edges = [("S-1", "S-2"), ("X-9", "S-2")]
        graph = epic_graph.build(
            tasks, edges, {"X-9": {"summary": "elsewhere", "status": "To Do"}}
        )
        nodes = by_key(graph)
        self.assertTrue(nodes["X-9"]["stub"])
        self.assertEqual(nodes["X-9"]["depth"], 0)
        self.assertEqual(nodes["X-9"]["state"], epic_graph.STUB)
        self.assertIsNone(nodes["X-9"]["internal_depth"])
        self.assertEqual(nodes["X-9"]["summary"], "elsewhere")
        self.assertEqual(
            graph["counts"],
            {
                "open": 2,
                "done": 0,
                "stubs": 1,
                "ready": 1,
                "in_progress": 0,
                "blocked": 1,
            },
        )

    def test_stub_is_drawn_one_row_above_its_highest_dependent(self):
        keys = ["C-1", "C-2", "C-3"]
        edges = list(zip(keys, keys[1:])) + [("X-1", "C-3")]
        nodes = by_key(epic_graph.build([task(k) for k in keys], edges))
        self.assertEqual(nodes["X-1"]["depth"], 0)
        self.assertEqual(nodes["X-1"]["row"], 1)
        self.assertEqual(nodes["C-3"]["depth"], 2)

    def test_internal_depth_excludes_outside_blockers(self):
        graph = epic_graph.build(
            [task("I-1"), task("I-2")], [("X-1", "I-1"), ("I-1", "I-2")]
        )
        nodes = by_key(graph)
        self.assertEqual(nodes["I-2"]["depth"], 2)
        self.assertEqual(nodes["I-2"]["internal_depth"], 1)
        self.assertEqual(graph["chain_depth"], 2)


class States(unittest.TestCase):
    def test_started_and_blocked_counts_blocked(self):
        tasks = [task("B-1"), task("B-2", "indeterminate")]
        graph = epic_graph.build(tasks, [("B-1", "B-2")])
        self.assertEqual(by_key(graph)["B-2"]["state"], epic_graph.BLOCKED)
        self.assertEqual(graph["counts"]["in_progress"], 0)

    def test_started_with_no_blocker_is_in_progress_not_ready(self):
        nodes = by_key(epic_graph.build([task("P-1", "indeterminate")], []))
        self.assertEqual(nodes["P-1"]["state"], epic_graph.IN_PROGRESS)
        self.assertEqual(nodes["P-1"]["row"], 0)

    def test_flagged_with_no_blocker_is_row_zero_but_blocked(self):
        nodes = by_key(epic_graph.build([task("F-1", blocked_by_signals=True)], []))
        self.assertEqual(nodes["F-1"]["row"], 0)
        self.assertEqual(nodes["F-1"]["state"], epic_graph.BLOCKED)

    def test_ignored_task_keeps_its_counts(self):
        tasks = [task("G-1", ignored=True), task("G-2")]
        graph = epic_graph.build(tasks, [("G-1", "G-2")])
        nodes = by_key(graph)
        self.assertTrue(nodes["G-1"]["ignored"])
        self.assertEqual(nodes["G-1"]["state"], epic_graph.READY)
        self.assertEqual(graph["counts"]["ready"], 1)
        self.assertEqual(graph["counts"]["open"], 2)

    def test_counts_partition_open_tasks(self):
        tasks = [
            task("Q-1"),
            task("Q-2", "indeterminate"),
            task("Q-3"),
            task("Q-4", blocked_by_signals=True),
        ]
        counts = epic_graph.build(tasks, [("Q-1", "Q-3")])["counts"]
        self.assertEqual(
            counts["ready"] + counts["in_progress"] + counts["blocked"], counts["open"]
        )


class Cycles(unittest.TestCase):
    def test_two_cycle_is_broken_deterministically_and_flagged(self):
        tasks = [task("K-2"), task("K-1")]
        for edges in (
            [("K-1", "K-2"), ("K-2", "K-1")],
            [("K-2", "K-1"), ("K-1", "K-2")],
        ):
            graph = epic_graph.build(tasks, edges)
            self.assertTrue(graph["cyclic"])
            broken = [(e["from"], e["to"]) for e in graph["edges"] if e["broken"]]
            self.assertEqual(broken, [("K-2", "K-1")])
            nodes = by_key(graph)
            self.assertEqual((nodes["K-1"]["depth"], nodes["K-2"]["depth"]), (0, 1))
            self.assertEqual(nodes["K-1"]["state"], epic_graph.BLOCKED)
            self.assertEqual((nodes["K-1"]["unlocks"], nodes["K-2"]["unlocks"]), (1, 1))

    def test_acyclic_epic_is_not_flagged(self):
        graph = epic_graph.build([task("N-1"), task("N-2")], [("N-1", "N-2")])
        self.assertFalse(graph["cyclic"])
        self.assertFalse(any(e["broken"] for e in graph["edges"]))


class Ordering(unittest.TestCase):
    def test_barycenter_puts_children_under_their_blockers(self):
        tasks = [task(k) for k in ("R-1", "R-2", "R-3", "R-4")]
        edges = [("R-2", "R-3"), ("R-1", "R-4")]
        graph = epic_graph.build(tasks, edges)
        self.assertEqual(graph["rows"], [["R-1", "R-2"], ["R-4", "R-3"]])

    def test_ordering_is_stable_under_input_order(self):
        tasks = [task(k) for k in ("O-1", "O-2", "O-3", "O-4", "O-5")]
        edges = [("O-1", "O-4"), ("O-2", "O-4"), ("O-3", "O-5"), ("O-2", "O-5")]
        first = epic_graph.build(tasks, edges)
        again = epic_graph.build(list(reversed(tasks)), list(reversed(edges)))
        self.assertEqual(first, again)


class Scale(unittest.TestCase):
    def test_ip_199_shape_lays_out_fast(self):
        sizes = [1, 2, 4, 3, 2, 1, 2, 1, 2, 1, 1, 2, 1, 2, 1, 1, 2, 1, 2, 1]
        self.assertEqual((sum(sizes), len(sizes), max(sizes)), (33, 20, 4))
        levels = [
            [f"IP-{200 + 10 * lvl + i}" for i in range(n)]
            for lvl, n in enumerate(sizes)
        ]
        tasks = [task(k) for level in levels for k in level]
        edges = [
            (above[i % len(above)], k)
            for above, level in zip(levels, levels[1:])
            for i, k in enumerate(level)
        ]
        start = time.perf_counter()
        graph = epic_graph.build(tasks, edges)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 0.05)
        self.assertEqual([len(r) for r in graph["rows"]], sizes)
        self.assertEqual(graph["chain_depth"], 20)


if __name__ == "__main__":
    unittest.main()
