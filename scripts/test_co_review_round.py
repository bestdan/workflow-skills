#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-round.py.

Each case runs the driver as a subprocess in a real git checkout, with the real
co-review scripts behind it. Only the network edges are stubs: `gh`, first on
PATH, answers from a JSON file and logs each call, and the pre-flight's own
sibling scripts answer from its COREVIEW_PREFLIGHT_DIR seam.

Most tests start from a round that is already some phases in. The helpers that get
it there are marked `setup_step`: a class runs each distinct step for real once, and
`drive` replays it after that. What a test itself drives always runs.
"""

import fcntl
import functools
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-round.py"
COUNTER = ROOT / "scripts" / "co-review-round-counter.py"
REPO = "bestdan/demo"
URL = f"https://github.com/{REPO}/pull/7"
BASE = "b" * 40
RUN = "2001-01-01T00-00-00Z-0001"

GH = """#!/usr/bin/env python3
import json, os, re, subprocess, sys
from pathlib import Path
home = Path(os.environ["HOME"])
world = json.loads((home / "world.json").read_text())
args = sys.argv[1:]
body = sys.stdin.read() if args[-2:] == ["--input", "-"] else ""
with (home / "gh.log").open("a") as log:
    log.write(json.dumps([args, json.loads(body) if body else None]) + "\\n")
name = " ".join(args[:2])
if name in world["fail"]:
    sys.exit("gh: HTTP 502")
if name == "pr view":
    if world["abort_during_view"]:
        run, world["abort_during_view"] = world["abort_during_view"], None
        (home / "world.json").write_text(json.dumps(world))
        subprocess.run([sys.executable, os.environ["DRIVER"], "abort", "--run", run,
                        "--reason", "owner"], check=True, stdout=subprocess.DEVNULL)
    views = world["views"]
    fields = args[args.index("--json") + 1].split(",")
    print(views[0][fields[0]] if "--jq" in args
          else json.dumps({f: views[0].get(f) for f in fields}))
    if len(views) > 1:
        world["views"] = views[1:]
        (home / "world.json").write_text(json.dumps(world))
elif name == "pr list":
    print(json.dumps(world["list"]))
elif name == "pr diff":
    sys.stdout.write(world["diff"])
elif name == "api -H":
    if "diff" not in args[2] or args[3].rpartition("/")[2] not in world["pinned"]:
        sys.exit("gh: HTTP 404")
    sys.stdout.write(world["pinned"][args[3].rpartition("/")[2]])
elif name == "repo view":
    print(world["repo"] if "--jq" in args
          else json.dumps({"defaultBranchRef": {"name": "main"}}))
elif name == "api user":
    print("bestdan-bot")
elif "contents" in args[1]:
    if world["rules"] != "there":
        sys.exit("gh: HTTP " + world["rules"])
    print("file")
elif "/check-runs?" in args[1]:
    if world["move_on_checks"]:
        world["views"][0]["headRefOid"] = "c" * 40
        (home / "world.json").write_text(json.dumps(world))
    print(json.dumps({"check_runs": world["checks"]}))
elif "/check-suites?" in args[1]:
    app = {"slug": "github-actions"}
    suite = {"status": "in_progress" if world["busy"] else "completed", "app": app}
    print(json.dumps({"check_suites": [suite]}))
elif "/actions/runs/5/artifacts?" in args[1]:
    print(json.dumps({"artifacts": world["artifacts"]}))
elif args[1].endswith("/zip"):
    sys.stdout.buffer.write((home / "artifact.zip").read_bytes())
elif name == "api --method" and args[3].endswith("/issues/7/comments") and "-" not in args:
    given = json.loads(Path(args[args.index("--input") + 1]).read_text())
    world["comments"].append({**given, "html_url": "https://github.example/review"})
    (home / "world.json").write_text(json.dumps(world))
    print("https://github.example/review")
elif "--method" in args and "/issues/" in " ".join(args):
    if world["fail_stamp"]:
        sys.exit("gh: HTTP 502")
    if world["move_on_stamp"]:
        world["views"][0]["headRefOid"] = "c" * 40
        (home / "world.json").write_text(json.dumps(world))
    print(json.dumps({"html_url": "https://github.example/stamp"}))
elif name.startswith("api --paginate") and args[2].endswith("/issues/7/comments"):
    pass
elif "--method" in args:
    if world["fail_status"]:
        sys.exit("gh: HTTP 502")
    if world["lock_state"]:
        for folder in (home / ".claude/co-review-input/record").glob("*.inputs"):
            folder.chmod(0o500)
    if world["abort_during_post"]:
        world["abort_during_post"] = False
        (home / "world.json").write_text(json.dumps(world))
        text = json.loads(body)["description"]
        run = re.search(r"co-review (\\S+) in progress", text)[1]
        subprocess.run([sys.executable, os.environ["DRIVER"], "abort", "--run", run,
                        "--reason", "owner"], check=True, stdout=subprocess.DEVNULL)
        # Only now does GitHub have the pending status.
        world["statuses"] = [
            {"context": "co-review", "state": "pending", "description": text}]
        (home / "world.json").write_text(json.dumps(world))
    print(json.dumps({"url": "https://api.example/status"}))
elif name.startswith("api --paginate") and args[2].endswith("/statuses"):
    print("success")
elif "/compare/" in args[1]:
    print(json.dumps(world["compare"]))
elif name.startswith("api --paginate") and args[2].endswith("/timeline"):
    print('[{"event": "labeled"}]')
elif re.search("/commits/[0-9a-f]+$", args[1]):
    print(json.dumps({"commit": {"committer": {"date": "2001-01-01T00:00:00Z"}}}))
elif "?" in args[1]:
    where, _, query = args[1].partition("?")
    kinds = {"statuses": "statuses", "pulls/7/reviews": "reviews",
             "pulls/7/comments": "inline", "issues/7/comments": "comments"}
    (rows,) = [world[kind] for end, kind in kinds.items() if where.endswith(end)]
    query = dict(p.split("=") for p in query.split("&"))
    size, page = int(query["per_page"]), int(query.get("page", 1))
    print(json.dumps(rows[size * (page - 1) : size * page]))
else:
    sys.exit(f"unexpected gh call: {args}")
"""


def setup_step(helper):
    """Let `drive` replay the driver's runs inside this helper."""

    @functools.wraps(helper)
    def step(self, *args, **kwargs):
        outer, self.replaying = self.replaying, True
        try:
            return helper(self, *args, **kwargs)
        finally:
            self.replaying = outer

    return step


