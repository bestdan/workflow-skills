#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-round.py.

Each case runs the driver as a subprocess in a real git checkout, with the real
co-review scripts behind it. Only the network edges are stubs: `gh`, first on
PATH, answers from a JSON file and logs each call, and the pre-flight's own
sibling scripts answer from its COREVIEW_PREFLIGHT_DIR seam.
"""

import importlib.util
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-round.py"
COUNTER = ROOT / "scripts" / "co-review-round-counter.py"
REPO = "bestdan/demo"
URL = f"https://github.com/{REPO}/pull/7"
BASE = "b" * 40
RUN = "2001-01-01T00-00-00Z-0001"

GH = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
home = Path(os.environ["HOME"])
world = json.loads((home / "world.json").read_text())
args = sys.argv[1:]
body = sys.stdin.read() if "--input" in args else ""
with (home / "gh.log").open("a") as log:
    log.write(json.dumps([args, json.loads(body) if body else None]) + "\\n")
name = " ".join(args[:2])
if name in world["fail"]:
    sys.exit("gh: HTTP 502")
if name == "pr view":
    views = world["views"]
    fields = args[args.index("--json") + 1].split(",")
    print(json.dumps({f: views[0].get(f) for f in fields}))
    if len(views) > 1:
        world["views"] = views[1:]
        (home / "world.json").write_text(json.dumps(world))
elif name == "pr list":
    print(json.dumps(world["list"]))
elif name == "pr diff":
    sys.stdout.write(world["diff"])
elif name == "repo view":
    print(world["repo"] if "--jq" in args
          else json.dumps({"defaultBranchRef": {"name": "main"}}))
elif name == "api user":
    print("bestdan-bot")
elif "--method" in args:
    if world["lock_state"]:
        for folder in (home / ".claude/co-review-input/record").glob("*.inputs"):
            folder.chmod(0o500)
    print(json.dumps({"url": "https://api.example/status"}))
elif "statuses" in args[1]:
    print(json.dumps(world["statuses"]))
else:
    sys.exit(f"unexpected gh call: {args}")
"""


class RoundCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name).resolve()
        self.home, self.repo, self.checks = top / "home", top / "repo", top / "checks"
        binaries = top / "bin"
        for folder in (self.home, self.repo, self.checks, binaries):
            folder.mkdir()
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GIT_", "WORKFLOW_SKILLS_"))
        }
        self.env.update(
            HOME=str(self.home),
            PATH=f"{binaries}{os.pathsep}{os.environ['PATH']}",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            COREVIEW_PREFLIGHT_DIR=str(self.checks),
        )
        self.executable(binaries / "gh", GH)
        self.check("preflight-cwd", "CWD: ok ref=topic")
        self.check("preflight-freshness", "FRESHNESS: fresh ref=topic")
        self.check("preflight-conflict", "CONFLICT: clean base=main ref=topic")
        self.check("reach-pr-branch", "ROUTE: enter-name name=x ref=topic")

        self.git("init", "-q", "-b", "topic")
        self.git("config", "user.email", "example@example.com")
        self.git("config", "user.name", "Test User")
        self.git("remote", "add", "origin", f"https://github.com/{REPO}.git")
        (self.repo / ".gitignore").write_text("dev_docs/co-review/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-q", "-m", "reviewed")
        self.head = self.git("rev-parse", "HEAD")
        self.config = self.repo / "dev_docs" / "co-review" / ".co-review.yml"
        self.config.parent.mkdir(parents=True)
        self.config.write_text("local_reviewers:\n  - codex\n")
        self.view = {
            "title": "t",
            "body": "",
            "files": [],
            "additions": 3,
            "deletions": 1,
            "state": "OPEN",
            "number": 7,
            "url": URL,
            "headRefOid": self.head,
            "headRefName": "topic",
            "baseRefOid": BASE,
            "baseRefName": "main",
            "author": {"login": "bestdan-bot"},
            "headRepository": {"nameWithOwner": REPO},
        }
        self.world(views=[self.view])

    # --- the fixture's world ---

    def executable(self, path, body):
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def check(self, name, line, code=0):
        """Make one pre-flight sibling print `line` and exit `code`."""
        self.executable(
            self.checks / f"{name}.sh",
            f"#!/bin/sh\necho {shlex.quote(line)}\n"
            f'echo "{name} $*" >> "$HOME/checks.log"\nexit {code}\n',
        )

    def world(self, **changes):
        path = self.home / "world.json"
        state = {
            "views": [],
            "list": [{"number": 7, "url": URL}],
            "diff": "diff --git a/x b/x\n+1\n",
            "repo": REPO,
            "statuses": [],
            "fail": [],
            "lock_state": False,
        }
        if path.exists():
            state = json.loads(path.read_text())
        path.write_text(json.dumps({**state, **changes}))

    def git(self, *args):
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    # --- running the driver ---

    def drive(self, *args, cwd=None, script=SCRIPT):
        return subprocess.run(
            [sys.executable, str(script), *args],
            cwd=cwd or self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def answer(self, proc, result):
        self.assertTrue(proc.stdout, proc.stderr)
        reply = json.loads(proc.stdout.splitlines()[-1])
        self.assertEqual(reply["result"], result, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 1 if result == "stop" else 0)
        self.assertTrue(reply["next"])
        return reply

    def prepare(self, result, *argv, options=(), cwd=None):
        proc = self.drive(
            "prepare", "--coordinator-model", "m", *options, "--", *argv, cwd=cwd
        )
        return self.answer(proc, result)

    def posted(self):
        """The states of the statuses posted to GitHub, with their descriptions."""
        log = self.home / "gh.log"
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return [(body["state"], body["description"]) for _, body in calls if body]

    def saved(self, run, name="round.json"):
        folder = self.home / ".claude" / "co-review-input" / "record"
        return json.loads((folder / f"{run}.inputs" / name).read_text())

    def assert_nothing_started(self):
        self.assertEqual(self.posted(), [])
        self.assertFalse((self.home / ".claude").exists())


class PrepareTests(RoundCase):
    def test_a_default_round_starts_the_record_and_posts_pending(self):
        reply = self.prepare("ok", "7", options=("--invoked-at", "1000"))
        run = reply["run_id"]
        meta = self.saved(run, "meta.json")
        self.assertEqual(
            (meta["pr"], meta["head_sha"], meta["base_sha"], meta["coordinator_model"]),
            (7, self.head, BASE, "m"),
        )
        self.assertEqual(meta["timing"], {"invoked_at": 1000})
        self.assertEqual([state for state, _ in self.posted()], ["pending"])
        self.assertIn(run, self.posted()[0][1])
        self.assertIn("+1", Path(reply["raw"]).read_text())
        self.assertEqual(json.loads(Path(reply["metadata"]).read_text())["number"], 7)
        self.assertEqual(
            json.loads(Path(reply["arguments"]).read_text())["reviewers"],
            reply["reviewers"],
        )
        for name in ("raw", "metadata", "arguments"):
            self.assertEqual(os.stat(reply[name]).st_mode & 0o077, 0)
        self.assertEqual([r["name"] for r in reply["reviewers"]], ["codex"])
        self.assertIn("await-pr-review.sh", reply["next"])
        self.assertIn(self.head, reply["next"])
        self.assertNotIn("--timeout", reply["next"])

        state = self.saved(run)
        self.assertEqual((state["pending"], state["outcome"]), ("posted", None))
        self.assertEqual(state["checkout"], str(self.repo))
        self.assertEqual(state["config"]["path"], str(self.config))
        self.assertIn("codex", state["config"]["text"])
        self.assertEqual(len(state["phases"]["prepare"]["inputs"]), 64)

    def test_the_pr_comes_from_the_branch_or_a_url(self):
        self.assertEqual(self.prepare("ok")["pr"], 7)
        self.assertEqual(self.prepare("ok", URL)["pr"], 7)

    def test_a_branch_without_one_clear_pr_does_not_start(self):
        self.world(list=[])
        self.assertIn("no open PR", self.prepare("stop")["reason"])
        other = "https://github.com/bestdan/demo/pull/8"
        self.world(list=[{"number": 7, "url": URL}, {"number": 8, "url": other}])
        self.assertIn(other, self.prepare("ask")["reason"])
        self.prepare("stop", "--non-interactive")
        # `gh pr list --head ""` would list every open PR.
        self.git("checkout", "-q", "--detach")
        self.assertIn("no branch", self.prepare("stop")["reason"])
        self.assertFalse((self.home / ".claude").exists())

    def test_a_pr_in_another_repo_stops_and_names_both(self):
        reply = self.prepare("stop", "https://github.com/else/where/pull/7")
        self.assertIn("else/where", reply["reason"])
        self.assertIn(REPO, reply["reason"])

    def test_other_modes_go_to_their_written_section(self):
        written = (ROOT / "skills/co-review/references/written-steps.md").read_text()
        for flag in ("--local", "--post", "--github-actions"):
            with self.subTest(flag=flag):
                section = self.prepare("ok", flag)["handed_to"]
                self.assertIn(f"\n## {section}\n", written)
        self.assertFalse((self.home / "gh.log").exists())

    def test_bad_and_conflicting_flags(self):
        self.assertIn("unknown flag", self.prepare("stop", "--nope")["reason"])
        self.assertIn("exclusive", self.prepare("ask", "--local", "--post")["reason"])
        self.prepare("stop", "--local", "--post", "--non-interactive")

    def test_a_guard_block_starts_nothing(self):
        self.world(views=[{**self.view, "state": "CLOSED"}])
        self.assertIn("closed", self.prepare("stop", "7")["reason"])
        self.assert_nothing_started()

    def test_a_head_or_base_that_moves_during_prepare_starts_nothing(self):
        for field, reason in (
            ("headRefOid", "head-moved"),
            ("baseRefOid", "base-moved"),
            ("baseRefName", "base-branch-moved"),
        ):
            with self.subTest(field=field):
                moved = {**self.view, field: "c" * 40}
                # The details, the guard's `prepare`, then its `dispatch`.
                self.world(views=[self.view, self.view, moved])
                self.assertIn(reason, self.prepare("stop", "7")["reason"])
                self.assert_nothing_started()

    def test_a_dirty_checkout_starts_nothing(self):
        (self.repo / "new").write_text("x")
        self.assertIn("dirty-checkout", self.prepare("stop", "7")["reason"])
        self.assert_nothing_started()

    def test_a_missing_or_empty_diff_starts_nothing(self):
        self.world(diff="")
        self.assertIn("empty", self.prepare("stop", "7")["reason"])
        self.world(fail=["pr diff"])
        self.assertIn("502", self.prepare("stop", "7")["reason"])
        self.assert_nothing_started()

    def test_a_pr_that_moves_before_the_status_aborts_the_round(self):
        moved = {**self.view, "headRefOid": "c" * 40}
        self.world(views=[self.view, self.view, self.view, moved])
        self.assertIn("head-moved", self.prepare("stop", "7")["reason"])
        self.assertEqual(self.posted(), [])
        (folder,) = (self.home / ".claude/co-review-input/record").glob("*.inputs")
        state = json.loads((folder / "round.json").read_text())
        self.assertEqual((state["outcome"], state["pending"]), ("aborted", None))

    def test_a_failed_mint_starts_nothing(self):
        broken = self.home / "scripts"
        broken.mkdir()
        for path in SCRIPT.parent.iterdir():
            (broken / path.name).symlink_to(path)
        head = "def cmd_mint(args: argparse.Namespace) -> str:\n"
        for name, old, new in (
            (SCRIPT.name, "", ""),
            ("co-review-record-inputs.py", head, head + '    sys.exit("no ID")\n'),
        ):
            source = (SCRIPT.parent / name).read_text()
            self.assertIn(old, source)
            (broken / name).unlink()
            (broken / name).write_text(source.replace(old, new) if old else source)
        proc = self.drive(
            *("prepare", "--coordinator-model", "m", "--", "7"),
            script=broken / SCRIPT.name,
        )
        reply = self.answer(proc, "stop")
        self.assertEqual(reply["reason"], "could not mint a run ID: no ID")
        self.assert_nothing_started()

    def test_a_file_error_after_the_post_leaves_a_round_abort_can_end(self):
        self.world(lock_state=True)
        proc = self.drive("prepare", "--coordinator-model", "m", "--", "7")
        reply = self.answer(proc, "stop")
        self.assertIn("could not read or write a file", reply["reason"])
        self.assertEqual([state for state, _ in self.posted()], ["pending"])
        (run,) = re.findall(r"^ROUND: run_id=(\S+)$", proc.stdout, re.M)
        folder = self.home / f".claude/co-review-input/record/{run}.inputs"
        folder.chmod(0o700)
        self.world(
            lock_state=False,
            statuses=[
                {
                    "context": "co-review",
                    "state": "pending",
                    "description": self.posted()[0][1],
                }
            ],
        )
        proc = self.drive("abort", "--run", run, "--reason", "disk")
        self.assertTrue(self.answer(proc, "ok")["status_posted"])

    def test_an_unposted_status_is_a_warning(self):
        self.env["WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS"] = "someone"
        reply = self.prepare("ok", "7")
        self.assertIn("skipped", reply["status"])
        self.assertEqual(self.saved(reply["run_id"])["pending"], "skipped")

    def test_a_fork_checkout_checks_conflicts_against_the_base_repo(self):
        self.git("remote", "set-url", "origin", "https://github.com/bestdan-bot/demo")
        self.git("remote", "add", "upstream", f"https://github.com/{REPO}")
        self.view["headRepository"] = {"nameWithOwner": "bestdan-bot/demo"}
        self.world(views=[self.view])
        self.prepare("ok", "7")
        log = (self.home / "checks.log").read_text()
        self.assertIn("preflight-conflict --base main --remote upstream", log)


class QuestionTests(RoundCase):
    def follow(self, reply, result, swap=("", "")):
        """Run the command a question ends with, as the agent would type it."""
        line = reply["next"][reply["next"].index("python3 ") :]
        self.assertTrue(line.startswith(f'python3 "{SCRIPT}" prepare '), line)
        argv = shlex.split(line.replace(*swap))
        return self.answer(self.drive(*argv[2:]), result)

    def test_a_missing_config_is_asked_once_and_the_answer_is_kept(self):
        self.config.unlink()
        reply = self.prepare("ask", "7", options=("--invoked-at", "1000"))
        self.assert_nothing_started()
        done = self.follow(reply, "ok", ("ANSWER", "agy,codex"))
        self.assertEqual([r["name"] for r in done["reviewers"]], ["agy", "codex"])
        self.assertEqual(done["invoked_at"], 1000)
        again = self.prepare("ok", "7", options=("--reviewers", "grok"))
        self.assertEqual([r["name"] for r in again["reviewers"]], ["agy", "codex"])

    def test_an_answer_of_none_is_remembered_beside_other_settings(self):
        self.config.write_text("complexity:\n  exclude: []")
        reply = self.prepare("ask", "7")
        self.assertEqual(self.follow(reply, "ok", ("ANSWER", "none"))["reviewers"], [])
        self.assertTrue(self.config.read_text().startswith("complexity:\n"))
        self.assertEqual(self.prepare("ok", "7")["reviewers"], [])

    def test_a_missing_config_takes_the_defaults_unattended(self):
        self.config.unlink()
        reply = self.prepare("ok", "7", "--non-interactive")
        self.assertIn("codex", [r["name"] for r in reply["reviewers"]])
        self.assertFalse(self.config.exists())
        self.assertIn("--timeout 1200", reply["next"])
        self.assertTrue(
            self.saved(reply["run_id"], "meta.json")["mode"]["non_interactive"]
        )

    def test_a_stale_branch_is_asked_about_or_passed_unattended(self):
        self.check("preflight-freshness", "FRESHNESS: stale ref=topic", 1)
        reply = self.prepare("ask", "7")
        self.assertIn("stale", reply["reason"])
        self.assert_nothing_started()
        done = self.prepare("ok", "7", "--non-interactive")
        self.assertEqual(done["warnings"], ["stale"])
        self.check("preflight-freshness", "FRESHNESS: fresh ref=topic")
        self.follow(reply, "ok")

    def test_a_conflict_is_asked_about_or_stops_unattended(self):
        self.check("preflight-conflict", "CONFLICT: conflicting paths=x", 1)
        self.assertIn("rebase", self.prepare("ask", "7")["next"])
        self.assertIn(
            "rebase", self.prepare("stop", "7", "--non-interactive")["reason"]
        )
        self.assert_nothing_started()

    def test_another_worktree_is_a_step_and_never_an_owner_question(self):
        self.check("preflight-cwd", "CWD: foreign ref=topic", 1)
        for flags in ([], ["--non-interactive"]):
            reply = self.prepare("again", "7", *flags)
            self.assertIn("enter-name name=x", reply["reason"])
            self.assertIn("--after-route", reply["next"])
        self.assert_nothing_started()
        stuck = self.prepare("ask", "7", options=("--after-route",))
        self.assertIn("still not on topic", stuck["reason"])
        self.assertIn("--no-handoff", stuck["next"])
        self.assertNotIn("--after-route", stuck["next"])

    def test_a_session_that_cannot_move_is_handed_to_the_written_steps(self):
        self.check("preflight-cwd", "CWD: foreign ref=topic", 1)
        self.config.unlink()
        reply = self.prepare("ok", "7", options=("--no-handoff",))
        self.assertEqual(reply["handed_to"], "Chat-only review")
        self.assertEqual(reply["head_sha"], self.head)
        self.assertTrue(Path(reply["metadata"]).is_file())
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.saved(reply["run_id"])["outcome"], "written-steps")
        self.prepare("stop", "7", "--non-interactive", options=("--no-handoff",))


