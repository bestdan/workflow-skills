#!/usr/bin/env python3
"""Hermetic tests for scripts/task-dashboard/epic_graph.py and
jira_themes.py.

epic_graph.build() is pure, so its cases are hand-built epics; the initiative
model reads a views.Mirror over a seeded temporary database. Needs Python
3.11: run via scripts/test-task-dashboard-epic-graph.sh.
"""

import json
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "task-dashboard"))

# mypy checks this file without scripts/task-dashboard on its path; the
# modules themselves are type-checked in their own group (scripts/typecheck.sh).
import config  # type: ignore[import-not-found]  # noqa: E402
import db  # type: ignore[import-not-found]  # noqa: E402
import epic_graph  # type: ignore[import-not-found]  # noqa: E402
import epic_graph_layout  # type: ignore[import-not-found]  # noqa: E402
import epic_graph_view  # type: ignore[import-not-found]  # noqa: E402
import include  # type: ignore[import-not-found]  # noqa: E402
import jira_themes  # type: ignore[import-not-found]  # noqa: E402
import views  # type: ignore[import-not-found]  # noqa: E402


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
        "url": f"https://tracker.test/{key}",
        "ref": key,
        **extra,
    }


def by_key(graph):
    return {n["key"]: n for n in graph["nodes"]}


def crossings(graph):
    """Edge crossings in a built graph's lanes, counted from first
    principles: two segments between the same pair of rows cross when their
    ends swap sides."""
    pos = {
        k: (r, i) for r, lane in enumerate(graph["lanes"]) for i, k in enumerate(lane)
    }
    segs = []
    for e in graph["edges"]:
        chain = [e["from"], *e["via"], e["to"]]
        segs += [(pos[a], pos[b]) for a, b in zip(chain, chain[1:])]
    return sum(
        1
        for i, ((ra, a1), (_, b1)) in enumerate(segs)
        for (rb, a2), (_, b2) in segs[i + 1 :]
        if ra == rb and (a1 - a2) * (b1 - b2) < 0
    )


# The one blocker missing from the task list is outside the epic: a stub.
IP_998_TASKS = ["IP-996", "IP-997", "IP-998", "IP-999", "IP-1000", "IP-1001",
                "IP-1002", "IP-1003"]  # fmt: skip
IP_998_EDGES = [
    ("IP-997", "IP-998"),
    ("IP-998", "IP-1000"),
    ("IP-998", "IP-999"),
    ("IP-996", "IP-1001"),
    ("IP-999", "IP-1001"),
    ("IP-628", "IP-1001"),
    ("IP-1001", "IP-1002"),
    ("IP-1002", "IP-1003"),
    ("IP-1000", "IP-1003"),
]