class RoundCase(unittest.TestCase):
    replaying = False

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.shared = Path(tmp.name).resolve()
        (cls.shared / "stubs").mkdir()
        cls.replays = {}

    def setUp(self):
        # The same path for each test, as the driver saves absolute paths.
        self.top = top = self.shared / "top"
        top.mkdir()
        self.addCleanup(shutil.rmtree, top)
        self.home, self.repo, self.checks = top / "home", top / "repo", top / "checks"
        binaries = top / "bin"
        for folder in (self.home, self.repo, self.checks, binaries):
            folder.mkdir()
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GIT_", "WORKFLOW_SKILLS_", "CODEX_"))
        }
        self.env.update(
            HOME=str(self.home),
            PATH=f"{binaries}{os.pathsep}{os.environ['PATH']}",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            COREVIEW_PREFLIGHT_DIR=str(self.checks),
            COREVIEW_PREFLIGHT_REQUERY_S="0",
            DRIVER=str(SCRIPT),
        )
        self.executable(binaries / "gh", GH)
        self.check("preflight-cwd", "CWD: ok ref=topic")
        self.check("preflight-freshness", "FRESHNESS: fresh ref=topic")
        self.check("preflight-conflict", "CONFLICT: clean base=main ref=topic")
        self.check("reach-pr-branch", "ROUTE: enter-name name=x ref=topic")

        self.git("init", "-q", "--template=", "-b", "topic")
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
        # One file for each body, as a new executable's first run is slow on macOS.
        # Read-only, so that no test can change it for the ones after it.
        stub = self.shared / "stubs" / hashlib.sha256(body.encode()).hexdigest()
        if not stub.exists():
            stub.write_text(body)
            stub.chmod(0o555)
        path.unlink(missing_ok=True)
        path.symlink_to(stub)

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
            # The diffs that GitHub gives for two commits, by `base...head`.
            "pinned": {},
            "repo": REPO,
            "statuses": [],
            "reviews": [],
            "inline": [],
            "comments": [],
            "fail": [],
            # Whether the base branch has a test-review.md, or how GitHub fails.
            "rules": "404",
            "checks": [],
            "busy": False,
            "artifacts": [],
            "move_on_checks": False,
            "fail_stamp": False,
            "fail_status": False,
            "move_on_stamp": False,
            "lock_state": False,
            "abort_during_post": False,
            "abort_during_view": None,
            "compare": {"ahead_by": 1, "behind_by": 0, "files": []},
        }
        if path.exists():
            state = json.loads(path.read_text())
        path.write_text(json.dumps({**state, **changes}))

    def git(self, *args):
        # The same commit IDs in each test, or no setup step could be replayed.
        when = "2001-01-01T00:00:00Z"
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            env={**self.env, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when},
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    # --- a Codex lead and its sub-agents ---

    LEAD = "00000000-0000-7000-8000-00000000000a"

    def codex(self, session=LEAD):
        """Run what follows as a command of this Codex session."""
        self.env.update(CODEX_SESSION_ID=session, CODEX_THREAD_ID=session)

    def turn(self, *reply, number=1, end="task_complete"):
        """One turn of a sub-agent's, as Codex saves it. No `end` is still running."""
        about = {"turn_id": f"t{number}", "started_at": 1000 * number}
        done = {**about, "type": end, "completed_at": 1000 * number + 60}
        if reply:
            done["last_agent_message"] = reply[0]
        rows = [
            ("event_msg", {"type": "task_started", **about}),
            ("turn_context", {"turn_id": f"t{number}", "model": "gpt-x"}),
        ]
        return rows + ([("event_msg", done)] if end else [])

    def native(self, name, *turns, day=None, file="1", **meta):
        """Save a sub-agent's session file, dated today by default. Return its ID."""
        # The driver skips a file from before the round, and a run starts today.
        day = day or time.strftime("%Y/%m/%d", time.gmtime())
        lead = self.env.get("CODEX_SESSION_ID", self.LEAD)
        path = self.home / f".codex/sessions/{day}/rollout-{name}-{file}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        child = f"/root/{name}"
        about = {"session_id": lead, "parent_thread_id": lead, "agent_path": child}
        rows = [("session_meta", {**about, **meta}), *itertools.chain(*turns)]
        lines = [json.dumps({"type": kind, "payload": row}) for kind, row in rows]
        # The last line of a live file can be half written.
        path.write_text("\n".join(lines) + '\n{"type": "event')
        return child

    def marker_in(self, spec):
        """The marker line a launch asks for, whose digest its name must hold."""
        (marker,) = re.findall(r"^co-review-child: .*$", spec["prompt"], re.M)
        digest = hashlib.sha256(marker.encode()).hexdigest()[:12]
        self.assertTrue(spec["task_name"].endswith(f"_{spec['attempt']}_{digest}"))
        self.assertEqual(spec["fork_turns"], "none")
        self.assertNotIn("binding", spec)
        return marker

    # --- running the driver ---

    def drive(self, *args, cwd=None, script=SCRIPT):
        """Run the driver, or in a setup step replay the same run from before."""
        argv, cwd = [sys.executable, str(script), *args], cwd or self.repo
        given = self.everything(argv, cwd) if self.replaying else None
        if given and given in self.replays:
            proc, after = self.replays[given]
            shutil.rmtree(self.top)
            shutil.copytree(after, self.top, symlinks=True)
            return proc
        proc = subprocess.run(
            argv,
            cwd=cwd,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if given:
            after = self.shared / f"after-{len(self.replays)}"
            shutil.copytree(self.top, after, symlinks=True)
            self.replays[given] = (proc, after)
        return proc

    def everything(self, argv, cwd):
        """A digest of all that a run of the driver can depend on, but the time."""
        index = self.repo / ".git" / "index"
        # The index file itself holds inodes and times.
        staged = self.git("ls-files", "--stage", "-v") if index.exists() else ""
        digest = hashlib.sha256(repr((argv, str(cwd), self.env, staged)).encode())
        for path in sorted(self.top.rglob("*")):
            held = b""
            if path.is_symlink():
                held = os.readlink(path).encode()
            elif path.is_file() and path != index:
                held = path.read_bytes()
            row = (str(path), path.lstat().st_mode, hashlib.sha256(held).digest())
            digest.update(repr(row).encode())
        return digest.hexdigest()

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
        return [
            (body["state"], body["description"])
            for _, body in calls
            if body and "state" in body
        ]

    def saved(self, run, name="round.json"):
        folder = self.home / ".claude" / "co-review-input" / "record"
        return json.loads((folder / f"{run}.inputs" / name).read_text())

    def counter(self):
        spec = importlib.util.spec_from_file_location("counter", COUNTER)
        assert spec is not None and spec.loader is not None
        counter = importlib.util.module_from_spec(spec)
        # NamedTuple resolves its annotations through sys.modules.
        sys.modules["counter"] = counter
        self.addCleanup(sys.modules.pop, "counter")
        spec.loader.exec_module(counter)
        return counter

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


class AbortTests(RoundCase):
    @setup_step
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

    def test_an_abort_while_prepare_posts_stays_aborted_and_fails_the_status(self):
        self.world(abort_during_post=True)
        reply = self.prepare("stop", "7")
        self.assertIn("owner", reply["reason"])
        self.assertTrue(reply["status_posted"])
        state = self.saved(reply["run_id"])
        self.assertEqual((state["outcome"], state["pending"]), ("aborted", "resolved"))
        self.assertEqual([state for state, _ in self.posted()], ["pending", "failure"])

    def test_abort_finds_its_status_behind_a_page_of_others(self):
        run = self.start()
        own = {"context": "co-review", "state": "pending"}
        own["description"] = self.posted()[0][1]
        ci = {"context": "ci", "state": "success", "description": ""}
        self.world(statuses=[ci] * 100 + [own])
        self.assertTrue(self.abort(run)["status_posted"])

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
        for argv in (["next", "--run", "../x"], ["next"], ["next", "--pr", "x"]):
            self.assertEqual(self.drive(*argv).returncode, 2)


class LaunchCase(RoundCase):
    """`launch`, with the reviewers' own programs as stubs."""

    LEVELS = {"id": "thought_level", "values": ["low", "high"]}

    def setUp(self):
        super().setUp()
        self.bin = self.home.parent / "bin"
        # Only the stubs and the system's tools: a reviewer installed here would
        # otherwise answer for a missing one.
        self.env["PATH"] = f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"
        self.env.pop("AGENT_GUIDANCE_DIR", None)
        python = shlex.quote(sys.executable)
        self.executable(self.bin / "python3", f'#!/bin/sh\nexec {python} "$@"\n')
        git = shutil.which("git")
        self.executable(self.bin / "git", f'#!/bin/sh\nexec {git} "$@"\n')
        for name in ("codex", "copilot"):
            self.executable(self.bin / name, "#!/bin/sh\nexit 0\n")

    @setup_step
    def start(self, reviewers, *argv):
        lines = ["local_reviewers:"]
        for reviewer in reviewers:
            pairs = {"name": reviewer} if isinstance(reviewer, str) else reviewer
            fields = [f"{key}: {json.dumps(value)}" for key, value in pairs.items()]
            lines += ["  - " + "\n    ".join(fields)]
        self.config.write_text("\n".join(lines) + "\n")
        self.run_id = self.prepare("ok", "7", *argv)["run_id"]
        pending = {"context": "co-review", "state": "pending"}
        self.world(statuses=[{**pending, "description": self.posted()[-1][1]}])

    def launch(self, result, *argv, cwd=None):
        proc = self.drive("launch", "--run", self.run_id, *argv, cwd=cwd)
        return self.answer(proc, result)

    def launches(self, *argv):
        reply = self.launch("ok", *argv)
        skips = {s["reviewer"]: s["reason"] for s in reply["skipped"]}
        return {e["reviewer"]: e for e in reply["launches"]}, skips

    def recorded(self):
        meta = self.saved(self.run_id, "meta.json")
        rows = {r["name"]: r["disposition"] for r in meta["reviewers"]}
        return meta["reviewer_plan"], rows

    def stamp(self, entry):
        Path(entry["stamps"]).write_text("1\n")

    def file(self, name, value):
        path = self.home / name
        path.write_text(json.dumps(value))
        return str(path)

    def catalog(
        self,
        name="catalog.json",
        codex=("gpt-6.1-terra",),
        agy=True,
        efforts=("low", "medium", "high"),
    ):
        def provider(instance, driver, models):
            return {
                "providerInstanceId": instance,
                "driverKind": driver,
                "models": models,
                "canRunChildTask": True,
                "canRunCrossProviderChildTask": True,
                "constraints": [],
            }

        hydrogen = {"id": "gemini-4-hydrogen", "options": [self.LEVELS]}
        served = [hydrogen] if agy else [{"id": "gemini-4-neon"}]
        effort = {"id": "reasoningEffort", "values": list(efforts)}
        options = [effort] if efforts else []
        providers = [
            provider("codex", "codex", [{"id": m, "options": options} for m in codex]),
            provider("antigravity", "antigravity", served),
        ]
        return self.file(name, {"providers": providers})


class LaunchTests(LaunchCase):
    def test_cli_reviewers_get_a_line_until_they_start(self):
        self.start(["codex", {"name": "copilot", "model": "m1"}, "crush"])
        self.assertIn("--route", self.launch("again")["next"])
        reply = self.launch("ok", "--route", "cli")
        codex, copilot = reply["launches"]
        self.assertIn(f"codex.{self.run_id}.out", codex["command"])
        self.assertIn('--model "m1"', copilot["command"])
        self.assertEqual(
            reply["skipped"], [{"reviewer": "crush", "reason": "crush is not on PATH"}]
        )
        self.assertRegex(reply["complexity"][-1], "^COMPLEXITY: ")
        self.assertIn("+1", Path(reply["input"]).read_text())
        folder = self.home / ".claude/co-review-input/record"
        saved = json.loads((folder / f"{self.run_id}.reviewer-diff.json").read_text())
        self.assertEqual(saved, {"omitted": reply["omitted"]})
        bot = "bot:copilot-pull-request-reviewer"
        self.assertEqual(
            self.recorded(),
            (
                sorted(["claude", "codex", "copilot", "crush", bot]),
                {"crush": "skipped"},
            ),
        )

        self.stamp(codex)
        again = self.launch("ok")["launches"]
        self.assertTrue(again[0]["started"])
        self.assertNotIn("command", again[0])
        self.assertEqual(again[1], copilot)
        # Output with no stamp is a start too.
        Path(copilot["output"]).write_text("x")
        # With nothing left to start, the live PR is not checked again.
        self.world(fail=["pr view"])
        self.assertTrue(self.launch("ok")["launches"][1]["started"])
        self.launch("again", "--pin", "codex=other")

    def test_a_round_with_no_reviewers_still_plans_the_bot(self):
        self.start(["codex"], "--remote")
        self.assertEqual(self.launches(), ({}, {}))
        plan = ["bot:copilot-pull-request-reviewer", "claude"]
        self.assertEqual(self.recorded(), (plan, {}))

    def test_cheap_single_takes_the_first_that_can_run(self):
        (self.bin / "codex").unlink()
        self.executable(self.bin / "agy", "#!/bin/sh\nexit 1\n")
        argv = ("--non-interactive", "--reviewer-set", "cheap-single")
        self.start(["codex", "agy"], *argv)
        found, skips = self.launches("--route", "cli")
        self.assertEqual((found, sorted(skips)), ({}, ["agy", "codex"]))
        self.executable(self.bin / "codex", "#!/bin/sh\nexit 0\n")
        self.start(["codex", "agy"], *argv)
        found, skips = self.launches("--route", "cli")
        self.assertEqual(list(found), ["codex"])
        self.assertEqual(skips, {"agy": "another reviewer was selected"})

    def test_a_custom_command_runs_only_once_it_is_approved(self):
        custom = {"name": "mine", "command": "cat | tr a-z A-Z  # exact"}
        self.start([custom])
        reply = self.launch("ask", "--route", "cli")
        self.assertEqual(reply["custom_command"], custom["command"])
        self.assertNotIn("reviewer_plan", self.saved(self.run_id, "meta.json"))
        entry = self.launches("--approve", "mine")[0]["mine"]
        subprocess.run(["sh", "-c", entry["command"]], env=self.env, check=True)
        self.assertIn("DIFF --GIT", Path(entry["output"]).read_text())
        self.assertEqual(len(Path(entry["stamps"]).read_text().split()), 2)

        self.start([custom])
        found, skips = self.launches("--route", "cli", "--decline", "mine")
        self.assertEqual((found, list(skips)), ({}, ["mine"]))

        # Nobody can approve it unattended, so it is a recorded skip.
        self.start([custom], "--non-interactive")
        self.assertEqual(self.launches("--route", "cli")[0], {})
        self.assertEqual(self.recorded()[1], {"mine": "skipped"})

    def test_a_declined_reviewer_is_skipped_whatever_its_kind(self):
        self.start(["codex", "copilot", "book"])
        argv = ("--route", "cli", "--decline", "copilot", "--decline", "book")
        found, skips = self.launches(*argv)
        self.assertEqual(list(found), ["codex"])
        self.assertEqual(sorted(skips), ["book", "copilot"])

    def test_book_waits_for_its_gate_and_is_launched_with_its_marker(self):
        self.start(["book"])
        self.assertIn(
            'coreview-reviewer-gate.py" pre book',
            self.launch("again", "--route", "cli")["next"],
        )
        line = "GATE: pass agent=book gate=cli-probe"
        entry = self.launches("--book", line)[0]["book"]
        marker = f"co-review-child: run={self.run_id} reviewer=book attempt=1"
        self.assertIn(marker, entry["prompt"].splitlines())
        self.assertIn(f"co-review-diff.{self.run_id}.reviewer", entry["prompt"])
        subprocess.run(["sh", "-c", entry["stamp_first"]], env=self.env, check=True)
        self.assertTrue(self.launch("ok")["launches"][0]["started"])
        # The stamp comes before the launch, so a refusal takes it back.
        found, skips = self.launches("--failed", "book=denied")
        self.assertEqual((found, skips), ({}, {"book": "denied"}))
        self.assertFalse(Path(entry["stamps"]).exists())

        self.start(["book"])
        line = "GATE: skip agent=book gate=cli-probe reason=no Book"
        self.assertEqual(
            self.launches("--route", "cli", "--book", line)[1], {"book": "no Book"}
        )

    def test_a_diff_nobody_can_read_skips_every_reviewer(self):
        self.start(["codex", "copilot"])
        folder = self.home / ".claude" / "co-review-input"
        (folder / f"round.{self.run_id}.diff").write_text("")
        found, skips = self.launches("--route", "cli")
        self.assertEqual((found, sorted(skips)), ({}, ["codex", "copilot"]))

    def test_broken_conventions_are_asked_about_and_only_noted_unattended(self):
        self.env["AGENT_GUIDANCE_DIR"] = str(self.home)
        self.start(["copilot"])
        self.assertIn(
            "AGENT_GUIDANCE_DIR", self.launch("ask", "--route", "cli")["reason"]
        )
        self.assertIn("copilot", self.launches("--without-conventions")[0])
        self.start(["copilot"], "--non-interactive")
        reply = self.launch("ok", "--route", "cli")
        self.assertEqual(reply["conventions"]["status"], "misconfigured")

    def test_codex_with_the_repo_can_fall_back_to_the_diff_once(self):
        access = self.home / ".claude" / "co-review-repo-access.json"
        access.parent.mkdir()
        access.write_text(json.dumps({REPO: ["codex"]}))
        self.start(["codex", "copilot"])
        found, _ = self.launches("--route", "cli")
        self.assertIn("coreview-codex-access.py", found["codex"]["command"])
        self.assertIn("--diff-only codex", found["codex"]["if_refused"])
        after, _ = self.launches("--diff-only", "codex")
        self.assertNotIn("coreview-codex-access.py", after["codex"]["command"])
        self.assertEqual(after["copilot"], found["copilot"])
        self.assertEqual(self.launches("--diff-only", "codex")[0], after)
        self.assertEqual(
            self.saved(self.run_id, "codex-access.json")["context"], "diff"
        )

        self.start(["codex"])
        self.launches("--route", "cli")
        # The access script's own mark counts when the stamp is gone.
        folder = self.home / f".claude/co-review-input/record/{self.run_id}.inputs"
        saved = json.loads((folder / "codex-access.json").read_text())
        (folder / "codex-access.json").write_text(
            json.dumps({**saved, "started": True})
        )
        self.assertIn("started", self.launch("again", "--diff-only", "codex")["reason"])
        self.assertTrue(self.launch("ok")["launches"][0]["started"])

    def test_the_tests_are_reviewed_beside_the_code_only_where_the_repo_asks(self):
        for rules, offered in (("404", False), ("there", True)):
            with self.subTest(rules):
                self.world(rules=rules)
                self.start(["codex"])
                reply = self.launch("ok", "--route", "cli")
                self.assertEqual("test-review --run" in reply["next"], offered)
                self.assertEqual("--early" in reply["next"], offered)


class LaunchGuardTests(LaunchCase):
    def test_a_pr_that_moved_ends_the_round_and_fails_its_status(self):
        self.start(["codex"])
        self.world(views=[{**self.view, "baseRefOid": "c" * 40}])
        reply = self.launch("stop", "--route", "cli")
        # The publish guard ignores the base tip, so the failure can be posted.
        self.assertEqual(reply["reason"], "PR guard dispatch: base-moved")
        self.assertTrue(reply["status_posted"])
        self.assertEqual(self.posted()[-1][0], "failure")
        self.assertEqual(self.saved(self.run_id)["outcome"], "aborted")
        self.assertIn("base-moved", self.launch("stop")["reason"])
        self.assertEqual(len(self.posted()), 2)

    def test_what_can_be_put_right_does_not_end_the_round(self):
        self.start(["codex"])
        self.world(fail=["pr view"])
        self.assertIn(
            "could not read", self.launch("again", "--route", "cli")["reason"]
        )
        self.world(fail=[])
        (self.repo / "new").write_text("x")
        self.assertIn("dirty-checkout", self.launch("again")["reason"])
        (self.repo / "new").unlink()
        self.assertIn(str(self.repo), self.launch("again", cwd=self.home)["next"])
        self.assertIn("codex", self.launches()[0])
        self.assertEqual(len(self.posted()), 1)

    def test_a_dirty_checkout_ends_an_unattended_round(self):
        self.start(["codex"], "--non-interactive")
        (self.repo / "new").write_text("x")
        self.launch("stop", "--route", "cli")

    def test_another_plugin_version_ends_the_round(self):
        self.start(["codex"])
        path = self.home / f".claude/co-review-input/record/{self.run_id}.inputs"
        meta = json.loads((path / "meta.json").read_text())
        old = {**meta, "co_review_version": "0.0.1"}
        (path / "meta.json").write_text(json.dumps(old))
        self.assertIn("0.0.1", self.launch("stop", "--route", "cli")["reason"])

    def test_an_abort_during_launch_wins(self):
        self.start(["crush"])
        self.executable(
            self.bin / "crush",
            f'#!/bin/sh\npython3 "$DRIVER" abort --run {self.run_id} --reason owner\n',
        )
        self.assertIn("aborted", self.launch("stop", "--route", "cli")["reason"])
        state = self.saved(self.run_id)
        self.assertEqual(
            (state["outcome"], state["abort_reason"]), ("aborted", "owner")
        )
        self.assertNotIn("launch", state["phases"])

    def test_an_abort_after_launch_has_finished_wins(self):
        self.start(["codex"])
        self.launch("ok", "--route", "cli")
        # The rerun only reads the live PR. The abort lands while it does.
        self.assertIn("launch", self.saved(self.run_id)["phases"])
        self.world(abort_during_view=self.run_id)
        self.assertIn("aborted", self.launch("stop")["reason"])


class CodexModelTests(LaunchCase):
    PIN, STRONG = "gpt-6.1-terra", "gpt-6.3-astra"
    BOTH = (PIN, STRONG)

    def setUp(self):
        super().setUp()
        self.serve(*self.BOTH)

    def serve(self, *models):
        listed = json.dumps({"models": [{"slug": m} for m in models]})
        self.executable(
            self.bin / "codex",
            f"#!/bin/sh\nif [ \"$1\" = debug ]; then echo '{listed}'; "
            "else echo --effort; fi\n",
        )

    def codex_of(self, *argv):
        reply = self.launch("ok", *argv)
        (entry,) = reply["launches"]
        return entry, reply

    def finished(self, entry):
        """codex's saved row, once `collect` has its review."""
        Path(entry["output"]).write_text("- c.py:1: x\nREVIEW_COMPLETE: FINDINGS\n")
        Path(entry["stamps"]).write_text("1\n2 exit=0\n")
        self.drive("collect", "--run", self.run_id, "--finished", "codex")
        rows = self.saved(self.run_id, "meta.json")["reviewers"]
        (row,) = [r for r in rows if r["name"] == "codex"]
        return row

    def test_the_label_chooses_and_the_choice_stands(self):
        self.start(["codex"])
        entry, reply = self.codex_of("--route", "cli", "--task-label", "architecture")
        self.assertIn(f'--model "{self.STRONG}" --effort high', entry["command"])
        self.assertEqual(reply["codex_model"], f"{self.STRONG}, architecture")
        self.assertEqual(self.codex_of("--task-label", "architecture")[0], entry)
        refused = self.launch("again", "--task-label", "standard-pr")
        self.assertIn("already chosen", refused["reason"])

        row = self.finished(entry)
        self.assertEqual(
            (row["model"], row["task_label"], row["model_reason"]),
            (self.STRONG, "architecture", "architecture"),
        )

    def test_without_a_profile_size_chooses_and_a_warning_says_so(self):
        self.start(["codex"])
        entry, reply = self.codex_of("--route", "cli")
        self.assertIn(f'--model "{self.PIN}" "', entry["command"])
        self.assertIn("no profile, small by size", reply["codex_model"])
        self.assertIn("no profile was given", "\n".join(reply["warnings"]))

    def test_a_command_line_that_cannot_run_it_reviews_with_the_pin(self):
        argv = ("--route", "cli", "--costly", "auth")
        self.serve(self.PIN)
        self.start(["codex"])
        entry, reply = self.codex_of(*argv)
        self.assertIn(f'--model "{self.PIN}" "', entry["command"])
        self.assertIn("does not list", "\n".join(reply["warnings"]))

        # Settings that approve only the ordinary command would have it refused.
        self.serve(*self.BOTH)
        skill = Path(__file__).resolve().parent.parent / "skills/co-review"
        rules = [
            line.strip().rstrip(",")
            for line in (skill / "reviewers/codex.md").read_text().splitlines()
            if line.startswith('"Bash(')
        ][:3]
        settings = self.home / ".claude/settings.json"
        listed = ", ".join(rules).replace("<NEUTRAL>", "$HOME/.claude/co-review-cwd")
        settings.write_text(f'{{"permissions": {{"allow": [{listed}]}}}}')
        self.start(["codex"])
        entry, reply = self.codex_of(*argv)
        self.assertIn(f'--model "{self.PIN}" "', entry["command"])
        self.assertIn("allow rule is missing from", "\n".join(reply["warnings"]))
        self.assertEqual(
            self.finished(entry)["model_reason"],
            f"costly: auth ({self.STRONG} not used: "
            "its allow rule is missing from your settings)",
        )

        # They are Claude Code's settings: a Codex lead does not run under them.
        self.codex()
        self.start(["codex"])
        entry, _ = self.codex_of(*argv)
        self.assertIn(f'--model "{self.STRONG}"', entry["command"])

    def test_a_host_without_it_reviews_with_the_pin(self):
        argv = ("--route", "t3", "--task-label", "long-horizon", "--catalog")
        self.start(["codex"])
        entry, reply = self.codex_of(*argv, self.catalog())
        self.assertEqual(entry["model"], self.PIN)
        self.assertIn(f"{self.STRONG} not used", "\n".join(reply["warnings"]))

        self.start(["codex"])
        entry, _ = self.codex_of(*argv, self.catalog(codex=self.BOTH))
        self.assertEqual(entry["model"], self.STRONG)
        self.assertEqual(entry["options"], {"reasoningEffort": "high"})
        self.stamp(entry)
        refusal = ("--rejected", "codex", "--catalog", self.catalog("new.json"))
        after, reply = self.codex_of(*refusal)
        self.assertEqual((after["model"], after["attempt"]), (self.PIN, 2))
        self.assertIn("the host refused it", "\n".join(reply["warnings"]))
        # The same report again takes nothing more back.
        self.assertEqual(self.codex_of(*refusal)[0], after)

    def test_a_host_without_high_effort_reviews_with_the_pin(self):
        argv = ("--route", "t3", "--task-label", "long-horizon", "--catalog")
        for efforts in (("low", "medium"), ()):
            with self.subTest(efforts=efforts):
                self.start(["codex"])
                listing = self.catalog(codex=self.BOTH, efforts=efforts)
                entry, reply = self.codex_of(*argv, listing)
                self.assertEqual(entry["model"], self.PIN)
                self.assertIn("at high effort", "\n".join(reply["warnings"]))

    def test_with_the_repo_codex_runs_it_whatever_the_host_offers(self):
        access = self.home / ".claude/co-review-repo-access.json"
        access.parent.mkdir(exist_ok=True)
        access.write_text(json.dumps({REPO: ["codex"]}))
        login = self.home / ".codex/auth.json"
        login.parent.mkdir(exist_ok=True)
        login.write_text("LOGIN")
        argv = ("--route", "t3", "--task-label", "architecture", "--catalog")
        for listing in (
            {"codex": (self.PIN,)},
            {"codex": self.BOTH, "efforts": ("low",)},
        ):
            with self.subTest(listing=listing):
                self.start(["codex", "agy"])
                reply = self.launch("ok", *argv, self.catalog(**listing))
                found = {e["reviewer"]: e for e in reply["launches"]}
                self.assertEqual(found["agy"]["how"], "host")
                self.assertIn("coreview-codex-access.py", found["codex"]["command"])
                self.assertIn(f'--model "{self.STRONG}"', found["codex"]["command"])
                self.assertEqual(reply["codex_model"], f"{self.STRONG}, architecture")

        # Refused by the harness, it goes to the host, which has only the pin.
        self.start(["codex"])
        self.codex_of(*argv, self.catalog())
        entry, reply = self.codex_of("--diff-only", "codex")
        self.assertEqual((entry["how"], entry["model"]), ("host", self.PIN))
        self.assertIn(f"{self.STRONG} not used", "\n".join(reply["warnings"]))

        # With no model for it on the host either, the round still ends, with a skip.
        neither = self.catalog("neither.json", codex=("gpt-6.2-sol",))
        for flags, answer in ((["--non-interactive"], "ok"), ([], "ask")):
            with self.subTest(flags=flags):
                self.start(["codex", "agy"], *flags)
                self.launch("ok", *argv, neither)
                self.launch(answer, "--diff-only", "codex")
                found, skips = self.launches(*([] if flags else ["--decline", "codex"]))
                self.assertEqual((list(found), list(skips)), (["agy"], ["codex"]))

        # A command line that cannot run it leaves the host its ordinary choice.
        self.serve(self.PIN)
        self.start(["codex"])
        entry, _ = self.codex_of(*argv, self.catalog())
        self.assertIn("coreview-codex-access.py", entry["command"])
        self.assertIn(f'--model "{self.PIN}"', entry["command"])

        # Signed out between the check and the dispatch, which gives the host the review.
        self.serve(*self.BOTH)
        fake = self.bin / "codex"
        once = f'if [ "$1" = login ]; then mkdir "{self.home}/asked"; exit; fi\n'
        self.executable(fake, fake.read_text().replace("\n", "\n" + once, 1))
        self.start(["codex"])
        entry, reply = self.codex_of(*argv, self.catalog())
        self.assertEqual((entry["how"], entry["model"]), ("host", self.PIN))
        self.assertIn("stopped being usable", "\n".join(reply["warnings"]))

    def test_a_named_model_runs_at_the_effort_the_host_has_and_a_warning_says_so(self):
        argv = ("--route", "t3", "--pin", f"codex={self.STRONG}", "--catalog")
        for efforts, said in (
            (("low", "medium"), "runs at medium effort"),
            ((), "effort is unverified"),
            (("medium", "high"), None),
        ):
            with self.subTest(efforts=efforts):
                self.start(["codex"])
                listing = self.catalog(codex=self.BOTH, efforts=efforts)
                entry, reply = self.codex_of(*argv, listing)
                self.assertEqual(entry["model"], self.STRONG)
                warnings = "\n".join(reply["warnings"])
                self.assertIn(said or "", warnings)
                self.assertEqual("effort" in warnings, bool(said))

    def test_a_refused_model_is_not_offered_again(self):
        self.start(["codex"])
        argv = ("--route", "t3", "--task-label", "long-horizon", "--catalog")
        self.stamp(self.codex_of(*argv, self.catalog(codex=self.BOTH))[0])
        other = "gpt-6.2-sol"
        listing = self.catalog("new.json", codex=(self.STRONG, other))
        reply = self.launch("ask", "--rejected", "codex", "--catalog", listing)
        self.assertIn(other, json.dumps(reply))
        self.assertNotIn(self.STRONG, json.dumps(reply["eligible"]))
        entry, reply = self.codex_of("--approve", f"codex={other}")
        self.assertEqual(entry["model"], other)
        self.assertTrue(reply["codex_model"].startswith(f"{other}, long-horizon"))

    def test_an_approved_replacement_stands_in_for_the_pin(self):
        other = "gpt-6.2-sol"
        host = {"instance": "h", "runnable": True, "models": [other]}
        self.start(["codex"])
        argv = ("--route", "editor", "--task-label", "architecture", "--catalog")
        self.launch("ask", *argv, self.file("host.json", host))
        entry, reply = self.codex_of("--approve", f"codex={other}")
        self.assertEqual((entry["model"], entry["requested_model"]), (other, self.PIN))
        self.assertIn(f"{self.STRONG} not used", "\n".join(reply["warnings"]))

    def test_a_custom_command_named_codex_gets_no_model(self):
        self.start([{"name": "codex", "command": "cat"}], "--allow-command", "cat")
        entry, reply = self.codex_of("--route", "cli", "--costly", "auth")
        self.assertIn("\ncat\n", entry["command"])
        self.assertNotIn("codex_model", reply)

    def test_a_codex_lead_is_told_the_effort(self):
        self.codex()
        self.start(["codex"])
        argv = ("--route", "codex", "--no-catalog", "--task-label", "architecture")
        entry, _ = self.codex_of(*argv)
        self.assertEqual(
            (entry["model"], entry["reasoning_effort"]), (self.STRONG, "high")
        )

    def test_a_named_model_or_cheap_single_turns_the_choice_off(self):
        demanding = ("--task-label", "architecture")
        self.start(["codex"], "--non-interactive", "--reviewer-set", "cheap-single")
        entry, reply = self.codex_of("--route", "cli", *demanding)
        self.assertEqual(reply["codex_model"], f"{self.PIN}, cheap-single")
        self.assertIn(f'"{self.PIN}"', entry["command"])

        self.start(["codex"], "--reviewer-model", f"codex={self.STRONG}")
        entry, reply = self.codex_of("--route", "cli", *demanding)
        self.assertIn(f'"{self.PIN}"', entry["command"])
        self.assertNotIn("codex_model", reply)


class HostLaunchTests(LaunchCase):
    def test_hosted_reviewers_get_a_model_and_a_prompt(self):
        self.start(["codex", "agy", "copilot", "grok"])
        self.assertIn("--catalog", self.launch("again", "--route", "t3")["next"])
        found, skips = self.launches("--catalog", self.catalog())
        self.assertEqual(
            (found["codex"]["model"], found["agy"]["model"], found["agy"]["options"]),
            ("gpt-6.1-terra", "gemini-4-hydrogen", {"thought_level": "high"}),
        )
        self.assertEqual(found["agy"]["provider_instance"], "antigravity")
        self.assertIn("Follow all pages", found["agy"]["prompt"])
        self.assertIn(
            f"co-review-child: run={self.run_id} reviewer=agy attempt=1",
            found["agy"]["prompt"].splitlines(),
        )
        self.assertEqual(sorted(skips), ["copilot", "grok"])
        self.assertEqual(self.recorded()[1], {"copilot": "skipped", "grok": "skipped"})

        # A refusal changes only its own reviewer's launch.
        self.stamp(found["codex"])
        after, skips = self.launches("--failed", "agy=provider_unavailable")
        self.assertIn("provider_unavailable", skips["agy"])
        self.assertTrue(after["codex"]["started"])
        # A stamp can outlive a launch that was interrupted before it began.
        self.assertIn("--failed codex=never_launched", after["codex"]["next"])
        Path(found["codex"]["output"]).write_text("review")
        self.launch("again", "--failed", "codex")
        self.assertEqual(self.recorded()[1]["agy"], "skipped")

    def test_a_codex_lead_gets_what_spawn_agent_needs(self):
        self.codex()
        self.start(["codex", "book"])
        argv = ("--route", "codex", "--no-catalog")
        found, skips = self.launches(*argv)
        self.assertEqual(skips, {"book": "agent type unavailable"})
        marker = self.marker_in(found["codex"])
        self.assertEqual(
            marker, f"co-review-child: run={self.run_id} reviewer=codex attempt=1"
        )
        self.assertIn("spawn_agent", self.launch("ok")["next"])
        # Another session cannot read what this one started. What nobody started keeps
        # its attempt.
        self.codex("another-lead")
        self.assertEqual(self.launches()[0]["codex"]["attempt"], 1)
        self.stamp(found["codex"])
        self.assertTrue(self.launches()[0]["codex"]["started"])
        self.codex()
        entry = self.launches()[0]["codex"]
        self.assertEqual(entry["attempt"], 2)
        self.marker_in(entry)

    def test_a_started_codex_child_is_not_explained_again(self):
        self.codex()
        custom = {"name": "mine", "command": "cat"}
        self.start(["codex", custom], "--allow-command", "cat")
        found, _ = self.launches("--route", "codex", "--no-catalog")
        self.stamp(found["codex"])
        reply = self.launch("ok")
        self.assertNotIn("started", reply["launches"][1])
        self.assertNotIn("spawn_agent", reply["next"])

    def test_a_codex_lead_launches_t3_children_as_before(self):
        self.codex()
        self.start(["codex"])
        catalog = json.loads(Path(self.catalog()).read_text())
        catalog["providers"][0]["models"][0]["options"] = [
            {"id": "reasoningEffort", "values": ["low", "medium"], "default": "low"},
            {
                "id": "serviceTier",
                "values": ["default", "priority"],
                "default": "priority",
            },
        ]
        listing = self.file("codex-options.json", catalog)
        entry = self.launches("--route", "t3", "--catalog", listing)[0]["codex"]
        self.assertEqual(
            entry.get("options"),
            {"reasoningEffort": "medium", "serviceTier": "default"},
        )
        self.assertNotIn("task_name", entry)
        self.assertTrue(entry["prompt"].endswith("reviewer=codex attempt=1"))

    def test_a_rejected_model_is_replaced_only_with_approval(self):
        self.start(["codex", "agy"])
        found, _ = self.launches("--route", "t3", "--catalog", self.catalog())
        self.stamp(found["codex"])
        self.assertIn("listing", self.launch("again", "--rejected", "codex")["reason"])
        fresh = self.catalog("fresh.json", codex=("gpt-6.2-sol",))
        reply = self.launch("ask", "--rejected", "codex", "--catalog", fresh)
        self.assertIn("gpt-6.2-sol", json.dumps(reply["eligible"]))
        after, _ = self.launches("--approve", "codex=gpt-6.2-sol")
        entry = after["codex"]
        self.assertEqual(
            (entry["model"], entry["requested_model"], entry["attempt"]),
            ("gpt-6.2-sol", "gpt-6.1-terra", 2),
        )
        self.assertIn("attempt=2", entry["prompt"])
        self.assertEqual(after["agy"], found["agy"])

        # The replacement is refused as well: that is the one retry.
        self.stamp(entry)
        _, skips = self.launches("--rejected", "codex", "--catalog", fresh)
        self.assertIn("also rejected", skips["codex"])

    def test_a_partial_listing_is_searched_before_the_owner_is_asked(self):
        self.start(["agy"])
        partial = json.loads(Path(self.catalog(agy=False)).read_text())
        partial["providers"][1]["omittedModels"] = 5
        listing = self.file("partial.json", partial)
        reply = self.launch("again", "--route", "t3", "--catalog", listing)
        self.assertIn("`gemini-4-hydrogen`", reply["next"])
        hit = self.catalog("hit.json")
        entry = self.launches("--searched", f"agy={hit}")[0]["agy"]
        self.assertEqual(entry["model"], "gemini-4-hydrogen")

        # The host refuses its own ID for the pin, and no longer lists it. Only the
        # search that authorized the launch says the two are one model.
        self.stamp(entry)
        fresh = self.catalog("fresh.json", agy=False)
        reply = self.launch("ask", "--rejected", "agy", "--catalog", fresh)
        self.assertIn("gemini-4-neon", json.dumps(reply["eligible"]))

    def test_a_declined_model_goes_on_without_the_reviewer(self):
        self.start(["codex", "agy"])
        listing = self.catalog(codex=("gpt-6.2-sol",))
        self.launch("ask", "--route", "t3", "--catalog", listing)
        found, skips = self.launches("--decline", "codex")
        self.assertEqual((list(found), list(skips)), (["agy"], ["codex"]))

    def test_cheap_single_falls_through_when_the_host_refuses(self):
        argv = ("--non-interactive", "--reviewer-set", "cheap-single")
        self.start(["codex", "agy"], *argv)
        found, skips = self.launches("--route", "t3", "--catalog", self.catalog())
        self.assertEqual((list(found), list(skips)), (["codex"], ["agy"]))
        found, skips = self.launches("--failed", "codex=provider_unavailable")
        self.assertEqual((list(found), list(skips)), (["agy"], ["codex"]))
        # Its earlier skip is on record, so its result has to replace that.
        self.assertEqual(found["agy"]["record_with"], "--replace")


class CollectCase(LaunchCase):
    """`collect`, with reviews left where the launched reviewers leave them."""

    AGENT = "a0123456789abcdef"

    def setUp(self):
        super().setUp()
        self.folder = self.home / ".claude" / "co-review-input"
        self.own = self.home / "own.md"
        self.own.write_text("- a.py:3: mine\n")
        self.executable(self.bin / "sleep", "#!/bin/sh\nexec /bin/sleep 1\n")

    @setup_step
    def begin(self, reviewers, *argv):
        """A launched round, late enough that an unrequested bot is not waited for."""
        self.start(reviewers, *argv)
        gate = ("--book", "GATE: pass agent=book") if "book" in reviewers else ()
        self.entries, _ = self.launches("--route", "cli", *gate)
        self.bot_time(500, step=300)

    def state_file(self):
        return self.folder / "record" / f"{self.run_id}.inputs" / "round.json"

    def bot_time(self, left, step=1):
        """Move the bot's deadline. A coarse `step` gives tests the same one, to replay."""
        state = json.loads(self.state_file().read_text())
        state["bot_deadline"] = int(time.time()) // step * step + left
        self.state_file().write_text(json.dumps(state))

    def bot(self, *reviewed, requested=True):
        """Say whether the bot was asked, and which commits it has reviewed."""
        login = "copilot-pull-request-reviewer"
        view = {
            **self.view,
            "reviewRequests": [{"login": "Copilot"}] if requested else [],
            "reviews": [
                {"author": {"login": login}, "commit": {"oid": sha}} for sha in reviewed
            ],
        }
        self.world(views=[view])

    def ran(self, name, output, stamps="100\n160 exit=0\n"):
        entry = self.entries[name]
        Path(entry["stamps"]).write_text(stamps)
        if output is not None:
            Path(entry["output"]).write_text(output)

    def transcript(self, prompt, reply, model="claude-x"):
        path = self.home / f".claude/projects/p/s/subagents/agent-{self.AGENT}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [
            {"type": "user", "message": {"content": prompt}},
            {
                "type": "assistant",
                "message": {
                    "id": "m",
                    **({"model": model} if model else {}),
                    "stop_reason": "end_turn",
                    "content": reply,
                },
            },
        ]
        for second, row in zip(("00", "42"), rows):
            row["timestamp"] = f"2001-01-01T00:00:{second}.500Z"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def collect(self, result, *argv, own=True, script=SCRIPT):
        own_review = ("--findings", str(self.own)) if own else ()
        argv = ("collect", "--run", self.run_id, *own_review, *argv)
        return self.answer(self.drive(*argv, script=script), result)

    def rows(self):
        meta = self.saved(self.run_id, "meta.json")
        return {row["name"]: row for row in meta["reviewers"]}

    def sections(self, reply):
        """The packet's sections, by the source the private mapping gives each."""
        packet = Path(reply["packet"]).read_text()
        found = dict(re.findall(r"^## (.+)\n\n((?:>.*\n)+)", packet, re.M))
        mapping = self.saved(self.run_id, "mapping.json")
        self.assertEqual(sorted(found), sorted(mapping))
        return {mapping[k].get("name", k): body for k, body in found.items()}, mapping


