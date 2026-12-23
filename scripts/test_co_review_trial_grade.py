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
import shutil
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
    if mode == "refused" and "REFUSEME" in packet:
        # Shaped like the real CLI's answer to a model it does not offer.
        print(json.dumps({"type": "result", "is_error": True,
                          "result": "no access to\\nthat model"}))
        sys.exit(1)
    if mode == "empty":
        print(json.dumps({"type": "result", "is_error": False, "result": "[]"}))
        sys.exit(0)
    labels = re.findall(r"^### (.+)$", packet, re.M)
    # A section may steer its own verdict: @file:<path>, @issue:<word>, @medium.
    parts = re.split(r"^### (.+)$", packet.partition("## Findings\\n")[2],
                     flags=re.M)
    texts = dict(zip(parts[1::2], parts[2::2]))
    if mode == "faithful":
        # Like a real grader: a section that reports nothing gets no verdict.
        # @drop is a finding the grader loses.
        labels = [lab for lab in labels if "@drop" not in texts[lab]
                  and texts[lab].strip() != "REVIEW_COMPLETE: PASS"]
    def pick(lab, key, default):
        m = re.search("@" + key + r":(\\S+)", texts.get(lab, ""))
        return m.group(1) if m else default
    verdicts = [
        {"file": pick(lab, "file", "src/a.py"), "line": 1,
         "issue": pick(lab, "issue", "issue from " + lab),
         "sources": [lab],
         "verdict": "medium" if "@medium" in texts.get(lab, "") else "high",
         "recommended_fix": "fix", "rationale": "because src/a.py:1",
         "evidence": "static"}
        for lab in labels
    ]
    verdicts.append(
        {"file": ".claude/settings.json", "line": 2, "issue": "config",
         "sources": [labels[0]], "verdict": "medium", "recommended_fix": "",
         "rationale": "unchecked", "evidence": "hypothesis"})
    body = "```json\\n" + json.dumps(verdicts) + "\\n```"
    envelope = {"type": "result", "is_error": False, "result": body}
    if mode == "usage":
        envelope["usage"] = {"input_tokens": 10, "cache_read_input_tokens": 100,
                             "cache_creation_input_tokens": 5, "output_tokens": 7}
    if mode.startswith("models:"):
        # Shaped like the real CLI's: one object per model that ran.
        envelope["modelUsage"] = {m: {"outputTokens": 7}
                                  for m in mode[len("models:"):].split(",") if m}
        if "GARBAGE" in packet:
            envelope["result"] = "not verdicts"
    prose = "I checked each finding\\u2026\\n\\n" + body
    if mode == "structured":
        envelope.update(result=prose, structured_output={"verdicts": verdicts})
    if mode in ("prose", "prose-exit") and "GARBAGE" in packet:
        envelope["result"] = prose
    if mode.startswith("bad-") and "GARBAGE" in packet:
        # An answer the validator rejects, then what becomes of the correction.
        again = "answer was rejected" in packet
        while mode == "bad-held" and not os.path.exists(pids + ".go"):
            time.sleep(0.01)
        if again and mode == "bad-slow":
            time.sleep(60)
        if again and mode == "bad-crash":
            sys.exit(3)
        if again and mode == "bad-refused":
            print(json.dumps({"type": "result", "is_error": True,
                              "result": "safeguards flagged this message"}))
            sys.exit(1)
        if not again or mode == "bad-twice":
            verdicts[int(again)]["rationale"] = "no citation here"
        envelope["result"] = json.dumps(verdicts)
    if mode.startswith("bad-"):
        envelope["usage"] = {"input_tokens": 10, "output_tokens": 7}
        envelope["modelUsage"] = {"model-b" if "rejected" in packet else "model-a": {}}
    print(json.dumps(envelope))
    sys.exit(1 if mode == "prose-exit" and "GARBAGE" in packet else 0)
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
        # The grader CLI's version probe; never the real `claude` here.
        self.version_calls = []
        probe = mock.patch.object(grade, "run_version", self.fake_version)
        probe.start()
        self.addCleanup(probe.stop)

    def fake_version(self, argv):
        self.version_calls.append(argv)
        return "2.1.346 (Claude Code)\n"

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
                "live": True,
                "diff": b_diff,
                "repo": b_repo,
            },
            {
                "reviewer": "agy",
                "label": "Reviewer C",
                "live": True,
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

    def test_which_sections_hold_findings(self):
        finding = "1. src/a.py:1 prints b"
        prose = "I read the change and it looks right."
        done, clean = "REVIEW_COMPLETE: FINDINGS", "REVIEW_COMPLETE: PASS"
        for name, text, expected in (
            ("blank", "", False),
            ("only whitespace", "\n  \n", False),
            ("PASS alone", f"{clean}\n", False),
            ("PASS alone, in markdown", f"\n**{clean}**\n", False),
            ("PASS after prose", f"{prose}\n\n{clean}\n", False),
            ("PASS after a URL with a port", f"See http://a.b:80/\n{clean}\n", False),
            ("FINDINGS with nothing above it", f"{done}\n", False),
            ("PASS after a line that cites a file", f"{finding}\n{clean}\n", False),
            ("PASS, then more text", f"{clean}\n{prose}\n", False),
            ("PASS, then a finding", f"{clean}\n{finding}\n", True),
            ("PASS, taken back", f"{clean}\n{finding}\n{done}\n", True),
            ("FINDINGS, then PASS", f"{done}\n{clean}\n", False),
            ("FINDINGS with a body", f"{finding}\n{done}\n", True),
            ("FINDINGS over prose", f"{prose}\n{done}\n", True),
            ("a finding, no verdict line", f"{finding}\n", True),
            ("prose, no verdict line", f"{prose}\n", True),
        ):
            with self.subTest(name):
                self.assertIs(grade.has_findings(text), expected)

    def test_a_clean_section_reaches_the_grader_as_written(self):
        clean = "REVIEW_COMPLETE: PASS\n"
        packets = grade.assemble_packets(
            self.live, self.sections(b_diff=clean, b_repo="")
        )
        head = (
            f"## Change under review\n\n```\n{LIVE_DIFF}```\n\n## Findings\n"
            "\n### Reviewer A\n\n- main\n"
        )
        tail = "\n### Reviewer C\n\n- live c\n"
        self.assertEqual(
            [p.text for p in packets],
            [
                f"{head}\n### Reviewer B\n\n{clean}{tail}",
                f"{head}\n### Reviewer B\n\n(none)\n{tail}",
            ],
        )
        for p in packets:
            self.assertEqual(p.with_findings, ["Reviewer A", "Reviewer C"])

    def test_a_failed_diff_child_leaves_no_sign_in_any_packet(self):
        # Reviewer C's diff child worked, codex's did not: the live packet has
        # no section for codex, so its repo output goes last in its own swap.
        live = {
            "diff": LIVE_DIFF,
            "sources": [
                {"label": "Reviewer A", "findings": "- main\n"},
                {"label": "Reviewer B", "findings": "- live c\n"},
            ],
        }
        codex, agy = self.sections()
        codex.update(label="Reviewer C", live=False, diff="")
        agy.update(label="Reviewer B", repo="- agy repo\n")
        packets = grade.assemble_packets(live, [codex, agy])
        self.assertEqual(
            [(p.kind, p.target, p.labels) for p in packets],
            [
                ("base", None, ["Reviewer A", "Reviewer B"]),
                ("swap", "codex", ["Reviewer A", "Reviewer B", "Reviewer C"]),
                ("swap", "agy", ["Reviewer A", "Reviewer B"]),
            ],
        )
        self.assertEqual(
            packets[0].text, grade.render_packet(live["diff"], live["sources"])
        )
        self.assertEqual(
            packets[1].contexts,
            {"Reviewer A": None, "Reviewer B": "diff", "Reviewer C": "repo"},
        )
        for p in packets:
            self.assertNotIn("(none)", p.text)
        # Both failed: one label, never in one packet, and no base packet.
        agy.update(label="Reviewer C", live=False, diff="")
        packets = grade.assemble_packets(live, [codex, agy])
        self.assertEqual(
            [(p.kind, p.target, p.labels[-1]) for p in packets],
            [("swap", "codex", "Reviewer C"), ("swap", "agy", "Reviewer C")],
        )
        # Its repo child failed too: nothing of the trial to grade.
        codex["repo"] = agy["repo"] = None
        self.assertEqual(grade.assemble_packets(live, [codex, agy]), [])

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
        self.assertEqual(result["live_text_differs"], [])
        self.assertEqual(result["omitted"], {"base": 1, "swap:codex": 1, "swap:agy": 1})
        self.assertEqual(len(result["order"]), 3)
        self.assertIsInstance(result["seed"], int)
        # Every grader ran in the export, which holds no omitted path.
        seen = self.seen()
        self.assertEqual(len(seen), 3)
        cwds = {s["cwd"] for s in seen}
        self.assertEqual(len(cwds), 1)
        export = cwds.pop()
        # The grader's getcwd() is resolved; macOS's temp dir is a symlink.
        self.assertTrue(Path(export).resolve().is_relative_to(self.exports.resolve()))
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
            self.assertEqual(
                r["evidence"], "static" if r["verdict"] == "high" else "hypothesis"
            )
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

    def test_rows_and_manifest_record_the_grader_cli_version(self):
        self.write_input()
        _, code = self.run_grading()
        self.assertEqual(code, 0)
        self.assertEqual(self.version_calls, [["claude", "--version"]])
        self.assertEqual({r["grader_cli_version"] for r in self.rows()}, {"2.1.346"})
        manifests = list((self.home / ".claude" / "co-review-trial" / "gradings")
                         .glob("*/manifest.json"))  # fmt: skip
        self.assertEqual(len(manifests), 1)
        manifest = json.loads(manifests[0].read_text())
        self.assertEqual(manifest["grader_cli_version"], "2.1.346")

    def test_a_grader_the_cli_refuses_is_invalid_and_never_retried(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "REFUSEME\n"))
        result, code = self.run_grading(mode="refused")
        self.assertEqual(code, 1, result)
        [bad] = [r for r in self.rows() if r["status"] == "invalid"]
        self.assertEqual(bad["target"], "codex")
        self.assertEqual(bad["reason"], "exit 1: no access to that model")
        # One call per run, all on the one model.
        self.assertEqual(len(self.seen()), 3)
        self.assertEqual(
            [c[0] for c in self.calls], [self.proto["models"]["grader"]] * 3
        )

    def test_the_grader_is_the_loaded_protocols(self):
        def configured(path):
            g = grade.Grading(
                None, trial.load_protocol(path), None, None, ROOT, self.ledger(),
                time.time, time.sleep, 0.02, 1, 0.5,
            )  # fmt: skip
            return g.config()[0]

        v2 = ROOT / "scripts" / "co-review-trial" / "repo-access-v2.json"
        self.assertEqual(configured(v2), "claude-opus-5-5")

        # The same protocol split, its grader in the operations file.
        core = json.loads(v2.read_text())
        del core["models"]["reviewers"]  # a split core may not name them
        ops = {
            "trial_version": core["trial_version"],
            "models": {k: core["models"].pop(k) for k in ("grader", "matcher")},
            "reservation_store": {"remote": core["reservation_store"].pop("remote")},
        }
        ops["models"]["grader"] = "ops-grader"
        core["model_requirements"] = [
            "same_model_and_effort_per_pair",
            "exact_models_recorded",
            "one_grader_per_pair",
            "isolation_verified_before_enrollment",
        ]
        core["amendment_rule"] = {
            "fields": {"models": "recorded", "reservation_store.remote": "recorded"}
        }
        path = self.tmp / "split.core.json"
        path.write_text(json.dumps(core))
        path.with_name("split.ops.json").write_text(json.dumps(ops))
        self.assertEqual(configured(path), "ops-grader")

    def test_an_unreadable_grader_version_is_recorded_as_null(self):
        self.write_input()
        with mock.patch.object(grade, "run_version", return_value=None):
            _, code = self.run_grading()
        self.assertEqual(code, 0)
        self.assertEqual({r["grader_cli_version"] for r in self.rows()}, {None})

    def test_a_differing_diff_out_is_graded_and_flagged(self):
        self.write_input(codex_live="1. something else\n")
        result, code = self.run_grading()
        self.assertEqual(code, 0)
        self.assertFalse(result["base_matches_live"])
        self.assertEqual({r["base_matches_live"] for r in self.rows()}, {False})
        self.assertEqual(result["live_text_differs"], ["Reviewer B"])

    def test_a_live_copy_that_slips_only_at_its_end_still_matches(self):
        """The endings of the four repo-access-v1 gradings #2111 names."""
        done = "REVIEW_COMPLETE: FINDINGS"
        body = "1. src/a.py:1 prints b"
        cases = {
            "newline added (c6f5fe21, aa087306)": (
                f"{body}\n\n{done}",
                f"{body}\n\n{done}\n",
            ),
            "sentinel dropped (9d563885)": (f"{body}\n\n{done}", f"{body}\n\n"),
            "sentinel dropped (b562613d)": (f"{body}\n{done}", f"{body}\n"),
        }
        for name, (diff_out, live) in cases.items():
            with self.subTest(name):
                self.assertNotEqual(diff_out, live)
                self.assertEqual(grade.comparable(diff_out), grade.comparable(live))

        diff_out, live = cases["sentinel dropped (9d563885)"]
        self.write_input(codex=(diff_out, "1. src/a.py:1 b\n"), codex_live=live)
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        self.assertTrue(result["base_matches_live"])
        # The slip stays on record, on every row and in the manifest.
        self.assertEqual(result["live_text_differs"], ["Reviewer B"])
        rows = self.rows()
        self.assertEqual({r["base_matches_live"] for r in rows}, {True})
        for r in rows:
            self.assertEqual(r["live_text_differs"], ["Reviewer B"])
        [path] = (self.home / ".claude" / "co-review-trial" / "gradings").glob(
            "*/manifest.json"
        )
        self.assertEqual(
            json.loads(path.read_text())["live_text_differs"], ["Reviewer B"]
        )
        # The graders still get diff.out as written, sentinel included.
        self.assertTrue(any(diff_out in s["packet"] for s in self.seen()))

    def test_a_change_beyond_the_ending_does_not_match(self):
        done = "REVIEW_COMPLETE: FINDINGS"
        whole = f"a.py:1 one\na.py:2 two\n{done}"
        for name, live in {
            "changed finding": f"a.py:1 one\na.py:2 2\n{done}",
            "missing last finding": f"a.py:1 one\n{done}",
            "missing last finding and sentinel": "a.py:1 one\n",
            "trailing space": f"a.py:1 one\na.py:2 two \n{done}",
            "leading newline": f"\n{whole}",
            "a second sentinel": f"{whole}\n{done}",
            "a last finding quoting the sentinel": f"{whole} is wrong",
        }.items():
            with self.subTest(name):
                self.assertNotEqual(grade.comparable(whole), grade.comparable(live))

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

    def test_a_failed_repo_child_cannot_supply_a_swap_packet(self):
        failed_output = "src/a.py:1 failed-arm-canary\nREVIEW_COMPLETE: PASS\n"
        self.write_input(agy=("- a.py looks fine\n", failed_output))
        done = self.tmp / "launch-agy" / "repo.done"
        done.write_text(
            json.dumps({"child": "repo", "disposition": "failed", "exit_code": 17})
        )
        result, code = self.run_grading()
        self.assertEqual(code, 0, result)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        self.assertEqual(runs[("swap", "agy")]["status"], "no-input")
        self.assertEqual(runs[("swap", "codex")]["status"], "graded")
        self.assertTrue(
            all("failed-arm-canary" not in s["packet"] for s in self.seen())
        )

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

    def test_each_row_carries_the_models_its_grader_reported(self):
        """The envelope's own models, sorted, on the invalid run too; never
        the model the protocol asked for."""
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        result, code = self.run_grading(mode="models:model-b,model-a")
        self.assertEqual(code, 1, result)
        rows = self.rows()
        self.assertEqual({r["status"] for r in rows}, {"graded", "invalid"})
        for r in rows:
            self.assertEqual(r["grader_models"], ["model-a", "model-b"])

    def test_the_live_reconciler_is_on_every_row_and_in_no_packet(self):
        data = self.write_input()
        for reconciler, want in (
            ({"planned": "plan-m", "actual": "live-m"}, "live-m"),
            ({"planned": "plan-m", "actual": None}, None),
            (None, None),  # grade.json from before the field
        ):
            with self.subTest(reconciler):
                if reconciler is None:
                    data.pop("reconciler")
                else:
                    data["reconciler"] = reconciler
                (self.grade_dir / "grade.json").write_text(json.dumps(data))
                self.ledger().unlink(missing_ok=True)
                result, code = self.run_grading()
                self.assertEqual(code, 0, result)
                self.assertEqual({r["reconciler_model"] for r in self.rows()}, {want})
        for s in self.seen():
            self.assertNotIn("live-m", s["packet"])
            self.assertNotIn("plan-m", s["packet"])

    def test_a_grader_that_reports_no_model_leaves_it_unknown(self):
        self.write_input()
        _, code = self.run_grading(mode="models:")
        self.assertEqual(code, 0)
        self.assertEqual({r["grader_models"] for r in self.rows()}, {None})

    def test_a_grader_that_exits_non_zero_is_invalid(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "CRASHME\n"))
        result, code = self.run_grading(mode="crash")
        self.assertEqual(code, 1)
        # A grader that failed gave no answer to correct.
        self.assertEqual(len(self.seen()), 3)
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

    def test_a_structured_answer_grades_whatever_the_result_text_says(self):
        self.write_input()
        result, code = self.run_grading(mode="structured", run_dir=self.grade_dir)
        self.assertEqual(code, 0, result)
        self.assertEqual({r["status"] for r in result["runs"]}, {"graded"})
        self.assertEqual(list(self.grade_dir.glob("grader-*")), [])

    def test_the_reply_of_a_run_that_did_not_grade_is_kept(self):
        """Prose before the array, with no structured output: the run is
        invalid, and its text is in the run dir, named by the row. A non-zero
        exit keeps it too."""
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        for mode, reason in (
            ("prose", "Expecting value: line 1 column 1 (char 0)"),
            ("prose-exit", "exit 1"),
        ):
            with self.subTest(mode=mode):
                if self.ledger().exists():
                    self.ledger().unlink()
                with mock.patch.object(grade, "REPLY_BYTES", 24):
                    result, code = self.run_grading(mode=mode, run_dir=self.grade_dir)
                self.assertEqual(code, 1, result)
                runs = {(r["packet"], r["target"]): r for r in result["runs"]}
                bad = runs[("swap", "codex")]
                self.assertEqual((bad["status"], bad["reason"]), ("invalid", reason))
                name = f"grader-{bad['dispatch_index']}.reply"
                self.assertEqual(bad["reply"], name)
                self.assertNotIn("reply", runs[("base", None)])
                for row in self.rows():
                    if "status" in row:
                        want = name if row["status"] == "invalid" else None
                        self.assertEqual(row["reply"], want)
                path = self.grade_dir / name
                text = path.read_text()
                # Byte 24 falls inside the ellipsis, which is dropped whole.
                self.assertEqual(text, "I checked each finding")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertNotIn("I checked each finding", self.ledger().read_text())

    # -- the one correction

    NO_CITATION = "verdict {} needs a file:line citation for static evidence"

    def test_a_rejected_answer_is_corrected_once_in_any_packet_kind(self):
        # codex's diff findings are in the base packet and in agy's swap.
        self.write_input(codex=("GARBAGE\n", "1. src/a.py:1 b\n"))
        result, code = self.run_grading(mode="bad-once", run_dir=self.grade_dir)
        self.assertEqual(code, 0, result)
        reason = self.NO_CITATION.format(0)
        runs = {(r["packet"], r["target"]): r for r in result["runs"]}
        rows = [r for r in self.rows() if "status" in r]
        self.assertEqual({r["status"] for r in rows}, {"graded"})
        for key, run in runs.items():
            corrected = key != ("swap", "codex")
            name = f"grader-{run['dispatch_index']}.rejected.json"
            want = (True, reason, name) if corrected else (False, None, None)
            fields = ("correction", "rejected_reason", "rejected_reply")
            with self.subTest(key):
                mine = [r for r in rows if (r["packet"], r["target"]) == key]
                self.assertEqual(len(mine), 4)
                for row in mine:
                    self.assertEqual(tuple(row[f] for f in fields), want)
                    self.assertIsNone(row["reply"])
                    self.assertEqual(
                        row["grader_models"],
                        ["model-a", "model-b"] if corrected else ["model-a"],
                    )
                self.assertEqual("correction" in run, corrected)
                if corrected:
                    path = self.grade_dir / name
                    kept = json.loads(path.read_text())
                    self.assertEqual(kept["reason"], reason)
                    self.assertIn("no citation here", kept["reply"])
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("no citation here", self.ledger().read_text())
        # Three graders and two corrections, at 10 in and 7 out each.
        self.assertEqual(
            {(r["grader_input_tokens"], r["grader_output_tokens"]) for r in rows},
            {(50, 35)},
        )
        # Same model, instructions and export; the same packet, its own
        # rejected answer and the validator's message, and no word of an arm.
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(len(set(self.calls)), 1)
        packets = [s["packet"] for s in self.seen()]
        again = [p for p in packets if "answer was rejected" in p]
        self.assertEqual(len(again), 2)
        for packet in again:
            [first] = [p for p in packets if p != packet and packet.startswith(p)]
            added = packet[len(first) :]
            self.assertIn(reason, added)
            self.assertIn("no citation here", added)
            self.assertIsNone(FORBIDDEN_RE.search(added), added)

    def test_a_correction_that_does_not_grade_leaves_the_run_invalid(self):
        for mode, reason, models in (
            ("bad-twice", self.NO_CITATION.format(1), ["model-a", "model-b"]),
            ("bad-crash", "exit 3", None),
            ("bad-refused", "exit 1: safeguards flagged this message", None),
        ):
            with self.subTest(mode):
                for path in (self.log, self.ledger()):
                    path.unlink(missing_ok=True)
                for d in self.tmp.glob("launch-*"):
                    shutil.rmtree(d)
                self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
                result, code = self.run_grading(mode=mode, run_dir=self.grade_dir)
                self.assertEqual(code, 1, result)
                # One correction, never two.
                self.assertEqual(len(self.seen()), 4)
                [bad] = [r for r in self.rows() if r.get("status") == "invalid"]
                self.assertEqual(bad["target"], "codex")
                self.assertEqual(bad["reason"], reason)
                self.assertIs(bad["correction"], True)
                self.assertEqual(bad["rejected_reason"], self.NO_CITATION.format(0))
                self.assertEqual(bad["grader_models"], models)
                kept = json.loads((self.grade_dir / bad["rejected_reply"]).read_text())
                self.assertIn("no citation here", kept["reply"])
                # The crashed call reported no usage: unknown, never the
                # first call's alone.
                self.assertEqual(
                    bad["grader_input_tokens"], 40 if mode == "bad-twice" else None
                )

    def test_every_grader_call_runs_with_model_switching_off(self):
        """The real command, its correction included, through a `claude` on
        PATH that logs how it was called and hands over to the fake."""
        calls, bin_dir = self.tmp / "calls", self.tmp / "bin"
        bin_dir.mkdir()
        fake = [sys.executable, str(self.fake), "bad-once"]
        fake += [str(self.log), str(self.pids)]
        cli = bin_dir / "claude"
        cli.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "names = 'CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK', 'INHERITED'\n"
            f"with open({str(calls)!r}, 'a') as fh:\n"
            "    env = [os.environ.get(n) for n in names]\n"
            "    fh.write(json.dumps([sys.argv, env]) + '\\n')\n"
            f"os.execv({sys.executable!r}, {fake!r})\n"
        )
        cli.chmod(0o700)
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        with mock.patch.dict(os.environ, {"PATH": path, "INHERITED": "yes"}):
            result, code = grade.run_grading(
                trial.load_grade_input(self.grade_dir, self.proto),
                self.proto,
                self.exporter(),
                ROOT,
                poll_s=0.02,
                kill_grace=0.5,
            )
        self.assertEqual(code, 0, result)
        packets = [s["packet"] for s in self.seen()]
        self.assertEqual(sum("answer was rejected" in p for p in packets), 1)
        logged = [json.loads(x) for x in calls.read_text().splitlines()]
        self.assertEqual(len(logged), 4)  # three graders, one correction
        for argv, env in logged:
            self.assertEqual(
                json.loads(argv[argv.index("--settings") + 1]),
                {"switchModelsOnFlag": False, "fallbackModel": []},
            )
            self.assertEqual(env, ["1", "yes"])

    def test_a_correction_the_deadline_stops_is_invalid_not_missing(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        late: list = []

        def sleep(seconds):
            if self.log.exists() and len(self.seen()) == 4:
                late.append(1)
            time.sleep(seconds)

        result, code = self.run_grading(
            mode="bad-slow",
            run_dir=self.grade_dir,
            sleep=sleep,
            clock=lambda: time.time() + (10.0**6 if late else 0.0),
        )
        self.assertEqual(code, 1, result)
        self.assertTrue(result["deadline_hit"])
        [bad] = [r for r in self.rows() if r.get("status") == "invalid"]
        first = self.NO_CITATION.format(0)
        self.assertEqual(
            bad["reason"], f"correction: grading deadline; first answer: {first}"
        )
        self.assertEqual((bad["correction"], bad["rejected_reason"]), (True, first))
        self.assertEqual(bad["grader_models"], ["model-a"])
        # What the killed call spent is unknown, so the attempt's total is too.
        self.assertIsNone(bad["grader_input_tokens"])
        for pid in (int(p) for p in self.pids.read_text().split()):
            self.assertFalse(pid_alive(pid), pid)

    def test_no_correction_starts_once_the_deadline_has_passed(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        late: list = []

        def sleep(seconds):
            # Let the held grader answer, then see it exit after the deadline.
            text = self.pids.read_text() if self.pids.exists() else ""
            if not late and text.count("\n") == 3:
                Path(f"{self.pids}.go").touch()
                pids = [int(p) for p in text.split()]
                give_up = time.time() + 30
                while any(map(pid_alive, pids)) and time.time() < give_up:
                    time.sleep(0.01)
                late.append(1)
            time.sleep(seconds)

        result, code = self.run_grading(
            mode="bad-held",
            sleep=sleep,
            clock=lambda: time.time() + (10.0**6 if late else 0.0),
        )
        self.assertEqual(code, 1, result)
        self.assertEqual(len(self.seen()), 3)
        [bad] = [r for r in self.rows() if r["status"] == "invalid"]
        self.assertEqual(bad["reason"], self.NO_CITATION.format(0))
        self.assertEqual((bad["correction"], bad["rejected_reason"]), (False, None))

    def test_a_correction_that_cannot_start_leaves_the_first_answer(self):
        self.write_input(codex=("1. src/a.py:1 prints b\n", "GARBAGE\n"))
        with mock.patch.object(
            grade, "correction_packet", side_effect=OSError("disk full")
        ):
            result, code = self.run_grading(mode="bad-once", run_dir=self.grade_dir)
        self.assertEqual(code, 1, result)
        self.assertTrue(any("disk full" in n for n in result["notes"]), result)
        [bad] = [r for r in self.rows() if r.get("status") == "invalid"]
        self.assertEqual(bad["reason"], self.NO_CITATION.format(0))
        self.assertIs(bad["correction"], False)
        self.assertIn("no citation here", (self.grade_dir / bad["reply"]).read_text())
        self.assertEqual(bad["grader_input_tokens"], 30)

    def test_only_an_answer_is_corrected(self):
        ok = {"type": "result", "is_error": False}
        for envelope, want in (
            (dict(ok, result="prose"), True),
            (dict(ok, result="", structured_output={"verdicts": 1}), True),
            (dict(ok, result=" \n"), False),
            (dict(ok, subtype="error_max_turns", errors=["gave up"]), False),
            (dict(ok, is_error=True, result="no access"), False),
            ([], False),
        ):
            with self.subTest(envelope):
                self.assertIs(grade.answered(json.dumps(envelope)), want)
        self.assertIs(grade.answered("this is not json"), False)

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
                "--settings",
                '{"switchModelsOnFlag":false,"fallbackModel":[]}',
                "--restricted",
                "--strict-mcp-config",
                "--tools",
                "Read,Glob,Grep",
                "--no-session-persistence",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(grade.GRADER_SCHEMA, separators=(",", ":")),
                "--append-system-prompt",
                "INSTR",
            ],
        )
        self.assertNotIn("--bare", spec.argv)
        self.assertEqual(spec.cwd, Path("/x/export"))
        self.assertEqual(
            spec.env, {**os.environ, "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK": "1"}
        )

    def test_instructions_come_from_the_reconciler_body(self):
        text = grade.grader_instructions(ROOT)
        body = (ROOT / "agents" / "co-review-reconciler.md").read_text()
        judge = body[body.index("## How to judge") :].strip()
        self.assertIn(judge, text)
        self.assertIn("## What you return", text)
        self.assertNotIn("## You never modify anything", text)
        self.assertIn(grade.WORKDIR_LINE, text)
        self.assertIn(grade.OUTPUT_LINE, text)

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
            "rationale": "because src/a.py:1",
            "evidence": "static",
        }
        good_json = json.dumps([good])
        for citation in ("Makefile:8", "./12:3", "`src/my file.py:1`"):
            cited = dict(good, rationale=f"Checked {citation}")
            self.assertEqual(
                grade.parse_grader_output(out(json.dumps([cited])), labels, verdicts),
                ([cited], None),
            )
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
            out(json.dumps([dict(good, rationale="Checked at `12:34`.")])),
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

    def test_the_structured_answer_wins_over_the_result_text(self):
        good = {
            "verdict": "high",
            "sources": ["Reviewer A"],
            "file": "src/a.py",
            "line": 1,
            "issue": "claim",
            "recommended_fix": "fix",
            "rationale": "because src/a.py:1",
            "evidence": "static",
        }
        uncited = dict(good, rationale="I read the code")
        prose = "Here are the verdicts:\n" + json.dumps([good])
        answer = {"verdicts": [good]}
        void = "verdict 1 needs a file:line citation for static evidence"
        cases: list = [
            ({"result": prose, "structured_output": answer}, ([good], None)),
            ({"structured_output": answer}, ([good], None)),
            ({"structured_output": {"verdicts": []}}, ([], None)),
            # One uncited verdict voids the run, the good one included.
            (
                {"result": "", "structured_output": {"verdicts": [good, uncited]}},
                (None, void),
            ),
            # A bad structured answer never falls back to the result text.
            (
                {"result": json.dumps([good]), "structured_output": {}},
                (None, "result is not a JSON array"),
            ),
            (
                {"result": json.dumps([good]), "structured_output": []},
                (None, "result is not a JSON array"),
            ),
            ({"result": prose}, (None, "Expecting value: line 1 column 1 (char 0)")),
            ({"result": ""}, (None, "Expecting value: line 1 column 1 (char 0)")),
            ({}, (None, "output has no result string")),
            (
                {"is_error": True, "structured_output": answer},
                (None, "the grader reported an error"),
            ),
        ]
        for envelope, want in cases:
            with self.subTest(envelope=envelope):
                got = grade.parse_grader_output(
                    json.dumps(envelope), ["Reviewer A"], ["high"]
                )
                self.assertEqual(got, want)

    def test_the_kept_reply_holds_whatever_was_judged(self):
        answer: dict = {"verdicts": []}
        for stdout, want in (
            (None, ""),
            ("not json", ""),
            ("[]", ""),
            ("{}", ""),
            (json.dumps({"result": "prose"}), "prose"),
            (json.dumps({"structured_output": answer}), json.dumps(answer)),
            # The same JSON twice is kept once; prose beside it is kept too.
            (
                json.dumps({"result": '{"verdicts":[]}', "structured_output": answer}),
                '{"verdicts":[]}',
            ),
            (
                json.dumps({"result": "prose", "structured_output": answer}),
                "prose\n" + json.dumps(answer),
            ),
            # The CLI gave up: no result, only why.
            (
                json.dumps(
                    {
                        "type": "result",
                        "is_error": True,
                        "subtype": "error_max_turns",
                        "errors": ["Reached maximum number of turns (1)"],
                    }
                ),
                '{"subtype": "error_max_turns", '
                '"errors": ["Reached maximum number of turns (1)"]}',
            ),
        ):
            with self.subTest(stdout=stdout):
                self.assertEqual(grade.grader_reply(stdout), want)

    def test_the_grader_error_is_only_what_the_cli_reported(self):
        why = {"errors": ["Reached maximum number of turns (1)"]}
        for envelope, want in (
            ({"is_error": True, **why}, json.dumps(why["errors"])),
            ({"is_error": True, "result": " ", **why}, json.dumps(why["errors"])),
            ({"is_error": True}, ""),
            # The grader's own words stay out of the reason.
            ({"is_error": False, "result": "prose"}, ""),
        ):
            with self.subTest(envelope=envelope):
                self.assertEqual(grade.grader_error(json.dumps(envelope)), want)

    def test_live_and_trial_evidence_contracts(self):
        finding = {
            "file": "src/a.py",
            "line": 1,
            "issue": "boundary is inclusive",
            "sources": ["Reviewer A"],
            "recommended_fix": "use <",
            "rationale": "src/a.py:1 uses <=",
        }
        cases: list[tuple[str, object, bool]] = [
            ("high", "static", True),
            ("high", "reproduced", True),
            ("medium", "reproduced", True),
            ("high", "static", False),
            ("high", "reproduced", False),
            ("high", "hypothesis", False),
            ("high", None, False),
            ("high", [], False),
            ("medium", "hypothesis", True),
            ("medium", "contradicted", False),
            ("wrong", "contradicted", True),
            ("not-applicable", "static", True),
            ("out-of-scope", "static", True),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reconciler.json"
            for verdict, evidence, valid in cases:
                with self.subTest(verdict=verdict, evidence=evidence):
                    obj: dict[str, object] = dict(finding, verdict=verdict)
                    if evidence is not None:
                        obj["evidence"] = evidence
                    if evidence == "reproduced" and valid:
                        obj["rationale"] = (
                            'argv: ["git","show","HEAD:src/a.py"]\nexit: 0\noutput: <='
                        )
                    if evidence == "static" and not valid:
                        obj["rationale"] = "Checked at 12:34"
                    result = json.dumps([obj])
                    path.write_text(result)
                    live = subprocess.run(
                        [
                            sys.executable,
                            str(ROOT / "scripts" / "co_review_verdicts.py"),
                            str(path),
                            "--label",
                            "Reviewer A",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    parsed, error = grade.parse_grader_output(
                        json.dumps({"result": result}),
                        ["Reviewer A"],
                        ["high", "medium", "wrong", "not-applicable", "out-of-scope"],
                    )
                    self.assertEqual(live.returncode == 0, valid, live.stderr)
                    if evidence == "reproduced":
                        self.assertIsNone(parsed)
                        self.assertEqual(
                            error, "verdict 0 has disallowed evidence: reproduced"
                        )
                    else:
                        self.assertEqual(parsed, [obj] if valid else None, error)
                    if not valid and evidence != "reproduced":
                        self.assertIn(error, live.stderr)

    def test_static_evidence_requires_path_syntax(self):
        finding = {
            "file": "src/a.py",
            "line": 1,
            "issue": "boundary is inclusive",
            "sources": ["Reviewer A"],
            "verdict": "high",
            "evidence": "static",
            "recommended_fix": "use <",
        }
        cases = (
            ("src/Makefile:12", True),
            ("./Makefile:12", True),
            ("rules.md:12", True),
            ("`docs/Review Rules.md:12`", True),
            ("`./Build Rules:12`", True),
            ("UTC:12", False),
            ("`UTC:12`", False),
            ("localhost:8080", False),
            ("`localhost:8080`", False),
            ("127.0.0.1:8080", False),
            ("https://example.invalid:443", False),
            ("`https://example.invalid:443`", False),
            ("https://example.invalid/src/a.py:12", False),
            ("`see https://example.invalid/src/a.py:12`", False),
        )
        for citation, valid in cases:
            with self.subTest(citation=citation):
                obj = dict(finding, rationale=f"See {citation} for the boundary.")
                parsed, error = grade.parse_grader_output(
                    json.dumps({"result": json.dumps([obj])}),
                    ["Reviewer A"],
                    ["high"],
                )
                self.assertEqual(parsed, [obj] if valid else None, error)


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

    def assert_empty_row(self):
        """An appendix that ran and kept nothing is one all-null row."""
        rows = self.appendix_rows()
        self.assertEqual(len(rows), 1)
        for key in ("skipped", "raised_by", "file", "line", "issue"):
            self.assertIsNone(rows[0][key])
        self.assertIsNone(rows[0]["recommended_fix"])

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
                "ungraded": [],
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
        gradings = self.home / ".claude" / "co-review-trial" / "gradings"
        record = gradings / result["grading_id"] / "manifest.json"
        self.assertEqual(json.loads(record.read_text())["matcher_model"], "m-match")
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

    def test_a_swap_that_did_not_grade_is_named_beside_the_findings(self):
        self.write_live([])
        for name, mode, agy, codex_status, want in (
            ("one", "bad-twice", "@issue:leak @file:src/c.py\n", "invalid", ["agy"]),
            ("none", "bad-twice", None, "invalid", []),
            ("no output", "ok", "@issue:leak @file:src/c.py\n", "no-input", ["agy"]),
        ):
            with self.subTest(name):
                self.ledger().unlink(missing_ok=True)
                for d in self.tmp.glob("launch-*"):
                    shutil.rmtree(d)
                codex = "GARBAGE\n" if codex_status == "invalid" else None
                self.write_input(
                    codex=("1. src/a.py:1 prints b\n", codex),
                    agy=("- a.py looks fine\n", agy),
                )
                self.grade_with_appendix(mode=mode)
                got = self.appendix()
                raised = [f["raised_by"] for f in got["findings"]]
                self.assertEqual(raised, [want] if want else [])
                missing = {"codex": codex_status}
                if agy is None:
                    missing["agy"] = "no-input"
                self.assertEqual(
                    {u["reviewer"]: u["status"] for u in got["ungraded"]}, missing
                )
                self.assertTrue(all(u["reason"] for u in got["ungraded"]))
                for row in self.appendix_rows():
                    self.assertEqual(row["ungraded"], list(missing))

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
        self.assert_empty_row()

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
        self.assert_empty_row()

    def test_a_digit_string_line_reaches_the_matcher_as_a_number(self):
        view = grade._finding_view
        for line, want in (
            (" 42 ", 42),
            ("7", 7),
            (3, 3),
            (True, None),
            ("4a", None),
            ("", None),
            ("-1", None),
            ("\u00b2", None),
            (None, None),
        ):
            with self.subTest(line=line):
                self.assertEqual(view({"file": "f", "line": line}, 0)["line"], want)

    # -- the default matcher's prompt

    def real_digest(self):
        return hashlib.sha256(grade.MATCHER_PROMPT.read_bytes()).hexdigest()

    def no_call_input(self):
        # Neither swap high has anything in its file: no comparison calls.
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@issue:x @file:src/x.py\n"),
            agy=("- a.py looks fine\n", "@issue:y @file:src/y.py\n"),
        )
        self.write_live([live_item(issue="x")])

    def test_the_prompt_digest_is_checked_when_no_call_is_made(self):
        self.no_call_input()
        result, code = self.grade_with_appendix(matcher_backend=None)
        self.assertEqual(code, 0, result)
        self.assert_skipped("matcher failed: prompt digest mismatch")
        self.assertEqual(self.matcher_log(), [])

    def test_an_unreadable_prompt_skips_when_no_call_is_made(self):
        self.no_call_input()
        self.frozen["models"]["matcher_prompt_sha256"] = self.real_digest()
        with mock.patch.object(grade, "MATCHER_PROMPT", self.tmp / "gone.md"):
            result, code = self.grade_with_appendix(matcher_backend=None)
        self.assertEqual(code, 0, result)
        self.assertTrue(
            self.appendix()["skipped"].startswith("matcher failed: prompt unreadable:")
        )

    def test_the_default_matcher_with_its_digest_and_no_call_delivers(self):
        self.no_call_input()
        self.frozen["models"]["matcher_prompt_sha256"] = self.real_digest()
        result, code = self.grade_with_appendix(matcher_backend=None)
        self.assertEqual(code, 0, result)
        self.assertEqual(len(self.appendix()["findings"]), 2)
        self.assertEqual(len(self.appendix_rows()), 2)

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

    def test_the_deadline_passing_after_the_last_comparison_skips(self):
        # Both comparisons finish in time; the clock passes the deadline
        # once the second is recorded, with no call left to notice it.
        self.write_input()
        self.write_live([])

        def clock():
            late = len(self.matcher_log()) >= 2
            return time.time() + (10.0**6 if late else 0.0)

        result, code = self.grade_with_appendix(clock=clock)
        self.assertEqual(code, 0, result)
        self.assert_skipped("grading deadline", calls=2)
        self.assertEqual([e.get("error") for e in self.matcher_log()], [None, None])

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
        good = [live_item(), live_item(line=None), live_item(file=None, line=None)]
        self.write_live(good)
        self.assertEqual(grade.read_live_findings(self.grade_dir), good)
        for bad in (
            {"a": 1},
            [1],
            [dict(live_item(), line=True)],
            [dict(live_item(), line="1")],
            [dict(live_item(), file=3)],
            [{"line": 1, "issue": "i", "severity": "high"}],
            [{"file": "x", "line": 1, "issue": "i"}],
            [live_item(), dict(live_item(), issue=3)],
        ):
            with self.subTest(bad=bad):
                self.write_live(bad)
                with self.assertRaises(grade.AppendixSkip) as cm:
                    grade.read_live_findings(self.grade_dir)
                self.assertEqual(cm.exception.reason, "live report invalid")

    def test_an_unfrozen_matcher_skips(self):
        for missing in ("matcher", "matcher_prompt_sha256"):
            with self.subTest(missing=missing):
                proto = json.loads(json.dumps(self.frozen))
                proto["models"][missing] = None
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

    def test_sigterm_during_a_matcher_call_kills_it_and_skips(self):
        """The real backend, its `claude` swapped for a sleeping stand-in:
        a SIGTERM mid-call kills it promptly, not at the grading deadline."""
        self.write_input()
        self.write_live([])
        self.frozen["models"]["matcher_prompt_sha256"] = self.real_digest()
        real = grade.default_matcher_backend
        sent: list = []

        def sleep(s):
            if not sent:
                sent.append(1)
                os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(s)

        def factory(*a, **kw):
            return real(
                *a,
                command=lambda _m, _p: [
                    sys.executable,
                    "-c",
                    "import time; time.sleep(60)",
                ],
                sleep=sleep,
                poll_s=0.01,
                **kw,
            )

        start = time.monotonic()
        with mock.patch.object(grade, "default_matcher_backend", factory):
            result, code = self.grade_with_appendix(matcher_backend=None)
        self.assertLess(time.monotonic() - start, 10.0)
        self.assertEqual(sent, [1])
        self.assertEqual(code, 0, result)
        self.assert_skipped("cancelled (SIGTERM)")
        log = self.matcher_log()
        self.assertEqual([e["error"] for e in log], ["cancelled (SIGTERM)"])
        self.assertIsNone(log[0]["output"])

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

    def test_an_unwritten_appendix_rows_no_findings(self):
        """Appendix rows record what appendix.json delivered: when it was not
        written, one row says so in place of the matched findings."""
        self.write_input(
            codex=("1. src/a.py:1 prints b\n", "@issue:nullderef\n"),
            agy=("- a.py looks fine\n", "@issue:leak @file:src/c.py\n"),
        )
        self.write_live([live_item(issue="nullderef")])
        (self.grade_dir / "appendix.json").mkdir()
        result, code = self.grade_with_appendix()
        self.assertEqual(code, 2, result)
        rows = self.appendix_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["skipped"], "appendix.json not written")
        for key in ("raised_by", "file", "line", "issue", "recommended_fix"):
            self.assertIsNone(rows[0][key])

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


class FakeProc:
    """A matcher process that exits after `polls` polls, or never (None)."""

    def __init__(self, returncode=0, polls=0):
        self.code, self.polls, self.returncode = returncode, polls, None

    def poll(self):
        if self.returncode is None and self.polls is not None:
            if self.polls <= 0:
                self.returncode = self.code
            self.polls -= 1
        return self.returncode


class DefaultMatcher(unittest.TestCase):
    def setUp(self):
        self.prompt = grade.MATCHER_PROMPT
        self.digest = hashlib.sha256(self.prompt.read_bytes()).hexdigest()
        self.runs: list = []
        self.inputs: list = []
        self.kills: list = []
        self.now = [100.0]

    def spawner(self, stdout="", returncode=0, polls=0, exc=None):
        def spawn(argv, **kw):
            self.runs.append((argv, kw))
            self.inputs.append(kw["stdin"].read().decode())
            if exc is not None:
                raise exc
            kw["stdout"].write(stdout.encode())
            kw["stdout"].flush()
            return FakeProc(returncode, polls)

        return spawn

    def kill(self, proc):
        self.kills.append(proc)
        if proc.returncode is None:  # a reaped leader keeps its code
            proc.returncode = -9

    def advance(self, s):
        self.now[0] += s

    def backend(self, digest, spawn, **kw):
        kw.setdefault("clock", lambda: self.now[0])
        return grade.default_matcher_backend(
            "m-1",
            digest,
            spawn=spawn,
            sleep=self.advance,
            poll_s=0.25,
            kill=self.kill,
            **kw,
        )

    def test_a_prompt_digest_mismatch_fails_without_spawning(self):
        backend = self.backend("0" * 64, self.spawner())
        with self.assertRaisesRegex(grade.MatcherError, "^prompt digest mismatch$"):
            backend({"a": [], "b": []}, 5.0)
        self.assertEqual(self.runs, [])

    def test_the_command_is_headless_and_toolless(self):
        out = json.dumps({"type": "result", "is_error": False, "result": "ANSWER"})
        backend = self.backend(self.digest, self.spawner(out, polls=3))
        self.assertEqual(backend({"a": [], "b": []}, 5.0), "ANSWER")
        argv, kw = self.runs[0]
        self.assertEqual(
            argv,
            [
                "claude",
                "-p",
                "--model",
                "m-1",
                "--settings",
                '{"switchModelsOnFlag":false,"fallbackModel":[]}',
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
        self.assertEqual(json.loads(self.inputs[0]), {"a": [], "b": []})
        self.assertEqual(
            kw["env"],
            {**os.environ, "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK": "1"},
        )
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(self.now[0], 100.75)  # polled to exit, within 5s
        self.assertEqual(len(self.kills), 1)  # the group is swept anyway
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
        backend = self.backend(self.digest, self.spawner(out))
        answer = backend({"a": [], "b": []}, 5.0)
        self.assertEqual(grade.parse_matcher_output(answer, 1, 1), [(0, 0)])

    def test_the_schema_checked_answer_needs_no_result_string(self):
        for result in ({}, {"result": None}, {"result": 3}):
            with self.subTest(result=result):
                out = json.dumps(
                    dict(result, is_error=False, structured_output={"pairs": []})
                )
                backend = self.backend(self.digest, self.spawner(out))
                self.assertEqual(backend({"a": [], "b": []}, 5.0), '{"pairs": []}')
        # An error envelope is refused even with an answer in it.
        out = json.dumps({"is_error": True, "structured_output": {"pairs": []}})
        backend = self.backend(self.digest, self.spawner(out))
        with self.assertRaisesRegex(grade.MatcherError, "reported an error"):
            backend({"a": [], "b": []}, 5.0)

    def test_each_call_reports_its_usage_once(self):
        """Parsed usage after a spawn, even a failed one; zero when refused
        before any spawn; unknown on a timeout or an envelope without it."""
        seen: list = []
        out = json.dumps({"type": "result", "is_error": False, "result": "x",
                          "usage": {"input_tokens": 3, "output_tokens": 2}})  # fmt: skip
        for digest, spawn in (
            (self.digest, self.spawner(out)),
            (self.digest, self.spawner(out, 1)),
            ("0" * 64, self.spawner(out)),
            (self.digest, self.spawner(out, polls=None)),
            (self.digest, self.spawner(json.dumps({"result": "x"}))),
            (self.digest, self.spawner(exc=FileNotFoundError("claude"))),
        ):
            backend = self.backend(digest, spawn, on_usage=seen.append)
            try:
                backend({"a": [], "b": []}, 1.0)
            except (grade.MatcherError, grade.MatcherTimeout):
                pass
        known = {"input_tokens": 3, "output_tokens": 2}
        zero = grade.ZERO_USAGE
        self.assertEqual(seen, [known, known, zero, None, None, zero])

    def test_failures_and_timeouts(self):
        backend = self.backend(self.digest, self.spawner(polls=None))
        with self.assertRaises(grade.MatcherTimeout):
            backend({"a": [], "b": []}, 1.0)
        self.assertEqual(len(self.kills), 1)
        self.assertEqual(self.now[0], 101.0)
        for stdout, code, why in (
            ("", 1, "exit 1"),
            ("nope", 0, "output is not JSON"),
            ("[1]", 0, "output has no result string"),
            (json.dumps({"is_error": False}), 0, "output has no result string"),
            (json.dumps({"is_error": True, "result": "x"}), 0, "reported an error"),
        ):
            backend = self.backend(self.digest, self.spawner(stdout, code))
            with self.assertRaisesRegex(grade.MatcherError, why):
                backend({"a": [], "b": []}, 1.0)
        backend = self.backend(self.digest, self.spawner(exc=OSError("no claude")))
        with self.assertRaisesRegex(grade.MatcherError, "^spawn: no claude$"):
            backend({"a": [], "b": []}, 1.0)

    def test_a_cancel_mid_call_kills_it_at_once(self):
        seen: list = []
        polls = [0]

        def cancelled():
            polls[0] += 1
            return "cancelled (SIGTERM)" if polls[0] >= 3 else None

        backend = self.backend(
            self.digest,
            self.spawner(polls=None),
            cancelled=cancelled,
            on_usage=seen.append,
        )
        with self.assertRaises(grade.MatcherCancelled) as cm:
            backend({"a": [], "b": []}, 60.0)
        self.assertEqual(cm.exception.reason, "cancelled (SIGTERM)")
        self.assertEqual(len(self.kills), 1)
        self.assertEqual(self.now[0], 100.5)  # two polls, not the 60s timeout
        self.assertEqual(seen, [None])
        self.assertFalse(Path(self.runs[0][1]["cwd"]).exists())

    def test_a_cancel_kills_the_group_even_once_the_leader_has_exited(self):
        """The leader exits between the loop's poll and the cancel's kill: a
        child it left behind still holds the group, so it is killed anyway."""
        backend = self.backend(
            self.digest,
            self.spawner(polls=1),  # running at the first poll, exited after
            cancelled=lambda: "cancelled (SIGTERM)",
        )
        with self.assertRaises(grade.MatcherCancelled):
            backend({"a": [], "b": []}, 60.0)
        self.assertEqual(len(self.kills), 1)

    def test_a_cancel_pending_as_the_leader_exits_still_sweeps_the_group(self):
        """The leader has exited by the first poll, so the loop never checks
        for a cancel; the check after it still kills the group."""
        backend = self.backend(
            self.digest,
            self.spawner(json.dumps({"result": "x"}), polls=0),
            cancelled=lambda: "cancelled (SIGHUP)",
        )
        with self.assertRaises(grade.MatcherCancelled) as cm:
            backend({"a": [], "b": []}, 60.0)
        self.assertEqual(cm.exception.reason, "cancelled (SIGHUP)")
        self.assertEqual(len(self.kills), 1)

    def test_a_setup_failure_before_any_spawn_reports_zero_usage(self):
        real_open = Path.open

        def open_fails_for_the_call_files(path, *a, **kw):
            if path.name in ("input.json", "out", "err"):
                raise OSError("no tmp")
            return real_open(path, *a, **kw)

        failures = (
            mock.patch.object(grade.tempfile, "mkdtemp", side_effect=OSError("no tmp")),
            mock.patch.object(Path, "write_text", side_effect=OSError("no tmp")),
            mock.patch.object(Path, "open", open_fails_for_the_call_files),
        )
        for failure in failures:
            seen: list = []
            backend = self.backend(self.digest, self.spawner(), on_usage=seen.append)
            with failure, self.assertRaisesRegex(grade.MatcherError, "^setup: no tmp$"):
                backend({"a": [], "b": []}, 1.0)
            self.assertEqual(seen, [grade.ZERO_USAGE])
        self.assertEqual(self.runs, [])

    def test_a_cancelled_call_skips_the_match_with_the_cancel_reason(self):
        records: list = []

        def backend(_input, _timeout):
            raise grade.MatcherCancelled("cancelled (SIGINT)")

        a = [{"file": "x.py", "line": 1, "issue": "i"}]
        with self.assertRaises(grade.AppendixSkip) as cm:
            grade.match(
                a,
                a,
                backend,
                lambda *r: records.append(r),
                time.time() + 60,
                time.time,
                "cross",
            )
        self.assertEqual(cm.exception.reason, "cancelled (SIGINT)")
        self.assertEqual(records[0][2:], (None, "cancelled (SIGINT)"))

    def test_a_real_matcher_group_is_killed_quickly(self):
        """A stand-in that forks a grandchild and sleeps: a cancel kills the
        whole group, not just the leader, within the kill grace."""
        with tempfile.TemporaryDirectory() as tmp:
            pids = Path(tmp) / "pids"
            script = (
                "import subprocess, sys, time\n"
                "kid = subprocess.Popen([sys.executable, '-c',"
                " 'import time; time.sleep(60)'])\n"
                # Written aside, then renamed: `pids` never exists empty.
                "import os\n"
                f"open({str(pids) + '.tmp'!r}, 'w').write(str(kid.pid))\n"
                f"os.replace({str(pids) + '.tmp'!r}, {str(pids)!r})\n"
                "time.sleep(60)\n"
            )
            backend = grade.default_matcher_backend(
                "m-1",
                self.digest,
                command=lambda _m, _p: [sys.executable, "-c", script],
                cancelled=lambda: "cancelled (SIGTERM)" if pids.exists() else None,
                poll_s=0.01,
            )
            start = time.monotonic()
            with self.assertRaises(grade.MatcherCancelled):
                backend({"a": [], "b": []}, 30.0)
            self.assertLess(time.monotonic() - start, 5.0)
            kid = int(pids.read_text())
            deadline = time.monotonic() + 2.0
            while pid_alive(kid) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(pid_alive(kid))

    def test_a_clean_exit_still_sweeps_what_the_call_left_behind(self):
        """A stand-in that answers and exits, leaving a grandchild asleep in
        its group: the answer is kept and the grandchild is killed."""
        with tempfile.TemporaryDirectory() as tmp:
            pids = Path(tmp) / "pids"
            out = json.dumps({"type": "result", "is_error": False, "result": "OK"})
            script = (
                "import subprocess, sys\n"
                "kid = subprocess.Popen([sys.executable, '-c',"
                " 'import time; time.sleep(60)'])\n"
                f"open({str(pids)!r}, 'w').write(str(kid.pid))\n"
                f"sys.stdout.write({out!r})\n"
            )
            backend = grade.default_matcher_backend(
                "m-1",
                self.digest,
                command=lambda _m, _p: [sys.executable, "-c", script],
                poll_s=0.01,
            )
            self.assertEqual(backend({"a": [], "b": []}, 30.0), "OK")
            kid = int(pids.read_text())
            deadline = time.monotonic() + 2.0
            while pid_alive(kid) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(pid_alive(kid))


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
            (lambda d: d["live"].update(sources={}), "must be a list"),
            (lambda d: d["live"].update(sources=[]), "not a live label"),
            (lambda d: d["enrolled"][0].update(live=False), "not a new neutral"),
            (
                lambda d: d["enrolled"][0].update(live=False, label="codex"),
                "not a new neutral",
            ),
            (lambda d: d["enrolled"][0].update(live=1), "live must be a boolean"),
            (lambda d: d.update(reconciler=None), "reconciler must be"),
            (lambda d: d.update(reconciler={"actual": ""}), "reconciler must be"),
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
