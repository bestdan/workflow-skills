#!/usr/bin/env python3
"""Hermetic tests for the grading runner (scripts/co-review-trial/grade.py)
and the `grade` subcommand of scripts/co-review-trial.py.

The grader is a fake CLI (FAKE, below, run with this interpreter) injected
through the command builder. The grader export is a real co-review-snapshot.py
export of a capture written straight into a temp store, so release is
exercised for real. HOME is a temp dir, and nothing here touches the network.
"""

import contextlib
import hashlib
import importlib.util
import io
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
        print("boom " * 5000, file=sys.stderr)
        sys.exit(3)
    if mode == "empty":
        print(json.dumps({"type": "result", "is_error": False, "result": "[]"}))
        sys.exit(0)
    labels = re.findall(r"^### (.+)$", packet, re.M)
    # A section may steer its own verdict: @file:<path>, @issue:<word>, @medium.
    parts = re.split(r"^### (.+)$", packet.partition("## Findings\\n")[2],
                     flags=re.M)
    texts = dict(zip(parts[1::2], parts[2::2]))
    def pick(lab, key, default):
        m = re.search("@" + key + r":(\\S+)", texts.get(lab, ""))
        return m.group(1) if m else default
    verdicts = [
        {"file": pick(lab, "file", "src/a.py"), "line": 1,
         "issue": pick(lab, "issue", "issue from " + lab),
         "sources": [lab],
         "verdict": "medium" if "@medium" in texts.get(lab, "") else "high",
         "recommended_fix": "fix", "rationale": "because"}
        for lab in labels
    ]
    verdicts.append(
        {"file": ".claude/settings.json", "line": 2, "issue": "config",
         "sources": [labels[0]], "verdict": "medium", "recommended_fix": "",
         "rationale": "unchecked"})
    body = "```json\\n" + json.dumps(verdicts) + "\\n```"
    envelope = {"type": "result", "is_error": False, "result": body}
    if mode == "usage":
        envelope["usage"] = {"input_tokens": 10, "cache_read_input_tokens": 100,
                             "cache_creation_input_tokens": 5, "output_tokens": 7}
    print(json.dumps(envelope))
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
            json.dumps(
                {
                    "status": status,
                    "children": children,
                    "pair_key": self.pair_key(reviewer),
                }
            )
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

    def test_every_row_carries_the_attempts_grader_usage(self):
        """Three graders (base, two swaps) each report 10 + 100 cached + 5
        cache-written input and 7 output: 345 and 21. No run_dir, so no
        matcher ran: 0 and 0, known."""
        self.write_input()
        result, code = self.run_grading(mode="usage")
        self.assertEqual(code, 0, result)
        usage = {
            (r["usage_attempt"], r["grader_input_tokens"], r["grader_output_tokens"],
             r["matcher_input_tokens"], r["matcher_output_tokens"])
            for r in self.rows()
        }  # fmt: skip
        self.assertEqual(len(usage), 1)
        self.assertEqual(next(iter(usage))[1:], (345, 21, 0, 0))

    def test_a_grader_without_usage_leaves_the_grader_counts_unknown(self):
        self.write_input()
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        row = self.rows()[0]
        self.assertIsNone(row["grader_input_tokens"])
        self.assertIsNone(row["grader_output_tokens"])
        self.assertEqual(row["matcher_input_tokens"], 0)

    def test_a_grader_that_exits_non_zero_is_invalid(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        result, code = self.run_grading(mode="crash")
        self.assertEqual(code, 1)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "codex")]["status"], "invalid")
        self.assertEqual(runs[("swap", "codex")]["reason"], "exit 3")
        self.assertEqual(runs[("base", None)]["status"], "graded")

    def test_invalid_grader_stderr_is_saved_as_a_bounded_tail(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        result, code = self.run_grading(mode="crash", run_dir=self.grade_dir)
        self.assertEqual(code, 1, result)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        crash = runs[("swap", "codex")]
        self.assertEqual(crash["reason"], "exit 3")
        rows = self.rows()
        invalid = [r for r in rows if r.get("status") == "invalid"]
        self.assertEqual(len(invalid), 1)
        name = f"grader-{crash['dispatch_index']}.stderr"
        self.assertEqual(crash["stderr_tail"], name)
        self.assertEqual(invalid[0]["stderr_tail"], name)
        path = self.grade_dir / name
        self.assertEqual(path.read_bytes(), (b"boom " * 5000 + b"\n")[-8192:])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("boom ", self.ledger().read_text())
        for row in rows:
            if row.get("status") == "graded":
                self.assertIsNone(row["stderr_tail"])
        self.assertNotIn("stderr_tail", runs[("base", None)])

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

    def test_sigterm_during_the_child_wait_skips_export_and_dispatch(self):
        self.write_input(agy=("- a.py looks fine\n", "- a.py line 1 ok\n", False))
        inp = trial.load_grade_input(self.grade_dir, self.proto)
        exporter = mock.Mock(wraps=self.exporter())
        sent: list = []

        def sleep(_seconds):
            if not sent:
                sent.append(signal.SIGTERM)
                os.kill(os.getpid(), signal.SIGTERM)

        result, code = grade.run_grading(
            inp,
            self.proto,
            exporter,
            ROOT,
            builder=self.builder(),
            sleep=sleep,
            poll_s=0.02,
            kill_grace=0.5,
            run_dir=self.grade_dir,
        )
        self.assertEqual(sent, [signal.SIGTERM])
        self.assertEqual(code, 1, result)
        exporter.reclaim.assert_not_called()
        exporter.build.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.log.exists())
        self.assertFalse(result["deadline_hit"])
        reason = "cancelled (SIGTERM)"
        dispatched = [r for r in result["runs"] if r["dispatch_index"] is not None]
        self.assertEqual(len(dispatched), 2)
        for run in dispatched:
            self.assertEqual(run["status"], "missing")
            self.assertEqual(run["reason"], reason)
        self.assertEqual(
            [r["reason"] for r in self.rows() if r.get("status") == "missing"],
            [reason, reason],
        )
        self.assertEqual(
            json.loads((self.grade_dir / "appendix.json").read_text()),
            {"skipped": reason},
        )

    def test_an_unwritable_ledger_without_an_appendix_keeps_the_packets(self):
        self.write_input()
        parent = self.tmp / "a-file"
        parent.touch()
        gradings = self.tmp / "gradings"
        result, code = self.run_grading(ledger=parent / "rows.jsonl", gradings=gradings)
        self.assertEqual(code, 2, result)
        self.assertIn("cannot append", result["error"])
        self.assertNotIn("purge", result)
        self.assertTrue((gradings / result["grading_id"] / "packets").is_dir())
        self.assertFalse((self.grade_dir / "appendix.json").exists())

    def test_cmd_grade_appends_rows_and_writes_the_appendix(self):
        self.write_input()
        stdout = io.StringIO()
        run_grading = trial.grade.run_grading
        builder = self.builder()

        def grade_with_fake(*args, **kwargs):
            return run_grading(
                *args, builder=builder, poll_s=0.02, kill_grace=0.5, **kwargs
            )

        with (
            mock.patch.dict(os.environ, {"CO_REVIEW_TRIAL_HOME": str(self.tmp)}),
            mock.patch.object(trial.grade, "run_grading", grade_with_fake),
            contextlib.redirect_stdout(stdout),
        ):
            code = trial.main(["grade", "--run-dir", str(self.grade_dir)])
        self.assertEqual(code, 0, stdout.getvalue())
        lines = stdout.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        result = json.loads(lines[0])
        self.assertEqual([r["status"] for r in result["runs"]], ["graded"] * 3)
        graded = [r for r in self.rows() if r.get("status") == "graded"]
        self.assertEqual(len(graded), 12)
        self.assertEqual(
            json.loads((self.grade_dir / "appendix.json").read_text()),
            {"skipped": "live report missing"},
        )
        self.assertFalse((self.grade_dir / "matcher.jsonl").exists())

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
            # A path prefix, not a string one: T/ is .claude/co-review-trial/.
            if os.path.abspath(path).startswith(str(ledger_dir) + os.sep):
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

        good = {
            "verdict": "high",
            "sources": ["Reviewer A"],
            "file": "src/a.py",
            "line": 1,
            "issue": "claim",
            "recommended_fix": "fix",
            "rationale": "because",
        }
        good_json = json.dumps([good])
        self.assertEqual(
            grade.parse_grader_output(out(good_json), labels, verdicts), ([good], None)
        )
        fenced = "```json\n" + good_json + "\n```"
        self.assertIsNotNone(
            grade.parse_grader_output(out(fenced), labels, verdicts)[0]
        )
        nullable = dict(good, file=None, line=None, extra="allowed")
        self.assertEqual(
            grade.parse_grader_output(out(json.dumps([nullable])), labels, verdicts),
            ([nullable], None),
        )
        for bad in (
            "nope",
            out("nope"),
            out(json.dumps({"a": 1})),
            out(json.dumps([dict(good, verdict="great")])),
            out(json.dumps([dict(good, sources=["Reviewer Z"])])),
            out(json.dumps([dict(good, sources=[])])),
            out(json.dumps(["x"])),
            json.dumps({"type": "result", "is_error": True, "result": good_json}),
        ):
            arr, why = grade.parse_grader_output(bad, labels, verdicts)
            self.assertIsNone(arr, bad)
            self.assertTrue(why)

        for field, value in (
            ("issue", None),
            ("recommended_fix", 3),
            ("rationale", []),
            ("file", 3),
            ("line", True),
            ("line", 1.5),
        ):
            missing = {k: v for k, v in good.items() if k != field}
            for bad in (missing, dict(good, **{field: value})):
                with self.subTest(field=field, bad=bad):
                    self.assertEqual(
                        grade.parse_grader_output(
                            out(json.dumps([bad])), labels, verdicts
                        ),
                        (None, f"verdict 0 has a bad {field}"),
                    )