class CollectTests(CollectCase):
    BOT = "bot:copilot-pull-request-reviewer"

    def test_a_round_becomes_one_blind_packet(self):
        self.begin(["codex", "book"])
        verdict = "REVIEW_COMPLETE: FINDINGS"
        self.ran("codex", f"rubric\n- b.py:9: echoed\n</stdin>\n- c.py:1: x\n{verdict}")
        # No opening stamp: the host's own times fill in for it.
        self.transcript(
            self.entries["book"]["prompt"], f"- d.py:2: y\nRules read: ruby\n{verdict}"
        )
        old = "c" * 40
        self.bot(self.head, old)

        def said(login, body, **fields):
            return {"user": {"login": login}, "body": body, **fields}

        copilot = "copilot-pull-request-reviewer[bot]"
        self.world(
            reviews=[
                said(
                    copilot,
                    "<!-- v2 -->\nCopilot reviewed 3 out of 3 changed files.\nNew one.",
                    commit_id=self.head,
                ),
                said(copilot, "Old one.", commit_id=old),
                said("alice", "", commit_id=self.head, state="APPROVED"),
            ],
            inline=[
                said(
                    "Copilot",
                    "Inline.",
                    path="e.py",
                    line=None,
                    original_line=8,
                    commit_id=old,
                    original_commit_id=self.head,
                )
            ],
            comments=[
                said("alice", "What about\n## Reviewer A\n@Bob? Not @property."),
                said("bob", "Fine."),
                said("copilot-fan", "The Copilot custom instructions are stale."),
                said("bestdan-bot", "<!-- co-review-stamp v1 -->\nstamp"),
            ],
        )
        reply = self.collect(
            *("ok", "--started", "10", "--ended", "40"),
            *("--finished", "codex", "--finished", f"book={self.AGENT}"),
        )

        found, mapping = self.sections(reply)
        self.assertEqual(found["claude"], "> - a.py:3: mine\n")
        self.assertEqual(found["codex"], "> - c.py:1: x\n")
        self.assertEqual(found["book"], "> - d.py:2: y\n")
        self.assertIn("New one.", found[self.BOT])
        self.assertIn("e.py:8", found[self.BOT])
        self.assertNotIn("Old one.", found[self.BOT])
        packet = Path(reply["packet"]).read_text()
        self.assertIn("on an earlier commit:\n> Old one.", packet)
        (bob,) = (k for k, body in found.items() if "Fine." in body)
        self.assertIn(f"> ## Reviewer A\n> {bob}? Not @property.", packet)
        # Someone else's words stay whole, and are not taken for the bot's.
        fan = "The Copilot custom instructions are stale."
        self.assertEqual(packet.count(fan), 1)
        self.assertNotIn(fan, found[self.BOT])
        packet = packet.replace(fan, "")
        for hidden in ("alice", "codex", "copilot", "book", "ruby", "stamp", "echoed"):
            self.assertNotIn(hidden, packet.lower())
        kinds = [identity["kind"] for identity in mapping.values()]
        self.assertEqual((kinds.count("agent"), kinds.count("human")), (4, 4))
        rows = self.rows()
        self.assertEqual(
            {name: row.get("duration_s") for name, row in rows.items()},
            {"claude": 30, "codex": 60, "book": 42, self.BOT: None},
        )
        self.assertEqual(
            (rows["claude"]["model"], rows["book"]["model"]), ("m", "claude-x")
        )
        self.assertEqual(reply["reviewers"]["book"]["rules_read"], "ruby")
        self.assertEqual(reply["coverage"]["state"], "success")

        # What the next step is given has to work as it stands.
        child = reply["reconciler"]
        self.transcript(child["prompt"], "[]")
        line = shlex.split(child["record"].replace("ID", self.AGENT))
        self.answer(self.drive(*line[2:]), "ok")

        # Finished: the answer is saved, and nothing in it can change.
        self.world(fail=["pr view"])
        self.assertEqual(self.collect("ok", own=False), reply)
        self.own.write_text("- other\n")
        self.collect("again")
        self.assertIn("collect", self.launch("again")["reason"])
        proc = self.drive("next", "--run", self.run_id)
        self.assertIn(f"record --run {self.run_id}", self.answer(proc, "ok")["next"])

    def test_each_reviewer_is_settled_on_its_own(self):
        custom = [
            {"name": n, "command": "cat"} for n in ("late", "auth", "gone", "lock")
        ]
        self.start(["codex", "copilot", "crush", *custom])
        approve = [x for c in custom for x in ("--approve", c["name"])]
        self.entries, _ = self.launches("--route", "cli", *approve)
        self.bot_time(500)
        self.ran("codex", "- a.py:1: x", stamps="100\n")
        self.ran("copilot", "REVIEW_COMPLETE: PASS")
        self.ran("late", "- a.py:1: partial", stamps="100\n")
        self.ran("auth", "Error: not logged in")
        self.ran("lock", None, stamps="100\n100 exit=3\n")
        done = [
            x for n in ("codex", "copilot", "auth", "lock") for x in ("--finished", n)
        ]
        reply = self.collect("again", *done, "--timed-out", "late", own=False)
        self.assertEqual(sorted(reply["outstanding"]), ["claude", "codex", "gone"])
        self.assertIn("closing stamp", reply["outstanding"]["codex"])
        self.assertEqual(self.rows()["copilot"]["disposition"], "ran")

        self.collect("again", "--finished", "crush")  # `launch` skipped it
        self.collect("again", "--finished", "late")  # it is on record as timed out
        self.ran("codex", "- a.py:1: x")
        reply = self.collect("again", "--failed", "gone=refused", own=False)
        self.assertEqual(list(reply["outstanding"]), ["claude"])
        self.assertIn(f"collect --run {self.run_id} --findings FILE", reply["next"])
        reply = self.collect("ok")
        rows = {n: (r["disposition"], r.get("reason")) for n, r in self.rows().items()}
        self.assertEqual(rows["late"], ("timed-out", "still running at its deadline"))
        self.assertEqual(rows["gone"], ("failed", "refused"))
        self.assertEqual(rows["auth"][0], "failed")
        self.assertEqual(rows["lock"][0], "skipped")
        self.assertEqual(rows["crush"][0], "skipped")
        self.assertGreater(self.rows()["late"]["duration_s"], 0)
        self.assertEqual(
            (reply["coverage"]["failures"], sorted(reply["coverage"]["skipped"])),
            (["gone failed", "late timed-out"], ["auth", self.BOT, "crush", "lock"]),
        )
        self.assertEqual(
            sorted(self.sections(reply)[0]), ["claude", "codex", "copilot"]
        )

    def test_a_hosted_reviewer_is_recorded_with_its_route_and_actual_model(self):
        self.start(["agy"])
        argv = ("--route", "t3", "--catalog", self.catalog())
        entry = self.launches(*argv)[0]["agy"]
        self.bot_time(500)
        self.assertIn("CHILD_ID", str(self.collect("again", "--finished", "agy")))
        self.executable(self.bin / "t3", '#!/bin/sh\ncat "$HOME/thread.json"\n')
        thread = {"status": "completed", "activeRunId": None, "latestRunId": "r"}
        thread.update(
            createdAt="2001-01-01T00:00:00Z", updatedAt="2001-01-01T00:01:00Z"
        )
        said = (("user", entry["prompt"]), ("assistant", "REVIEW_COMPLETE: PASS"))
        messages = [{"role": r, "runId": "r", "text": t} for r, t in said]
        self.file("thread.json", {"thread": thread, "messages": messages})
        argv = ("--finished", "agy=thread:1", "--actual-model", "agy=other")
        reply = self.collect("ok", *argv)
        row = self.rows()["agy"]
        expected = {
            "disposition": "ran",
            "duration_s": 60,
            "route": "t3",
            "requested_model": entry["requested_model"],
            "dispatch_model": "gemini-4-hydrogen",
            "dispatch_options": {"thought_level": "high"},
            "model": "other",
        }
        self.assertEqual({key: row.get(key) for key in expected}, expected)
        self.assertEqual(self.sections(reply)[0]["agy"], "> No findings.\n")

    def begin_native(self):
        self.codex()
        self.start(["codex"])
        found, _ = self.launches("--route", "codex", "--no-catalog")
        self.bot_time(500)
        return found["codex"]

    def test_a_codex_sub_agent_is_collected(self):
        entry = self.begin_native()
        said = f"{self.marker_in(entry)}\n- c.py:1: x\nREVIEW_COMPLETE: FINDINGS"
        child = self.native(entry["task_name"], self.turn(said))
        reply = self.collect("ok", "--finished", f"codex={child}")
        self.assertEqual(self.sections(reply)[0]["codex"], "> - c.py:1: x\n")
        self.assertNotIn("co-review-child", Path(entry["output"]).read_text())
        row = self.rows()["codex"]
        self.assertEqual((row["model"], row["duration_s"]), ("gpt-x", 60))

    def test_a_refused_codex_sub_agent_gets_one_more_attempt(self):
        entry = self.begin_native()
        given = ("--finished", f"codex=/root/{entry['task_name']}")
        self.stamp(entry)
        self.native(entry["task_name"], self.turn(end=None))
        reply = self.collect("again", *given)
        self.assertIn("--stopped codex", reply["outstanding"]["codex"])
        self.assertNotIn("relaunch", reply)
        # Asked for its marker once. The request must not help a child that had
        # another's prompt.
        self.native(entry["task_name"], self.turn("REVIEW_COMPLETE: PASS"))
        reply = self.collect("again")
        self.assertNotIn("relaunch", reply)
        for word in ("co-review-child", "attempt=", "reviewer="):
            self.assertNotIn(word, json.dumps(reply))
        self.assertNotIn("codex", reply["outstanding"]["codex"])
        # The second time it is launched again.
        reply = self.collect("again")
        (spec,) = reply["relaunch"]
        self.assertEqual(spec["attempt"], 2)
        self.assertIn("attempt=2", self.marker_in(spec))
        self.assertFalse(Path(entry["stamps"]).exists())
        self.assertFalse(Path(entry["output"]).exists())
        self.assertEqual(self.launches()[0]["codex"]["prompt"], spec["prompt"])
        # The first child's ID again costs nothing.
        self.assertNotIn("relaunch", self.collect("again", *given))
        # The new one is asked once too, and then there is no third.
        child = self.native(spec["task_name"], self.turn("REVIEW_COMPLETE: PASS"))
        self.collect("again", "--finished", f"codex={child}")
        reply = self.collect("ok")
        self.assertEqual(reply["reviewers"]["codex"]["disposition"], "failed")
        self.assertIn("marker", reply["reviewers"]["codex"]["reason"])

    def test_a_codex_sub_agent_that_stopped_is_launched_again(self):
        entry = self.begin_native()
        child = self.native(entry["task_name"], self.turn(end=None))
        self.collect("again", "--finished", f"codex={child}")
        # As `next` words it: the same command, with the flag added.
        reply = self.collect(
            "again", "--finished", f"codex={child}", "--stopped", "codex"
        )
        self.assertEqual([spec["attempt"] for spec in reply["relaunch"]], [2])

    def test_stopped_is_said_of_one_turn_only(self):
        entry = self.begin_native()
        first = self.turn("REVIEW_COMPLETE: PASS")
        child = self.native(entry["task_name"], first)
        self.collect("again", "--finished", f"codex={child}", "--stopped", "codex")
        self.native(entry["task_name"], first, self.turn(number=2, end=None))
        reply = self.collect("again")
        self.assertNotIn("relaunch", reply)
        self.assertIn("wait_agent", reply["outstanding"]["codex"])

    def test_a_takeover_forgets_a_saved_reply(self):
        entry = self.begin_native()
        Path(entry["output"]).write_text("REVIEW_COMPLETE: PASS\n")
        self.codex("another-lead")
        spec = self.launches()[0]["codex"]
        self.assertEqual(spec["attempt"], 2)
        self.assertIn("attempt=2", spec["prompt"])
        self.assertNotIn("started", spec)

    def test_a_shortened_path_costs_no_attempt(self):
        entry = self.begin_native()
        child = self.native(
            entry["task_name"],
            self.turn(f"{self.marker_in(entry)}\nREVIEW_COMPLETE: PASS"),
        )
        short = f"codex=/{entry['task_name']}"
        self.assertNotIn("relaunch", self.collect("again", "--finished", short))
        reply = self.collect("ok", "--finished", f"codex={child}")
        self.assertEqual(reply["reviewers"]["codex"]["disposition"], "ran")

    def test_another_sessions_relaunch_does_not_count(self):
        entry = self.begin_native()
        child = self.native(entry["task_name"], self.turn("x"))
        self.codex("another-lead")
        reply = self.collect("again", "--finished", f"codex={child}")
        self.assertEqual(reply["relaunch"][0]["attempt"], 2)
        # Its own refusal still gets the one relaunch.
        name = reply["relaunch"][0]["task_name"]
        child = self.native(name, self.turn(end="turn_aborted"))
        reply = self.collect("again", "--finished", f"codex={child}")
        self.assertEqual(reply["relaunch"][0]["attempt"], 3)
        # A third session gets another attempt, but no second relaunch.
        self.codex("a-third-lead")
        spec = self.launches()[0]["codex"]
        self.assertEqual(spec["attempt"], 3)
        child = self.native(spec["task_name"], self.turn(end="turn_aborted"))
        reply = self.collect("ok", "--finished", f"codex={child}")
        self.assertEqual(reply["reviewers"]["codex"]["disposition"], "failed")

    def test_a_saved_reply_counts_when_its_stamp_was_refused(self):
        self.begin(["book"])
        self.bot_time(500)
        output = Path(self.entries["book"]["output"])
        output.write_text("- a.py:1: x\nREVIEW_COMPLETE: FINDINGS\n")
        reply = self.collect("ok", "--finished", "book")
        self.assertEqual(reply["reviewers"]["book"]["verdict"], "FINDINGS")
        row = self.rows()["book"]
        self.assertEqual((row["disposition"], row.get("duration_s")), ("ran", None))

    def test_the_bot_keeps_one_deadline(self):
        self.begin(["codex"], "--remote")
        self.bot("c" * 40)
        # One slice of the wait is cut to a second, to see it end before the deadline.
        short = self.home / "short.py"
        short.write_text(
            "import importlib.util as u, sys\n"
            f"spec = u.spec_from_file_location('r', {str(SCRIPT)!r})\n"
            "r = u.module_from_spec(spec); spec.loader.exec_module(r)\n"
            "r.WAIT_SLICE = 1\nsys.exit(r.main())\n"
        )
        before = self.saved(self.run_id)["bot_deadline"]
        reply = self.collect("again", script=short)
        self.assertIn("has not posted its review", reply["reason"])
        self.assertEqual(self.saved(self.run_id)["bot_deadline"], before)
        self.assertNotIn(self.BOT, self.rows())
        self.bot_time(1)
        # An earlier call was killed after it recorded the bot and before it saved.
        recorder = str(ROOT / "scripts" / "co-review-record-inputs.py")
        argv = ("reviewer", "--run-id", self.run_id, "--name", self.BOT)
        subprocess.run(
            [sys.executable, recorder, *argv, "--disposition", "ran"],
            env=self.env,
            check=True,
        )
        reply = self.collect("ok")
        self.assertEqual(reply["reviewers"][self.BOT]["disposition"], "timed-out")

    def test_prepare_sets_the_deadline_by_whether_anyone_attends(self):
        for flags, wait in (([], 900), (["--non-interactive"], 1200)):
            before = time.time()
            run = self.prepare("ok", "7", *flags)["run_id"]
            left = self.saved(run)["bot_deadline"] - before
            self.assertTrue(wait - 1 <= left <= wait + 60, left)


