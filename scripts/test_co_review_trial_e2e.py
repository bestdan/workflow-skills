#!/usr/bin/env python3
"""One review of the repo-access trial from its children's output to the report.

Every other trial test takes one file at a time. These run a pair through the
real launcher (fake reviewers), `wait-diff` with the real classifier, `submit`,
the real grading (a fake grader that grades what its packet says), the sync's
redaction, and records.py, so a failed or unusable child is followed to the
counts it leaves (#2177). The report cases then copy such reviews out to a whole
cohort and read co-review-stats.py's own output.

No network, no real CLI and no real state: HOME is a temp dir.
"""

import contextlib
import dataclasses
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


trial = _load("co_review_trial", SCRIPTS / "co-review-trial.py")
stats = _load("co_review_stats_for_e2e", SCRIPTS / "co-review-stats.py")
sync = _load("co_review_ledger_sync", SCRIPTS / "co-review-ledger-sync.py")
driver, launcher, grade = trial.driver, trial.launcher, trial.grade
store, accounting = trial.store, trial.accounting
records = stats.trial_records
descriptive = _load(
    "co_review_trial_descriptive", SCRIPTS / "co-review-trial" / "descriptive.py"
)

PROTO = SCRIPTS / "co-review-trial" / "repo-access-v2.json"
VERSION = json.loads(PROTO.read_text())["trial_version"]
CAPTURE = "f" * 16 + "-20261207T000000Z-abcdef"
RUN = "run-0"
HOST = "h1"
MODEL = {"model_id": "m-1", "model_family": "m", "effort": "high"}
ARMS = ("diff", "repo")
MAIN = "REVIEW_COMPLETE: PASS\n"  # the live review's own source

# What a reviewer child does -> its stdout. `timeout`, `exit` and `setup` are
# handled in `builder`.
OUTPUT = {
    "findings": "x.py:1 high\nREVIEW_COMPLETE: FINDINGS\n",
    "wrong finding": "x.py:1 wrong\nREVIEW_COMPLETE: FINDINGS\n",
    "ungradable finding": "x.py:1 the grader skips this\nREVIEW_COMPLETE: FINDINGS\n",
    "no verdict line": "x.py:1 high\n",
    "pass": "REVIEW_COMPLETE: PASS\n",
    "pass citing a file": "Checked x.py:1 and found no defects.\n"
    "REVIEW_COMPLETE: PASS\n",
    "pass, then a closing remark": "REVIEW_COMPLETE: PASS\nNo issues found.\n",
    "sign-in message": "Please sign in as someone@example.com\n",
    "crash trace": "Traceback (most recent call last)\n  File x\n",
    "unfinished prose": "I am still reading the change and\n",
    "empty": "",
    "timeout": "",
    "exit": "x.py:1 high\nREVIEW_COMPLETE: FINDINGS\n",
    "setup": "",
}

# The one table both arms are held to: outcome, reason, grades.
HIGH = ["high"]
EXPECTED: Dict[str, Tuple[str, Optional[str], List[str]]] = {
    "findings": ("ok", None, HIGH),
    "wrong finding": ("ok", None, ["wrong"]),
    "no verdict line": ("ok", None, HIGH),
    "pass": ("ok", None, []),
    "pass citing a file": ("ok", None, []),
    "pass, then a closing remark": ("ok", None, []),
    "sign-in message": ("failed", "output rejected: auth", []),
    "crash trace": ("failed", "output rejected: crashed", []),
    "unfinished prose": (
        "failed",
        "output rejected: no REVIEW_COMPLETE line and no findings",
        [],
    ),
    "empty": ("failed", "output rejected: empty output", []),
    "timeout": ("timed_out", "deadline passed", []),
    "exit": ("failed", "exit 2", []),
    "setup": ("failed", "setup: no model", []),
}