def same_issue_backend(calls, fail=None):
    """A counting fake matcher: pairs same-file items whose issue text is
    equal. `fail(input_obj)` may raise or return text to answer instead."""

    def backend(input_obj, timeout_s):
        calls.append((input_obj, timeout_s))
        if fail is not None:
            return fail(input_obj)
        pairs = [
            [x["id"], y["id"]]
            for x in input_obj["a"]
            for y in input_obj["b"]
            if (x["file"], x["issue"]) == (y["file"], y["issue"])
        ]
        return "```json\n" + json.dumps({"pairs": pairs}) + "\n```"

    return backend


def live_item(file="src/a.py", issue="something", line=1):
    return {"file": file, "line": line, "issue": issue, "severity": "high"}


class Appendix(GradeCase):
    """The repo-only appendix, matched with a counting fake matcher."""

    def setUp(self):
        super().setUp()
        self.mcalls: list = []
        self.frozen = json.loads(json.dumps(self.proto))
        self.frozen["models"]["matcher"] = "m-match"
        self.frozen["models"]["matcher_prompt_sha256"] = "a" * 64

    def write_live(self, items):
        (self.grade_dir / "live-findings.json").write_text(json.dumps(items))

    def grade_with_appendix(self, fail=None, **kw):
        kw.setdefault("proto", self.frozen)
        kw.setdefault("matcher_backend", same_issue_backend(self.mcalls, fail))
        return self.run_grading(run_dir=self.grade_dir, **kw)

    def appendix(self):
        return json.loads((self.grade_dir / "appendix.json").read_text())

    def matcher_log(self):
        path = self.grade_dir / "matcher.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text().splitlines()]

    def appendix_rows(self):
        return [r for r in self.rows() if r.get("appendix") is True]

    def assert_skipped(self, reason, calls=0):
        self.assertEqual(self.appendix(), {"skipped": reason})
        self.assertEqual(len(self.mcalls), calls)
        rows = self.appendix_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["skipped"], reason)
        for key in ("raised_by", "file", "line", "issue", "recommended_fix"):
            self.assertIsNone(rows[0][key])

    # -- matching

    def test_drops_what_the_live_report_names_and_keeps_the_rest(self):
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@issue:nullderef\n"),
            agy=("- a.py looks fine\n", "@issue:leak @file:src/c.py\n"),
        )
        self.write_live([live_item(issue="nullderef")])
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        self.assertEqual(
            self.appendix(),
            {
                "grading_id": result["grading_id"],
                "findings": [
                    {
                        "file": "src/c.py",
                        "line": 1,
                        "issue": "leak",
                        "recommended_fix": "fix",
                        "raised_by": ["agy"],
                    }
                ],
            },
        )
        # Stdout's appendix is still every swap high.
        self.assertEqual(sorted(result["appendix"]["swap_high"]), ["agy", "codex"])
        # agy's finding had nothing in its file: only codex's comparison ran.
        self.assertEqual(len(self.mcalls), 1)
        log = self.matcher_log()
        self.assertEqual(len(log), 1)
        entry = log[0]
        self.assertEqual(entry["purpose"], "live:codex")
        self.assertEqual(entry["model"], "m-match")
        self.assertEqual(entry["prompt_sha256"], "a" * 64)
        self.assertEqual(entry["input"], self.mcalls[0][0])
        self.assertIn('"pairs"', entry["output"])
        self.assertNotIn("error", entry)
        # Only finding text and locations reach the model.
        self.assertEqual(len(entry["input"]["a"]), 1)
        self.assertEqual(len(entry["input"]["b"]), 2)  # live + base sibling
        for item in entry["input"]["a"] + entry["input"]["b"]:
            self.assertEqual(set(item), {"id", "file", "line", "issue"})
        text = json.dumps(entry["input"])
        for word in ("codex", "agy", "sources", "verdict", "fix", "because", "high"):
            self.assertNotIn(word, text)
        # The appendix rows land in the same ledger.
        rows = self.appendix_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["raised_by"], ["agy"])
        self.assertEqual(rows[0]["file"], "src/c.py")
        self.assertIsNone(rows[0]["skipped"])
        self.assertEqual(rows[0]["grading_id"], result["grading_id"])
        self.assertEqual(rows[0]["pair_keys"]["codex"], self.pair_key("codex"))
        self.assertEqual(len(self.rows()), 3 * 4 + 1)

    def test_a_survivor_both_reviewers_raised_appears_once(self):
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@issue:race @file:./src/n.py\n"),
            agy=("- a.py looks fine\n", "@issue:race @file:src/n.py\n"),
        )
        self.write_live([live_item(issue="race")])  # another file
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        findings = self.appendix()["findings"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["raised_by"], ["agy", "codex"])
        self.assertEqual(findings[0]["file"], "./src/n.py")  # codex is first
        self.assertEqual([e["purpose"] for e in self.matcher_log()], ["cross"])
        self.assertEqual(len(self.appendix_rows()), 1)

    def test_a_swap_medium_never_appears(self):
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@medium @file:src/m.py\n"),
            agy=("- a.py looks fine\n", "@medium @file:src/m.py\n"),
        )
        self.write_live([])
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        self.assertEqual(self.appendix()["findings"], [])
        self.assertEqual(self.mcalls, [])
        self.assertEqual(self.appendix_rows(), [])

    def test_a_high_with_nothing_in_its_file_makes_no_call(self):
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@issue:x @file:src/x.py\n"),
            agy=("- a.py looks fine\n", "@issue:y @file:src/y.py\n"),
        )
        self.write_live([live_item(issue="x")])
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        self.assertEqual(self.mcalls, [])
        self.assertEqual(self.matcher_log(), [])
        self.assertEqual(
            [(f["file"], f["raised_by"]) for f in self.appendix()["findings"]],
            [("src/x.py", ["codex"]), ("src/y.py", ["agy"])],
        )

    def test_the_diff_siblings_base_findings_drop_a_matching_high(self):
        # Each swap high repeats what the base run graded for the same label.
        self.write_input()
        self.write_live([])
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        self.assertEqual(self.appendix()["findings"], [])
        self.assertEqual(
            sorted(e["purpose"] for e in self.matcher_log()),
            ["live:agy", "live:codex"],
        )
        for entry in self.matcher_log():
            self.assertEqual(len(entry["input"]["b"]), 1)

    # -- skips

    def test_a_passed_grading_deadline_skips_with_no_call(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "SLOWME\n"))
        self.write_live([])
        self.frozen["deadlines"]["grading_deadline_seconds"] = 3
        result, code = self.grade_with_appendix(mode="slow")
        self.assertEqual(code, 1)
        self.assertTrue(result["deadline_hit"])
        self.assertIsNone(result["appendix"])
        self.assert_skipped("grading deadline")

    def test_the_deadline_passing_mid_match_skips(self):
        def times_out(_input):
            raise grade.MatcherTimeout()

        self.write_input()
        self.write_live([])
        result, code = self.grade_with_appendix(fail=times_out)
        self.assertEqual(code, 0, result)
        self.assert_skipped("grading deadline", calls=1)
        self.assertEqual(self.matcher_log()[0]["error"], "grading deadline")

        # The clock passing the deadline while the call ran does the same.
        offset = [0.0]

        def late(input_obj):
            offset[0] = 10.0**6
            return json.dumps({"pairs": []})

        for d in self.tmp.glob("launch-*"):
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
        self.mcalls.clear()
        self.ledger().unlink()
        self.write_input()
        result, code = self.grade_with_appendix(
            fail=late, clock=lambda: time.time() + offset[0]
        )
        self.assert_skipped("grading deadline", calls=1)

    def test_matcher_calls_that_report_no_usage_are_unknown(self):
        """The injected fake matcher reports no usage, so once it is called
        the attempt's matcher counts are unknown, not zero."""
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@issue:nullderef\n"),
            agy=("- a.py looks fine\n", "@issue:leak @file:src/c.py\n"),
        )
        self.write_live([live_item(issue="nullderef")])
        self.grade_with_appendix()
        self.assertTrue(self.mcalls)
        grading = [r for r in self.rows() if not r.get("appendix")]
        self.assertEqual({r["matcher_input_tokens"] for r in grading}, {None})

    def test_a_missing_live_report_skips(self):
        self.write_input()
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        self.assert_skipped("live report missing")

    def test_an_invalid_live_report_skips(self):
        self.write_input()
        (self.grade_dir / "live-findings.json").write_text("{not json")
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 0, result)
        self.assert_skipped("live report invalid")

    def test_live_report_validation(self):
        good = [live_item(), live_item(line=None)]
        self.write_live(good)
        self.assertEqual(grade.read_live_findings(self.grade_dir), good)
        for bad in (
            {"a": 1},
            [1],
            [dict(live_item(), line=True)],
            [dict(live_item(), line="1")],
            [dict(live_item(), file=None)],
            [{"file": "x", "line": 1, "issue": "i"}],
            [live_item(), dict(live_item(), issue=3)],
        ):
            with self.subTest(bad=bad):
                self.write_live(bad)
                with self.assertRaises(grade.AppendixSkip) as cm:
                    grade.read_live_findings(self.grade_dir)
                self.assertEqual(cm.exception.reason, "live report invalid")

    def test_an_unfrozen_matcher_skips(self):
        half = json.loads(json.dumps(self.frozen))
        half["models"]["matcher_prompt_sha256"] = None
        for proto in (self.proto, half):
            with self.subTest(matcher=proto["models"]["matcher"]):
                for d in self.tmp.glob("launch-*"):
                    for f in d.iterdir():
                        f.unlink()
                    d.rmdir()
                if self.ledger().exists():
                    self.ledger().unlink()
                self.write_input()
                self.write_live([])
                result, code = self.grade_with_appendix(proto=proto)
                self.assertEqual(code, 0, result)
                self.assert_skipped("matcher not frozen")

    def test_a_failing_matcher_skips_and_is_recorded(self):
        def boom(_input):
            raise RuntimeError("boom")

        self.write_input()
        self.write_live([])
        result, code = self.grade_with_appendix(fail=boom)
        self.assertEqual(code, 0, result)
        self.assert_skipped("matcher failed: boom", calls=1)
        log = self.matcher_log()
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["error"], "matcher failed: boom")
        self.assertIsNone(log[0]["output"])

    def test_sigterm_skips_the_appendix_as_cancelled(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "SLOWME\n"))
        self.write_live([])
        sent: list = []

        def sleep(s):
            if not sent and self.log.exists() and len(self.seen()) == 3:
                sent.append(1)
                os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(s)

        result, code = self.grade_with_appendix(mode="slow", sleep=sleep)
        self.assertEqual(code, 1)
        self.assert_skipped("cancelled (SIGTERM)")

    def test_appendix_json_is_written_when_the_append_fails(self):
        self.write_input()
        self.write_live([])
        ledger = self.tmp / "ledger-is-a-dir"
        ledger.mkdir()
        result, code = self.grade_with_appendix(ledger=ledger)
        self.assertEqual(code, 2, result)
        self.assertIn("error", result)
        self.assertEqual(self.appendix()["findings"], [])

    def test_an_unwritable_appendix_json_exits_2(self):
        self.write_input()
        self.write_live([])
        (self.grade_dir / "appendix.json").mkdir()
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 2, result)
        self.assertIn("appendix.json: cannot write", result["error"])
        self.assertTrue(self.rows(), "the grading rows still append")

    def test_no_run_dir_writes_no_appendix(self):
        self.write_input()
        self.write_live([])
        result, code = self.run_grading(proto=self.frozen)
        self.assertEqual(code, 0, result)
        self.assertFalse((self.grade_dir / "appendix.json").exists())
        self.assertEqual(self.appendix_rows(), [])