class CollectGuardTests(CollectCase):
    def test_a_pr_that_moved_during_the_reviews_ends_the_round(self):
        self.begin(["codex"], "--remote")
        self.world(views=[{**self.view, "baseRefOid": "c" * 40}])
        reply = self.collect("stop")
        self.assertIn("base-moved", reply["reason"])
        self.assertTrue(reply["status_posted"])
        self.assertEqual(self.posted()[-1][0], "failure")

    def test_an_interrupted_call_keeps_its_labels(self):
        self.begin(["codex"], "--remote")
        self.world(fail=["api repos/bestdan/demo/pulls/7/comments?per_page=100&page=1"])
        self.assertIn("502", self.collect("again")["reason"])
        # Stopped between the labels and the packet.
        self.world(fail=[], comments=[{"user": {"login": "claude"}, "body": "Hm."}])
        self.collect("ok")
        state = json.loads(self.state_file().read_text())
        del state["phases"]["collect"]
        self.state_file().write_text(json.dumps(state))
        before = self.saved(self.run_id, "mapping.json")
        late = [{"user": {"login": n}, "body": "Hm."} for n in ("claude", "zoe")]
        self.world(comments=late)
        self.collect("ok", own=False)
        after = self.saved(self.run_id, "mapping.json")
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(len(after), 3)

    def test_what_cannot_run_yet_says_so(self):
        self.start(["codex"])
        self.assertIn("launch", self.collect("again")["next"])
        self.launch("ok", "--route", "cli")
        lock = self.state_file().with_name(".collect.lock")
        with lock.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.assertIn("another `collect`", self.collect("again")["reason"])
        self.own.write_text("\n")
        self.assertIn("empty", self.collect("again")["reason"])
        run = ("collect", "--run", self.run_id)
        for argv in (
            ("--started", "1"),
            ("--started", "2", "--ended", "1"),
            ("--finished", "codex", "--timed-out", "codex"),
            ("--finished", "codex=../x"),
        ):
            self.assertEqual(self.drive(*run, *argv).returncode, 2)


class RecordCase(CollectCase):
    """A round whose reviews are collected and whose reconciler has replied."""

    def setUp(self):
        super().setUp()
        self.ledger = self.home / ".claude" / "co-review" / "findings.jsonl"

    @setup_step
    def begin_record(self):
        self.begin(["codex"])
        self.ran("codex", "- c.py:1: x\nREVIEW_COMPLETE: FINDINGS")
        self.prompt = self.collect("ok", "--finished", "codex")["reconciler"]["prompt"]
        self.transcript(self.prompt, self.verdicts("high", "wrong"))

    def verdicts(self, *grades):
        proof = {"high": "static", "medium": "static"}
        return json.dumps(
            [
                {
                    "verdict": grade,
                    "sources": ["Reviewer A"],
                    "file": "a.py",
                    "line": 3,
                    "issue": "i",
                    "recommended_fix": "f",
                    "rationale": "see a.py:3",
                    "evidence": proof.get(grade, "contradicted"),
                }
                for grade in grades
            ]
        )

    def record(self, result, *argv, child=None, script=SCRIPT):
        argv = ("record", "--run", self.run_id, "--child", child or self.AGENT, *argv)
        return self.answer(self.drive(*argv, script=script), result)

    def stamps(self):
        log = (self.home / "gh.log").read_text().splitlines()
        bodies = [body for _, body in map(json.loads, log) if body and "body" in body]
        return [body["body"] for body in bodies]

    def counted(self, reply):
        """Whether the baseline's counter takes this reply for a completed round."""
        counter = self.counter()
        line = f'python3 "{SCRIPT}" record --run {self.run_id} --child {self.AGENT}'
        call = counter.Call("id", line, json.dumps(reply), False, "")
        return counter.completed_runs(call) == {self.run_id}

    def ledger_rows(self):
        return [json.loads(line) for line in self.ledger.read_text().splitlines()]


class RecordTests(RecordCase):
    """`record`, from the reconciler's reply to the ledger, the stamp and the status."""

    def test_the_model_that_ran_is_the_one_reported(self):
        self.begin(["codex"])
        self.ran("codex", "- c.py:1: x\nREVIEW_COMPLETE: FINDINGS")
        argv = ("--finished", "codex", "--actual-model", "codex=gpt-other")
        prompt = self.collect("ok", *argv)["reconciler"]["prompt"]
        self.transcript(prompt, self.verdicts("high", "wrong"))
        said = "no profile, small by size (gpt-6.1-terra not used: replaced)"
        self.assertEqual(self.record("ok")["codex_model"], f"gpt-other, {said}")
        self.assertEqual(self.rows()["codex"]["model_reason"], said)

    def test_one_command_goes_from_verdicts_to_the_status(self):
        self.begin_record()
        reply = self.record("ok")
        self.assertTrue(self.counted(reply))
        summary = "claude ✅ · codex ✅ — 2 findings: 1 high, 0 medium, 1 skipped"
        self.assertEqual(reply["summary"], summary)
        (stamp,) = self.stamps()
        self.assertIn(summary, stamp)
        self.assertIn(f"head={self.head}", stamp)
        self.assertEqual(self.posted()[-1], ("success", "2 reviewers ran"))
        run, *findings = self.ledger_rows()
        self.assertEqual(run["run_id"], self.run_id)
        self.assertEqual(run["reconciler_model"], "claude-x")
        self.assertEqual(run["reconciled_at"], 978307242)
        self.assertEqual([f["verdict"] for f in findings], ["high", "wrong"])
        self.assertEqual(reply["tree"], "unchanged")
        self.assertEqual(len(json.loads(Path(reply["findings"]).read_text())), 2)
        self.assertIn("step 9", reply["next"])
        for key in ("repo", "pr", "url", "head_sha", "head_branch", "base_branch"):
            self.assertTrue(reply[key], key)

        # Finished: a rerun answers from the state file and writes nothing.
        posts = len(self.posted())
        self.world(fail=["pr view"])
        self.assertEqual(self.record("ok"), reply)
        self.assertEqual((len(self.posted()), len(self.stamps())), (posts, 1))
        self.assertEqual(len(self.ledger_rows()), 3)
        self.assertIn("already recorded", self.record("again", child="b1")["reason"])
        proc = self.drive("next", "--run", self.run_id)
        self.assertIn(f"record --run {self.run_id}", self.answer(proc, "ok")["next"])

    def test_the_hosts_model_is_used_only_when_the_reply_names_none(self):
        for said, recorded in (("claude-x", "claude-x"), (None, "host-model")):
            with self.subTest(said=said):
                self.begin_record()
                self.transcript(self.prompt, self.verdicts("high"), model=said)
                self.record("ok", "--model", "host-model")
                runs = [r for r in self.ledger_rows() if "reconciler_model" in r]
                self.assertEqual(runs[-1]["reconciler_model"], recorded)

    def test_a_failed_ledger_write_still_stamps_and_posts(self):
        self.begin_record()
        self.ledger.parent.mkdir(parents=True)
        self.ledger.mkdir()  # nothing can be appended to a folder
        reply = self.record("again")
        self.assertEqual(list(reply["failed"]), ["ledger"])
        self.assertFalse(self.counted(reply))
        self.assertIn("cannot write", reply["failed"]["ledger"])
        self.assertEqual(len(self.stamps()), 1)
        self.assertEqual(self.posted()[-1][0], "success")
        self.assertIn("step 9", reply["next"])

        # The published grades stand, whatever the child says now.
        self.transcript(self.prompt, self.verdicts("medium"))
        posts = len(self.posted())
        self.ledger.rmdir()
        # A fix has been pushed since: the round is not aborted for it.
        self.world(views=[{**self.view, "headRefOid": "c" * 40}])
        self.assertIn("stale PR head", self.record("again")["failed"]["ledger"])
        self.assertIsNone(self.saved(self.run_id)["outcome"])
        self.world(views=[self.view])
        self.assertEqual(self.record("ok")["verdicts"]["high"], 1)
        self.assertEqual((len(self.posted()), len(self.stamps())), (posts, 1))
        self.assertEqual(len(self.ledger_rows()), 3)

    def cut_off(self, word, code, why):
        """A driver whose one call naming `word` does its work and then ends badly."""
        cut = self.home / "cut.py"
        cut.write_text(
            "import importlib.util as u, sys\n"
            f"spec = u.spec_from_file_location('r', {str(SCRIPT)!r})\n"
            "r = u.module_from_spec(spec); spec.loader.exec_module(r)\n"
            "real = r.run\n"
            "def run(argv, timeout=300):\n"
            "    done = real(argv, timeout)\n"
            f"    cut = any(str(a).endswith({word!r}) for a in argv)\n"
            f"    return ({code}, b'', {why!r}) if cut else done\n"
            "r.run = run\n"
            "sys.exit(r.main())\n"
        )
        return cut

    def test_nothing_is_published_on_a_ledger_call_that_was_cut_off(self):
        self.begin_record()
        reply = self.record("again", script=self.cut_off("finish", 127, "timed out"))
        self.assertIn("timed out", reply["reason"])
        self.assertEqual((self.stamps(), self.posted()[-1][0]), ([], "pending"))
        # The ledger has these grades after all, so no others are taken.
        self.assertEqual(len(self.ledger_rows()), 3)
        self.transcript(self.prompt, self.verdicts("medium"))
        reply = self.record("ok")
        self.assertEqual(reply["verdicts"]["high"], 1)
        self.assertIn("duplicate", reply["written"]["ledger"])
        self.assertEqual(self.posted()[-1][0], "success")
        self.assertEqual(len(self.ledger_rows()), 3)

    def test_a_failed_stamp_does_not_hold_back_the_status(self):
        self.begin_record()
        self.world(fail_stamp=True)
        reply = self.record("again")
        self.assertEqual(list(reply["failed"]), ["stamp"])
        self.assertEqual(self.posted()[-1][0], "success")
        self.world(fail_stamp=False)
        self.record("ok")
        self.assertEqual(len(self.ledger_rows()), 3)

    def test_a_status_that_was_not_posted_is_the_only_write_made_again(self):
        self.begin_record()
        self.world(fail_status=True)
        failed = self.record("again")["failed"]
        self.assertEqual(list(failed), ["status"])
        self.assertIn("502", failed["status"])
        self.world(fail_status=False)
        killed = self.cut_off("co-review-status.py", -9, "")
        failed = self.record("again", script=killed)["failed"]
        self.assertEqual(failed, {"status": "co-review-status.py exited -9"})
        self.record("ok")
        self.assertEqual(self.posted()[-1][0], "success")
        self.assertEqual((len(self.stamps()), len(self.ledger_rows())), (1, 3))

    def test_a_pr_that_moves_after_the_stamp_gets_no_status(self):
        self.begin_record()
        self.world(move_on_stamp=True)
        reply = self.record("again")
        self.assertEqual(list(reply["failed"]), ["status"])
        self.assertIn("PR guard publish", reply["failed"]["status"])
        self.assertEqual(self.posted()[-1][0], "pending")
        self.assertIsNone(self.saved(self.run_id)["outcome"])

    def test_an_owner_who_gets_no_status_is_not_a_failure(self):
        self.begin_record()
        self.env["WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS"] = "someone-else"
        self.assertIn("skipped", self.record("ok")["written"]["status"])
        self.assertEqual(self.posted()[-1][0], "pending")

    def test_only_this_runs_own_whole_reply_is_recorded(self):
        self.begin_record()
        other = self.prompt.replace(self.run_id, RUN)
        for prompt, said, why in (
            (other, self.verdicts("high"), "launch prompt"),
            (self.prompt, "[{", "not valid"),
        ):
            self.transcript(prompt, said)
            self.assertIn(why, self.record("again")["reason"])
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.stamps(), [])
        # A corrected or relaunched child is still taken.
        self.transcript(self.prompt.replace("attempt=1", "attempt=2"), "[]")
        reply = self.record("ok", "--attempt", "2")
        self.assertIn("0 findings", reply["summary"])

    def begin_native_record(self):
        self.codex()
        self.begin(["codex"])
        self.ran("codex", "- c.py:1: x\nREVIEW_COMPLETE: FINDINGS")
        return self.collect("ok", "--finished", "codex")["reconciler"]

    def test_a_codex_reconciler_is_recorded_without_its_marker(self):
        spec = self.begin_native_record()
        self.assertNotIn("subagent_type", spec)
        said = f"{self.marker_in(spec)}\n{self.verdicts('high', 'wrong')}"
        child = self.native(spec["task_name"], self.turn(said))
        self.assertIn("2 findings", self.record("ok", child=child)["summary"])
        (row,) = [r for r in self.ledger_rows() if "reconciler_model" in r]
        self.assertEqual(row["reconciler_model"], "gpt-x")

    def test_a_t3_reconciler_can_repeat_the_marker_too(self):
        spec = self.begin_native_record()
        self.executable(self.bin / "t3", '#!/bin/sh\ncat "$HOME/thread.json"\n')
        thread = {"status": "completed", "activeRunId": None, "latestRunId": "r"}
        reply = f"{self.marker_in(spec)}\n\n{self.verdicts('high')}"
        said = (("user", spec["prompt"]), ("assistant", reply))
        messages = [{"role": r, "runId": "r", "text": t} for r, t in said]
        self.file("thread.json", {"thread": thread, "messages": messages})
        self.record("ok", child="thread:1")

    def test_a_refused_codex_reconciler_gets_one_more_attempt(self):
        spec = self.begin_native_record()
        other = self.marker_in(spec).replace("role=reconciler", "reviewer=codex")
        turn = self.turn(f"{other}\n{self.verdicts('high')}")
        child = self.native(spec["task_name"], turn)
        reply = self.record("again", child=child)
        self.assertIn("another prompt", reply["reason"])
        again = reply["relaunch"]
        self.assertIn("role=reconciler attempt=2", self.marker_in(again))
        self.assertIn("--attempt 2", again["record"])
        # A lost answer can be read again.
        saved = self.collect("ok", own=False)["reconciler"]
        self.assertEqual(saved, again)
        child = self.native(again["task_name"], self.turn(end=None))
        self.assertIn("--stopped", self.record("again", child=child)["next"])
        reply = self.record("again", "--stopped", child=child)
        self.assertNotIn("relaunch", reply)
        self.assertIn("incomplete", reply["next"])
        self.assertFalse(self.ledger.exists())
        # A new session gets a child of its own.
        self.codex("another-lead")
        self.assertEqual(self.collect("ok", own=False)["reconciler"]["attempt"], 3)

    def test_grades_can_change_until_the_ledger_is_tried(self):
        self.begin_record()
        self.world(fail=["pr view"])
        self.assertIn("could not read", self.record("again")["reason"])
        self.world(fail=[])
        self.transcript(self.prompt, self.verdicts("medium"))
        self.assertEqual(self.record("ok")["verdicts"]["medium"], 1)

    def test_a_pr_that_moved_ends_the_round_with_nothing_recorded(self):
        self.begin_record()
        self.world(views=[{**self.view, "baseRefName": "other"}])
        self.assertIn("base-branch-moved", self.record("stop")["reason"])
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.stamps(), [])

    def test_a_tree_that_changed_is_reported_and_does_not_end_the_round(self):
        self.begin_record()
        (self.repo / "new.txt").write_text("x\n")
        reply = self.record("ok")
        self.assertEqual(reply["tree"], "changed")
        self.assertIn("`tree`", reply["next"])

    def test_thin_coverage_is_recorded_and_posts_failure(self):
        self.begin(["codex"], "--remote")
        prompt = self.collect("ok")["reconciler"]["prompt"]
        self.transcript(prompt, "[]")
        self.record("ok")
        self.assertEqual(self.posted()[-1][0], "failure")

    def test_what_cannot_be_recorded_yet_says_so(self):
        self.begin(["codex"])
        self.assertIn("collect", self.record("again")["next"])
        run = ("record", "--run", self.run_id, "--child")
        for argv in ((*run, "../x"), (*run, self.AGENT, "--attempt", "0"), run[:-1]):
            self.assertEqual(self.drive(*argv).returncode, 2)


class CloseCase(RecordCase):
    """A graded round, with one high finding and one that is wrong."""

    @setup_step
    def setUp(self):
        super().setUp()
        self.begin_record()
        self.record("ok")
        self.decided_file = self.home / "decisions.json"

    def decide(self, high="fixed", decoration="non-blocking", **changes):
        """Write the decisions, with the high finding's disposition."""
        decided = {
            "findings": [
                {"verdict": "high", "disposition": high, "decoration": decoration},
                {
                    "verdict": "wrong",
                    "disposition": "dropped",
                    "decoration": "non-blocking",
                },
            ],
            "recommendation": "no further round",
            "consult_calls": [],
            "verification_open": 0,
            **({"applied_behavioural": 0} if high == "fixed" else {}),
            **changes,
        }
        self.decided_file.write_text(json.dumps(decided))
        return ("--decisions", str(self.decided_file))

    def phase(self, name, result, *argv):
        return self.answer(self.drive(name, "--run", self.run_id, *argv), result)

    def live(self, head=None, **changes):
        self.world(views=[{**self.view, "headRefOid": head or self.head, **changes}])

    def commit(self):
        (self.repo / "a.py").write_text("fixed = True\n")
        self.git("add", "a.py")
        self.git("commit", "-q", "-m", "Apply co-review fixes")
        return self.git("rev-parse", "HEAD")

    @setup_step
    def pushed(self):
        """A fix commit that `push` passed and the PR now has."""
        self.phase("fix-check", "ok", *self.decide())
        fix = self.commit()
        self.phase("push", "ok")
        self.live(fix)
        return fix

    def merge(self, *paths):
        """Make `main` on the remote, squash-merged, with these files of the fix."""
        remote = self.home / "remote.git"
        self.git("init", "-q", "--bare", str(remote))
        self.git("switch", "-q", "-c", "base", self.head)
        if paths:
            self.git("checkout", "-q", "topic", "--", *paths)
            self.git("commit", "-q", "-m", "squashed")
        self.git("push", "-q", str(remote), "HEAD:refs/heads/main")
        self.git("switch", "-q", "topic")
        git = shutil.which("git")
        # The remote keeps its GitHub URL, which the guards read. Only a fetch, which
        # would need the network, is sent to the local copy.
        self.executable(
            self.bin / "git",
            f'#!/bin/sh\n[ "$1" = fetch ] && exec {git} '
            f'-c "url.{remote}.insteadOf=https://github.com/{REPO}.git" "$@"\n'
            f'exec {git} "$@"\n',
        )

    def outcome(self):
        return self.saved(self.run_id)["outcome"]


