#!/usr/bin/env python3
"""Hermetic tests for the grading runner (scripts/co-review-trial/grade.py)
and the `grade` subcommand of scripts/co-review-trial.py.

The grader is a fake CLI (FAKE, below, run with this interpreter) injected
through the command builder. The grader export is a real co-review-snapshot.py
export of a capture written straight into a temp store, so release is
exercised for real. HOME is a temp dir, and nothing here touches the network.
"""

import hashlib
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


trial = load("co_review_trial_for_grade_tests", SCRIPT)
grade = trial.grade
launcher = trial.launcher

# Reads the packet on stdin, logs what it saw, answers one verdict per label
# plus one citing an omitted path. argv: mode, log path, pids path.
FAKE = textwrap.dedent(
    """\
    import json, os, re, sys, time
    mode, log, pids = sys.argv[1], sys.argv[2], sys.argv[3]
    packet = sys.stdin.read()
    with open(log, "a") as fh:
        fh.write(json.dumps({"cwd": os.getcwd(), "packet": packet,
                             "listing": sorted(os.listdir("."))}) + "\\n")
    with open(pids, "a") as fh:
        fh.write(f"{os.getpid()}\\n")
    if mode == "slow" and "SLOWME" in packet:
        time.sleep(60)
    if mode == "garbage" and "GARBAGE" in packet:
        print("this is not json")
        sys.exit(0)
    if mode == "crash" and "CRASHME" in packet:
        sys.exit(3)
    labels = re.findall(r"^### (.+)$", packet, re.M)
    verdicts = [
        {"file": "src/a.py", "line": 1, "issue": "issue from " + lab,
         "sources": [lab], "verdict": "high", "recommended_fix": "fix",
         "rationale": "because"}
        for lab in labels
    ]
    verdicts.append(
        {"file": ".claude/settings.json", "line": 2, "issue": "config",
         "sources": [labels[0]], "verdict": "medium", "recommended_fix": "",
         "rationale": "unchecked"})
    body = "```json\\n" + json.dumps(verdicts) + "\\n```"
    print(json.dumps({"type": "result", "is_error": False, "result": body}))
    """
)

LIVE_DIFF = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-print('a')\n+print('b')\n"
FORBIDDEN_RE = re.compile(r"repo|diff|snapshot", re.I)
TIMING = {
    "prep_s": 4242.125,
    "queue_s": 0.317,
    "dispatch_s": 98765.432,
    "elapsed_s": 1234.567,
    "started_at": 1765000000.123,
    "ended_at": 1765000123.456,
}


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    p = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    )
    return bool(p.stdout.strip()) and not p.stdout.strip().startswith("Z")


class GradeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.fake = self.tmp / "fake.py"
        self.fake.write_text(FAKE)
        self.log = self.tmp / "grader.log"
        self.pids = self.tmp / "pids"
        self.store = self.tmp / "captures"
        self.exports = self.tmp / "exports"
        self.grade_dir = self.tmp / "grading"
        self.grade_dir.mkdir()
        self.proto = trial.load_protocol(trial.DEFAULT_PROTOCOL)
        self.addCleanup(self.kill_leftovers)

    def kill_leftovers(self):
        if self.pids.exists():
            for line in self.pids.read_text().split():
                try:
                    os.kill(int(line), signal.SIGKILL)
                except (ProcessLookupError, ValueError):
                    pass

    # -- fixtures

    def capture(self):
        files = {
            "src/a.py": b"print('b')\n",
            ".claude/settings.json": b"{}\n",
            "README.md": b"hi\n",
        }
        capture_id = "f" * 16 + "-20261207T000000Z-abcdef"
        cap = self.store / capture_id
        if cap.exists():
            return capture_id
        (cap / "files").mkdir(parents=True)
        entries = []
        for path, data in sorted(files.items()):
            dest = cap / "files" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            entries.append(
                dict(
                    path=path,
                    mode="100644",
                    sha256=hashlib.sha256(data).hexdigest(),
                    status="head",
                    blob="0" * 40,
                )
            )
        (cap / "capture.json").write_text(
            json.dumps(
                dict(
                    version=1,
                    mode="pr",
                    capture_id=capture_id,
                    digest="f" * 64,
                    created_at="2026-12-07T00:00:00Z",
                    entries=entries,
                    skipped=[],
                    untracked=[],
                    repo=dict(git_dir=str(self.tmp), toplevel=str(self.tmp)),
                )
            )
        )
        return capture_id

    def exporter(self):
        return launcher.SnapshotExporter(
            self.capture(),
            1800,
            exports=self.exports,
            store=self.store,
            purpose="grader",
        )

    def exports_left(self):
        if not self.exports.exists():
            return []
        return sorted(
            str(p.relative_to(self.exports))
            for p in self.exports.rglob("*")
            if p.name not in (".lock", ".leases")
        )

    def launch_dir(self, reviewer, diff_out, repo_out, repo_done=True):
        d = self.tmp / f"launch-{reviewer}"
        d.mkdir()
        children = {}
        for child, out, done in (
            ("diff", diff_out, True),
            ("repo", repo_out, repo_done),
        ):
            if out is not None:
                (d / f"{child}.out").write_bytes(out.encode())
                (d / f"{child}.reads").write_text(f"/secret/{child}/read\n")
            if done:
                rec = {
                    "child": child,
                    "disposition": "ran" if out is not None else "failed",
                    "slot": 0,
                    "timings": TIMING,
                }
                (d / f"{child}.done").write_text(json.dumps(rec))
                children[child] = rec
        status = "done" if repo_done else "running"
        (d / "launch.json").write_text(
            json.dumps({"status": status, "children": children})
        )
        return d

    def pair_key(self, reviewer):
        return {
            "trial_version": self.proto["trial_version"],
            "host": "testhost",
            "run_id": "run-1",
            "reviewer": reviewer,
        }

    def write_input(self, codex_live=None, **arms):
        """Reviewer A is the main review; B is codex, C is agy."""
        codex = arms.get("codex", ("1. src/a.py:1 prints b\n", "1. src/a.py:1 b\n"))
        agy = arms.get("agy", ("- a.py looks fine\n", "- a.py line 1 ok\n"))
        dirs = {
            "codex": self.launch_dir("codex", *codex),
            "agy": self.launch_dir("agy", *agy),
        }
        data = {
            "trial_version": self.proto["trial_version"],
            "run_id": "run-1",
            "host": "testhost",
            "capture": self.capture(),
            "live": {
                "diff": LIVE_DIFF,
                "sources": [
                    {"label": "Reviewer A", "findings": "- main: ok\n"},
                    {
                        "label": "Reviewer B",
                        "findings": codex[0] if codex_live is None else codex_live,
                    },
                    {"label": "Reviewer C", "findings": agy[0]},
                ],
            },
            "enrolled": [
                {
                    "reviewer": "codex",
                    "label": "Reviewer B",
                    "pair_key": self.pair_key("codex"),
                    "launch_dir": str(dirs["codex"]),
                },
                {
                    "reviewer": "agy",
                    "label": "Reviewer C",
                    "pair_key": self.pair_key("agy"),
                    "launch_dir": str(dirs["agy"]),
                },
            ],
        }
        (self.grade_dir / "grade.json").write_text(json.dumps(data))
        return data

    def builder(self, mode="ok"):
        self.calls: list = []

        def build(model, instructions, export_path):
            self.calls.append((model, instructions, export_path))
            return launcher.ChildSpec(
                argv=[
                    sys.executable,
                    str(self.fake),
                    mode,
                    str(self.log),
                    str(self.pids),
                ],
                cwd=export_path,
            )

        return build

    def run_grading(self, mode="ok", proto=None, **kw):
        inp = trial.load_grade_input(self.grade_dir, self.proto)
        return grade.run_grading(
            inp,
            proto or self.proto,
            self.exporter(),
            ROOT,
            builder=self.builder(mode),
            poll_s=0.02,
            kill_grace=0.5,
            **kw,
        )

    def ledger(self):
        return self.home / ".claude" / "co-review" / "trial-repo-access.jsonl"

    def rows(self):
        return [json.loads(x) for x in self.ledger().read_text().splitlines()]

    def seen(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()]