class AbortTests(RoundCase):
    def start(self):
        run = self.prepare("ok", "7")["run_id"]
        self.live("pending", self.posted()[0][1])
        return run

    def live(self, state, description):
        self.world(
            statuses=[
                {"context": "ci", "state": "success", "description": ""},
                {
                    "context": "co-review",
                    "state": state,
                    "description": description,
                },
                {"context": "co-review", "state": "pending", "description": "older"},
            ]
        )

    def abort(self, run, cwd=None):
        proc = self.drive("abort", "--run", run, "--reason", "- no time", cwd=cwd)
        return self.answer(proc, "ok")

    def test_abort_fails_the_rounds_own_pending_once(self):
        run = self.start()
        self.assertTrue(self.abort(run)["status_posted"])
        self.assertTrue(self.abort(run)["status_posted"])
        self.assertEqual(self.posted()[1:], [("failure", "- no time")])
        self.assertEqual(self.saved(run)["outcome"], "aborted")

    def test_abort_leaves_a_status_that_is_not_its_own(self):
        run = self.start()
        for state, description in (
            ("success", "2 reviewers ran"),
            ("pending", f"co-review {RUN} in progress"),
        ):
            with self.subTest(state=state):
                self.live(state, description)
                self.assertFalse(self.abort(run)["status_posted"])
        self.assertEqual(len(self.posted()), 1)

    def test_abort_works_from_another_checkout_and_plugin_version(self):
        run = self.start()
        path = self.home / f".claude/co-review-input/record/{run}.inputs/meta.json"
        meta = json.loads(path.read_text())
        path.write_text(json.dumps({**meta, "co_review_version": "0.0.1"}))
        self.assertTrue(self.abort(run, cwd=self.home)["status_posted"])

    def test_abort_posts_nothing_the_publish_guard_blocks(self):
        run = self.start()
        self.world(views=[{**self.view, "headRefOid": "c" * 40}])
        reply = self.abort(run)
        self.assertFalse(reply["status_posted"])
        self.assertIn("head-moved", reply["reason"])
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(self.saved(run)["outcome"], "aborted")

    def test_a_failed_status_can_be_retried(self):
        run = self.start()
        self.world(fail=["api user"])
        self.assertFalse(self.abort(run)["status_posted"])
        self.world(fail=[])
        self.assertTrue(self.abort(run)["status_posted"])

    def test_abort_refuses_a_run_prepare_did_not_start(self):
        proc = self.drive("abort", "--run", RUN, "--reason", "x")
        self.assertIn("round.json", self.answer(proc, "stop")["reason"])
        self.assertFalse((self.home / ".claude").exists())