class CloseTests(CloseCase):
    def test_a_round_with_a_fix_runs_to_its_end_on_the_driver(self):
        reply = self.phase("fix-check", "ok", *self.decide())
        self.assertEqual((reply["verdict"], reply["edit"]), ("pass", True))
        self.assertEqual(reply["target"]["remote"], "origin")
        (self.repo / "a.py").write_text("fixed = True\n")
        reply = self.phase("fix-check", "ok", "--with-edits")
        self.assertIn("?? a.py", reply["changes"])
        self.assertIn(self.head, reply["next"])

        self.assertIn("not committed", self.phase("push", "again")["reason"])
        fix = self.commit()
        reply = self.phase("push", "ok")
        self.assertEqual(reply["fix_commit"], fix)
        self.assertEqual(
            shlex.split(reply["push"]),
            [
                *("git", "push", "--no-follow-tags"),
                f"--force-with-lease=refs/heads/topic:{self.head}",
                *("--", "origin", f"{fix}:refs/heads/topic"),
            ],
        )
        self.assertIn(reply["push"], reply["next"])
        self.assertNotIn("$", reply["next"])
        self.assertIn(fix, self.phase("close", "again", *self.decide())["reason"])

        self.live(fix)
        reply = self.phase("close", "ok")
        self.assertEqual(reply["written"]["carry"].split()[1], "carried")
        reviewed, carried = self.stamps()[1:]
        self.assertIn(f"head={self.head}", reviewed)
        self.assertIn("co-review-evidence", reviewed)
        self.assertIn(f"head={fix}", carried)
        state, why = self.posted()[-1]
        self.assertEqual((state, why[:12]), ("success", "carried from"))
        self.assertIn("land-pr-shadow.sh", reply["next"])
        self.assertEqual(len(self.ledger_rows()), 3)
        self.assertEqual(self.outcome(), "completed")

        # The round has ended: `close` says so again, and nothing else runs.
        self.assertEqual(self.phase("close", "ok"), reply)
        self.phase("close", "again", "--declined")
        self.assertIn("ended", self.phase("push", "stop")["reason"])
        self.assertIn("ended", self.phase("abort", "ok", "--reason", "x")["reason"])
        self.assertIn("Nothing", self.phase("next", "ok")["next"])
        self.assertEqual((len(self.stamps()), self.outcome()), (3, "completed"))
        self.phase("close", "ok", *self.decide())
        reply = self.phase("close", "again", *self.decide(verification_open=1))
        self.assertIn("other decisions", reply["reason"])

    def test_a_round_with_nothing_to_fix_skips_the_checkout(self):
        (self.repo / "mine.txt").write_text("the user's own work\n")
        decided = self.decide("deferred")
        reply = self.phase("fix-check", "ok", *decided)
        self.assertEqual(
            (reply["verdict"], reply["edit"]), ("pass with suggestions", False)
        )
        reply = self.phase("close", "ok", *decided)
        self.assertIn("no fix commit", reply["written"]["carry"])
        self.assertEqual(len(self.stamps()), 2)
        self.assertEqual(self.outcome(), "completed")

    def test_a_round_that_wants_another_is_not_carried(self):
        self.pushed()
        reply = self.phase("close", "ok", *self.decide(recommendation="another round"))
        self.assertIn("refused", reply["written"]["carry"])
        self.assertEqual(len(self.stamps()), 2)
        self.assertEqual(self.posted()[-1][1], "2 reviewers ran")

    def test_a_declined_round_publishes_nothing(self):
        self.pushed()
        reply = self.phase("close", "ok", "--declined")
        self.assertNotIn("land-pr-shadow.sh", reply["next"])
        self.assertEqual((len(self.stamps()), self.outcome()), (1, "declined"))
        self.phase("close", "ok", "--declined")
        reply = self.phase("close", "again", *self.decide())
        self.assertIn("was declined", reply["reason"])

    def test_changed_decisions_do_not_hide_published_evidence(self):
        self.pushed()
        self.world(fail_status=True)
        self.phase("close", "again", *self.decide())
        self.world(fail_stamp=True)
        self.phase("close", "again", *self.decide(verification_open=1))
        reply = self.phase("close", "again", "--declined")
        self.assertIn("already on the PR", reply["reason"])

    def test_a_round_whose_stamp_failed_can_still_be_declined(self):
        self.pushed()
        self.world(fail_stamp=True)
        self.phase("close", "again", *self.decide())
        self.assertIn(
            "Nothing was published", self.phase("close", "ok", "--declined")["next"]
        )
        self.assertEqual(self.outcome(), "declined")

    def test_an_unattended_round_gets_no_shadow_landing(self):
        state = self.saved(self.run_id)
        state["args"]["interactive"] = False
        self.state_file().write_text(json.dumps(state))
        reply = self.phase("close", "ok", *self.decide("deferred"))
        self.assertNotIn("land-pr-shadow.sh", reply["next"])

    def test_a_write_that_failed_is_the_only_one_made_again(self):
        self.pushed()
        self.world(fail_stamp=True)
        reply = self.phase("close", "again", *self.decide())
        self.assertEqual(list(reply["failed"]), ["stamp"])
        self.world(fail_stamp=False, fail_status=True)
        reply = self.phase("close", "again")
        self.assertEqual(list(reply["failed"]), ["carry"])
        self.assertIn("502", reply["failed"]["carry"])
        self.assertNotIn("land-pr-shadow.sh", reply["next"])
        reply = self.phase("close", "again", "--declined")
        self.assertIn("already on the PR", reply["reason"])
        self.assertIsNone(self.outcome())
        self.assertIn("close --run", self.phase("next", "ok")["next"])
        stamps = len(self.stamps())
        self.world(fail_status=False)
        self.phase("close", "ok")
        # Only the carry's own stamp, and not the reviewed head's.
        self.assertEqual(len(self.stamps()), stamps + 1)
        self.assertEqual(self.outcome(), "completed")

    def test_decisions_that_do_not_fit_the_round_are_refused(self):
        self.assertIn("no decisions", self.phase("close", "again")["reason"])
        good = json.loads(Path(self.decide("deferred")[1]).read_text())
        for changes, why in (
            ({"findings": good["findings"][:1]}, '["high", "wrong"]'),
            ({"recommendation": "maybe"}, "`recommendation`"),
            ({"verification_open": True}, "`verification_open`"),
            ({"consult_calls": None}, "`consult_calls`"),
            ({"consult_calls": [{"confidence": 1}]}, "consult call"),
            ({"typo": 1}, "unknown key typo"),
            ({"applied_behavioural": 1}, "must be 0"),
        ):
            with self.subTest(why=why):
                reply = self.phase(
                    "close", "again", *self.decide("deferred", **changes)
                )
                self.assertIn(why, reply["reason"])
        self.assertIn(
            "no fix commit", self.phase("close", "again", *self.decide())["reason"]
        )
        self.assertEqual((len(self.stamps()), self.outcome()), (1, None))
        self.pushed()
        reply = self.phase("close", "again", *self.decide("deferred"))
        self.assertIn("no finding is marked", reply["reason"])
        self.assertIn("applied_behavioural", reply["reason"])


class FixGuardTests(CloseCase):
    def test_sandbox_files_are_named_and_end_nothing(self):
        self.phase("fix-check", "ok", *self.decide())
        for name in ("fix-check", "push"):
            if name == "push":
                (self.repo / ".bashrc").unlink()
                (self.repo / "real.txt").unlink()
                self.commit()
            (self.repo / ".bashrc").touch()
            (self.repo / "real.txt").write_text("x")
            with self.subTest(phase=name):
                reply = self.phase(name, "again")
                self.assertIn("Untracked and empty: .bashrc. ", reply["next"])
                self.assertIn("?? real.txt", reply["next"])
                self.assertIn("Never stage or delete", reply["next"])
                self.assertIn("is still there then is real", reply["next"])
        self.assertIsNone(self.outcome())
        (self.repo / ".bashrc").unlink()
        self.assertNotIn("sandbox", self.phase("push", "again")["next"])

    def test_nowhere_to_push_leaves_a_round_that_can_close(self):
        self.git("config", "branch.topic.remote", "origin")
        self.git("config", "branch.topic.merge", "refs/heads/other")
        reply = self.phase("fix-check", "again", *self.decide())
        self.assertIn("wrong-upstream", reply["reason"])
        self.assertEqual(reply["verdict"], "pass")
        self.phase("close", "ok", *self.decide("deferred"))

    def test_the_fix_must_be_one_commit_on_the_reviewed_head(self):
        self.commit()
        self.assertIn("fix-check", self.phase("push", "again")["reason"])
        self.git("reset", "-q", "--hard", self.head)
        self.phase("fix-check", "ok")
        self.commit()
        self.git("commit", "-q", "--allow-empty", "-m", "second")
        self.assertIn("unexpected-fix", self.phase("push", "again")["reason"])
        self.assertIn("push --run", self.phase("fix-check", "again")["next"])

    def test_a_check_after_the_push_does_not_end_the_round(self):
        fix = self.pushed()
        for name in ("push", "fix-check"):
            self.assertEqual(self.phase(name, "ok")["fix_commit"], fix)
        self.phase("close", "ok", *self.decide())

    def test_a_fix_withdrawn_before_the_push_leaves_a_round_that_can_close(self):
        self.phase("fix-check", "ok", *self.decide())
        self.commit()
        self.phase("push", "ok")
        # This saves decisions that count on the fix.
        self.phase("close", "again", *self.decide())
        self.git("reset", "-q", "--hard", self.head)
        reply = self.phase("close", "again", *self.decide("deferred"))
        self.assertIn("fix-check --run", reply["reason"])
        self.phase("fix-check", "ok")
        self.assertIn("no decisions", self.phase("close", "again")["reason"])
        reply = self.phase("close", "ok", *self.decide("deferred"))
        self.assertNotIn("fix_commit", reply)
        self.assertEqual(len(self.stamps()), 2)

    def test_a_withdrawn_fix_is_forgotten_when_nothing_is_left_to_fix(self):
        self.phase("fix-check", "ok", *self.decide())
        self.commit()
        self.phase("push", "ok")
        self.git("reset", "-q", "--hard", self.head)
        reply = self.phase("fix-check", "ok", *self.decide("deferred"))
        self.assertFalse(reply["edit"])
        self.phase("close", "ok", *self.decide("deferred"))

    def test_a_late_first_fix_needs_new_decisions(self):
        self.world(fail_stamp=True)
        self.phase("close", "again", *self.decide("deferred"))
        self.world(fail_stamp=False)
        self.pushed()
        self.assertIn("no decisions", self.phase("close", "again")["reason"])
        self.phase("close", "ok", *self.decide())

    def test_evidence_outlives_a_fix_taken_back_from_the_pr(self):
        self.pushed()
        self.world(fail_status=True)
        self.phase("close", "again", *self.decide())
        self.git("reset", "-q", "--hard", self.head)
        self.live()
        self.phase("fix-check", "ok")
        reply = self.phase("close", "again", "--declined")
        self.assertIn("already on the PR", reply["reason"])

    def test_a_real_file_is_not_called_empty_from_a_subfolder(self):
        (self.repo / ".env").write_text("x")
        below = self.repo / "below"
        below.mkdir()
        done = self.drive("fix-check", "--run", self.run_id, cwd=below)
        reply = self.answer(done, "again")
        self.assertIn("?? .env", reply["next"])
        self.assertNotIn("sandbox", reply["next"])

    def test_a_folder_is_not_taken_for_a_sandbox_file(self):
        nested = self.repo / ".nested"
        nested.mkdir()
        self.git("init", "-q", str(nested))
        reply = self.phase("fix-check", "again")
        self.assertIn(".nested/", reply["next"])
        self.assertNotIn("sandbox", reply["next"])

    def test_a_pr_that_moved_ends_the_round(self):
        self.live("c" * 40)
        self.assertIn("head-moved", self.phase("fix-check", "stop")["reason"])
        self.assertEqual(self.outcome(), "aborted")

    def test_grades_come_first(self):
        self.begin(["codex"])
        for name in ("fix-check", "push", "close"):
            self.assertIn("record", self.phase(name, "again")["reason"])


class TestReviewCase(CloseCase):
    """A closed round in a repository whose base branch has a test-review.md."""

    # The stand-in for a repository's own command. It needs no result where `tests` is
    # as it was, and it says what the result says.
    JUDGE = """
    import os, pathlib, sys
    given = {k[12:]: v for k, v in os.environ.items() if k.startswith("TEST_REVIEW_")}
    print(sorted(given), "TOKEN" if "GITHUB_TOKEN" in os.environ else "clean")
    if pathlib.Path("same").exists():
        sys.exit(0)
    try:
        said = pathlib.Path(given["RESULT"]).read_text()
    except OSError:
        assert given["CHECK_LOST_CHECKS"] == "pending", given
        sys.exit("broken" if pathlib.Path("broken").exists() else 2)
    saved = pathlib.Path(given["FILES"], "lost", "lost.json").read_text()
    assert saved == given["CHECK_LOST_CHECKS"] == "failure", (saved, given)
    sys.exit(int(said.split()[0]))
    """

    RULES = (
        "---\nchecks:\n  - lost-checks\nartifacts:\n  - lost\nsetup: touch ready\n"
        "judge: python3 judge.py\n---\n\nHunt for lost checks.\n"
    )

    def setUp(self):
        super().setUp()
        self.env["GITHUB_TOKEN"] = "secret"
        self.env["TMPDIR"] = str(self.home)
        remote = self.home / "remote.git"
        self.git("init", "-q", "--bare", "-b", "main", str(remote))
        self.git("switch", "-q", "-c", "base")
        (self.repo / ".github").mkdir()
        (self.repo / ".github/test-review.md").write_text(self.RULES)
        self.git("add", ".github")
        self.git("commit", "-q", "-m", "rules")
        self.git("push", "-q", str(remote), "HEAD:refs/heads/main")
        self.git("switch", "-q", "topic")
        git = shutil.which("git")
        # Only what would need the network is sent to the local copy.
        self.executable(
            self.bin / "git",
            f'#!/bin/sh\ncase "$1" in fetch|ls-remote) exec {git} -c '
            f'"url.{remote}.insteadOf=https://github.com/{REPO}.git" "$@";; esac\n'
            f'exec {git} "$@"\n',
        )
        self.world(rules="there")
        with zipfile.ZipFile(self.home / "artifact.zip", "w") as packed:
            # A ZipInfo has a fixed date, so that `end` can be replayed.
            packed.writestr(zipfile.ZipInfo("lost.json"), "failure")
        # The driver with its waits cut short.
        self.quick = self.home / "quick.py"
        self.quick.write_text(
            "import importlib.util as u, sys\n"
            f"spec = u.spec_from_file_location('r', {str(SCRIPT)!r})\n"
            "r = u.module_from_spec(spec); spec.loader.exec_module(r)\n"
            "r.CHECK_POLL, r.CHECK_GRACE, r.WAIT_SLICE = 0.1, 0, 1\n"
            "sys.exit(r.main())\n"
        )

    def finished(self, status="completed", conclusion="failure"):
        url = "https://github.com/bestdan/demo/actions/runs/5/job/9"
        old = {"id": 1, "name": "lost-checks", "status": "completed"}
        new = {"id": 2, "name": "lost-checks", "status": status, "details_url": url}
        rows = [{**new, "conclusion": conclusion}, {**old, "conclusion": "success"}]
        saved = {"id": 3, "expired": False, "name": "lost", "size_in_bytes": 9}
        self.world(checks=rows, artifacts=[saved], busy=status != "completed")

    @setup_step
    def end(self, *files, **decided):
        """Close the round with a fix that holds the judge, and these files."""
        self.phase("fix-check", "ok", *self.decide(**decided))
        (self.repo / "judge.py").write_text(textwrap.dedent(self.JUDGE))
        for name in ("a.py", *files):
            (self.repo / name).write_text("x = 1\n")
        self.git("add", "judge.py", "a.py", *files)
        self.git("commit", "-q", "-m", "Apply co-review fixes")
        self.fix = self.git("rev-parse", "HEAD")
        self.phase("push", "ok")
        self.live(self.fix)
        return self.phase("close", "ok", *self.decide(**decided))

    def phase_answer(self, result, *argv):
        argv = ("test-review", "--run", self.run_id, *argv)
        return self.answer(self.drive(*argv, script=self.quick), result)

    def step(self, reply, verb):
        """Run the helper's line that `next` gives, and return its exit code."""
        (line,) = re.findall(rf'python3 "[^"]+" {verb} --work \S+', reply["next"])
        self.work = Path(line.split()[-1])
        done = subprocess.run(
            ["bash", "-c", line], cwd=self.home, env=self.env, capture_output=True
        )
        return done.returncode

    def begin_review(self, *files):
        """Up to the reviewing agent's launch."""
        self.end(*files)
        self.finished()
        self.assertEqual(self.step(self.phase_answer("again"), "start"), 0)
        return self.phase_answer("again")

    def draft(self, *argv, says="0 fine"):
        """An agent reviews before the checks have ended, up to its end."""
        self.assertEqual(self.step(self.phase_answer("again", *argv), "start"), 0)
        reply = self.phase_answer("again", *argv)
        self.assertIn("did not end yet", (self.work / "prompt.md").read_text())
        (self.work / "result").write_text(says)
        return reply

    def hand_over_line(self):
        """The command that the prompt gives the agent for the end of its work."""
        return (self.work / "prompt.md").read_text()

    def judged(self, result, code):
        """The agent writes `result`, and the command judges it."""
        (self.work / "result").write_text(result)
        self.assertEqual(
            self.step(self.phase_answer("again", "--reviewed"), "check"), code
        )

    def comments(self):
        return json.loads((self.home / "world.json").read_text())["comments"]

    def assert_not_done(self, reply, why):
        self.assertEqual(reply["state"], "not done")
        self.assertIn(why, reply["reason"])
        self.assertIn("not a pass", reply["next"])
        self.assertEqual(self.comments(), [])
        # The round itself stands as `close` left it.
        self.assertEqual(self.outcome(), "completed")
        self.assertEqual(self.posted()[-1][0], "success")
        self.assertEqual(list(self.home.glob("co-review-tests-*")), [])


class TestReviewTests(TestReviewCase):
    def test_a_review_of_the_fix_commit_is_posted(self):
        reply = self.end()
        self.assertIn("test-review --run", reply["next"])
        self.assertNotIn("land-pr-shadow", reply["next"])
        self.finished()
        reply = self.phase_answer("again")
        self.assertEqual(self.step(reply, "start"), 0)
        # What the repository's commands leave in the folder does not steer the driver.
        plan = json.loads((self.work / "plan.json").read_text())
        (self.work / "plan.json").write_text(json.dumps({**plan, "commit": "f" * 40}))
        warned = {"needed": True, "warnings": ["`setup` failed in the old copy"]}
        (self.work / "out/start.json").write_text(json.dumps(warned))
        reply = self.phase_answer("again")
        prompt = (self.work / "prompt.md").read_text()
        problems = self.work / "files/setup-problems.txt"
        self.assertIn("in the old copy", problems.read_text())
        self.assertIn(str(problems), prompt)
        self.assertIn(str(self.work / "prompt.md"), reply["next"])
        self.assertIn(self.fix, prompt)
        self.assertNotIn("Apply co-review fixes", prompt)
        self.assertIn("lost-checks` ended with failure", prompt)
        rules = (self.work / "rules.md").read_text()
        self.assertEqual(rules, self.RULES)
        for name, holds in (("old", False), ("new", True), ("judge", True)):
            self.assertEqual((self.work / name / "judge.py").exists(), holds)
            self.assertTrue((self.work / name / "ready").exists())
        self.assertTrue((self.work / "base/.github/test-review.md").exists())
        # Someone else can write the marker first.
        mark = f"<!-- co-review:test-review v1 commit={self.fix} base=main "
        fake = {"body": f"{mark}run={self.run_id} -->\nfine", "html_url": "x"}
        self.world(comments=[fake])
        # The agent's own changes do not reach the copy that judges.
        (self.work / "new/judge.py").write_text("raise SystemExit(0)")

        said = "1 sound\n```\nnot a fence\n```"
        self.judged(said, 1)
        reply = self.phase_answer("ok")
        self.assertEqual((reply["state"], reply["passes"]), ("posted", False))
        self.assertIn("does not pass yet", reply["summary"])
        self.assertRegex(reply["summary"], r"review \d+m \d+s · waited \d+m \d+s for")
        self.assertIn("land-pr-shadow", reply["next"])
        self.assertIn("'BASE'", Path(reply["output"]).read_text())
        self.assertIn("clean", Path(reply["output"]).read_text())
        _, comment = self.comments()
        self.assertTrue(comment["body"].startswith(f"{mark}run="))
        self.assertIn(f"\n````\n{said}\n````\n", comment["body"])
        self.assertFalse(self.work.exists())
        # Asked again, it answers the same and posts nothing more.
        self.assertEqual(self.phase_answer("ok"), reply)
        self.assertEqual(len(self.comments()), 2)

    def test_rules_only_on_the_pull_request_are_not_used(self):
        self.world(rules="404")
        reply = self.end()
        self.assertIn("not applicable", reply["test_review"])
        self.assertNotIn("test-review --run", reply["next"])
        self.assertIn("land-pr-shadow", reply["next"])
        # The phase itself reads the base branch too, and not the checkout.
        self.git("push", "-q", "-f", str(self.home / "remote.git"), "topic:main")
        (self.repo / ".github").mkdir()
        (self.repo / ".github/test-review.md").write_text(self.RULES)
        self.assertEqual(self.phase_answer("ok")["state"], "not applicable")

    def test_a_change_that_needs_no_review_waits_for_nothing(self):
        self.end("same")
        self.assertEqual(self.step(self.phase_answer("again"), "start"), 0)
        reply = self.phase_answer("ok")
        self.assertEqual((reply["state"], reply["waited_s"]), ("not needed", 0))
        self.assertEqual(self.comments(), [])

    def test_a_command_that_cannot_run_here_ends_it_before_the_wait(self):
        self.end("broken")
        self.assertEqual(self.step(self.phase_answer("again"), "start"), 1)
        reply = self.phase_answer("ok")
        self.assert_not_done(reply, "ended with 1")
        self.assertIn("broken", Path(reply["output"]).read_text())