class Layering(unittest.TestCase):
    def test_chain_gets_depths_zero_to_n(self):
        keys = ["E-1", "E-2", "E-3", "E-4"]
        graph = epic_graph.build([task(k) for k in keys], list(zip(keys, keys[1:])))
        nodes = by_key(graph)
        self.assertEqual([nodes[k]["depth"] for k in keys], [0, 1, 2, 3])
        self.assertEqual(graph["rows"], [[k] for k in keys])
        self.assertEqual(graph["chain_depth"], 4)
        self.assertEqual(nodes["E-1"]["unlocks"], 3)

    def test_each_node_names_what_it_unblocks_and_the_chain_below(self):
        keys = ["E-1", "E-2", "E-3", "E-4"]
        edges = [*zip(keys, keys[1:]), ("E-1", "E-4"), ("X-1", "E-3")]
        nodes = by_key(epic_graph.build([task(k) for k in keys], edges))
        self.assertEqual(nodes["E-1"]["unblocks"], ["E-2", "E-4"])
        self.assertEqual(nodes["X-1"]["unblocks"], ["E-3"])
        self.assertEqual(nodes["E-4"]["unblocks"], [])
        got = {k: nodes[k]["below"] for k in (*keys, "X-1")}
        self.assertEqual(got, {"E-1": 3, "E-2": 2, "E-3": 1, "E-4": 0, "X-1": 2})

    def test_hover_card_lists_unlocked_refs_and_the_tasks_row(self):
        tasks = [task("J-1", ref="o/r#1"), task("J-2", ref="o/r#2"),
                 task("J-3", ref="o/r#3"), task("J-4", ref="o/r#<4>")]  # fmt: skip
        edges = [("J-1", "J-2"), ("J-1", "J-4"), ("J-2", "J-3")]
        g = epic_graph.build(tasks, edges)
        refs = {n["key"]: epic_graph_view._ref(n) for n in g["nodes"]}
        nodes = by_key(g)

        def card(key):
            return epic_graph_view.hover_card(nodes[key], "epic", refs)

        self.assertIn("Unlocks: o/r#2, o/r#&lt;4&gt; (3 in all)", card("J-1"))
        self.assertIn("Row: Ready · chain below: 2 deep", card("J-1"))
        self.assertIn("Unlocks: o/r#3<", card("J-2"))
        self.assertIn("Row: Depth 1 · chain below: 1 deep", card("J-2"))
        self.assertIn("Unlocks nothing", card("J-3"))
        self.assertIn("Row: Depth 2 · nothing below", card("J-3"))
        self.assertNotIn("<4>", card("J-1"))

    def test_corner_shows_unlocks_only_where_a_task_fans_out(self):
        tasks = [task("F-1", points=3), task("F-2", points=2), task("F-3"),
                 task("F-4")]  # fmt: skip
        edges = [("F-1", "F-2"), ("F-2", "F-3"), ("F-2", "F-4")]
        nodes = by_key(epic_graph.build(tasks, edges))
        corner = epic_graph_view.corner
        self.assertEqual(corner(nodes["F-1"]), [("3 pt", "eg-points")])
        self.assertEqual(
            corner(nodes["F-2"]), [("↓2", "eg-unlocks"), ("2 pt", "eg-points")]
        )
        self.assertEqual(corner(nodes["F-3"]), [("– pt", "eg-points eg-unpointed")])

    def test_box_labels_drop_the_shared_owner_and_repo(self):
        refs = {"a": "o/r#1", "b": "o/r#2", "c": "o/other#3", "d": "x/y#4",
                "e": "OUT-1"}  # fmt: skip
        nodes = [{"key": k, "ref": r} for k, r in refs.items()]
        self.assertEqual(
            epic_graph_view.box_labels(nodes),
            {"a": "#1", "b": "#2", "c": "other#3", "d": "x/y#4", "e": "OUT-1"},
        )

    def test_a_cut_ref_keeps_its_number(self):
        fit = epic_graph_view._fit
        a = fit("someone/a-long-repository#51234", 150)
        b = fit("someone/a-long-repository#51299", 150)
        self.assertNotEqual(a, b)
        self.assertTrue(a.endswith("…#51234"), a)
        self.assertEqual(fit("KEY-12345678901234567890", 100), "KEY-123456789…")
        self.assertEqual(fit("o/r#123456789", 49), "o/r#12…")

    def test_a_tie_between_repos_picks_the_first_by_name(self):
        nodes = [{"key": "b", "ref": "o/b#1"}, {"key": "a", "ref": "o/a#2"}]
        self.assertEqual(epic_graph_view.box_labels(nodes), {"b": "b#1", "a": "#2"})

    def test_outside_blockers_do_not_choose_the_home_repo(self):
        g = epic_graph.build([task("o/a#1", ref="o/a#1")],
                             [("o/b#2", "o/a#1"), ("o/b#3", "o/a#1")])  # fmt: skip
        self.assertEqual(
            epic_graph_view.box_labels(g["nodes"]),
            {"o/a#1": "#1", "o/b#2": "b#2", "o/b#3": "b#3"},
        )

    def test_box_label_stays_clear_of_the_corner_badge(self):
        long = "owner/a-very-long-repository-name#700"
        tasks = [task("G-1", ref=long, points=3), task("G-2", ref="o/r#2"),
                 task("G-3", ref="o/r#3")]  # fmt: skip
        g = epic_graph.build(tasks, [("G-1", "G-2"), ("G-1", "G-3")])
        out = epic_graph_view.svg(g, "github")
        found = re.search(r'data-key="G-1".*?class="eg-key"[^>]*>([^<]*)<', out)
        assert found is not None
        label = found.group(1)
        self.assertTrue(label.endswith("…#700"), label)
        w = epic_graph_view.layout(g).pos["G-1"][2]
        badge = len("↓2 · 3 pt") * epic_graph_view.CHAR_W
        self.assertLessEqual(12 + len(label) * epic_graph_view.CHAR_W, w - 8 - badge)
        card = epic_graph_view.hover_card(by_key(g)["G-1"], "epic")
        self.assertIn(f'<div class="eg-hc-head">{long}', card)

    def test_box_label_without_a_badge_fits_the_box(self):
        outside = "someone/a-very-long-repository-name#5123"
        g = epic_graph.build([task("H-2", ref="o/r#2")], [(outside, "H-2")])
        self.assertEqual(epic_graph_view.corner(by_key(g)[outside]), [])
        out = epic_graph_view.svg(g, "github")
        key = re.escape(outside)
        found = re.search(rf'data-key="{key}".*?class="eg-key"[^>]*>([^<]*)<', out)
        assert found is not None
        label = found.group(1)
        self.assertTrue(label.endswith("…#5123"), label)
        w = epic_graph_view.layout(g).pos[outside][2]
        self.assertLessEqual(12 + len(label) * epic_graph_view.CHAR_W, w - 8)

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

    def test_ip_998_shape_lays_out_with_no_crossings(self):
        # A key-order tie and a parentless stub start the right-hand long
        # edge on the left of the other long edge; uncrossing them takes a
        # jump past two neighbours.
        graph = epic_graph.build([task(k) for k in IP_998_TASKS], IP_998_EDGES)
        self.assertEqual(crossings(graph), 0)
        row2 = graph["rows"][2]
        self.assertEqual(sorted(row2), ["IP-1000", "IP-628", "IP-999"])
        self.assertEqual(row2[0], "IP-1000")
        # The stub links only to the task below it; between the two siblings
        # it would sit under their parent's bar, beside them under no one's.
        self.assertGreater(row2.index("IP-628"), row2.index("IP-999"))
        # IP-997 leads to six open items, IP-996 to three: heavier goes left.
        self.assertEqual(graph["rows"][0], ["IP-997", "IP-996"])
        via = {(e["from"], e["to"]): e["via"] for e in graph["edges"]}
        self.assertEqual(len(via[("IP-996", "IP-1001")]), 2)
        self.assertEqual(len(via[("IP-1000", "IP-1003")]), 2)
        self.assertEqual(via[("IP-998", "IP-999")], [])

    def test_heavy_blockers_go_left_and_free_tasks_right(self):
        # A five-deep chain beside ten single-step blockers of one task: the
        # chain that gates the most work leads the Ready row, free tasks end it.
        gate = [1778, 1781, 1782, 1792, 1793, 1796, 1803, 1805, 1808, 1824]
        edges = [(1852, 1853), (1853, 1854), (1854, 1769), (1769, 1770),
                 (1770, 1771), (1863, 1770)] + [(g, 1769) for g in gate]  # fmt: skip
        keys = [1764, 1765, 1863, 1852, 1853, 1854, 1769, 1770, 1771, *gate]
        url = "https://github.com/bestdan/workflow-skills/issues/{}".format
        graph = epic_graph.build(
            [task(url(k)) for k in keys], [(url(b), url(d)) for b, d in edges]
        )
        self.assertEqual(crossings(graph), 0)
        ready = [int(k.rsplit("/", 1)[1]) for k in graph["rows"][0]]
        self.assertEqual(ready[0], 1852)
        self.assertEqual(ready[-2:], [1764, 1765])
        # The chain runs down the left rail: each task under its heaviest
        # blocker, not the middle of the eleven that block 1769.
        x = epic_graph_view.layout(graph).pos
        spine = [1852, 1853, 1854, 1769, 1770, 1771]
        self.assertEqual({x[url(k)][0] + x[url(k)][2] // 2 for k in spine},
                         {x[url(1852)][0] + x[url(1852)][2] // 2})  # fmt: skip

    def test_equal_unlocks_put_the_wider_blocker_left(self):
        # W and C each lead to two open items; W blocks both directly, so it
        # goes left although C sorts first by key.
        tasks = [task(k) for k in ("W", "Q", "R", "C", "D", "E")]
        edges = [("W", "Q"), ("W", "R"), ("C", "D"), ("D", "E")]
        graph = epic_graph.build(tasks, edges)
        self.assertEqual(graph["rows"][0], ["W", "C"])

    def test_every_placement_lines_up_under_the_leftmost_blocker(self):
        # Y has two blockers. Every placement aligns on the rows as ordered,
        # whichever side it packs from, so Y sits under A, the leftmost.
        edges = [{"from": b, "to": "Y", "broken": False, "via": []} for b in ("A", "B")]
        widths = dict.fromkeys(("A", "B", "X", "Y"), 100)
        pos = epic_graph_layout.plan([["A", "B"], ["X", "Y"]], edges, widths).pos
        self.assertEqual(pos["Y"][0], pos["A"][0])

    def test_a_blocker_does_not_pull_in_a_task_another_blocks_first(self):
        # B blocks X and Y, but X's leftmost blocker is A, so walking down
        # B lines up with Y, not X, and Y stays under B rather than C.
        pairs = [("A", "W"), ("A", "X"), ("B", "X"), ("B", "Y"), ("C", "Y")]
        edges = [{"from": a, "to": b, "broken": False, "via": []} for a, b in pairs]
        widths = dict.fromkeys("ABCWXY", 100)
        pos = epic_graph_layout.plan(
            [["A", "B", "C"], ["W", "X", "Y"]], edges, widths
        ).pos
        self.assertEqual(pos["Y"][0], pos["B"][0])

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

        # Best of three under a 0.5s budget: catches a layout gone
        # super-linear without flaking on shared-runner variance.
        def best_of_3(fn: Any) -> tuple[Any, float]:
            times = []
            for _ in range(3):
                start = time.perf_counter()
                result = fn()
                times.append(time.perf_counter() - start)
            return result, min(times)

        graph, elapsed = best_of_3(lambda: epic_graph.build(tasks, edges))
        self.assertLess(elapsed, 0.5)
        _, elapsed = best_of_3(lambda: epic_graph_view.layout(graph))
        self.assertLess(elapsed, 0.5)
        self.assertEqual([len(r) for r in graph["rows"]], sizes)
        self.assertEqual(graph["chain_depth"], 20)


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
CFG = config.deep_merge(
    config.DEFAULTS,
    {"jira": {"site": "example.invalid", "me": "Pat"}, "github": {"enabled": False}},
)


def raw(kind=None, parent=None):
    fields = {}
    if kind:
        fields["issuetype"] = {"name": kind}
    if parent:
        fields["parent"] = {"key": parent[0], "fields": parent[1]}
    return json.dumps({"fields": fields})


class Initiatives(unittest.TestCase):
    """INI-1 holds EP-1 and EP-2; EP-9 is known only as V-1's parent."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "d.db")
        recent = (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        old = (NOW - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        epic9 = {
            "summary": "Parent-only epic",
            "issuetype": {"name": "Epic"},
            "status": {"name": "To Do", "statusCategory": {"key": "new"}},
        }
        rows = [
            ("INI-1", "Initiative", "new", None, None, raw("Initiative")),
            ("EP-1", "Epic one", "indeterminate", "INI-1", None, raw("Epic")),
            ("EP-2", "Epic two", "new", "INI-1", None, raw("Epic")),
            ("T-1", "t1", "new", "EP-1", None, raw("Task")),
            ("T-2", "t2", "new", "EP-1", None, raw("Task")),
            ("T-3", "t3", "indeterminate", "EP-1", None, raw("Task")),
            ("T-4", "t4", "done", "EP-1", recent, raw("Task")),
            ("T-5", "t5", "done", "EP-1", old, raw("Task")),
            ("U-1", "u1", "new", "EP-2", None, raw("Task")),
            ("V-1", "v1", "new", "EP-9", None, raw("Task", ("EP-9", epic9))),
        ]
        self.conn.executemany(
            "INSERT INTO issues (source, kind, key, summary, status_category,"
            " parent_key, resolution_date, raw_json, priority)"
            " VALUES ('jira', 'ticket', ?, ?, ?, ?, ?, ?, 'Medium')",
            rows,
        )
        self.conn.executemany(
            "INSERT INTO links (issue_key, linked_key, link_type, direction,"
            " linked_status_category) VALUES (?, ?, 'Blocks', ?, 'new')",
            [
                ("T-2", "T-1", "inward"),
                ("T-1", "T-2", "outward"),
                ("U-1", "T-1", "inward"),
                ("T-1", "U-1", "outward"),
            ],
        )
        self.conn.execute(
            "INSERT INTO ignores (source, item_key) VALUES ('jira', 'T-3')"
        )
        self.conn.commit()
        self.model = jira_themes.build(views.Mirror(self.conn, CFG, NOW))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def epic(self, key):
        found = [
            e
            for group in self.model["themes"]
            for e in group["works"]
            if e["key"] == key
        ] + [e for e in self.model["unattached"]["works"] if e["key"] == key]
        return found[0]

    def test_initiative_lists_its_two_epics_by_open_work(self):
        [ini] = self.model["themes"]
        self.assertEqual(ini["key"], "INI-1")
        self.assertTrue(ini["mirrored"])
        self.assertEqual([e["key"] for e in ini["works"]], ["EP-1", "EP-2"])

    def test_parent_only_epic_is_unattached(self):
        unattached = self.model["unattached"]
        self.assertEqual(unattached["count"], 1)
        [ep9] = unattached["works"]
        self.assertEqual(ep9["key"], "EP-9")
        self.assertFalse(ep9["mirrored"])
        self.assertEqual(ep9["summary"], "Parent-only epic")
        self.assertEqual(ep9["open"], 1)

    def test_cross_epic_blocker_names_the_blocking_epic(self):
        self.assertEqual(
            self.epic("EP-2")["waits_on"],
            [
                {
                    "epic": "EP-1",
                    "items": ["T-1"],
                    "epic_ref": "EP-1",
                    "item_refs": ["T-1"],
                }
            ],
        )
        self.assertEqual(self.epic("EP-1")["waits_on"], [])
        self.assertEqual(self.epic("EP-2")["blocked"], 1)

    def test_ignored_task_is_counted_and_flagged(self):
        ep1 = self.epic("EP-1")
        nodes = by_key(ep1["graph"])
        self.assertTrue(nodes["T-3"]["ignored"])
        self.assertEqual(ep1["in_progress"], 1)

    def test_done_outside_the_window_is_left_out(self):
        ep1 = self.epic("EP-1")
        self.assertEqual(self.model["done_window_days"], 14)
        self.assertEqual(ep1["done"], 1)
        self.assertEqual(ep1["total"], 4)

    def test_counts_partition_open_tasks(self):
        ep1 = self.epic("EP-1")
        self.assertEqual(ep1["open"], 3)
        self.assertEqual((ep1["ready"], ep1["in_progress"], ep1["blocked"]), (1, 1, 1))
        self.assertEqual(
            ep1["ready"] + ep1["in_progress"] + ep1["blocked"], ep1["open"]
        )
        self.assertEqual(ep1["doing"] + ep1["to_do"], ep1["open"])
        self.assertEqual(ep1["chain_depth"], 2)

    def test_theme_section_follows_the_configured_spaces(self):
        cases = [
            ({"spaces": [], "space_names": {}}, None),
            ({"spaces": ["INI"], "space_names": {"INI": "Insights"}}, "Insights"),
            ({"spaces": ["INI"], "space_names": {}}, "INI"),
            ({"spaces": ["GDNC"], "space_names": {}}, "Other spaces"),
        ]
        for spaces, want in cases:
            cfg = config.deep_merge(CFG, {"initiatives": spaces})
            model = jira_themes.build(views.Mirror(self.conn, cfg, NOW))
            [ini] = model["themes"]
            self.assertEqual(ini["section"], want, spaces)


class DoneEpics(unittest.TestCase):
    """A done or canceled epic is left out, however recently it closed."""

    def build(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = db.connect(Path(tmp.name) / "d.db")
        self.addCleanup(conn.close)

        def stamp(days):
            return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        gone = {
            "summary": "Old parent-only epic",
            "issuetype": {"name": "Epic"},
            "status": {"name": "Done", "statusCategory": {"key": "done"}},
        }
        rows = [
            ("INI-1", "new", None, None, raw("Initiative")),
            ("EP-OPEN", "new", "INI-1", None, raw("Epic")),
            ("EP-NEW", "done", "INI-1", stamp(2), raw("Epic")),
            ("EP-OLD", "done", "INI-1", stamp(60), raw("Epic")),
            ("EP-NODATE", "done", "INI-1", None, raw("Epic")),
            ("INI-2", "new", None, None, raw("Initiative")),
            ("EP-CLOSED", "done", "INI-2", stamp(2), raw("Epic")),
            ("UN-NEW", "done", None, stamp(2), raw("Epic")),
            ("UN-OLD", "done", None, stamp(60), raw("Epic")),
            ("UN-OPEN", "new", None, None, raw("Epic")),
            ("T-1", "new", "EP-OPEN", None, raw("Task")),
            ("T-2", "new", "EP-GONE", None, raw("Task", ("EP-GONE", gone))),
        ]
        conn.executemany(
            "INSERT INTO issues (source, kind, key, summary, status_category,"
            " parent_key, resolution_date, raw_json, priority)"
            " VALUES ('jira', 'ticket', ?, ?, ?, ?, ?, ?, 'Medium')",
            [(k, k, c, p, r, j) for k, c, p, r, j in rows],
        )
        conn.commit()
        return jira_themes.build(views.Mirror(conn, CFG, NOW))

    def test_every_done_epic_is_left_out_however_recent(self):
        model = self.build()
        ini = next(t for t in model["themes"] if t["key"] == "INI-1")
        self.assertEqual([e["key"] for e in ini["works"]], ["EP-OPEN"])
        un = model["unattached"]
        self.assertEqual([e["key"] for e in un["works"]], ["UN-OPEN"])
        self.assertEqual(un["count"], 1)

    def test_open_epics_are_unchanged(self):
        model = self.build()
        ini = next(t for t in model["themes"] if t["key"] == "INI-1")
        [epic] = ini["works"]
        self.assertIsNone(epic["lane"])
        self.assertEqual(epic["open"], 1)

    def test_an_initiative_whose_epics_are_all_done_stays_listed(self):
        model = self.build()
        ini = next(t for t in model["themes"] if t["key"] == "INI-2")
        self.assertEqual(ini["works"], [])


class Page(unittest.TestCase):
    """The Initiatives tab over the Initiatives fixture, plus OUT-1, an
    outside blocker of T-2."""

    tearDown = Initiatives.tearDown

    def setUp(self):
        Initiatives.setUp(self)  # type: ignore[arg-type]
        self.conn.execute(
            "INSERT INTO links (issue_key, linked_key, link_type, direction,"
            " linked_status_category) VALUES ('T-2', 'OUT-1', 'Blocks', 'inward',"
            " 'new')"
        )
        self.conn.commit()
        self.page = views.render("/initiatives", self.conn, CFG, NOW)

    def render(self, **query):
        return views.render(
            "/initiatives",
            self.conn,
            CFG,
            NOW,
            query={k: [v] for k, v in query.items()},
        )

    def nodes(self, epic):
        """The epic page's task nodes: key -> the node's classes."""
        page = self.render(theme="INI-1", work=epic)
        return {
            key: cls.split()
            for cls, key in re.findall(
                r'<g class="(eg-node[^"]*)" data-key="([^"]+)"', page
            )
        }

    def stats(self, card):
        """A card's counts, as the tooltips that say what each icon counts."""
        return re.findall(r'<span class="eg-stat[^"]*" title="([^"]+)">', card)

    def epic_cards(self, page):
        return re.findall(r'<div class="eg-card[^"]*" data-epic="([^"]+)"', page)

    def test_overview_has_initiative_cards_and_no_graph(self):
        cards = re.findall(r'class="eg-card[^"]*" data-initiative="([^"]+)"', self.page)
        self.assertEqual(cards, ["INI-1", "none"])
        self.assertEqual(self.epic_cards(self.page), [])
        self.assertNotIn('<svg class="eg-svg"', self.page)
        # role="button" on a card would hide the links inside it from
        # assistive tech; the card's way in is a native link.
        self.assertNotIn('role="button"', self.page)

    def test_initiative_page_has_its_epic_cards(self):
        page = self.render(theme="INI-1")
        self.assertEqual(self.epic_cards(page), ["EP-1", "EP-2"])
        self.assertNotIn('<svg class="eg-svg"', page)
        self.assertIn('<a href="/initiatives">← All initiatives</a>', page)

    def test_overview_sections_follow_the_model_order(self):
        cfg = {"spaces": ["GDNC", "IP", "IX"], "space_names": {"IP": "Insights"}}
        groups = [
            {"key": k, "section": jira_themes._section(cfg, k)}
            for k in ("UE-4", "IX-3", "none", "GDNC-1", "IP-2", "IP-5")
        ]
        order = jira_themes._sections(cfg)
        self.assertEqual(order, ["GDNC", "Insights", "IX", "Other spaces"])
        sections = epic_graph_view._by_section(order, groups)
        self.assertEqual(
            [(t, [g["key"] for g in gs]) for t, gs in sections],
            [
                ("GDNC", ["GDNC-1"]),
                ("Insights", ["IP-2", "IP-5"]),
                ("IX", ["IX-3"]),
                ("Other spaces", ["UE-4"]),
                (None, ["none"]),
            ],
        )
        # With no spaces configured, one unheaded section keeps the old order.
        bare: dict[str, Any] = {"spaces": [], "space_names": {}}
        self.assertEqual(jira_themes._sections(bare), [])
        groups = [{**g, "section": None} for g in groups]
        sections = epic_graph_view._by_section([], groups)
        self.assertEqual(
            [(t, [g["key"] for g in gs]) for t, gs in sections],
            [(None, ["UE-4", "IX-3", "GDNC-1", "IP-2", "IP-5", "none"])],
        )

    def test_initiative_card_rolls_up_its_epics(self):
        card = self.page.split('data-initiative="INI-1"')[1].split("data-initiative=")[
            0
        ]
        self.assertEqual(
            self.stats(card),
            ["2 epics", "1 ready: not started, nothing blocking it",
             "1 in progress, nothing blocking it", "2 blocked",
             "1 done in the last 14 days"],
        )  # fmt: skip
        self.assertIn('href="?theme=INI-1&amp;work=EP-1">Epic one</a>', card)

    def test_card_links_carry_the_other_parameters(self):
        titles = r'<a class="eg-title" href="([^"]+)">'
        self.assertEqual(
            re.findall(titles, self.render(include="tasks,prs")),
            [f"?include=tasks,prs&amp;theme={k}" for k in ("INI-1", "none")],
        )
        self.assertEqual(
            re.findall(titles, self.render(include="tasks,prs", theme="INI-1")),
            [
                f"?include=tasks,prs&amp;theme=INI-1&amp;work={k}"
                for k in ("EP-1", "EP-2")
            ],
        )

    def test_epic_page_has_one_graph_and_a_breadcrumb(self):
        page = self.render(include="tasks,prs", theme="INI-1", work="EP-1")
        self.assertEqual(page.count('<svg class="eg-svg"'), 1)
        self.assertIn('<section class="eg-graph" data-epic="EP-1">', page)
        self.assertNotIn('class="eg-card', page)
        self.assertIn(
            '<a href="?include=tasks,prs">All initiatives</a> › '
            '<a href="?include=tasks,prs&amp;theme=INI-1">Initiative</a>',
            page,
        )
        self.assertIn(
            '<a href="https://example.invalid/browse/EP-1" target="_blank"'
            ' rel="noopener" class="ref">EP-1</a>',
            page,
        )
        self.assertIn("Epic one", page)
        self.assertIn("4 tasks · 1 done in the last 14 days · 1 doing · 2 to do", page)
        # role="img" on the SVG would hide its task links from assistive tech.
        self.assertNotIn('role="img"', page)

    def test_epic_page_for_an_unattached_epic(self):
        page = self.render(theme="INI-1", work="EP-9")
        self.assertEqual(page.count('<svg class="eg-svg"'), 1)
        self.assertIn('data-key="V-1"', page)

    def test_unknown_epic_falls_back_to_the_cards_and_says_so(self):
        page = self.render(theme="INI-1", work="NOPE-1")
        self.assertIn("No epic NOPE-1 in the mirror.", page)
        self.assertNotIn('<svg class="eg-svg"', page)
        self.assertIn('data-epic="EP-1"', page)

    def test_ready_outline_on_ready_tasks_only(self):
        nodes = self.nodes("EP-1")
        ready = sorted(k for k, cls in nodes.items() if "eg-ready" in cls)
        self.assertEqual(ready, ["T-1"])
        self.assertIn("eg-blocked", nodes["T-2"])
        self.assertIn("eg-started", nodes["T-3"])
        self.assertIn("ignored", nodes["T-3"])
        self.assertIn("eg-ready", self.nodes("EP-9")["V-1"])

    def ignore(self, key):
        self.conn.execute(
            "INSERT INTO ignores (source, item_key) VALUES ('jira', ?)", (key,)
        )
        self.conn.commit()

    def initiative_cards(self, page):
        return re.findall(r'class="eg-card[^"]*" data-initiative="([^"]+)"', page)

    def test_ignored_initiative_leaves_the_overview_until_asked_for(self):
        self.ignore("INI-1")
        page = self.render()
        self.assertEqual(self.initiative_cards(page), ["none"])
        self.assertIn("1 ignored hidden", page)
        shown = self.render(ignored="1")
        self.assertEqual(self.initiative_cards(shown), ["INI-1", "none"])
        self.assertIn('<a href="/initiatives">Hide ignored</a>', shown)
        self.assertIn('data-ov="unignore" aria-label="Unignore INI-1"', shown)

    def test_ignored_epic_leaves_its_initiative_page_and_card(self):
        self.ignore("EP-2")
        page = self.render(theme="INI-1")
        self.assertEqual(self.epic_cards(page), ["EP-1"])
        self.assertIn("1 ignored hidden", page)
        card = (
            self.render()
            .split('data-initiative="INI-1"')[1]
            .split("data-initiative=")[0]
        )
        self.assertNotIn("Epic two", card)
        self.assertIn('title="1 epic"', card)
        self.assertEqual(
            self.epic_cards(self.render(theme="INI-1", ignored="1")),
            ["EP-1", "EP-2"],
        )
        # Shown on request, the overview card's row for it is dimmed.
        self.assertRegex(
            self.render(ignored="1"),
            r'<li class="ignored" data-qitem data-key="EP-2"[^>]*>'
            r'<a href="\?ignored=1&amp;theme=INI-1&amp;work=EP-2">',
        )

    def test_initiative_goes_when_every_epic_is_ignored(self):
        self.ignore("EP-1")
        self.ignore("EP-2")
        self.assertEqual(self.initiative_cards(self.render()), ["none"])
        page = self.render(theme="INI-1")
        self.assertIn("Every epic under it is ignored.", page)

    def test_show_ignored_carries_down_the_levels(self):
        titles = re.findall(
            r'<a class="eg-title" href="([^"]+)">', self.render(ignored="1")
        )
        self.assertEqual(titles[0], "?ignored=1&amp;theme=INI-1")

    def test_cards_and_headings_carry_an_ignore_control(self):
        card = self.page.split('data-initiative="INI-1"')[1].split("data-initiative=")[
            0
        ]
        self.assertIn(' data-source="jira" data-key="INI-1"', card)
        self.assertIn('data-ov="ignore" aria-label="Ignore INI-1"', card)
        # The No initiative card is not a Jira item, so there is nothing to ignore.
        self.assertNotIn('aria-label="Ignore none"', self.page)
        page = self.render(theme="INI-1")
        self.assertIn(
            '<h2 class="eg-ini ov-item" data-source="jira" data-key="INI-1">', page
        )
        self.assertIn('aria-label="Ignore EP-1"', page)
        epic = self.render(theme="INI-1", work="EP-1")
        self.assertIn(
            '<h2 class="eg-epic ov-item" data-source="jira" data-key="EP-1">', epic
        )

    def test_graph_boxes_have_ignore_controls_but_stubs_do_not(self):
        page = self.render(theme="INI-1", work="EP-1")
        self.assertIn(
            'data-ov="ignore" role="button" tabindex="0" aria-label="Ignore T-1"', page
        )
        # T-3 is ignored in the fixture: its control undoes that.
        self.assertIn(
            'data-ov="unignore" role="button" tabindex="0" aria-label="Unignore T-3"',
            page,
        )
        self.assertNotIn('aria-label="Ignore OUT-1"', page)
        self.assertIn("ov-item", self.nodes("EP-1")["T-1"])
        # The control sits outside the box's link, so a click on it stays here.
        node = page.split('data-key="T-1"')[1].split("</g>", 1)[0]
        self.assertLess(node.index("</a>"), node.index('class="eg-ign"'))

    def test_overlay_script_reads_ov_items(self):
        import overlay  # type: ignore[import-not-found]

        self.assertIn("el.closest('.card, .ov-item')", overlay.JS)

    def test_outside_blocker_is_a_dashed_stub(self):
        self.assertEqual(self.nodes("EP-1")["OUT-1"], ["eg-node", "eg-stub"])
        self.assertEqual(self.nodes("EP-2")["T-1"], ["eg-node", "eg-stub"])
        self.assertIn(".eg-stub .eg-box { fill:var(--bg); stroke-dasharray",
                      epic_graph_view.CSS)  # fmt: skip

    def test_unattached_epics_are_the_no_initiative_group(self):
        self.assertIn('eg-none" data-initiative="none"', self.page)
        page = self.render(theme="none")
        self.assertEqual(self.epic_cards(page), ["EP-9"])
        self.assertIn('<h2 class="eg-ini">No initiative ', page)
        crumb = self.render(work="EP-9")
        self.assertIn('<a href="?theme=none">No initiative</a>', crumb)

    def test_card_text_and_jira_links(self):
        page = self.render(theme="INI-1")
        card = page.split('data-epic="EP-1"')[1].split('<div class="eg-card')[0]
        self.assertEqual(
            self.stats(card),
            ["1 ready: not started, nothing blocking it",
             "1 in progress, nothing blocking it", "1 blocked",
             "1 done in the last 14 days",
             "Longest blocking chain: 2 deep"],
        )  # fmt: skip
        self.assertIn(
            '<a href="https://example.invalid/browse/EP-1" target="_blank"'
            ' rel="noopener" class="ref">EP-1</a>',
            card,
        )
        ep2 = page.split('data-epic="EP-2"')[1].split('<div class="eg-card')[0]
        self.assertIn("waits on T-1 (EP-1)", ep2)
        self.assertIn(
            '<a href="https://example.invalid/browse/T-1" target="_blank"',
            self.render(work="EP-1"),
        )

    def test_cards_carry_the_text_the_filter_matches(self):
        epic_q = r'data-epic="([^"]+)" data-q="([^"]*)"'
        page = self.render(theme="INI-1")
        q = dict(re.findall(epic_q, page))
        self.assertEqual(q["EP-1"], "ep-1 epic one")
        self.assertEqual(q["EP-2"], "ep-2 epic two waits on t-1 ep-1")
        self.assertEqual(
            dict(re.findall(epic_q, self.render(theme="none")))["EP-9"],
            "ep-9 parent-only epic",
        )
        self.assertIn('class="empty eg-nomatch" hidden>No epic matches', page)
        # An initiative card matches its epics' keys, so a filter finds them.
        ini_q = dict(
            re.findall(r'data-initiative="([^"]+)" data-q="([^"]*)"', self.page)
        )
        self.assertEqual(ini_q["INI-1"], "ini-1 initiative ep-1 epic one ep-2 epic two")
        self.assertIn("hidden>No initiative matches", self.page)

    def test_nodes_carry_the_text_the_filter_matches_escaped(self):
        self.conn.execute(
            "UPDATE issues SET assignee = 'Pat <Ex>', labels = '[\"Back&End\"]'"
            " WHERE key = 'T-2'"
        )
        self.conn.commit()
        page = self.render(theme="INI-1", work="EP-1")
        q = dict(
            re.findall(
                r'<g class="eg-node[^"]*" data-key="([^"]+)" data-q="([^"]*)"', page
            )
        )
        self.assertEqual(sorted(q), sorted(self.nodes("EP-1")))
        self.assertTrue(q["T-2"].startswith("t-2 t2 "))
        self.assertTrue(q["T-2"].endswith(" pat &lt;ex&gt; back&amp;end"))
        self.assertNotIn("<ex>", page.lower())

    def test_filter_reaches_the_epic_graph_through_a_hook(self):
        js = epic_graph_view.JS
        self.assertIn(
            "(window.filterHooks = window.filterHooks || []).push(filter);", js
        )
        # Filtering dims nodes and never hides them, and tracing wins.
        self.assertIn(".eg-svg.filtering:not(.tracing) .eg-node:not(.hit),",
                      epic_graph_view.CSS)  # fmt: skip
        self.assertNotIn("nodes[j].hidden", js)

    def test_lane_filter_is_unchanged_by_the_hook(self):
        import query_box  # type: ignore[import-not-found]
        import server  # type: ignore[import-not-found]

        # The header's box is the query box, on every page.
        self.assertEqual(server.FILTER, query_box.BOX)
        lanes = query_box.JS.split("function apply() {")[1].split(
            "(window.filterHooks"
        )[0]
        for want in ("document.querySelectorAll('.lane').forEach(function (lane) {",
                     "var hit = Q.matches(c, q);",
                     "lane.classList.toggle('filtered-empty', q.filtering && shown === 0);"):  # fmt: skip
            self.assertIn(want, lanes)
        self.assertIn("var saved = 'filter:' + location.pathname;", query_box.JS)
        # A page registers no hook unless the Initiatives script runs on it,
        # and that script returns at once without #epic-graph.
        self.assertIn("(window.filterHooks || []).forEach(", query_box.JS)
        self.assertTrue(epic_graph_view.JS.split("if (!root) return;")[0].strip()
                        .endswith("var root = document.getElementById('epic-graph');"))  # fmt: skip

    def test_unknown_initiative_falls_back_and_says_so(self):
        m = views.Mirror(self.conn, CFG, NOW)
        m.query = {"theme": ["NOPE-1"]}
        page = epic_graph_view.render(
            m, include.everything("initiatives"), jira_themes.build
        )
        self.assertIn("No initiative NOPE-1 in the mirror.", page)
        self.assertIn('data-initiative="INI-1"', page)

    def test_hover_card_carries_each_nodes_facts_escaped(self):
        fields = {
            "issuetype": {"name": "Task"},
            "customfield_10300": 3,
            "description": "Fix <b>this</b> & that",
        }
        self.conn.execute(
            "UPDATE issues SET raw_json = ?, assignee = ?, labels = ?, due_date = ?,"
            " created = ?, updated = ? WHERE key = 'T-2'",
            (json.dumps({"fields": fields}), "Pat <Ex>", '["x&y"]', "2026-12-10",
             "2026-11-01T09:00:00Z", "2026-11-28T10:00:00Z"),
        )  # fmt: skip
        self.conn.commit()
        page = self.render(theme="INI-1", work="EP-1")
        keys = re.findall(r'<div class="eg-hc" id="eg-hc-([^"]+)"', page)
        self.assertEqual(sorted(keys), sorted(self.nodes("EP-1")))
        card = page.split('id="eg-hc-T-2"')[1].split('<div class="eg-hc" ')[0]
        for want in ("T-2 · Task", "t2", "Pat &lt;Ex&gt;", "Medium", "3 points",
                     "Labels: x&amp;y", "Due 2026-12-10", "Blocked by: OUT-1, T-1",
                     "Unlocks nothing", "Row: Depth 1 · nothing below",
                     "Created 2026-11-01 · Updated 2026-11-28",
                     "Fix &lt;b&gt;this&lt;/b&gt; &amp; that"):  # fmt: skip
            self.assertIn(want, card)
        self.assertNotIn("<b>this", page)
        self.assertIn('aria-describedby="eg-hc-T-2"', page)
        t1 = page.split('id="eg-hc-T-1"')[1].split('<div class="eg-hc" ')[0]
        self.assertIn("Unlocks: T-2<", t1)
        self.assertIn("Row: Ready · chain below: 1 deep", t1)
        stub = page.split('id="eg-hc-OUT-1"')[1].split('<div class="eg-hc" ')[0]
        self.assertIn("Outside this epic", stub)
        self.assertIn("Unassigned", stub)
        self.assertIn("Unlocks: T-2<", stub)
        self.assertNotIn("<title>", page)

    def test_hover_card_is_wide_with_a_clipped_description(self):
        css = epic_graph_view.CSS
        self.assertIn(".eg-hc { position:fixed; z-index:20;"
                      " max-width:min(480px, calc(100vw - 16px));", css)  # fmt: skip
        desc = css.split(".eg-hc-desc {")[1].split("}")[0]
        self.assertIn("max-height:16em", desc)
        self.assertIn("overflow:hidden", desc)
        self.assertIn(".eg-hc-desc.eg-clip { -webkit-mask-image:linear-gradient(", css)
        self.assertIn("left = Math.max(8, Math.min(left, vw - w - 8));",
                      epic_graph_view.JS)  # fmt: skip

    def test_layout_stacks_rows_down_and_sizes_by_points(self):
        g = epic_graph.build(
            [task("A"), task("B", points=8), task("C")], [("A", "B"), ("A", "C")]
        )
        plan = epic_graph_view.layout(g)
        pos = plan.pos
        self.assertLess(pos["A"][1], pos["B"][1])
        self.assertEqual(pos["B"][1], pos["C"][1])
        self.assertGreater(pos["B"][2], epic_graph_view.MIN_W)
        self.assertEqual(pos["C"][2], epic_graph_view.FIXED_W)
        self.assertGreater(plan.height, 2 * epic_graph_view.NODE_H)

    def test_svg_draws_each_edge_on_its_planned_path(self):
        g = epic_graph.build([task(k) for k in IP_998_TASKS], IP_998_EDGES)
        plan = epic_graph_view.layout(g)
        out = epic_graph_view.svg(g, "jira")
        drawn = {
            (a, b): d
            for a, b, d in re.findall(
                r'data-from="([^"]+)" data-to="([^"]+)"><path d="([^"]+)"', out
            )
        }
        self.assertEqual(drawn, plan.paths)


def segments(d):
    """An orthogonal SVG path's segments: ("H", y, x1, x2) and
    ("V", x, y1, y2), each with its ends in ascending order."""
    out = []
    x = y = 0
    for op, a, b in re.findall(r"([MVH])(-?\d+)(?: (-?\d+))?", d):
        if op == "M":
            x, y = int(a), int(b)
        elif op == "H":
            out.append(("H", y, min(x, int(a)), max(x, int(a))))
            x = int(a)
        else:
            out.append(("V", x, min(y, int(a)), max(y, int(a))))
            y = int(a)
    return out


class Geometry(unittest.TestCase):
    def plan(self, lanes, edges, width=170):
        widths = {k: width for row in lanes for k in row if epic_graph.SLOT not in k}
        return epic_graph_layout.plan(lanes, edges, widths)

    def test_ip_998_lanes_run_straight_and_unrelated_edges_never_share_a_bar(self):
        g = epic_graph.build([task(k) for k in IP_998_TASKS], IP_998_EDGES)
        plan = self.plan(g["lanes"], g["edges"])
        centre = {k: x + w / 2 for k, (x, _, w) in plan.pos.items()}
        with self.subTest("each long edge's slots share one x"):
            long_edges = [e for e in g["edges"] if e["via"]]
            self.assertEqual(len(long_edges), 2)
            for e in long_edges:
                self.assertEqual(len({centre[s] for s in e["via"]}), 1, e)
        with self.subTest("between its first and last slot an edge only goes down"):
            for e in g["edges"]:
                if len(e["via"]) < 2:
                    continue
                top = plan.pos[e["via"][0]][1]
                bottom = plan.pos[e["via"][-1]][1] + epic_graph_layout.NODE_H
                bends = [
                    s for s in segments(plan.paths[(e["from"], e["to"])])
                    if s[0] == "H" and top < s[1] < bottom
                ]  # fmt: skip
                self.assertEqual(bends, [], e)
        with self.subTest("only edges sharing a blocker or a task share a bar"):
            runs = [
                (key, s)
                for key, d in plan.paths.items()
                for s in segments(d)
                if s[0] == "H"
            ]
            for i, (k1, (_, y1, a1, b1)) in enumerate(runs):
                for k2, (_, y2, a2, b2) in runs[i + 1 :]:
                    related = k1[0] == k2[0] or k1[1] == k2[1]
                    if not related and y1 == y2:
                        self.assertTrue(b1 < a2 or b2 < a1, (k1, k2, y1))
        segs = {key: segments(d) for key, d in plan.paths.items()}
        with self.subTest("no drawn line crosses another"):
            for k1, s1 in segs.items():
                for k2, s2 in segs.items():
                    if k1 == k2:
                        continue
                    for _, y, x1, x2 in (s for s in s1 if s[0] == "H"):
                        for _, x, y1, y2 in (s for s in s2 if s[0] == "V"):
                            self.assertFalse(
                                x1 < x < x2 and y1 < y < y2, (k1, k2, x, y)
                            )
        with self.subTest("no line runs through a card"):
            boxes = {k: p for k, p in plan.pos.items() if epic_graph.SLOT not in k}
            for key, s in segs.items():
                for _, x, y1, y2 in (v for v in s if v[0] == "V"):
                    for k, (bx, by, bw) in boxes.items():
                        inside = bx < x < bx + bw
                        overlaps = y1 < by + epic_graph_layout.NODE_H and by < y2
                        self.assertFalse(inside and overlaps, (key, k))
        with self.subTest("each row keeps its order with room between items"):
            for lane in g["lanes"]:
                for a, b in zip(lane, lane[1:]):
                    ax, _, aw = plan.pos[a]
                    self.assertLess(ax + aw, plan.pos[b][0], (a, b))

    def test_cards_and_lanes_sit_in_strict_columns(self):
        g = epic_graph.build([task(k) for k in IP_998_TASKS], IP_998_EDGES)
        widths = {k: 120 + 10 * i for i, k in enumerate(IP_998_TASKS)}
        plan = epic_graph_layout.plan(g["lanes"], g["edges"], widths)
        pitch = max(widths.values()) + epic_graph_layout.CARD_GAP
        centres = {k: x + w // 2 for k, (x, _, w) in plan.pos.items()}
        first = min(centres.values())
        for k, c in centres.items():
            self.assertEqual((c - first) % pitch, 0, k)

    def test_crossing_long_edges_still_lay_out_in_row_order(self):
        # Two long edges that swap sides between rows cannot both run
        # straight; the placement must bend them rather than reorder a row.
        s = epic_graph.SLOT
        a1, a2, b1, b2 = f"A{s}1", f"A{s}2", f"B{s}1", f"B{s}2"
        lanes = [["A", "B"], [a1, b1], [b2, a2], ["C", "D"]]
        edges = [
            {"from": "A", "to": "C", "broken": False, "via": [a1, a2]},
            {"from": "B", "to": "D", "broken": False, "via": [b1, b2]},
        ]
        plan = self.plan(lanes, edges)
        for lane in lanes:
            for a, b in zip(lane, lane[1:]):
                ax, _, aw = plan.pos[a]
                self.assertLess(ax + aw, plan.pos[b][0], (a, b))


SNAPSHOTS = ROOT / "scripts" / "task-dashboard" / "fixtures" / "epic_graph"


def graph_div(page):
    """The page's <div id="epic-graph">...</div>, balanced on nested divs,
    so a nav or header change elsewhere on the page leaves it alone."""
    start = page.index('<div id="epic-graph">')
    depth = 0
    for tag in re.finditer(r"<div\b|</div>", page[start:]):
        depth += 1 if tag.group() != "</div>" else -1
        if depth == 0:
            return page[start : start + tag.end()]
    raise AssertionError('unbalanced <div id="epic-graph">')


class NeutralModel(unittest.TestCase):
    """The page draws whatever model it is handed, with no tracker's names:
    a node whose key is a URL shows its `ref` and links to its `url`."""

    setUp = Initiatives.setUp
    tearDown = Initiatives.tearDown

    def test_url_shaped_key_shows_its_ref_and_links_its_url(self):
        key = "https://github.com/o/r/issues/7"
        url = "https://github.com/o/r/issues/7#node"
        node = task(key, url=url, ref="o/r#7")
        blocked = task("https://github.com/o/r/issues/8", ref="o/r#8")
        graph = epic_graph.build([node, blocked], [(key, blocked["key"])])
        work = {
            "key": "ms:o/r/1",
            "ref": "o/r milestone 1",
            "url": "https://github.com/o/r/milestone/1",
            "tracker": "github",
            "kind_label": "milestone",
            "summary": "First milestone",
            "status": "open",
            "priority": None,
            "ignored": False,
            "waits_on": [
                {"epic": "ms:o/r/2", "items": ["https://github.com/o/r/issues/9"],
                 "epic_ref": "Second milestone", "item_refs": ["o/r#9"]},
            ],
            "total": 2, "done": 0, "doing": 0, "to_do": 2, "open": 2,
            "ready": 1, "in_progress": 0, "blocked": 1,
            "chain_depth": graph["chain_depth"], "cyclic": False,
            "graph": graph,
        }  # fmt: skip
        theme = {
            "key": "github:o/r",
            "ref": "o/r",
            "url": "https://github.com/o/r",
            "tracker": "github",
            "section": "GitHub",
            "theme_label": "repo",
            "work_label": "milestone",
            "summary": "o/r",
            "status": None,
            "priority": None,
            "ignored": False,
            "works": [work],
        }
        model = {
            "done_window_days": 14,
            "sections": ["GitHub"],
            "theme_label": "repo",
            "themes": [theme],
            "unattached": {
                "summary": "No repo",
                "note": "milestones no repo holds",
                "work_label": "milestone",
                "count": 0,
                "works": [],
            },
        }
        m = views.Mirror(self.conn, CFG, NOW)
        inc = include.everything("initiatives")

        def page(**query):
            m.query = {k: [v] for k, v in query.items()}
            return epic_graph_view.render(m, inc, lambda _m: model)

        graph_page = page(theme=theme["key"], work=work["key"])
        self.assertIn('<text class="eg-key"', graph_page)
        self.assertIn(">#7</text>", graph_page)
        self.assertIn(f'<a href="{url}" target="_blank"', graph_page)
        self.assertIn('data-source="github"', graph_page)
        self.assertNotIn(f">{key}</text>", graph_page)
        self.assertIn("Blocked by: o/r#7</div>", graph_page)
        self.assertIn(
            f'<a href="{work["url"]}" target="_blank" rel="noopener" class="ref">'
            "o/r milestone 1</a>",
            graph_page,
        )
        overview = page()
        self.assertIn('<h2 class="eg-group">GitHub (1)</h2>', overview)
        self.assertIn(
            f'<a href="{theme["url"]}" target="_blank" rel="noopener" class="ref">'
            "o/r</a>",
            overview,
        )
        self.assertIn('title="1 milestone"', overview)
        self.assertNotIn("browse", overview + graph_page)
        # The theme's words are the model's, and a waits-on warning prints
        # refs, never the keys behind them.
        self.assertIn(">All repos</a> › ", graph_page)
        self.assertIn("waits on o/r#9 (Second milestone)", graph_page)
        self.assertNotIn("issues/9", graph_page)
        theme_page = page(theme=theme["key"])
        self.assertIn(">← All repos</a>", theme_page)
        self.assertIn('title="Hide this repo and everything under it"', theme_page)
        self.assertIn("No repo github:o/x in the mirror.", page(theme="github:o/x"))
        self.assertNotIn(
            "initiative",
            overview.replace("?theme=", "").replace("data-initiative=", ""),
        )


class Snapshot(unittest.TestCase):
    """The Initiatives tab's three levels, pinned as fixtures so any change to
    what they draw shows up as a fixture diff. Regenerate the fixtures with
    UPDATE_GOLDEN=1 only for an intended visual change."""

    setUp = Page.setUp
    tearDown = Page.tearDown

    def render(self, **query):
        return Page.render(self, **query)  # type: ignore[arg-type]

    def check(self, name, **query):
        # One <div> per line, so a fixture diff points at the card it changed.
        text = graph_div(self.render(**query)).replace("><div", ">\n<div") + "\n"
        golden = SNAPSHOTS / name
        if os.environ.get("UPDATE_GOLDEN"):
            golden.parent.mkdir(parents=True, exist_ok=True)
            golden.write_text(text, encoding="utf-8")
        self.assertEqual(
            text, golden.read_text(encoding="utf-8"), f"{name} drifted from its golden"
        )

    def test_overview(self):
        self.check("overview.html")

    def test_initiative_page(self):
        self.check("initiative.html", theme="INI-1")

    def test_epic_page(self):
        self.check("epic.html", theme="INI-1", work="EP-1")


if __name__ == "__main__":
    unittest.main()
