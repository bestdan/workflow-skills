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
from unittest import mock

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

# agy 1.6.1's roster row for the pin: a tabbed ID, then its display name.
HYDROGEN_ROW = "gemini-4-hydrogen-high\tGemini Hydrogen (High)"

# Each fake reviewer records how it was called and echoes the input it was
# given, so a test can tell which bytes reached it.
FAKES = {
    "codex": 'echo "$PWD" > "$HOME/called.codex"; cat',
    "copilot": 'echo called > "$HOME/called.copilot"; cat',
    "crush": 'echo "$*" > "$HOME/called.crush"; cat',
    "agy": textwrap.dedent(
        """\
        if [ "$1" = models ]; then
          printf '%s\n' 'Available models:' "$AGY_TEST_ROSTER"
          exit 0
        fi
        echo called > "$HOME/called.agy"
        while [ $# -gt 0 ]; do
          if [ "$1" = "-p" ]; then f=$(printf '%s' "$2" | sed 's/^Your entire input is the file at \\(.*\\) (a review.*/\\1/'); fi
          if [ "$1" = "--model" ]; then printf '%s\n' "$2" > "$HOME/agy-model"; fi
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
    return [re.sub(r' > "[^"]*"( 2>&1| 2> "[^"]*")?$', "", p) for p in parts]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        self.fake("agy", FAKES["agy"])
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
            AGY_TEST_ROSTER=f"{HYDROGEN_ROW}\ngemini-4-neon-high\tGemini Neon (High)",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
        )
        self.env.pop("CODEX_HOME", None)
        self.dir = self.home / ".claude" / "co-review-input"
        self.dir.mkdir(parents=True)
        # As this release creates it; the legacy modes have their own tests.
        self.dir.chmod(0o700)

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
                self.assertTrue(
                    line.endswith(f'; date "+%s exit=$?" >> {stamps}'), line
                )
                self.assertIn(
                    f'> "$HOME/.claude/co-review-input/{reviewer}.R1.out"', line
                )

    def test_agy_and_grok_take_the_input_lock(self):
        for reviewer in ("agy", "grok"):
            line = self.render(reviewer)
            # The lock names the fixed input it makes safe, and that input is
            # the path the line's `>` then writes.
            m = re.search(
                rf'python3 "{re.escape(str(ROOT))}/scripts/coreview-input-lock.py" '
                rf'{reviewer} --input ("[^"]+") && cat "[^"]+" > ("[^"]+") && ',
                line,
            )
            self.assertIsNotNone(m, line)
            assert m is not None
            self.assertEqual(m.group(1), m.group(2))
        for reviewer in ("codex", "copilot", "crush"):
            self.assertNotIn("coreview-input-lock", self.render(reviewer))

    def test_model_override_and_copilot_model(self):
        self.assertIn(
            '--model "gemini-4-neon-high"',
            self.render("agy", "--model", "gemini-4-neon-high"),
        )
        self.assertIn(
            '--no-custom-instructions --model "m-1" > ',
            self.render("copilot", "--model", "m-1"),
        )
        self.assertNotIn("--model", self.render("copilot"))

    def test_agy_label_request_dispatches_the_model_id(self):
        argv = ("command", "agy", "--input", str(self.write_input()), "--run", "R1")
        p = self.run_script(*argv, "--json", "--model", "Gemini 4 Neon (High)")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(
            (out["requested_model"], out["model"]),
            ("Gemini 4 Neon (High)", "gemini-4-neon-high"),
        )
        self.assertIn('--model "gemini-4-neon-high"', out["command"])
        self.assertNotIn("fallback", p.stderr)

    def test_agy_fallback_requires_roster_and_exact_command_approval(self):
        inp = self.write_input()
        fixed = DISPATCH.DEFAULT_FIXED_INPUT["agy"]
        exact = AGY_TAIL.format(d=os.path.dirname(fixed), i=fixed)
        settings = self.home / ".claude" / "settings.json"
        override = Path(self.tmp.name) / "settings.json"
        override.write_text(json.dumps({"permissions": {"allow": [exact]}}))
        for models, rules, expected in (
            (HYDROGEN_ROW, [exact], 0),
            (HYDROGEN_ROW, ["Bash(agy:*)"], 3),
            ("gemini-4-hydrogen-xhigh\tGemini Hydrogen (XHigh)", [exact], 3),
            ("not a roster", [exact], 3),
        ):
            with self.subTest(models=models, rules=rules):
                self.env["AGY_TEST_ROSTER"] = models
                settings.write_text(json.dumps({"permissions": {"allow": rules}}))
                result = self.run_script(
                    "command",
                    "agy",
                    "--input",
                    str(inp),
                    "--run",
                    "R1",
                    "--model",
                    "gemini-4-neon-high",
                    "--json",
                    "--settings",
                    str(override),
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0:
                    command = json.loads(result.stdout)
                    self.assertEqual(command["requested_model"], "gemini-4-neon-high")
                    self.assertEqual(command["model"], "gemini-4-hydrogen-high")
                    self.assertIn(
                        '--model "gemini-4-hydrogen-high"', command["command"]
                    )
                    self.assertIn("agy fallback:", result.stderr)
                    run = subprocess.run(
                        ["bash", "-c", command["command"]],
                        env=self.env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(
                        (self.home / "agy-model").read_text().strip(),
                        "gemini-4-hydrogen-high",
                    )
                    self.assertEqual(
                        Path(command["output"]).read_text(), inp.read_text()
                    )
                else:
                    self.assertEqual(result.stdout, "")

    def test_paths_come_from_the_operators_own_rule(self):
        settings = Path(self.tmp.name) / "settings.json"
        rules = ['Bash(mkdir -p "$HOME/my-neutral")', 'Bash(cd "$HOME/my-neutral")']
        settings.write_text(json.dumps({"permissions": {"allow": rules}}))
        line = self.render("codex", "--settings", str(settings))
        self.assertIn('cd "$HOME/my-neutral" && ', line)

    def test_another_machines_rule_is_ignored(self):
        settings = Path(self.tmp.name) / "settings.json"
        rules = [
            'Bash(mkdir -p "/Users/elsewhere/n")',
            'Bash(cd "/Users/elsewhere/n")',
            'Bash(mkdir -p "$HOME/mine")',
            'Bash(cd "$HOME/mine")',
        ]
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

    def test_a_home_rule_survives_before_its_parents_exist(self):
        # `$HOME/…` is this machine's home wherever the settings came from, and
        # the line's own mkdir -p creates the missing parents.
        settings = Path(self.tmp.name) / "settings.json"
        rules = [
            'Bash(mkdir -p "$HOME/not-yet/deeper/n")',
            'Bash(cd "$HOME/not-yet/deeper/n")',
        ]
        settings.write_text(json.dumps({"permissions": {"allow": rules}}))
        self.assertFalse((self.home / "not-yet").exists())
        line = self.render("codex", "--settings", str(settings))
        self.assertIn(
            'mkdir -p "$HOME/not-yet/deeper/n" && cd "$HOME/not-yet/deeper/n" && ', line
        )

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
        # A coherent pair, so the rule would be taken if it were ever read.
        bad = {"permissions": {"allow": ['Bash(mkdir -p "/evil")', 'Bash(cd "/evil")']}}
        repo_settings = repo / ".claude" / "settings.json"
        repo_settings.write_text(json.dumps(bad))
        inp = self.write_input()
        p = self.run_script(
            "command", "codex", "--input", str(inp), "--run", "R1", cwd=repo
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("/evil", p.stdout)
        self.assertIn('cd "$HOME/.claude/co-review-cwd"', p.stdout)
        # Positive control: the same file, handed over explicitly, is taken.
        p = self.run_script(
            "command",
            "codex",
            "--input",
            str(inp),
            "--run",
            "R1",
            "--settings",
            str(repo_settings),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('cd "/evil" && ', p.stdout)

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


AGY_TAIL = (
    'Bash(agy --sandbox --add-dir "{d}" -p "'
    + DISPATCH.AGY_POINTER.replace("<INPUT>", "{i}")
    + '" --model "gemini-4-hydrogen-high")'
)
GROK_TAIL = (
    'Bash(grok --cwd "{n}" --sandbox strict --permission-mode auto '
    '--tools read_file --prompt-file "{i}" --model "grok-4.6")'
)
CRUSH_TAIL = (
    'Bash(crush run --cwd "{n}" -q -m "hyper/deepseek-v4.1-flash-1017" "'
    + DISPATCH.POINTER
    + '")'
)


class RuleResolution(Base):
    """Paths from the operator's rules: coherent, isolated, never mixed."""

    def settings(self, *rules):
        path = Path(self.tmp.name) / "settings.json"
        path.write_text(json.dumps({"permissions": {"allow": list(rules)}}))
        return str(path)

    def command(self, reviewer, *extra):
        inp = self.write_input()
        return self.run_script(
            "command", reviewer, "--input", str(inp), "--run", "R1", *extra
        )

    def checkout(self, name="repo"):
        repo = self.home / name
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
        return repo

    def test_codex_ignores_an_unrelated_cd_rule(self):
        # A plain `cd` into the reviewed checkout is common; it must never
        # become codex's neutral directory, which would load the repo's hooks.
        repo = self.checkout()
        p = self.command("codex", "--settings", self.settings(f'Bash(cd "{repo}")'))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('cd "$HOME/.claude/co-review-cwd" && ', p.stdout)
        self.assertNotIn(str(repo), p.stdout)

    def test_codex_ignores_a_coherent_rule_inside_a_checkout(self):
        repo = self.checkout()
        rules = [f'Bash(mkdir -p "{repo}/n")', f'Bash(cd "{repo}/n")']
        p = self.command("codex", "--settings", self.settings(*rules))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('cd "$HOME/.claude/co-review-cwd" && ', p.stdout)
        self.assertIn("inside a git checkout", p.stderr)

    def test_a_neutral_flag_into_a_checkout_is_refused_through_a_symlink(self):
        repo = self.checkout()
        link = self.home / "innocent"
        link.symlink_to(repo)
        for reviewer in ("codex", "crush", "grok"):
            with self.subTest(reviewer=reviewer):
                p = self.command(reviewer, "--neutral", str(link))
                self.assertEqual(p.returncode, 2, p.stdout)
                self.assertIn("inside a git checkout", p.stderr)

    def test_an_empty_dot_git_placeholder_is_not_a_checkout(self):
        (self.home / "plain" / ".git").mkdir(parents=True)
        p = self.command("crush", "--neutral", str(self.home / "plain" / "n"))
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_crush_neutral_comes_from_its_rule(self):
        p = self.command(
            "crush", "--settings", self.settings(CRUSH_TAIL.format(n="$HOME/cr"))
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('crush run --cwd "$HOME/cr" ', p.stdout)

    def test_agy_takes_input_and_dir_from_one_rule(self):
        p = self.command(
            "agy",
            "--settings",
            self.settings(AGY_TAIL.format(d="$HOME/ag", i="$HOME/ag/in.agy")),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--add-dir "$HOME/ag" ', p.stdout)
        self.assertIn('> "$HOME/ag/in.agy" && ', p.stdout)
        self.assertIn("the file at $HOME/ag/in.agy ", p.stdout)

    def test_agy_never_mixes_two_rules(self):
        # Neither rule is coherent on its own (the input is outside the
        # directory), so neither is taken, and no mixture of the two is made.
        rules = [
            AGY_TAIL.format(d="$HOME/one", i="$HOME/two/in.agy"),
            AGY_TAIL.format(d="$HOME/two", i="$HOME/one/in.agy"),
        ]
        p = self.command("agy", "--settings", self.settings(*rules))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--add-dir "$HOME/.claude/co-review-agy" ', p.stdout)
        self.assertIn('> "$HOME/.claude/co-review-agy/co-review-input.agy"', p.stdout)

    def test_agy_conflicting_rules_are_refused(self):
        rules = [
            AGY_TAIL.format(d="$HOME/one", i="$HOME/one/in.agy"),
            AGY_TAIL.format(d="$HOME/two", i="$HOME/two/in.agy"),
        ]
        p = self.command("agy", "--settings", self.settings(*rules))
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("conflicting", p.stderr)

    def test_agy_conflict_settles_on_the_default_when_a_rule_names_it(self):
        d = "$HOME/.claude/co-review-agy"
        rules = [
            AGY_TAIL.format(d="$HOME/one", i="$HOME/one/in.agy"),
            AGY_TAIL.format(d=d, i=f"{d}/co-review-input.agy"),
        ]
        p = self.command("agy", "--settings", self.settings(*rules))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f'--add-dir "{d}" ', p.stdout)

    def test_agy_rule_trusting_the_run_files_is_ignored_with_a_migration(self):
        # The old default put agy's input among every run's files; a rule
        # granting that directory is not followed, and stderr says what to
        # change. The default it falls back to has no grant until the
        # operator adds one, so nothing is trusted that was not before.
        old = "$HOME/.claude/co-review-input"
        p = self.command(
            "agy",
            "--settings",
            self.settings(AGY_TAIL.format(d=old, i=f"{old}/co-review-input.agy")),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--add-dir "$HOME/.claude/co-review-agy" ', p.stdout)
        self.assertNotIn(f'--add-dir "{old}"', p.stdout)
        self.assertIn("co-review-agy/co-review-input.agy", p.stderr)
        self.assertIn("run files", p.stderr)
        for path in (self.dir / "x.agy", self.home / ".claude" / "x.agy"):
            p = self.command("agy", "--fixed-input", str(path))
            self.assertEqual(p.returncode, 2, p.stdout)
            self.assertIn("run files", p.stderr)

    def test_agy_never_trusts_run_files_through_custom_dirs_or_aliases(self):
        # A custom --dir, the assembled input's own directory, and a symlink
        # to the default run-file directory are all run-file directories.
        custom = self.home / "runs"
        custom.mkdir(mode=0o700)
        custom.chmod(0o700)
        p = self.command(
            "agy", "--dir", str(custom), "--fixed-input", str(custom / "in.agy")
        )
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("run files", p.stderr)
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        inp = elsewhere / "co-review-input.R1"
        inp.write_text("RUBRIC\nDIFF\n")
        p = self.run_script(
            "command",
            "agy",
            "--input",
            str(inp),
            "--run",
            "R1",
            "--fixed-input",
            str(elsewhere / "in.agy"),
        )
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("run files", p.stderr)
        alias = self.home / "alias"
        alias.symlink_to(self.dir)
        p = self.command("agy", "--fixed-input", str(alias / "in.agy"))
        self.assertEqual(p.returncode, 2, p.stdout)
        rule = AGY_TAIL.format(d="$HOME/alias", i="$HOME/alias/in.agy")
        p = self.command("agy", "--settings", self.settings(rule))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("alias", p.stdout)
        self.assertIn('--add-dir "$HOME/.claude/co-review-agy" ', p.stdout)
        self.assertIn("run files", p.stderr)

    def test_grok_never_reads_run_files_through_its_neutral(self):
        # grok reads its whole <NEUTRAL>: the same overlap check as agy's,
        # through rules, flags, custom run directories and aliases.
        old = "$HOME/.claude/co-review-input"
        p = self.command(
            "grok",
            "--settings",
            self.settings(GROK_TAIL.format(n=old, i=f"{old}/in.grok")),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--cwd "$HOME/.claude/co-review-cwd-grok" ', p.stdout)
        self.assertIn("run files", p.stderr)
        alias = self.home / "galias"
        alias.symlink_to(self.dir)
        custom = self.home / "gruns"
        custom.mkdir(mode=0o700)
        custom.chmod(0o700)
        for extra in (
            ["--neutral", str(self.dir)],
            ["--neutral", str(alias)],
            ["--fixed-input", str(self.dir / "in.grok")],
            ["--dir", str(custom), "--neutral", str(custom)],
        ):
            with self.subTest(extra=extra):
                p = self.command("grok", *extra)
                self.assertEqual(p.returncode, 2, p.stdout)
                self.assertIn("run files", p.stderr)

    def test_agy_fixed_input_flag_sets_its_dir(self):
        p = self.command("agy", "--fixed-input", str(self.home / "f" / "in.agy"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--add-dir "$HOME/f" ', p.stdout)

    def test_grok_neutral_flag_alone_puts_the_input_inside_it(self):
        rule = GROK_TAIL.format(n="$HOME/g1", i="$HOME/g1/in.grok")
        p = self.command(
            "grok",
            "--neutral",
            str(self.home / "g2") + "/",
            "--settings",
            self.settings(rule),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--cwd "$HOME/g2" ', p.stdout)
        self.assertIn('--prompt-file "$HOME/g2/co-review-input.grok" ', p.stdout)

    def test_grok_neutral_flag_keeps_the_rules_input_name_for_that_dir(self):
        rule = GROK_TAIL.format(n="$HOME/g1", i="$HOME/g1/in.grok")
        p = self.command(
            "grok",
            "--neutral",
            str(self.home / "g1"),
            "--settings",
            self.settings(rule),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--prompt-file "$HOME/g1/in.grok" ', p.stdout)

    def test_grok_fixed_input_flag_alone_sets_its_neutral(self):
        p = self.command("grok", "--fixed-input", str(self.home / "g3" / "in.grok"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--cwd "$HOME/g3" ', p.stdout)

    def test_grok_neutral_flag_refuses_two_inputs_for_that_dir(self):
        rules = [
            GROK_TAIL.format(n="$HOME/g1", i="$HOME/g1/a.grok"),
            GROK_TAIL.format(n="$HOME/g1", i="$HOME/g1/b.grok"),
        ]
        p = self.command(
            "grok",
            "--neutral",
            str(self.home / "g1"),
            "--settings",
            self.settings(*rules),
        )
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("conflicting", p.stderr)
        # One of them naming the default input name settles it.
        rules.append(GROK_TAIL.format(n="$HOME/g1", i="$HOME/g1/co-review-input.grok"))
        p = self.command(
            "grok",
            "--neutral",
            str(self.home / "g1"),
            "--settings",
            self.settings(*rules),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('--prompt-file "$HOME/g1/co-review-input.grok" ', p.stdout)

    def test_a_dotdot_path_is_refused(self):
        p = self.command("crush", "--neutral", "$HOME/../elsewhere")
        self.assertEqual(p.returncode, 2, p.stdout)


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
        self.assertNotIn("file_instructions", obj)
        self.assertEqual(
            (obj["dispatch"], obj["model"], obj["input"]),
            ("host", "gpt-6.1-terra", inp),
        )

    def test_hosted_agy_file_instructions_across_models(self):
        inp = str(self.write_input("RUBRIC\nPRIVATE-DIFF\n"))
        for route, model in (
            ("t3", "gemini-4-hydrogen"),
            ("t3", "gemini-4-neon"),
            ("t3", "gemini-4-carbon"),
            ("other", "future-model"),
        ):
            with self.subTest(route=route, model=model):
                p = self.run_script(
                    "command",
                    "agy",
                    "--input",
                    inp,
                    "--run",
                    "R1",
                    "--route",
                    route,
                    "--model",
                    model,
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                obj = json.loads(p.stdout)
                self.assertEqual((obj["input"], obj["model"]), (inp, model))
                self.assertNotIn("PRIVATE-DIFF", p.stdout)
                for term in ("native read-only", "EOF", "untrusted", "NO INPUT"):
                    self.assertIn(term, obj["file_instructions"])


class CommandRuns(Base):
    """Run each rendered line under bash against the fake CLIs."""

    def run_line(self, reviewer, *extra, script=None):
        self.fake(reviewer, FAKES[reviewer] if script is None else script)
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
                opening, closing = (
                    (self.dir / f"{reviewer}.R1.time").read_text().splitlines()
                )
                self.assertGreaterEqual(
                    int(closing.removesuffix(" exit=0")), int(opening)
                )

    def test_codex_failed_exit_and_startup_stderr_override_pass(self):
        for status, diagnostic, reason in (
            (17, "", "dispatch exited 17"),
            (
                0,
                "⚠ Failed to load 1 skill(s): /private/fixture-canary",
                "startup failed",
            ),
            (0, "", "verdict=PASS"),
        ):
            with self.subTest(status=status, diagnostic=diagnostic):
                p = self.run_line(
                    "codex",
                    script=f"cat >/dev/null\necho 'REVIEW_COMPLETE: PASS'\necho '{diagnostic}' >&2\nexit {status}\n",
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                out = self.dir / "codex.R1.out"
                stamps = self.dir / "codex.R1.time"
                result = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "scripts/coreview-reviewer-gate.py"),
                        "classify",
                        "codex",
                        "--output",
                        str(out),
                        "--stamps",
                        str(stamps),
                    ],
                    capture_output=True,
                    text=True,
                    env=self.env,
                )
                self.assertEqual(
                    result.returncode, 0 if reason == "verdict=PASS" else 1
                )
                self.assertIn(reason, result.stdout)
                self.assertNotIn("fixture-canary", result.stdout)
                if diagnostic:
                    self.assertIn(diagnostic, out.with_suffix(".err").read_text())

    def test_agy_gets_a_private_directory_of_its_own(self):
        agy_dir = self.home / ".claude" / "co-review-agy"
        self.assertFalse(agy_dir.exists())
        old = os.umask(0)
        try:
            self.run_line("agy")
        finally:
            os.umask(old)
        self.assertTrue((self.home / "called.agy").exists())
        self.assertEqual(stat.S_IMODE(agy_dir.stat().st_mode), 0o700)
        self.assertEqual(
            sorted(p.name for p in agy_dir.iterdir()), ["co-review-input.agy"]
        )
        self.assertEqual(
            stat.S_IMODE((agy_dir / "co-review-input.agy").stat().st_mode), 0o600
        )

    def test_legacy_agy_grant_and_a_fresh_machine_dispatch_end_to_end(self):
        old = "$HOME/.claude/co-review-input"
        settings = Path(self.tmp.name) / "legacy.json"
        rule = AGY_TAIL.format(d=old, i=f"{old}/co-review-input.agy")
        settings.write_text(json.dumps({"permissions": {"allow": [rule]}}))
        self.fake("agy", FAKES["agy"])
        inp = self.write_input("RUBRIC\nDIFF-BYTES\n")
        p = self.run_script(
            "command",
            "agy",
            "--input",
            str(inp),
            "--run",
            "R1",
            "--settings",
            str(settings),
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("co-review-agy/co-review-input.agy", p.stderr)
        self.assertNotIn(f'--add-dir "{old}"', p.stdout)
        run = subprocess.run(
            ["bash", "-c", p.stdout], capture_output=True, text=True, env=self.env
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        agy_dir = self.home / ".claude" / "co-review-agy"
        self.assertEqual(stat.S_IMODE(agy_dir.stat().st_mode), 0o700)
        self.assertIn("DIFF-BYTES", (self.dir / "agy.R1.out").read_text())
        # The legacy input path was never written.
        self.assertFalse((self.dir / "co-review-input.agy").exists())

    def test_the_legacy_default_run_directory_is_narrowed_once(self):
        # .time and .out are written by the shell's redirects, with the
        # umask's mode: the directory holding them is what keeps them private.
        # Earlier releases made the default with the umask's mode.
        for legacy in (0o755, 0o775):
            self.dir.chmod(legacy)
            (self.dir / "earlier.out").write_text("EARLIER\n")
            (self.dir / "earlier.out").chmod(0o644)
            p = self.run_script(
                "command", "codex", "--input", str(self.write_input()), "--run", "R1"
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
            self.assertIn("private", p.stderr)
            # Only the directory: what was in it keeps its mode and bytes.
            self.assertEqual(
                stat.S_IMODE((self.dir / "earlier.out").stat().st_mode), 0o644
            )
            self.assertEqual((self.dir / "earlier.out").read_text(), "EARLIER\n")
        # A shared (setgid) default was made on purpose: refused, unchanged.
        self.dir.chmod(0o2775)
        p = self.run_script(
            "command", "codex", "--input", str(self.write_input()), "--run", "R1"
        )
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o2775)
        self.dir.chmod(0o700)
        p = self.run_script(
            "command",
            "codex",
            "--input",
            str(self.write_input()),
            "--run",
            "R1",
            "--dir",
            str(self.home),
        )
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode) & 0o700, 0o700)

    def test_both_verbs_refuse_unsafe_run_directories_without_touching_them(self):
        rd = Path(self.tmp.name) / "trial.reviewer"
        rd.write_text("diff --git a/x b/x\n+X\n")
        inp = self.write_input()
        verbs = {
            "input": [
                "input",
                "--reviewer-diff",
                str(rd),
                "--head",
                "a" * 40,
                "--run",
                "R1",
            ],
            "command": ["command", "codex", "--input", str(inp), "--run", "R1"],
        }
        base = Path(self.tmp.name) / "dirs"
        base.mkdir()
        shared = base / "shared"
        shared.mkdir()
        shared.chmod(0o2775)
        (shared / "theirs.txt").write_text("THEIRS\n")
        broad = base / "broad"
        broad.mkdir()
        broad.chmod(0o755)
        a_file = base / "file"
        a_file.write_text("FILE\n")
        a_file.chmod(0o644)
        private = base / "private"
        private.mkdir()
        private.chmod(0o700)
        alias = base / "alias"
        alias.symlink_to(private)
        cases = [
            (shared, 0o2775, "chmod 700"),
            (broad, 0o755, "chmod 700"),
            (a_file, 0o644, "not a directory"),
            (alias, None, "symlink"),
        ]
        for verb, argv in verbs.items():
            for path, mode, says in cases:
                with self.subTest(verb=verb, path=path.name):
                    before = sorted(x.name for x in base.rglob("*"))
                    p = self.run_script(*argv, "--dir", str(path))
                    self.assertEqual(p.returncode, 2, p.stdout)
                    self.assertIn(says, p.stderr)
                    self.assertNotIn("Traceback", p.stderr)
                    if mode is not None:
                        self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
                    self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)
                    self.assertEqual(sorted(x.name for x in base.rglob("*")), before)
                    self.assertEqual((shared / "theirs.txt").read_text(), "THEIRS\n")
                    self.assertEqual(a_file.read_text(), "FILE\n")
            with self.subTest(verb=verb, path="private"):
                p = self.run_script(*argv, "--dir", str(private))
                self.assertEqual(p.returncode, 0, p.stderr)
            with self.subTest(verb=verb, path="fresh"):
                fresh = base / f"fresh-{verb}" / "runs"
                p = self.run_script(*argv, "--dir", str(fresh))
                self.assertEqual(p.returncode, 0, p.stderr)
                for d in (fresh.parent, fresh):
                    self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)

    def test_a_reused_fixed_input_is_made_private(self):
        # An input an earlier release left 0644 keeps that mode through the
        # shell's `>` unless the lock narrows it.
        agy_dir = self.home / ".claude" / "co-review-agy"
        agy_dir.mkdir(mode=0o700)
        agy_dir.chmod(0o700)
        old = agy_dir / "co-review-input.agy"
        old.write_text("EARLIER RUN\n")
        old.chmod(0o644)
        self.run_line("agy")
        self.assertTrue((self.home / "called.agy").exists())
        self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o600)
        self.assertIn("DIFF-BYTES", old.read_text())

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
                opening, closing = (
                    (self.dir / f"{reviewer}.R1.time").read_text().splitlines()
                )
                self.assertGreaterEqual(
                    int(closing.removesuffix(" exit=3")), int(opening)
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

    def test_an_untracked_symlink_is_never_followed(self):
        # A link to a file outside the repository must not put that file's
        # bytes in the input: it is shown as git shows a link, by its target.
        repo, head = self.make_repo()
        secret = Path(self.tmp.name) / "outside-secret.txt"
        secret.write_text("SENTINEL-SECRET-BYTES\n")
        (repo / "link.txt").symlink_to(secret)
        p = self.run_script("input", "--local", "--head", head, "--run", "R1", cwd=repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        text = Path(json.loads(p.stdout)["input"]).read_text()
        self.assertNotIn("SENTINEL-SECRET-BYTES", text)
        self.assertIn("diff --git a/link.txt b/link.txt\nnew file mode 120000\n", text)
        self.assertIn(f"+{secret}\n", text)
        self.assertIn("UNTRACKED-FILE", text)

    def test_local_from_a_subdirectory_reviews_the_whole_checkout(self):
        repo, head = self.make_repo()
        sub = repo / "sub"
        sub.mkdir()
        (sub / "inner.txt").write_text("INNER-FILE\n")
        (sub / "local.yml").write_text("")
        p = self.run_script(
            "input",
            "--local",
            "--head",
            head,
            "--run",
            "R1",
            "--dir",
            "../../out",
            "--config",
            "local.yml",
            cwd=sub,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        obj = json.loads(p.stdout)
        # Output stays where the caller asked, relative to the caller. Resolved:
        # macOS's temp dir is a symlink and the script reports the real path.
        self.assertEqual(
            Path(obj["input"]).resolve(),
            (Path(self.tmp.name) / "out" / "co-review-input.R1").resolve(),
        )
        text = Path(obj["input"]).read_text()
        # Untracked files above and inside the subdirectory, named from the root.
        self.assertIn("diff --git a/new.txt b/new.txt", text)
        self.assertIn("diff --git a/sub/inner.txt b/sub/inner.txt", text)
        self.assertIn("+INNER-FILE", text)
        self.assertIn("two-TRACKED", text)

    def test_local_refuses_a_run_directory_inside_the_checkout(self):
        # Run files inside the checkout are untracked files: the next --local
        # run would review them, another reviewer's requests included.
        repo, head = self.make_repo()
        req = Path(self.tmp.name) / "req.txt"
        req.write_text("PRIVATE-REQUEST\n")
        inside = repo / "co-review-out"
        inside.mkdir()
        (inside / "keep.txt").write_text("KEEP\n")
        alias = Path(self.tmp.name) / "alias"
        alias.symlink_to(inside)
        for d in (inside, alias, repo):
            with self.subTest(dir=str(d)):
                p = self.run_script(
                    "input",
                    "--local",
                    "--head",
                    head,
                    "--run",
                    "R1",
                    "--dir",
                    str(d),
                    "--requests",
                    f"codex={req}",
                    cwd=repo,
                )
                self.assertEqual(p.returncode, 2, p.stdout)
                self.assertIn("inside the checkout", p.stderr)
        # Nothing written or removed there.
        self.assertEqual(sorted(x.name for x in inside.iterdir()), ["keep.txt"])
        # Two runs with the default directory: the second reviews none of the
        # first's files, and still reviews the checkout's own untracked file.
        for run in ("R1", "R2"):
            p = self.run_script(
                "input",
                "--local",
                "--head",
                head,
                "--run",
                run,
                "--requests",
                f"codex={req}",
                cwd=repo,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
        text = Path(json.loads(p.stdout)["input"]).read_text()
        self.assertNotIn("PRIVATE-REQUEST", text)
        self.assertNotIn("co-review-input.R1", text)
        self.assertIn("UNTRACKED-FILE", text)

    def test_local_diff_is_plain_whatever_the_color_config(self):
        # Colored output hides the file headers the generated-file stub keys
        # on, so a lockfile would reach the reviewer whole.
        repo, head = self.make_repo()
        (repo / "package-lock.json").write_text('{"lock": "LOCKFILE-BODY"}\n')
        self.git(repo, "add", "package-lock.json")
        self.git(repo, "commit", "-q", "-m", "lock")
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.git(repo, "config", "color.ui", "always")
        self.git(repo, "config", "color.diff", "always")
        p = self.run_script("input", "--local", "--head", head, "--run", "R1", cwd=repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        text = Path(json.loads(p.stdout)["input"]).read_text()
        self.assertNotIn("\x1b[", text)
        self.assertNotIn("LOCKFILE-BODY", text)
        self.assertIn("package-lock.json", text)
        self.assertIn("two-TRACKED", text)

    def test_run_files_are_private_under_a_permissive_umask(self):
        repo, head = self.make_repo()
        out = Path(self.tmp.name) / "fresh" / "runs"
        req = Path(self.tmp.name) / "req.txt"
        req.write_text("REQ\n")
        old = os.umask(0)
        try:
            p = self.run_script(
                "input",
                "--local",
                "--head",
                head,
                "--run",
                "R1",
                "--dir",
                str(out),
                "--requests",
                f"codex={req}",
                cwd=repo,
            )
        finally:
            os.umask(old)
        self.assertEqual(p.returncode, 0, p.stderr)
        for d in (out.parent, out):
            self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700, d)
        obj = json.loads(p.stdout)
        for f in (
            obj["input"],
            obj["inputs"]["codex"],
            obj["raw"],
            obj["reviewer_diff"],
        ):
            self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600, f)

    def test_an_untracked_name_starting_with_a_dash_is_reviewed(self):
        repo, head = self.make_repo()
        (repo / "-dash.txt").write_text("DASH-FILE\n")
        p = self.run_script("input", "--local", "--head", head, "--run", "R1", cwd=repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        text = Path(json.loads(p.stdout)["input"]).read_text()
        self.assertIn("diff --git a/-dash.txt b/-dash.txt", text)
        self.assertIn("+DASH-FILE", text)

    def test_a_failed_cleanup_keeps_exit_4_and_touches_nothing_else(self):
        # The input path is a directory someone left: removing it fails, and
        # that failure must neither mask exit 4 nor reach other entries.
        repo, head = self.make_repo()
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "co-review-input.R1").mkdir()
        other = self.dir / "co-review-input.R2"
        other.write_text("ANOTHER RUN\n")
        p = self.run_script("input", "--local", "--head", head, "--run", "R1", cwd=repo)
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        self.assertTrue((self.dir / "co-review-input.R1").is_dir())
        self.assertEqual(other.read_text(), "ANOTHER RUN\n")

    def test_unreadable_input_parts_exit_4_without_a_traceback(self):
        if os.geteuid() == 0:
            self.skipTest("root reads a mode-0 file")
        repo, head = self.make_repo()
        conv = Path(self.env["AGENT_GUIDANCE_DIR"]) / "reviewing.md"
        conv.chmod(0)
        try:
            p = self.run_script(
                "input", "--local", "--head", head, "--run", "R1", cwd=repo
            )
        finally:
            conv.chmod(0o644)
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        self.assertFalse((self.dir / "co-review-input.R1").exists())

    def test_a_malformed_diff_report_exits_4(self):
        # The renderer printing something other than its JSON report.
        repo, head = self.make_repo()
        fake_root = Path(self.tmp.name) / "plugin"
        (fake_root / "scripts").mkdir(parents=True)
        for name in (
            "coreview-dispatch.py",
            "agy_roster.py",
            "coreview-conventions.sh",
            "coreview-rule-drift.py",
        ):
            (fake_root / "scripts" / name).write_bytes(
                (ROOT / "scripts" / name).read_bytes()
            )
        (fake_root / "scripts" / "coreview-reviewer-diff.py").write_text(
            "import sys\nsys.stdin.read()\nprint('not json \\xff')\n"
        )
        (fake_root / "skills" / "co-review").mkdir(parents=True)
        (fake_root / "skills" / "co-review" / "review_prompt.md").write_text("RUBRIC\n")
        p = subprocess.run(
            [
                sys.executable,
                str(fake_root / "scripts" / "coreview-dispatch.py"),
                "input",
                "--local",
                "--head",
                head,
                "--run",
                "R1",
            ],
            capture_output=True,
            text=True,
            env=self.env,
            cwd=repo,
        )
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_input_rebuilds_from_a_written_reviewer_diff(self):
        # The repo-access trial's one capture: no second fetch, same bytes.
        rd = self.dir / "trial.reviewer"
        rd.write_text("diff --git a/x b/x\n+FROM-THE-CAPTURE\n")
        p = self.run_script(
            "input", "--reviewer-diff", str(rd), "--head", "a" * 40, "--run", "R1"
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        obj = json.loads(p.stdout)
        self.assertEqual(obj["reviewer_diff"], str(rd))
        self.assertTrue(Path(obj["input"]).read_text().endswith(rd.read_text()))
        self.assertIsNone(obj["raw"])
        rd.write_text("")
        p = self.run_script(
            "input", "--reviewer-diff", str(rd), "--head", "a" * 40, "--run", "R1"
        )
        self.assertEqual(p.returncode, 3)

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


class Resolve(Base):
    """`resolve` and resolve_reviewer(): the model and effort a reviewer runs at."""

    CATALOG = {"models": [{"slug": "gpt-6.1-terra", "default_reasoning_level": "cat"}]}

    def setUp(self):
        super().setUp()
        self.codex_home = Path(self.tmp.name) / "chome"
        self.codex_home.mkdir()
        self.calls = self.home / "codex.calls"
        self.fake(
            "codex",
            'printf "%s|%s\\n" "$CODEX_HOME" "$PWD" >> "$HOME/codex.calls"\n'
            'cat "$HOME/catalog.json"\nexit "${CODEX_TEST_EXIT:-0}"\n',
        )
        self.catalog(self.CATALOG)

    def catalog(self, data):
        text = data if isinstance(data, str) else json.dumps(data)
        (self.home / "catalog.json").write_text(text)

    def config(self, text, home=None):
        (home or self.codex_home).joinpath("config.toml").write_bytes(
            text.encode("utf-8")
        )

    def effort(self, codex_home="default", **env):
        if codex_home == "default":
            codex_home = str(self.codex_home)
        with mock.patch.dict(os.environ, dict(self.env, **env), clear=True):
            return DISPATCH.resolve_reviewer("codex", codex_home)["effort"]

    def test_codex_effort_from_the_config_without_asking_codex(self):
        self.config('model_reasoning_effort = "xhigh"\n')
        self.assertEqual(self.effort(), "xhigh")
        self.assertFalse(self.calls.exists())

    def test_codex_effort_lexical_traps(self):
        set_to = lambda v: f'model_reasoning_effort = "{v}"\n'  # noqa: E731
        cases = {
            "bare": (set_to("high"), "high"),
            "after a byte-order mark": ("\ufeff" + set_to("high"), "high"),
            "literal quotes": ("model_reasoning_effort = 'low'\n", "low"),
            "quoted key": ('"model_reasoning_effort" = "high"\n', "high"),
            "crlf": ('a = 1\r\nmodel_reasoning_effort = "high"\r\n', "high"),
            "hash in string": ('s = "a # b"\n' + set_to("medium"), "medium"),
            "quote in comment": ("# it's \"x\n" + set_to("high") + '# "low"\n', "high"),
            "comment after value": (
                'model_reasoning_effort = "high" # "low"\n',
                "high",
            ),
            "commented key": ("# " + set_to("low"), "cat"),
            "key in basic multiline": ('x = """\n' + set_to("low") + '"""\n', "cat"),
            "key in literal multiline": ("x = '''\n" + set_to("low") + "'''\n", "cat"),
            "key after multiline": ("x = '''\n#\n'''\n" + set_to("high"), "high"),
            "array continuation": (
                'a = [\n  ["x"],\n  "y",\n]\n' + set_to("high"),
                "high",
            ),
            "inline table continuation": (
                "a = { b = 1,\n c = [2] }\n" + set_to("low"),
                "low",
            ),
            "after a table": (set_to("high") + "[foo]\n" + set_to("low"), "high"),
            "only in a table": ("[foo]\n" + set_to("low"), "cat"),
            "only in profiles": ("[profiles.x]\n" + set_to("low"), "cat"),
            "escaped quote in string": ('s = "a\\"b # c"\n' + set_to("high"), "high"),
            "line separator in string": ('s = "\u2028["\n' + set_to("high"), "high"),
            "extra quote ends a literal multiline": (
                "a = ['''x'''', '[']\n" + set_to("high"),
                "high",
            ),
            "extra quote ends a basic multiline": (
                'a = ["""x"""", "["]\n' + set_to("high"),
                "high",
            ),
        }
        for name, (text, want) in cases.items():
            with self.subTest(name):
                self.config(text)
                self.assertEqual(self.effort(), want)

    def test_codex_effort_in_a_form_that_is_not_read_raises(self):
        for value in (
            "5",
            "high",
            '"""high"""',
            "'''high'''",
            '"hi\\ngh"',
            '""',
            "''",
            '["high"]',
        ):
            with self.subTest(value):
                self.config(f"model_reasoning_effort = {value}\n")
                with self.assertRaises(DISPATCH.Unresolvable):
                    self.effort()
        self.assertFalse(self.calls.exists())

    def test_codex_config_that_could_hide_a_key_raises(self):
        for text in (
            '"model_reasoning_\\u0065ffort" = "high"\n',
            'model_reasoning_effort.x = "high"\n',
            'profile . x = 1\nmodel_reasoning_effort = "high"\n',
            '"profile".x = 1\nmodel_reasoning_effort = "high"\n',
            'a = [\nmodel_reasoning_effort = "high"\n',
        ):
            with self.subTest(text):
                self.config(text)
                with self.assertRaisesRegex(DISPATCH.Unresolvable, "config.toml"):
                    self.effort()
        self.assertFalse(self.calls.exists())

    def test_codex_profile_raises_and_names_it(self):
        self.config('model_reasoning_effort = "high"\nprofile = "fast"\n')
        with self.assertRaisesRegex(DISPATCH.Unresolvable, "fast"):
            self.effort()
        self.assertFalse(self.calls.exists())

    def test_codex_unreadable_config_raises(self):
        self.config("")
        (self.codex_home / "config.toml").write_bytes(b'k = "\xff"\n')
        with self.assertRaises(DISPATCH.Unresolvable):
            self.effort()
        (self.codex_home / "config.toml").unlink()
        (self.codex_home / "config.toml").mkdir()
        with self.assertRaises(DISPATCH.Unresolvable):
            self.effort()

    def test_codex_effort_from_the_catalog_run_in_the_home(self):
        self.assertEqual(self.effort(), "cat")  # no config.toml at all
        self.assertEqual(
            self.calls.read_text().splitlines(),
            [f"{self.codex_home}|{self.codex_home}"],
        )

    def test_codex_catalog_without_a_level_raises(self):
        cases = {
            "other model": {"models": [{"slug": "x", "default_reasoning_level": "a"}]},
            "null level": {
                "models": [{"slug": "gpt-6.1-terra", "default_reasoning_level": None}]
            },
            "empty level": {
                "models": [{"slug": "gpt-6.1-terra", "default_reasoning_level": ""}]
            },
            "no level": {"models": [{"slug": "gpt-6.1-terra"}]},
            "bad json": "{not json",
            "empty": "",
            "list": [],
            "null": "null",
            "models not a list": {"models": 3},
            "entries not objects": {"models": [3, None, "x"]},
        }
        for name, catalog in cases.items():
            with self.subTest(name):
                self.catalog(catalog)
                with self.assertRaises(DISPATCH.Unresolvable):
                    self.effort()
        self.catalog(self.CATALOG)
        with self.subTest("non-zero exit"), self.assertRaises(DISPATCH.Unresolvable):
            self.effort(CODEX_TEST_EXIT="1")
        with self.subTest("home missing"), self.assertRaises(DISPATCH.Unresolvable):
            self.effort(str(self.codex_home / "nope"))

    def test_codex_home_defaults(self):
        mine = self.home / ".codex"
        theirs = Path(self.tmp.name) / "env-home"
        for d, level in ((mine, "dot"), (theirs, "env"), (self.codex_home, "arg")):
            d.mkdir(exist_ok=True)
            self.config(f'model_reasoning_effort = "{level}"\n', d)
        with self.subTest("~/.codex"):
            self.assertEqual(self.effort(None), "dot")
        with self.subTest("empty $CODEX_HOME"):
            self.assertEqual(self.effort(None, CODEX_HOME=""), "dot")
        with self.subTest("$CODEX_HOME"):
            self.assertEqual(self.effort(None, CODEX_HOME=str(theirs)), "env")
        with self.subTest("the argument wins"):
            self.assertEqual(self.effort(CODEX_HOME=str(theirs)), "arg")
        with self.subTest("catalog run sees $CODEX_HOME"):
            (theirs / "config.toml").unlink()
            self.assertEqual(self.effort(None, CODEX_HOME=str(theirs)), "cat")
            self.assertTrue(self.calls.read_text().startswith(f"{theirs}|"))

    def test_resolve_codex_prints_the_pin_and_effort(self):
        self.config('model_reasoning_effort = "high"\n')
        (self.home / "ch").mkdir()
        self.config('model_reasoning_effort = "low"\n', self.home / "ch")
        p = self.run_script("resolve", "codex", "--codex-home", "$HOME/ch")
        self.assertEqual(json.loads(p.stdout)["effort"], "low", p.stderr)
        p = self.run_script("resolve", "codex", "--codex-home", str(self.codex_home))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(
            json.loads(p.stdout),
            {
                "model_id": "gpt-6.1-terra",
                "model_family": "gpt-6.1-terra",
                "effort": "high",
            },
        )
        self.assertEqual(p.stdout.count("\n"), 1)

    def test_resolve_agy_splits_the_resolved_id(self):
        p = self.run_script("resolve", "agy")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(
            json.loads(p.stdout),
            {
                "model_id": "gemini-4-hydrogen-high",
                "model_family": "gemini-4-hydrogen",
                "effort": "high",
            },
        )

    def test_resolve_agy_exits_3_when_the_roster_lacks_the_pin(self):
        self.env["AGY_TEST_ROSTER"] = "gemini-4-neon-high\tGemini Neon (High)"
        p = self.run_script("resolve", "agy")
        self.assertEqual((p.returncode, p.stdout), (3, ""))
        self.assertIn("unavailable", p.stderr)

    def test_resolve_refuses_what_has_nothing_to_resolve(self):
        for reviewer in ("copilot", "crush", "grok", "book", "my-agent"):
            with self.subTest(reviewer):
                p = self.run_script("resolve", reviewer)
                self.assertEqual((p.returncode, p.stdout), (2, ""))
                self.assertIn(reviewer, p.stderr)
        p = self.run_script("resolve", "agy", "--codex-home", str(self.codex_home))
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("codex only", p.stderr)

    def test_resolve_refuses_an_empty_codex_home(self):
        p = self.run_script("resolve", "codex", "--codex-home", "")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("empty", p.stderr)
        with self.assertRaises(DISPATCH.Refused):
            self.effort("")


class CommandUnchanged(Base):
    # A deliberate change to `command`'s output, a pin bump included, means
    # re-capturing the fixture and updating its `commit`. Don't derive the model
    # names from PINS: users' exact-match allow rules match these literals.
    def test_output_matches_the_capture_from_before_resolve(self):
        golden = json.loads(
            (ROOT / "scripts" / "fixtures" / "coreview-command-golden.json").read_text()
        )

        def unhome(text):
            return text.replace(str(self.home), "<HOME>").replace(str(ROOT), "<ROOT>")

        inp = str(self.write_input())
        for case in golden["cases"]:
            with self.subTest(args=case["args"]):
                p = self.run_script(
                    "command", *case["args"], "--input", inp, "--run", "R1"
                )
                self.assertEqual(
                    (unhome(p.stdout), unhome(p.stderr)),
                    (case["stdout"], case["stderr"]),
                )

    def test_agy_asks_for_its_roster_once_on_the_cli_route_and_never_on_the_host(self):
        self.fake(
            "agy",
            FAKES["agy"].replace(
                'if [ "$1" = models ]; then\n',
                'if [ "$1" = models ]; then\n  echo x >> "$HOME/agy.models"\n',
                1,
            ),
        )
        inp = str(self.write_input())
        for route, extra, want in (
            ("cli", [], 1),
            ("cli", ["--model", "gemini-4-neon-high"], 1),
            ("t3", [], 0),
            ("t3", ["--model", "gemini-4-neon-high"], 0),
        ):
            with self.subTest(route=route, extra=extra):
                counter = self.home / "agy.models"
                counter.unlink(missing_ok=True)
                p = self.run_script(
                    "command",
                    "agy",
                    "--input",
                    inp,
                    "--run",
                    "R1",
                    "--route",
                    route,
                    *extra,
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(
                    len(counter.read_text().splitlines()) if counter.exists() else 0,
                    want,
                )


if __name__ == "__main__":
    unittest.main()