class NextTests(RoundCase):
    def next(self, run, result="ok", cwd=None):
        return self.answer(self.drive("next", "--run", run, cwd=cwd), result)

    def test_next_reads_state_only_and_works_from_anywhere(self):
        done = self.prepare("ok", "7")
        before = (self.home / "gh.log").read_text()
        reply = self.next(done["run_id"], cwd=self.home)
        self.assertEqual(reply["prepare"]["next"], done["next"])
        self.assertEqual(reply["checkout"], str(self.repo))
        self.assertEqual((self.home / "gh.log").read_text(), before)

    def test_next_on_an_aborted_or_interrupted_round(self):
        run = self.prepare("ok", "7")["run_id"]
        path = self.home / f".claude/co-review-input/record/{run}.inputs/round.json"
        state = json.loads(path.read_text())
        path.write_text(json.dumps({**state, "phases": {}, "pending": "posting"}))
        self.assertIn(f"abort --run {run}", self.next(run)["next"])
        self.drive("abort", "--run", run, "--reason", "tired")
        self.assertEqual(self.next(run)["reason"], "tired")

    def test_next_on_an_unknown_run_and_a_bad_id(self):
        self.next(RUN, "stop")
        for argv in (["next", "--run", "../x"], ["next"], ["launch", "--run", RUN]):
            self.assertEqual(self.drive(*argv).returncode, 2)


