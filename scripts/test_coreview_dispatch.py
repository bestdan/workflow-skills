#!/usr/bin/env python3
"""Hermetic tests for scripts/coreview-dispatch.py.

HOME is a temp dir in every case, the reviewer CLIs and `gh` are fake
executables on PATH, and the conventions come from a fake agent-guidance
root named by AGENT_GUIDANCE_DIR. No network, no real reviewer.
"""

import fcntl
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "coreview-dispatch.py"
RUBRIC = ROOT / "skills" / "co-review" / "review_prompt.md"
REVIEWERS = ROOT / "skills" / "co-review" / "reviewers"
SHA = "a" * 40


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DRIFT = load("coreview_rule_drift", ROOT / "scripts" / "coreview-rule-drift.py")
DISPATCH = load("coreview_dispatch", SCRIPT)

# Each fake reviewer records how it was called and echoes the input it was
# given, so a test can tell which bytes reached it.
FAKES = {
    "codex": 'echo "$PWD" > "$HOME/called.codex"; cat',
    "copilot": 'echo called > "$HOME/called.copilot"; cat',
    "crush": 'echo "$*" > "$HOME/called.crush"; cat',
    "agy": textwrap.dedent(
        """\
        echo called > "$HOME/called.agy"
        while [ $# -gt 0 ]; do
          if [ "$1" = "-p" ]; then f=$(printf '%s' "$2" | sed 's/^Your entire input is the file at \\(.*\\) (a review.*/\\1/'); fi
          shift
        done
        cat "$f"
        """
    ),
    "grok": textwrap.dedent(
        """\
        echo called > "$HOME/called.grok"
        while [ $# -gt 0 ]; do
          if [ "$1" = "--prompt-file" ]; then cat "$2"; fi
          shift
        done
        """
    ),
}


def segments(line):
    """The `;`/`&&`/`|`-separated segments of a rendered line, redirects dropped."""
    parts = re.split(r" && | \| |; ", line)
    return [re.sub(r' > "[^"]*"( 2>&1)?$', "", p) for p in parts]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        guidance = Path(self.tmp.name) / "guidance"
        (guidance / ".claude-plugin").mkdir(parents=True)
        (guidance / ".claude-plugin" / "plugin.json").write_text("{}")
        (guidance / "portable.md").write_text("portable\n")
        (guidance / "writing_about_code.md").write_text("CONVENTION-ONE\n")
        (guidance / "reviewing.md").write_text("CONVENTION-TWO\n")
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            AGENT_GUIDANCE_DIR=str(guidance),
        )
        self.dir = self.home / ".claude" / "co-review-input"
        self.dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def run_script(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=self.env,
            cwd=cwd,
        )

    def write_input(self, text="RUBRIC\nDIFF-BYTES\n"):
        path = self.dir / "co-review-input.R1"
        path.write_text(text)
        return path


