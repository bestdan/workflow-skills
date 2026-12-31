#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-args.py (stdlib unittest, no network)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "co_review_args", HERE / "co-review-args.py"
)
assert spec is not None and spec.loader is not None
ca = importlib.util.module_from_spec(spec)
sys.modules["co_review_args"] = ca
spec.loader.exec_module(ca)


def run(
    argv: List[str], config: Optional[str] = None, non_interactive: bool = False
) -> Tuple[int, Dict[str, Any]]:
    """Run main() with `config` as the file's text; return (exit code, JSON)."""
    out = io.StringIO()
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out):
        args: List[str] = []
        if config is not None:
            path = Path(tmp) / ".co-review.yml"
            path.write_text(config)
            args += ["--config", str(path)]
        else:
            args += ["--config", str(Path(tmp) / "missing.yml")]
        if non_interactive:
            args.append("--non-interactive")
        rc = ca.main(args + ["--"] + argv)
    return rc, json.loads(out.getvalue())


def names(result: Dict[str, Any]) -> List[str]:
    return [r["name"] for r in result["reviewers"]]


class Flags(unittest.TestCase):
    def test_actions_is_a_separate_pr_disposition(self) -> None:
        _, result = run(["--github-actions", "42"], config="local_reviewers: [codex]")
        self.assertEqual(result["mode"], "github-actions")
        self.assertTrue(result["interactive"])
        self.assertEqual(names(result), ["codex"])
        for other in ("--local", "--post"):
            rc, result = run(["--github-actions", other, "--non-interactive"])
            self.assertEqual(rc, 1)
            self.assertIsNone(result["mode"])

    def test_mode_conflicts_ask_when_interactive_else_error(self) -> None:
        # Either --non-interactive, the invocation's or the caller's, turns the
        # question into an error; the question names the clashing flag.
        for expect, argv, caller in (
            ("ask-user", ["--local", "--remote"], False),
            ("ask-user", ["--local", "--post", "12"], False),
            ("error", ["--local", "--remote", "--non-interactive"], False),
            ("error", ["--local", "--post", "--non-interactive"], False),
            ("error", ["--local", "--remote"], True),
        ):
            with self.subTest(expect=expect, argv=argv, caller_non_interactive=caller):
                rc, r = run(argv, non_interactive=caller)
                self.assertEqual(rc, 0 if expect == "ask-user" else 1)
                self.assertTrue(r["action"].startswith(expect + " "))
                self.assertIn(argv[1], r["action"])
                self.assertEqual(r["interactive"], expect == "ask-user")
                self.assertIsNone(r["mode"])

    def test_post_without_a_pr_leaves_the_lookup_to_step_2(self) -> None:
        # Step 2 finds the PR from the branch, or stops; a missing argument is
        # not this script's refusal.
        rc, r = run(["--post"], config="local_reviewers: []\n")
        self.assertEqual(rc, 0)
        self.assertEqual(r["mode"], "post")
        self.assertIsNone(r["flags"]["pr"])

    def test_pr_number_and_url(self) -> None:
        url = "https://github.com/o/n/pull/42"
        for pr in ("42", url, url + "/files", url + "?w=1", url + "#r1"):
            _, r = run([pr], config="local_reviewers: []\n")
            self.assertEqual(r["flags"]["pr"], pr)
            self.assertEqual(r["mode"], "pr")

    def test_cheap_single_needs_non_interactive(self) -> None:
        rc, r = run(["--reviewer-set", "cheap-single"])
        self.assertEqual(rc, 1)
        self.assertIn("requires --non-interactive", r["action"])

    def test_other_reviewer_set_values_are_errors(self) -> None:
        rc, r = run(["--non-interactive", "--reviewer-set=all"])
        self.assertEqual(rc, 1)
        self.assertIn("unknown --reviewer-set", r["action"])

    def test_cheap_single_skips_config(self) -> None:
        rc, r = run(
            ["--non-interactive", "--reviewer-set", "cheap-single"],
            config="local_reviewers: [grok]\n",
        )
        self.assertEqual(rc, 0)
        self.assertEqual(names(r), ["codex", "agy"])
        self.assertEqual(r["select"], "first-available")
        self.assertEqual(r["config"], "not-read")

    def test_remote_returns_no_reviewers_without_reading_config(self) -> None:
        rc, r = run(["--remote"], config="local_reviewers: [\n")  # unreadable
        self.assertEqual(rc, 0)
        self.assertEqual(r["reviewers"], [])
        self.assertEqual(r["config"], "not-read")

    def test_repeatable_and_valued_flags(self) -> None:
        _, r = run(
            [
                "--local",
                "--base",
                "dev",
                "--reviewer-model",
                "codex=gpt-x",
                "--allow-command=a b",
                "--allow-command",
                "c",
            ],
            config="local_reviewers: []\n",
        )
        self.assertEqual(r["mode"], "local")
        self.assertEqual(r["flags"]["base"], "dev")
        self.assertEqual(r["flags"]["reviewer_models"], {"codex": "gpt-x"})
        self.assertEqual(r["flags"]["allow_commands"], ["a b", "c"])

    def test_unknown_flag_and_stray_argument_are_errors(self) -> None:
        for argv in (
            ["--fast"],
            ["12", "13"],
            ["main"],
            ["--base"],
            ["https://github.com/o/n/pull/42abc"],
            ["--reviewer-model", "codex"],
            ["--base", "--local"],
        ):
            rc, r = run(argv)
            self.assertEqual(rc, 1, argv)
            self.assertTrue(r["action"].startswith("error "), argv)

    def test_empty_base_is_an_error(self) -> None:
        for argv in (["--base="], ["--base", ""]):
            rc, r = run(argv)
            self.assertEqual(rc, 1, argv)
            self.assertEqual(r["action"], "error --base needs a value", argv)