class TestReviewEndsTests(TestReviewCase):
    """What ends a test review with nothing posted."""

    def test_a_commit_that_moves_is_never_reviewed_as_the_final_one(self):
        with self.subTest("while the agent reviews"):
            self.begin_review()
            self.judged("0 fine", 0)
            self.live("c" * 40)
            self.assert_not_done(self.phase_answer("ok"), "head-moved")
        with self.subTest("while it waits"):
            self.live(self.fix)
            self.world(checks=[])
            self.step(self.phase_answer("again", "--restart"), "start")
            self.phase_answer("again")
            (self.work / "result").write_text("0 fine")
            self.world(move_on_checks=True, busy=True)
            self.assert_not_done(self.phase_answer("ok", "--reviewed"), "head-moved")

    def test_a_base_branch_that_changes_ends_it(self):
        self.begin_review()
        self.live(self.fix, baseRefName="next")
        self.assert_not_done(self.phase_answer("ok", "--reviewed"), "base-branch-moved")

    def test_a_check_that_never_finishes(self):
        self.end()
        self.finished("in_progress", None)
        self.draft()
        reply = self.phase_answer("again", "--reviewed")
        self.assertIn("still waiting for lost-checks", reply["reason"])
        state = self.saved(self.run_id)
        state["test_review"]["wait_from"] -= 20 * 60
        self.state_file().write_text(json.dumps(state))
        reply = self.phase_answer("ok")
        self.assert_not_done(reply, "did not finish within 20 minutes")
        self.assertGreaterEqual(reply["waited_s"], 1200)
        self.assertLess(reply["reviewed_s"], 60)

    def test_a_check_that_never_starts_is_not_waited_for(self):
        self.end()
        self.draft()
        reply = self.phase_answer("ok", "--reviewed")
        self.assert_not_done(reply, "no run of lost-checks started")

    def test_a_check_that_saved_no_artifact(self):
        self.end()
        self.finished()
        # The check's newest run saved something else.
        self.world(artifacts=[{"id": 3, "expired": False, "name": "other"}])
        self.step(self.phase_answer("again"), "start")
        self.assert_not_done(self.phase_answer("ok"), "saved no artifact `lost`")

    def test_an_agent_that_fails(self):
        for given, why in (
            (("--reviewed",), "left no result"),
            (("--timed-out",), "ran out of time"),
            (("--failed", "it was refused"), "it was refused"),
        ):
            with self.subTest(why):
                if why == "left no result":
                    self.begin_review()
                else:
                    self.step(self.phase_answer("again", "--restart"), "start")
                    self.phase_answer("again")
                self.assert_not_done(self.phase_answer("ok", *given), why)

    def test_a_result_is_corrected_once(self):
        self.begin_review()
        self.judged("2 wrong", 2)
        reply = self.phase_answer("again")
        self.assertIn("same agent", reply["next"])
        self.judged("2 still wrong", 2)
        self.assert_not_done(self.phase_answer("ok"), "refused the result twice")

    def test_a_corrected_result_is_posted(self):
        self.begin_review()
        self.judged("2 wrong", 2)
        self.phase_answer("again")
        self.judged("0 right", 0)
        reply = self.phase_answer("ok")
        self.assertEqual((reply["state"], reply["passes"]), ("posted", True))
        self.assertIn("0 right", self.comments()[0]["body"])

    def test_a_result_handed_over_outlives_an_agent_that_is_stuck(self):
        self.begin_review()
        (self.work / "result").write_text("1 lost")
        self.assertEqual(self.step({"next": self.hand_over_line()}, "done"), 0)
        # It gets no easier a judge than a result of an agent that ended.
        reply = self.phase_answer("again", "--timed-out")
        self.assertEqual(self.step(reply, "check"), 1)
        reply = self.phase_answer("ok")
        self.assertEqual((reply["state"], reply["passes"]), ("posted", False))

    def test_what_a_stopped_agent_writes_later_is_not_used(self):
        self.begin_review()
        (self.work / "result").write_text("1 lost")
        self.step({"next": self.hand_over_line()}, "done")
        reply = self.phase_answer("again", "--timed-out")
        (self.work / "result").write_text("0 fine")
        self.step(reply, "check")
        self.assert_not_done(self.phase_answer("ok"), "after its agent was stopped")

    def test_a_stopped_agents_draft_that_changes_while_the_checks_run(self):
        self.end()
        self.finished("in_progress", None)
        self.draft()
        self.step({"next": self.hand_over_line()}, "done")
        self.phase_answer("again", "--timed-out")
        (self.work / "result").write_text("0 other")
        self.finished()
        self.assert_not_done(self.phase_answer("ok"), "after its agent was stopped")

    def test_an_agent_that_runs_out_of_time_with_an_unfinished_result(self):
        for late, says in ((False, "0 fine"), (True, "0 other")):
            with self.subTest(handed_over_before=late):
                if late:
                    self.step(self.phase_answer("again", "--restart"), "start")
                    self.phase_answer("again")
                else:
                    self.begin_review()
                (self.work / "result").write_text("0 fine")
                if late:
                    self.step({"next": self.hand_over_line()}, "done")
                # It went on writing after it had handed the result over.
                (self.work / "result").write_text(says)
                reply = self.phase_answer("ok", "--timed-out")
                self.assert_not_done(reply, "ran out of time")

    def test_a_correction_that_runs_out_of_time(self):
        self.begin_review()
        (self.work / "result").write_text("2 wrong")
        self.step({"next": self.hand_over_line()}, "done")
        self.step(self.phase_answer("again", "--reviewed"), "check")
        self.phase_answer("again")
        reply = self.phase_answer("ok", "--timed-out")
        self.assert_not_done(reply, "ran out of time")

    def test_a_planted_bug_reaches_neither_the_judge_nor_a_later_agent(self):
        # The judge sees what the agent left, so look at the copies just before it.
        self.begin_review()
        old, new = self.work / "old", self.work / "new"
        fine = (new / "a.py").read_text()
        (new / "a.py").write_text("planted = 1\n")
        (new / "extra_test.py").write_text("x")
        (new / ".git/config").write_text("[core]\n\tfsmonitor = touch ../ran\n")
        (old / "ready").unlink()
        step = json.loads((self.work / "plan.json").read_text())["step"]
        self.judged("2 wrong", 2)
        # The `wait` beside that agent learns from this that it is over.
        plan = json.loads((self.work / "plan.json").read_text())
        self.assertEqual(plan["step"], step + 1)
        self.assertEqual((new / "a.py").read_text(), fine)
        self.assertFalse((new / "extra_test.py").exists())
        # What `setup` made is there again too.
        self.assertTrue((old / "ready").exists())
        self.assertFalse((self.work / "ran").exists())
        # The judge can run a bug too, and the correction comes after it.
        (old / "b.py").write_text("planted = 1\n")
        self.assertIn("Correct it once", self.phase_answer("again")["next"])
        self.assertFalse((old / "b.py").exists())

    def test_a_result_that_changes_after_it_was_judged_is_judged_again(self):
        self.begin_review()
        self.judged("0 fine", 0)
        (self.work / "result").write_text("2 other")
        # The judge can have left a bug behind.
        (self.work / "old/b.py").write_text("planted = 1\n")
        self.assertIn("check --work", self.phase_answer("again")["next"])
        self.assertFalse((self.work / "old/b.py").exists())
        self.assertEqual(self.comments(), [])

    def test_a_round_that_wants_another_leaves_the_review_to_it(self):
        reply = self.end(recommendation="another round")
        self.assertIn("final commit", reply["test_review"])
        self.assertIn("Only if none will follow", reply["next"])
        self.assertIn("Unless another round", self.phase("next", "ok")["next"])

    def test_a_declined_round_gets_none(self):
        self.pushed()
        self.phase("close", "ok", "--declined")
        self.assertIn("declined", self.phase_answer("again")["reason"])

    def test_an_unfinished_review_is_what_next_gives(self):
        self.end()
        self.assertIn("test-review --run", self.phase("next", "ok")["next"])
        self.phase_answer("again")
        self.assertIn("test-review --run", self.phase("next", "ok")["next"])
        self.phase_answer("ok", "--failed", "x")
        self.assertIn("Nothing", self.phase("next", "ok")["next"])


class EarlyReviewCase(TestReviewCase):
    """A graded round whose test review began beside the code review."""

    RULES = TestReviewCase.RULES.replace("judge.py", '"$TEST_REVIEW_BASE/judge.py"')
    # Like a real one, it judges what it can while a check is pending.
    JUDGE = """
    import os, pathlib, sys
    given = {k[12:]: v for k, v in os.environ.items() if k.startswith("TEST_REVIEW_")}
    print("lost-checks:", given["CHECK_LOST_CHECKS"])
    if pathlib.Path(given["BASE"], "same").exists():
        sys.exit(0)
    if not pathlib.Path(given["RESULT"]).exists():
        sys.exit(2)
    sys.exit(int(pathlib.Path(given["RESULT"]).read_text().split()[0]))
    """

    def setUp(self):
        super().setUp()
        self.on_base("judge.py", textwrap.dedent(self.JUDGE))

    def on_base(self, name, text):
        """Put a file on the remote's base branch."""
        self.git("switch", "-q", "base")
        (self.repo / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-q", "-m", name)
        self.git("push", "-q", str(self.home / "remote.git"), "HEAD:refs/heads/main")
        self.git("switch", "-q", "topic")

    def early(self, says):
        """A whole early review, before any check has ended."""
        self.draft("--early", says=says)
        reply = self.phase_answer("again", "--early", "--reviewed")
        self.assertIn("test-review --run", reply["next"])
        self.assertIn("--early", reply["next"])
        self.step(reply, "check")
        return self.phase_answer("ok", "--early")

    def push_fix(self, **decided):
        self.phase("fix-check", "ok", *self.decide(**decided))
        fix = self.commit()
        self.phase("push", "ok")
        self.live(fix)
        return fix

    def waiting(self):
        self.finished("in_progress", None)
        return self.phase_answer("again")

    def finish_draft(self):
        """The checks end, and the same agent completes the early review's draft."""
        self.finished()
        reply = self.phase_answer("again")
        self.assertIn("Send the agent that made this test review", reply["next"])
        prompt = (self.work / "prompt.md").read_text()
        self.assertIn("lost-checks` ended with failure", prompt)
        self.assertIn("can hold a draft", prompt)
        self.judged("0 whole", 0)
        return self.phase_answer("ok")


class EarlyFindingTests(EarlyReviewCase):
    """What the early review finds, in time for the fix commit or too late."""

    def test_a_finding_in_time_shares_the_rounds_fix_commit(self):
        reply = self.early("1 lost")
        self.assertEqual((reply["state"], reply["late"]), ("findings", False))
        self.assertIn("lost-checks: pending", Path(reply["output"]).read_text())
        self.assertEqual(Path(reply["result_file"]).read_text(), "1 lost")
        self.assertEqual(self.comments(), [])
        # The round cannot end without an answer to it.
        nothing = self.decide(high="deferred")
        self.assertIn(
            "early test review", self.phase("close", "again", *nothing)["reason"]
        )
        # It is a reason to edit, though no graded finding is fixed.
        given = {"high": "deferred", "applied_behavioural": 1, "test_review_fixes": 1}
        self.assertTrue(self.phase("fix-check", "ok", *self.decide(**given))["edit"])
        self.commit()
        self.phase("push", "ok")
        self.live(self.git("rev-parse", "HEAD"))
        reply = self.phase("close", "again", *self.decide(**given))
        self.assertIn("nobody has reviewed it", reply["reason"])
        given["recommendation"] = "another round"
        reply = self.phase("close", "ok", *self.decide(**given))
        self.assertIn("The next round reviews the tests", reply["next"])
        self.assertIn("refused", reply["written"]["carry"])
        self.assertFalse(self.work.exists())

    def test_the_count_must_agree_with_the_round(self):
        given = {"high": "deferred", "test_review_fixes": 1}
        again = {"recommendation": "another round"}
        reply = self.phase("close", "again", *self.decide(**given, **again))
        self.assertIn("needs an early review with findings", reply["reason"])
        self.assertIn("must be 0 when nothing was pushed", reply["reason"])

    def test_a_late_finding_does_not_hold_the_round_or_pass_for_the_fix(self):
        self.draft("--early", says="1 lost")
        early = self.work
        fix = self.push_fix()
        # The round ends with the early agent still at work.
        self.phase("close", "ok", *self.decide())
        reply = self.phase_answer("again")
        self.step(reply, "start")
        self.assertNotEqual(self.work, early)
        plan = json.loads((self.work / "plan.json").read_text())
        self.assertEqual(plan["commit"], fix)
        final = self.phase_answer("again")
        self.assertNotIn("1 lost", (self.work / "prompt.md").read_text())
        self.step(self.phase_answer("again", "--early", "--reviewed"), "check")
        reply = self.phase_answer("ok", "--early")
        self.assertEqual((reply["state"], reply["late"]), ("findings", True))
        self.assertIn("start a new round", reply["next"])
        self.assertFalse(early.exists())
        self.assertEqual(self.comments(), [])
        # The final review still stands where it was.
        self.assertEqual(self.phase_answer("again")["next"], final["next"])

    def test_a_late_finding_needs_no_count(self):
        self.draft("--early", says="1 lost")
        self.push_fix()
        self.step(self.phase_answer("again", "--early", "--reviewed"), "check")
        self.assertTrue(self.phase_answer("ok", "--early")["late"])
        self.phase("close", "ok", *self.decide(recommendation="another round"))

    def test_the_count_must_be_a_whole_number(self):
        for wrong in (None, "0", -1, True):
            given = self.decide(high="deferred", test_review_fixes=wrong)
            for phase in ("fix-check", "close"):
                with self.subTest(wrong=wrong, phase=phase):
                    reply = self.phase(phase, "again", *given)
                    self.assertIn("must be a whole number", reply["reason"])

    def test_a_finding_is_late_once_the_fix_commit_is_made(self):
        self.draft("--early", says="1 lost")
        self.phase("fix-check", "ok", *self.decide())
        self.commit()
        # `push` passes the commit, and the PR does not have it yet.
        self.phase("push", "ok")
        self.step(self.phase_answer("again", "--early", "--reviewed"), "check")
        self.assertTrue(self.phase_answer("ok", "--early")["late"])
        # The fix can still be withdrawn, and then this review is of the final commit.
        self.git("reset", "-q", "--hard", self.head)
        self.phase("fix-check", "ok", *self.decide(high="deferred"))
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.waiting()
        self.assertEqual(self.finish_draft()["state"], "posted")

    def test_an_agent_is_not_started_for_a_commit_already_replaced(self):
        self.step(self.phase_answer("again", "--early"), "start")
        self.push_fix()
        reply = self.phase_answer("ok", "--early")
        self.assertEqual(reply["state"], "not done")
        self.assertIn("before its agent began", reply["reason"])

    def test_a_head_that_someone_else_moves_ends_it(self):
        self.draft("--early")
        self.live("c" * 40)
        reply = self.phase_answer("ok", "--early", "--reviewed")
        self.assertEqual(reply["state"], "not done")
        self.assertIn("head-moved", reply["reason"])
        self.assertFalse(self.work.exists())
        self.assertIsNone(self.outcome())


class EarlyReuseTests(EarlyReviewCase):
    """What becomes of the early review once `close` has settled the final commit."""

    def test_a_draft_of_the_final_commit_is_finished_and_not_run_again(self):
        self.assertEqual(self.early("0 fine")["state"], "no findings")
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.assertIn("still waiting", self.waiting()["reason"])
        reply = self.finish_draft()
        self.assertEqual((reply["state"], reply["passes"]), ("posted", True))
        self.assertIn("began with the code review", reply["summary"])
        self.assertIn("lost-checks: failure", Path(reply["output"]).read_text())
        (comment,) = self.comments()
        self.assertIn(f"commit={self.head} ", comment["body"])
        self.assertIn("0 whole", comment["body"])

    def test_a_draft_handed_over_is_not_the_finished_review(self):
        self.draft("--early")
        self.step({"next": self.hand_over_line()}, "done")
        self.step(self.phase_answer("again", "--early", "--timed-out"), "check")
        self.assertEqual(self.phase_answer("ok", "--early")["state"], "no findings")
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.finished()
        self.phase_answer("again")
        reply = self.phase_answer("ok", "--timed-out")
        self.assert_not_done(reply, "ran out of time")

    def test_an_agent_at_work_when_the_round_ends_goes_on(self):
        self.draft("--early")
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.waiting()
        # Its launch named the early command, which now goes on with the final review.
        reply = self.phase_answer("again", "--early", "--reviewed")
        self.assertIn("still waiting", reply["reason"])
        self.assertEqual(self.finish_draft()["state"], "posted")

    def test_a_draft_that_ends_after_the_round_is_still_finished(self):
        self.draft("--early")
        self.phase("close", "ok", *self.decide(high="deferred"))
        # Its last steps come before the first of the final review.
        self.step(self.phase_answer("again", "--early", "--reviewed"), "check")
        self.assertTrue(self.phase_answer("ok", "--early")["late"])
        self.waiting()
        self.assertEqual(self.finish_draft()["state"], "posted")

    def test_copies_that_are_ready_when_the_round_ends_are_used(self):
        self.step(self.phase_answer("again", "--early"), "start")
        early = self.work
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.assertIn("Start one fresh", self.phase_answer("again", "--early")["next"])
        self.assertIn("reported as ended", self.phase_answer("again")["reason"])
        self.assertTrue(early.exists())

    def test_an_early_review_does_not_begin_after_the_round(self):
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.step(self.phase_answer("again"), "start")
        self.assertEqual(self.phase_answer("ok", "--early")["state"], "not done")
        self.assertTrue(self.work.exists())

    def test_a_draft_under_judgment_is_never_posted_as_it_is(self):
        self.draft("--early")
        self.step(self.phase_answer("again", "--early", "--reviewed"), "check")
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.assertIn("still waiting", self.waiting()["reason"])
        self.assertEqual(self.comments(), [])

    def test_a_result_with_every_check_in_it_is_posted_as_it_is(self):
        self.finished()
        self.step(self.phase_answer("again", "--early"), "start")
        self.phase_answer("again", "--early")
        (self.work / "result").write_text("0 fine")
        self.step(self.phase_answer("again", "--early", "--reviewed"), "check")
        self.assertTrue(self.phase_answer("ok", "--early")["checks_ended"])
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.assertEqual(self.phase_answer("ok")["state"], "posted")
        self.assertIn("0 fine", self.comments()[0]["body"])

    def test_a_base_branch_that_moved_means_a_new_review(self):
        self.early("0 fine")
        early = self.work
        self.on_base("other.md", "new rules can be here")
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.step(self.phase_answer("again"), "start")
        self.assertNotEqual(self.work, early)
        self.assertFalse(early.exists())

    def test_a_change_that_needs_no_review_is_judged_once(self):
        self.on_base("same", "")
        self.step(self.phase_answer("again", "--early"), "start")
        self.assertEqual(self.phase_answer("ok", "--early")["state"], "not needed")
        self.phase("close", "ok", *self.decide(high="deferred"))
        self.assertEqual(self.phase_answer("ok")["state"], "not needed")

    def test_a_round_that_ends_early_leaves_no_copies(self):
        self.draft("--early")
        self.assertIn("--early", self.phase("next", "ok")["next"])
        self.assertIn("stop it", self.phase("abort", "ok", "--reason", "x")["next"])
        self.assertFalse(self.work.exists())


class LandedTests(CloseCase):
    """A PR that merges around the push."""

    def test_a_merge_before_the_push_hands_back_the_recovery(self):
        self.phase("fix-check", "ok", *self.decide())
        fix = self.commit()
        self.live(state="MERGED")
        reply = self.phase("push", "stop")
        self.assertIn(f"git cherry-pick {fix}", reply["next"])
        self.assertIn("-- origin refs/heads/main", reply["next"])
        self.assertEqual(reply["fix_commit"], fix)

    def test_a_merge_without_the_fix_hands_back_the_recovery(self):
        fix = self.pushed()
        self.merge()
        self.live(state="MERGED")
        reply = self.phase("close", "stop", *self.decide())
        self.assertIn("without the fix", reply["reason"])
        self.assertIn(f"git cherry-pick {fix}", reply["next"])
        self.assertEqual(len(self.stamps()), 1)

    def test_a_merge_with_the_fix_is_done_whatever_the_head_is_now(self):
        self.pushed()
        self.merge("a.py")
        # The head moved too, and that alone would be a refusal.
        self.live("c" * 40, state="MERGED")
        reply = self.phase("close", "ok", *self.decide())
        self.assertIn("main has the fix", reply["next"])
        self.assertEqual((len(self.stamps()), self.outcome()), (1, "completed"))

    def test_a_push_check_after_the_merge_goes_on_to_close(self):
        fix = self.pushed()
        self.merge("a.py")
        self.live(fix, state="MERGED")
        # What `next` tells a session that lost its place to run.
        self.assertIn("push --run", self.phase("next", "ok")["next"])
        reply = self.phase("push", "ok")
        self.assertIn("close --run", reply["next"])
        self.phase("close", "ok", *self.decide())
        self.assertEqual(self.outcome(), "completed")

    def test_only_a_pr_that_has_ended_needs_a_remote_for_its_base(self):
        fix = self.pushed()
        # Two remotes for one repo, so neither is the one to compare with.
        self.git("remote", "add", "twin", self.git("remote", "get-url", "origin"))
        self.phase("close", "ok", *self.decide())
        self.assertEqual(self.outcome(), "completed")
        self.assertIn(f"head={fix}", self.stamps()[-1])

    def test_a_merge_without_a_remote_for_the_base_is_reported(self):
        self.pushed()
        self.git("remote", "add", "twin", self.git("remote", "get-url", "origin"))
        self.live(state="MERGED")
        reply = self.phase("close", "stop", *self.decide())
        self.assertIn("could not check that the fix landed", reply["reason"])

    def test_a_failed_read_does_not_lose_the_decisions(self):
        self.pushed()
        self.world(fail=["pr view"])
        reply = self.phase("close", "again", *self.decide())
        self.assertIn("could not check that the fix landed", reply["reason"])
        self.assertNotIn("--decisions", reply["next"])
        self.world(fail=[])
        self.phase("close", "ok")
        self.assertEqual(self.outcome(), "completed")

    def test_a_merge_after_a_partial_close_says_what_is_published(self):
        fix = self.pushed()
        self.world(fail_status=True)
        self.phase("close", "again", *self.decide())
        self.world(fail_status=False)
        self.merge("a.py")
        self.live(fix, state="MERGED")
        reply = self.phase("close", "ok")
        self.assertIn("already on the PR", reply["next"])
        self.assertIn("STAMPED", reply["written"]["stamp"])

    def test_an_open_pr_with_another_head_is_refused(self):
        self.pushed()
        self.live("c" * 40)
        self.assertIn(
            "head-moved", self.phase("close", "stop", *self.decide())["reason"]
        )
        self.assertEqual(len(self.stamps()), 1)

    def test_a_merge_with_nothing_to_fix_is_the_end(self):
        self.live(state="MERGED")
        reply = self.phase("close", "ok", *self.decide("deferred"))
        self.assertIn("has merged", reply["next"])
        self.assertEqual((len(self.stamps()), self.outcome()), (1, "completed"))


class LocalCase(CloseCase):
    """A round on the working tree: one change of each kind, on a branch of `main`."""

    def setUp(self):
        RecordCase.setUp(self)
        self.git("branch", "main")
        (self.repo / "old.py").write_text("a = 1\n")
        self.git("add", "old.py")
        self.git("commit", "-q", "-m", "committed")
        self.head = self.git("rev-parse", "HEAD")
        (self.repo / "old.py").write_text("a = 2\n")
        (self.repo / "new.py").write_text("b = 1\n")
        self.decided_file = self.home / "decisions.json"
        # A local round reads nothing about a PR.
        self.world(fail=["pr view", "pr diff", "pr list"])

    @setup_step
    def begin(self, reviewers=("codex",), *argv):
        listed = "".join(f"\n  - {name}" for name in reviewers) or " []"
        self.config.write_text(f"local_reviewers:{listed}\n")
        self.prepared = self.prepare("ok", "--local", *argv)
        self.run_id = self.prepared["run_id"]

    @setup_step
    def collected(self):
        self.begin()
        self.entries, _ = self.launches("--route", "cli")
        self.ran("codex", "- old.py:1: x\nREVIEW_COMPLETE: FINDINGS")
        reply = self.collect("ok", "--finished", "codex")
        self.transcript(reply["reconciler"]["prompt"], self.verdicts("high", "wrong"))
        return reply

    @setup_step
    def graded(self):
        self.collected()
        return self.record("ok")

    def simple(self, high="fixed"):
        """Only what a local round needs: the findings and the recommendation."""
        self.decide(high)
        decided = json.loads(self.decided_file.read_text())
        kept = {key: decided[key] for key in ("findings", "recommendation")}
        self.decided_file.write_text(json.dumps(kept))
        return ("--decisions", str(self.decided_file))

    def gh_calls(self):
        log = self.home / "gh.log"
        if not log.exists():
            return []
        return [" ".join(json.loads(x)[0][:2]) for x in log.read_text().splitlines()]


class LocalTests(LocalCase):
    def test_a_local_round_reviews_the_tree_and_publishes_nothing(self):
        reply = self.graded()
        raw = Path(self.prepared["raw"]).read_text()
        self.assertIn("+a = 2", raw)
        self.assertIn("+b = 1", raw)
        self.assertNotIn("a = 1", raw)
        self.assertEqual(self.prepared["reviewed"], ["old.py", "new.py"])
        meta = self.saved(self.run_id, "meta.json")
        self.assertEqual((meta["pr"], meta["diff_lines"]), (None, 2))
        self.assertEqual(meta["reviewer_plan"], ["claude", "codex"])
        self.assertEqual(list(reply["written"]), ["ledger"])
        run, *findings = self.ledger_rows()
        self.assertEqual((run["run_id"], len(findings)), (self.run_id, 2))
        (self.repo / "new.py").write_text("b = 2\n")
        reply = self.phase("fix-check", "ok", *self.simple())
        self.assertTrue(reply["edit"])
        reply = self.phase("close", "ok", *self.simple())
        self.assertEqual(reply["recommendation"], "no further round")
        self.assertEqual(self.outcome(), "completed")
        self.assertEqual(self.phase("close", "ok", *self.simple()), reply)
        # The guard asks which branch is the default. Nothing else reaches GitHub.
        self.assertEqual(set(self.gh_calls()), {"repo view"})

    def test_the_reviewers_and_the_reconciler_are_told_what_they_read(self):
        reply = self.collected()
        self.assertNotIn("pr", reply)
        packet = Path(reply["packet"]).read_text()
        self.assertIn("the working tree", packet)
        self.assertNotIn("PR ", packet)
        # This checkout is what they read, not files saved from a PR.
        self.assertIn(f"The repository is {self.repo}.", packet)
        self.assertNotIn("only from", packet)
        given = self.entries["codex"]["command"]
        self.assertIn(self.run_id, given)
        text = (self.folder / f"co-review-input.{self.run_id}").read_text()
        self.assertIn("+a = 2", text)
        self.assertIn("+b = 1", text)

    def test_the_codex_launch_can_read_the_repo(self):
        # A `--raw` input would tie the diff to no checkout.
        self.begin()
        self.launches("--route", "cli")
        self.assertNotIn("only from", self.launch("ok")["next"])
        saved = self.folder / f"co-review-input.{self.run_id}.json"
        report = json.loads(saved.read_text())
        self.assertEqual(report["checkout"], str(self.repo))
        self.assertTrue(report["untracked"])

    def test_sandbox_files_are_never_reviewed_and_never_a_change(self):
        for name in (".bashrc", ".mcp.json"):
            (self.repo / name).touch()
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "settings.json").touch()
        (self.repo / ".mine").write_text("real\n")
        self.begin()
        raw = Path(self.prepared["raw"]).read_text()
        self.assertIn("b/.mine", raw)
        for name in (".bashrc", ".mcp.json", "settings.json"):
            self.assertNotIn(name, raw)
            self.assertIn(name, self.prepared["warnings"][0])
        (self.repo / ".bashrc").unlink()
        (self.repo / ".zshrc").touch()
        self.launch("ok", "--route", "cli")

    def test_a_tree_that_changed_is_not_reviewed(self):
        self.begin()
        (self.repo / "new.py").write_text("b = 3\n")
        reply = self.launch("again", "--route", "cli")
        self.assertIn("new.py", reply["reason"])
        self.assertIn(f"abort --run {self.run_id}", reply["next"])
        (self.repo / "new.py").write_text("b = 1\n")
        self.entries, _ = self.launches()
        self.ran("codex", "- x\nREVIEW_COMPLETE: FINDINGS")
        (self.repo / "later.py").write_text("c = 1\n")
        reply = self.collect("again", "--finished", "codex")
        self.assertIn("later.py", reply["reason"])
        (self.repo / "later.py").unlink()
        self.collect("ok", own=False)

    def test_a_changed_tree_ends_an_unattended_round(self):
        self.begin((), "--non-interactive")
        self.git("commit", "-q", "-am", "moved")
        reply = self.launch("stop", "--route", "cli")
        self.assertIn(self.head, reply["reason"])
        self.assertEqual((self.outcome(), self.posted_or_none()), ("aborted", []))

    def posted_or_none(self):
        return self.posted() if (self.home / "gh.log").exists() else []

    def test_what_cannot_be_reviewed_starts_nothing(self):
        reply = self.prepare("stop", "--local", "--base", "nowhere")
        self.assertIn("nowhere", reply["reason"])
        (self.repo / "new.py").unlink()
        self.git("checkout", "-q", "--", "old.py")
        self.git("branch", "-f", "main", "HEAD")
        self.check("preflight-freshness", "FRESHNESS: stale refs=main", 1)
        self.config.unlink()
        (self.repo / ".nojekyll").touch()
        reply = self.prepare("stop", "--local", options=("--reviewers", "codex"))
        self.assertIn("no change", reply["reason"])
        self.assertIn(".nojekyll", reply["reason"])
        self.assertFalse(self.config.exists())
        self.assertFalse((self.home / ".claude").exists())

    def test_the_diff_starts_at_the_merge_base(self):
        self.git("stash", "push", "-q", "-u")
        self.git("switch", "-q", "main")
        (self.repo / "upstream.py").write_text("u = 1\n")
        self.git("add", "upstream.py")
        self.git("commit", "-q", "-m", "upstream")
        self.git("switch", "-q", "topic")
        self.git("stash", "pop", "-q")
        self.begin()
        self.assertNotIn("upstream.py", Path(self.prepared["raw"]).read_text())

    def test_a_checkout_without_a_github_remote_is_still_recorded(self):
        self.git("remote", "remove", "origin")
        self.graded()
        meta = self.saved(self.run_id, "meta.json")
        self.assertEqual(meta["repo"], "local/repo")
        reply = self.phase("fix-check", "again", *self.simple())
        self.assertIn("wrong-head-remote", reply["reason"])
        self.phase("close", "ok", *self.simple("deferred"))

    def test_a_stale_base_is_asked_about(self):
        self.check("preflight-freshness", "FRESHNESS: stale refs=main", 1)
        self.assertIn("main", self.prepare("ask", "--local")["next"])
        self.prepare("ok", "--local", "--non-interactive")

    def test_a_ledger_that_keeps_failing_does_not_hold_the_round(self):
        self.collected()
        self.ledger.mkdir(parents=True)
        self.assertIn("ledger", self.record("again")["failed"])
        self.phase("close", "ok", *self.simple("deferred"))