class Matcher(unittest.TestCase):
    def setUp(self):
        self.records: list = []
        self.calls: list = []

    def record(self, purpose, input_obj, output, error):
        self.records.append((purpose, input_obj, output, error))

    def match(self, a, b, answer):
        def backend(input_obj, timeout_s):
            self.calls.append(input_obj)
            return answer

        return grade.match(
            a, b, backend, self.record, time.time() + 60, time.time, "cross"
        )

    def finding(self, file, issue="i"):
        return {"file": file, "line": 3, "issue": issue, "verdict": "high"}

    def test_only_same_file_candidates_reach_the_model(self):
        a = [self.finding("src/a.py"), self.finding("src/z.py")]
        b = [self.finding("src/q.py"), self.finding(" ./src/a.py ")]
        pairs, unmatched = self.match(a, b, '{"pairs": [[0, 0]]}')
        self.assertEqual(pairs, [(0, 1)])
        self.assertEqual(unmatched, [1])
        self.assertEqual(
            self.calls[0],
            {
                "a": [{"id": 0, "file": "src/a.py", "line": 3, "issue": "i"}],
                "b": [{"id": 0, "file": "src/a.py", "line": 3, "issue": "i"}],
            },
        )

    def test_a_finding_without_a_file_has_no_candidate(self):
        pairs, unmatched = self.match(
            [{"file": None, "issue": "i"}, {"issue": "i"}],
            [{"file": None, "issue": "i"}],
            "unused",
        )
        self.assertEqual((pairs, unmatched), ([], [0, 1]))
        self.assertEqual((self.calls, self.records), ([], []))

    def test_bad_answers_fail_the_match(self):
        a = [self.finding("x.py"), self.finding("y.py")]
        b = [self.finding("x.py"), self.finding("y.py")]
        for answer, why in (
            ("not json", "output is not JSON"),
            ('{"pairs": "no"}', "output has no pairs list"),
            ('{"pairs": [[0]]}', "a pair is not two ids"),
            ('{"pairs": [[true, 0]]}', "a pair is not two ids"),
            ('{"pairs": [[0, 5]]}', "a pair id is out of range"),
            ('{"pairs": [[0, 1]]}', "a pair is outside the same-file candidates"),
        ):
            with self.subTest(answer=answer):
                self.records.clear()
                with self.assertRaises(grade.AppendixSkip) as cm:
                    self.match(a, b, answer)
                self.assertEqual(cm.exception.reason, f"matcher failed: {why}")
                self.assertEqual(self.records[-1][2], answer)
                self.assertEqual(self.records[-1][3], f"matcher failed: {why}")