class Config(unittest.TestCase):
    def test_absent_asks_when_interactive(self) -> None:
        rc, r = run([])
        self.assertEqual(rc, 0)
        self.assertTrue(r["action"].startswith("ask-user "))

    def test_absent_uses_default_agents_when_non_interactive(self) -> None:
        # The caller's flag, or the invocation's own --non-interactive.
        for argv, caller in (([], True), (["--non-interactive"], False)):
            rc, r = run(argv, non_interactive=caller)
            self.assertEqual(rc, 0)
            self.assertEqual(r["config"], "absent")
            self.assertEqual(names(r), ["codex", "agy"])

    def test_file_without_the_key_is_absent(self) -> None:
        _, r = run(["--non-interactive"], config="complexity:\n  medium_at: 5\n")
        self.assertEqual(r["config"], "absent")
        self.assertEqual(names(r), ["codex", "agy"])

    def test_configured_non_default_reviewers_run_unattended(self) -> None:
        rc, r = run(
            ["--non-interactive"], config="local_reviewers: [copilot, crush, grok]\n"
        )
        self.assertEqual(rc, 0)
        self.assertEqual(r["config"], "entries")
        self.assertEqual(
            r["reviewers"],
            [
                {"name": name, "kind": "builtin"}
                for name in ("copilot", "crush", "grok")
            ],
        )

    def test_empty_list_runs_claude_only_without_asking(self) -> None:
        for ni in (False, True):
            rc, r = run([], config="local_reviewers: []\n", non_interactive=ni)
            self.assertEqual(rc, 0)
            self.assertEqual(r["config"], "empty")
            self.assertEqual(r["reviewers"], [])
            self.assertNotIn("action", r)

    def test_entries_resolve_builtins_and_models(self) -> None:
        config = (
            "local_reviewers:\n"
            "  - codex # comment\n"
            '  - "agy"\n'
            "  - name: grok\n"
            "    model: grok-x\n"
            "  - {name: copilot, model: m1}\n"
        )
        rc, r = run([], config=config)
        self.assertEqual(rc, 0)
        self.assertEqual(r["config"], "entries")
        self.assertEqual(names(r), ["codex", "agy", "grok", "copilot"])
        self.assertEqual(
            r["reviewers"][2],
            {"name": "grok", "kind": "builtin", "model": "grok-x"},
        )
        self.assertEqual(r["reviewers"][3]["model"], "m1")

    def test_block_list_at_the_keys_own_indent(self) -> None:
        _, r = run([], config="local_reviewers:\n- codex\n- book\nother: 1\n")
        self.assertEqual(names(r), ["codex", "book"])

    def test_retired_reviewers_are_ignored(self) -> None:
        devin_entry = (
            "local_reviewers:\n  - {name: devin, model: swe-2-max}\n  - codex\n"
        )
        for retired, config, ni in (
            ("gemini", "local_reviewers: [gemini, codex]\n", False),
            ("gemini", "local_reviewers: [gemini, codex]\n", True),
            ("devin", "local_reviewers: [devin, codex]\n", False),
            ("devin", devin_entry, False),
        ):
            with self.subTest(retired=retired, config=config, non_interactive=ni):
                _, r = run([], config=config, non_interactive=ni)
                self.assertEqual(names(r), ["codex"])
                self.assertEqual(r["ignored"][0]["name"], retired)
                self.assertIn("retired", r["ignored"][0]["reason"])

    def test_unknown_reviewer_without_command_is_ignored(self) -> None:
        for ni in (False, True):
            _, r = run([], config="local_reviewers: [mystery]\n", non_interactive=ni)
            self.assertEqual(r["reviewers"], [])
            self.assertEqual(r["ignored"][0]["name"], "mystery")

    CUSTOM = (
        'local_reviewers:\n  - name: mine\n    command: "my-agent review --stdin"\n'
    )

    def test_custom_entry_needs_confirmation_when_interactive(self) -> None:
        _, r = run([], config=self.CUSTOM)
        self.assertEqual(
            r["reviewers"],
            [
                {
                    "name": "mine",
                    "kind": "custom",
                    "command": "my-agent review --stdin",
                    "approved": False,
                }
            ],
        )

    def test_custom_entry_is_skipped_under_non_interactive(self) -> None:
        _, r = run(["--non-interactive"], config=self.CUSTOM)
        self.assertEqual(r["reviewers"], [])
        self.assertIn("--allow-command", r["ignored"][0]["reason"])

    def test_command_marks_a_builtin_name_custom(self) -> None:
        _, r = run(
            [], config='local_reviewers:\n  - {name: codex, command: "codex x, y"}\n'
        )
        self.assertEqual(r["reviewers"][0]["kind"], "custom")
        self.assertEqual(r["reviewers"][0]["command"], "codex x, y")

    def test_allow_command_approves_only_a_byte_exact_match(self) -> None:
        cases = {
            "my-agent review --stdin": True,
            "my-agent review --stdin ": False,
            "my-agent  review --stdin": False,
            "My-agent review --stdin": False,
        }
        for allowed, approved in cases.items():
            _, r = run(
                ["--non-interactive", "--allow-command", allowed], config=self.CUSTOM
            )
            self.assertEqual(names(r) == ["mine"], approved, repr(allowed))
            if approved:
                self.assertTrue(r["reviewers"][0]["approved"])
            _, r = run(["--allow-command", allowed], config=self.CUSTOM)
            self.assertEqual(r["reviewers"][0]["approved"], approved, repr(allowed))

    def test_custom_name_must_be_a_safe_file_name_even_when_approved(self) -> None:
        # The name builds <name>.<run_id>.time and .out: a path in it would
        # put the capture elsewhere, approval of the command or not.
        for bad in ("../../x", "a/b", "Mine", "a b", "x.y", "$HOME"):
            config = (
                "local_reviewers:\n"
                f"  - name: {json.dumps(bad)}\n"
                '    command: "my-agent review --stdin"\n'
            )
            for argv in (
                ["--non-interactive", "--allow-command", "my-agent review --stdin"],
                ["--allow-command", "my-agent review --stdin"],
                [],
            ):
                _, r = run(argv, config=config)
                self.assertEqual(r["reviewers"], [], (bad, argv))
                self.assertIn("safe file name", r["ignored"][0]["reason"], bad)
        # A valid name keeps its byte-exact approval.
        _, r = run(
            ["--non-interactive", "--allow-command", "my-agent review --stdin"],
            config='local_reviewers:\n  - name: my-agent-2\n    command: "my-agent review --stdin"\n',
        )
        self.assertEqual(names(r), ["my-agent-2"])
        self.assertTrue(r["reviewers"][0]["approved"])

    def test_duplicate_entry_keeps_the_first(self) -> None:
        _, r = run([], config="local_reviewers: [grok, {name: grok, model: x}]\n")
        self.assertEqual(r["reviewers"], [{"name": "grok", "kind": "builtin"}])
        self.assertIn("duplicate", r["ignored"][0]["reason"])

    def test_malformed_config_is_an_error(self) -> None:
        for config in (
            "local_reviewers: codex\n",
            "local_reviewers:\n  codex\n",
            "local_reviewers:\n",
            "local_reviewers: # none yet\nother: 1\n",
        ):
            rc, r = run([], config=config)
            self.assertEqual(rc, 1, config)
            self.assertTrue(r["action"].startswith("error cannot read"), config)

    def test_bare_dash_item_takes_the_keys_indented_under_it(self) -> None:
        grok = {"name": "grok", "kind": "builtin"}
        codex = {"name": "codex", "kind": "builtin"}
        for config, expected in (
            (
                "local_reviewers:\n  -\n    name: grok\n    model: m\n",
                [dict(grok, model="m")],
            ),
            ("local_reviewers:\n-\n  name: grok\n", [grok]),
            ("local_reviewers:\n- codex\n-\n  name: grok\n", [codex, grok]),
        ):
            with self.subTest(config=config):
                _, r = run([], config=config)
                self.assertEqual(r["reviewers"], expected)

    def test_quotes_open_only_at_the_start_of_a_value(self) -> None:
        config = "local_reviewers:\n  - codex # it's fast\n  - it's\n  - it-'s # x\n"
        _, r = run([], config=config)
        self.assertEqual(names(r), ["codex"])
        self.assertEqual([i["name"] for i in r["ignored"]], ["it's", "it-'s"])

    def test_a_quote_mid_value_is_literal(self) -> None:
        config = (
            "local_reviewers:\n"
            "  - name: x\n    command: x -- 'a # b'\n"
            "  - name: y\n    command: a, 'b # c'\n"
            '  - name: z\n    command: foo-"bar # c\n'
            "  - 'codex' # quoted item\n"
        )
        _, r = run([], config=config)
        commands = [rv.get("command") for rv in r["reviewers"]]
        self.assertEqual(commands, ["x -- 'a", "a, 'b", 'foo-"bar', None])

    def test_doubled_single_quote_stays_inside_the_string(self) -> None:
        config = (
            "local_reviewers:\n  - name: x\n    command: 'echo ''hi'' # msg'\n"
            "  - {name: y, command: 'a''b, c'}\n"
        )
        _, r = run([], config=config)
        commands = [rv["command"] for rv in r["reviewers"]]
        self.assertEqual(commands, ["echo 'hi' # msg", "a'b, c"])

    def test_escaped_quote_keeps_the_command_whole(self) -> None:
        config = 'local_reviewers:\n  - name: x\n    command: "a \\"b\\" # c"\n'
        _, r = run([], config=config)
        self.assertEqual(r["reviewers"][0]["command"], 'a "b" # c')

    def test_unterminated_quote_is_malformed(self) -> None:
        for config in (
            'local_reviewers:\n  - name: x\n    command: "abc\n',
            "local_reviewers: [{name: x, command: 'abc}]\n",
            'local_reviewers:\n  - "codex\n',
            'local_reviewers:\n  - name: x\n    command: "abc\\"\n',
        ):
            rc, r = run([], config=config)
            self.assertEqual(rc, 1, config)
            self.assertTrue(r["action"].startswith("error cannot read"), config)
            self.assertIn("unterminated", r["action"], config)


if __name__ == "__main__":
    unittest.main()