def split_sections(packet):
    head, _, findings = packet.partition("## Findings\n")
    parts = re.split(r"^### (.+)$", findings, flags=re.M)
    return head, list(zip(parts[1::2], parts[2::2]))


class Packets(unittest.TestCase):
    live = {
        "diff": LIVE_DIFF,
        "sources": [
            {"label": "Reviewer A", "findings": "- main\n"},
            {"label": "Reviewer B", "findings": "- live b\n"},
            {"label": "Reviewer C", "findings": "- live c\n"},
        ],
    }

    def sections(self, b_diff="- live b\n", b_repo="- other b\n"):
        return [
            {
                "reviewer": "codex",
                "label": "Reviewer B",
                "diff": b_diff,
                "repo": b_repo,
            },
            {
                "reviewer": "agy",
                "label": "Reviewer C",
                "diff": "- live c\n",
                "repo": None,
            },
        ]

    def test_base_packet_is_the_live_packet_byte_for_byte(self):
        packets = grade.assemble_packets(self.live, self.sections())
        base = [p for p in packets if p.kind == "base"]
        self.assertEqual(len(base), 1)
        self.assertEqual(
            base[0].text, grade.render_packet(self.live["diff"], self.live["sources"])
        )
        self.assertEqual(
            base[0].contexts,
            {"Reviewer A": None, "Reviewer B": "diff", "Reviewer C": "diff"},
        )

    def test_a_swap_changes_only_the_target_findings_in_place(self):
        packets = grade.assemble_packets(self.live, self.sections())
        base = next(p for p in packets if p.kind == "base")
        swaps = [p for p in packets if p.kind == "swap"]
        self.assertEqual([(p.target) for p in swaps], ["codex"])
        swap = swaps[0]
        bh, bs = split_sections(base.text)
        sh, ss = split_sections(swap.text)
        self.assertEqual(bh, sh)
        self.assertEqual([lab for lab, _ in bs], [lab for lab, _ in ss])
        self.assertEqual(swap.labels, base.labels)
        changed = [lab for (lab, a), (_, b) in zip(bs, ss) if a != b]
        self.assertEqual(changed, ["Reviewer B"])
        self.assertIn("- other b", dict(ss)["Reviewer B"])
        self.assertEqual(swap.contexts["Reviewer B"], "repo")
        self.assertEqual(swap.contexts["Reviewer C"], "diff")

    def test_one_function_builds_both_arms(self):
        raw = b"1. src/a.py:1 claim \xe2\x9c\x93\n"
        self.assertEqual(grade.arm_section(raw), grade.arm_section(bytes(raw)))
        self.assertEqual(grade.arm_section(raw), grade.arm_section(raw.decode()))
        text = grade.arm_section(raw)
        packets = grade.assemble_packets(
            self.live, [dict(self.sections()[0], diff=text, repo=text)]
        )
        base = next(p for p in packets if p.kind == "base")
        swap = next(p for p in packets if p.kind == "swap")
        self.assertEqual(base.text, swap.text)

    def test_the_fence_outgrows_backticks_in_the_change(self):
        packet = grade.render_packet("x = '````'\n", [{"label": "R", "findings": "f"}])
        self.assertIn("`````\nx = '````'\n`````\n", packet)


