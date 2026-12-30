#!/usr/bin/env python3
"""Hermetic tests for scripts/coreview-codex-access.py.

Each case builds a review the way co-review does: a real git checkout, the
run's saved record, `coreview-dispatch.py input`, then the line
`coreview-dispatch.py command codex` prints, run in a shell. HOME is a temp
dir. codex is a fake executable that reads the CODEX_HOME it is given and
talks to the real confined reader named there. No network, no model call.
"""

import fcntl
import hashlib
import importlib.util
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

ROOT = Path(__file__).resolve().parents[1]
DISPATCH = ROOT / "scripts" / "coreview-dispatch.py"
ACCESS = ROOT / "scripts" / "coreview-codex-access.py"
INPUTS = ROOT / "scripts" / "co-review-record-inputs.py"
READER = ROOT / "scripts" / "co-review-snapshot-reader.py"
RUBRIC = (ROOT / "skills" / "co-review" / "review_prompt.md").read_text()
RUN = "2026-12-25T15-02-11Z-a3f9"
REPO = "octo/widgets"
MODEL = "gpt-6.1-terra"
# Any wait here ends when the thing waited for happens; this only bounds a hang.
HANG = 60

# MODE picks one way for the codex under test to misbehave. Every `exec` call
# is appended to $HOME/calls.jsonl.
FAKE_CODEX = textwrap.dedent(
    """\
    import json, os, re, subprocess, sys, time
    args, mode = sys.argv[1:], os.environ.get("MODE", "")
    home = os.environ["HOME"]
    codex_home = os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")

    def server():
        text = open(os.path.join(codex_home, "config.toml")).read()
        table = text.split("[mcp_servers.snapshot]")[1]
        command = json.loads(re.search(r"^command = (.*)$", table, re.M)[1])
        return command, json.loads(re.search(r"^args = (.*)$", table, re.M)[1])

    def models(**extra):
        slug = "other" if mode == "unlisted-model" else "gpt-6.1-terra"
        if mode == "no-effort-flag":
            slug = "gpt-6.3-astra"
        entry = dict(slug=slug, default_reasoning_level="low", **extra)
        print(json.dumps({"models": [entry]}))

    if args[:3] == ["debug", "models", "--bundled"]:
        models(apply_patch_tool_type="freeform")
    elif args[:2] == ["debug", "models"]:
        models(**({"apply_patch_tool_type": "x"} if mode == "apply-patch" else {}))
    elif args == ["login", "status"]:
        sys.exit(mode == "logged-out")
    elif args[:2] == ["features", "list"]:
        print("shell_tool stable", "true" if mode == "shell-on" else "false")
        print("view_image stable false\\nunified_exec stable true\\nshiny new true")
    elif args[:2] == ["mcp", "list"]:
        command, argv = server()
        out = [dict(name="snapshot", transport=dict(command=command, args=argv))]
        if mode == "second-server":
            out.append(dict(name="files", transport={}))
        print(json.dumps(out))
    elif args == ["exec", "--help"]:
        print("--model")
    elif args[0] == "exec":
        with open(os.path.join(codex_home, "config.toml")) as fh:
            top = fh.read().split("[")[0]
        effort = re.search(r'^model_reasoning_effort = "(.*)"$', top, re.M)
        call = dict(argv=args, cwd=os.getcwd(), stdin=sys.stdin.read(),
                    effort=effort and effort[1])
        with open(os.path.join(home, "calls.jsonl"), "a") as fh:
            fh.write(json.dumps(call) + "\\n")
        if "--json" not in args:
            print("DIFF-ONLY REVIEW")
            sys.exit(0)
        if mode in ("no-start", "no-start-exit-0"):
            sys.exit(mode == "no-start")

        def event(**fields):
            print(json.dumps(fields), flush=True)

        event(type="turn.started")
        if mode == "hang":
            open(os.path.join(home, "hanging"), "w").write(str(os.getpid()))
            time.sleep(600)
        if mode == "refused":
            event(type="turn.failed", error=dict(message="unexpected status 404"))
            sys.exit(1)
        command, argv = server()
        asks = json.load(open(os.path.join(home, "asks.json")))
        lines = [
            json.dumps(dict(jsonrpc="2.0", id=n, method="tools/call",
                            params=dict(name="read_file", arguments=dict(path=p))))
            for n, p in enumerate(asks)
        ]
        got = subprocess.run([command, *argv], input="\\n".join(lines) + "\\n",
                             capture_output=True, text=True, check=True).stdout
        with open(os.path.join(home, "answers.json"), "w") as fh:
            json.dump([json.loads(x)["result"] for x in got.splitlines()], fh)
        event(type="item.completed", item=dict(type="tool_call", tool="exec"))
        event(type="item.completed", item=dict(type="mcp_tool_call", server="snapshot"))
        if mode == "other-tool":
            event(type="item.completed", item=dict(type="tool_call", tool="open_page"))
        if mode == "ran-a-command":
            event(type="item.completed", item=dict(type="command_execution"))
        if mode == "new-item-type":
            event(type="item.completed", item=dict(type="some_new_tool"))
        if mode == "torn-log":
            with open(argv[argv.index("--read-log") + 1], "a") as fh:
                fh.write('{"tool": "read_f')
        if mode == "refreshed-login":
            open(os.path.join(codex_home, "auth.json"), "w").write("NEW LOGIN")
        with open(args[args.index("-o") + 1], "w") as fh:
            fh.write("REPO REVIEW\\nREVIEW_COMPLETE: PASS")
        event(type="turn.completed")
    """
)


class AccessCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.claude = self.home / ".claude"
        self.runs = self.claude / "co-review-input"
        self.runs.mkdir(parents=True, mode=0o700)
        self.work = self.claude / "co-review-snapshots"
        self.opt_in_file = self.claude / "co-review-repo-access.json"
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        (codex_home / "auth.json").write_text("LOGIN")
        self.config = codex_home / "config.toml"
        self.config.write_text('model_reasoning_effort = "high"\n')
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "codex"
        fake.write_text(f"#!{sys.executable}\n{FAKE_CODEX}")
        fake.chmod(0o755)
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            AGENT_GUIDANCE_DIR=str(self.tmp / "none"),
        )
        self.env.pop("CODEX_HOME", None)
        self.repo = self.tmp / "widgets"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("remote", "add", "origin", f"https://github.com/{REPO}.git")
        (self.repo / "caller.py").write_text("OUTSIDE THE DIFF\n")
        (self.repo / "a.py").write_text("one\n")
        self.git("add", "a.py", "caller.py")
        self.git("commit", "-q", "-m", "base")
        self.git("switch", "-q", "-c", "work")
        (self.repo / "a.py").write_text("one\ntwo\n")
        self.git("commit", "-q", "-am", "work")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.secret = self.home / "secret.txt"
        self.secret.write_text("PRIVATE")
        self.ask("caller.py")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def ask(self, *paths):
        """What the fake codex reads through the reader."""
        (self.home / "asks.json").write_text(json.dumps(paths))

    def script(self, path, *args):
        p = subprocess.run(
            [sys.executable, str(path), *map(str, args)],
            env=self.env,
            cwd=self.repo,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def opt_in(self, reviewers=("codex",), repo="Octo/Widgets"):
        self.opt_in_file.write_text(json.dumps({repo: list(reviewers)}))

    def init(self, *flags, local=False):
        base = self.git("rev-parse", "main").strip()
        common = ["--run-id", RUN, "--repo", REPO, "--head-sha", self.head]
        common += ["--coordinator-model", "claude-opus-5-6", *flags]
        if local:
            common += ["--local", "--base-sha", base, "--diff-lines", "1"]
        else:
            view = self.tmp / "view.json"
            view.write_text(
                json.dumps(
                    dict(
                        headRefOid=self.head,
                        baseRefOid=base,
                        baseRefName="main",
                        additions=1,
                        deletions=0,
                    )
                )
            )
            common += ["--pr", "7", "--metadata", str(view)]
        self.script(INPUTS, "init", *common)

    def build_input(self, local=False):
        if local:
            what = ["--local"]
        else:
            raw = self.tmp / "raw.diff"
            raw.write_text(self.git("diff", "main", "work"))
            what = ["--pr", "7", "--repo", REPO, "--raw", str(raw)]
        out = self.script(DISPATCH, "input", *what, "--head", self.head, "--run", RUN)
        self.input = json.loads(out)["input"]

    def command(self, *flags):
        return self.script(
            DISPATCH, "command", "codex", "--input", self.input, "--run", RUN, *flags
        )

    def ready(self, local=False):
        """An opted-in review, up to the line that runs codex."""
        self.opt_in()
        self.init(local=local)
        self.build_input(local)
        line = self.command()
        self.assertIn(ACCESS.name, line)
        return line

    def shell(self, line, mode=""):
        subprocess.run(
            ["bash", "-c", line], env=dict(self.env, MODE=mode), timeout=HANG
        )

    def calls(self):
        log = self.home / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(x) for x in log.read_text().splitlines()]

    def out(self, suffix="out"):
        return (self.runs / f"codex.{RUN}.{suffix}").read_text()

    def recorded(self):
        where = self.runs / "record" / f"{RUN}.inputs" / "codex-access.json"
        return json.loads(where.read_text())

    def leftovers(self):
        if not self.work.exists():
            return []
        return [p.name for p in self.work.iterdir() if p.name != ".lock"]