# Grades every `x.py:<n> <verdict>` line under its label, and nothing else.
GRADER = r"""
import json, re, sys
text = sys.stdin.read().split("## Findings\n", 1)[1]
out = []
for label, body in re.findall(r"### (Reviewer \w+)\n(.*?)(?=\n### |\Z)", text, re.S):
    for n, verdict in re.findall(r"^x.py:(\d+) (high|wrong)$", body, re.M):
        out.append({"file": "x.py", "line": int(n), "issue": "bug " + n,
                    "sources": [label], "verdict": verdict, "evidence": "static",
                    "recommended_fix": "fix it", "rationale": "x.py:" + n + " says so"})
print(json.dumps({"structured_output": {"verdicts": out},
                  "modelUsage": {sys.argv[1]: {}},
                  "usage": {"input_tokens": 1, "output_tokens": 1}}))
"""


class Export:
    """The grader's export: an empty directory."""

    def __init__(self, root: Path) -> None:
        self.store = root / "captures"
        self.path = root / "export"
        self.path.mkdir(exist_ok=True)

    def reclaim(self) -> None:
        pass

    def build(self, *_: Any) -> Tuple[str, Path]:
        return "export", self.path

    def release(self, *_: Any) -> None:
        pass


def fake_grader(model: str, _instructions: str, export: Path) -> Any:
    return launcher.ChildSpec([sys.executable, "-c", GRADER, model], cwd=export)


class Review:
    """What one review left behind."""

    def __init__(self) -> None:
        self.events: Dict[str, List[Dict[str, Any]]] = {}
        self.waits: Dict[str, Dict[str, Any]] = {}
        self.submitted: Dict[str, Any] = {}
        self.appendix: Dict[str, Any] = {}
        self.rows: List[Dict[str, Any]] = []
        self.manifests: List[Dict[str, Any]] = []
        self.audit: Dict[str, Any] = {}
        # (reviewer, arm) of each child `audit` lists as never graded
        self.never_graded: Set[Tuple[str, str]] = set()
        # (packet, target) -> its text
        self.packets: Dict[Tuple[str, Optional[str]], str] = {}

    def read(self) -> Tuple[Any, Any]:
        """The synced rows and manifests, as records.py folds them."""
        return (
            records.fold_grades(self.rows, VERSION),
            records.index_manifests(self.manifests, VERSION)[0],
        )

    def built(self, reviewer: str = "codex") -> Any:
        pairs = {r: store.list_pairs(ev) for r, ev in self.events.items()}
        return records.build(pairs, *self.read(), store.TERMINAL)[reviewer]

    def child(
        self, arm: str, reviewer: str = "codex"
    ) -> Tuple[str, Optional[str], List[str]]:
        [pair] = self.built(reviewer).all_pairs
        c = pair[arm]
        return c["outcome"], c["reason"], c["grades"]

    def missing(self, reviewer: str = "codex") -> Dict[Tuple[str, str], int]:
        return dict(self.built(reviewer).missing)


def labels_of(packet: str) -> List[str]:
    return re.findall(r"^### (.+)$", packet, re.M)


class ReviewCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.n = 0
        patches: List[Any] = [
            mock.patch.object(grade, "claude_version", lambda proto: "2.1.0"),
            # Keep the packets, which a grading that ends well deletes.
            mock.patch.object(grade, "purge_grading", lambda *a: {}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def builder(self, kinds: Dict[str, str]) -> Any:
        def build(ctx: Any) -> Any:
            kind = kinds[ctx.child]
            if kind == "setup":
                raise launcher.SetupError("no model")
            code = f"import sys; sys.stdout.write({OUTPUT[kind]!r})"
            if kind == "timeout":
                code = "import time; time.sleep(30)"
            elif kind == "exit":
                code += "; sys.exit(2)"
            return launcher.ChildSpec([sys.executable, "-c", code], store_data=MODEL)

        return build

    def launch(self, review: Review, reviewer: str, run_dir: Path, diff: str,
               repo: str) -> Dict[str, Any]:  # fmt: skip
        """Reserve `reviewer`'s pair and run it; its start.json entry."""
        events = review.events.setdefault(reviewer, [])
        key = store.make_pair_key(VERSION, HOST, RUN, reviewer)
        _, _, event = store.decide_reserve(
            events, key, 285, "a" * 64, 50, b"key", store.utcnow(), MODEL
        )
        events.append(event)
        pair = store.get_pair(events, key)

        def queue(pk: Any, child: str, disposition: str, data: Any) -> None:
            _, _, ev = store.decide_child_update(
                events, pk, child, disposition, data, store.utcnow()
            )
            events.append(ev)

        clock = time.time
        if "timeout" in (diff, repo):
            # The deadline is half a second off, so the sibling still finishes.
            end = launcher.parse_deadline(pair["children"]["repo"]["deadline"])
            began = time.time()

            def clock() -> float:
                return end - 0.5 + (time.time() - began)

        child_dir = run_dir / reviewer
        child_dir.mkdir()
        workspaces = self.tmp / "children"
        build = self.builder({"diff": diff, "repo": repo})
        launcher.run_pair(
            pair, child_dir, {"diff": build, "repo": build}, queue, lambda: None,
            workspaces, clock=clock, kill_grace=0.05, judge=launcher.judge_output,
            store_data={"cli_version": "1.0", "plugin_version": "2.0"},
        )  # fmt: skip
        workspaces.chmod(0o700)
        return {"reviewer": reviewer, "status": "enrolled", "reserved": True,
                "run_dir": str(child_dir), "pair_key": key}  # fmt: skip

    def review(
        self,
        diff: str,
        repo: str,
        agy: Optional[Tuple[str, str]] = None,
        findings: Optional[List[Dict[str, Any]]] = None,
        grading: str = "runs",
        drop_source: bool = False,
    ) -> Review:
        """One review with codex's children doing `diff` and `repo`, and agy's
        when given. The live sources are the main review, agy, then codex, each
        when it has something. `grading` is "runs", "never starts", "dies
        first" (before its record), "dies later" (after it) or "recovered"
        (dies later, then the owner's recovery)."""
        self.n += 1
        home = self.tmp / f"home-{self.n}"
        home.mkdir()
        out = Review()
        env_vars = {"HOME": str(home), "CO_REVIEW_HOST": HOST,
                    "CO_REVIEW_TRIAL_HOME": str(home / ".claude/co-review-trial")}  # fmt: skip
        with mock.patch.dict(os.environ, env_vars):
            env = dataclasses.replace(
                trial.driver_env(),
                spawn_grade=lambda d: self.grade(d, home, grading),
            )
            run_dir = env.state_root / "runs" / RUN
            run_dir.mkdir(parents=True)
            entries, sources = [], [("main", MAIN)]
            reviewers = [("agy", *agy)] if agy else []
            for reviewer, d, r in [*reviewers, ("codex", diff, repo)]:
                entries.append(self.launch(out, reviewer, run_dir, d, r))
                driver.write_json(run_dir / "start.json", {
                    "reviewers": entries, "capture": {"capture_id": CAPTURE},
                })  # fmt: skip
                (run_dir / f"{reviewer}.time").write_text(f"{int(time.time()) - 5}\n")
                wait, _ = driver.wait_diff(env, RUN, reviewer, 5)
                out.waits[reviewer] = wait
                if wait["output"] and not drop_source:
                    sources.append((reviewer, Path(wait["output"]).read_text()))
            listed = []
            for i, (who, text) in enumerate(sources):
                src = {"label": f"Reviewer {chr(65 + i)}", "findings": text}
                listed.append(src if who == "main" else dict(src, reviewer=who))
            for name, obj in (("sources", listed), ("findings", findings or [])):
                (home / name).write_text(json.dumps(obj))
            (home / "diff").write_text("--- a/x.py\n+++ b/x.py\n+bug\n")
            out.submitted, _ = driver.submit(
                env, RUN, home / "sources", home / "findings", home / "diff",
                "claude-opus-5-5",
            )  # fmt: skip
            if grading == "runs" and out.submitted["started"]:
                (run_dir / "grade" / "grade.exit").write_text("0\n")
                out.appendix, _ = driver.appendix(env, RUN, 5)
            if grading == "recovered":
                self.recover(home)
            self.collect(out)
        return out

    def recover(self, home: Path) -> None:
        gradings = grade.gradings_root()
        [manifest] = grade.read_manifests(gradings)[0].values()
        ids = [r["dispatch_index"] for r in manifest["runs"]]
        gid = manifest["grading_id"]
        saved = {i: grade.packet_path(gradings, gid, i).read_bytes() for i in ids}
        result, code = grade.recover_grading(
            manifest, saved, ids, json.loads(PROTO.read_text()), Export(home), ROOT,
            builder=fake_grader, gradings=gradings, poll_s=0.01, kill_grace=0.05,
        )  # fmt: skip
        self.assertEqual(code, 0, result)

    def grade(self, grade_dir: Path, home: Path, grading: str) -> None:
        if grading == "never starts":
            raise OSError("no process")
        if grading == "dies first":
            return
        proto = json.loads(PROTO.read_text())
        proto["models"].update(matcher="fake", matcher_prompt_sha256="0" * 64)

        class Died(BaseException):
            pass

        def die(*_: Any) -> None:
            raise Died

        dies = (
            mock.patch.object(grade.Grading, "execute", die)
            if grading in ("dies later", "recovered")
            else contextlib.nullcontext()
        )
        with dies, contextlib.suppress(Died):
            grade.run_grading(
                trial.load_grade_input(grade_dir, proto), proto, Export(home), ROOT,
                builder=fake_grader, poll_s=0.01, kill_grace=0.05, run_dir=grade_dir,
                matcher_backend=lambda pair, timeout: '{"pairs": []}',
            )  # fmt: skip

    def collect(self, out: Review) -> None:
        """Read the ledger as the sync, `audit` and a person would."""
        gradings = grade.gradings_root()
        path = grade.rows_path()
        _, lines = sync.select_trial(
            sync.read_trial_rows(path) if path.exists() else [],
            sync.read_trial_manifests(gradings),
            "",
        )
        out.rows = [x for x in lines if x["type"] == "grade"]
        out.manifests = [x for x in lines if x["type"] == "manifest"]
        manifests, bad = grade.read_manifests(gradings)
        raw, skipped = accounting.read_rows(path)
        pairs = {r: store.list_pairs(ev) for r, ev in out.events.items()}
        folded = accounting.fold_rows(raw, VERSION, skipped)
        out.audit, _ = accounting.audit(
            json.loads(PROTO.read_text()), pairs, folded, manifests, bad, gradings,
            self.tmp / "captures", time.time(), store.TERMINAL,
        )  # fmt: skip
        never = accounting.never_graded(
            VERSION, pairs, folded, manifests, HOST, trial.state_root() / "runs",
            time.time() + 2 * accounting.DAY_S, store.TERMINAL,
        )  # fmt: skip
        out.never_graded = {
            (e["pair_key"]["reviewer"], arm)
            for e in never["never_graded"]
            for arm in e["children"]
        }
        for gid, m in manifests.items():
            for r in m["runs"]:
                file = grade.packet_path(gradings, gid, r["dispatch_index"])
                out.packets[(r["packet"], r["target"])] = file.read_text()


class BothArmsAlike(ReviewCase):
    """The same output is the same outcome in either arm, and never costs the
    other arm its grades."""

    def test_every_output_in_each_arm(self):
        for kind, expected in EXPECTED.items():
            for arm, other in (ARMS, ARMS[::-1]):
                with self.subTest(kind=kind, arm=arm):
                    kinds = {arm: kind, other: "findings"}
                    got = self.review(kinds["diff"], kinds["repo"])
                    self.assertEqual(got.child(arm), expected)
                    self.assertEqual(got.child(other), EXPECTED["findings"])
                    self.assertEqual((got.missing(), got.never_graded), ({}, set()))
                    self.assertTrue(got.audit["clean"], got.audit)

    def test_no_child_text_reaches_the_store(self):
        for arm in ARMS:
            kinds = dict.fromkeys(ARMS, "findings") | {arm: "sign-in message"}
            got = self.review(kinds["diff"], kinds["repo"])
            self.assertNotIn("someone@example.com", json.dumps(got.events))

    def test_both_children_unusable(self):
        got = self.review("sign-in message", "timeout")
        self.assertEqual(got.child("diff"), EXPECTED["sign-in message"])
        self.assertEqual(got.child("repo"), EXPECTED["timeout"])
        self.assertEqual((got.missing(), got.packets), ({}, {}))
        self.assertEqual(got.never_graded, set())
        self.assertTrue(got.audit["clean"], got.audit)
        self.assertEqual(got.appendix["outcome"], "swaps-ungraded")

    def test_the_live_review_reads_a_rejected_diff_child_as_before(self):
        got = self.review("sign-in message", "findings").waits["codex"]
        self.assertEqual(
            {k: got[k] for k in ("disposition", "reason", "classify", "record",
                                 "output")},
            {
                "disposition": "ran",
                "reason": None,
                "classify": {
                    "disposition": "failed",
                    "agent": "codex",
                    "class": "auth",
                    "reason": "Please sign in as someone@example.com",
                },
                "record": "failed",
                "output": None,
            },
        )  # fmt: skip


class FailedDiffPackets(ReviewCase):
    """What a grader sees when a diff child failed."""

    def test_its_swap_reads_as_if_the_diff_child_had_worked(self):
        agy = ("wrong finding", "findings")
        whole = self.review("findings", "findings", agy=agy)
        live = grade.render_packet(
            "--- a/x.py\n+++ b/x.py\n+bug\n",
            [
                {"label": "Reviewer A", "findings": MAIN},
                {"label": "Reviewer B", "findings": OUTPUT["wrong finding"]},
            ],
        )
        for kind in ("timeout", "sign-in message", "exit"):
            with self.subTest(kind):
                got = self.review(kind, "findings", agy=agy)
                self.assertEqual(
                    got.packets[("swap", "codex")], whole.packets[("swap", "codex")]
                )
                # The others are the live packet's: nothing is marked absent.
                self.assertEqual(got.packets[("base", None)], live)
                self.assertEqual(
                    labels_of(got.packets[("swap", "agy")]),
                    ["Reviewer A", "Reviewer B"],
                )
                for text in got.packets.values():
                    self.assertNotIn("(none)", text)
                self.assertEqual(got.child("diff", "agy")[2], ["wrong"])
                self.assertEqual(got.child("repo", "agy")[2], HIGH)
                self.assertEqual(got.child("repo"), EXPECTED["findings"])

    def test_every_diff_child_failed(self):
        got = self.review("timeout", "findings", agy=("empty", "wrong finding"))
        self.assertEqual(
            {k: labels_of(v) for k, v in got.packets.items()},
            {
                ("swap", "codex"): ["Reviewer A", "Reviewer B"],
                ("swap", "agy"): ["Reviewer A", "Reviewer B"],
            },
        )
        self.assertEqual(got.child("diff"), EXPECTED["timeout"])
        self.assertEqual(got.child("repo"), EXPECTED["findings"])
        self.assertEqual(got.child("diff", "agy"), EXPECTED["empty"])
        self.assertEqual(got.child("repo", "agy"), EXPECTED["wrong finding"])
        self.assertEqual((got.missing(), got.missing("agy")), ({}, {}))
        self.assertTrue(got.audit["clean"], got.audit)
        self.assertEqual(got.never_graded, set())
        # The user still sees what only the repo child found.
        self.assertEqual(
            [f["raised_by"] for f in got.appendix["findings"]], [["codex"]]
        )

        # With no base packet there is no diff-only grade to compare either
        # with the live report or with the repo child's.
        folded, manifests = got.read()
        local = descriptive.Local(folded, {}, {}, {}, {}, {})
        inputs, missed = descriptive.noise_inputs(got.built(), manifests, local)
        self.assertEqual(
            (inputs, dict(missed)), ([], {"no base run: every diff child failed": 1})
        )
        overlap, left, missed = descriptive.overlap_inputs(
            got.built(), manifests, local
        )
        self.assertEqual(
            (overlap, dict(left), dict(missed)),
            ([], {"an arm has no graded output": 1}, {}),
        )

    def test_a_grading_that_died_is_recovered_whole(self):
        got = self.review(
            "timeout", "findings", agy=("wrong finding", "findings"),
            grading="recovered",
        )  # fmt: skip
        self.assertEqual(got.child("diff"), EXPECTED["timeout"])
        self.assertEqual(got.child("repo"), EXPECTED["findings"])
        self.assertEqual(got.child("diff", "agy"), EXPECTED["wrong finding"])
        self.assertEqual(got.child("repo", "agy"), EXPECTED["findings"])
        self.assertTrue(got.audit["clean"], got.audit)

    def test_a_lost_grade_names_its_own_reviewer(self):
        # The two failed diff children's reviewers share a label.
        got = self.review("timeout", "ungradable finding", agy=("empty", "findings"))
        lost = [(u["reviewer"], u["arm"]) for u in got.audit["ungraded"]]
        self.assertEqual(lost, [("codex", "repo")])
        self.assertEqual(got.missing(), {("repo", "ungraded findings"): 1})
        self.assertEqual(got.missing("agy"), {})


class GradingThatDidNotHappen(ReviewCase):
    """No grading is missing data for a child that ran, never its failure.
    `audit` lists each such child, unless the grading's own runs show the loss."""

    REASONS = {
        "never starts": ("no synced manifest", "no synced manifest"),
        "dies first": ("no synced manifest", "no synced manifest"),
        "dies later": ("base run has no record", "swap run has no record"),
    }

    def test_both_children_ran(self):
        for grading, (diff, repo) in self.REASONS.items():
            with self.subTest(grading):
                got = self.review("findings", "findings", grading=grading)
                self.assertEqual(got.missing(), {("diff", diff): 1, ("repo", repo): 1})
                for arm in ARMS:
                    self.assertEqual(got.child(arm), ("ok", None, []))
                self.check_audit(got, grading, set(ARMS))

    def test_one_child_failed(self):
        for grading, reasons in self.REASONS.items():
            for (arm, other), gap in zip((ARMS, ARMS[::-1]), reasons[::-1]):
                with self.subTest(grading=grading, failed=arm):
                    kinds = {arm: "timeout", other: "findings"}
                    got = self.review(kinds["diff"], kinds["repo"], grading=grading)
                    self.assertEqual(got.missing(), {(other, gap): 1})
                    self.assertEqual(got.child(arm), EXPECTED["timeout"])
                    self.assertEqual(got.child(other), ("ok", None, []))
                    self.check_audit(got, grading, {other})

    def check_audit(self, got: Review, grading: str, ran: Set[str]) -> None:
        if grading == "dies later":
            self.assertEqual(got.never_graded, set())
            self.assertFalse(got.audit["clean"])
        else:
            self.assertEqual(got.never_graded, {("codex", arm) for arm in ran})

    def test_the_live_review_lost_the_source(self):
        got = self.review("findings", "findings", drop_source=True)
        self.assertFalse(got.submitted["started"])
        self.assertEqual(
            got.missing(), {(arm, "no synced manifest"): 1 for arm in ARMS}
        )
        self.assertEqual(got.never_graded, {("codex", arm) for arm in ARMS})


class LiveFindingWithNoFile(ReviewCase):
    def test_it_does_not_stop_the_grading_or_the_appendix(self):
        finding = {"file": None, "line": None, "issue": "the title is vague",
                   "sources": ["Reviewer A"], "verdict": "medium",
                   "evidence": "hypothesis", "recommended_fix": "reword it",
                   "rationale": "read it"}  # fmt: skip
        got = self.review("wrong finding", "findings", findings=[finding])
        self.assertEqual(got.child("diff"), EXPECTED["wrong finding"])
        self.assertEqual(got.child("repo"), EXPECTED["findings"])
        self.assertEqual(got.missing(), {})
        self.assertEqual(got.appendix["outcome"], "findings")


class Decisions(ReviewCase):
    """The counts behind the two decisions that a failed diff child used to
    flip. Each pair is a copy of a review run above; the reports are
    co-review-stats.py's own."""

    def cohort(self, reviews: List[Review], *flags: str) -> str:
        """The codex report on one pair per review given, in order."""
        root = self.tmp / f"cohort-{self.n}"
        events: List[Dict[str, Any]] = []
        synced: List[Dict[str, Any]] = []
        for i, review in enumerate(reviews):

            def copy(obj: Any, i: int = i) -> Any:
                text = json.dumps(obj).replace(f'"{RUN}"', f'"run-{i}"')
                got = json.loads(text)
                if "grading_id" in got:
                    got["grading_id"] = f"g-{i}"
                if got.get("type") == "reserve":
                    got.update(position=i + 1, target=len(reviews))
                return got

            events += map(copy, review.events["codex"])
            synced += map(copy, review.rows + review.manifests)
        path = root / "store" / store.store_path(VERSION, "codex")
        path.parent.mkdir(parents=True)
        path.write_text("".join(store.dumps(e) + "\n" for e in events))
        (root / "trial").mkdir()
        (root / "trial" / f"{HOST}.jsonl").write_text(
            "".join(json.dumps(x) + "\n" for x in synced)
        )
        (root / "ledger").write_text("")
        proto = json.loads(PROTO.read_text())
        proto["allocation"]["target_pairs"]["codex"] = len(reviews)
        (root / "protocol.json").write_text(json.dumps(proto))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = stats.main([
                "--trial", "repo-access", "--protocol", str(root / "protocol.json"),
                "--store-dir", str(root / "store"), "--trial-dir", str(root / "trial"),
                "--ledger", str(root / "ledger"), "--rows-file", str(root / "none"),
                "--record-dir", str(root / "none"), "--runs-dir", str(root / "none"),
                "--reviewer", "codex", *flags,
            ])  # fmt: skip
        self.assertEqual(code, 0, out.getvalue())
        return out.getvalue()

    def reviews(self, diff_failed: int, repo_failed: int, total: int) -> List[Review]:
        both = self.review("wrong finding", "findings")
        diff = self.review("timeout", "findings")
        repo = self.review("wrong finding", "timeout")
        rest = total - diff_failed - repo_failed
        return [diff] * diff_failed + [repo] * repo_failed + [both] * rest

    def test_the_safety_look_continues(self):
        # 6 repo failures and 1 diff failure in 50: 10 points, which continues.
        # Counting the failed diff child's sibling too made it 12, a pause.
        out = self.cohort(self.reviews(1, 6, 50), "--safety-look")
        self.assertIn("diff failures 1 (2.0%), repo failures 6 (12.0%)", out)
        self.assertIn("verdict: continue", out)

    def test_the_final_decision_qualifies(self):
        # 6 failures in each arm: no difference. Counting the 6 siblings of the
        # failed diff children made it 6 points against the repo arm.
        out = self.cohort(self.reviews(6, 6, 100))
        self.assertIn("decision: qualify", out)


if __name__ == "__main__":
    unittest.main()
