#!/usr/bin/env python3
"""Hermetic tests for the repo-access trial's arm builders
(scripts/co-review-trial/arms.py), the launcher hooks they use, the
`permissions-check` subcommand and coreview-rule-drift.py's `--trial` mode.

codex and agy are fake executables written per test (no real CLI runs, no
network). HOME and CODEX_HOME are temp dirs; the operator's codex auth.json
is a fixture file.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"
DRIFT = ROOT / "scripts" / "coreview-rule-drift.py"
FIXTURES = ROOT / "scripts" / "co-review-trial" / "fixtures" / "usage"
RUBRIC = ROOT / "skills" / "co-review" / "review_prompt.md"
SKILL = ROOT / "skills" / "co-review" / "SKILL.md"
AGY_DOC = ROOT / "skills" / "co-review" / "reviewers" / "agy.md"
CODEX_DOC = ROOT / "skills" / "co-review" / "reviewers" / "codex.md"
# The retired default: a single file whose commands name the model outright and
# pass no effort.
V2 = ROOT / "scripts" / "co-review-trial" / "repo-access-v2.json"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


trial = load("co_review_trial_arms_under_test", SCRIPT)
launcher = trial.launcher
arms = trial.arms

CATALOG = {
    "models": [
        {
            "slug": "gpt-6.1-terra",
            "apply_patch_tool_type": "freeform",
            "x": 1,
            "default_reasoning_level": "low",
        },
        {"slug": "gpt-6.2-sol", "apply_patch_tool_type": "freeform"},
    ]
}

FAKE_CODEX = textwrap.dedent(
    """\
    import json, os, sys
    args = sys.argv[1:]
    if args[:3] == ["debug", "models", "--bundled"]:
        print(json.dumps(CATALOG))
        sys.exit(0)
    assert args[0] == "exec", args
    data = sys.stdin.buffer.read()
    out = args[args.index("-o") + 1]
    home = os.environ["CODEX_HOME"]
    with open(os.path.join(os.environ["FAKE_LOG"], "codex-" + os.path.basename(os.path.dirname(out))), "w") as fh:
        json.dump({"argv": args, "home": home, "stdin": data.decode(), "cwd": os.getcwd()}, fh)
    if os.environ.get("FAKE_ROTATE"):
        with open(os.path.join(home, "auth.json"), "w") as fh:
            fh.write('{"tokens": "v2"}')
    print(json.dumps({"type": "turn.started"}))
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 3, "reasoning_output_tokens": 1}}))
    with open(out, "w") as fh:
        fh.write("a.py:1 finding\\nREVIEW_COMPLETE: FINDINGS\\n")
    """
).replace("CATALOG", repr(CATALOG))

FAKE_AGY = textwrap.dedent(
    """\
    import json, os, sys
    args = sys.argv[1:]
    if args == ["models"]:
        print("Available models:")
        print("  " + os.environ.get("FAKE_AGY_MODEL", "Gemini 4 Hydrogen (High)"))
        sys.exit(int(os.environ.get("FAKE_AGY_AUTH", "0")))
    print(json.dumps({"status": "SUCCESS", "response": "b.py:2 finding\\n", "num_turns": 1,
        "usage": {"input_tokens": 20, "output_tokens": 5, "thinking_tokens": 2, "cache_read_tokens": 7}}))
    """
)


def iso(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# A pair's model for each reviewer. The codex effort is the operator's, not the
# catalog's default.
MODELS = {
    "codex": {
        "model_id": "gpt-6.1-terra",
        "model_family": "gpt-6.1-terra",
        "effort": "medium",
    },
    "agy": {
        "model_id": "Gemini 4 Hydrogen (High)",
        "model_family": "gemini-4-hydrogen",
        "effort": "high",
    },
}


def make_pair(reviewer):
    now = datetime.now(timezone.utc)
    deadline = iso(now + timedelta(seconds=60))
    return {
        "pair_key": {
            "trial_version": "repo-access-v3",
            "host": "testhost",
            "run_id": "run-1",
            "reviewer": reviewer,
        },
        "model": dict(MODELS[reviewer]),
        "reserved_at": iso(now),
        "slot_order": ["diff", "repo"],
        "children": {c: {"deadline": deadline} for c in ("diff", "repo")},
    }


class FakeExporter:
    """Hands the repo child a ready export directory."""

    def __init__(self, path):
        self.path = path
        self.released = []

    def reclaim(self):
        pass

    def build(self, owner_pid, stop):
        return "export-1", self.path

    def lease(self, export_id, reader_pid):
        pass

    def release(self, export_id):
        self.released.append(export_id)


class ArmCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.operator = self.tmp / "operator-codex"
        self.operator.mkdir()
        (self.operator / "auth.json").write_text('{"tokens": "v1"}')
        self.log = self.tmp / "log"
        self.log.mkdir()
        env = {
            "HOME": str(self.home),
            "CODEX_HOME": str(self.operator),
            "FAKE_LOG": str(self.log),
        }
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.codex = self.fake("codex", FAKE_CODEX)
        self.agy = self.fake("agy", FAKE_AGY)
        self.export = self.tmp / "export"
        (self.export / "src").mkdir(parents=True)
        (self.export / "src" / "a.py").write_text("x = 1\n")
        self.protocol_path = trial.DEFAULT_PROTOCOL
        self.builders = arms.arm_builders(
            launcher,
            ROOT,
            lambda: self.protocol_path,
            codex=str(self.codex),
            agy=str(self.agy),
        )
        self.review_input = RUBRIC.read_bytes() + b"diff --git a/a.py b/a.py\n+x\n"

    def fake(self, name, body):
        path = self.tmp / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!{sys.executable}\n{body}")
        path.chmod(0o755)
        return path

    def ctx(self, child, reviewer="codex"):
        ws = self.tmp / "ws" / child
        ws.mkdir(parents=True, mode=0o700)
        inp = ws / "input"
        inp.mkdir(mode=0o700)
        return launcher.ChildContext(
            child=child,
            pair=make_pair(reviewer),
            workspace=ws,
            input_dir=inp,
            read_log=ws / "read.log",
            lock=ws / "input.lock",
            export_path=self.export if child == "repo" else None,
            review_input=self.review_input,
        )

    def build_both(self, reviewer):
        ctxs = {c: self.ctx(c, reviewer) for c in ("diff", "repo")}
        specs = {c: self.builders[reviewer][c](ctxs[c]) for c in ctxs}
        return ctxs, specs

    def assert_frozen_invocations(self, reviewer, ctxs, specs):
        invocations = trial.load_protocol(self.protocol_path)["cli"][reviewer][
            "invocations"
        ]
        for arm, spec in specs.items():
            ctx = ctxs[arm]
            model = ctx.pair["model"]
            pinned = [
                arg.replace("{model}", model["model_id"]).replace(
                    "{effort}", model["effort"]
                )
                for arg in invocations[arm]
            ]
            argv = [Path(spec.argv[0]).name]
            for arg in spec.argv[1:]:
                argv.append(
                    arg.replace(str(ctx.input_dir / "input"), "<INPUT>")
                    .replace(str(ctx.input_dir), "<INPUT_DIR>")
                    .replace(str(ctx.workspace), "<WORKSPACE>")
                    .replace(str(self.export), "<EXPORT>")
                )
            self.assertEqual(argv, pinned)

    def normal(self, value, ctx):
        text = str(value)
        text = text.replace(str(ctx.workspace), "<WS>")
        return text.replace(str(self.export), "<EXPORT>")


class Rubric(unittest.TestCase):
    def test_control_rubric_is_review_prompt_byte_for_byte(self):
        data = RUBRIC.read_bytes() + b"conventions\ndiff\n"
        self.assertEqual(arms.render_input(data, "diff", ROOT), data)
        self.assertTrue(
            arms.render_input(data, "diff", ROOT).startswith(RUBRIC.read_bytes())
        )

    def test_treatment_differs_only_in_the_access_clause(self):
        data = RUBRIC.read_bytes() + b"conventions\ndiff\n"
        treated = arms.render_input(data, "repo", ROOT)
        self.assertNotEqual(treated, data)
        back = treated.decode().replace(arms.TREATMENT_CLAUSE, arms.CONTROL_CLAUSE)
        self.assertEqual(back.encode(), data)
        for ban in ("prior conversation or memory",):
            self.assertIn(ban, arms.TREATMENT_CLAUSE)

    def test_the_clause_occurs_once_or_the_input_is_refused(self):
        self.assertEqual(RUBRIC.read_text().count(arms.CONTROL_CLAUSE), 1)
        with self.assertRaises(arms.InputError):
            arms.treatment_rubric(b"no clause here")
        twice = (arms.CONTROL_CLAUSE + arms.CONTROL_CLAUSE).encode()
        with self.assertRaises(arms.InputError):
            arms.treatment_rubric(twice)

    def test_pointers_match_the_shipped_dispatch(self):
        # The pointers are coreview-dispatch.py's, and its playbooks' allow-rules carry them.
        self.assertIn(arms.CODEX_POINTER, CODEX_DOC.read_text())
        self.assertIn(arms.AGY_POINTER, AGY_DOC.read_text())
        for pointer in (arms.CODEX_REPO_POINTER, arms.AGY_REPO_POINTER):
            self.assertIn("run commands", pointer)
            self.assertIn("prior conversation or memory", pointer)

    def test_agy_treatment_pointer_folds_the_export_into_only(self):
        # "review ONLY" must cover the export from the start, as the
        # codex treatment pointer folds the snapshot into its ONLY; a pointer
        # that says "review ONLY it" and widens afterwards contradicts itself.
        p = arms.AGY_REPO_POINTER
        self.assertNotIn("review ONLY it", p)
        only = p.index("Review ONLY that file, plus files under <EXPORT>")
        self.assertLess(only, p.index("to check a premise the diff relies on"))
        self.assertEqual(p.count("<EXPORT>"), 1)
        self.assertEqual(p.count("<INPUT>"), 1)
        # Every ban of the control pointer survives.
        for ban in (
            "Do NOT explore any other file, run commands, or retrieve any prior "
            "conversation or memory.",
            "If that file is missing or empty, output exactly NO INPUT and stop.",
            "Output findings as file:line, the issue, and a suggested fix.",
            "Read only.",
        ):
            self.assertIn(ban, arms.AGY_POINTER)
            self.assertIn(ban, p)


class CodexSpecs(ArmCase):
    def test_arms_differ_only_in_access_clause_reader_and_input_dir(self):
        ctxs, specs = self.build_both("codex")
        self.assert_frozen_invocations("codex", ctxs, specs)
        d, r = specs["diff"], specs["repo"]
        # argv: the same command, the pointer the only difference.
        dn = [self.normal(a, ctxs["diff"]) for a in d.argv]
        rn = [self.normal(a, ctxs["repo"]) for a in r.argv]
        self.assertEqual(len(dn), len(rn))
        diffs = [i for i, (a, b) in enumerate(zip(dn, rn)) if a != b]
        self.assertEqual(diffs, [len(dn) - 1])
        self.assertEqual(dn[-1], arms.CODEX_POINTER)
        self.assertEqual(rn[-1], arms.CODEX_REPO_POINTER)
        self.assertEqual(
            dn[:-1],
            [
                str(self.codex),
                "exec",
                "--strict-config",
                "--ephemeral",
                "-c",
                'model_reasoning_effort="medium"',
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "-c",
                "project_doc_max_bytes=0",
                "--model",
                "gpt-6.1-terra",
                "--json",
                "-o",
                "<WS>/last-message.txt",
            ],
        )
        # cwd, stdin and env are the same once the workspace is named.
        self.assertEqual(self.normal(d.cwd, ctxs["diff"]), "<WS>/cwd")
        self.assertEqual(self.normal(r.cwd, ctxs["repo"]), "<WS>/cwd")
        self.assertEqual(self.normal(d.stdin, ctxs["diff"]), "<WS>/input/input")
        self.assertEqual(self.normal(r.stdin, ctxs["repo"]), "<WS>/input/input")
        denv = {k: self.normal(v, ctxs["diff"]) for k, v in d.env.items()}
        renv = {k: self.normal(v, ctxs["repo"]) for k, v in r.env.items()}
        self.assertEqual(denv, renv)
        self.assertEqual(denv["CODEX_HOME"], "<WS>/codex-home")
        self.assertEqual(denv["CMUX_COMPUTER_USE_MCP_DISABLED"], "1")
        self.assertEqual(denv["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
        # The input: control byte for byte, treatment the patched rubric.
        self.assertEqual(d.stdin.read_bytes(), self.review_input)
        self.assertEqual(
            r.stdin.read_bytes(), arms.render_input(self.review_input, "repo", ROOT)
        )
        # The homes: identical but for the reader block.
        dc = self.normal(
            (ctxs["diff"].workspace / "codex-home" / "config.toml").read_text(),
            ctxs["diff"],
        )
        rc = self.normal(
            (ctxs["repo"].workspace / "codex-home" / "config.toml").read_text(),
            ctxs["repo"],
        )
        self.assertNotIn("[mcp_servers", dc)
        head, block = rc.split("\n[mcp_servers.snapshot]\n")
        self.assertEqual(head, dc)
        self.assertIn('"--root", "<EXPORT>"', block)
        self.assertIn('"--read-log", "<WS>/read.log"', block)

    def test_control_runs_the_ordinary_command_plus_trial_flags_only(self):
        # The control arm must be co-review's own codex command: drop the
        # trial's additions and what is left is the ordinary dispatch's argv.
        ctxs, specs = self.build_both("codex")
        dn = [self.normal(a, ctxs["diff"]) for a in specs["diff"].argv]
        # The effort is the trial's own: an ordinary dispatch leaves it to codex.
        at = dn.index('model_reasoning_effort="medium"')
        self.assertEqual(dn[at - 1], "-c")
        del dn[at - 1 : at + 1]
        trial_only = {
            "--strict-config",
            "--ephemeral",
            "--json",
            "-o",
            "<WS>/last-message.txt",
        }
        ordinary = arms.tokens(
            arms._DISPATCH.codex_argv(
                "gpt-6.1-terra", arms.CODEX_POINTER, exe=str(self.codex)
            )
        )
        self.assertEqual([a for a in dn if a not in trial_only], ordinary)

    def test_both_homes_turn_hooks_off_and_drop_apply_patch(self):
        ctxs, _ = self.build_both("codex")
        for c, ctx in ctxs.items():
            home = ctx.workspace / "codex-home"
            text = (home / "config.toml").read_text()
            self.assertRegex(text, r"(?m)^hooks = false$", c)
            self.assertRegex(text, r"(?m)^shell_tool = false$", c)
            m = re.search(r'(?m)^model_catalog_json = "([^"]+)"$', text)
            assert m is not None, c
            # Top level: before the first table.
            self.assertLess(text.index("model_catalog_json"), text.index("\n["))
            catalog = json.loads(Path(m.group(1)).read_text())
            slugs = {e["slug"]: e for e in catalog["models"]}
            self.assertIn("gpt-6.1-terra", slugs)
            for entry in catalog["models"]:
                self.assertNotIn("apply_patch_tool_type", entry)
            self.assertEqual(slugs["gpt-6.1-terra"]["x"], 1)
            self.assertFalse((ctx.workspace / "catalog-home").exists())

    def test_no_operator_auth_refuses_dispatch(self):
        (self.operator / "auth.json").unlink()
        for c in ("diff", "repo"):
            with self.assertRaisesRegex(launcher.SetupError, "auth.json"):
                self.builders["codex"][c](self.ctx(c))

    def test_repo_child_without_export_is_refused(self):
        ctx = self.ctx("repo")
        ctx.export_path = None
        with self.assertRaisesRegex(launcher.SetupError, "no export"):
            self.builders["codex"]["repo"](ctx)

    def test_the_effort_is_passed_when_the_invocation_has_its_placeholder(self):
        ctxs, specs = self.build_both("codex")
        self.assert_frozen_invocations("codex", ctxs, specs)
        for arm, spec in specs.items():
            argv = spec.argv
            self.assertEqual(argv[argv.index("--model") + 1], "gpt-6.1-terra", arm)
            at = argv.index('model_reasoning_effort="medium"')
            self.assertEqual(argv[at - 1], "-c", arm)
            self.assertEqual(spec.store_data, MODELS["codex"], arm)

    def test_an_effort_not_passed_is_recorded_as_the_catalog_default(self):
        self.protocol_path = V2
        _, specs = self.build_both("codex")
        for arm, spec in specs.items():
            self.assertNotIn("model_reasoning_effort", " ".join(spec.argv), arm)
            self.assertEqual(spec.store_data, dict(MODELS["codex"], effort="low"), arm)

    def test_a_catalog_with_no_default_for_the_model_fails_setup(self):
        self.protocol_path = V2
        for model_id, why in (
            ("gpt-6.2-sol", "no default_reasoning_level for gpt-6.2-sol"),
            ("gpt-9", "model_unavailable: gpt-9 is not in codex's catalog"),
        ):
            with self.subTest(model_id):
                ctx = self.ctx("diff")
                ctx.pair["model"]["model_id"] = model_id
                with self.assertRaisesRegex(launcher.SetupError, why):
                    self.builders["codex"]["diff"](ctx)
                shutil.rmtree(ctx.workspace)

    def test_a_model_not_in_the_catalog_fails_setup_with_the_effort_passed(self):
        reader = arms._load_reader()
        with mock.patch.object(reader, "build_codex_home") as build_home:
            builders = arms.arm_builders(
                launcher,
                ROOT,
                lambda: self.protocol_path,
                codex=str(self.codex),
                reader=reader,
            )
            for arm in ("diff", "repo"):
                ctx = self.ctx(arm)
                ctx.pair["model"]["model_id"] = "gpt-9"
                with self.assertRaisesRegex(
                    launcher.SetupError,
                    "^model_unavailable: gpt-9 is not in codex's catalog$",
                ):
                    builders["codex"][arm](ctx)
        build_home.assert_not_called()

    def test_the_shipped_builders_read_the_active_versions_protocol(self):
        reads = []

        def passes(proto, reviewer):
            reads.append((proto["trial_version"], reviewer))
            return False

        path = os.pathsep.join([str(self.codex.parent), os.environ["PATH"]])
        self.addCleanup(trial.activate, None)
        with (
            mock.patch.dict(os.environ, {"PATH": path}),
            mock.patch.object(arms, "passes_effort", passes),
        ):
            for arm, version in (("diff", None), ("repo", "repo-access-astra-v2")):
                trial.activate(version)
                trial.ARM_BUILDERS["codex"][arm](self.ctx(arm))
        self.assertEqual(
            reads, [("repo-access-v3", "codex"), ("repo-access-astra-v2", "codex")]
        )


class AgySpecs(ArmCase):
    def test_a_model_id_is_passed_with_no_effort_flag(self):
        model = {
            "model_id": "gemini-4-hydrogen-high",
            "model_family": "gemini-4-hydrogen",
            "effort": "high",
        }
        env = {"FAKE_AGY_MODEL": "Gemini 4 Hydrogen (High)  gemini-4-hydrogen-high"}
        with mock.patch.dict(os.environ, env), mock.patch.dict(MODELS, agy=model):
            _, specs = self.build_both("agy")
        for arm, spec in specs.items():
            argv = spec.argv
            self.assertEqual(
                argv[argv.index("--model") + 1], "gemini-4-hydrogen-high", arm
            )
            self.assertNotIn("--effort", argv, arm)
            self.assertEqual(spec.store_data, model, arm)

    def test_a_pair_with_no_model_fails_setup(self):
        for reviewer in ("codex", "agy"):
            with self.subTest(reviewer):
                ctx = self.ctx("diff", reviewer)
                del ctx.pair["model"]
                with self.assertRaisesRegex(launcher.SetupError, "names no model"):
                    self.builders[reviewer]["diff"](ctx)
                shutil.rmtree(ctx.workspace)

    def test_arms_differ_only_in_access_clause_export_and_input_dir(self):
        ctxs, specs = self.build_both("agy")
        self.assert_frozen_invocations("agy", ctxs, specs)
        d, r = specs["diff"], specs["repo"]
        dn = [self.normal(a, ctxs["diff"]) for a in d.argv]
        rn = [self.normal(a, ctxs["repo"]) for a in r.argv]
        self.assertEqual(
            dn,
            [
                str(self.agy),
                "--sandbox",
                "--add-dir",
                "<WS>/input",
                "-p",
                arms.AGY_POINTER.replace("<INPUT>", "<WS>/input/input"),
                "--model",
                "Gemini 4 Hydrogen (High)",
                "--output-format",
                "json",
            ],
        )
        expected = list(dn)
        expected[4:4] = ["--add-dir", "<EXPORT>"]
        expected[7] = arms.AGY_REPO_POINTER.replace(
            "<INPUT>", "<WS>/input/input"
        ).replace("<EXPORT>", "<EXPORT>")
        self.assertEqual(rn, expected)
        self.assertEqual(d.env, r.env)
        self.assertEqual(d.env["CMUX_COMPUTER_USE_MCP_DISABLED"], "1")
        self.assertEqual(d.env["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
        self.assertIsNone(d.stdin)
        self.assertEqual(self.normal(d.cwd, ctxs["diff"]), "<WS>/cwd")
        self.assertEqual(self.normal(r.cwd, ctxs["repo"]), "<WS>/cwd")
        ordinary = arms.tokens(
            arms._DISPATCH.agy_argv(
                ["<WS>/input"],
                arms.AGY_POINTER.replace("<INPUT>", "<WS>/input/input"),
                "Gemini 4 Hydrogen (High)",
                exe=str(self.agy),
            )
        )
        self.assertEqual(dn[: len(ordinary)], ordinary)
        for flag in ("--continue", "--conversation", "-c", "-r", "--resume"):
            self.assertNotIn(flag, d.argv + r.argv)
        self.assertEqual(
            (ctxs["diff"].input_dir / "input").read_bytes(), self.review_input
        )

    def test_a_failed_auth_probe_fails_setup(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_AUTH": "1"}):
            with self.assertRaisesRegex(launcher.SetupError, "agy models exited"):
                self.builders["agy"]["diff"](self.ctx("diff", "agy"))

    def test_both_arms_refuse_an_unserved_pin(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODEL": "Gemini 4 Neon (High)"}):
            for arm in ("diff", "repo"):
                with self.subTest(arm=arm):
                    ctx = self.ctx(arm, "agy")
                    with self.assertRaisesRegex(
                        launcher.SetupError, "model unavailable"
                    ):
                        self.builders["agy"][arm](ctx)
                    self.assertFalse((ctx.input_dir / "input").exists())

    def test_an_empty_input_is_refused(self):
        ctx = self.ctx("diff", "agy")
        ctx.review_input = b""
        with self.assertRaises(launcher.SetupError):
            self.builders["agy"]["diff"](ctx)


class ShippedArms(ArmCase):
    def test_each_frozen_invocation_is_the_command_built(self):
        for version, path in trial.registry().items():
            self.protocol_path = path
            cli = trial.load_protocol(self.protocol_path)["cli"]
            for reviewer in ("codex", "agy"):
                with self.subTest(version=version, reviewer=reviewer):
                    ctxs, specs = self.build_both(reviewer)
                    self.assert_frozen_invocations(reviewer, ctxs, specs)
                    for arm, spec in specs.items():
                        # MODELS names what the reviewers run today, so a literal left in
                        # the file would match the command too.
                        self.assertIn("{model}", cli[reviewer]["invocations"][arm])
                        # The pair's effort, not the catalog's default.
                        self.assertEqual(spec.store_data, MODELS[reviewer], arm)
                    shutil.rmtree(self.tmp / "ws")


class CommandTemplate(unittest.TestCase):
    def assert_template(self, proto, reviewer, model):
        frozen = proto["cli"][reviewer]["invocations"]
        self.assertEqual(
            arms.command_template(reviewer, proto),
            {
                arm: [
                    {reviewer: "<EXE>", model: "<MODEL>"}.get(
                        t, t.replace("{effort}", "<EFFORT>")
                    )
                    for t in argv
                ]
                for arm, argv in frozen.items()
            },
        )

    def test_it_is_the_frozen_invocation_with_its_placeholders(self):
        for version, path in trial.registry().items():
            proto = trial.load_protocol(path)
            for reviewer in ("codex", "agy"):
                with self.subTest(version, reviewer=reviewer):
                    self.assert_template(proto, reviewer, "{model}")
            for argv in arms.command_template("codex", proto).values():
                self.assertIn('model_reasoning_effort="<EFFORT>"', argv)

    def test_a_pinned_model_is_left_out_and_no_effort_is_added(self):
        proto = trial.load_protocol(V2)
        for reviewer in ("codex", "agy"):
            with self.subTest(reviewer):
                self.assert_template(
                    proto, reviewer, proto["models"]["reviewers"][reviewer]
                )


class ResolveExe(unittest.TestCase):
    def test_skips_a_terminal_shim_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / "cmux-cli-shims" / "ID"
            real = Path(tmp) / "bin"
            for d in (shim, real):
                d.mkdir(parents=True)
                exe = d / "codex"
                exe.write_text("#!/bin/sh\n")
                exe.chmod(0o755)
            path = os.pathsep.join([str(shim), str(real)])
            self.assertEqual(arms.resolve_exe("codex", path), str(real / "codex"))
            # Only the shim on PATH: the name comes back unchanged.
            self.assertEqual(arms.resolve_exe("codex", str(shim)), "codex")
            self.assertEqual(arms.resolve_exe("/x/codex", path), "/x/codex")


class Usage(unittest.TestCase):
    def codex(self, name, rc=0):
        return arms.codex_usage((FIXTURES / name).read_bytes(), rc, launcher)

    def agy(self, name, rc=0):
        return arms.agy_usage((FIXTURES / name).read_bytes(), rc, launcher)

    def test_codex(self):
        self.assertEqual(
            self.codex("codex-ok.jsonl"),
            launcher.usage_record(
                "reported",
                input_tokens=6535,
                cached_input_tokens=0,
                output_tokens=6,
                reasoning_output_tokens=0,
            ),
        )
        # A retried turn reports its own usage; both are counted.
        self.assertEqual(
            self.codex("codex-retry.jsonl"),
            launcher.usage_record(
                "reported",
                input_tokens=13070,
                cached_input_tokens=6400,
                output_tokens=9,
                reasoning_output_tokens=2,
            ),
        )
        self.assertEqual(self.codex("codex-no-usage.jsonl"), launcher.UNKNOWN_USAGE)
        self.assertEqual(
            self.codex("codex-pre-model-failure.jsonl", 1), launcher.ZERO_USAGE
        )
        # A turn started, then the server refused the model: no usage was
        # reported and none can be ruled out.
        self.assertEqual(
            self.codex("codex-model-refused.jsonl", 1), launcher.UNKNOWN_USAGE
        )
        self.assertEqual(
            arms.codex_usage(b"not json\n", None, launcher), launcher.UNKNOWN_USAGE
        )
        # A completed turn whose usage holds no readable count is unknown.
        empty = b'{"type":"turn.started"}\n{"type":"turn.completed","usage":{}}\n'
        self.assertEqual(arms.codex_usage(empty, 0, launcher), launcher.UNKNOWN_USAGE)

    def test_agy(self):
        self.assertEqual(
            self.agy("agy-ok.json"),
            launcher.usage_record(
                "reported",
                # agy's input leaves cache reads out; the record counts them.
                input_tokens=12062 + 7863,
                cached_input_tokens=7863,
                output_tokens=90,
                reasoning_output_tokens=49,
            ),
        )
        self.assertEqual(self.agy("agy-retry.json")["input_tokens"], 24124 + 15726)
        self.assertEqual(self.agy("agy-no-usage.json"), launcher.UNKNOWN_USAGE)
        self.assertEqual(self.agy("agy-pre-model-failure.json", 1), launcher.ZERO_USAGE)
        self.assertEqual(arms.agy_usage(b"", 1, launcher), launcher.UNKNOWN_USAGE)


class RunPair(ArmCase):
    def run_pair(self, reviewer, builders=None):
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir(mode=0o700)
        self.updates: list = []
        workspaces = self.tmp / "children"

        def unlock() -> None:
            if workspaces.exists():
                os.chmod(workspaces, 0o700)

        self.addCleanup(unlock)
        self.exporter = FakeExporter(self.export)
        return launcher.run_pair(
            make_pair(reviewer),
            self.run_dir,
            builders or self.builders[reviewer],
            lambda pk, c, d, data: self.updates.append((c, d, data)),
            lambda: None,
            workspaces,
            exporter=self.exporter,
            kill_grace=0.5,
            review_input=self.review_input,
        )

    def test_codex_pair_runs_collects_usage_and_writes_auth_back(self):
        with mock.patch.dict(os.environ, {"FAKE_ROTATE": "1"}):
            done = self.run_pair("codex")
        for c in ("diff", "repo"):
            self.assertEqual(done[c]["disposition"], "ran", done[c])
            self.assertEqual(done[c]["usage"]["status"], "reported")
            self.assertEqual(done[c]["usage"]["input_tokens"], 10)
            self.assertEqual(
                (self.run_dir / f"{c}.out").read_text(),
                "a.py:1 finding\nREVIEW_COMPLETE: FINDINGS\n",
            )
            self.assertIn("turn.completed", (self.run_dir / f"{c}.events").read_text())
            terminal = [d for ch, disp, d in self.updates if ch == c and disp == "ran"][
                0
            ]
            self.assertEqual(terminal["usage"], "reported")
            self.assertEqual(terminal["cached_input_tokens"], 4)
            self.assertEqual(
                {k: terminal[k] for k in arms.MODEL_FIELDS},
                MODELS["codex"],
            )
            trial.store.check_data(terminal)
        # The trial home's refreshed token reached the operator.
        self.assertEqual((self.operator / "auth.json").read_text(), '{"tokens": "v2"}')

    def test_a_failed_out_write_keeps_the_collected_usage(self):
        real = launcher.write_atomic_bytes

        def refuse_out(path, data):
            if str(path).endswith(".out"):
                raise OSError("disk full")
            return real(path, data)

        with mock.patch.object(launcher, "write_atomic_bytes", refuse_out):
            done = self.run_pair("codex")
        for c in ("diff", "repo"):
            self.assertEqual(done[c]["usage"]["status"], "reported", done[c])
            self.assertFalse((self.run_dir / f"{c}.out").exists())

    def test_agy_pair_publishes_the_response_as_findings(self):
        done = self.run_pair("agy")
        for c in ("diff", "repo"):
            self.assertEqual(done[c]["disposition"], "ran", done[c])
            self.assertEqual(
                (self.run_dir / f"{c}.out").read_text(), "b.py:2 finding\n"
            )
            self.assertEqual(done[c]["usage"]["reasoning_output_tokens"], 2)

    def test_a_builder_raising_value_or_type_error_fails_only_its_child(self):
        fake = self.tmp / "ok.py"
        fake.write_text("print('ok')\n")

        def good(ctx):
            return launcher.ChildSpec(argv=[sys.executable, str(fake)])

        for exc in (ValueError, TypeError):

            def bad(ctx, exc=exc):
                raise exc("bad spec")

            with self.subTest(exc=exc.__name__):
                done = self.run_pair("codex", {"diff": good, "repo": bad})
                self.assertEqual(done["diff"]["disposition"], "ran")
                self.assertEqual(done["repo"]["disposition"], "failed")
                self.assertEqual(done["repo"]["usage"], launcher.ZERO_USAGE)
                self.tearDownRun()

    def test_a_spec_popen_rejects_fails_only_its_child(self):
        fake = self.tmp / "ok.py"
        fake.write_text("print('ok')\n")

        def good(ctx):
            return launcher.ChildSpec(argv=[sys.executable, str(fake)])

        def nul(ctx):  # Popen: ValueError, embedded null byte
            return launcher.ChildSpec(argv=[sys.executable, "bad\0arg"])

        def badenv(ctx):  # Popen: TypeError, a non-string env value
            return launcher.ChildSpec(argv=[sys.executable, str(fake)], env={"X": 1})  # type: ignore[dict-item]

        for bad in (nul, badenv):
            with self.subTest(bad=bad.__name__):
                done = self.run_pair("codex", {"diff": good, "repo": bad})
                self.assertEqual(done["diff"]["disposition"], "ran")
                self.assertEqual(done["repo"]["disposition"], "failed")
                self.assertIn("spawn", done["repo"]["reason"])
                self.assertNotIn("slot", done["repo"])
                self.tearDownRun()

    def hooked(self, collect=None, cleanup=None):
        """Builders whose children run a stub that prints one event line, with
        the given hooks on the repo child only."""
        fake = self.tmp / "ok.py"
        fake.write_text("print('event')\n")

        def good(ctx):
            return launcher.ChildSpec(argv=[sys.executable, str(fake)])

        def hooked(ctx):
            return launcher.ChildSpec(
                argv=[sys.executable, str(fake)], collect=collect, cleanup=cleanup
            )

        return {"diff": good, "repo": hooked}

    def errors(self):
        return json.loads((self.run_dir / "launch.json").read_text())["errors"]

    def test_a_raising_collect_hook_leaves_usage_unknown_and_the_child_ran(self):
        def collect(stdout, exit_code):
            raise RuntimeError("collect blew up")

        done = self.run_pair("codex", self.hooked(collect=collect))
        self.assertEqual(done["repo"]["disposition"], "ran", done["repo"])
        # A spawned child whose usage could not be read is unknown, never zero.
        self.assertEqual(done["repo"]["usage"], launcher.UNKNOWN_USAGE)
        # Its raw stdout is still kept, and no findings file is published.
        self.assertEqual((self.run_dir / "repo.events").read_text(), "event\n")
        self.assertFalse((self.run_dir / "repo.out").exists())
        self.assertTrue((self.run_dir / "repo.done").is_file())
        self.assertIn("repo collect: collect blew up", self.errors())
        # The sibling is untouched.
        self.assertEqual(done["diff"]["disposition"], "ran")
        self.assertEqual((self.run_dir / "diff.out").read_text(), "event\n")

    def test_a_raising_cleanup_hook_is_noted_and_the_child_still_finishes(self):
        def cleanup():
            raise RuntimeError("cleanup blew up")

        done = self.run_pair("codex", self.hooked(cleanup=cleanup))
        self.assertEqual(done["repo"]["disposition"], "ran", done["repo"])
        self.assertIn("repo cleanup: cleanup blew up", self.errors())
        # Everything after the hook still ran: the export lease was released,
        # the .done record written and the terminal update queued.
        self.assertEqual(self.exporter.released, ["export-1"])
        done_record = json.loads((self.run_dir / "repo.done").read_text())
        self.assertEqual(done_record["disposition"], "ran")
        self.assertIn(("repo", "ran"), [(c, d) for c, d, _ in self.updates])
        self.assertEqual(done["diff"]["disposition"], "ran")

    def tearDownRun(self):
        for p in self.run_dir.iterdir():
            p.unlink()
        self.run_dir.rmdir()


class PermissionsCheck(ArmCase):
    def run_cmd(self, *argv):
        from io import StringIO

        buf = StringIO()
        with mock.patch("sys.stdout", buf):
            code = trial.main(list(argv))
        return code, json.loads(buf.getvalue())

    def test_writes_the_record_gate_reads(self):
        proto = trial.load_protocol(trial.DEFAULT_PROTOCOL)
        self.assertIn("permissions", trial.gate_missing("codex", proto, ROOT))
        code, out = self.run_cmd("permissions-check", "codex")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["passed"])
        record = json.loads(
            (
                self.home / ".claude" / "co-review-trial" / "permissions" / "codex.json"
            ).read_text()
        )
        self.assertEqual(record["reviewer"], "codex")
        self.assertIn(
            record["settings_rule"], ("live", "unverified", "dead", "missing")
        )
        self.assertNotIn("permissions", trial.gate_missing("codex", proto, ROOT))

    def test_passes_on_the_skill_grant_whatever_the_settings_rule(self):
        real = trial.load_drift()
        settings = self.home / "settings.json"
        wild = 'Bash(python3 "/x/workflow-skills/workflow-skills/*/scripts/co-review-trial.py":*)'
        dead = 'Bash(python3 "/x/workflow-skills/workflow-skills/0.0.1/scripts/co-review-trial.py":*)'
        live = f'Bash(python3 "{ROOT}/scripts/co-review-trial.py":*)'

        class OnlyThese:
            load_allow_rules = staticmethod(real.load_allow_rules)
            analyze_trial = staticmethod(real.analyze_trial)

            @staticmethod
            def default_settings_paths():
                return [settings]

        for allow, want in (
            ([], "missing"),
            ([wild], "unverified"),
            ([dead], "dead"),
            ([live], "live"),
        ):
            with self.subTest(want=want):
                settings.write_text(json.dumps({"permissions": {"allow": allow}}))
                with mock.patch.object(trial, "load_drift", return_value=OnlyThese):
                    code, out = self.run_cmd("permissions-check", "codex")
                self.assertEqual((code, out["missing"]), (0, []), out)
                self.assertEqual(out["settings_rule"], want)
                record = json.loads(
                    (
                        self.home
                        / ".claude"
                        / "co-review-trial"
                        / "permissions"
                        / "codex.json"
                    ).read_text()
                )
                self.assertEqual(record["settings_rule"], want)

    def test_a_missing_grant_or_builder_writes_nothing(self):
        real = trial.load_drift()

        class NoGrant:
            load_allow_rules = staticmethod(real.load_allow_rules)
            default_settings_paths = staticmethod(real.default_settings_paths)

            @staticmethod
            def analyze_trial(root, rules):
                return dict(real.analyze_trial(root, rules), skill_grant=False)

        with mock.patch.object(trial, "load_drift", return_value=NoGrant):
            code, out = self.run_cmd("permissions-check", "codex")
        self.assertEqual((code, out["missing"]), (1, ["skill_grant"]))
        with mock.patch.dict(trial.ARM_BUILDERS, {"agy": {"diff": len}}):
            code, out = self.run_cmd("permissions-check", "agy")
        self.assertEqual((code, out["missing"]), (1, ["arm_builders"]))
        self.assertFalse(
            (self.home / ".claude" / "co-review-trial" / "permissions").exists()
        )

    def test_an_unenrolled_name_touches_no_file(self):
        victim = self.home / ".claude" / "co-review-trial" / "x.json"
        victim.parent.mkdir(parents=True, exist_ok=True)
        victim.write_text("{}")
        outside = self.home / "outside.json"
        outside.write_text("{}")
        for name in ("../x", str(outside.with_suffix(""))):
            code, out = self.run_cmd("permissions-check", name)
            self.assertEqual(code, 1)
            self.assertIn("enrolled", out["missing"])
        self.assertTrue(victim.exists())
        self.assertTrue(outside.exists())

    def test_a_failed_check_removes_an_earlier_pass(self):
        proto = trial.load_protocol(trial.DEFAULT_PROTOCOL)
        self.assertEqual(self.run_cmd("permissions-check", "codex")[0], 0)
        self.assertNotIn("permissions", trial.gate_missing("codex", proto, ROOT))
        with mock.patch.dict(trial.ARM_BUILDERS, {"codex": {"diff": len}}):
            code, out = self.run_cmd("permissions-check", "codex")
        self.assertEqual((code, out["missing"]), (1, ["arm_builders"]))
        self.assertIn("permissions", trial.gate_missing("codex", proto, ROOT))


class DriftTrial(unittest.TestCase):
    def drift(self, settings):
        p = subprocess.run(
            [
                sys.executable,
                str(DRIFT),
                "--plugin-root",
                str(ROOT),
                "--settings",
                str(settings),
                "--trial",
                "--json",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return p.returncode, json.loads(p.stdout)

    def test_reports_the_grant_present_then_missing(self):
        with tempfile.TemporaryDirectory() as d:
            settings = Path(d) / "settings.json"
            rule = f'Bash(python3 "{ROOT}/scripts/co-review-trial.py":*)'
            settings.write_text(json.dumps({"permissions": {"allow": [rule]}}))
            code, out = self.drift(settings)
            self.assertEqual(code, 0, out)
            self.assertTrue(out["trial"]["skill_grant"])
            self.assertEqual(out["trial"]["settings_rule"], "live")
            self.assertEqual(out["trial"]["live"], [rule])

            settings.write_text(json.dumps({"permissions": {"allow": []}}))
            code, out = self.drift(settings)
            self.assertEqual(out["trial"]["settings_rule"], "missing")
            self.assertEqual(out["trial"]["missing"], rule)

            dead = 'Bash(python3 "/x/workflow-skills/workflow-skills/0.0.1/scripts/co-review-trial.py":*)'
            settings.write_text(json.dumps({"permissions": {"allow": [dead]}}))
            code, out = self.drift(settings)
            self.assertEqual((code, out["trial"]["settings_rule"]), (1, "dead"))

            # A rule this cannot check is unverified, not missing, and it
            # outranks a dead one: it may cover the script, a dead one cannot.
            wild = 'Bash(python3 "/x/workflow-skills/workflow-skills/*/scripts/co-review-trial.py":*)'
            for allow in ([wild], [dead, wild]):
                with self.subTest(allow=allow):
                    settings.write_text(json.dumps({"permissions": {"allow": allow}}))
                    code, out = self.drift(settings)
                    self.assertEqual(
                        (code, out["trial"]["settings_rule"]), (1, "unverified")
                    )
                    self.assertEqual(out["trial"]["unverified"], [wild])

            # The exact rule still wins over a wildcard beside it.
            settings.write_text(json.dumps({"permissions": {"allow": [rule, wild]}}))
            code, out = self.drift(settings)
            self.assertEqual((code, out["trial"]["settings_rule"]), (0, "live"))
            self.assertEqual(out["trial"]["unverified"], [wild])

    def test_reports_a_skill_without_the_grant(self):
        drift = trial.load_drift()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "skills" / "co-review").mkdir(parents=True)
            (root / "scripts").mkdir()
            (root / "scripts" / "co-review-trial.py").write_text("")
            text = SKILL.read_text()
            (root / "skills" / "co-review" / "SKILL.md").write_text(text)
            self.assertTrue(drift.analyze_trial(root, [])["skill_grant"])
            (root / "skills" / "co-review" / "SKILL.md").write_text(
                text.replace(drift.TRIAL_GRANT, "Bash(true)")
            )
            t = drift.analyze_trial(root, [])
            self.assertFalse(t["skill_grant"])
            self.assertTrue(drift.trial_drift(t))


if __name__ == "__main__":
    unittest.main()