class RepoAccess(AccessCase):
    def test_an_opted_in_review_reads_the_copy_and_nothing_else(self):
        line = self.ready()
        # A later edit must not reach codex: the copy is of the commit.
        (self.repo / "caller.py").write_text("EDITED LATER\n")
        self.ask("caller.py", str(self.secret), "../../../secret.txt", ".git/config")
        self.shell(line)

        self.assertEqual(self.out(), "REPO REVIEW\nREVIEW_COMPLETE: PASS\n")
        self.assertRegex(self.out("time"), r"^\d+\n\d+ exit=0\n$")
        answers = json.loads((self.home / "answers.json").read_text())
        self.assertEqual([a["isError"] for a in answers], [False, True, True, True])
        self.assertIn("OUTSIDE THE DIFF", json.dumps(answers[0]))
        self.assertNotIn("PRIVATE", json.dumps(answers))

        (call,) = self.calls()
        self.assertEqual(call["effort"], "high")  # the operator's setting
        ordinary = Path(self.input).read_text()
        diff = ordinary[len(RUBRIC) :]
        self.assertTrue(call["stdin"].endswith(diff))
        self.assertIn("read_file", call["stdin"][: -len(diff)])
        self.assertNotIn("Review only what is below", call["stdin"])

        self.assertEqual(self.leftovers(), [])
        self.assertEqual(
            self.recorded(),
            dict(
                context="repo",
                opted_in=True,
                reason="exit 0",
                route="cli",
                started=True,
                files_opened=1,
                tool_calls=4,
            ),
        )
        # The review's label carries what the dispatch recorded.
        label = ["label", "--run-id", RUN, "--label", "Reviewer B"]
        self.script(INPUTS, *label, "--reviewer", "codex")
        mapping = self.runs / "record" / f"{RUN}.inputs" / "mapping.json"
        saved = json.loads(mapping.read_text())["Reviewer B"]
        self.assertEqual(saved["context"], "repo")

    def test_a_torn_read_log_does_not_cost_the_review(self):
        self.shell(self.ready(), "torn-log")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.out(), "REPO REVIEW\nREVIEW_COMPLETE: PASS\n")
        self.assertEqual(self.recorded()["files_opened"], 1)

    def test_a_local_review_reads_the_working_tree_the_diff_came_from(self):
        (self.repo / "new.py").write_text("UNTRACKED\n")
        line = self.ready(local=True)
        self.ask("new.py")
        self.shell(line)
        self.assertIn("UNTRACKED", (self.home / "answers.json").read_text())

        for name in ("a.py", "new.py"):  # tracked, untracked
            with self.subTest(edited=name):
                before = (self.repo / name).read_text()
                (self.repo / name).write_text("EDITED SINCE\n")
                self.shell(line)
                self.assertEqual(self.out(), "DIFF-ONLY REVIEW\n")
                self.assertIn("working tree changed", self.recorded()["reason"])
                (self.repo / name).write_text(before)

    def test_a_refreshed_login_reaches_the_operator(self):
        self.shell(self.ready(), "refreshed-login")
        auth = self.home / ".codex" / "auth.json"
        self.assertEqual(auth.read_text(), "NEW LOGIN")

    def test_a_review_that_fails_after_it_started_is_not_run_again(self):
        self.shell(self.ready(), "refused")
        self.assertEqual(len(self.calls()), 1)
        self.assertRegex(self.out("time"), r"exit=1\n$")
        # coreview_classify.py reads the model rejection from this line.
        self.assertRegex(self.out("err"), r"(?m)^ERROR: unexpected status 404")
        self.assertEqual(self.recorded()["context"], "repo")