class SaveReplyTests(RoundCase):
    """A child's reply is copied only when it is this run's, finished and whole."""

    AGENT = "a0123456789abcdef"
    THREAD = "thread:delegated-task:command%3A1"
    VERDICTS = json.dumps(
        [
            {
                "verdict": "wrong",
                "sources": ["Reviewer A"],
                "file": None,
                "line": None,
                "issue": "i",
                "recommended_fix": "",
                "rationale": "no",
                "evidence": "contradicted",
            }
        ]
    )

    def setUp(self):
        super().setUp()
        self.folder = self.home / ".claude" / "co-review-input"
        inputs = self.folder / "record" / f"{RUN}.inputs"
        inputs.mkdir(parents=True)
        self.meta = inputs / "meta.json"
        self.meta.write_text(json.dumps({"reviewer_plan": ["claude", "book", "agy"]}))
        self.mapping = inputs / "mapping.json"
        self.mapping.write_text(json.dumps({"Reviewer A": {"kind": "human"}}))
        self.executable(
            self.home.parent / "bin" / "t3",
            '#!/bin/sh\n[ "$3" = "$(cat "$HOME/thread.id")" ] || exit 1\n'
            'cat "$HOME/thread.json"\n',
        )

    def prompt(self, who="reviewer=book", run=RUN, attempt=1):
        return f"Do it.\n\nco-review-child: run={run} {who} attempt={attempt}\nGo."

    def row(self, kind, content, **message):
        body = {"role": kind, "content": content, "id": "m1", **message}
        return {"type": kind, "message": body}

    def says(self, reply):
        """How a child that ends in plain text ends: a line for each block."""
        return [
            self.row("assistant", [{"type": "thinking"}], stop_reason="end_turn"),
            self.row(
                "assistant", [{"type": "text", "text": reply}], stop_reason="end_turn"
            ),
        ]

    def hands_back(self, reply, error=False):
        call = {
            "type": "tool_use",
            "id": "t1",
            "name": "SubagentHandback",
            "input": {"message": reply},
        }
        result = {"type": "tool_result", "tool_use_id": "t1", "is_error": error}
        return [
            self.row("assistant", [call], stop_reason="tool_use"),
            self.row("user", [result]),
        ]

    def transcript(self, prompt, *rows):
        path = self.home / f".claude/projects/p/s/subagents/agent-{self.AGENT}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        every = [{"type": "attachment"}, self.row("user", prompt), *rows]
        path.write_text("".join(json.dumps(row) + "\n" for row in every))

    def thread(self, prompt, *replies, **changes):
        (self.home / "thread.id").write_text(self.THREAD)
        thread = {"status": "completed", "activeRunId": None, "latestRunId": "r1"}
        messages = [{"role": "user", "runId": "r1", "text": prompt}]
        messages += [{"role": "assistant", "runId": "r1", "text": t} for t in replies]
        shown = {"thread": {**thread, **changes}, "messages": messages, "error": None}
        (self.home / "thread.json").write_text(json.dumps(shown))

    def save(self, result, *argv, child=None):
        argv = argv or ("--reviewer", "book")
        child = child or self.AGENT
        reply = self.answer(
            self.drive("save-reply", "--run", RUN, "--child", child, *argv), result
        )
        if result == "ok":
            path = Path(reply["saved"])
            self.assertEqual(os.stat(path).st_mode & 0o077, 0)
            return path.name, path.read_text()
        self.assertEqual([p.name for p in self.folder.iterdir()], ["record"])
        return reply["reason"]

    def test_both_ways_a_claude_child_ends_are_read(self):
        early = self.row("assistant", [{"type": "text", "text": "Reading."}], id="m0")
        for rows in (self.says("Found\nit."), self.hands_back("Found\nit.")):
            self.transcript(self.prompt(), early, *rows)
            self.assertEqual(self.save("ok"), (f"book.{RUN}.out", "Found\nit.\n"))

    def test_a_t3_child_is_read_from_its_last_message(self):
        # T3 puts its own line above the task.
        self.thread(self.prompt("reviewer=agy"), "Reading.", "Found it.")
        self.assertEqual(
            self.save("ok", "--reviewer", "agy", child=self.THREAD),
            (f"agy.{RUN}.out", "Found it.\n"),
        )
        (self.folder / f"agy.{RUN}.out").unlink()
        # A T3 thread's ID can also be a plain UUID.
        uuid = "dc52428b-7516-4338-bb66-09f11f56ad4f"
        (self.home / "thread.id").write_text(uuid)
        self.save("ok", "--reviewer", "agy", child=uuid)
        (self.folder / f"agy.{RUN}.out").unlink()
        reason = self.save("again", "--reviewer", "agy", child="thread:other")
        self.assertIn("could not read", reason)

    def test_a_child_that_is_not_the_expected_one_is_refused(self):
        other = "2001-01-01T00-00-00Z-0002"
        for prompt in (
            "Review the diff.",
            self.prompt("reviewer=agy"),
            self.prompt("role=reconciler"),
            self.prompt(run=other),
            self.prompt(attempt=2),
            self.prompt() + "\n" + self.prompt("reviewer=agy"),
        ):
            with self.subTest(prompt=prompt):
                self.transcript(prompt, *self.hands_back("Found it."))
                self.assertIn("launch prompt", self.save("again"))
        self.thread(None, "Found it.")
        reason = self.save("again", "--reviewer", "agy", child=self.THREAD)
        self.assertIn("launch prompt", reason)
        # A marker quoted in the reply does not count.
        self.transcript("Review.", *self.says(self.prompt()))
        self.assertIn("launch prompt", self.save("again"))
        self.transcript(self.prompt(attempt=2), *self.says("Found it."))
        self.save("ok", "--reviewer", "book", "--attempt", "2")

    def test_an_unfinished_child_is_refused(self):
        tool = [{"type": "tool_use", "id": "t0", "name": "Bash", "input": {}}]
        result = [{"type": "tool_result", "tool_use_id": "t0"}]
        failed = self.says("API Error")
        failed[-1]["isApiErrorMessage"] = True
        for name, rows in {
            "just launched": [],
            "calling a tool": [self.row("assistant", tool, stop_reason="tool_use")],
            "a tool answered": [
                self.row("assistant", tool, stop_reason="tool_use"),
                self.row("user", result),
            ],
            "hand-back not accepted": self.hands_back("Found it.", error=True),
            "hand-back not answered": self.hands_back("Found it.")[:1],
            "asked again after a reply": [
                *self.hands_back("Found it."),
                self.row("user", "Correct that."),
            ],
            "cut off": [
                self.row(
                    "assistant",
                    [{"type": "text", "text": "Fou"}],
                    stop_reason="max_tokens",
                )
            ],
            "ended on an API error": failed,
        }.items():
            with self.subTest(name):
                self.transcript(self.prompt(), *rows)
                self.assertIn("not finished", self.save("again"))
        path = self.home / f".claude/projects/p/s/subagents/agent-{self.AGENT}.jsonl"
        path.write_text("")
        self.assertIn("not finished", self.save("again"))

    def test_a_verdict_without_its_findings_is_refused(self):
        for reply, result in (
            ("REVIEW_COMPLETE: FINDINGS", "again"),
            ("Rules read: ruby\n\nREVIEW_COMPLETE: FINDINGS", "again"),
            ("- a.py:1: bad\nRules read: ruby\nREVIEW_COMPLETE: FINDINGS", "ok"),
            ("Rules read: ruby\nREVIEW_COMPLETE: PASS", "ok"),
        ):
            with self.subTest(reply=reply):
                self.transcript(self.prompt(), *self.says(reply))
                saved = self.save(result)
                if result == "ok":
                    (self.folder / saved[0]).unlink()
                else:
                    self.assertIn("no findings", saved)

    def test_an_unfinished_t3_child_is_refused(self):
        argv = ("--reviewer", "agy")
        for changes in (
            {"status": "running", "activeRunId": "r1"},
            {"status": "failed"},
            {"latestRunId": "r2"},
        ):
            with self.subTest(changes):
                self.thread(self.prompt("reviewer=agy"), "Found it.", **changes)
                reason = self.save("again", *argv, child=self.THREAD)
                self.assertIn("not finished", reason)
        (self.home / "thread.json").write_text('{"thread": {}, "messages": []}')
        reason = self.save("again", *argv, child=self.THREAD)
        self.assertIn("not finished", reason)
        self.thread(self.prompt("reviewer=agy"), "It.", "REVIEW_COMPLETE: FINDINGS")
        self.assertIn("no findings", self.save("again", *argv, child=self.THREAD))
        for output in ("not json", "[]", "{}", '{"thread": {}, "messages": [{}]}'):
            with self.subTest(output):
                (self.home / "thread.json").write_text(output)
                reason = self.save("again", *argv, child=self.THREAD)
                self.assertIn("cannot read", reason)

    def test_a_reconciler_reply_must_be_a_whole_valid_array(self):
        prompt = self.prompt("role=reconciler")
        for reply in (
            self.VERDICTS[:-1],
            f"Here it is:\n{self.VERDICTS}",
            self.VERDICTS.replace("Reviewer A", "Reviewer B"),
            self.VERDICTS.replace("contradicted", "sure"),
        ):
            with self.subTest(reply=reply):
                self.transcript(prompt, *self.hands_back(reply))
                self.assertIn("not valid", self.save("again", "--reconciler"))
        for reply in (self.VERDICTS, f"```json\n{self.VERDICTS}\n```"):
            self.transcript(prompt, *self.hands_back(reply))
            self.assertEqual(
                self.save("ok", "--reconciler"),
                (f"reconciler.{RUN}.json", self.VERDICTS + "\n"),
            )
            (self.folder / f"reconciler.{RUN}.json").unlink()
        self.mapping.unlink()
        self.assertIn("no saved labels", self.save("again", "--reconciler"))

    def test_an_unknown_run_reviewer_or_child_is_refused(self):
        self.assertIn("plan", self.save("again", "--reviewer", "codex"))
        self.assertIn("0 transcripts", self.save("again"))
        self.meta.unlink()
        self.assertIn("no saved identity", self.save("stop"))
        run = ("save-reply", "--run", RUN, "--child")
        for argv in (
            (*run, "../x", "--reviewer", "book"),
            (*run, self.AGENT, "--reviewer", "../x"),
            (*run, self.AGENT, "--reviewer", "book", "--reconciler"),
            (*run, self.AGENT),
            (*run, self.AGENT, "--reviewer", "book", "--attempt", "0"),
        ):
            self.assertEqual(self.drive(*argv).returncode, 2)