class Grading(GradeCase):
    def test_grades_base_and_swaps_against_a_grader_export(self):
        self.write_input()
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        self.assertEqual(
            sorted((r["packet"], r["target"], r["status"]) for r in result["runs"]),
            [
                ("base", None, "graded"),
                ("swap", "agy", "graded"),
                ("swap", "codex", "graded"),
            ],
        )
        self.assertFalse(result["deadline_hit"])
        self.assertTrue(result["base_matches_live"])
        self.assertEqual(result["omitted"], {"base": 1, "swap:codex": 1, "swap:agy": 1})
        self.assertEqual(len(result["order"]), 3)
        self.assertIsInstance(result["seed"], int)
        # Every grader ran in the export, which holds no omitted path.
        seen = self.seen()
        self.assertEqual(len(seen), 3)
        cwds = {s["cwd"] for s in seen}
        self.assertEqual(len(cwds), 1)
        export = cwds.pop()
        self.assertTrue(export.startswith(str(self.exports)))
        for s in seen:
            self.assertNotIn(".claude", s["listing"])
            self.assertIn("src", s["listing"])
        self.assertEqual(self.exports_left(), [])
        # The real instructions and the pinned grader model.
        model, instructions, _ = self.calls[0]
        self.assertEqual(model, self.proto["models"]["grader"])
        self.assertIn("## How to judge", instructions)
        self.assertIn("## What you return", instructions)
        # Rows: one per verdict object, in one append.
        rows = self.rows()
        self.assertEqual(len(rows), 3 * 4)
        self.assertEqual({r["grading_id"] for r in rows}, {result["grading_id"]})
        self.assertEqual({r["seed"] for r in rows}, {result["seed"]})
        self.assertEqual(
            {r["file"]: r["omitted_path"] for r in rows},
            {"src/a.py": False, ".claude/settings.json": True},
        )
        codex_swap = [r for r in rows if r["target"] == "codex"]
        self.assertEqual(
            codex_swap[0]["source_contexts"],
            {"Reviewer A": None, "Reviewer B": "repo", "Reviewer C": "diff"},
        )
        base = [r for r in rows if r["packet"] == "base"]
        self.assertEqual(
            base[0]["source_contexts"],
            {"Reviewer A": None, "Reviewer B": "diff", "Reviewer C": "diff"},
        )
        self.assertEqual(
            base[0]["pair_keys"],
            {"codex": self.pair_key("codex"), "agy": self.pair_key("agy")},
        )
        for r in rows:
            self.assertEqual(r["status"], "graded")
            self.assertIn(r["verdict"], self.proto["grade_mapping"]["labels"])
            self.assertIn("issue", r)
        # The appendix: the swap's highs that name the target's label.
        swap_high = result["appendix"]["swap_high"]
        self.assertEqual(sorted(swap_high), ["agy", "codex"])
        self.assertEqual([v["sources"] for v in swap_high["codex"]], [["Reviewer B"]])

    def test_no_packet_carries_an_arm_a_path_or_a_timing(self):
        self.write_input()
        self.run_grading()
        seen = self.seen()
        export = seen[0]["cwd"]
        for s in seen:
            packet = s["packet"]
            self.assertIsNone(FORBIDDEN_RE.search(packet), packet)
            self.assertNotIn(export, packet)
            self.assertNotIn(str(self.tmp), packet)
            self.assertNotIn("codex", packet)
            self.assertNotIn("agy", packet)
            for value in TIMING.values():
                self.assertNotIn(str(value), packet)
        # The base packet is the live one.
        data = json.loads((self.grade_dir / "grade.json").read_text())
        live = grade.render_packet(data["live"]["diff"], data["live"]["sources"])
        self.assertIn(live, [s["packet"] for s in seen])

    def test_a_differing_diff_out_is_graded_and_flagged(self):
        self.write_input(codex_live="1. something else\n")
        result, code = self.run_grading()
        self.assertEqual(code, 0)
        self.assertFalse(result["base_matches_live"])
        self.assertEqual({r["base_matches_live"] for r in self.rows()}, {False})

    def test_a_repo_child_with_no_output_gets_a_no_input_row(self):
        self.write_input(agy=("- a.py looks fine\n", None))
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "agy")]["status"], "no-input")
        self.assertEqual(len(self.seen()), 2)
        no_input = [r for r in self.rows() if r["status"] == "no-input"]
        self.assertEqual(len(no_input), 1)
        self.assertEqual(no_input[0]["target"], "agy")
        self.assertEqual(set(no_input[0]["source_contexts"].values()), {None})
        self.assertNotIn("agy", result["appendix"]["swap_high"])

    def test_the_wait_ends_when_a_running_repo_child_finishes(self):
        self.write_input(agy=("- a.py looks fine\n", "- a.py line 1 ok\n", False))
        agy_dir = self.tmp / "launch-agy"
        sleeps: list = []

        def sleep(seconds):
            # The repo child finishes while the grading waits on it.
            if not sleeps:
                (agy_dir / "repo.done").write_text(
                    json.dumps({"child": "repo", "disposition": "ran", "slot": 1})
                )
                (agy_dir / "launch.json").write_text(json.dumps({"status": "done"}))
            sleeps.append(seconds)
            time.sleep(seconds)

        result, code = self.run_grading(sleep=sleep)
        self.assertEqual(code, 0, result)
        self.assertTrue(sleeps)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "agy")]["status"], "graded")
        self.assertEqual(len(self.seen()), 3)

    def test_a_repo_child_still_running_past_the_wait_gets_a_no_input_row(self):
        self.write_input(agy=("- a.py looks fine\n", "- a.py line 1 ok\n", False))
        proto = json.loads(json.dumps(self.proto))
        proto["deadlines"]["shared_deadline_seconds"] = 0.3
        start = time.time()
        with mock.patch.object(grade, "WAIT_MARGIN_S", 0.0):
            result, code = self.run_grading(proto=proto)
        self.assertLess(time.time() - start, 20)
        self.assertEqual(code, 0, result)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("base", None)]["status"], "graded")
        self.assertEqual(runs[("swap", "codex")]["status"], "graded")
        self.assertEqual(runs[("swap", "agy")]["status"], "no-input")
        self.assertEqual(
            runs[("swap", "agy")]["reason"], "the repo child is not terminal"
        )
        self.assertEqual(len(self.seen()), 2)

    def test_a_repo_child_finishing_mid_read_is_not_terminal_not_empty(self):
        # repo.done lands after its `.out` was looked for: the reason must
        # come from the `.done` read first, not from one read afterwards.
        self.write_input(agy=("- a.py looks fine\n", "- a.py line 1 ok\n", False))
        agy_dir = self.tmp / "launch-agy"
        proto = json.loads(json.dumps(self.proto))
        proto["deadlines"]["shared_deadline_seconds"] = 0.3
        real = grade.read_arm

        def read_arm(launch_dir, child):
            out = real(launch_dir, child)
            if launch_dir == agy_dir and child == "repo":
                (agy_dir / "repo.done").write_text(json.dumps({"child": "repo"}))
            return out

        with (
            mock.patch.object(grade, "WAIT_MARGIN_S", 0.0),
            mock.patch.object(grade, "read_arm", read_arm),
        ):
            result, code = self.run_grading(proto=proto)
        self.assertEqual(code, 0, result)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(
            runs[("swap", "agy")]["reason"], "the repo child is not terminal"
        )

    def test_a_diff_child_with_no_output_keeps_the_live_findings(self):
        self.write_input(
            codex=(None, "1. src/a.py:1 b\n"), codex_live="1. src/a.py:1 prints b\n"
        )
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        data = json.loads((self.grade_dir / "grade.json").read_text())
        live = grade.render_packet(data["live"]["diff"], data["live"]["sources"])
        self.assertIn(live, [s["packet"] for s in self.seen()])
        self.assertTrue(result["base_matches_live"])
        self.assertEqual(result["diff_no_output"], ["Reviewer B"])
        rows = self.rows()
        self.assertTrue(rows)
        self.assertEqual({tuple(r["diff_no_output"]) for r in rows}, {("Reviewer B",)})

    def test_an_empty_diff_out_is_a_real_review_not_no_output(self):
        self.write_input(codex=("", "1. src/a.py:1 b\n"), codex_live="")
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["diff_no_output"], [])
        self.assertEqual({tuple(r["diff_no_output"]) for r in self.rows()}, {()})

    def test_invalid_output_marks_the_run_invalid(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        result, code = self.run_grading(mode="garbage")
        self.assertEqual(code, 1)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "codex")]["status"], "invalid")
        self.assertEqual(runs[("base", None)]["status"], "graded")
        invalid = [r for r in self.rows() if r["status"] == "invalid"]
        self.assertEqual(len(invalid), 1)
        self.assertIsNone(invalid[0]["verdict"])

    def test_a_grader_that_exits_non_zero_is_invalid(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        result, code = self.run_grading(mode="crash")
        self.assertEqual(code, 1)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "codex")]["status"], "invalid")
        self.assertEqual(runs[("swap", "codex")]["reason"], "exit 3")
        self.assertEqual(runs[("base", None)]["status"], "graded")

    def test_the_grading_deadline_writes_what_finished(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "SLOWME\n"))
        proto = json.loads(json.dumps(self.proto))
        proto["deadlines"]["grading_deadline_seconds"] = 3
        start = time.time()
        result, code = self.run_grading(mode="slow", proto=proto)
        self.assertLess(time.time() - start, 20)
        self.assertEqual(code, 1)
        self.assertTrue(result["deadline_hit"])
        self.assertIsNone(result["appendix"])
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "codex")]["status"], "missing")
        self.assertEqual(runs[("swap", "codex")]["reason"], "grading deadline")
        self.assertEqual(runs[("base", None)]["status"], "graded")
        self.assertEqual(runs[("swap", "agy")]["status"], "graded")
        rows = self.rows()
        self.assertEqual(
            [r["target"] for r in rows if r["status"] == "missing"], ["codex"]
        )
        self.assertEqual(len([r for r in rows if r["status"] == "graded"]), 2 * 4)
        self.assertEqual(self.exports_left(), [])
        for pid in (int(p) for p in self.pids.read_text().split()):
            self.assertFalse(pid_alive(pid), pid)

    def test_sigterm_kills_the_graders_and_releases_the_export(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "SLOWME\n"))
        sent: list = []

        def sleep(s):
            # Once the slow grader has started, cancel the grading.
            if not sent and self.log.exists() and len(self.seen()) == 3:
                sent.append(1)
                os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(s)

        result, code = self.run_grading(mode="slow", sleep=sleep)
        self.assertEqual(code, 1)
        self.assertIsNone(result["appendix"])
        self.assertFalse(result["deadline_hit"])
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "codex")]["reason"], "cancelled (SIGTERM)")
        self.assertEqual(self.exports_left(), [])
        for pid in (int(p) for p in self.pids.read_text().split()):
            self.assertFalse(pid_alive(pid), pid)

    def test_opens_nothing_under_the_ledger_dir_but_the_append(self):
        self.write_input()
        ledger_dir = self.home / ".claude" / "co-review"
        ledger_dir.mkdir(parents=True)
        (ledger_dir / "findings.jsonl").write_text("{}\n")
        opened = []
        active = [True]

        def hook(event, args):
            if not active[0] or event not in ("open", "os.open"):
                return
            path = args[0]
            if isinstance(path, int):
                return
            path = os.fsdecode(path)
            if os.path.abspath(path).startswith(str(ledger_dir)):
                opened.append((event, path, args[1], args[2]))

        sys.addaudithook(hook)
        try:
            result, code = self.run_grading()
        finally:
            active[0] = False
        self.assertEqual(code, 0, result)
        self.assertTrue(opened)
        for event, path, mode, flags in opened:
            self.assertEqual(path, str(self.ledger()))
            self.assertEqual(flags & os.O_ACCMODE, os.O_WRONLY, (event, mode))
            self.assertTrue(flags & os.O_APPEND)