class DiffOnly(AccessCase):
    def assert_ordinary(self, reason):
        """`command codex` prints the diff-only line, and says why."""
        line = self.command()
        if reason:
            self.assertEqual(self.recorded()["context"], "diff")
            self.assertIn(reason, self.recorded()["reason"])
        self.assertNotIn(ACCESS.name, line)
        self.assertEqual(line, self.command("--diff-only"))

    def test_only_the_owners_opt_in_opens_the_repo(self):
        self.init()
        self.build_input()
        inside = self.repo / "opt-in.json"
        inside.write_text(json.dumps({REPO: ["codex"]}))
        link = self.tmp / "link"
        link.symlink_to(inside)
        cases = {
            "not opted in": lambda: None,
            "is not opted in": lambda: self.opt_in(repo="octo/other"),
            "repo is not opted in": lambda: self.opt_in(["agy"]),
            "not a list": lambda: self.opt_in_file.write_text(f'{{"{REPO}": "codex"}}'),
            "JSONDecodeError": lambda: self.opt_in_file.write_text("{"),
            "inside the reviewed": lambda: os.replace(link, self.opt_in_file),
        }
        for reason, arrange in cases.items():
            with self.subTest(reason):
                arrange()
                self.assert_ordinary(reason)

    def test_a_post_review_never_opens_the_repo(self):
        self.opt_in()
        self.init("--post")
        self.build_input()
        self.assert_ordinary("--post")

    def test_a_run_that_does_not_match_its_record_stays_on_the_diff(self):
        self.opt_in()
        self.build_input()
        with self.subTest("no saved record"):
            self.assert_ordinary(None)
        self.init()
        report = Path(f"{self.input}.json")
        good = json.loads(report.read_text())
        for field, value, reason in (
            ("head", "f" * 40, "different heads"),
            ("repo", "octo/other", "different repos"),
            ("local", True, "different modes"),
            ("input", "/elsewhere", "not the run's input"),
            ("checkout", None, "no checkout"),
        ):
            with self.subTest(field):
                report.write_text(json.dumps(dict(good, **{field: value})))
                self.assert_ordinary(reason)
        report.write_text(json.dumps(good))
        with self.subTest("a checkout of another repo"):
            self.git("remote", "set-url", "origin", "https://github.com/octo/x.git")
            self.assert_ordinary("no GitHub remote")

    def test_every_failed_setup_runs_the_ordinary_command(self):
        line = self.ready()
        self.shell(self.command("--diff-only"))
        ordinary = self.calls()[0]
        self.assertEqual(ordinary["stdin"], Path(self.input).read_text())
        log = self.home / "calls.jsonl"

        def fall_back(name, reason, mode=""):
            with self.subTest(name):
                log.unlink()
                self.shell(line, mode)
                # Its effort comes from the operator's config, which some cases edit.
                last = dict(self.calls()[-1], effort=ordinary["effort"])
                self.assertEqual(last, ordinary)
                self.assertEqual(self.out(), "DIFF-ONLY REVIEW\n")
                self.assertRegex(self.out("time"), r"exit=0\n$")
                self.assertEqual(self.recorded()["context"], "diff")
                self.assertIn(reason, self.recorded()["reason"])
                self.assertEqual(self.leftovers(), [])

        fall_back("codex exits before a turn", "did not start", "no-start")
        fall_back("codex does nothing", "did not start", "no-start-exit-0")
        fall_back("a command tool is on", "shell_tool", "shell-on")
        fall_back("a second MCP server", "other than the reader", "second-server")
        fall_back("apply_patch is still there", "apply_patch", "apply-patch")
        fall_back("the model is not listed", "does not list", "unlisted-model")
        fall_back("codex ran a command", "thrown away", "ran-a-command")
        fall_back("another tool", "open_page", "other-tool")
        fall_back("an item type not known", "some_new_tool", "new-item-type")
        self.config.write_text('model_provider = "mine"\n')
        fall_back("a provider of the operator's", "model_provider")
        self.config.write_text("")
        (self.home / ".codex" / "auth.json").unlink()
        fall_back("no login to copy", "auth.json")
        (self.home / ".codex" / "auth.json").write_text("LOGIN")
        self.opt_in_file.unlink()
        fall_back("opted out since the line was printed", "not opted in")


