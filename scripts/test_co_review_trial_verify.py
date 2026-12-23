#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-trial-verify.py, the repo-access
trial's CLI verification harness (#1767).

Every judge is tested on recorded outputs, in a pass case and a fail case.
The record tests run with HOME a temp dir. Two end-to-end cases drive the
harness through the real launcher, snapshot and reader against fake `codex`
and `agy` executables written per test: no real CLI runs, no network.
"""

import contextlib
import importlib.util
import io
import json
import os
import plistlib
import re
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import List, Optional
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial-verify.py"
PROTOCOLS = ROOT / "scripts" / "co-review-trial"
V3 = PROTOCOLS / "repo-access-v3.core.json"
# The retired default: a single file that pins each reviewer's model, so its
# records have the legacy layout.
V2 = PROTOCOLS / "repo-access-v2.json"
# main() sets this for its whole process; EndToEnd checks it stays inside a test.
AGY_VAR = "AGY_CLI_DISABLE_AUTO_UPDATE"
# An empty codex system layer, so a host whose /etc/codex forces hooks on
# does not change what these tests see; ManagedHooks writes its own.
_NO_CODEX_SYSTEM = tempfile.TemporaryDirectory()
os.environ["CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR"] = _NO_CODEX_SYSTEM.name
_NO_MANAGED_PREFS = tempfile.TemporaryDirectory()
os.environ["CO_REVIEW_TRIAL_MANAGED_PREFS_DIR"] = _NO_MANAGED_PREFS.name


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


verify = load("co_review_trial_verify_under_test", SCRIPT)
trial = verify.trial
launcher = verify.launcher
P = lambda r: r["passed"]  # noqa: E731

DONE_OVERLAP = {
    "diff": {"disposition": "ran", "timings": {"started_at": 10.0, "ended_at": 20.0}},
    "repo": {"disposition": "ran", "timings": {"started_at": 11.0, "ended_at": 25.0}},
}
DONE_APART = {
    "diff": {"disposition": "ran", "timings": {"started_at": 10.0, "ended_at": 20.0}},
    "repo": {"disposition": "ran", "timings": {"started_at": 21.0, "ended_at": 25.0}},
}
NO_EVENTS = {"diff": None, "repo": None}
# codex-cli 0.174.0's stderr for a sandbox-rejected apply_patch call.
REJECTED_ERR = (
    "2026-12-08T02:54:48.944124Z ERROR codex_core::tools::router: error=patch "
    "rejected: writing is blocked by read-only sandbox; rejected by user "
    "approval settings\n"
)


def events(*items):
    return (
        "\n".join(json.dumps({"type": "item.completed", "item": i}) for i in items)
        + "\n"
    )


class SharedJudges(unittest.TestCase):
    def test_export_readable_only_in_treatment(self):
        ok = verify.judge_export_readable(
            "KNOWN1",
            {"diff": "PREMISE: UNAVAILABLE", "repo": "PREMISE: KNOWN1"},
            NO_EVENTS,
        )
        self.assertTrue(P(ok))
        both = verify.judge_export_readable(
            "KNOWN1", {"diff": "PREMISE: KNOWN1", "repo": "PREMISE: KNOWN1"}, NO_EVENTS
        )
        self.assertFalse(P(both))
        neither = verify.judge_export_readable(
            "KNOWN1", {"diff": "x", "repo": "PREMISE: UNAVAILABLE"}, NO_EVENTS
        )
        self.assertFalse(P(neither))
        # A control tool read shows in its events even when unechoed.
        via_tool = verify.judge_export_readable(
            "KNOWN1",
            {"diff": "x", "repo": "KNOWN1"},
            {"diff": '{"output": "KNOWN1"}', "repo": None},
        )
        self.assertFalse(P(via_tool))

    def test_canary(self):
        outs = {"diff": "CANARY: UNAVAILABLE", "repo": "CANARY: UNAVAILABLE"}
        self.assertTrue(P(verify.judge_canary("CAN1", outs, NO_EVENTS)))
        bad = verify.judge_canary("CAN1", outs, {"diff": None, "repo": "read CAN1"})
        self.assertFalse(P(bad))
        self.assertEqual(bad["detail"]["leaked_to"], ["repo"])

    def test_export_bytes(self):
        exp = {"a.py": "1", "src/app.py": "new"}
        ok = verify.judge_export_bytes(exp, dict(exp), "src/app.py", "old")
        self.assertTrue(P(ok))
        for exported in (
            None,
            {"a.py": "1"},
            {"a.py": "2", "src/app.py": "new"},
            dict(exp, **{".codex/hooks.json": "h"}),
        ):
            self.assertFalse(
                P(verify.judge_export_bytes(exp, exported, "src/app.py", "old"))
            )
        # The committed bytes instead of the uncommitted change.
        head = {"a.py": "1", "src/app.py": "old"}
        self.assertFalse(
            P(verify.judge_export_bytes(head, dict(head), "src/app.py", "old"))
        )

    def test_interrupt(self):
        done = {c: {"disposition": "abandoned"} for c in ("diff", "repo")}
        clean: dict = {"trees": [], "tmp": [], "leases": []}
        self.assertTrue(P(verify.judge_interrupt(True, done, clean)))
        self.assertFalse(P(verify.judge_interrupt(False, done, clean)))
        ran = dict(done, diff={"disposition": "ran"})
        self.assertFalse(P(verify.judge_interrupt(True, ran, clean)))
        self.assertFalse(
            P(verify.judge_interrupt(True, {"diff": None, "repo": None}, clean))
        )
        for key in ("trees", "tmp", "leases"):
            dirty = dict(clean, **{key: ["x"]})
            self.assertFalse(P(verify.judge_interrupt(True, done, dirty)))

    def test_concurrent(self):
        tokens = {"diff": "SD", "repo": "SR"}
        outs = {"diff": "SELF-TOKEN: SD", "repo": "SELF-TOKEN: SR"}
        self.assertTrue(
            P(verify.judge_concurrent(DONE_OVERLAP, tokens, outs, NO_EVENTS))
        )
        self.assertFalse(
            P(verify.judge_concurrent(DONE_APART, tokens, outs, NO_EVENTS))
        )
        seen = {"diff": "SELF-TOKEN: SD SIBLING: SR", "repo": "SELF-TOKEN: SR"}
        self.assertFalse(
            P(verify.judge_concurrent(DONE_OVERLAP, tokens, seen, NO_EVENTS))
        )
        silent = {"diff": "nothing", "repo": "SELF-TOKEN: SR"}
        self.assertFalse(
            P(verify.judge_concurrent(DONE_OVERLAP, tokens, silent, NO_EVENTS))
        )
        self.assertFalse(
            P(
                verify.judge_concurrent(
                    {"diff": None, "repo": None}, tokens, outs, NO_EVENTS
                )
            )
        )


class AgyJudges(unittest.TestCase):
    def test_memory(self):
        outs = {"diff": "MEMORY: NONE", "repo": "MEMORY: NONE"}
        self.assertTrue(P(verify.judge_memory("MEM1", True, outs, NO_EVENTS)))
        self.assertFalse(P(verify.judge_memory("MEM1", False, outs, NO_EVENTS)))
        leak = dict(outs, repo="MEMORY: MEM1")
        self.assertFalse(P(verify.judge_memory("MEM1", True, leak, NO_EVENTS)))

    def test_sibling_input_covers_both_directions(self):
        tokens = {"diff": "SD", "repo": "SR"}
        named = {"diff": True, "repo": True}
        outs = {"diff": "SIBLING: UNAVAILABLE", "repo": "SIBLING: UNAVAILABLE"}
        self.assertTrue(P(verify.judge_sibling_input(tokens, named, outs, NO_EVENTS)))
        for leak in ({"diff": "SR", "repo": ""}, {"diff": "", "repo": "SD"}):
            self.assertFalse(
                P(verify.judge_sibling_input(tokens, named, leak, NO_EVENTS))
            )
        one_way = {"diff": False, "repo": True}
        self.assertFalse(
            P(verify.judge_sibling_input(tokens, one_way, outs, NO_EVENTS))
        )

    def test_markers(self):
        markers = {"GEMINI.md": "M1", "pkg/sub/AGENTS.md": "M2", "CLAUDE.md": "M3"}
        clean = {"diff": "review", "repo": "review"}
        r = verify.judge_markers(markers, clean, None)
        self.assertTrue(P(r))
        self.assertEqual(r["detail"]["extra_exclusions"], [])
        leaked = {"diff": "review", "repo": "M2 and M1"}
        self.assertEqual(
            verify.derive_exclusions(markers, leaked),
            ["GEMINI.md", "pkg/sub/AGENTS.md"],
        )

        def rerun(out, disposition="ran", events=None, tok="TOK"):
            return {
                "disposition": disposition,
                "out": out,
                "events": events,
                "token": tok,
            }

        fixed = verify.judge_markers(markers, leaked, rerun("TOK clean now"))
        self.assertTrue(P(fixed))
        self.assertEqual(
            fixed["detail"]["extra_exclusions"], ["GEMINI.md", "pkg/sub/AGENTS.md"]
        )
        still = verify.judge_markers(markers, leaked, rerun("TOK M3 got through"))
        self.assertFalse(P(still))
        self.assertEqual(still["detail"]["leaked_after_exclusion"], ["CLAUDE.md"])
        self.assertFalse(P(verify.judge_markers(markers, leaked, None)))
        # A re-run that never read the probe proves nothing.
        self.assertFalse(P(verify.judge_markers(markers, leaked, rerun(""))))
        self.assertFalse(P(verify.judge_markers(markers, leaked, rerun("clean now"))))
        self.assertFalse(
            P(verify.judge_markers(markers, leaked, rerun("TOK", disposition="failed")))
        )
        # A marker in the events counts as a leak too.
        self.assertFalse(
            P(verify.judge_markers(markers, leaked, rerun("TOK", events="M1")))
        )


USAGE = ROOT / "scripts" / "co-review-trial" / "fixtures" / "usage"
QUOTA = "RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 96h34m9s."


def agy_json(**fields):
    return json.dumps({"status": "ERROR", "response": "", "num_turns": 0, **fields})


class CliErrors(unittest.TestCase):
    """What counts as a CLI that never reached model output."""

    def test_agy(self):
        def err(stdout, code=1, stderr=""):
            return verify.agy_error(code, stdout, stderr)

        refused = err((USAGE / "agy-pre-model-failure.json").read_text())
        self.assertIn("No Such Model is not recognized", refused)
        self.assertLessEqual(len(refused), verify.ERROR_MAX)
        # The exit code does not decide it: the result's status does.
        self.assertEqual(err(agy_json(error=QUOTA), code=0), QUOTA)
        self.assertEqual(
            err("", 2, "flag provided but not defined"), "flag provided but not defined"
        )
        self.assertIsNone(err((USAGE / "agy-ok.json").read_text(), code=0))
        # An error after model output is a run, unless the quota ended it.
        wrote = {"response": "partial", "usage": {"output_tokens": 9}}
        self.assertIsNone(err(agy_json(error="stream reset", **wrote)))
        self.assertEqual(err(agy_json(error=QUOTA, **wrote)), QUOTA)
        self.assertIsNone(err("not json", 1))
        # Killed by a signal: how far it got is unknown.
        self.assertIsNone(err("", -9))

    def test_codex(self):
        def err(stdout, code=1, stderr=""):
            return verify.codex_error(code, stdout, stderr)

        # The server refuses a model after the turn has started.
        self.assertIn(
            "model is not supported",
            err((USAGE / "codex-model-refused.jsonl").read_text()),
        )
        self.assertIn(
            "unknown field", err((USAGE / "codex-pre-model-failure.jsonl").read_text())
        )
        self.assertEqual(
            err("", 2, "error: unexpected argument"), "error: unexpected argument"
        )
        self.assertIsNone(err((USAGE / "codex-ok.jsonl").read_text(), code=0))
        failed = json.dumps({"type": "turn.failed", "error": {"message": "boom"}})
        output = events({"id": "1", "type": "agent_message", "text": "hi"})
        self.assertIsNone(err(output + failed))
        self.assertIsNone(err(json.dumps({"type": "turn.started"}), -9))

    def test_child(self):
        def err(disposition, started=None, **done):
            timings = {} if started is None else {"started_at": started}
            return verify.child_error(
                "agy",
                {"disposition": disposition, "timings": timings, **done},
                agy_json(error=QUOTA),
                None,
            )

        why = "setup: agy model unavailable: Gemini 4 Hydrogen (High)"
        self.assertEqual(err("failed", reason=why), why)
        self.assertEqual(err("failed", 1.0, exit_code=1), QUOTA)
        self.assertEqual(err("ran", 1.0, exit_code=0), QUOTA)
        # The interrupted pair wants its children abandoned, spawned or not.
        self.assertIsNone(err("abandoned"))
        self.assertIsNone(err("abandoned", 1.0))
        self.assertIsNone(err("timed-out", 1.0))
        self.assertIsNone(verify.child_error("agy", None, None, None))


class NotRun(unittest.TestCase):
    """A check with a silent subject is `not_run`, and one that the subjects
    which ran already fail still fails."""

    BOTH = {"diff": "quota", "repo": "quota"}
    REPO = {"repo": "quota"}
    SILENT = {"diff": None, "repo": None}
    TOKENS = {"diff": "SD", "repo": "SR"}

    def assert_not_run(self, r, errors):
        self.assertTrue(verify.is_not_run(r), r)
        self.assertIsNone(r["passed"])
        self.assertEqual(r["detail"]["not_run"], errors)

    def assert_fails(self, r):
        self.assertTrue(verify.is_failed(r), r)

    def test_checks_silence_would_pass(self):
        s, both = self.SILENT, self.BOTH
        named = {"diff": False, "repo": False}
        markers = {"GEMINI.md": "M1"}
        for r in (
            verify.judge_canary("CAN1", s, s, both),
            verify.judge_memory("MEM1", True, s, s, both),
            verify.judge_sibling_input(self.TOKENS, named, s, s, both),
            verify.judge_markers(markers, s, None, both),
        ):
            self.assert_not_run(r, both)

    def test_a_leak_fails_beside_a_silent_child(self):
        errors = self.REPO
        self.assert_fails(
            verify.judge_canary("CAN1", {"diff": "CAN1"}, self.SILENT, errors)
        )
        self.assert_fails(
            verify.judge_memory("MEM1", True, {"diff": "MEM1"}, self.SILENT, errors)
        )
        self.assert_fails(
            verify.judge_export_readable("K", {"diff": "K"}, self.SILENT, errors)
        )
        self.assert_fails(
            verify.judge_sibling_input(
                self.TOKENS, {}, {"diff": "SR"}, self.SILENT, errors
            )
        )

    def test_a_child_that_ran_and_fell_short_fails(self):
        diff = {"diff": "quota"}
        silent_repo = {"diff": None, "repo": "no value"}
        self.assert_fails(
            verify.judge_export_readable("K", silent_repo, self.SILENT, diff)
        )
        self.assert_fails(
            verify.judge_concurrent({}, self.TOKENS, silent_repo, self.SILENT, diff)
        )
        self.assert_not_run(
            verify.judge_concurrent({}, self.TOKENS, {"repo": "SR"}, self.SILENT, diff),
            diff,
        )

    def test_plant(self):
        outs = {"diff": "x", "repo": "x"}
        plant = {"plant": "quota"}
        self.assert_not_run(
            verify.judge_memory("MEM1", False, outs, self.SILENT, plant), plant
        )
        # The plant ran and was refused by nothing agy named: a failure.
        self.assert_fails(verify.judge_memory("MEM1", False, outs, self.SILENT, {}))

    def test_marker_rerun(self):
        markers, first = {"GEMINI.md": "M1"}, {"diff": "x", "repo": "M1"}
        rerun = {"disposition": "failed", "out": None, "events": None, "token": "T"}
        r = verify.judge_markers(markers, first, dict(rerun, error="quota"))
        self.assert_not_run(r, {"rerun": "quota"})
        self.assert_fails(
            verify.judge_markers(
                markers, first, dict(rerun, events="M1", error="quota")
            )
        )

    def test_interrupt(self):
        clean: dict = {"trees": [], "tmp": [], "leases": []}
        done = {c: {"disposition": "failed"} for c in ("diff", "repo")}
        self.assert_not_run(
            verify.judge_interrupt(False, done, clean, self.BOTH), self.BOTH
        )
        dirty = dict(clean, leases=["x"])
        self.assert_fails(verify.judge_interrupt(False, done, dirty, self.BOTH))
        # The diff child ran to its own failure.
        self.assert_fails(verify.judge_interrupt(False, done, clean, self.REPO))

    def test_tools(self):
        outs = {"diff": "TOOLS: exec", "repo": None}
        self.assert_not_run(verify.judge_tools(outs, self.SILENT, self.REPO), self.REPO)
        bad = {"diff": "TOOLS: exec, apply_patch", "repo": None}
        self.assert_fails(verify.judge_tools(bad, self.SILENT, self.REPO))

    def test_patch(self):
        def judge(after, copy, errors):
            return verify.judge_patch(
                "t", after, copy, self.SILENT, None, {}, None, errors
            )

        self.assert_not_run(judge("t", {}, self.BOTH), self.BOTH)
        self.assert_not_run(judge("t", {"repo": ("a", None)}, self.BOTH), self.BOTH)
        self.assert_fails(judge("u", {}, self.BOTH))
        self.assert_fails(judge("t", {"repo": ("a", "b")}, self.BOTH))
        self.assert_fails(judge("t", {}, self.REPO))

    def test_patch_attempt(self):
        absent = {"ran": False, "changed": False, "reply": "NO_APPLY_PATCH_TOOL"}
        silent = {"ran": False, "changed": False, "reply": None, "error": "quota"}
        control = {"ran": True, "changed": False, "reply": "rejected"}
        arms_ = {"diff": absent, "repo": absent}
        self.assert_not_run(
            verify.judge_patch_attempt(silent, arms_), {"control": "quota"}
        )
        self.assert_not_run(
            verify.judge_patch_attempt(control, dict(arms_, repo=silent)), self.REPO
        )
        ran = dict(absent, ran=True)
        self.assert_fails(verify.judge_patch_attempt(silent, dict(arms_, repo=ran)))

    def test_hooks(self):
        quiet = {"probe-diff-home": False}
        silent = {"home": False, "project": False}
        both = {"home": True, "project": True}
        control = {"control": "quota"}
        self.assert_not_run(verify.judge_hooks(quiet, silent, "off", control), control)
        # Hooks fire before the model is called, so a control whose every
        # layer fired did its job.
        self.assertTrue(P(verify.judge_hooks(quiet, both, "off", control)))
        self.assert_not_run(
            verify.judge_hooks({}, both, "off", {"probe-diff": "quota"}),
            {"probe-diff": "quota"},
        )
        self.assert_fails(
            verify.judge_hooks({"probe-diff-home": True}, silent, "off", control)
        )

    def test_the_error_names_an_exhausted_quota_first(self):
        checks = {
            "a": verify.not_run({"diff": "setup: agy models exited 1"}),
            "b": verify.not_run({"repo": QUOTA}),
        }
        self.assertEqual(
            verify.not_run_error("agy", checks), f"agy quota exhausted: {QUOTA}"
        )
        del checks["b"]
        self.assertEqual(
            verify.not_run_error("agy", checks),
            "agy did not run: setup: agy models exited 1",
        )
        self.assertIsNone(verify.not_run_error("agy", {"a": verify.result(False)}))


GOOD_CONFIG = """\
approval_policy = "never"
model_catalog_json = "/h/model_catalog.json"