class LocalEarlierWorkTests(LocalCase):
    def test_a_file_with_only_staged_work_is_not_committed(self):
        self.git("add", "old.py")
        (self.repo / "old.py").write_text("a = 1\n")
        self.graded()
        self.phase("fix-check", "ok", *self.simple())
        (self.repo / "old.py").write_text("a = 3\n")
        reply = self.phase("fix-check", "ok", "--with-edits")
        self.assertEqual((reply["commit"], reply["leave"]), ([], ["old.py"]))

    def test_work_done_after_the_review_is_not_committed_with_a_fix(self):
        (self.repo / "kept.py").write_text("k = 1\n")
        self.git("add", "kept.py")
        self.git("commit", "-q", "-m", "one more")
        self.head = self.git("rev-parse", "HEAD")
        self.graded()
        (self.repo / "kept.py").write_text("k = 2\n")
        reply = self.phase("fix-check", "ok", *self.simple())
        self.assertEqual(reply["changed"], ["kept.py"])
        (self.repo / "kept.py").write_text("k = 3\n")
        reply = self.phase("fix-check", "ok", "--with-edits")
        self.assertEqual((reply["commit"], reply["leave"]), ([], ["kept.py"]))


class LocalFixTests(LocalCase):
    @setup_step
    def setUp(self):
        super().setUp()
        self.graded()
        self.phase("fix-check", "ok", *self.simple())

    def test_only_files_free_of_earlier_work_are_committed(self):
        (self.repo / "old.py").write_text("a = 3\n")
        (self.repo / "fix.py").write_text("f = 1\n")
        reply = self.phase("fix-check", "ok", "--with-edits")
        self.assertEqual((reply["commit"], reply["leave"]), (["fix.py"], ["old.py"]))
        self.git("add", "fix.py")
        self.git("commit", "-q", "-m", "fix", "--", "fix.py")
        fix = self.git("rev-parse", "HEAD")
        reply = self.phase("push", "ok")
        self.assertEqual(
            shlex.split(reply["push"]),
            [
                *("git", "push", "--no-follow-tags", "--", "origin"),
                f"{fix}:refs/heads/topic",
            ],
        )
        self.assertIn("one commit", self.phase("fix-check", "ok")["next"])
        self.assertIn("close", self.phase("next", "ok")["next"])
        remote = self.home / "remote.git"
        self.git("init", "-q", "--bare", str(remote))
        self.git("config", f"url.{remote}.insteadOf", f"https://github.com/{REPO}.git")
        self.git("push", "-q", str(remote), f"{fix}:refs/heads/topic")
        reply = self.phase("close", "ok", *self.simple())
        self.assertEqual((reply["fix_commit"], reply["pushed"]), (fix, True))

    def test_fixes_in_files_with_earlier_work_need_no_commit(self):
        (self.repo / "old.py").write_text("a = 3\n")
        reply = self.phase("fix-check", "ok", "--with-edits")
        self.assertEqual((reply["commit"], reply["leave"]), ([], ["old.py"]))
        self.assertIn(f"close --run {self.run_id}", reply["next"])

    def test_a_mode_change_to_a_file_with_earlier_work_is_listed(self):
        (self.repo / "old.py").chmod(0o755)
        reply = self.phase("fix-check", "ok", "--with-edits")
        self.assertEqual((reply["commit"], reply["leave"]), ([], ["old.py"]))

    def test_a_block_never_ends_the_round_or_touches_the_tree(self):
        self.git("commit", "-q", "-am", "the user's own commit")
        self.git("commit", "-q", "--allow-empty", "-m", "and another")
        for phase in ("fix-check", "push"):
            reply = self.phase(phase, "again")
            self.assertIn("never reset", reply["next"])
        self.phase("close", "ok", *self.simple("deferred"))


class PinnedCase(RecordCase):
    """A PR whose head is not checked out here, in a checkout with unrelated edits."""

    OPTIONS: "tuple[str, ...]" = ()
    ARGUMENTS: "tuple[str, ...]" = ()

    def setUp(self):
        super().setUp()
        here = self.head
        (self.repo / "x.py").write_text("1\n")
        self.git("add", "x.py")
        self.git("commit", "-q", "-m", "the PR")
        self.head = self.git("rev-parse", "HEAD")
        diff = self.git("diff", here, self.head) + "\n"
        self.git("switch", "-q", "-c", "elsewhere", here)
        self.git("branch", "-q", "-D", "topic")
        (self.repo / "unrelated").write_text("x")
        self.check("preflight-cwd", "CWD: foreign ref=topic", 1)
        self.view["headRefOid"] = self.head
        self.world(views=[self.view], pinned={f"{BASE}...{self.head}": diff})

    @setup_step
    def begin(self, reviewers, *argv):
        names = "".join(f"\n  - {name}" for name in reviewers)
        self.config.write_text(f"local_reviewers:{names}\n")
        pr = () if URL in self.ARGUMENTS else ("7",)
        argv = (*pr, *self.ARGUMENTS, *argv)
        self.prepared = self.prepare("ok", *argv, options=self.OPTIONS)
        self.run_id = self.prepared["run_id"]
        gate = ("--book", "GATE: pass agent=book") if "book" in reviewers else ()
        self.launched = self.launch("ok", "--route", "cli", *gate)
        self.entries = {e["reviewer"]: e for e in self.launched["launches"]}
        self.bot_time(500, step=300)

    def phase(self, name, result, *argv):
        return self.answer(self.drive(name, "--run", self.run_id, *argv), result)

    def decide(self, high="deferred", **changes):
        path = self.home / "decisions.json"
        findings = [
            {"verdict": verdict, "disposition": what, "decoration": "non-blocking"}
            for verdict, what in (("high", high), ("wrong", "dropped"))
        ]
        path.write_text(json.dumps({"findings": findings, **changes}))
        return ("--decisions", str(path))

    def assert_reads_the_pinned_files(self):
        files = self.prepared["files"]
        self.assertEqual((Path(files) / "x.py").read_text(), "1\n")
        self.assertIn("+1", Path(self.prepared["raw"]).read_text())
        packet = self.folder / f"reconciler-input.{self.run_id}.md"
        for told in (self.prepared["next"], self.launched["next"]):
            self.assertRegex(told, "only from")
        self.assertIn(files, packet.read_text())
        self.assertNotIn(str(self.repo), packet.read_text())


class ReadOnlyTests(PinnedCase):
    OPTIONS = ("--no-handoff",)

    def test_a_round_ends_after_the_ledger_and_publishes_nothing(self):
        self.begin_record()
        self.assertEqual(self.prepared["mode"], "read-only")
        self.assertNotIn("status", self.prepared)
        self.assert_reads_the_pinned_files()
        # The base branch may move on: there is nothing to publish against it.
        self.world(views=[{**self.view, "baseRefOid": "c" * 40}])
        self.assertIn("no `close`", self.phase("close", "again")["reason"])
        reply = self.record("ok")
        self.assertTrue(self.counted(reply))
        self.assertNotIn("close", reply)
        self.assertEqual(list(reply["written"]), ["ledger"])
        self.assertEqual((self.posted(), self.stamps()), ([], []))
        self.assertEqual(len(self.ledger_rows()), 3)
        self.assertEqual(self.saved(self.run_id)["outcome"], "completed")

        # The report still needs the grades and the verdict, by any plugin version.
        path = self.state_file().with_name("meta.json")
        meta = json.loads(path.read_text())
        path.write_text(json.dumps({**meta, "co_review_version": "0.0.1"}))
        self.assertEqual(self.record("ok"), reply)
        self.assertIn(f"record --run {self.run_id}", self.phase("next", "ok")["next"])
        refused = self.phase("fix-check", "again", *self.decide("fixed"))
        self.assertIn("`deferred`", refused["reason"])
        reply = self.phase("fix-check", "ok", *self.decide())
        self.assertEqual(reply["verdict"], "pass with suggestions")
        self.assertFalse(reply["edit"])
        self.assertIn("ended", self.phase("collect", "stop")["reason"])
        self.assertEqual(self.saved(self.run_id)["outcome"], "completed")
        self.assertEqual((self.posted(), len(self.ledger_rows())), ([], 3))

    def test_a_base_that_moves_stops_neither_launch_nor_collect(self):
        self.config.write_text("local_reviewers:\n  - codex\n")
        self.run_id = self.prepare("ok", "7", options=self.OPTIONS)["run_id"]
        self.world(views=[{**self.view, "baseRefOid": "c" * 40}])
        self.launch("ok", "--route", "cli")
        self.bot_time(500)
        self.collect("ok", "--failed", "codex")

    def test_a_head_that_moves_ends_the_round_without_a_status(self):
        self.begin_record()
        self.world(views=[{**self.view, "headRefOid": "c" * 40}])
        reply = self.record("stop")
        self.assertIn("head-moved", reply["reason"])
        self.assertFalse(reply["status_posted"])
        self.assertEqual((self.posted(), self.ledger.exists()), ([], False))

    def test_the_book_reviewer_is_told_where_the_files_are(self):
        self.begin(["book"])
        self.assertIn(self.prepared["files"], self.entries["book"]["prompt"])

    def test_a_missing_config_is_neither_asked_about_nor_written(self):
        self.config.unlink()
        reply = self.prepare("ok", "7", options=self.OPTIONS)
        self.assertIn("codex", [r["name"] for r in reply["reviewers"]])
        self.assertFalse(self.config.exists())
        self.assertTrue(self.saved(reply["run_id"])["args"]["interactive"])

    def test_the_user_can_choose_it_for_a_pr_the_guard_blocks(self):
        self.world(views=[{**self.view, "state": "CLOSED"}])
        blocked = self.prepare("stop", "7")
        line = blocked["next"][blocked["next"].index("python3 ") :]
        reply = self.answer(self.drive(*shlex.split(line)[2:]), "ok")
        self.assertEqual(reply["mode"], "read-only")
        self.assertEqual(self.posted(), [])

    def test_nobody_gets_it_unattended_or_in_another_mode(self):
        self.prepare("stop", "7", "--non-interactive", options=self.OPTIONS)
        self.world(views=[{**self.view, "state": "CLOSED"}])
        self.assertNotIn(
            "--read-only", self.prepare("stop", "7", "--non-interactive")["next"]
        )
        for flag in ("--non-interactive", "--local", "--post"):
            with self.subTest(flag=flag):
                self.prepare("stop", "7", flag, options=("--read-only",))
        self.assert_nothing_started()

    def test_an_absent_head_is_fetched_and_moves_no_ref(self):
        remote = self.home / "remote.git"
        self.git("init", "-q", "--bare", str(remote))
        self.git("push", "-q", str(remote), f"{self.head}:refs/heads/topic")
        self.git("reflog", "expire", "--expire=now", "--all")
        self.git("gc", "-q", "--prune=now")
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("cat-file", "-e", self.head)
        self.git("config", f"url.{remote}.insteadOf", f"https://github.com/{REPO}.git")
        self.git("remote", "set-url", "origin", f"git@github.com:{REPO}")
        self.assertIn(
            "could not fetch", self.prepare("stop", "7", options=self.OPTIONS)["reason"]
        )
        self.git("remote", "set-url", "origin", f"https://github.com/{REPO}.git")
        refs = self.git("for-each-ref")
        reply = self.prepare("ok", "7", options=self.OPTIONS)
        self.assertEqual((Path(reply["files"]) / "x.py").read_text(), "1\n")
        self.assertEqual(self.git("for-each-ref"), refs)
        self.assertFalse((self.repo / ".git" / "FETCH_HEAD").exists())

    def test_a_diff_that_does_not_fit_the_head_is_not_reviewed(self):
        wrong = "diff --git a/y b/y\n--- a/y\n+++ b/y\n@@ -1 +1 @@\n-0\n+1\n"
        self.world(pinned={f"{BASE}...{self.head}": wrong})
        reply = self.prepare("stop", "7", options=self.OPTIONS)
        self.assertIn("absent at head", reply["reason"])


class ActionsTests(PinnedCase):
    """A PR that GitHub Actions opened, which is published and never edited."""

    ARGUMENTS = ("--github-actions",)

    def setUp(self):
        super().setUp()
        self.view["author"] = {"login": "app/github-actions", "is_bot": True}
        self.world(views=[self.view])

    def finish(self, result="ok"):
        said = {
            "recommendation": "no further round",
            "consult_calls": [],
            "verification_open": 0,
        }
        return self.phase("close", result, *self.decide(**said))

    def test_a_round_is_stamped_and_never_edits(self):
        self.begin_record()
        self.assertEqual(self.prepared["mode"], "github-actions")
        self.assertEqual([state for state, _ in self.posted()], ["pending"])
        self.assert_reads_the_pinned_files()
        self.record("ok")
        self.assertEqual(self.posted()[-1], ("success", "2 reviewers ran"))
        self.assertEqual(len(self.stamps()), 1)
        self.assertIn("no `push`", self.phase("push", "again")["reason"])
        reply = self.phase("fix-check", "ok", *self.decide())
        self.assertFalse(reply["edit"])
        self.assertIn("`close`", reply["next"])

        reply = self.finish()
        self.assertIn("no fix commit", reply["written"]["carry"])
        self.assertNotIn("land-pr-shadow", reply["next"])
        self.assertIn("co-review-evidence", self.stamps()[-1])
        self.assertEqual(self.saved(self.run_id)["outcome"], "completed")

    def test_failed_coverage_ends_the_round_without_final_evidence(self):
        self.begin(["codex"])
        prompt = self.collect("ok", "--failed", "codex")["reconciler"]["prompt"]
        self.transcript(prompt, self.verdicts("high", "wrong"))
        self.record("ok")
        self.assertEqual(self.posted()[-1][0], "failure")
        self.assertIn("coverage failed", self.finish()["next"])
        self.assertEqual(len(self.stamps()), 1)
        self.assertNotIn("co-review-evidence", self.stamps()[0])
        self.assertEqual(self.saved(self.run_id)["outcome"], "completed")

    def test_a_base_that_moves_blocks_publication(self):
        self.begin_record()
        self.world(views=[{**self.view, "baseRefOid": "c" * 40}])
        self.assertIn("base-moved", self.record("stop")["reason"])
        self.assertEqual(self.stamps(), [])

    def test_a_pr_by_anyone_else_is_refused(self):
        self.view["author"] = {"login": "bestdan-bot"}
        self.world(views=[self.view])
        self.prepare("stop", "7", *self.ARGUMENTS)
        self.assert_nothing_started()