class Usage(unittest.TestCase):
    def test_envelope_usage_counts_cached_input_and_refuses_a_partial_block(self):
        def env(usage):
            return json.dumps({"type": "result", "result": "", "usage": usage})

        full = {"input_tokens": 10, "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 5, "output_tokens": 7}  # fmt: skip
        self.assertEqual(
            grade.envelope_usage(env(full)), {"input_tokens": 115, "output_tokens": 7}
        )
        self.assertEqual(
            grade.envelope_usage(env({"input_tokens": 4, "output_tokens": 1})),
            {"input_tokens": 4, "output_tokens": 1},
        )
        for bad in (
            None,
            "not json",
            json.dumps({"result": ""}),
            env({"input_tokens": 4}),
            env(dict(full, cache_read_input_tokens=-1)),
            env(dict(full, output_tokens=True)),
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(grade.envelope_usage(bad))

    def test_attempt_usage_never_reads_unknown_as_zero(self):
        u = {"input_tokens": 5, "output_tokens": 1}
        got = grade.attempt_usage([(True, u), (False, None), (True, u)], 1, [u])
        self.assertEqual(list(got.values()), [10, 2, 5, 1])
        got = grade.attempt_usage([(True, u), (True, None)], 2, [u])
        self.assertEqual(list(got.values()), [None, None, None, None])


class Ledger(GradeCase):
    def test_partial_append_is_rolled_back(self):
        path = self.ledger()
        path.parent.mkdir(parents=True)
        previous = b'{"existing": true}\n'
        path.write_bytes(previous)
        real_write = os.write

        with mock.patch.object(grade.os, "write") as write:

            def partial_write(fd, data):
                if write.call_count == 1:
                    return real_write(fd, data[:5])
                raise OSError("write failed")

            write.side_effect = partial_write
            with self.assertRaisesRegex(OSError, "write failed"):
                grade.append_rows(path, [{"new": True}])
            self.assertEqual(write.call_count, 2)
        self.assertEqual(path.read_bytes(), previous)


class DefaultMatcher(unittest.TestCase):
    def setUp(self):
        self.prompt = grade.MATCHER_PROMPT
        self.digest = hashlib.sha256(self.prompt.read_bytes()).hexdigest()
        self.runs: list = []

    def runner(self, stdout="", returncode=0, exc=None):
        def run(argv, **kw):
            self.runs.append((argv, kw))
            if exc is not None:
                raise exc
            return subprocess.CompletedProcess(argv, returncode, stdout, "")

        return run

    def test_a_prompt_digest_mismatch_fails_without_spawning(self):
        backend = grade.default_matcher_backend("m-1", "0" * 64, runner=self.runner())
        with self.assertRaisesRegex(grade.MatcherError, "^prompt digest mismatch$"):
            backend({"a": [], "b": []}, 5.0)
        self.assertEqual(self.runs, [])

    def test_the_command_is_headless_and_toolless(self):
        out = json.dumps({"type": "result", "is_error": False, "result": "ANSWER"})
        backend = grade.default_matcher_backend(
            "m-1", self.digest, runner=self.runner(out)
        )
        self.assertEqual(backend({"a": [], "b": []}, 5.0), "ANSWER")
        argv, kw = self.runs[0]
        self.assertEqual(
            argv,
            [
                "claude",
                "-p",
                "--model",
                "m-1",
                "--strict-mcp-config",
                "--tools",
                "",
                "--no-session-persistence",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(grade.MATCHER_SCHEMA, separators=(",", ":")),
                "--system-prompt",
                self.prompt.read_text(),
            ],
        )
        self.assertEqual(json.loads(kw["input"]), {"a": [], "b": []})
        self.assertEqual(kw["timeout"], 5.0)
        self.assertFalse(Path(kw["cwd"]).exists())

    def test_the_schema_checked_answer_wins_over_the_result_text(self):
        # Measured with claude -p: `result` can be a fenced object followed by
        # prose, which is not JSON; `structured_output` is the answer itself.
        out = json.dumps(
            {
                "type": "result",
                "is_error": False,
                "result": '```json\n{"pairs": [[0, 0]]}\n```\n\nA[0] and B[0] match.',
                "structured_output": {"pairs": [[0, 0]]},
            }
        )
        backend = grade.default_matcher_backend(
            "m-1", self.digest, runner=self.runner(out)
        )
        answer = backend({"a": [], "b": []}, 5.0)
        self.assertEqual(grade.parse_matcher_output(answer, 1, 1), [(0, 0)])

    def test_each_call_reports_its_usage_once(self):
        """Parsed usage after a spawn, even a failed one; zero when refused
        before any spawn; unknown on a timeout or an envelope without it."""
        seen: list = []
        out = json.dumps({"type": "result", "is_error": False, "result": "x",
                          "usage": {"input_tokens": 3, "output_tokens": 2}})  # fmt: skip
        for digest, runner in (
            (self.digest, self.runner(out)),
            (self.digest, self.runner(out, 1)),
            ("0" * 64, self.runner(out)),
            (self.digest, self.runner(exc=subprocess.TimeoutExpired(["c"], 1))),
            (self.digest, self.runner(json.dumps({"result": "x"}))),
        ):
            backend = grade.default_matcher_backend(
                "m-1", digest, runner=runner, on_usage=seen.append
            )
            try:
                backend({"a": [], "b": []}, 1.0)
            except (grade.MatcherError, grade.MatcherTimeout):
                pass
        known = {"input_tokens": 3, "output_tokens": 2}
        self.assertEqual(seen, [known, known, grade.ZERO_USAGE, None, None])

    def test_failures_and_timeouts(self):
        timeout = subprocess.TimeoutExpired(["claude"], 1)
        backend = grade.default_matcher_backend(
            "m-1", self.digest, runner=self.runner(exc=timeout)
        )
        with self.assertRaises(grade.MatcherTimeout):
            backend({"a": [], "b": []}, 1.0)
        for stdout, code, why in (
            ("", 1, "exit 1"),
            ("nope", 0, "output is not JSON"),
            (json.dumps({"is_error": True, "result": "x"}), 0, "reported an error"),
        ):
            backend = grade.default_matcher_backend(
                "m-1", self.digest, runner=self.runner(stdout, code)
            )
            with self.assertRaisesRegex(grade.MatcherError, why):
                backend({"a": [], "b": []}, 1.0)


class Input(GradeCase):
    def test_launch_dir_needs_a_readable_launch_record(self):
        data = self.write_input()
        path = Path(data["enrolled"][0]["launch_dir"]) / "launch.json"
        path.unlink()
        with self.assertRaisesRegex(trial.TrialError, "has no readable launch.json"):
            trial.load_grade_input(self.grade_dir, self.proto)
        for bad in ("[]", "not JSON"):
            with self.subTest(bad=bad):
                path.write_text(bad)
                with self.assertRaisesRegex(
                    trial.TrialError, "has no readable launch.json"
                ):
                    trial.load_grade_input(self.grade_dir, self.proto)

    def test_launch_dir_must_belong_to_the_enrolled_pair(self):
        data = self.write_input()
        path = Path(data["enrolled"][0]["launch_dir"]) / "launch.json"
        record = json.loads(path.read_text())
        record["pair_key"] = self.pair_key("agy")
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(trial.TrialError, "is not this entry's pair"):
            trial.load_grade_input(self.grade_dir, self.proto)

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