class HostRoute(AccessCase):
    """A review whose reviewers a host (T3) launches."""

    def hosted(self, *flags):
        return json.loads(self.command("--route", "t3", *flags))

    def assert_refused(self, why, *flags):
        base = ["command", "codex", "--input", self.input, "--run", RUN]
        got = subprocess.run(
            [sys.executable, str(DISPATCH), *base, *flags],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual((got.returncode, got.stdout), (2, ""))
        self.assertIn(why, got.stderr)

    def row(self):
        state = self.runs / "record" / f"{RUN}.inputs"
        (row,) = json.loads((state / "meta.json").read_text())["reviewers"]
        return row

    def record_reviewer(self, *flags, ran=("ran", "--model", MODEL)):
        base = ["reviewer", "--run-id", RUN, "--name", "codex", "--replace"]
        base += ["--disposition", *ran]
        return subprocess.run(
            [sys.executable, str(INPUTS), *base, *flags],
            env=self.env,
            capture_output=True,
            text=True,
        )

    def assert_ran_once_from_the_command_line(self, context):
        saved = self.recorded()
        self.assertEqual((saved["route"], saved["context"]), ("cli", context))
        self.assertRegex(self.out("time"), r"^\d+\n\d+ exit=0\n$")
        # Nothing is given out to launch once codex has run, on either route.
        for flags in (["--route", "t3"], ["--route", "t3", "--diff-only"],
                      [], ["--diff-only"]):  # fmt: skip
            self.assert_refused("already ran", *flags)
        self.assertEqual(self.recorded(), saved)

        # The ledger row takes the route codex used, whatever the review's was.
        wrong = self.record_reviewer("--route", "t3")
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("contradicts codex's dispatch", wrong.stderr)
        self.assertEqual(self.record_reviewer().returncode, 0)
        self.assertEqual(self.row()["route"], "cli")
        self.script(
            INPUTS,
            *["label", "--run-id", RUN, "--label", "Reviewer B"],
            *["--reviewer", "codex"],
        )
        mapping = self.runs / "record" / f"{RUN}.inputs" / "mapping.json"
        label = json.loads(mapping.read_text())["Reviewer B"]
        self.assertEqual(label["context"], context)

    def test_an_opted_in_review_runs_codex_from_the_command_line(self):
        line = self.ready()
        got = self.hosted()
        self.assertEqual((got["route"], got["dispatch"]), ("cli", "cli"))
        self.assertEqual(got["command"], line)  # the ordinary confined dispatch
        self.assertEqual(self.calls(), [])  # asking launches nothing
        self.shell(got["command"])
        self.assertEqual(self.out(), "REPO REVIEW\nREVIEW_COMPLETE: PASS\n")
        self.assertEqual(len(self.calls()), 1)
        self.assert_ran_once_from_the_command_line("repo")

    def test_access_that_fails_after_the_move_stays_on_the_command_line(self):
        self.ready()
        self.shell(self.hosted()["command"], "shell-on")
        self.assertEqual(self.out(), "DIFF-ONLY REVIEW\n")
        self.assertEqual(len(self.calls()), 1)
        self.assert_ran_once_from_the_command_line("diff")

    def assert_host(self, reason, *flags):
        got = self.hosted(*flags)
        self.assertEqual((got["route"], got["dispatch"]), ("t3", "host"))
        self.assertNotIn("command", got)
        self.assertEqual(self.calls(), [])
        saved = self.recorded()
        self.assertEqual((saved["route"], saved["context"]), ("t3", "diff"))
        self.assertIn(reason, saved["reason"])

    def test_a_host_answer_stands_for_the_run(self):
        self.ready()
        self.env["MODE"] = "logged-out"
        self.assert_host("not logged in")
        saved = self.recorded()
        # The host may have launched codex by now, so a command line that has
        # since become usable must not be given the review too.
        self.env["MODE"] = ""
        self.assertEqual(self.hosted()["dispatch"], "host")
        self.assert_refused("given to the host")
        self.assert_refused("given to the host", "--route", "other-host")
        self.assertEqual(self.recorded(), saved)

        wrong = self.record_reviewer("--route", "cli")
        self.assertIn("contradicts codex's dispatch", wrong.stderr)
        for flags in ([], ["--route", "t3"]):
            self.assertEqual(self.record_reviewer(*flags).returncode, 0)
            self.assertEqual(self.row()["route"], "t3")

        # Corrected to a failure, the row names no model: the ledger refuses one.
        failed = self.record_reviewer(ran=("failed", "--reason", "cut short"))
        self.assertEqual(failed.returncode, 0, failed.stderr)
        self.assertNotIn("model", self.row())

    def test_can_answers_as_the_dispatch_would_and_saves_nothing(self):
        self.opt_in()
        self.init()
        self.build_input()

        def can():
            argv = ["can", "--run", RUN, "--input", self.input, "--model", MODEL]
            p = subprocess.run(
                [sys.executable, str(ACCESS), *argv],
                env=self.env,
                cwd=self.repo,
                capture_output=True,
                text=True,
            )
            return p.returncode, p.stdout.strip()

        self.assertEqual(can(), (0, ""))
        self.env["MODE"] = "logged-out"
        code, why = can()
        self.assertEqual(code, 3)
        self.assertIn("not logged in", why)
        sidecar = self.runs / "record" / f"{RUN}.inputs" / "codex-access.json"
        self.assertFalse(sidecar.exists())
        # Once the host has it, no later yes can take it back.
        self.assert_host("not logged in")
        self.env["MODE"] = ""
        self.assertEqual(can()[0], 3)

    def test_a_repo_not_opted_in_stays_with_the_host(self):
        self.init()
        self.build_input()
        self.assert_host("not opted in")

    def test_a_post_review_stays_with_the_host(self):
        self.opt_in()
        self.init("--post")
        self.build_input()
        self.assert_host("--post")

    def test_a_command_line_that_cannot_take_over_leaves_the_host(self):
        self.ready()
        self.assert_host("--diff-only", "--diff-only")
        sidecar = self.runs / "record" / f"{RUN}.inputs" / "codex-access.json"
        for mode, reason in (
            ("logged-out", "not logged in"),
            ("unlisted-model", "does not list"),
        ):
            with self.subTest(mode):
                self.env["MODE"] = mode
                sidecar.unlink()  # a host answer stands for the run
                self.assert_host(reason)
        self.env["MODE"] = ""
        with self.subTest("the model this review needs"):
            sidecar.unlink()
            self.assert_host("does not list gpt-9", "--model", "gpt-9")
        with self.subTest("no --effort flag"):
            self.env["MODE"] = "no-effort-flag"
            sidecar.unlink()
            self.assert_host("has no --effort flag", "--model", "gpt-6.3-astra")
            self.env["MODE"] = ""
        with self.subTest("no path to run it from"):
            rules = [f"Bash({verb} \"{self.home}/{d}\")" for d in "ab" for verb in
                     ("mkdir -p", "cd")]  # fmt: skip
            settings = self.claude / "settings.json"
            settings.write_text(json.dumps({"permissions": {"allow": rules}}))
            sidecar.unlink()
            self.assert_host("conflicting paths")
            settings.unlink()
        with self.subTest("no login file"):
            auth = self.home / ".codex" / "auth.json"
            auth.unlink()
            sidecar.unlink()
            self.assert_host("auth.json")
            auth.write_text("LOGIN")
        with self.subTest("not installed"):
            only_git = self.tmp / "only-git"
            only_git.mkdir()
            git = shutil.which("git")
            assert git is not None
            (only_git / "git").symlink_to(git)
            self.env["PATH"] = str(only_git)
            sidecar.unlink()
            self.assert_host("not installed")


class Cleanup(AccessCase):
    def wait_for(self, ready, what):
        deadline = time.monotonic() + HANG
        while not ready():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.02)

    def test_an_interrupted_review_stops_codex_and_removes_the_copy(self):
        # The runner itself, as the harness signals it.
        line = self.ready()
        found = re.search(r"(python3 .*?) > \"", line)
        assert found is not None
        proc = subprocess.Popen(
            ["bash", "-c", f"exec {found[1]}"], env=dict(self.env, MODE="hang")
        )
        hanging = self.home / "hanging"
        self.wait_for(lambda: hanging.exists() and hanging.read_text(), "codex")
        self.assertEqual(len(self.leftovers()), 1)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=HANG), 128 + signal.SIGTERM)
        self.assertEqual(self.leftovers(), [])
        with self.assertRaises(ProcessLookupError):
            os.kill(int(hanging.read_text()), 0)
        self.assertEqual(len(self.calls()), 1)  # no diff-only run after a stop

    def test_a_killed_runs_copy_is_swept_and_a_live_one_kept(self):
        self.init()
        self.build_input()
        for name in ("dead", "live"):
            home = self.work / name / "codex-home"
            home.mkdir(parents=True, mode=0o700)
            (self.work / name / "exports").mkdir()
            (home / "auth.json").write_text("NEW LOGIN")
            login = dict(
                digest=hashlib.sha256(b"LOGIN").hexdigest(),
                home=str(self.home / ".codex"),
            )
            (self.work / name / "login.json").write_text(json.dumps(login))
        stuck = self.work / "stuck"  # its login cannot be copied back
        for name in ("codex-home", "cwd", "exports"):
            (stuck / name).mkdir(parents=True)
        (stuck / "login.json").write_text("{}")
        with open(self.work / "live" / "lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.command()
            self.assertEqual(sorted(self.leftovers()), ["live", "stuck"])
        self.assertEqual(
            sorted(p.name for p in stuck.iterdir()),
            ["codex-home", "lock", "login.json"],
        )
        auth = self.home / ".codex" / "auth.json"
        self.assertEqual(auth.read_text(), "NEW LOGIN")


class ResolveExe(unittest.TestCase):
    def test_skips_a_terminal_shim_directory(self):
        spec = importlib.util.spec_from_file_location("coreview_codex_access", ACCESS)
        assert spec is not None and spec.loader is not None
        access = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(access)
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / "cmux-cli-shims" / "ID"
            real = Path(tmp) / "bin"
            for d in (shim, real):
                d.mkdir(parents=True)
                exe = d / "codex"
                exe.write_text("#!/bin/sh\n")
                exe.chmod(0o755)
            path = os.pathsep.join([str(shim), str(real)])
            self.assertEqual(access.resolve_exe("codex", path), str(real / "codex"))
            # Only the shim on PATH: the name comes back unchanged.
            self.assertEqual(access.resolve_exe("codex", str(shim)), "codex")
            self.assertEqual(access.resolve_exe("/x/codex", path), "/x/codex")


if __name__ == "__main__":
    unittest.main()