class Grader(unittest.TestCase):
    def test_the_default_command_is_headless_restricted_and_read_only(self):
        spec = grade.default_grader_command("m-1", "INSTR", Path("/x/export"))
        self.assertEqual(
            spec.argv,
            [
                "claude",
                "-p",
                "--model",
                "m-1",
                "--restricted",
                "--strict-mcp-config",
                "--tools",
                "Read,Glob,Grep",
                "--no-session-persistence",
                "--output-format",
                "json",
                "--append-system-prompt",
                "INSTR",
            ],
        )
        self.assertNotIn("--bare", spec.argv)
        self.assertEqual(spec.cwd, Path("/x/export"))
        self.assertIsNone(spec.env)

    def test_instructions_come_from_the_reconciler_body(self):
        text = grade.grader_instructions(ROOT)
        body = (ROOT / "agents" / "co-review-reconciler.md").read_text()
        judge = body[body.index("## How to judge") :].strip()
        self.assertIn(judge, text)
        self.assertIn("## What you return", text)
        self.assertNotIn("## You never modify anything", text)
        self.assertIn(grade.WORKDIR_LINE, text)

    def test_output_validation(self):
        labels = ["Reviewer A", "Reviewer B"]
        verdicts = ["high", "wrong"]

        def out(result):
            return json.dumps({"type": "result", "result": result})

        good = json.dumps([{"verdict": "high", "sources": ["Reviewer A"]}])
        self.assertEqual(
            grade.parse_grader_output(out(good), labels, verdicts)[0],
            [{"verdict": "high", "sources": ["Reviewer A"]}],
        )
        fenced = "```json\n" + good + "\n```"
        self.assertIsNotNone(
            grade.parse_grader_output(out(fenced), labels, verdicts)[0]
        )
        for bad in (
            "nope",
            out("nope"),
            out(json.dumps({"a": 1})),
            out(json.dumps([{"verdict": "great", "sources": ["Reviewer A"]}])),
            out(json.dumps([{"verdict": "high", "sources": ["Reviewer Z"]}])),
            out(json.dumps([{"verdict": "high", "sources": []}])),
            out(json.dumps(["x"])),
            json.dumps({"type": "result", "is_error": True, "result": good}),
        ):
            arr, why = grade.parse_grader_output(bad, labels, verdicts)
            self.assertIsNone(arr, bad)
            self.assertTrue(why)