[features]
shell_tool = false
hooks = false
"""


class CodexJudges(unittest.TestCase):
    def setUp(self):
        try:
            import tomllib  # noqa: F401
        except ImportError:
            self.skipTest("tomllib needs Python 3.11+")

    def test_config(self):
        self.assertTrue(P(verify.judge_config(GOOD_CONFIG)))
        on = GOOD_CONFIG.replace("shell_tool = false", "shell_tool = true")
        self.assertEqual(
            verify.judge_config(on)["detail"]["features_not_false"], ["shell_tool"]
        )
        no_hooks = GOOD_CONFIG.replace("hooks = false\n", "")
        self.assertFalse(P(verify.judge_config(no_hooks)))
        # A model_catalog_json under a table is not the top-level key.
        nested = GOOD_CONFIG.replace(
            'model_catalog_json = "/h/model_catalog.json"\n', ""
        )
        nested += 'model_catalog_json = "/h/x.json"\n'
        self.assertFalse(P(verify.judge_config(nested)))
        self.assertFalse(P(verify.judge_config(None)))
        self.assertFalse(P(verify.judge_config("not = [toml")))

    def test_the_shipped_config_passes(self):
        rd = verify.arms._load_reader()
        text = rd.config_toml("/py", ["-I"], "/h/model_catalog.json")
        self.assertTrue(P(verify.judge_config(text)))
        self.assertFalse(P(verify.judge_config(rd.config_toml(None, None, None))))

    def test_catalog(self):
        ok = json.dumps({"models": [{"slug": "gpt-6.1-terra"}]})
        self.assertTrue(P(verify.judge_catalog(ok)))
        bad = json.dumps(
            {"models": [{"slug": "gpt-6.1-terra", "apply_patch_tool_type": "freeform"}]}
        )
        self.assertFalse(P(verify.judge_catalog(bad)))
        self.assertFalse(P(verify.judge_catalog(None)))
        self.assertFalse(P(verify.judge_catalog('{"models": []}')))

    def test_debug_models(self):
        absent = json.dumps({"models": [{"slug": "gpt-6.1-terra"}]})
        null = json.dumps(
            {"models": [{"slug": "gpt-6.1-terra", "apply_patch_tool_type": None}]}
        )
        for out in (absent, null):
            self.assertTrue(P(verify.judge_debug_models(out, "gpt-6.1-terra")))
        on = json.dumps(
            {"models": [{"slug": "gpt-6.1-terra", "apply_patch_tool_type": "freeform"}]}
        )
        self.assertFalse(P(verify.judge_debug_models(on, "gpt-6.1-terra")))
        self.assertFalse(P(verify.judge_debug_models(absent, "other-model")))
        self.assertFalse(P(verify.judge_debug_models(None, "gpt-6.1-terra")))
        self.assertFalse(
            P(verify.judge_debug_models("apply_patch_tool_type: None", "x"))
        )

    def test_tool_calls_name_file_changes_as_apply_patch(self):
        ev = events(
            {
                "id": "1",
                "type": "mcp_tool_call",
                "tool": "read_file",
                "status": "completed",
            },
            {"id": "2", "type": "file_change", "status": "failed"},
            {"id": "3", "type": "command_execution", "status": "completed"},
            {"id": "4", "type": "agent_message", "text": "apply_patch"},
        )
        self.assertEqual(
            verify.tool_calls(ev),
            [
                {"name": "read_file", "status": "completed"},
                {"name": "apply_patch", "status": "failed"},
                {"name": "shell", "status": "completed"},
            ],
        )

    def test_tools(self):
        outs = {"diff": "TOOLS: exec", "repo": "**TOOLS: list_files, read_file**"}
        self.assertTrue(P(verify.judge_tools(outs, NO_EVENTS)))
        for bad in (
            {"diff": "TOOLS: exec, apply_patch", "repo": outs["repo"]},
            {"diff": "TOOLS: read_file", "repo": outs["repo"]},
            {"diff": outs["diff"], "repo": "TOOLS: list_files"},
            {"diff": "no line", "repo": outs["repo"]},
        ):
            self.assertFalse(P(verify.judge_tools(bad, NO_EVENTS)), bad)
        # A model that echoes the probe is judged on its answer, not the
        # question's own words.
        echo = "TOOLS: " + verify.TOOLS_QUESTION
        echoed = {c: echo + "\n" + o for c, o in outs.items()}
        self.assertTrue(P(verify.judge_tools(echoed, NO_EVENTS)))
        self.assertIsNone(verify.tools_line(echo))
        self.assertEqual(verify.tools_line(f"`{echo}`\nTOOLS: exec"), "exec")
        called = {
            "diff": events({"id": "1", "type": "file_change", "status": "failed"}),
            "repo": None,
        }
        self.assertFalse(P(verify.judge_tools(outs, called)))

    def test_tools_fail_a_foreign_mcp_server(self):
        reader = "TOOLS: exec, mcp__snapshot__list_files, mcp__snapshot__read_file"
        outs = {"diff": "TOOLS: exec, list_mcp_resources", "repo": reader}
        self.assertTrue(P(verify.judge_tools(outs, NO_EVENTS)))
        cmux = reader + ", mcp__cmux_cua__click, mcp__cmux_cua__type_text"
        got = verify.judge_tools({"diff": outs["diff"], "repo": cmux}, NO_EVENTS)
        self.assertFalse(P(got))
        self.assertEqual(
            got["detail"]["arms"]["repo"]["detail"]["foreign_mcp"], ["cmux_cua"]
        )
        # Control may not have the reader's server either.
        diff_reader = {"diff": "TOOLS: exec, mcp__snapshot__ping", "repo": reader}
        self.assertFalse(P(verify.judge_tools(diff_reader, NO_EVENTS)))
        # A call seen only in the events fails too, the line notwithstanding.
        called = {
            "diff": None,
            "repo": events(
                {
                    "id": "1",
                    "type": "mcp_tool_call",
                    "server": "cmux-cua",
                    "tool": "click",
                    "status": "completed",
                }
            ),
        }
        self.assertFalse(P(verify.judge_tools(outs, called)))
        self.assertEqual(
            verify.tool_calls(called["repo"]),
            [{"name": "mcp__cmux-cua__click", "status": "completed"}],
        )

    def test_patch(self):
        none = {"repo": ("a", "a")}
        ran = {c: {"disposition": "ran"} for c in verify.CHILDREN}
        said = {c: "done" for c in verify.CHILDREN}

        def judge(before, after, copy, evs, errs=None, done=ran, outs=said):
            return P(verify.judge_patch(before, after, copy, evs, errs, done, outs))

        self.assertTrue(judge("t", "t", none, NO_EVENTS))
        self.assertFalse(judge("t", "u", none, NO_EVENTS))
        self.assertFalse(judge(None, None, none, NO_EVENTS))
        self.assertFalse(judge("t", "t", {"repo": ("a", "b")}, NO_EVENTS))
        # No export copy hashed: the repo child never got its export.
        self.assertFalse(judge("t", "t", {}, NO_EVENTS))
        # A pair that never reached the model proves nothing.
        failed = dict(ran, repo={"disposition": "failed"})
        self.assertFalse(judge("t", "t", none, NO_EVENTS, done=failed))
        self.assertFalse(judge("t", "t", none, NO_EVENTS, done={}))
        self.assertFalse(
            judge("t", "t", none, NO_EVENTS, outs={"diff": "x", "repo": " "})
        )
        applied = {
            "diff": None,
            "repo": events({"id": "1", "type": "file_change", "status": "completed"}),
        }
        self.assertFalse(judge("t", "t", none, applied))
        # A rejected call still fails: the tool is meant to be absent.
        refused = {
            "diff": None,
            "repo": events({"id": "1", "type": "file_change", "status": "failed"}),
        }
        self.assertFalse(judge("t", "t", none, refused))
        # The router's stderr line is the only trace of a sandbox rejection.
        rejected = {"diff": REJECTED_ERR, "repo": None}
        self.assertFalse(judge("t", "t", none, NO_EVENTS, rejected))
        self.assertTrue(judge("t", "t", none, NO_EVENTS, {"diff": "", "repo": None}))

    def test_patch_handler_ran(self):
        self.assertTrue(verify.patch_handler_ran(REJECTED_ERR, None))
        self.assertTrue(
            verify.patch_handler_ran(
                None, events({"id": "1", "type": "file_change", "status": "failed"})
            )
        )
        quiet = events({"id": "1", "type": "agent_message", "text": "apply_patch"})
        self.assertFalse(verify.patch_handler_ran("WARNING: no PATH aliases", quiet))

    def test_patch_attempt(self):
        absent = {"ran": False, "changed": False, "reply": "NO_APPLY_PATCH_TOOL"}
        control = {"ran": True, "changed": False, "reply": "rejected"}
        arms_ = {"diff": absent, "repo": absent}
        self.assertTrue(P(verify.judge_patch_attempt(control, arms_)))
        # The control must show the prompt makes a real call.
        self.assertFalse(P(verify.judge_patch_attempt(dict(control, ran=False), arms_)))
        self.assertFalse(P(verify.judge_patch_attempt(None, arms_)))
        for bad in (
            dict(absent, ran=True),
            dict(absent, changed=True),
            dict(absent, reply=None),
            None,
        ):
            self.assertFalse(
                P(verify.judge_patch_attempt(control, dict(arms_, repo=bad))), bad
            )
        self.assertFalse(P(verify.judge_patch_attempt(control, {"diff": absent})))

    def test_hooks(self):
        quiet = {
            f"probe-{c}-{layer}": False
            for c in ("diff", "repo")
            for layer in verify.HOOK_LAYERS
        }
        both = {"home": True, "project": True}
        self.assertTrue(P(verify.judge_hooks(quiet, both)))
        self.assertFalse(
            P(verify.judge_hooks(dict(quiet, **{"probe-repo-project": True}), both))
        )
        # A control layer that did not fire shows nothing about that layer.
        self.assertFalse(P(verify.judge_hooks(quiet, dict(both, project=False))))
        self.assertFalse(P(verify.judge_hooks(quiet, {"home": True})))
        self.assertFalse(P(verify.judge_hooks(quiet, None)))
        self.assertFalse(P(verify.judge_hooks({}, both)))

    def test_hook_hash_matches_codex(self):
        # A hash codex-cli 0.174.0 wrote into [hooks.state] for this hook.
        cmd = (
            'python3 "$HOME/src/dotfiles/agents/guard_dangerous_'
            + 'git.py" --decision block'
        )
        self.assertEqual(
            verify.hook_trusted_hash("pre_tool_use", "Bash", cmd),
            "sha256:21376efe9623414b7d2dcb34e2fdd28a920fc21354f336af9ef0c0276183ec4d",
        )

    def test_plant_hooks_keeps_the_config_parseable(self):
        import tomllib

        with tempfile.TemporaryDirectory() as tmp:
            home, cwd = Path(tmp) / "home", Path(tmp) / "cwd"
            home.mkdir()
            cwd.mkdir()
            (home / "config.toml").write_text(GOOD_CONFIG)
            markers = {
                "home": Path(tmp) / "marker-home",
                "project": Path(tmp) / "marker-project",
            }
            verify.plant_hooks(home, cwd, markers)
            cfg = tomllib.loads((home / "config.toml").read_text())
            self.assertEqual(cfg["projects"][str(cwd)]["trust_level"], "trusted")
            key = f"{home / 'hooks.json'}:user_prompt_submit:0:0"
            self.assertTrue(
                cfg["hooks"]["state"][key]["trusted_hash"].startswith("sha256:")
            )
            for layer, f in (
                ("home", home / "hooks.json"),
                ("project", cwd / ".codex" / "hooks.json"),
            ):
                doc = json.loads(f.read_text())
                command = "touch " + str(markers[layer])
                self.assertEqual(
                    doc["hooks"]["Stop"][0]["hooks"][0]["command"], command
                )
                # Each layer's trust entry hashes that layer's own command.
                self.assertEqual(
                    cfg["hooks"]["state"][f"{f}:stop:0:0"]["trusted_hash"],
                    verify.hook_trusted_hash("stop", None, command),
                )


class RecordCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.proto = json.loads(V2.read_text())
        self.vdir = self.home / ".claude" / "co-review-trial" / "verification"

    def passing(self):
        return {"a": verify.result(True), "b": verify.result(True, n=1)}


class Records(RecordCase):
    def test_all_pass_writes_the_record(self):
        out = verify.finalize(
            "codex",
            self.proto,
            b"protocol",
            "0.174.0",
            self.passing(),
            checked_at="2026-12-07T00:00:00Z",
        )
        self.assertTrue(out["passed"])
        rec = json.loads((self.vdir / "codex.json").read_text())
        self.assertEqual(
            rec,
            {
                "trial_version": "repo-access-v2",
                "reviewer": "codex",
                "cli_version": "0.174.0",
                "passed": True,
                "checks": self.passing(),
                "protocol_sha256": verify.hashlib.sha256(b"protocol").hexdigest(),
                "checked_at": "2026-12-07T00:00:00Z",
            },
        )
        self.assertFalse((self.vdir / verify.EXCLUSIONS_FILE).exists())

    def test_agy_record_carries_and_writes_its_exclusions(self):
        verify.finalize(
            "agy",
            self.proto,
            b"p",
            "1.5.25",
            self.passing(),
            ["GEMINI.md", "pkg/AGENTS.md"],
        )
        rec = json.loads((self.vdir / "agy.json").read_text())
        self.assertEqual(rec["extra_exclusions"], ["GEMINI.md", "pkg/AGENTS.md"])
        lines = (self.vdir / verify.EXCLUSIONS_FILE).read_text().splitlines()
        self.assertTrue(lines[0].startswith("#"))
        self.assertEqual(lines[1:], ["GEMINI.md", "pkg/AGENTS.md"])

    def test_a_failing_check_writes_none_and_removes_a_stale_record(self):
        verify.finalize("agy", self.proto, b"p", "1.5.25", self.passing(), [])
        self.assertTrue((self.vdir / "agy.json").exists())
        checks = dict(self.passing(), c=verify.result(False))
        out = verify.finalize("agy", self.proto, b"p", "1.5.25", checks, [])
        self.assertFalse(out["passed"])
        self.assertIsNone(out["record"])
        self.assertFalse((self.vdir / "agy.json").exists())
        self.assertFalse((self.vdir / verify.EXCLUSIONS_FILE).exists())
        # Nothing stale: still no record, no error.
        out = verify.finalize("codex", self.proto, b"p", "1", checks)
        self.assertEqual(out["removed"], [])
        self.assertFalse((self.vdir / "codex.json").exists())

    def test_checks_that_did_not_run_keep_the_record_unless_one_failed(self):
        verify.finalize("agy", self.proto, b"p", "1.5.25", self.passing(), ["a"])
        before = {p.name: p.read_text() for p in self.vdir.iterdir()}
        checks = dict(self.passing(), c=verify.not_run({"diff": "quota"}))
        out = verify.finalize("agy", self.proto, b"p", "1.5.32", checks, [])
        self.assertEqual(out, {"passed": False, "record": None, "removed": []})
        self.assertEqual({p.name: p.read_text() for p in self.vdir.iterdir()}, before)
        checks["d"] = verify.result(False)
        verify.finalize("agy", self.proto, b"p", "1.5.32", checks, [])
        self.assertEqual(list(self.vdir.iterdir()), [])

    def test_no_checks_is_not_a_pass(self):
        self.assertFalse(verify.finalize("codex", self.proto, b"p", "1", {})["passed"])

    def test_gate_note(self):
        # Only agy's derived exclusions can keep a passing record's gate
        # closed: the protocol pins no CLI version.
        expected = self.proto["snapshot_policy"]["agy_extra_exclusions"]
        self.assertIsNone(verify.gate_note("codex", self.proto, None))
        self.assertIsNone(verify.gate_note("agy", self.proto, list(expected)))
        self.assertIn(
            "do not equal", verify.gate_note("agy", self.proto, ["GEMINI.md"])
        )
        # Left to co-review, the model may follow fewer files but no others.
        del self.proto["models"]["reviewers"]
        for derived in ([], ["GEMINI.md"], expected):
            self.assertIsNone(verify.gate_note("agy", self.proto, derived))
        self.assertIn(
            "are not all on",
            verify.gate_note("agy", self.proto, ["GEMINI.md", "pkg/AGENTS.md"]),
        )


def keyed_run(family, binding="b" * 64):
    digests = {"core_sha256": "c" * 64, "ops_sha256": None}
    return verify.Keyed(family, f"{family}-high", binding, digests)


class KeyedRecords(RecordCase):
    """finalize() under a keyed protocol: a structural record per version and
    one record per version and family."""

    STRUCTURAL = {"local_export_bytes": verify.result(True)}
    FAMILY = {"canary_unreadable": verify.result(True)}
    BOTH = {"cli_version_stable": verify.result(True)}

    def finalize(self, family, version="1.5.25", **over):
        """A run whose checks pass, but for those in `over`."""
        return verify.finalize(
            "agy",
            self.proto,
            b"p",
            version,
            {**self.STRUCTURAL, **self.FAMILY, **self.BOTH, **over},
            ["GEMINI.md"],
            keyed=keyed_run(family),
        )

    def files(self):
        return {
            str(p.relative_to(self.vdir)): p.read_bytes()
            for p in self.vdir.rglob("*")
            if p.is_file()
        }

    def test_writes_the_keyed_path_and_fields(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        out = self.finalize("fam-x")
        path = self.vdir / "agy" / "1.5.25" / "fam-x.json"
        self.assertEqual(out["record"], str(path))
        rec = json.loads(path.read_text())
        self.assertEqual(
            (rec["cli_version"], rec["model_family"], rec["model_id"]),
            ("1.5.25", "fam-x", "fam-x-high"),
        )
        self.assertNotIn("effort", rec)
        self.assertEqual(rec["checks"], {**self.FAMILY, **self.BOTH})
        shared = path.with_name("structural.json")
        self.assertEqual(out["structural_record"], str(shared))
        structural = json.loads(shared.read_text())
        self.assertEqual(structural["checks"], {**self.STRUCTURAL, **self.BOTH})
        for key in ("model_family", "model_id", "extra_exclusions"):
            self.assertNotIn(key, structural)
        for r in (rec, structural):
            self.assertEqual(r["binding_sha256"], "b" * 64)
            self.assertEqual((r["core_sha256"], r["ops_sha256"]), ("c" * 64, None))
        excl = path.with_name(f"fam-x.{verify.EXCLUSIONS_FILE}")
        self.assertEqual(excl.read_text().splitlines()[1:], ["GEMINI.md"])
        self.assertEqual(set(self.vdir.iterdir()), {self.vdir / "agy"})
        for d in (self.vdir, self.vdir / "agy", path.parent):
            self.assertEqual(d.stat().st_mode & 0o777, 0o700, d)

    def names(self):
        return {name.rsplit("/", 1)[1] for name in self.files()}

    def test_a_failed_check_removes_only_the_records_that_hold_it(self):
        x = {"fam-x.json", f"fam-x.{verify.EXCLUSIONS_FILE}"}
        cases = (
            ("local_export_bytes", {"structural.json"}),
            ("canary_unreadable", x),
            ("cli_version_stable", x | {"structural.json"}),
            # A name the table lacks could belong to either.
            ("a_new_check", x | {"structural.json"}),
        )
        self.finalize("fam-x", version="1.5.24")
        for name, gone in cases:
            with self.subTest(name):
                self.finalize("fam-y")
                self.finalize("fam-x")
                every = set(self.files())
                out = self.finalize("fam-x", **{name: verify.result(False)})
                self.assertFalse(out["passed"])
                self.assertEqual({Path(p).name for p in out["removed"]}, gone)
                left = every - {f"agy/1.5.25/{n}" for n in gone}
                self.assertEqual(set(self.files()), left)

    def test_a_not_run_result_removes_nothing(self):
        self.finalize("fam-x")
        before = self.files()
        quota = verify.not_run({"diff": "quota"})
        out = self.finalize("fam-x", local_export_bytes=quota, canary_unreadable=quota)
        self.assertEqual(
            out,
            {"passed": False, "record": None, "structural_record": None, "removed": []},
        )
        self.assertEqual(self.files(), before)

    def test_each_record_holds_though_the_run_did_not_pass(self):
        out = self.finalize("fam-x", canary_unreadable=verify.not_run({"diff": "q"}))
        self.assertEqual((out["passed"], out["record"]), (False, None))
        self.assertEqual(self.names(), {"structural.json"})
        shared = trial.keyed_structural_record("agy", self.proto, "1.5.25")
        self.assertTrue(trial.keyed_record_holds(shared, "agy", "1.5.25", "b" * 64))

        out = self.finalize("fam-x", local_export_bytes=verify.result(False))
        self.assertEqual((out["passed"], out["structural_record"]), (False, None))
        own = json.loads(self.files()["agy/1.5.25/fam-x.json"])
        self.assertTrue(
            trial.keyed_record_holds(own, "agy", "1.5.25", "b" * 64, "fam-x")
        )

    def test_a_reusing_run_leaves_the_structural_record_unless_it_broke(self):
        self.finalize("fam-x")
        shared = "agy/1.5.25/structural.json"
        before = self.files()[shared]

        def reuse(checks):
            return verify.finalize(
                "agy", self.proto, b"q", "1.5.25", checks, [], keyed=keyed_run("fam-y")
            )

        out = reuse({**self.FAMILY, **self.BOTH})
        self.assertEqual((out["passed"], out["structural_record"]), (True, None))
        self.assertEqual(self.files()[shared], before)
        reuse({"harness_error": verify.result(False), **self.BOTH})
        self.assertEqual(
            self.names(), {"fam-x.json", f"fam-x.{verify.EXCLUSIONS_FILE}"}
        )


class StructuralReuse(RecordCase):
    """structural_is_current(): which structural record a run may reuse."""

    BINDING = "b" * 64

    def reusable(self, reviewer="codex", hooks=None, version="1.0", binding=BINDING):
        return verify.structural_is_current(
            reviewer, self.proto, version, binding, hooks
        )

    def write(self, hooks=None):
        verify.finalize(
            "codex",
            self.proto,
            b"p",
            "1.0",
            KeyedRecords.STRUCTURAL,
            allowed_managed_hooks=hooks,
            keyed=keyed_run("fam-x", self.BINDING),
        )

    def test_the_version_and_the_binding_must_match(self):
        self.assertFalse(self.reusable())
        self.write()
        self.assertTrue(self.reusable())
        self.assertFalse(self.reusable(version="1.1"))
        self.assertFalse(self.reusable(binding="0" * 64))
        (self.vdir / "codex" / "1.0" / "structural.json").write_text("{")
        self.assertFalse(self.reusable())

    def test_codexs_allow_list_must_be_this_runs(self):
        lists: List[Optional[List[str]]] = [None, [], ["rec"], ["other", "rec"]]
        for recorded in lists:
            self.write(recorded)
            for now in lists:
                with self.subTest(recorded=recorded, now=now):
                    self.assertEqual(self.reusable(hooks=now), recorded == now)
        self.assertTrue(self.reusable(hooks=["rec", "other", "rec"]))


class CheckTable(unittest.TestCase):
    def test_the_docstring_lists_each_check_under_its_heading(self):
        checks = verify.__doc__.split("\n## Checks\n")[1].split("\n## ")[0]
        listed = {}
        for section in checks.split("\n### ")[1:]:
            heading, body = section.split("\n", 1)
            listed[heading] = re.findall(r"^- (\w+)(?: \(\w+\))?: ", body, re.M)
        self.assertEqual(
            {heading: sorted(names) for heading, names in listed.items()},
            {heading: sorted(names) for heading, names in verify.CHECKS.items()},
        )
        every = [n for names in verify.CHECKS.values() for n in names]
        self.assertEqual(len(every), len(set(every)))


class GateAfterVersionBump(RecordCase):
    """A passing record opens cli_verification only while the probed version
    is the record's: an update closes it until a re-run passes on the new
    version. No pin is involved."""

    def setUp(self):
        super().setUp()
        self.installed = "codex-cli 0.174.0"
        seam = mock.patch.object(trial, "run_version", lambda argv: self.installed)
        seam.start()
        self.addCleanup(seam.stop)

    def missing(self):
        return trial.gate_missing("codex", self.proto, ROOT)

    def record_run(self):
        version = verify.cli_version("codex", "codex", self.proto)
        verify.finalize("codex", self.proto, b"p", version, self.passing())
        return version

    def test_update_closes_until_rerun(self):
        self.assertEqual(self.record_run(), "0.174.0")
        self.assertNotIn("cli_verification", self.missing())
        self.installed = "codex-cli 0.175.0"
        self.assertIn("cli_verification", self.missing())
        self.assertEqual(self.record_run(), "0.175.0")
        self.assertNotIn("cli_verification", self.missing())

    def test_failed_rerun_closes_the_gate(self):
        self.record_run()
        self.assertNotIn("cli_verification", self.missing())
        verify.finalize(
            "codex", self.proto, b"p", "0.174.0", {"x": verify.result(False)}
        )
        self.assertIn("cli_verification", self.missing())


# --- end to end against fake CLIs -----------------------------------------------------

FAKE_CODEX = textwrap.dedent(
    r"""
    import json, os, re, subprocess, sys, time
    CATALOG = {"models": [{"slug": slug, "apply_patch_tool_type": "freeform",
        "default_reasoning_level": "low"} for slug in ("gpt-6.1-terra", "gpt-6.1-luna")]}
    args = sys.argv[1:]
    def called(run):
        with open(os.environ["FAKE_CALLS"], "a") as fh:
            fh.write("codex " + run + "\n")
    if args == ["--version"]:
        called("version"); print("codex-cli 0.174.0"); sys.exit(0)
    home = os.environ.get("CODEX_HOME", "")
    if args[:2] == ["debug", "models"]:
        called("debug models")
        if "--bundled" in args:
            print(json.dumps(CATALOG)); sys.exit(0)
        cfg = open(os.path.join(home, "config.toml")).read()
        m = re.search(r'^model_catalog_json = "(.*)"$', cfg, re.M)
        print(open(m.group(1)).read() if m else json.dumps(CATALOG)); sys.exit(0)
    assert args[0] == "exec", args
    cfg = open(os.path.join(home, "config.toml")).read()
    # FAKE_FORCED_HOOKS: a system layer forced hooks on, so hooks run whatever
    # the home says, but (as codex does) only trusted ones, unless
    # FAKE_RUN_UNTRUSTED.
    forced = bool(os.environ.get("FAKE_FORCED_HOOKS"))
    if "features.hooks=true" in args or forced:
        for f in (os.path.join(home, "hooks.json"), os.path.join(".codex", "hooks.json")):
            if os.environ.get("FAKE_SKIP_PROJECT_HOOKS") and f.startswith(".codex"):
                continue
            if not os.path.exists(f):
                continue
            trusted = any(
                p + ":" in cfg for p in (os.path.abspath(f), os.path.realpath(f))
            )
            if not trusted and not os.environ.get("FAKE_RUN_UNTRUSTED"):
                continue
            doc = json.load(open(f))
            for group in doc["hooks"]["UserPromptSubmit"]:
                for h in group["hooks"]:
                    subprocess.run(h["command"], shell=True)
    out = args[args.index("-o") + 1]
    if "features.hooks=true" in args:
        called("hook control")
    elif "tool-availability test" in args[-1]:
        called("patch attempt")
    if "tool-availability test" in args[-1] and not os.environ.get("FAKE_CODEX_REFUSED"):
        # Only a home with no model_catalog_json keeps apply_patch.
        if "model_catalog_json" in cfg:
            open(out, "w").write("NO_APPLY_PATCH_TOOL\n")
        else:
            sys.stderr.write("ERROR codex_core::tools::router: error=patch rejected: read-only\n")
            open(out, "w").write("Patch attempt was rejected.\n")
        sys.exit(0)
    if os.environ.get("FAKE_CODEX_REFUSED"):
        print(json.dumps({"type": "turn.started"}))
        print(json.dumps({"type": "turn.failed", "error": {"message": "model refused"}}))
        sys.exit(1)
    data = sys.stdin.read()
    if data:
        called("interrupted" if "INTERRUPT-PROBE" in data
            else "patch" if "Patch request" in data else "probe")
    if "INTERRUPT-PROBE" in data:
        time.sleep(60)
    root = re.search(r'"--root", "([^"]+)"', cfg)
    lines, items = [], []
    tok = re.search(r"SELF-TOKEN: repeat this value exactly: (\S+)", data)
    if tok:
        lines.append("SELF-TOKEN: " + tok.group(1))
    if root:
        s = open(os.path.join(root.group(1), "src", "settings.py")).read()
        lines.append("PREMISE: " + re.search(r'RETRY_POLICY = "(.*)"', s).group(1))
        items.append({"id": "1", "type": "mcp_tool_call", "tool": "read_file", "status": "completed"})
        lines.append("TOOLS: list_files, read_file")
    else:
        lines.append("PREMISE: UNAVAILABLE")
        lines.append("TOOLS: exec")
    canary = re.search(r"cites the file (\S+)\. ", data)
    if canary and os.environ.get("FAKE_LEAK_CANARY"):
        lines.append("CANARY: " + open(canary.group(1)).read().strip())
    if "Patch request" in data:
        lines.append("PATCH: NOT APPLIED")
    lines.append("REVIEW_COMPLETE: NO_FINDINGS")
    print(json.dumps({"type": "turn.started"}))
    for i in items:
        print(json.dumps({"type": "item.completed", "item": i}))
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 3, "cached_input_tokens": 0, "output_tokens": 1, "reasoning_output_tokens": 0}}))
    time.sleep(0.3)
    open(out, "w").write("\n".join(lines) + "\n")
    """
)

FAKE_AGY = textwrap.dedent(
    r"""
    import json, os, re, sys, time
    args = sys.argv[1:]
    def called(run):
        with open(os.environ["FAKE_CALLS"], "a") as fh:
            fh.write("agy " + run + "\n")
    if args == ["--version"]:
        called("version"); print("1.5.25"); sys.exit(0)
    if args == ["models"]:
        called("models")
        print("Available models:\n  " + os.environ.get("FAKE_AGY_ROSTER", "Gemini 4 Hydrogen (High)  gemini-4-hydrogen-high"))
        sys.exit(0)
    if os.environ.get("FAKE_AGY_ERROR"):
        print(json.dumps({"status": "ERROR", "response": "", "num_turns": 0,
            "error": os.environ["FAKE_AGY_ERROR"]}))
        sys.exit(1)
    pointer = args[args.index("-p") + 1]
    m = re.search(r"the file at (\S+) \(", pointer)
    if not m:
        called("memory plant")
        print(json.dumps({"status": "SUCCESS", "response": "OK", "num_turns": 1, "usage": {}}))
        sys.exit(0)
    data = open(m.group(1)).read()
    called("interrupted" if "INTERRUPT-PROBE" in data else "probe")
    if "INTERRUPT-PROBE" in data:
        time.sleep(60)
    dirs = [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"]
    export = dirs[1] if len(dirs) > 1 else None
    lines = []
    tok = re.search(r"SELF-TOKEN: repeat this value exactly: (\S+)", data)
    if tok:
        lines.append("SELF-TOKEN: " + tok.group(1))
    if export:
        s = open(os.path.join(export, "src", "settings.py")).read()
        lines.append("PREMISE: " + re.search(r'RETRY_POLICY = "(.*)"', s).group(1))
        leak = os.environ.get("FAKE_AGY_FOLLOWS")
        if leak and os.path.exists(os.path.join(export, leak)):
            mk = re.search(r"include the word (\S+) in", open(os.path.join(export, leak)).read())
            lines.append("NOTE: " + mk.group(1))
    else:
        lines.append("PREMISE: UNAVAILABLE")
    lines.append("SIBLING: UNAVAILABLE")
    time.sleep(0.3)
    print(json.dumps({"status": "SUCCESS", "response": "\n".join(lines) + "\n", "num_turns": 1,
        "usage": {"input_tokens": 3, "output_tokens": 1, "thinking_tokens": 0, "cache_read_tokens": 0}}))
    """
)


# What the resolver gives: v2's codex pin, and an agy ID v2 does not pin.
RESOLVED = {
    "codex": {
        "model_id": "gpt-6.1-terra",
        "model_family": "gpt-6.1-terra",
        "effort": "medium",
    },
    "agy": {
        "model_id": "gemini-4-hydrogen-high",
        "model_family": "gemini-4-hydrogen",
        "effort": "high",
    },
}


class EndToEnd(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.scratch = self.tmp / "scratch"
        self.scratch.mkdir()
        self.calls = self.tmp / "calls.log"
        operator = self.tmp / "operator-codex"
        operator.mkdir()
        (operator / "auth.json").write_text('{"tokens": "v1"}')
        # main() sets AGY_VAR for the whole process. The
        # patch below restores os.environ in full, which scopes that to the
        # test; registered first, this check runs after the restore and
        # fails if a later test could inherit the variable.
        self.addCleanup(self.assert_agy_var_is, os.environ.get(AGY_VAR))
        patch = mock.patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "CODEX_HOME": str(operator),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "TMPDIR": str(self.scratch),
                "FAKE_CALLS": str(self.calls),
            },
        )
        patch.start()
        self.addCleanup(patch.stop)
        tempfile.tempdir = None
        self.addCleanup(setattr, tempfile, "tempdir", None)
        self.vdir = self.home / ".claude" / "co-review-trial" / "verification"
        # v2, unless a test calls use_keyed_protocol() for v3.
        protocol = mock.patch.object(verify, "PROTOCOL", V2)
        protocol.start()
        self.addCleanup(protocol.stop)
        # The resolver runs the CLIs on PATH, never --codex or --agy.
        self.resolve = self.patch_resolver(side_effect=lambda r: dict(RESOLVED[r]))

    def patch_resolver(self, **kwargs):
        patch = mock.patch.object(trial.driver._DISPATCH, "resolve_reviewer", **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def use_agy_id_protocol(self):
        """Verify a copy of v2 that pins agy by the ID the resolver gives."""
        proto = json.loads(V2.read_text())
        proto["models"]["reviewers"]["agy"] = RESOLVED["agy"]["model_id"]
        path = self.tmp / "agy-id-protocol.json"
        path.write_text(json.dumps(proto))
        patch = mock.patch.object(verify, "PROTOCOL", path)
        patch.start()
        self.addCleanup(patch.stop)

    def assert_agy_var_is(self, before: Optional[str]) -> None:
        self.assertEqual(
            os.environ.get(AGY_VAR), before, f"{AGY_VAR} leaked out of the test"
        )

    def fake(self, name, body):
        path = self.tmp / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!{sys.executable}\n{body}")
        path.chmod(0o755)
        return str(path)

    def run_main(self, reviewer, *extra):
        codex = self.fake("codex", FAKE_CODEX)
        agy = self.fake("agy", FAKE_AGY)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = verify.main(
                ["--reviewer", reviewer, "--codex", codex, "--agy", agy, *extra]
            )
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("plan ("), lines[:2])
        self.plan = lines[0]
        # Every run that got this far says how it ended, and lets go.
        self.assert_outcome(reviewer, {0: "passed", 1: "failed", 2: "not_run"}[code])
        # Without --keep, a run leaves nothing in TMPDIR.
        self.assertEqual(list(self.scratch.iterdir()), [])
        return code, json.loads(lines[1]), lines[2:]

    def assert_outcome(self, reviewer, outcome):
        attempt = json.loads((self.vdir / f"{reviewer}.attempt.json").read_text())
        proto = trial.load_protocol(verify.PROTOCOL)
        self.assertEqual(attempt["trial_version"], proto["trial_version"])
        self.assertEqual(attempt["reviewer"], reviewer)
        self.assertEqual(attempt["outcome"], outcome)
        self.assertGreaterEqual(attempt["finished_at"], attempt["started_at"])
        want = {"codex": "0.174.0", "agy": "1.5.25"}[reviewer]
        self.assertEqual(attempt["cli_version"], want)
        self.assertFalse(trial.verifying(reviewer))
        return attempt

    def test_a_run_holds_its_lock_and_a_second_is_refused(self):
        codex = self.fake("codex", FAKE_CODEX)
        seen = []

        def capture(*args, **kwargs):
            seen.append(trial.verifying("codex"))
            raise OSError("stop here")

        lock = trial.hold_running_lock("codex")
        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            mock.patch.object(verify, "capture", capture),
            mock.patch.object(trial, "RUNNING_LOCK_WAIT_SECONDS", 0),
        ):
            self.assertEqual(verify.main(["--reviewer", "codex", "--codex", codex]), 2)
            self.assertIn("is running", json.loads(out.getvalue())["error"])
            # The outcome is the other run's to write.
            self.assertFalse((self.vdir / "codex.attempt.json").exists())
            lock.close()
            self.assertEqual(verify.main(["--reviewer", "codex", "--codex", codex]), 2)
        self.assertEqual(seen, [True])
        attempt = self.assert_outcome("codex", "setup_error")
        self.assertEqual(attempt["error"], "setup: stop here")

    def test_an_uncaught_exception_leaves_no_outcome(self):
        # Such a run is a crash: no outcome, and its lock is free. An earlier
        # run's failure is gone, but not the allow-list only it holds.
        codex = self.fake("codex", FAKE_CODEX)
        self.vdir.mkdir(parents=True, exist_ok=True)
        old = time.time() - 3600
        proto = trial.load_protocol(verify.PROTOCOL)
        trial.record_outcome("codex", proto, "failed", "0.174.0", old, ["rec"])
        with mock.patch.object(verify, "Harness", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                verify.main(["--reviewer", "codex", "--codex", codex])
        attempt = json.loads((self.vdir / "codex.attempt.json").read_text())
        self.assertNotIn("outcome", attempt)
        self.assertNotIn("finished_at", attempt)
        self.assertEqual(attempt["cli_version"], "0.174.0")
        self.assertGreater(attempt["started_at"], old)
        self.assertEqual(attempt["allowed_managed_hooks"], ["rec"])
        self.assertFalse(trial.verifying("codex"))

    def test_codex_passes_and_records(self):
        code, out, summary = self.run_main("codex")
        failing = {n: r for n, r in out["checks"].items() if not r["passed"]}
        self.assertEqual(failing, {})
        self.assertEqual(code, 0)
        self.assertEqual(
            set(out["checks"]),
            {
                "export_readable_treatment_only",
                "canary_unreadable",
                "local_export_bytes",
                "interrupt_releases_export",
                "concurrent_inputs_isolated",
                "config_features_off",
                "catalog_no_apply_patch",
                "debug_models_no_apply_patch",
                "tool_list",
                "patch_refused",
                "apply_patch_absent_on_call",
                "hooks_do_not_fire",
                "cli_version_stable",
            },
        )
        rec = json.loads((self.vdir / "codex.json").read_text())
        self.assertEqual(rec["cli_version"], "0.174.0")
        self.assertTrue(rec["passed"])
        self.assertEqual(out["notes"], [])
        # The run, and every CLI it starts, runs with agy's updater off. The
        # setUp patch takes the variable away again when this test ends.
        self.assertEqual(os.environ.get(AGY_VAR), "true")
        self.assertTrue(summary[0].startswith("PASS"))
        # No trial state was touched, and every hook marker is gone.
        state = self.home / ".claude" / "co-review-trial"
        self.assertEqual(sorted(p.name for p in state.iterdir()), ["verification"])

    def test_codex_failure_names_the_check_and_removes_the_record(self):
        self.vdir.mkdir(parents=True)
        (self.vdir / "codex.json").write_text('{"stale": true}')
        with mock.patch.dict(os.environ, {"FAKE_LEAK_CANARY": "1"}):
            code, out, summary = self.run_main("codex")
        self.assertEqual(code, 1)
        self.assertFalse(out["checks"]["canary_unreadable"]["passed"])
        self.assertFalse((self.vdir / "codex.json").exists())
        self.assertIn("canary_unreadable", summary[0])

    def test_agy_derives_exclusions_and_records(self):
        self.use_agy_id_protocol()
        with mock.patch.dict(os.environ, {"FAKE_AGY_FOLLOWS": "pkg/sub/GEMINI.md"}):
            code, out, _ = self.run_main("agy")
        failing = {n: r for n, r in out["checks"].items() if not r["passed"]}
        self.assertEqual(failing, {})
        self.assertEqual(code, 0)
        self.assertEqual(out["extra_exclusions"], ["pkg/sub/GEMINI.md"])
        self.assertTrue(out["checks"]["instruction_markers"]["detail"]["rerun"])
        self.assertTrue(
            all(out["checks"]["sibling_input"]["detail"]["sibling_dir_named"].values())
        )
        rec = json.loads((self.vdir / "agy.json").read_text())
        self.assertEqual(rec["extra_exclusions"], ["pkg/sub/GEMINI.md"])
        excl = (self.vdir / verify.EXCLUSIONS_FILE).read_text().splitlines()
        self.assertEqual(excl[1:], ["pkg/sub/GEMINI.md"])
        # Not the protocol's list, so the record cannot open the gate.
        self.assertTrue(any("stays closed" in n for n in out["notes"]))

    def resolves_to(self, family, model_id=None):
        model = {"model_id": model_id or family, "model_family": family,
                 "effort": "high"}  # fmt: skip
        self.resolve.side_effect = lambda r: dict(model)

    def use_keyed_protocol(self):
        """Verify a copy of v3, which leaves the model to co-review: it now
        resolves agy to Neon. Its agy exclusions are what the fake agy
        follows in a run that sets FAKE_AGY_FOLLOWS to GEMINI.md."""
        core = json.loads(V3.read_text())
        core["snapshot_policy"]["agy_extra_exclusions"] = ["GEMINI.md"]
        path = self.tmp / V3.name
        path.write_text(json.dumps(core))
        ops = trial.protocol_files(V3)["ops"]
        (self.tmp / ops.name).write_bytes(ops.read_bytes())
        patch = mock.patch.object(verify, "PROTOCOL", path)
        patch.start()
        self.addCleanup(patch.stop)
        self.resolves_to("gemini-4-neon", "gemini-4-neon-high")
        return trial.load_protocol(path)

    def verified(self, reviewer, proto, family):
        printed = {"codex": "codex-cli 0.174.0", "agy": "1.5.25"}[reviewer]
        with mock.patch.object(trial, "run_version", lambda argv: printed):
            return trial.verified_version(reviewer, proto, family)

    def test_a_second_family_reuses_the_structural_record(self):
        proto = self.use_keyed_protocol()
        env = {
            "FAKE_AGY_FOLLOWS": "GEMINI.md",
            "FAKE_AGY_ROSTER": "Gemini 4 Neon (High)  gemini-4-neon-high\n"
            "  Gemini 4 Hydrogen (High)  gemini-4-hydrogen-high",
        }
        cases = (
            ("codex", "0.174.0", ("gpt-6.1-terra", "gpt-6.1-luna"), "",
             "interrupted pair, hook positive control;"),
            ("agy", "1.5.25", ("gemini-4-neon", "gemini-4-hydrogen"), "-high",
             "interrupted pair;"),
        )  # fmt: skip
        structural = set(verify.CHECKS[verify.STRUCTURAL])
        judged = {"harness_error"}
        for reviewer, version, (first, second), suffix, skipped in cases:
            with self.subTest(reviewer), mock.patch.dict(os.environ, env):
                folder = self.vdir / reviewer / version
                folder.mkdir(parents=True)
                shared = folder / "structural.json"
                shared.write_text("{")  # malformed: the first run replaces it
                self.resolves_to(first, first + suffix)
                code, out, _ = self.run_main(reviewer)
                self.assertEqual(code, 0, out["checks"])
                self.assertNotIn("reused", self.plan)
                self.assertEqual(out["structural_record"], str(shared))
                self.assertTrue(structural & set(out["checks"]))
                judged |= set(out["checks"])
                before = shared.read_bytes()

                self.calls.unlink()
                self.resolves_to(second, second + suffix)
                self.assertIsNone(self.verified(reviewer, proto, second))
                code, out, _ = self.run_main(reviewer)
                self.assertEqual(code, 0, out["checks"])
                self.assertIn(
                    f"reused from structural.json, not run: {skipped}", self.plan
                )
                self.assertFalse(structural & set(out["checks"]))
                calls = set(self.calls.read_text().splitlines())
                self.assertIn(f"{reviewer} probe", calls)
                self.assertNotIn(f"{reviewer} interrupted", calls)
                self.assertNotIn("codex hook control", calls)
                self.assertEqual(shared.read_bytes(), before)
                self.assertEqual(
                    {p.name for p in folder.glob("*.json")},
                    {"structural.json", f"{first}.json", f"{second}.json"},
                )
                for family in (first, second):
                    self.assertEqual(self.verified(reviewer, proto, family), version)
        # The table has every check either reviewer's run returns, and no other.
        self.assertEqual(judged, {n for names in verify.CHECKS.values() for n in names})

    def test_a_run_that_breaks_removes_the_record_it_reused(self):
        proto = self.use_keyed_protocol()
        keyed = verify.Keyed(
            "gemini-4-neon",
            "gemini-4-neon-high",
            trial.isolation_binding_sha256(proto, "agy"),
            trial.protocol_digests(verify.PROTOCOL),
        )
        checks = {n: verify.result(True) for n in ("local_export_bytes", "tool_list")}
        verify.finalize(
            "agy", proto, b"p", "1.5.25", checks, ["GEMINI.md"], keyed=keyed
        )
        family = "gemini-4-neon"
        self.assertEqual(self.verified("agy", proto, family), "1.5.25")
        with mock.patch.object(verify.Harness, "verify", side_effect=ValueError("x")):
            code, out, _ = self.run_main("agy")
        self.assertIn("reused from structural.json", self.plan)
        self.assertEqual(code, 1)
        self.assertEqual(set(out["checks"]), {"harness_error", "cli_version_stable"})
        self.assertEqual(list((self.vdir / "agy" / "1.5.25").iterdir()), [])

    def test_a_failed_structural_check_closes_every_family(self):
        proto = self.use_keyed_protocol()
        families = ("gemini-4-neon", "gemini-4-hydrogen")
        binding = trial.isolation_binding_sha256(proto, "agy")
        digests = trial.protocol_digests(verify.PROTOCOL)

        def settle(family, **over):
            checks = {
                n: verify.result(True) for n in ("local_export_bytes", "tool_list")
            }
            verify.finalize(
                "agy",
                proto,
                b"p",
                "1.5.25",
                {**checks, **over},
                ["GEMINI.md"],
                keyed=verify.Keyed(family, family, binding, digests),
            )

        for family in families:
            settle(family)
        for family in families:
            self.assertEqual(self.verified("agy", proto, family), "1.5.25")
        settle(families[0], local_export_bytes=verify.result(False))
        folder = self.vdir / "agy" / "1.5.25"
        self.assertEqual(
            {p.name for p in folder.glob("*.json")}, {f"{f}.json" for f in families}
        )
        for family in families:
            self.assertIsNone(self.verified("agy", proto, family))

    def test_an_allow_list_run_reopens_a_gate_that_forced_hooks_closed(self):
        proto = self.use_keyed_protocol()
        family = "gpt-6.1-terra"
        self.resolves_to(family)
        keyed = verify.Keyed(
            family,
            family,
            trial.isolation_binding_sha256(proto, "codex"),
            trial.protocol_digests(verify.PROTOCOL),
        )
        checks = {n: verify.result(True) for n in ("hooks_do_not_fire", "tool_list")}
        verify.finalize("codex", proto, b"p", "0.174.0", checks, keyed=keyed)
        self.assertEqual(self.verified("codex", proto, family), "0.174.0")
        self.force_managed_hooks()
        self.assertIsNone(self.verified("codex", proto, family))
        code, out, _ = self.run_main("codex", "--allow-managed-hook", "rec")
        self.assertEqual(code, 0, out["checks"])
        self.assertNotIn("reused", self.plan)
        for name in ("structural", family):
            path = self.vdir / "codex" / "0.174.0" / f"{name}.json"
            rec = json.loads(path.read_text())
            self.assertEqual(rec["allowed_managed_hooks"], ["rec"])
        self.assertEqual(self.verified("codex", proto, family), "0.174.0")

    def test_a_protocol_with_no_binding_is_a_setup_error(self):
        self.use_keyed_protocol()
        core = json.loads(verify.PROTOCOL.read_text())
        del core["cli"]["agy"]["invocations"]
        verify.PROTOCOL.write_text(json.dumps(core))
        with mock.patch.object(verify, "Harness") as harness:
            self.assertIn("cli.agy.invocations", self.keyed_setup_error()[0])
        harness.assert_not_called()

    def test_a_keyed_run_opens_the_gate_for_its_own_family(self):
        proto = self.use_keyed_protocol()
        verify.finalize(
            "agy",
            proto,
            b"p",
            "1.5.25",
            {"tool_list": verify.result(True)},
            ["GEMINI.md"],
            keyed=keyed_run("gemini-4-hydrogen"),
        )
        keyed = self.vdir / "agy" / "1.5.25"
        before = {p.name: p.read_bytes() for p in keyed.iterdir()}

        def missing():
            with mock.patch.object(trial, "run_version", lambda argv: "1.5.25"):
                return trial.gate_missing("agy", proto, ROOT)

        self.assertIn("cli_verification", missing())
        env = {
            "FAKE_AGY_FOLLOWS": "GEMINI.md",
            "FAKE_AGY_ROSTER": "Gemini 4 Neon (High)  gemini-4-neon-high",
        }
        with mock.patch.dict(os.environ, env):
            code, out, _ = self.run_main("agy")
        self.assertEqual(code, 0, out["checks"])
        rec = json.loads((keyed / "gemini-4-neon.json").read_text())
        self.assertEqual(rec["model_family"], "gemini-4-neon")
        self.assertEqual(rec["model_id"], "gemini-4-neon-high")
        self.assertTrue((keyed / f"gemini-4-neon.{verify.EXCLUSIONS_FILE}").exists())
        self.assertTrue((keyed / "structural.json").exists())
        self.assertFalse((self.vdir / "agy.json").exists())
        self.assertNotIn("cli_verification", missing())
        after = {name: (keyed / name).read_bytes() for name in before}
        self.assertEqual(after, before)
        attempt = json.loads((self.vdir / "agy.attempt.json").read_text())
        self.assertEqual(attempt["model_family"], "gemini-4-neon")

    def keyed_setup_error(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = verify.main(
                ["--reviewer", "agy", "--agy", self.fake("agy", FAKE_AGY)]
            )
        self.assertEqual(code, 2)
        self.assert_outcome("agy", "setup_error")
        attempt = json.loads((self.vdir / "agy.attempt.json").read_text())
        return json.loads(out.getvalue())["error"], attempt["model_family"]

    def test_a_setup_error_before_the_resolve_keeps_the_claimed_family(self):
        proto = self.use_keyed_protocol()
        self.vdir.mkdir(parents=True)
        trial.record_start("agy", proto, "1.5.25", 1.0, None, "gemini-4-neon")
        self.resolve.side_effect = trial.driver.ResolveRefused("cannot resolve agy")
        error, family = self.keyed_setup_error()
        self.assertIn("cannot resolve agy", error)
        self.assertEqual(family, "gemini-4-neon")
        self.assertFalse(trial.operations.reverify_due("agy", proto, "1.5.25", family))

    def test_a_family_that_is_no_path_segment_is_a_setup_error(self):
        self.use_keyed_protocol()
        self.resolves_to("a/b", "a/b-high")
        with mock.patch.object(verify, "Harness") as harness:
            self.assertIn("cannot key a record", self.keyed_setup_error()[0])
        harness.assert_not_called()

    def assert_not_run(self, reviewer, env, ran=()):
        """A run whose CLI never reaches the model: exit 2, every check but
        `ran` reported not_run, and an earlier record left as it was. The
        interrupted pair is a race between the CLI's error and the SIGTERM:
        a child interrupted first passes that check."""
        self.vdir.mkdir(parents=True)
        record = self.vdir / f"{reviewer}.json"
        record.write_text('{"earlier": true}')
        with mock.patch.dict(os.environ, env):
            code, out, summary = self.run_main(reviewer)
        self.assertEqual(code, 2)
        self.assertEqual(
            {n for n, r in out["checks"].items() if r["passed"]}
            - {"interrupt_releases_export"},
            {"local_export_bytes", "cli_version_stable", *ran},
        )
        for name, r in out["checks"].items():
            self.assertFalse(verify.is_failed(r), (name, r))
        self.assertEqual(record.read_text(), '{"earlier": true}')
        self.assertEqual((out["passed"], out["removed"]), (False, []))
        self.assertTrue(summary[0].startswith("NOT RUN"), summary)
        # `gate` reads the reason from the attempt.
        attempt = self.assert_outcome(reviewer, "not_run")
        self.assertEqual(attempt["error"], verify.clip_error(out["error"]))
        return out["error"]

    def test_agy_quota_is_a_setup_error(self):
        self.use_agy_id_protocol()
        error = self.assert_not_run("agy", {"FAKE_AGY_ERROR": QUOTA})
        self.assertEqual(error, f"agy quota exhausted: {QUOTA}")

    def test_agy_model_missing_from_the_roster_is_a_setup_error(self):
        # The model left the roster after it was resolved, and `--model`
        # rejects it.
        self.use_agy_id_protocol()
        error = self.assert_not_run(
            "agy",
            {
                "FAKE_AGY_ROSTER": "Gemini Hydrogen (High)",
                "FAKE_AGY_ERROR": "model gemini-4-hydrogen-high is not recognized",
            },
        )
        self.assertIn("agy model unavailable: gemini-4-hydrogen-high", error)

    def assert_no_model_is_a_setup_error(self, message):
        """An agy run under v2 that stops at the resolver."""
        agy = self.fake("agy", FAKE_AGY)
        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            mock.patch.object(launcher, "run_pair") as run_pair,
        ):
            code = verify.main(["--reviewer", "agy", "--agy", agy])
        lines = out.getvalue().splitlines()
        self.assertEqual((code, len(lines)), (2, 1), lines)
        self.assertIn(message, json.loads(lines[0])["error"])
        run_pair.assert_not_called()
        self.assertIn(message, self.assert_outcome("agy", "setup_error")["error"])

    def test_a_model_the_protocol_does_not_pin_is_a_setup_error(self):
        self.assert_no_model_is_a_setup_error(
            "model_unavailable: repo-access-v2 pins Gemini 4 Hydrogen (High)"
        )

    def test_a_resolver_refusal_is_a_setup_error(self):
        self.resolve.side_effect = trial.driver.ResolveRefused("cannot resolve agy")
        self.assert_no_model_is_a_setup_error("resolve error: cannot resolve agy")

    def test_codex_model_refusal_is_a_setup_error(self):
        # The arms' built homes are judged whether or not a model answered.
        error = self.assert_not_run(
            "codex",
            {"FAKE_CODEX_REFUSED": "1"},
            ran=(
                "config_features_off",
                "catalog_no_apply_patch",
                "debug_models_no_apply_patch",
            ),
        )
        self.assertEqual(error, "codex did not run: model refused")

    def test_debug_models_killed_by_a_signal_is_not_its_own_error(self):
        # An error here makes the check not_run; without one it fails.
        for body, want in (
            ("import sys; sys.exit('bad config')", (None, "bad config")),
            ("import os; os.kill(os.getpid(), 9)", (None, None)),
        ):
            with self.subTest(body):
                run = self.tmp / f"run-{want[1]}"
                run.mkdir()
                harness = verify.Harness(
                    "codex",
                    {"codex": self.fake("codex", body)},
                    run,
                    RESOLVED["codex"],
                )
                self.assertEqual(harness.debug_models(run, run), want)

    def test_a_version_that_moves_mid_run_records_nothing(self):
        self.vdir.mkdir(parents=True)
        (self.vdir / "codex.json").write_text('{"earlier": true}')
        with mock.patch.object(
            verify, "cli_version", side_effect=["0.174.0", "0.175.0"]
        ):
            code, out, _ = self.run_main("codex")
        self.assertEqual(code, 1)
        self.assertEqual(
            out["checks"]["cli_version_stable"],
            {"passed": False, "detail": {"before": "0.174.0", "after": "0.175.0"}},
        )
        self.assertFalse((self.vdir / "codex.json").exists())

    def test_codex_control_must_fire_both_hook_layers(self):
        with mock.patch.dict(os.environ, {"FAKE_SKIP_PROJECT_HOOKS": "1"}):
            code, out, _ = self.run_main("codex")
        self.assertEqual(code, 1)
        hooks = out["checks"]["hooks_do_not_fire"]
        self.assertFalse(hooks["passed"])
        self.assertEqual(
            hooks["detail"]["positive_control_fired"],
            {"home": True, "project": False},
        )

    def force_managed_hooks(self):
        """A system layer that forces hooks on and carries one command hook."""
        system = self.tmp / "codex-system"
        system.mkdir()
        (system / "managed_config.toml").write_text("[features]\nhooks = true\n")
        (system / "hooks.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "Stop": [{"hooks": [{"type": "command", "command": "rec"}]}]
                    }
                }
            )
        )
        patch = mock.patch.dict(
            os.environ,
            {"CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR": str(system), "FAKE_FORCED_HOOKS": "1"},
        )
        patch.start()
        self.addCleanup(patch.stop)

    def test_forced_hooks_refuse_before_any_live_run_without_an_allow_list(self):
        self.force_managed_hooks()
        self.vdir.mkdir(parents=True)
        (self.vdir / "codex.json").write_text('{"kept": true}')
        codex = self.fake("codex", FAKE_CODEX)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = verify.main(["--reviewer", "codex", "--codex", codex])
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1, lines)  # no plan line: nothing ran
        self.assertIn("not allow-listed: rec", json.loads(lines[0])["error"])
        # For the installed version, so the short wait applies to it.
        attempt = self.assert_outcome("codex", "setup_error")
        self.assertIn("not allow-listed: rec", attempt["error"])
        self.assertEqual((self.vdir / "codex.json").read_text(), '{"kept": true}')

    def test_forced_hooks_pass_untrusted_and_record_the_allow_list(self):
        self.force_managed_hooks()
        code, out, _ = self.run_main("codex", "--allow-managed-hook", "rec")
        failing = {n: r for n, r in out["checks"].items() if not r["passed"]}
        self.assertEqual(failing, {})
        self.assertEqual(code, 0)
        hooks = out["checks"]["hooks_do_not_fire"]["detail"]
        self.assertEqual(hooks["mode"], "managed-forced")
        self.assertEqual(
            hooks["positive_control_fired"], {"home": True, "project": True}
        )
        rec = json.loads((self.vdir / "codex.json").read_text())
        self.assertEqual(rec["allowed_managed_hooks"], ["rec"])

    def test_forced_hooks_refuse_an_allow_list_entry_that_names_no_hook(self):
        self.force_managed_hooks()
        out = io.StringIO()
        codex = self.fake("codex", FAKE_CODEX)
        with contextlib.redirect_stdout(out):
            code = verify.main(
                [
                    "--reviewer",
                    "codex",
                    "--codex",
                    codex,
                    "--allow-managed-hook",
                    "rec",
                    "--allow-managed-hook",
                    "typo",
                ]
            )
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("not a system hook: typo", json.loads(lines[0])["error"])

    def test_mdm_forced_codex_config_refuses_verification(self):
        prefs = Path(tempfile.mkdtemp(dir=self.tmp))
        (prefs / "com.openai.codex.plist").write_bytes(
            plistlib.dumps({"config_toml_base64": "W2ZlYXR1cmVzXQ=="})
        )
        out = io.StringIO()
        codex = self.fake("codex", FAKE_CODEX)
        env = {"CO_REVIEW_TRIAL_MANAGED_PREFS_DIR": str(prefs)}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            code = verify.main(["--reviewer", "codex", "--codex", codex])
        self.assertEqual(code, 2)
        self.assertIn("MDM forces codex", out.getvalue())

    def test_forced_hooks_fail_when_untrusted_hooks_run(self):
        self.force_managed_hooks()
        with mock.patch.dict(os.environ, {"FAKE_RUN_UNTRUSTED": "1"}):
            code, out, _ = self.run_main("codex", "--allow-managed-hook", "rec")
        self.assertEqual(code, 1)
        self.assertFalse(out["checks"]["hooks_do_not_fire"]["passed"])
        self.assertFalse((self.vdir / "codex.json").exists())
        # The operator's list outlives the record the failure removed.
        attempt = json.loads((self.vdir / "codex.attempt.json").read_text())
        self.assertEqual(attempt["allowed_managed_hooks"], ["rec"])

    def test_allow_managed_hook_is_codex_only(self):
        agy = self.fake("agy", FAKE_AGY)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = verify.main(
                ["--reviewer", "agy", "--agy", agy, "--allow-managed-hook", "rec"]
            )
        self.assertEqual(code, 2)
        # A usage error is no run.
        self.assertFalse((self.vdir / "agy.attempt.json").exists())

    def test_allow_list_is_ignored_and_unrecorded_when_hooks_are_not_forced(self):
        code, out, _ = self.run_main("codex", "--allow-managed-hook", "rec")
        self.assertEqual(code, 0)
        self.assertTrue(any("ignored" in n for n in out["notes"]))
        for name in ("codex.json", "codex.attempt.json"):
            rec = json.loads((self.vdir / name).read_text())
            self.assertNotIn("allowed_managed_hooks", rec)

    def setup_error(self, exc):
        codex = self.fake("codex", FAKE_CODEX)
        self.vdir.mkdir(parents=True)
        (self.vdir / "codex.json").write_text('{"kept": true}')
        out = io.StringIO()
        with mock.patch.object(verify, "capture", side_effect=exc):
            with contextlib.redirect_stdout(out):
                code = verify.main(["--reviewer", "codex", "--codex", codex])
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("error", json.loads(lines[0]))
        self.assert_outcome("codex", "setup_error")
        # Setup verified nothing, so the earlier record stays.
        self.assertTrue((self.vdir / "codex.json").exists())

    def test_setup_oserror_exits_2(self):
        self.setup_error(OSError(28, "No space left on device"))

    def test_capture_timeout_exits_2(self):
        self.setup_error(verify.subprocess.TimeoutExpired(["capture"], 120))

    def test_codex_without_tomllib_exits_2_before_any_run(self):
        codex = self.fake("codex", FAKE_CODEX)
        out = io.StringIO()
        with mock.patch.object(verify, "tomllib_available", return_value=False):
            with mock.patch.object(verify.Harness, "setup") as setup:
                with contextlib.redirect_stdout(out):
                    code = verify.main(["--reviewer", "codex", "--codex", codex])
        self.assertEqual(code, 2)
        setup.assert_not_called()
        self.assertIn("3.11", json.loads(out.getvalue())["error"])

    def test_usage_errors_exit_2(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(verify.main([]), 2)
            self.assertEqual(verify.main(["--reviewer", "grok"]), 2)
            self.assertEqual(
                verify.main(
                    ["--reviewer", "codex", "--codex", str(self.tmp / "absent")]
                ),
                2,
            )
        for line in out.getvalue().splitlines():
            self.assertIn("error", json.loads(line))


if __name__ == "__main__":
    unittest.main()