class PostCase(PinnedCase):
    """Someone else's PR, which gets one review and only once the owner approves it."""

    ARGUMENTS: "tuple[str, ...]" = ("--post",)
    REVIEW_URL = f"{URL}#pullrequestreview-1"

    def setUp(self):
        super().setUp()
        self.check("preflight-cwd", f"CWD: ok ref=none cwd={self.repo}")
        self.view["author"] = {"login": "someone"}
        self.world(views=[self.view])

    @setup_step
    def graded(self):
        self.begin_record()
        return self.record("ok")

    def review(self, high="posted", comments=(("x.py", 1), ("a.py", 3)), **changes):
        said = {
            "body": "Two things to look at.",
            "comments": [
                {"path": path, "line": line, "body": f"about {path}"}
                for path, line in comments
            ],
            "coverage": "Coverage: 2 reviewers ran",
        }
        return self.decide(high, **{**said, **changes})

    def sent(self, reply):
        """What the printed command would send, after checking the command itself."""
        argv = shlex.split(reply["post"])
        where = f"repos/{REPO}/pulls/7/reviews"
        self.assertEqual(argv[:6], ["gh", "api", where, "--method", "POST", "--input"])
        self.assertNotIn("$", reply["post"])
        return json.loads(Path(argv[6]).read_text())

    def land(self, reply, **changes):
        """Put the review on the PR, as GitHub would after the printed command."""
        sent = self.sent(reply)
        row = {
            "state": {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}[
                sent["event"]
            ],
            "commit_id": sent["commit_id"],
            # GitHub stores the body without its last newline, and with its own ends.
            "body": sent["body"].strip().replace("\n", "\r\n"),
            "html_url": self.REVIEW_URL,
            "id": 1,
            **changes,
        }
        self.world(reviews=[row])

    def assert_silent(self):
        """Nothing at all has gone to GitHub."""
        calls = map(json.loads, (self.home / "gh.log").read_text().splitlines())
        self.assertEqual([args for args, body in calls if body or "POST" in args], [])


class PostTests(PostCase):
    def test_nothing_goes_to_the_pr_before_the_owner_approves(self):
        recorded = self.graded()
        self.assertTrue(self.counted(recorded))
        self.assertEqual(self.prepared["mode"], "post")
        self.assert_reads_the_pinned_files()
        self.assertEqual(list(recorded["written"]), ["ledger"])
        self.assertNotIn("close", recorded)
        self.assertIn(" post --run ", recorded["post"])
        reply = self.phase("fix-check", "ok", *self.decide())
        self.assertEqual((reply["event"], reply["edit"]), ("APPROVE", False))
        self.assertIn("no `push`", self.phase("push", "again")["reason"])
        self.assertIn("no review yet", self.phase("post", "again")["reason"])

        shown = self.phase("post", "ask", *self.review())
        self.assertNotIn("post", shown)
        self.assertIn("approve", shown["next"])
        self.assertIn("not on the PR", self.phase("close", "again")["reason"])
        self.assertEqual(self.phase("post", "ask")["review"], shown["review"])
        self.assertIn("waits for the owner", self.phase("next", "ok")["next"])
        self.assert_silent()

        reply = self.phase("post", "ok", "--approved")
        sent = self.sent(reply)
        self.assertEqual(sent["commit_id"], self.head)
        self.assertEqual([c["path"] for c in sent["comments"]], ["x.py"])
        self.assertEqual(reply["moved"], ["a.py:3"])
        self.assertIn("`a.py:3`\n\nabout a.py", sent["body"])
        self.assertTrue(sent["body"].strip().endswith("Coverage: 2 reviewers ran"))
        self.assert_silent()

        self.land(reply)
        # A second approval must not post the review twice.
        self.assertIn("already on", self.phase("post", "again", "--approved")["reason"])
        reply = self.phase("close", "ok")
        self.assertEqual(reply["review_url"], self.REVIEW_URL)
        self.assertEqual((self.posted(), len(self.stamps())), ([], 1))
        self.assertEqual(self.saved(self.run_id)["outcome"], "completed")
        self.assertEqual(self.phase("close", "ok"), reply)
        self.assertEqual(len(self.stamps()), 1)

    def test_the_owner_can_change_the_verdict_and_must_name_a_comment(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        proc = self.drive("post", "--run", self.run_id, "--event", "APPROVE")
        self.assertEqual(proc.returncode, 2)
        reply = self.phase("post", "ok", "--approved", "--event", "REQUEST_CHANGES")
        self.assertEqual(self.sent(reply)["event"], "REQUEST_CHANGES")
        comment = ("--approved", "--event", "COMMENT")
        self.phase("post", "again", *comment)
        reply = self.phase("post", "ok", *comment, "--comment-requested-by-user")
        self.assertEqual(self.sent(reply)["event"], "COMMENT")

    def test_new_text_needs_a_new_approval(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        self.phase("post", "ok", "--approved")
        reply = self.phase("post", "ask", *self.review(body="Other words."))
        self.assertIn("Other words.", Path(reply["review"]).read_text())
        self.phase("close", "again")

    def test_a_declined_review_ends_the_round_with_nothing_on_the_pr(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        reply = self.phase("close", "ok", "--declined")
        self.assertEqual(reply["written"], {})
        self.assert_silent()
        self.assertEqual(self.saved(self.run_id)["outcome"], "declined")

    def test_a_review_that_landed_cannot_be_declined(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        self.land(self.phase("post", "ok", "--approved"))
        self.assertIn(
            "already on", self.phase("close", "again", "--declined")["reason"]
        )

    def test_only_this_rounds_review_counts(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        reply = self.phase("post", "ok", "--approved")
        self.assertEqual(reply["event"], "APPROVE")
        for changes in (
            {"commit_id": "c" * 40},
            {"body": "x"},
            {"state": "PENDING"},
            {"state": "CHANGES_REQUESTED"},
        ):
            with self.subTest(changes=changes):
                self.land(reply, **changes)
                self.assertIn("not on the PR", self.phase("close", "again")["reason"])
        self.assertEqual(self.stamps(), [])
        self.land(reply, state="DISMISSED")
        self.assertIn("stamp", self.phase("close", "ok")["written"])

    def test_the_same_words_from_an_earlier_review_do_not_count(self):
        self.graded()
        argv = self.review()
        self.phase("post", "ask", *argv)
        self.land(self.phase("post", "ok", "--approved"))
        self.phase("close", "ok")
        # The next round on this head says the same, and its own post never lands.
        self.graded()
        self.phase("post", "ask", *self.review())
        self.phase("post", "ok", "--approved")
        self.assertIn("not on the PR", self.phase("close", "again")["reason"])

    def test_a_retry_keeps_what_was_asked_for(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        flip = ("--approved", "--event", "REQUEST_CHANGES")
        self.world(reviews=None)
        reply = self.phase("post", "again", *flip)
        self.assertIn(" ".join(flip), reply["next"])
        shown = self.phase("post", "ask")
        self.assertEqual(shown["event"], "APPROVE")
        self.assertEqual(
            json.loads(Path(shown["review"]).read_text())["event"], "APPROVE"
        )
        self.world(reviews=[])
        self.assertEqual(self.phase("post", "ok", *flip)["event"], flip[-1])
        self.world(reviews=None)
        for phase, argv in (("post", self.review()), ("close", ("--declined",))):
            with self.subTest(phase=phase):
                reply = self.phase(phase, "again", *argv)
                self.assertIn(" ".join(argv), reply["next"])

    def test_a_pr_that_moved_gets_no_review(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        self.world(views=[{**self.view, "headRefOid": "c" * 40}])
        self.assertIn("head-moved", self.phase("post", "stop", "--approved")["reason"])
        self.assert_silent()

    def test_a_pr_that_moves_after_the_review_is_not_stamped(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        self.land(self.phase("post", "ok", "--approved"))
        self.world(views=[{**self.view, "headRefOid": "c" * 40}])
        reply = self.phase("close", "ok")
        self.assertIn("head-moved", reply["unstamped"])
        self.assertEqual(reply["review_url"], self.REVIEW_URL)
        self.assertEqual(self.stamps(), [])

    def test_a_stamp_that_failed_is_written_by_a_second_close(self):
        self.graded()
        self.phase("post", "ask", *self.review())
        self.land(self.phase("post", "ok", "--approved"))
        self.world(fail_stamp=True)
        self.assertIn("stamp", self.phase("close", "again")["failed"])
        self.world(fail_stamp=False)
        self.assertIn("stamp", self.phase("close", "ok")["written"])

    def test_an_unattended_round_gets_the_command_at_once(self):
        self.ARGUMENTS = ("--post", "--non-interactive")
        self.graded()
        self.sent(self.phase("post", "ok", *self.review()))
        self.assert_silent()

    def test_a_review_that_does_not_fit_the_round_is_refused(self):
        self.graded()
        for changes, word in (
            ({"high": "fixed"}, "`posted` or `dropped`"),
            ({"high": "dropped"}, "no finding is marked"),
            ({"coverage": " "}, "`coverage`"),
            ({"comments": [("x.py", 0)]}, "`comments`"),
            ({"extra": 1}, "extra"),
        ):
            with self.subTest(word=word):
                argv = self.review(**changes)
                self.assertIn(word, self.phase("post", "again", *argv)["reason"])
        reply = self.phase("close", "again", *self.review())
        self.assertIn("go to `post`", reply["reason"])

    def test_other_rounds_have_no_post(self):
        self.ARGUMENTS = ("--github-actions",)
        self.view["author"] = {"login": "app/github-actions", "is_bot": True}
        self.world(views=[self.view])
        self.graded()
        self.assertIn("no `post`", self.phase("post", "again")["reason"])


class ElsewherePostTests(PostCase):
    """A --post round started where the PR's repository is not checked out."""

    def finish(self):
        self.graded()
        self.assertNotIn("files", self.prepared)
        packet = self.folder / f"reconciler-input.{self.run_id}.md"
        for told in (self.prepared["next"], packet.read_text()):
            self.assertIn("from the diff alone", told)
        self.phase("post", "ask", *self.review())
        self.land(self.phase("post", "ok", "--approved"))
        self.phase("close", "ok")

    def test_a_checkout_of_another_repo(self):
        self.ARGUMENTS = ("--post", URL)
        self.git("remote", "set-url", "origin", "https://github.com/else/where.git")
        self.finish()

    def test_no_checkout_at_all(self):
        self.ARGUMENTS = ("--post", URL)
        self.repo = self.home / "nowhere"
        self.check("preflight-cwd", "", 2)
        self.config = self.repo / "dev_docs/co-review/.co-review.yml"
        self.config.parent.mkdir(parents=True)
        # Nothing there names the reviewers, so the round takes the defaults.
        self.finish()


class NextByPrTests(RoundCase):
    def find(self, result, pr="7", cwd=None):
        return self.answer(self.drive("next", "--pr", pr, cwd=cwd), result)

    def change(self, run, name, **changes):
        path = self.home / f".claude/co-review-input/record/{run}.inputs/{name}"
        path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))

    def test_the_one_unfinished_round_is_found_without_the_network(self):
        self.assertIn("no unfinished", self.find("ok")["reason"])
        run = self.prepare("ok", "7")["run_id"]
        before = (self.home / "gh.log").read_text()
        self.assertEqual(self.find("ok")["run_id"], run)
        self.assertEqual(self.find("ok", URL, cwd=self.home)["run_id"], run)
        self.assertEqual((self.home / "gh.log").read_text(), before)
        for other in ("8", URL.replace("demo", "else")):
            self.assertIn("no unfinished", self.find("ok", other)["reason"])
        self.change(run, "round.json", outcome="completed")
        self.assertIn("no unfinished", self.find("ok")["reason"])

    def test_a_number_needs_a_checkout_to_name_its_repo(self):
        self.prepare("ok", "7")
        self.assertIn("no GitHub remote", self.find("again", cwd=self.home)["reason"])

    def test_several_rounds_are_asked_about(self):
        runs = {self.prepare("ok", "7")["run_id"] for _ in range(2)}
        self.assertEqual({r["run_id"] for r in self.find("ask")["rounds"]}, runs)

    def test_a_round_from_another_version_is_only_listed(self):
        run = self.prepare("ok", "7")["run_id"]
        self.change(run, "meta.json", co_review_version="0.0.1")
        self.assertEqual(self.find("ok")["other_versions"], [run])
        mine = self.prepare("ok", "7")["run_id"]
        reply = self.find("ok")
        self.assertEqual((reply["run_id"], reply["other_versions"]), (mine, [run]))


# What `collect` and `record` both do with a child's ID, without a round around it.
COPY = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("driver", sys.argv[1])
driver = importlib.util.module_from_spec(spec)
sys.modules["driver"] = driver
spec.loader.exec_module(driver)
run, child, attempt, reviewer, stopped = json.loads(sys.argv[2])
try:
    path, _ = driver.copy_reply(run, child, attempt, reviewer, stopped)
    said = {"result": "ok", "saved": path}
except driver.record.InputError as exc:
    said = {"result": "invalid", "reason": str(exc)}
except driver.Unbound as exc:
    said = {"result": "again", "reason": exc.reason, "step": exc.step}
except driver.Done as done:
    said = done.answer
print(json.dumps(said))
"""


class ChildReplyTests(RoundCase):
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

    def copy(self, reviewer="book", child=None, attempt=1, stopped=False):
        given = json.dumps([RUN, child or self.AGENT, attempt, reviewer, stopped])
        proc = subprocess.run(
            [sys.executable, "-c", COPY, str(SCRIPT), given],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def save(self, result, reviewer="book", **given):
        """Copy a reply, the reconciler's when `reviewer` is None."""
        reply = self.copy(reviewer, **given)
        self.assertEqual(reply["result"], result, reply)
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
            self.save("ok", "agy", child=self.THREAD),
            (f"agy.{RUN}.out", "Found it.\n"),
        )
        (self.folder / f"agy.{RUN}.out").unlink()
        # A T3 thread's ID can also be a plain UUID.
        uuid = "dc52428b-7516-4338-bb66-09f11f56ad4f"
        (self.home / "thread.id").write_text(uuid)
        self.save("ok", "agy", child=uuid)
        (self.folder / f"agy.{RUN}.out").unlink()
        reason = self.save("again", "agy", child="thread:other")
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
        reason = self.save("again", "agy", child=self.THREAD)
        self.assertIn("launch prompt", reason)
        # A marker quoted in the reply does not count.
        self.transcript("Review.", *self.says(self.prompt()))
        self.assertIn("launch prompt", self.save("again"))
        self.transcript(self.prompt(attempt=2), *self.says("Found it."))
        self.save("ok", attempt=2)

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
        for changes in (
            {"status": "running", "activeRunId": "r1"},
            {"status": "failed"},
            {"latestRunId": "r2"},
        ):
            with self.subTest(changes):
                self.thread(self.prompt("reviewer=agy"), "Found it.", **changes)
                reason = self.save("again", "agy", child=self.THREAD)
                self.assertIn("not finished", reason)
        (self.home / "thread.json").write_text('{"thread": {}, "messages": []}')
        reason = self.save("again", "agy", child=self.THREAD)
        self.assertIn("not finished", reason)
        self.thread(self.prompt("reviewer=agy"), "It.", "REVIEW_COMPLETE: FINDINGS")
        self.assertIn("no findings", self.save("again", "agy", child=self.THREAD))
        for output in ("not json", "[]", "{}", '{"thread": {}, "messages": [{}]}'):
            with self.subTest(output):
                (self.home / "thread.json").write_text(output)
                reason = self.save("again", "agy", child=self.THREAD)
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
                self.assertIn("not valid", self.save("again", None))
        for reply in (self.VERDICTS, f"```json\n{self.VERDICTS}\n```"):
            self.transcript(prompt, *self.hands_back(reply))
            self.assertEqual(
                self.save("ok", None),
                (f"reconciler.{RUN}.json", self.VERDICTS + "\n"),
            )
            (self.folder / f"reconciler.{RUN}.json").unlink()
        self.mapping.unlink()
        self.assertIn("no saved labels", self.save("again", None))

    def codex_child(self, reply="Found it.", who="reviewer=agy", attempt=1, **meta):
        """A sub-agent named as the driver names it, whatever its reply says."""
        marker = f"co-review-child: run={RUN} {who} attempt={attempt}"
        digest = hashlib.sha256(marker.encode()).hexdigest()[:12]
        name = f"{who.partition('=')[2]}_{attempt}_{digest}"
        return self.native(name, self.turn(reply.replace("MARKER", marker)), **meta)

    def test_a_codex_child_is_known_by_its_lead_its_name_and_its_marker(self):
        self.codex()
        child = self.codex_child("\nMARKER\nFound\nit.")
        self.assertEqual(
            self.save("ok", "agy", child=child), (f"agy.{RUN}.out", "Found\nit.\n")
        )
        (self.folder / f"agy.{RUN}.out").unlink()
        self.assertIn("not named", self.save("again", child=child))
        reason = self.save("again", "agy", child=child, attempt=2)
        self.assertIn("not named", reason)
        self.assertIn("not the path", self.save("again", "agy", child=child[6:]))
        # Codex shows the lead another ID too, which looks like a T3 thread's.
        self.assertIn("spawn_agent", self.copy("agy", child=self.LEAD)["next"])
        for said, why in (
            ("Found it.", "marker line"),
            ("It says:\nMARKER\nFound it.", "marker line"),
            ("MARKER", "nothing but"),
            ("MARKER and more\nFound it.", "another prompt"),
            ("", "without a reply"),
        ):
            with self.subTest(said=said):
                self.codex_child(said)
                self.assertIn(why, self.save("again", "agy", child=child))
        for changes in (
            {"forked_from_id": self.LEAD},
            {"session_id": "other"},
            {"parent_thread_id": "other"},
            {"agent_path": "/root/other"},
            {"agent_path": f"/root/x{child}"},
        ):
            with self.subTest(changes):
                self.codex_child("MARKER\nFound it.", **changes)
                self.save("again", "agy", child=child)
        self.codex_child("Found it.")
        self.assertEqual(self.copy("agy", child=child)["step"], "ask")
        self.codex_child("MARKER\nFound it.")
        self.codex_child("MARKER\nFound it.", file="2")
        self.assertIn("2 files", self.save("again", "agy", child=child))

    def test_a_codex_file_from_before_the_run_is_not_its_child(self):
        self.codex()
        # Files are dated by local time, so the day before the run's still counts.
        child = self.codex_child("MARKER\nFound it.", day="2000/12/30")
        self.assertIn("0 files", self.save("again", "agy", child=child))
        self.codex_child("MARKER\nFound it.", day="2000/12/31")
        self.save("ok", "agy", child=child)

    def test_only_a_codex_childs_latest_turn_counts(self):
        self.codex()
        first = self.codex_child("MARKER\nOne.")
        name = first.rpartition("/")[2]
        marker = f"co-review-child: run={RUN} reviewer=agy attempt=1"
        done = self.turn(f"{marker}\nOne.")
        self.native(name, done, self.turn(number=2, end=None))
        reason = self.save("again", "agy", child=first, stopped=True)
        self.assertIn("stopped before", reason)
        for second, why in (
            (self.turn(number=2, end=None), "not finished"),
            (self.turn(number=2, end="turn_aborted"), "stopped"),
            (self.turn("Two.", number=2), "marker line"),
        ):
            self.native(name, done, second)
            self.assertIn(why, self.save("again", "agy", child=first))
        self.native(name, done, self.turn(f"{marker}\nTwo.", number=2))
        self.assertEqual(self.save("ok", "agy", child=first)[1], "Two.\n")

    def test_a_codex_child_is_refused_where_its_lead_cannot_be_seen(self):
        self.codex()
        child = self.codex_child("MARKER\nFound it.")
        del self.env["CODEX_THREAD_ID"]
        self.assertIn("not both set", self.save("again", "agy", child=child))
        self.codex()
        shutil.rmtree(self.home / ".codex")
        self.assertIn("no folder", self.save("again", "agy", child=child))

    def test_an_unknown_run_reviewer_or_child_is_refused(self):
        self.assertIn("plan", self.save("again", "codex"))
        self.assertIn("0 transcripts", self.save("again"))
        self.meta.unlink()
        self.assertIn("no saved identity", self.save("invalid"))
        run = ("record", "--run", RUN, "--child")
        for argv in ((*run, "../x"), (*run, self.AGENT, "--attempt", "0"), run[:3]):
            self.assertEqual(self.drive(*argv).returncode, 2)


class CounterTests(RoundCase):
    """The baseline's counter must read this driver's real commands and output."""

    def test_the_counter_recognises_a_real_round(self):
        counter = self.counter()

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