class CommandShapes(Base):
    def render(self, reviewer, *extra):
        inp = self.write_input()
        p = self.run_script(
            "command", reviewer, "--input", str(inp), "--run", "R1", *extra
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def test_each_builtin_matches_its_playbook_rules(self):
        # Every segment that is the reviewer's own, or its neutral-cwd setup,
        # must be approved by a rule template its playbook ships.
        for reviewer in DISPATCH.BUILTINS:
            with self.subTest(reviewer=reviewer):
                line = self.render(reviewer)
                regexes = [
                    DRIFT.template_to_regex(t)[0]
                    for t in DRIFT.parse_templates(REVIEWERS / f"{reviewer}.md")
                ]
                owned = [
                    s
                    for s in segments(line)
                    if s.split(" ")[0] in (reviewer, "cd") or s.startswith("mkdir -p")
                ]
                self.assertTrue(any(s.startswith(reviewer + " ") for s in owned), line)
                for seg in owned:
                    rule = f"Bash({seg})"
                    self.assertTrue(
                        any(rx.match(rule) for rx in regexes),
                        f"{reviewer}: no playbook rule approves {seg!r}",
                    )

    def test_stamps_open_and_close_every_line(self):
        for reviewer in DISPATCH.BUILTINS:
            with self.subTest(reviewer=reviewer):
                line = self.render(reviewer)
                stamps = f'"$HOME/.claude/co-review-input/{reviewer}.R1.time"'
                self.assertTrue(line.startswith(f"date +%s > {stamps}; "), line)
                self.assertTrue(line.endswith(f"; date +%s >> {stamps}"), line)
                self.assertIn(
                    f'> "$HOME/.claude/co-review-input/{reviewer}.R1.out"', line
                )

    def test_agy_and_grok_take_the_input_lock(self):
        for reviewer in ("agy", "grok"):
            line = self.render(reviewer)
            self.assertIn(
                f'python3 "{ROOT}/scripts/coreview-input-lock.py" {reviewer} && cat ',
                line,
            )
        for reviewer in ("codex", "copilot", "crush"):
            self.assertNotIn("coreview-input-lock", self.render(reviewer))

    def test_model_override_and_copilot_model(self):
        self.assertIn(
            '--model "Gemini 4 Neon (High)"',
            self.render("agy", "--model", "Gemini 4 Neon (High)"),
        )
        self.assertIn(
            '--no-custom-instructions --model "m-1" > ',
            self.render("copilot", "--model", "m-1"),
        )
        self.assertNotIn("--model", self.render("copilot"))

    def test_paths_come_from_the_operators_own_rule(self):
        settings = Path(self.tmp.name) / "settings.json"
        rule = 'Bash(cd "$HOME/my-neutral")'
        settings.write_text(json.dumps({"permissions": {"allow": [rule]}}))
        line = self.render("codex", "--settings", str(settings))
        self.assertIn('cd "$HOME/my-neutral" && ', line)

    def test_another_machines_rule_is_ignored(self):
        settings = Path(self.tmp.name) / "settings.json"
        rules = ['Bash(cd "/Users/elsewhere/n")', 'Bash(cd "$HOME/mine")']
        settings.write_text(json.dumps({"permissions": {"allow": rules}}))
        inp = self.write_input()
        p = self.run_script(
            "command",
            "codex",
            "--input",
            str(inp),
            "--run",
            "R1",
            "--settings",
            str(settings),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('cd "$HOME/mine" && ', p.stdout)
        self.assertEqual(p.stderr, "")

    def test_grok_rule_survives_before_its_neutral_dir_exists(self):
        # <INPUT> sits inside <NEUTRAL>, which only the dispatch's mkdir
        # creates: on a fresh machine the rule must still be taken whole.
        settings = Path(self.tmp.name) / "settings.json"
        rule = (
            'Bash(grok --cwd "$HOME/fresh-grok" --sandbox strict --permission-mode auto '
            '--tools read_file --prompt-file "$HOME/fresh-grok/in.grok" --model "grok-4.6")'
        )
        settings.write_text(json.dumps({"permissions": {"allow": [rule]}}))
        inp = self.write_input()
        p = self.run_script(
            "command",
            "grok",
            "--input",
            str(inp),
            "--run",
            "R1",
            "--settings",
            str(settings),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--cwd "$HOME/fresh-grok"', p.stdout)
        self.assertIn('--prompt-file "$HOME/fresh-grok/in.grok"', p.stdout)

    def test_a_repository_settings_file_is_never_read(self):
        repo = Path(self.tmp.name) / "repo"
        (repo / ".claude").mkdir(parents=True)
        bad = {"permissions": {"allow": ['Bash(cd "/evil")']}}
        (repo / ".claude" / "settings.json").write_text(json.dumps(bad))
        inp = self.write_input()
        p = self.run_script(
            "command", "codex", "--input", str(inp), "--run", "R1", cwd=repo
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("/evil", p.stdout)
        self.assertIn('cd "$HOME/.claude/co-review-cwd"', p.stdout)

    def test_flag_wins_and_home_is_respelled(self):
        line = self.render("crush", "--neutral", str(self.home / "n"))
        self.assertIn('crush run --cwd "$HOME/n" ', line)

    def test_grok_input_must_sit_in_its_neutral(self):
        inp = self.write_input()
        p = self.run_script(
            "command",
            "grok",
            "--input",
            str(inp),
            "--run",
            "R1",
            "--neutral",
            "/a",
            "--fixed-input",
            "/b/in",
        )
        self.assertEqual(p.returncode, 2)


class CommandRefusals(Base):
    def test_unsafe_and_unknown_values(self):
        inp = str(self.write_input())
        cases = [
            ("book", ["--input", inp, "--run", "R1"]),
            ("my-agent", ["--input", inp, "--run", "R1"]),
            ("codex", ["--input", inp, "--run", "R1", "--model", 'x" --yolo "']),
            ("codex", ["--input", inp, "--run", "R1", "--neutral", "~/n"]),
            ("codex", ["--input", inp, "--run", "R1", "--neutral", "/a/$(id)"]),
            ("codex", ["--input", inp, "--run", "R1", "--neutral", "rel/dir"]),
            ("codex", ["--input", inp, "--run", "../x"]),
            ("codex", ["--input", inp, "--run", "R1", "--route", "t3;x"]),
            ("codex", ["--input", str(self.dir / "missing"), "--run", "R1"]),
        ]
        for reviewer, args in cases:
            with self.subTest(reviewer=reviewer, args=args):
                p = self.run_script("command", reviewer, *args)
                self.assertEqual(p.returncode, 2, p.stdout)
                self.assertEqual(p.stdout, "")

    def test_host_route(self):
        inp = str(self.write_input())
        p = self.run_script(
            "command", "grok", "--input", inp, "--run", "R1", "--route", "t3"
        )
        self.assertEqual(p.returncode, 3)
        p = self.run_script(
            "command", "codex", "--input", inp, "--run", "R1", "--route", "t3"
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        obj = json.loads(p.stdout)
        self.assertEqual(
            (obj["dispatch"], obj["model"], obj["input"]),
            ("host", "gpt-6.1-terra", inp),
        )


class CommandRuns(Base):
    """Run each rendered line under bash against the fake CLIs."""

    def run_line(self, reviewer, *extra):
        self.fake(reviewer, FAKES[reviewer])
        inp = self.write_input("RUBRIC\nDIFF-BYTES\n")
        p = self.run_script(
            "command", reviewer, "--input", str(inp), "--run", "R1", *extra
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return subprocess.run(
            ["bash", "-c", p.stdout], capture_output=True, text=True, env=self.env
        )

    def test_every_builtin_reads_the_input(self):
        for reviewer in DISPATCH.BUILTINS:
            with self.subTest(reviewer=reviewer):
                self.run_line(reviewer)
                self.assertTrue((self.home / f"called.{reviewer}").exists())
                out = (self.dir / f"{reviewer}.R1.out").read_text()
                self.assertIn("DIFF-BYTES", out)
                self.assertEqual(
                    len((self.dir / f"{reviewer}.R1.time").read_text().split()), 2
                )

    def test_codex_runs_from_its_neutral_cwd(self):
        self.run_line("codex")
        self.assertEqual(
            (self.home / "called.codex").read_text().strip(),
            str(self.home / ".claude" / "co-review-cwd"),
        )

    def test_crush_gets_the_shipped_readonly_config(self):
        self.run_line("crush")
        copied = self.home / ".claude" / "co-review-cwd-crush" / "crush.json"
        self.assertEqual(copied.read_bytes(), DISPATCH.CRUSH_CONFIG.read_bytes())

    def test_a_held_input_lock_skips_the_reviewer(self):
        # Another run holds the reviewer's fixed input: the lock exits 3 after
        # its wait, the && chain stops, and the reviewer never starts.
        for reviewer in ("agy", "grok"):
            with self.subTest(reviewer=reviewer):
                lock = self.dir / f"co-review-input.{reviewer}.lock"
                fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    p = self.run_line(reviewer, "--lock-wait", "0.3")
                finally:
                    os.close(fd)
                self.assertIn("skip this reviewer", p.stderr)
                self.assertFalse((self.home / f"called.{reviewer}").exists())
                self.assertFalse((self.dir / f"{reviewer}.R1.out").exists())
                self.assertEqual(
                    len((self.dir / f"{reviewer}.R1.time").read_text().split()), 2
                )


class Input(Base):
    def git(self, repo, *args):
        subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            env=self.env,
        )

    def make_repo(self):
        repo = Path(self.tmp.name) / "repo"
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "config", "user.email", "t@example.com")
        self.git(repo, "config", "user.name", "t")
        (repo / "a.txt").write_text("one\n")
        self.git(repo, "add", "a.txt")
        self.git(repo, "commit", "-q", "-m", "base")
        self.git(repo, "switch", "-q", "-c", "work")
        (repo / "a.txt").write_text("one\ntwo-TRACKED\n")
        self.git(repo, "commit", "-q", "-am", "work")
        (repo / "new.txt").write_text("UNTRACKED-FILE\n")
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        return repo, head

    def test_short_sha_is_refused(self):
        repo, head = self.make_repo()
        p = self.run_script(
            "input", "--local", "--head", head[:12], "--run", "R1", cwd=repo
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn("full commit id", p.stderr)
        self.assertFalse((self.dir / "co-review-input.R1").exists())

    def test_local_input(self):
        repo, head = self.make_repo()
        p = self.run_script("input", "--local", "--head", head, "--run", "R1", cwd=repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        obj = json.loads(p.stdout)
        data = Path(obj["input"]).read_bytes()
        self.assertTrue(data.startswith(RUBRIC.read_bytes()))
        text = data.decode()
        self.assertLess(text.index("CONVENTION-ONE"), text.index("CONVENTION-TWO"))
        self.assertLess(text.index("CONVENTION-TWO"), text.index("two-TRACKED"))
        self.assertIn("UNTRACKED-FILE", text)
        self.assertEqual(obj["conventions"]["status"], "attached")
        self.assertEqual(obj["kept"], 2)

    def test_local_head_must_be_the_checkout(self):
        repo, _ = self.make_repo()
        p = self.run_script(
            "input", "--local", "--head", "b" * 40, "--run", "R1", cwd=repo
        )
        self.assertEqual(p.returncode, 4)
        self.assertFalse((self.dir / "co-review-input.R1").exists())

    def test_requests_go_before_the_diff(self):
        repo, head = self.make_repo()
        req = Path(self.tmp.name) / "req.txt"
        req.write_text("ALSO-CHECK-THIS\n")
        p = self.run_script(
            "input",
            "--local",
            "--head",
            head,
            "--run",
            "R1",
            "--requests",
            f"codex={req}",
            cwd=repo,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        obj = json.loads(p.stdout)
        text = Path(obj["inputs"]["codex"]).read_text()
        self.assertLess(text.index("CONVENTION-TWO"), text.index("ALSO-CHECK-THIS"))
        self.assertLess(text.index("ALSO-CHECK-THIS"), text.index("two-TRACKED"))
        self.assertNotIn("ALSO-CHECK-THIS", Path(obj["input"]).read_text())

    def test_a_request_without_a_final_newline_does_not_join_the_diff(self):
        repo, head = self.make_repo()
        req = Path(self.tmp.name) / "req.txt"
        req.write_text("NO-NEWLINE")
        p = self.run_script(
            "input",
            "--local",
            "--head",
            head,
            "--run",
            "R1",
            "--requests",
            f"codex={req}",
            cwd=repo,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = Path(json.loads(p.stdout)["inputs"]["codex"]).read_text().splitlines()
        self.assertIn("NO-NEWLINE", lines)

    def test_misconfigured_conventions_are_reported(self):
        repo, head = self.make_repo()
        self.env["AGENT_GUIDANCE_DIR"] = str(Path(self.tmp.name) / "nowhere")
        p = self.run_script("input", "--local", "--head", head, "--run", "R1", cwd=repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["conventions"]["status"], "misconfigured")

    def fake_gh(self, heads, diff):
        # `gh pr view` prints the next head from the list; `gh pr diff` the diff.
        state = Path(self.tmp.name) / "gh-count"
        state.write_text("0")
        heads_arg = " ".join(heads)
        diff_file = Path(self.tmp.name) / "pr.diff"
        diff_file.write_text(diff)
        self.fake(
            "gh",
            textwrap.dedent(
                f"""\
                if [ "$2" = "view" ]; then
                  n=$(cat {state}); set -- {heads_arg}; shift "$n"; echo "$1"
                  echo $((n + 1)) > {state}
                else
                  cat {diff_file}
                fi
                """
            ),
        )

    DIFF = "diff --git a/x b/x\nindex 1..2 100644\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+PR-CHANGE\n"

    def test_pr_input_pins_the_head(self):
        self.fake_gh([SHA, SHA], self.DIFF)
        p = self.run_script(
            "input", "--pr", "7", "--repo", "o/r", "--head", SHA, "--run", "R1"
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        obj = json.loads(p.stdout)
        self.assertIn("PR-CHANGE", Path(obj["input"]).read_text())
        self.assertEqual(Path(obj["raw"]).read_text(), self.DIFF)

    def test_pr_head_moving_during_the_fetch_is_refused(self):
        self.fake_gh([SHA, "c" * 40], self.DIFF)
        p = self.run_script(
            "input", "--pr", "7", "--repo", "o/r", "--head", SHA, "--run", "R1"
        )
        self.assertEqual(p.returncode, 4)
        self.assertIn("moved", p.stderr)
        self.assertFalse((self.dir / "co-review-input.R1").exists())

    def test_empty_diff_exits_3(self):
        self.fake_gh([SHA, SHA], "")
        p = self.run_script(
            "input", "--pr", "7", "--repo", "o/r", "--head", SHA, "--run", "R1"
        )
        self.assertEqual(p.returncode, 3)
        self.assertFalse((self.dir / "co-review-input.R1").exists())


if __name__ == "__main__":
    unittest.main()