class Input(GradeCase):
    def test_malformed_input_is_refused(self):
        def edit(fn):
            data = self.write_input()
            fn(data)
            (self.grade_dir / "grade.json").write_text(json.dumps(data))

        cases = [
            (lambda d: d.update(trial_version="x"), "not from"),
            (lambda d: d.update(capture="../x"), "capture"),
            (lambda d: d["enrolled"][0].update(label="Reviewer Q"), "not a live"),
            (
                lambda d: d["live"]["sources"].append(
                    {"label": "Reviewer A", "findings": ""}
                ),
                "duplicate label",
            ),
            (lambda d: d["enrolled"][0].update(launch_dir="rel/dir"), "absolute"),
            (lambda d: d["enrolled"][0].update(launch_dir="/no/such/dir"), "exist"),
            (lambda d: d["enrolled"][1].update(label="Reviewer B"), "duplicate"),
            (
                lambda d: d["enrolled"][0]["pair_key"].update(run_id="run-2"),
                "this review",
            ),
            (lambda d: d["enrolled"][0].update(reviewer="grok"), "not enrolled"),
            (lambda d: d["live"].update(sources=[]), "non-empty"),
        ]
        for i, (fn, message) in enumerate(cases):
            with self.subTest(message=message):
                for d in self.tmp.glob("launch-*"):
                    for f in d.iterdir():
                        f.unlink()
                    d.rmdir()
                edit(fn)
                with self.assertRaisesRegex(trial.TrialError, message):
                    trial.load_grade_input(self.grade_dir, self.proto)

    def test_cli_without_grade_json_is_exit_2(self):
        p = subprocess.run(
            [sys.executable, str(SCRIPT), "grade", "--run-dir", str(self.tmp / "nope")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("not found", json.loads(p.stdout)["error"])

    def test_grade_is_a_subcommand(self):
        parser = trial.build_parser()
        args = parser.parse_args(["grade", "--run-dir", "x"])
        self.assertIs(args.func, trial.cmd_grade)


if __name__ == "__main__":
    unittest.main()