class CounterTests(RoundCase):
    """The baseline's counter must read this driver's real commands and output."""

    def test_the_counter_recognises_a_real_round(self):
        spec = importlib.util.spec_from_file_location("counter", COUNTER)
        assert spec is not None and spec.loader is not None
        counter = importlib.util.module_from_spec(spec)
        # NamedTuple resolves its annotations through sys.modules.
        sys.modules["counter"] = counter
        self.addCleanup(sys.modules.pop, "counter")
        spec.loader.exec_module(counter)

        def call(argv):
            line = f'python3 "{SCRIPT}" {shlex.join(argv)}'
            proc = self.drive(*argv)
            return counter.Call("id", line, proc.stdout, False, "")

        argv = ["prepare", "--coordinator-model", "m", "--", "7"]
        prepared = call(argv)
        run = json.loads(prepared.text.splitlines()[-1])["run_id"]
        self.assertEqual(counter.started_runs(prepared), [run])
        self.assertTrue(counter.does_prepare_work(prepared))
        self.assertEqual(counter.driver_phases(call(["next", "--run", run])), {"next"})
        aborted = call(["abort", "--run", run, "--reason", "x"])
        self.assertTrue(counter.is_closing(aborted))
        self.assertEqual(counter.started_runs(aborted), [])
        self.config.unlink()
        self.assertEqual(counter.started_runs(call(argv)), [])


if __name__ == "__main__":
    unittest.main()
