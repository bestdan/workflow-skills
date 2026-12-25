#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-trial.py.

HOME points at a temp dir for every case, so the state root is a fixture.
The gate's CLI probe goes through the module's run_version() seam, which the
in-process cases replace; one case runs the script as a subprocess with HOME
set, so the argparse and exit-code wiring is exercised for real.
"""

import builtins
import contextlib
import copy
import dataclasses
import errno
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import plistlib
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"
PROTOCOLS = ROOT / "scripts" / "co-review-trial"
SHIPPED = PROTOCOLS / "repo-access-v3.core.json"
# The retired default. TrialCase's fixture has its shape, a single file that
# names each reviewer's model; KeyedVerificationTests and the split-protocol
# tests take the shape v3 has.
V2 = PROTOCOLS / "repo-access-v2.json"
# An empty codex system layer, so a host whose /etc/codex forces hooks on
# does not close the gate these tests expect open.
_NO_CODEX_SYSTEM = tempfile.TemporaryDirectory()
os.environ["CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR"] = _NO_CODEX_SYSTEM.name
_NO_MANAGED_PREFS = tempfile.TemporaryDirectory()
os.environ["CO_REVIEW_TRIAL_MANAGED_PREFS_DIR"] = _NO_MANAGED_PREFS.name

_spec = importlib.util.spec_from_file_location("co_review_trial", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
trial = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trial)

VERSION = "repo-access-v2"
OTHER = "repo-access-other-v1"
REPO = "owner/name"
CLI_PIN = "0.174.0"
KEY = b"trial secret key bytes"
SHARED_TRIAL_PINS = (
    "scripts/coreview-dispatch.py",
    "scripts/agy_roster.py",
    "scripts/coreview-reviewer-gate.py",
    "scripts/coreview-rule-drift.py",
)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data)
    else:
        path.write_text(json.dumps(data))


CODEX_MODEL = {
    "model_id": "gpt-6.1-terra",
    "model_family": "gpt-6.1-terra",
    "effort": "high",
}
# What co-review resolves for agy, which v2 pins by its display label.
AGY_BY_ID = {
    "model_id": "gemini-4-hydrogen-high",
    "model_family": "gemini-4-hydrogen",
    "effort": "high",
}
AGY_AS_PINNED = dict(AGY_BY_ID, model_id="Gemini 4 Hydrogen (High)")


def fake_resolve(reviewer):
    """co-review's resolver, giving each reviewer the model v2 pins."""
    return dict({"codex": CODEX_MODEL, "agy": AGY_AS_PINNED}[reviewer])


def model_args(model):
    return (
        "--model-id", model["model_id"], "--model-family", model["model_family"],
        "--effort", model["effort"],
    )  # fmt: skip


class TrialCase(unittest.TestCase):
    """Temp HOME, temp plugin root and a frozen all-present fixture."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state = self.home / ".claude" / "co-review-trial"
        self.plugin = self.tmp / "plugin"
        for name, patch in (
            (
                "HOME",
                mock.patch.dict(
                    os.environ,
                    {
                        "HOME": str(self.home),
                        # `gate` purges expired captures from this store.
                        "CO_REVIEW_TRIAL_HOME": str(self.state),
                        "GIT_CONFIG_GLOBAL": "/dev/null",
                        "GIT_CONFIG_NOSYSTEM": "1",
                    },
                ),
            ),
            ("PLUGIN_ROOT", mock.patch.object(trial, "PLUGIN_ROOT", self.plugin)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.version_calls = []
        self.installed: Optional[str] = "codex-cli " + CLI_PIN
        seam = mock.patch.object(trial, "run_version", self.fake_run_version)
        seam.start()
        self.addCleanup(seam.stop)
        # `gate` may start a re-verification; never a real one here.
        self.reverify_calls: List[str] = []
        self.reverify_hooks: List[List[str]] = []

        def fake_spawn(reviewer: str, log: Path, hooks: List[str]) -> None:
            self.reverify_calls.append(reviewer)
            self.reverify_hooks.append(list(hooks))

        spawn = mock.patch.object(trial, "spawn_reverify", fake_spawn)
        spawn.start()
        self.addCleanup(spawn.stop)
        # Never this machine's `agy models` or codex config.
        resolver = mock.patch.object(
            trial.driver._DISPATCH, "resolve_reviewer", side_effect=fake_resolve
        )
        self.resolve = resolver.start()
        self.addCleanup(resolver.stop)

        self.origin = str(self.tmp / "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True)
        self.proto = json.loads(V2.read_text())
        del self.proto["superseded_by"]
        self.proto["frozen"] = True
        self.proto["reservation_store"]["remote"] = self.origin
        self.proto["launch_slots"]["key_commitment"] = hashlib.sha256(KEY).hexdigest()
        pins = {}
        for rel in (
            "skills/co-review/review_prompt.md",
            "scripts/co-review-trial.py",
            *SHARED_TRIAL_PINS,
        ):
            body = (ROOT / rel).read_bytes()
            write(self.plugin / rel, body)
            pins[rel] = hashlib.sha256(body).hexdigest()
        rel = "scripts/co-review-trial/matcher-prompt.md"
        write(self.plugin / rel, (ROOT / rel).read_bytes())
        self.proto["pinned_files"] = pins
        # `launch` stamps the plugin version on both children.
        write(self.plugin / ".claude-plugin" / "plugin.json", {"version": "1.2.3"})
        self.protocol_path = self.tmp / "protocol.json"
        self.save_protocol()

        write(self.state / "consent.json", {REPO: ["codex", "agy"]})
        write(
            self.state / "cohorts.json",
            {
                "codex": {"status": "open", "enrolled": 0},
                "agy": {"status": "open", "enrolled": 0},
            },
        )
        write(
            self.state / "store.json",
            {
                "trial_version": VERSION,
                "remote": self.origin,
                "reachable": True,
                "checked_at": "2026-12-06T00:00:00Z",
            },
        )
        write(self.state / "hmac.key", KEY)
        self.make_clone(self.origin)
        write(
            self.state / "verification" / "codex.json",
            {
                "trial_version": VERSION,
                "reviewer": "codex",
                "cli_version": CLI_PIN,
                "passed": True,
            },
        )
        write(
            self.state / "permissions" / "codex.json",
            {"trial_version": VERSION, "reviewer": "codex", "passed": True},
        )

    def make_clone(self, remote):
        clone = self.state / "store-clone"
        clone.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init", "-q", "--bare", str(clone)], check=True, capture_output=True
        )
        subprocess.run(
            ["git", f"--git-dir={clone}", "config", "remote.origin.url", remote],
            check=True,
        )

    def save_protocol(self):
        write(self.protocol_path, self.proto)

    def pin_isolation_files(self):
        """The two pins the isolation binding needs, for a keyed fixture. Not
        in setUp(), so that a binding computed in legacy mode raises. The
        caller saves the protocol."""
        for rel in trial.ISOLATION_PINS:
            body = (ROOT / rel).read_bytes()
            write(self.plugin / rel, body)
            self.proto["pinned_files"][rel] = hashlib.sha256(body).hexdigest()

    def keyed_record(self, reviewer, version, family=None, **over):
        """Write a record that is current for the saved protocol: `family`'s,
        or the structural one without a family. A None in `over` drops the
        field."""
        proto = trial.load_protocol(self.protocol_path)
        data = {
            "trial_version": VERSION,
            "reviewer": reviewer,
            "cli_version": version,
            "passed": True,
            "binding_sha256": trial.isolation_binding_sha256(proto, reviewer),
        }
        if family is not None:
            data["model_family"] = family
            if reviewer == "agy":
                data["extra_exclusions"] = ["AGENTS.md", "GEMINI.md"]
        data.update(over)
        folder = self.state / "verification" / reviewer / version
        path = folder / f"{family or 'structural'}.json"
        write(path, {k: v for k, v in data.items() if v is not None})
        return path

    def fake_run_version(self, argv):
        self.version_calls.append(argv)
        return self.installed

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = trial.main(list(argv))
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, f"expected one JSON line, got {lines!r}")
        return code, json.loads(lines[0])

    def gate(self, reviewer="codex"):
        with mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path):
            return self.run_main("gate", reviewer)

    def attempt(self, reviewer="codex"):
        path = self.state / "verification" / f"{reviewer}.attempt.json"
        return json.loads(path.read_text())

    def end_run(self, outcome, version, reviewer="codex", error=None):
        """What a stub verifier leaves behind when it exits. The start is the
        claim's, so a test can tell the two times apart."""
        path = self.state / "verification" / f"{reviewer}.attempt.json"
        claim = json.loads(path.read_text()) if path.exists() else {}
        started = claim.get("started_at", time.time())
        trial.record_outcome(
            reviewer, self.proto, outcome, version, started, error=error
        )

    def age_attempt(self, seconds, reviewer="codex"):
        """The attempt as it reads `seconds` later."""
        data = self.attempt(reviewer)
        for key in ("started_at", "finished_at"):
            if key in data:
                data[key] -= seconds
        write(self.state / "verification" / f"{reviewer}.attempt.json", data)

    def eligible(self, **over):
        opts = {
            "reviewer": "codex",
            "repo": REPO,
            "mode": "interactive",
            "reconciler_model": "claude-opus-5-5",
            "own_repo": True,
            "selected": True,
            "skipped": False,
        }
        opts.update(over)
        argv = [
            "eligible",
            opts["reviewer"],
            "--repo",
            opts["repo"],
            "--mode",
            opts["mode"],
            "--reconciler-model",
            opts["reconciler_model"],
            "--protocol",
            str(self.protocol_path),
        ]
        for flag in ("own_repo", "selected", "skipped"):
            if opts[flag]:
                argv.append("--" + flag.replace("_", "-"))
        return self.run_main(*argv)


class EligibleTests(TrialCase):
    def test_baseline_is_yes(self):
        code, out = self.eligible()
        self.assertEqual(
            (code, out), (0, {"reviewer": "codex", "eligible": "yes", "reasons": []})
        )

    def test_agy_baseline_is_yes(self):
        code, out = self.eligible(reviewer="agy")
        self.assertEqual((code, out["eligible"]), (0, "yes"))

    def test_unattended_is_eligible(self):
        self.assertEqual(self.eligible(mode="unattended")[0], 0)

    def test_each_exclusion_flips_to_no(self):
        def cohort(status="open", enrolled=0):
            return lambda: write(
                self.state / "cohorts.json",
                {"codex": {"status": status, "enrolled": enrolled}},
            )

        cases: list = [
            (
                "unenrolled reviewer",
                {"reviewer": "copilot"},
                None,
                "reviewer-not-enrolled",
            ),
            ("post", {"mode": "post"}, None, "post-excluded"),
            ("not own repo", {"own_repo": False}, None, "not-own-repo"),
            (
                "reconciler",
                {"reconciler_model": "claude-fable-5-2"},
                None,
                "reconciler-vendor-mismatch",
            ),
            (
                # A Codex coordinator that reconciles itself plans its own
                # model, so it is never a candidate.
                "codex reconciles itself",
                {"reconciler_model": "gpt-6-astra"},
                None,
                "reconciler-vendor-mismatch",
            ),
            ("unselected", {"selected": False}, None, "not-selected"),
            ("skipped", {"skipped": True}, None, "skipped"),
            ("other repo", {"repo": "owner/other"}, None, "no-consent"),
            (
                "consent lacks reviewer",
                {},
                lambda: write(self.state / "consent.json", {REPO: ["agy"]}),
                "no-consent",
            ),
            (
                "no consent file",
                {},
                lambda: (self.state / "consent.json").unlink(),
                "no-consent",
            ),
            ("paused", {}, cohort("paused"), "cohort-not-open"),
            ("closed", {}, cohort("closed"), "cohort-not-open"),
            (
                "no cohorts file",
                {},
                lambda: (self.state / "cohorts.json").unlink(),
                "cohort-not-open",
            ),
            (
                "reviewer absent from cohorts",
                {},
                lambda: write(
                    self.state / "cohorts.json",
                    {"agy": {"status": "open", "enrolled": 0}},
                ),
                "cohort-not-open",
            ),
            ("full", {}, cohort(enrolled=285), "cohort-full"),
            ("past full", {}, cohort(enrolled=300), "cohort-full"),
            # bool is an int subclass; false must not read as an empty cohort.
            ("bool count", {}, cohort(enrolled=False), "cohort-full"),
            ("negative count", {}, cohort(enrolled=-1), "cohort-full"),
        ]
        for name, over, mutate, reason in cases:
            with self.subTest(name):
                self.setUp()
                if mutate:
                    mutate()
                code, out = self.eligible(**over)
                self.assertEqual(code, 1)
                self.assertEqual(out["eligible"], "no")
                self.assertEqual(out["reasons"], [reason])

    def test_one_below_target_is_not_full(self):
        write(
            self.state / "cohorts.json", {"codex": {"status": "open", "enrolled": 284}}
        )
        self.assertEqual(self.eligible()[0], 0)

    def test_lists_every_failing_reason(self):
        code, out = self.eligible(own_repo=False, skipped=True)
        self.assertEqual(code, 1)
        self.assertEqual(out["reasons"], ["not-own-repo", "skipped"])

    def test_does_not_evaluate_the_gate(self):
        (self.state / "store.json").unlink()
        self.assertEqual(self.eligible()[0], 0)
        self.assertEqual(self.version_calls, [])


AIWATCH = "/usr/local/bin/recorder hook --client codex"


class ManagedHookGateTests(TrialCase):
    """codex's system layer can force hooks on past the arms' `hooks = false`;
    the gate then needs every system hook on the record's allow-list."""

    def setUp(self):
        super().setUp()
        self.system = self.tmp / "codex-system"
        self.system.mkdir()
        self.prefs = self.tmp / "managed-prefs"
        (self.prefs / pwd.getpwuid(os.getuid()).pw_name).mkdir(parents=True)
        patch = mock.patch.dict(
            os.environ,
            {
                "CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR": str(self.system),
                "CO_REVIEW_TRIAL_MANAGED_PREFS_DIR": str(self.prefs),
            },
        )
        patch.start()
        self.addCleanup(patch.stop)

    def force_on(self, name="managed_config.toml"):
        (self.system / name).write_text("[features]\nhooks = true\n")

    def hooks(self, *commands, kind="command"):
        groups = [{"hooks": [{"type": kind, "command": c}]} for c in commands]
        write(self.system / "hooks.json", {"hooks": {"PreToolUse": groups}})

    def allow(self, *commands):
        path = self.state / "verification" / "codex.json"
        rec = json.loads(path.read_text())
        rec["allowed_managed_hooks"] = list(commands)
        write(path, rec)

    def missing(self):
        return self.gate()[1]["missing"]

    def test_hooks_not_forced_on_need_no_allow_list(self):
        self.hooks(AIWATCH)
        self.assertEqual(self.missing(), [])

    def test_forced_on_closes_without_an_allow_list(self):
        for name in ("managed_config.toml", "requirements.toml"):
            with self.subTest(name):
                self.setUp()
                self.force_on(name)
                self.hooks(AIWATCH)
                self.assertEqual(self.missing(), ["cli_verification"])

    def test_forced_on_opens_when_every_hook_is_allowed(self):
        self.force_on()
        self.hooks(AIWATCH)
        self.allow(AIWATCH)
        self.assertEqual(self.missing(), [])

    def test_a_hook_added_after_verification_closes_the_gate(self):
        self.force_on()
        self.allow(AIWATCH)
        for change in (
            lambda: self.hooks(AIWATCH, "inject-context"),
            lambda: (self.system / "requirements.toml").write_text(
                '[[hooks.UserPromptSubmit]]\nhooks = [{type = "command", '
                'command = "inject-context"}]\n'
            ),
            lambda: self.hooks(AIWATCH, kind="mcp_tool"),
            lambda: (self.system / "hooks.json").write_text("{not json"),
        ):
            with self.subTest(change):
                for f in ("hooks.json", "requirements.toml"):
                    (self.system / f).unlink(missing_ok=True)
                self.hooks(AIWATCH)
                change()
                self.assertEqual(self.missing(), ["cli_verification"])
                # The record passed, and only the owner can approve the hook.
                out = self.gate()[1]
                self.assertEqual(
                    (out["cause"], out["reverify"]), ("isolation_failed", None)
                )

    def test_an_update_reverifies_with_the_earlier_allow_list(self):
        # Without it the verifier refuses every automatic run on this host.
        self.force_on()
        self.hooks(AIWATCH)
        self.allow(AIWATCH)
        self.installed = "codex-cli 0.199.0"
        self.assertEqual(self.gate()[1]["reverify"], "0.199.0")
        self.assertEqual(self.reverify_hooks, [[AIWATCH]])
        self.assertEqual(self.attempt()["allowed_managed_hooks"], [AIWATCH])
        # That run fails and removes the record; the next day's retry still
        # has the list, from the attempt.
        (self.state / "verification" / "codex.json").unlink()
        self.end_run("failed", "0.199.0")
        self.age_attempt(trial.operations.REVERIFY_RETRY_SECONDS + 1)
        self.assertEqual(self.gate()[1]["reverify"], "0.199.0")
        self.assertEqual(self.reverify_hooks, [[AIWATCH], [AIWATCH]])

    def test_carried_hooks_follow_the_record_then_the_attempt(self):
        self.force_on()
        self.hooks(AIWATCH)
        carried = trial.carried_managed_hooks
        listed = {"allowed_managed_hooks": [AIWATCH]}
        self.assertEqual(carried("agy", listed, listed), [])
        self.assertEqual(carried("codex", None, listed), [AIWATCH])
        self.assertEqual(carried("codex", {"passed": True}, listed), [AIWATCH])
        # A record's list decides, even empty: no revival from the attempt.
        empty: Dict[str, List[str]] = {"allowed_managed_hooks": []}
        self.assertEqual(carried("codex", empty, listed), [])
        for bad in ("x", [""], [1], None):
            with self.subTest(bad=bad):
                record = {"allowed_managed_hooks": bad}
                self.assertEqual(carried("codex", record, listed), [])

    def test_a_hook_removed_since_approval_is_not_carried(self):
        # The verifier refuses an allow-listed entry that is no longer a
        # system hook; carrying it would fail every automatic run.
        self.force_on()
        self.hooks(AIWATCH, "old-recorder")
        self.allow(AIWATCH, "old-recorder")
        self.hooks(AIWATCH)
        self.installed = "codex-cli 0.199.0"
        self.assertEqual(self.gate()[1]["reverify"], "0.199.0")
        self.assertEqual(self.reverify_hooks, [[AIWATCH]])

    def test_a_failed_spawn_keeps_the_only_copy_of_the_allow_list(self):
        self.force_on()
        self.hooks(AIWATCH)
        self.allow(AIWATCH)
        self.installed = "codex-cli 0.199.0"
        self.gate()
        # The run fails and removes the record; the attempt holds the list.
        (self.state / "verification" / "codex.json").unlink()
        self.end_run("failed", "0.199.0")
        self.age_attempt(trial.operations.REVERIFY_RETRY_SECONDS + 1)

        def refuse(reviewer, log, hooks):
            raise OSError("no such file")

        with mock.patch.object(trial, "spawn_reverify", refuse):
            self.assertIsNone(self.gate()[1]["reverify"])
        kept = self.attempt()
        self.assertEqual(kept["allowed_managed_hooks"], [AIWATCH])
        self.assertNotIn("started_at", kept)
        # The next review retries at once, still with the list.
        self.assertEqual(self.gate()[1]["reverify"], "0.199.0")
        self.assertEqual(self.reverify_hooks[-1], [AIWATCH])

    def test_forced_on_closes_on_a_record_verified_with_hooks_off(self):
        self.force_on()  # no system hooks at all
        self.assertEqual(self.missing(), ["cli_verification"])
        self.allow()  # an empty list: a managed-forced verification ran
        self.assertEqual(self.missing(), [])

    def test_an_unreadable_managed_file_closes_even_when_not_forced(self):
        self.allow(AIWATCH)
        for name in ("managed_config.toml", "requirements.toml"):
            with self.subTest(name):
                for f in ("managed_config.toml", "requirements.toml"):
                    (self.system / f).unlink(missing_ok=True)
                for bad in ("tru", '"true"', "1"):
                    (self.system / name).write_text(f"[features]\nhooks = {bad}\n")
                    self.assertEqual(self.missing(), ["cli_verification"])

    def test_mdm_forced_codex_config_closes_the_gate(self):
        self.allow(AIWATCH)
        for where in (self.prefs, self.prefs / pwd.getpwuid(os.getuid()).pw_name):
            for key in ("config_toml_base64", "requirements_toml_base64"):
                with self.subTest(where=where, key=key):
                    plist = where / "com.openai.codex.plist"
                    plist.write_bytes(plistlib.dumps({"other": 1}))
                    self.assertEqual(self.missing(), [])
                    plist.write_bytes(plistlib.dumps({key: "W2ZlYXR1cmVzXQ=="}))
                    self.assertEqual(self.missing(), ["cli_verification"])
                    plist.write_bytes(b"not a plist")
                    self.assertEqual(self.missing(), ["cli_verification"])
                    plist.unlink()

    def test_user_level_mdm_check_ignores_the_environment_username(self):
        self.allow(AIWATCH)
        user = self.prefs / pwd.getpwuid(os.getuid()).pw_name
        (user / "com.openai.codex.plist").write_bytes(
            plistlib.dumps({"config_toml_base64": "W2ZlYXR1cmVzXQ=="})
        )
        stale = {"LOGNAME": "stale", "USER": "stale"}
        with mock.patch.dict(os.environ, stale):
            self.assertEqual(self.missing(), ["cli_verification"])

    def test_an_unresolvable_user_closes_the_gate(self):
        self.allow(AIWATCH)
        with mock.patch.object(trial.pwd, "getpwuid", side_effect=KeyError(1)):
            self.assertEqual(self.missing(), ["cli_verification"])
            self.assertTrue(
                any(
                    "cannot resolve the current user" in b
                    for b in trial.managed_hooks_blockers([AIWATCH])
                )
            )

    def test_hooks_json_without_a_hooks_key_holds_no_hooks(self):
        self.force_on()
        self.allow()
        (self.system / "hooks.json").write_text("{}")
        self.assertEqual(self.missing(), [])
        (self.system / "hooks.json").write_text("[]")
        self.assertEqual(self.missing(), ["cli_verification"])

    def test_other_system_files_that_add_or_hide_hooks_close_the_gate(self):
        self.allow(AIWATCH)
        for name, text in (
            (
                "managed_config.toml",
                "[features]\nhooks = true\n\n[[hooks.Stop]]\nhooks = [{type = "
                '"command", command = "inject-context"}]\n',
            ),
            ("config.toml", "[hooks\n"),
        ):
            with self.subTest(name):
                for f in ("managed_config.toml", "config.toml"):
                    (self.system / f).unlink(missing_ok=True)
                self.force_on()
                (self.system / name).write_text(text)
                self.assertEqual(self.missing(), ["cli_verification"])


class GateTests(TrialCase):
    def test_open_with_every_record(self):
        code, out = self.gate()
        self.assertEqual(
            (code, out),
            (
                0,
                {
                    "reviewer": "codex",
                    "gate": "open",
                    "missing": [],
                    "cause": None,
                    "reverify": None,
                    "trial_version": VERSION,
                },
            ),
        )
        self.assertEqual(self.version_calls, [["codex", "--version"]])

    def test_closed_with_each_single_record_missing(self):
        def stale(name):
            return lambda: write(
                self.state / name,
                dict(
                    json.loads((self.state / name).read_text()), trial_version="old-v0"
                ),
            )

        def proto(mutate):
            def apply():
                mutate(self.proto)
                self.save_protocol()

            return apply

        def set_installed(value):
            return lambda: setattr(self, "installed", value)

        cases: list = [
            ("consent", lambda: (self.state / "consent.json").unlink()),
            ("consent", lambda: write(self.state / "consent.json", {REPO: ["agy"]})),
            ("store", lambda: (self.state / "store.json").unlink()),
            ("store", stale("store.json")),
            (
                "store",
                lambda: write(
                    self.state / "store.json",
                    {
                        "trial_version": VERSION,
                        "remote": self.origin,
                        "reachable": False,
                    },
                ),
            ),
            (
                "store",
                lambda: write(
                    self.state / "store.json",
                    {
                        "trial_version": VERSION,
                        "remote": "ssh://elsewhere",
                        "reachable": True,
                    },
                ),
            ),
            ("store", proto(lambda p: p["reservation_store"].update(remote=None))),
            ("key_commitment", lambda: (self.state / "hmac.key").unlink()),
            ("key_commitment", lambda: write(self.state / "hmac.key", b"another key")),
            (
                "key_commitment",
                proto(lambda p: p["launch_slots"].update(key_commitment=None)),
            ),
            (
                "cli_verification",
                lambda: (self.state / "verification" / "codex.json").unlink(),
            ),
            ("cli_verification", stale("verification/codex.json")),
            (
                "cli_verification",
                lambda: write(
                    self.state / "verification" / "codex.json",
                    {
                        "trial_version": VERSION,
                        "reviewer": "codex",
                        "cli_version": CLI_PIN,
                        "passed": False,
                    },
                ),
            ),
            # The verified version is not the installed one.
            (
                "cli_verification",
                lambda: write(
                    self.state / "verification" / "codex.json",
                    {
                        "trial_version": VERSION,
                        "reviewer": "codex",
                        "cli_version": "0.173.0",
                        "passed": True,
                    },
                ),
            ),
            # The installed CLI differs from the verified one.
            ("cli_verification", set_installed("codex-cli 0.175.0")),
            ("cli_verification", set_installed(None)),
            (
                "cli_verification",
                proto(lambda p: p["cli"]["codex"].update(version_policy=None)),
            ),
            (
                "permissions",
                lambda: (self.state / "permissions" / "codex.json").unlink(),
            ),
            ("permissions", stale("permissions/codex.json")),
            ("frozen", proto(lambda p: p.update(frozen=False))),
            (
                "frozen",
                proto(
                    lambda p: p["pinned_files"].update(
                        {"skills/co-review/review_prompt.md": None}
                    )
                ),
            ),
            (
                "frozen",
                lambda: write(
                    self.plugin / "scripts" / "co-review-trial.py", "edited\n"
                ),
            ),
            (
                "frozen",
                lambda: (self.plugin / "scripts" / "co-review-trial.py").unlink(),
            ),
            (
                "frozen",
                proto(lambda p: p["pinned_files"].update({"../outside": "0" * 64})),
            ),
            ("frozen", proto(lambda p: p.update(pinned_files={}))),
        ]
        for i, (missing, mutate) in enumerate(cases):
            with self.subTest(f"{i}: {missing}"):
                self.setUp()
                mutate()
                code, out = self.gate()
                self.assertEqual(code, 1)
                self.assertEqual(out["gate"], "closed")
                # The store record needs a matching key too, so a bad key
                # closes both records.
                expected = (
                    ["store", missing] if missing == "key_commitment" else [missing]
                )
                self.assertEqual(out["missing"], expected)

    def test_rendered_hash_mismatch_closes_gate(self):
        for group, key in (
            ("models", "matcher_prompt_sha256"),
            ("rubrics_and_conventions", "rubric_sha256"),
            ("rubrics_and_conventions", "pointer_sha256"),
        ):
            with (
                self.subTest(key=key),
                mock.patch.dict(self.proto[group], {key: "0" * 64}),
            ):
                self.save_protocol()
                self.assertEqual(self.gate()[1]["missing"], ["frozen"])

    def test_unknown_version_policy_never_runs_the_cli(self):
        self.proto["cli"]["codex"]["version_policy"] = "pinned"
        self.save_protocol()
        self.gate()
        self.assertEqual(self.version_calls, [])
        self.assertEqual(self.reverify_calls, [])

    def verified(self, version):
        write(
            self.state / "verification" / "codex.json",
            {
                "trial_version": VERSION,
                "reviewer": "codex",
                "cli_version": version,
                "passed": True,
            },
        )

    def test_any_verified_version_opens_the_gate(self):
        # No pin: an update the verifier has passed opens the gate as the
        # old version did.
        self.installed = "codex-cli 0.199.2"
        self.verified("0.199.2")
        code, out = self.gate()
        self.assertEqual((code, out["missing"], out["reverify"]), (0, [], None))

    def test_an_update_starts_one_reverification_per_version(self):
        self.installed = "codex-cli 0.175.0"
        code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["cli_verification"]))
        self.assertEqual(out["reverify"], "0.175.0")
        self.assertEqual(self.reverify_calls, ["codex"])
        self.assertEqual(self.reverify_hooks, [[]])
        attempt = self.attempt()
        self.assertEqual(
            (attempt["trial_version"], attempt["cli_version"]), (VERSION, "0.175.0")
        )
        # The next review does not start a second run for the same version.
        self.assertIsNone(self.gate()[1]["reverify"])
        self.assertEqual(self.reverify_calls, ["codex"])
        # A further update does.
        self.installed = "codex-cli 0.176.0"
        self.assertEqual(self.gate()[1]["reverify"], "0.176.0")
        self.assertEqual(self.reverify_calls, ["codex", "codex"])

    def assert_retried_after(self, seconds):
        """No run starts just before `seconds` have passed; one does after."""
        runs = len(self.reverify_calls)
        self.age_attempt(seconds - 60)
        self.assertIsNone(self.gate()[1]["reverify"])
        self.age_attempt(61)
        self.assertEqual(self.gate()[1]["reverify"], "0.175.0")
        self.assertEqual(len(self.reverify_calls), runs + 1)

    def test_a_failed_version_is_retried_a_day_after_it_finished(self):
        self.installed = "codex-cli 0.175.0"
        self.gate()
        # The wait counts from the end of the run, not from its start.
        self.age_attempt(trial.operations.REVERIFY_RETRY_SECONDS)
        self.end_run("failed", "0.175.0")
        self.assert_retried_after(trial.operations.REVERIFY_RETRY_SECONDS)

    def test_a_run_whose_checks_did_not_run_is_retried_after_the_short_floor(self):
        self.installed = "codex-cli 0.175.0"
        self.gate()
        for outcome in ("not_run", "setup_error"):
            with self.subTest(outcome):
                self.end_run(outcome, "0.175.0")
                self.assert_retried_after(trial.operations.REVERIFY_NOT_RUN_SECONDS)

    def test_a_crashed_run_is_retried_after_the_short_floor(self):
        # No outcome and nobody holds the running lock. Before the floor it
        # may be a run that has just been started.
        self.installed = "codex-cli 0.175.0"
        self.gate()
        self.assertNotIn("outcome", self.attempt())
        self.assert_retried_after(trial.operations.REVERIFY_NOT_RUN_SECONDS)

    def test_nothing_starts_while_a_run_is_in_flight(self):
        self.installed = "codex-cli 0.175.0"
        self.gate()
        self.age_attempt(trial.operations.REVERIFY_RETRY_SECONDS + 1)
        lock = trial.hold_running_lock("codex")
        self.addCleanup(lock.close)
        self.assertIsNone(self.gate()[1]["reverify"])
        # Not even for a newer version, or with no attempt on record.
        self.installed = "codex-cli 0.176.0"
        self.assertIsNone(self.gate()[1]["reverify"])
        (self.state / "verification" / "codex.attempt.json").unlink()
        self.assertIsNone(self.gate()[1]["reverify"])
        lock.close()
        self.assertEqual(self.gate()[1]["reverify"], "0.176.0")

    def test_a_failure_of_an_older_version_does_not_hold_back_an_update(self):
        self.installed = "codex-cli 0.175.0"
        self.gate()
        self.end_run("failed", "0.175.0")
        self.installed = "codex-cli 0.176.0"
        self.assertEqual(self.gate()[1]["reverify"], "0.176.0")

    def test_an_outcome_without_a_version_keeps_the_claims(self):
        # A setup error before the CLI version was read.
        self.installed = "codex-cli 0.175.0"
        self.gate()
        self.end_run("setup_error", None)
        self.assertEqual(self.attempt()["cli_version"], "0.175.0")
        self.assertIsNone(self.gate()[1]["reverify"])

    def test_a_pinned_protocols_attempt_has_no_families(self):
        self.installed = "codex-cli 0.175.0"
        run = {"cli_version": "0.175.0", "started_at": time.time()}
        previous = {"trial_version": VERSION, "reviewer": "codex", **run,
                    "model_family": "old", "families": {"older": run}}  # fmt: skip
        path = self.state / "verification" / "codex.attempt.json"
        write(path, previous)
        self.end_run("passed", "0.175.0")
        self.assertNotIn("families", self.attempt())
        write(path, dict(previous, outcome="passed", finished_at=time.time()))
        # A pass with no current record is retried at once.
        self.assertEqual(self.gate()[1]["reverify"], "0.175.0")
        self.assertNotIn("families", self.attempt())

    def test_a_claim_made_during_the_slow_checks_starts_one_run(self):
        self.installed = "codex-cli 0.175.0"
        other = []

        def store_holds():
            # Another review gets there first.
            other.append(
                trial.operations.maybe_reverify("codex", self.proto, "0.175.0")
            )
            return True

        mine = trial.operations.maybe_reverify(
            "codex", self.proto, "0.175.0", store_holds
        )
        self.assertEqual((other, mine), ([("0.175.0", None)], (None, None)))
        self.assertEqual(self.reverify_calls, ["codex"])

    def test_the_gate_starts_no_run_for_an_unavailable_model(self):
        self.prepare_agy()
        self.installed = "1.6.1"
        self.resolve.side_effect = trial.driver._DISPATCH.Unresolvable("gone")
        code, out = self.gate("agy")
        self.assertEqual((code, out["missing"]), (1, ["cli_verification"]))
        self.assertIsNone(out["reverify"])
        self.assertEqual(self.reverify_calls, [])

    def test_a_spawn_that_fails_leaves_no_claim(self):
        self.installed = "codex-cli 0.175.0"

        def refuse(reviewer, log, hooks):
            raise OSError("no such file")

        with mock.patch.object(trial, "spawn_reverify", refuse):
            self.assertIsNone(self.gate()[1]["reverify"])
        path = self.state / "verification" / "codex.attempt.json"
        self.assertFalse(path.exists())
        # So the next review tries again rather than waiting a day.
        self.assertEqual(self.gate()[1]["reverify"], "0.175.0")
        self.assertEqual(self.reverify_calls, ["codex"])

    def test_no_reverification_while_another_record_is_missing(self):
        self.installed = "codex-cli 0.175.0"
        (self.state / "permissions" / "codex.json").unlink()
        out = self.gate()[1]
        self.assertEqual(out["missing"], ["cli_verification", "permissions"])
        self.assertIsNone(out["reverify"])
        self.assertEqual(self.reverify_calls, [])

    def test_a_failed_record_is_rerun_and_an_unreadable_version_is_not(self):
        # Closed for a reason re-running the verifier would not change.
        self.verified("0.174.0")
        record = self.state / "verification" / "codex.json"
        data = json.loads(record.read_text())
        data["passed"] = False
        write(record, data)
        out = self.gate()[1]
        self.assertEqual(out["missing"], ["cli_verification"])
        self.assertEqual(out["reverify"], "0.174.0")
        data["passed"] = True
        write(record, data)
        (self.state / "verification" / "codex.attempt.json").unlink()
        self.installed = None
        self.assertIsNone(self.gate()[1]["reverify"])

    def test_agy_uses_its_own_records(self):
        code, out = self.gate("agy")
        self.assertEqual(code, 1)
        self.assertEqual(out["missing"], ["cli_verification", "permissions"])

    def prepare_agy(self):
        self.proto["cli"]["agy"]["version"] = CLI_PIN
        self.save_protocol()
        for directory in ("verification", "permissions"):
            record = json.loads((self.state / directory / "codex.json").read_text())
            record["reviewer"] = "agy"
            if directory == "verification":
                record["extra_exclusions"] = ["AGENTS.md", "GEMINI.md"]
            write(self.state / directory / "agy.json", record)

    def test_agy_requires_matching_exclusions(self):
        self.prepare_agy()
        for exclusions in (None, [], ["GEMINI.md"]):
            with self.subTest(exclusions=exclusions):
                self.proto["snapshot_policy"]["agy_extra_exclusions"] = exclusions
                self.save_protocol()
                self.assertEqual(self.gate("agy")[1]["missing"], ["cli_verification"])

    def test_a_pinned_model_needs_every_listed_exclusion(self):
        self.prepare_agy()
        self.assertEqual(self.gate("agy")[1]["missing"], [])
        path = self.state / "verification" / "agy.json"
        record = json.loads(path.read_text())
        for found in ([], ["GEMINI.md"]):
            with self.subTest(found):
                write(path, dict(record, extra_exclusions=found))
                self.assertEqual(self.gate("agy")[1]["missing"], ["cli_verification"])

    def test_shared_trial_pins_apply_to_both_reviewers(self):
        self.prepare_agy()

        # The trial module is already imported. These mutations exercise the
        # gate's synthetic plugin root after import.
        for rel in SHARED_TRIAL_PINS:
            pin = self.plugin / rel
            original = pin.read_bytes()
            try:
                for state in ("matching", "changed", "missing"):
                    if state == "changed":
                        write(pin, "changed bytes\n")
                    elif state == "missing":
                        pin.unlink()
                    for reviewer in ("codex", "agy"):
                        with self.subTest(file=rel, state=state, reviewer=reviewer):
                            code, out = self.gate(reviewer)
                            expected = (
                                (0, "open", [])
                                if state == "matching"
                                else (1, "closed", ["frozen"])
                            )
                            self.assertEqual(
                                (code, out["gate"], out["missing"]), expected
                            )
            finally:
                write(pin, original)

    def test_the_gate_leaves_the_model_to_candidates(self):
        self.prepare_agy()
        self.resolve.side_effect = trial.driver._DISPATCH.Unresolvable("gone")
        self.assertEqual(self.gate("agy")[1]["missing"], [])
        self.resolve.assert_not_called()

    def test_unknown_reviewer_is_an_error(self):
        code, out = self.gate("copilot")
        self.assertEqual(code, 2)
        self.assertIn("error", out)

    def test_gate_takes_no_protocol_option(self):
        code, out = self.run_main(
            "gate", "codex", "--protocol", str(self.protocol_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("error", out)
        self.assertIn("--protocol", out["error"])


class GateCauseTests(TrialCase):
    """`gate`'s `cause`: the first of the precedence that applies."""

    NEW = "1.6.1"

    def setUp(self):
        super().setUp()
        for directory in ("verification", "permissions"):
            record = json.loads((self.state / directory / "codex.json").read_text())
            record.update(reviewer="agy", extra_exclusions=["AGENTS.md", "GEMINI.md"])
            write(self.state / directory / "agy.json", record)

    def cause(self, reviewer="codex"):
        code, out = self.gate(reviewer)
        self.assertEqual((code, out["gate"]), (1, "closed"), out)
        return out["cause"]

    def test_another_missing_record_comes_before_the_verification(self):
        def drop(*names):
            for name in names:
                (self.state / name).unlink()

        def bad_key():
            write(self.state / "hmac.key", b"wrong")

        def no_consent_and_bad_key():
            write(self.state / "consent.json", {REPO: []})
            bad_key()

        def edit_a_pinned_file():
            write(self.plugin / SHARED_TRIAL_PINS[0], "edited")

        cases = (
            (no_consent_and_bad_key, "consent_missing"),
            (bad_key, "key_mismatch"),
            (lambda: drop("hmac.key", "permissions/codex.json"), "key_mismatch"),
            (lambda: drop("store.json", "permissions/codex.json"), "store"),
            (
                lambda: drop("permissions/codex.json", "verification/codex.json"),
                "permissions",
            ),
            (edit_a_pinned_file, "frozen"),
        )
        for i, (mutate, want) in enumerate(cases):
            with self.subTest(i, want=want):
                self.setUp()
                mutate()
                self.assertEqual(self.cause(), want)
                self.assertEqual(self.reverify_calls, [])

    def test_the_last_runs_end_is_the_cause_while_no_run_is_due(self):
        cases = (
            ("codex", "failed", None, "isolation_failed"),
            ("codex", "setup_error", "model_unavailable: no effort", "model_unavailable"),
            ("codex", "not_run", "codex did not run: model_unavailable: gpt-9 is not in"
             " codex's catalog", "model_unavailable"),
            ("agy", "not_run", "agy did not run: setup: agy model unavailable: X",
             "model_unavailable"),
            ("codex", "setup_error", "codex's system layer (/etc/codex) forces hooks on:"
             " not allow-listed: rec", "cli_verification"),
            ("codex", "not_run", "codex did not run: no operator codex auth.json to copy",
             "cli_verification"),
            ("agy", "not_run", "agy quota exhausted: RESOURCE_EXHAUSTED",
             "verification_pending"),
            # Attempts from before errors were kept.
            ("codex", "setup_error", None, "cli_verification"),
            ("codex", "not_run", None, "verification_pending"),
            # A crash, or a run started a moment ago.
            ("codex", None, None, "verification_pending"),
        )  # fmt: skip
        for reviewer, outcome, error, want in cases:
            with self.subTest(reviewer, outcome=outcome, error=error):
                self.setUp()
                self.installed = self.NEW
                out = self.gate(reviewer)[1]
                # The `gate` that starts the run already reads as pending.
                self.assertEqual(
                    (out["reverify"], out["cause"]), (self.NEW, "verification_pending")
                )
                if outcome is not None:
                    self.end_run(outcome, self.NEW, reviewer, error)
                self.assertEqual(self.cause(reviewer), want)
                self.assertEqual(self.reverify_calls, [reviewer])

    def test_a_resolver_that_raises_when_a_run_is_due(self):
        dispatch = trial.driver._DISPATCH
        self.installed = self.NEW
        for error, want in (
            (dispatch.Unresolvable("gone"), "model_unavailable"),
            (dispatch.Refused("no"), "cli_verification"),
        ):
            with self.subTest(want):
                self.resolve.side_effect = error
                self.assertEqual(self.cause("agy"), want)
        self.assertEqual(self.reverify_calls, [])

    def test_an_unreadable_version_is_cli_verification(self):
        self.installed = None
        self.assertEqual(self.cause(), "cli_verification")

    def test_a_run_in_flight_is_pending_and_no_record_is_read(self):
        self.installed = self.NEW
        write(self.state / "verification" / "codex.attempt.json", "{")
        lock = trial.hold_running_lock("codex")
        self.addCleanup(lock.close)
        self.assertEqual(self.cause(), "verification_pending")

    def test_a_lock_that_cannot_be_read_is_not_pending(self):
        # No run ever starts on such a host, so waiting would not help.
        self.installed = self.NEW
        with mock.patch.object(trial, "verifying", side_effect=OSError("no locks")):
            self.assertEqual(self.cause(), "cli_verification")

    def test_a_run_that_could_not_be_spawned_is_pending(self):
        self.installed = self.NEW
        with mock.patch.object(trial, "spawn_reverify", side_effect=OSError("no")):
            self.assertEqual(self.cause(), "verification_pending")

    def test_a_passing_record_with_other_exclusions_is_isolation_failed(self):
        self.proto["snapshot_policy"]["agy_extra_exclusions"] = ["GEMINI.md"]
        self.save_protocol()
        self.assertEqual(self.cause("agy"), "isolation_failed")
        self.assertEqual(self.reverify_calls, [])

    def test_the_resolver_is_asked_only_when_a_run_is_due(self):
        self.gate()
        self.assertEqual(self.resolve.call_count, 0)
        self.installed = self.NEW
        self.assertEqual(self.gate()[1]["reverify"], self.NEW)
        self.assertEqual(self.resolve.call_count, 1)
        self.end_run("failed", self.NEW)
        self.gate()
        self.assertEqual(self.resolve.call_count, 1)


class ShippedProtocolTests(TrialCase):
    def test_fixed_values(self):
        p = trial.load_protocol(SHIPPED)
        self.assertEqual(p["trial_version"], "repo-access-v3")
        self.assertIs(p["frozen"], True)
        self.assertEqual(p["reviewers"], ["codex", "agy"])
        self.assertEqual(p["allocation"]["target_pairs"], {"codex": 285, "agy": 100})
        self.assertEqual(p["deadlines"]["shared_deadline_seconds"], 900)
        self.assertEqual(p["deadlines"]["grading_deadline_seconds"], 1200)
        self.assertEqual(p["snapshot_policy"]["capture_recovery_window_days"], 14)
        self.assertEqual(p["snapshot_policy"]["export_lease_seconds"], 1800)
        look = p["stopping"]["safety_look"]
        self.assertEqual(
            (
                look["first_enrolled_pairs"],
                look["pause_if_treatment_exceeds_control_by_pp"],
            ),
            (50, 10),
        )
        self.assertEqual(
            p["thresholds"],
            {
                "primary_wrong_share_diff_upper_bound_below": 0,
                "high_per_assignment_diff_lower_bound_above": -0.1,
                "observed_operational_failure_increase_max_pp": 5,
            },
        )
        a = p["analysis"]
        self.assertEqual(
            (a["bootstrap_resamples"], a["bootstrap_seed"], a["interval"]),
            (10000, 20261206, "percentile"),
        )
        self.assertEqual(
            a["operational_failure_interval"], "newcombe-paired-score-method-10"
        )
        # co-review resolves the reviewers' models, and any Claude reconciles.
        self.assertNotIn("reviewers", p["models"])
        self.assertEqual(p["models"]["grader"], "claude-opus-5-5")
        self.assertNotIn("reconciler_model", p["eligibility"])
        self.assertEqual(p["eligibility"]["reconciler_vendor"], "^claude-")
        self.assertEqual(
            p["launch_slots"]["message"],
            ["trial_version", "host", "run_id", "reviewer"],
        )

    def test_grade_labels_match_the_recorder(self):
        spec = importlib.util.spec_from_file_location(
            "co_review_record", ROOT / "scripts" / "co-review-record.py"
        )
        assert spec is not None and spec.loader is not None
        record = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(record)
        labels = trial.load_protocol(SHIPPED)["grade_mapping"]["labels"]
        self.assertEqual(set(labels), record.VERDICTS)

    def test_the_ended_trials_pins_no_longer_hold(self):
        # The trial ended (dev_docs/decisions/2026-12-25-end-repo-access-trial-
        # and-give-codex-access.md) and everyday co-review has since changed
        # files it pinned. Nothing is re-pinned, so its gate stays closed.
        p = trial.load_protocol(SHIPPED)
        self.assertFalse(trial.pins_hold(p["pinned_files"], ROOT))
        for rel in SHARED_TRIAL_PINS:
            self.assertIn(rel, p["pinned_files"])
        self.assertTrue(trial.input_hashes_hold(p, ROOT))
        self.assertNotIn(": null", json.dumps(p))
        self.assertEqual(p["models"]["matcher"], "claude-opus-5-5")
        self.assertEqual(p["reservation_store"]["branch"], trial.store.BRANCH)
        self.assertRegex(p["launch_slots"]["key_commitment"], trial.SHA256_RE)

    def test_shipped_gate_is_closed_with_no_state(self):
        shutil.rmtree(self.state)
        for reviewer in ("codex", "agy"):
            with mock.patch.object(trial, "PLUGIN_ROOT", ROOT):
                code, out = self.run_main("gate", reviewer)
            self.assertEqual(code, 1)
            self.assertEqual(out["missing"], list(trial.GATE_RECORDS))
            self.assertEqual((out["cause"], out["reverify"]), ("consent_missing", None))


class ErrorTests(TrialCase):
    def test_malformed_consent_is_an_error(self):
        for body in ("{not json", json.dumps({REPO: "codex"}), json.dumps(["codex"])):
            with self.subTest(body):
                write(self.state / "consent.json", body)
                self.assertEqual(self.eligible()[0], 2)
                self.assertEqual(self.gate()[0], 2)

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0, "root reads mode-000 files"
    )
    def test_unreadable_key_is_an_error(self):
        key = self.state / "hmac.key"
        key.chmod(0)
        self.addCleanup(key.chmod, 0o600)
        self.assertEqual(self.gate()[0], 2)

    def test_malformed_protocol_is_an_error(self):
        write(self.protocol_path, "{")
        self.assertEqual(self.gate()[0], 2)
        write(self.protocol_path, {"reviewers": ["codex"]})
        self.assertEqual(self.gate()[0], 2)
        self.protocol_path.unlink()
        self.assertEqual(self.eligible()[0], 2)

    def test_bad_arguments_are_errors(self):
        for argv in (
            [],
            ["reserve", "codex"],
            ["gate"],
            ["gate", "codex", "--bogus"],
            ["eligible", "codex", "--repo", REPO],
            [
                "eligible",
                "codex",
                "--repo",
                REPO,
                "--mode",
                "batch",
                "--reconciler-model",
                "m",
            ],
            [
                "eligible",
                "codex",
                "--repo",
                "noslash",
                "--mode",
                "interactive",
                "--reconciler-model",
                "m",
            ],
            [
                "eligible",
                "codex",
                "--repo",
                REPO + "\n",
                "--mode",
                "interactive",
                "--reconciler-model",
                "m",
            ],
        ):
            with self.subTest(argv):
                code, out = self.run_main(*argv)
                self.assertEqual(code, 2)
                self.assertIn("error", out)


class NoLedgerReadTests(TrialCase):
    def test_never_opens_the_ordinary_ledger_dir(self):
        ledger = self.home / ".claude" / "co-review"
        write(ledger / "findings.jsonl", "{}\n")
        seen = []

        def recorder(real):
            def wrapper(target, *args, **kwargs):
                seen.append(
                    Path(os.fsdecode(target))
                    if isinstance(target, (str, bytes, os.PathLike))
                    else None
                )
                return real(target, *args, **kwargs)

            return wrapper

        real_open = builtins.open
        patches = [
            mock.patch("builtins.open", recorder(real_open)),
            mock.patch("io.open", recorder(io.open)),
            mock.patch.object(Path, "read_text", recorder(Path.read_text)),
            mock.patch.object(Path, "read_bytes", recorder(Path.read_bytes)),
            mock.patch.object(Path, "open", recorder(Path.open)),
        ]
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            self.assertEqual(self.eligible()[0], 0)
            self.assertEqual(self.gate()[0], 0)
        paths = [seen_path for seen_path in seen if seen_path is not None]
        # The wrappers must actually observe the script's reads, or the
        # assertion below proves nothing.
        self.assertIn(self.state / "consent.json", paths)
        self.assertIn(self.state / "hmac.key", paths)
        ledger_root = ledger.resolve()
        for opened in paths:
            self.assertNotIn(
                ledger_root,
                [opened.resolve(), *opened.resolve().parents],
                f"opened {opened}",
            )


class KeyTests(TrialCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_keygen_writes_a_private_key_and_refuses_to_overwrite(self):
        key = self.state / "hmac.key"
        key.unlink()
        code, out = self.run_main("keygen")
        self.assertEqual(code, 0)
        body = key.read_bytes()
        self.assertEqual(len(body), 32)
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            out, {"commitment": hashlib.sha256(body).hexdigest(), "path": str(key)}
        )
        code, out = self.run_main("keygen")
        self.assertEqual(code, 2)
        self.assertIn("error", out)
        self.assertEqual(key.read_bytes(), body)

    def test_keygen_failed_write_leaves_no_key_behind(self):
        key = self.state / "hmac.key"
        key.unlink()
        for fake in (
            mock.Mock(side_effect=OSError(28, "No space left on device")),
            mock.Mock(return_value=5),  # a short write
        ):
            with mock.patch.object(trial.os, "write", fake):
                code, out = self.run_main("keygen")
            self.assertEqual(code, 2)
            self.assertIn("cannot write", out["error"])
            self.assertFalse(key.exists())
        # Nothing stranded, so a retry succeeds.
        self.assertEqual(self.run_main("keygen")[0], 0)
        self.assertEqual(len(key.read_bytes()), 32)

    def test_keygen_with_an_uncreatable_state_dir_is_an_error(self):
        blocker = self.tmp / "not-a-dir"
        blocker.write_text("")
        key = blocker / "state" / "hmac.key"
        with mock.patch.object(trial, "key_path", return_value=key):
            code, out = self.run_main("keygen")
        self.assertEqual(code, 2)
        self.assertIn("cannot create", out["error"])

    def test_check_key(self):
        code, out = self.run_main("check-key")
        self.assertEqual((code, out["key"]), (0, "match"))
        write(self.state / "hmac.key", b"another key")
        self.assertEqual(self.run_main("check-key")[1]["key"], "mismatch")
        (self.state / "hmac.key").unlink()
        code, out = self.run_main("check-key")
        self.assertEqual((code, out["key"]), (1, "absent"))
        self.proto["launch_slots"]["key_commitment"] = None
        self.save_protocol()
        code, out = self.run_main("check-key")
        self.assertEqual((code, out["key"]), (1, "no-commitment"))

    def test_gate_uses_the_shared_key_check(self):
        with mock.patch.object(trial, "key_status", wraps=trial.key_status) as spy:
            self.assertEqual(self.gate()[0], 0)
        self.assertEqual(spy.call_count, 1)
        with mock.patch.object(trial, "key_status", return_value="mismatch"):
            code, out = self.gate()
        self.assertEqual((code, out["missing"]), (1, ["store", "key_commitment"]))


class ReserveCliTests(TrialCase):
    def setUp(self):
        super().setUp()
        self.remote = str(self.tmp / "store.git")
        env = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "CO_REVIEW_HOST": "host-a",
        }
        for patch in (
            mock.patch.dict(os.environ, env),
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)
        subprocess.run(
            ["git", "init", "-q", "--bare", self.remote],
            check=True,
            capture_output=True,
        )
        self.set_proto(remote=self.remote)

    def set_proto(self, remote=None, target=None):
        if remote is not None:
            self.proto["reservation_store"]["remote"] = remote
        if target is not None:
            self.proto["allocation"]["target_pairs"]["codex"] = target
        self.save_protocol()

    def reserve(self, run_id="run-1", digest="ab" * 32, reviewer="codex", model=None):
        return self.run_main(
            "reserve", "--reviewer", reviewer, "--run-id", run_id,
            "--capture-digest", digest, *model_args(model or CODEX_MODEL),
        )  # fmt: skip

    def store_events(self, reviewer="codex"):
        """The reserve and child events in the fake store, [] before any."""
        proc = subprocess.run(
            ["git", f"--git-dir={self.remote}", "show",
             f"main:pairs/{VERSION}/{reviewer}.jsonl"],
            capture_output=True,
            text=True,
        )  # fmt: skip
        return trial.store.parse_events(proc.stdout) if proc.returncode == 0 else []

    def test_a_model_the_protocol_does_not_pin_takes_no_slot(self):
        for reviewer, model in (("codex", dict(CODEX_MODEL, model_id="gpt-6-astra")),
                                ("agy", AGY_BY_ID)):  # fmt: skip
            with self.subTest(reviewer):
                code, out = self.reserve(reviewer=reviewer, model=model)
                self.assertEqual(code, 2)
                self.assertIn(f"co-review resolves {model['model_id']}", out["error"])
                self.assertEqual(self.store_events(reviewer), [])
                self.assertFalse((self.state / "store-clone" / "FETCH_HEAD").exists())

    def test_a_pinned_protocol_reserves_whatever_version_is_installed(self):
        # `gate` and `launch` check it; only a keyed protocol does here too.
        self.installed = "codex-cli 0.175.0"
        code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (0, "reserved"))
        self.assertEqual(self.reverify_calls, [])

    def test_an_empty_model_field_is_an_error(self):
        code, out = self.reserve(model=dict(CODEX_MODEL, effort=""))
        self.assertEqual(code, 2)
        self.assertIn("effort", out["error"])
        self.assertEqual(self.store_events(), [])

    def test_a_retry_with_another_model_is_an_error(self):
        code, first = self.reserve()
        self.assertEqual((code, first["pair"]["model"]), (0, CODEX_MODEL))
        code, out = self.reserve(model=dict(CODEX_MODEL, effort="low"))
        self.assertEqual(code, 2)
        self.assertIn("reserved for model", out["error"])
        self.assertEqual(len(self.store_events()), 1)

    def test_start_reserves_what_the_resolver_returned(self):
        # The driver's own step against the real `reserve` and a fake store.
        def run(argv, timeout):
            if argv[2] != "reserve":
                return trial.driver.Proc(2, '{"error": "no launch here"}\n', "")
            code, out = self.run_main(*argv[2:])
            return trial.driver.Proc(code, json.dumps(out) + "\n", "")

        rubric = self.plugin / "skills" / "co-review" / "review_prompt.md"
        diff = self.tmp / "reviewer.diff"
        diff.write_text("diff\n")
        env = dataclasses.replace(
            trial.driver_env(), run=run, review_prompt=rubric, abandon=None
        )
        codex = dict(CODEX_MODEL, effort="xhigh")
        self.resolve.side_effect = {"codex": codex, "agy": AGY_BY_ID}.get
        entries = {}
        for reviewer in ("codex", "agy"):
            e = {"reviewer": reviewer, "status": "fallback", "reserved": False}
            trial.driver._start_one(
                env, "run-1", self.tmp, e, "C1", "ab" * 32, [], diff
            )
            entries[reviewer] = e
        self.assertTrue(entries["codex"]["reserved"])
        [event] = self.store_events()
        self.assertEqual(event["model"], codex)
        self.assertEqual(
            entries["agy"],
            {
                "reviewer": "agy",
                "status": "fallback",
                "stage": "resolve",
                "reason": "model_unavailable: repo-access-v2 pins Gemini 4 Hydrogen"
                " (High), co-review resolves gemini-4-hydrogen-high",
                "reserved": False,
            },
        )
        self.assertEqual(self.store_events("agy"), [])

    def test_a_filesystem_failure_is_an_error_not_refused(self):
        # Exit 1 means `refused`, so an OSError must not escape as a traceback.
        with mock.patch.object(
            trial.store.GitStore, "locked", side_effect=PermissionError(13, "denied")
        ):
            code, out = self.reserve()
        self.assertEqual(code, 2)
        self.assertIn("reservation store", out["error"])

    def test_reserved_then_existing_then_refused(self):
        code, out = self.reserve()
        self.assertEqual((code, out["outcome"], out["position"]), (0, "reserved", 1))
        self.assertEqual(out["target"], 285)
        self.assertEqual(
            out["pair"]["pair_key"],
            {
                "trial_version": VERSION,
                "host": "host-a",
                "run_id": "run-1",
                "reviewer": "codex",
            },
        )
        self.assertIn(out["slot_order"], (["repo", "diff"], ["diff", "repo"]))
        self.assertEqual(set(out["deadlines"]), {"diff", "repo"})
        code, again = self.reserve()
        self.assertEqual((code, again["outcome"]), (0, "existing"))
        self.assertEqual(again["pair"], out["pair"])
        self.set_proto(target=1)
        code, out = self.reserve("run-2")
        self.assertEqual((code, out["outcome"], out["pair"]), (1, "refused", None))

    def test_unreachable_and_contended_exit_codes(self):
        self.set_proto(remote=str(self.tmp / "missing.git"))
        code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (3, "unreachable"))
        with mock.patch.object(
            trial.store.GitStore, "reserve", return_value={"outcome": "contended"}
        ):
            code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (4, "contended"))

    def test_push_url_mismatch_is_an_error(self):
        self.assertEqual(self.reserve()[0], 0)
        other = str(self.tmp / "other.git")
        subprocess.run(["git", "init", "-q", "--bare", other], check=True)
        clone = self.state / "store-clone"
        subprocess.run(
            ["git", f"--git-dir={clone}", "config", "remote.origin.pushurl", other],
            check=True,
        )
        code, out = self.reserve("run-2")
        self.assertEqual(code, 2)
        self.assertIn("pushurl", out["error"])

    def test_the_key_checked_is_the_key_used(self):
        # A key swapped on disk after the commitment check must not reach
        # the HMAC: every read after the first sees the other key.
        key_file = self.state / "hmac.key"
        real = Path.read_bytes
        reads = []

        def read_bytes(path):
            if path == key_file:
                reads.append(path)
                return KEY if len(reads) == 1 else b"swapped key"
            return real(path)

        spy = mock.patch.object(
            trial.store.GitStore,
            "reserve",
            autospec=True,
            return_value={"outcome": "contended"},
        )
        with mock.patch.object(Path, "read_bytes", read_bytes), spy as reserve:
            code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (4, "contended"))
        self.assertEqual(reserve.call_args.args[-2], KEY)
        self.assertEqual(len(reads), 1)

    def test_a_malformed_reserve_event_in_the_store_is_an_error(self):
        self.assertEqual(self.reserve()[0], 0)
        # Another host's clone appends the same pair with no children.
        other = trial.store.GitStore(self.tmp / "other-host", self.remote)
        other.ensure_clone()
        tip = other.fetch()
        path = f"pairs/{VERSION}/codex.jsonl"
        text = other.read(tip, path)
        bad = json.loads(text.splitlines()[0])
        del bad["children"]
        sha = other.commit(tip, path, text + trial.store.dumps(bad) + "\n", "x")
        self.assertIs(other.push(sha), True)
        code, out = self.reserve()
        self.assertEqual(code, 2)
        self.assertIn("malformed", out["error"])

    def test_preconditions_are_errors(self):
        def proto(mutate):
            def apply():
                mutate(self.proto)
                self.save_protocol()

            return apply

        cases = [
            ("no key", lambda: (self.state / "hmac.key").unlink(), {}),
            ("wrong key", lambda: write(self.state / "hmac.key", b"x"), {}),
            (
                "no commitment",
                proto(lambda p: p["launch_slots"].update(key_commitment=None)),
                {},
            ),
            (
                "no remote",
                proto(lambda p: p["reservation_store"].update(remote=None)),
                {},
            ),
            (
                "ledger remote",
                lambda: os.environ.update(CO_REVIEW_LEDGER_REMOTE=self.remote),
                {},
            ),
            (
                "ledger remote spelled another way",
                lambda: os.environ.update(CO_REVIEW_LEDGER_REMOTE=self.remote + "/"),
                {},
            ),
            ("unenrolled", None, {"reviewer": "copilot"}),
            ("bad digest", None, {"digest": "abc"}),
            ("bad run id", None, {"run_id": "../x"}),
        ]
        for name, mutate, over in cases:
            with self.subTest(name):
                self.setUp()
                if mutate:
                    mutate()
                code, out = self.reserve(**over)
                self.assertEqual(code, 2)
                self.assertIn("error", out)
                os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)


class StoreGateTests(TrialCase):
    def missing(self):
        return self.gate()[1]["missing"]

    def clone_config(self, *args):
        subprocess.run(
            ["git", f"--git-dir={self.state / 'store-clone'}", "config", *args],
            check=True,
        )

    def test_present_when_clone_and_key_hold(self):
        self.assertEqual(self.missing(), [])

    def test_closed_when_the_clone_origin_differs(self):
        self.clone_config("remote.origin.url", "ssh://other.example/x")
        self.assertEqual(self.missing(), ["store"])

    def test_closed_when_a_pushurl_differs(self):
        self.clone_config("remote.origin.pushurl", "ssh://other.example/x")
        self.assertEqual(self.missing(), ["store"])
        self.clone_config("remote.origin.pushurl", self.origin)
        self.assertEqual(self.missing(), [])

    def test_closed_when_the_clone_is_absent(self):
        shutil.rmtree(self.state / "store-clone")
        self.assertEqual(self.missing(), ["store"])

    def test_closed_when_the_key_does_not_match(self):
        write(self.state / "hmac.key", b"another key")
        self.assertEqual(self.missing(), ["store", "key_commitment"])


class StoreCheckTests(TrialCase):
    def setUp(self):
        super().setUp()
        self.remote = str(self.tmp / "store.git")
        # An empty protocol dir: the shipped siblings would add their own
        # lines, and this class checks the default's line alone.
        siblings = self.tmp / "no-siblings"
        siblings.mkdir()
        for patch in (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
            mock.patch.object(trial, "PROTOCOL_DIR", siblings),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)
        subprocess.run(
            ["git", "init", "-q", "--bare", self.remote],
            check=True,
            capture_output=True,
        )
        # Start from a host that has never run store-check.
        shutil.rmtree(self.state / "store-clone")
        (self.state / "store.json").unlink()
        self.proto["reservation_store"]["remote"] = self.remote
        self.save_protocol()

    def check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = trial.main(["store-check"])
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertNotIn(self.remote, lines[0])
        return code, lines[0]

    def test_pass_writes_the_record_and_opens_the_store_gate(self):
        code, line = self.check()
        self.assertEqual(code, 0, line)
        self.assertEqual(
            line,
            "PASS  co-review trial store — remote reachable, key matches, outbox 0 queued",
        )
        record = json.loads((self.state / "store.json").read_text())
        self.assertEqual(
            (record["trial_version"], record["remote"], record["reachable"]),
            (VERSION, self.remote, True),
        )
        self.assertRegex(record["checked_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(self.gate()[1]["missing"], [])

    def test_gate_rechecks_remote_after_successful_store_check(self):
        self.assertEqual(self.check()[0], 0)
        Path(self.remote).rename(self.tmp / "offline.git")
        self.assertEqual(self.gate()[1]["missing"], ["store"])

    def test_unreachable_remote_warns_and_records_it(self):
        self.proto["reservation_store"]["remote"] = str(self.tmp / "missing.git")
        self.save_protocol()
        code, line = self.check()
        self.assertEqual(code, 1)
        self.assertTrue(line.startswith("WARN  co-review trial store — "), line)
        self.assertIn("remote unreachable", line)
        record = json.loads((self.state / "store.json").read_text())
        self.assertIs(record["reachable"], False)
        self.assertIn("store", self.gate()[1]["missing"])

    def test_remote_unset_is_a_pass_that_writes_nothing(self):
        self.proto["reservation_store"]["remote"] = None
        self.save_protocol()
        code, line = self.check()
        self.assertEqual(
            (code, line),
            (0, "PASS  co-review trial store — off (reservation_store.remote unset)"),
        )
        self.assertFalse((self.state / "store.json").exists())

    def test_key_mismatch_warns(self):
        write(self.state / "hmac.key", b"another key")
        code, line = self.check()
        self.assertEqual(code, 1)
        self.assertIn("launch-slot key: mismatch", line)
        self.assertNotIn("keygen", line)
        self.assertIn("outbox 0 queued", line)

    def test_ledger_remote_must_be_distinct(self):
        with mock.patch.dict(os.environ, {"CO_REVIEW_LEDGER_REMOTE": self.remote}):
            code, line = self.check()
        self.assertEqual(code, 1)
        self.assertIn("distinct", line)
        self.assertIs(
            json.loads((self.state / "store.json").read_text())["reachable"], False
        )

    def test_ledger_remote_spelled_another_way_is_not_distinct(self):
        ledger = "file://" + self.remote.removesuffix(".git") + "/"
        with mock.patch.dict(os.environ, {"CO_REVIEW_LEDGER_REMOTE": ledger}):
            code, line = self.check()
        self.assertEqual(code, 1)
        self.assertIn("distinct", line)

    def test_remote_unset_with_queued_updates_warns(self):
        trial.queue_child_update(PK, "diff", "launched")
        (self.state / "outbox" / "rejected").mkdir()
        (self.state / "outbox" / "rejected" / "x.json").write_text("{}")
        self.proto["reservation_store"]["remote"] = None
        self.save_protocol()
        code, line = self.check()
        self.assertEqual(code, 1)
        self.assertEqual(
            line,
            "WARN  co-review trial store — off (reservation_store.remote unset),"
            " but the outbox holds 1 queued, 1 rejected",
        )

    def test_a_differing_pushurl_warns_as_the_gate_closes(self):
        self.assertEqual(self.check()[0], 0)
        clone = self.state / "store-clone"
        subprocess.run(
            ["git", f"--git-dir={clone}", "config", "remote.origin.pushurl", "x"],
            check=True,
        )
        code, line = self.check()
        self.assertEqual(code, 1)
        self.assertIn("pushurl differs", line)
        self.assertIn("store", self.gate()[1]["missing"])

    def test_a_queued_update_on_a_reachable_remote_warns(self):
        trial.queue_child_update(PK, "diff", "launched")
        code, line = self.check()
        self.assertEqual(code, 1)
        self.assertIn("outbox 1 queued", line)
        self.assertIn("co-review-trial.py flush", line)


PK = {
    "trial_version": VERSION,
    "host": "host-a",
    "run_id": "run-1",
    "reviewer": "codex",
}


class LocalRemoteCase(TrialCase):
    """A bare local store remote, CO_REVIEW_HOST pinned, protocol patched."""

    def setUp(self):
        super().setUp()
        self.remote = str(self.tmp / "store.git")
        for patch in (
            mock.patch.dict(os.environ, {"CO_REVIEW_HOST": "host-a"}),
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)
        subprocess.run(
            ["git", "init", "-q", "--bare", self.remote],
            check=True,
            capture_output=True,
        )
        self.proto["reservation_store"]["remote"] = self.remote
        self.save_protocol()

    def reserve(self, run_id="run-1"):
        return self.run_main(
            "reserve", "--reviewer", "codex", "--run-id", run_id,
            "--capture-digest", "ab" * 32, *model_args(CODEX_MODEL),
        )  # fmt: skip


class OutboxTests(LocalRemoteCase):
    def setUp(self):
        super().setUp()
        self.moved = str(self.tmp / "moved.git")
        self.box = self.state / "outbox"

    def flush(self):
        return self.run_main("flush")

    def remote_git(self, *args):
        return subprocess.run(
            ["git", f"--git-dir={self.remote}", *args], capture_output=True, text=True
        ).stdout

    def remote_events(self):
        text = self.remote_git("show", f"main:pairs/{VERSION}/codex.jsonl")
        return [json.loads(line) for line in text.splitlines()]

    def remote_commits(self):
        return int(self.remote_git("rev-list", "--count", "main"))

    def queued(self):
        return sorted(p.name for p in self.box.glob("*.json"))

    def test_updates_queued_while_unreachable_flush_in_order_exactly_once(self):
        self.assertEqual(self.reserve()[0], 0)
        os.rename(self.remote, self.moved)
        trial.queue_child_update(PK, "diff", "launched")
        trial.queue_child_update(PK, "diff", "ran", {"findings": 3})
        trial.queue_child_update(PK, "repo", "launched")
        names = self.queued()
        self.assertEqual(len(names), 3)
        self.assertEqual(trial.operations.outbox_depth(), 3)

        code, out = self.flush()
        self.assertEqual(
            (code, out["outcome"], out["remaining"]), (3, "unreachable", 3)
        )
        self.assertEqual(self.queued(), names)

        os.rename(self.moved, self.remote)
        code, out = self.flush()
        self.assertEqual((code, out["outcome"], out["flushed"]), (0, "flushed", 3))
        self.assertEqual(self.queued(), [])
        children = [e for e in self.remote_events() if e["type"] == "child"]
        self.assertEqual(
            [(e["child"], e["disposition"]) for e in children],
            [("diff", "launched"), ("diff", "ran"), ("repo", "launched")],
        )
        self.assertEqual(children[1]["data"], {"findings": 3})

        commits = self.remote_commits()
        code, out = self.flush()
        self.assertEqual((code, out["outcome"], out["flushed"]), (0, "flushed", 0))
        self.assertEqual(self.remote_commits(), commits)

    def test_a_rejected_update_is_set_aside_and_does_not_block(self):
        self.assertEqual(self.reserve()[0], 0)
        trial.queue_child_update(PK, "diff", "ran")
        trial.queue_child_update(PK, "diff", "launched")  # backward: rejected
        trial.queue_child_update(dict(PK, run_id="never-reserved"), "diff", "ran")
        trial.queue_child_update(PK, "repo", "launched")
        (self.box / "00000000000000000000-1-0000.json").write_text("{not json")
        code, out = self.flush()
        self.assertEqual(
            (code, out["outcome"], out["flushed"], out["rejected"]),
            (0, "flushed", 2, 3),
        )
        self.assertEqual(self.queued(), [])
        self.assertEqual(len(list((self.box / "rejected").glob("*.json"))), 3)
        self.assertEqual(trial.operations.rejected_depth(), 3)
        children = [e for e in self.remote_events() if e["type"] == "child"]
        self.assertEqual(len(children), 2)

    def test_dead_letters_and_temp_files_do_not_count_as_queued(self):
        (self.box / "rejected").mkdir(parents=True)
        (self.box / "rejected" / "x.json").write_text("{}")
        (self.box / ".half.json.tmp").write_text("{}")
        self.assertEqual(trial.operations.outbox_depth(), 0)

    def test_reserve_flushes_a_nonempty_outbox_first(self):
        self.assertEqual(self.reserve()[0], 0)
        trial.queue_child_update(PK, "diff", "launched")
        self.assertEqual(self.reserve("run-2")[0], 0)
        self.assertEqual(self.queued(), [])
        kinds = [(e["type"], e["pair_key"]["run_id"]) for e in self.remote_events()]
        self.assertEqual(
            kinds, [("reserve", "run-1"), ("child", "run-1"), ("reserve", "run-2")]
        )

    def test_a_flush_problem_never_changes_the_reserve_outcome(self):
        trial.queue_child_update(PK, "diff", "launched")
        with mock.patch.object(
            trial.operations, "flush_outbox", side_effect=RuntimeError("boom")
        ):
            code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (0, "reserved"))

    def test_reserve_against_an_unreachable_remote_queues_nothing(self):
        self.proto["reservation_store"]["remote"] = str(self.tmp / "missing.git")
        self.save_protocol()
        code, out = self.reserve()
        self.assertEqual((code, out["outcome"]), (3, "unreachable"))
        self.assertFalse(self.box.exists() and any(self.box.iterdir()))

    def test_queue_child_update_rejects_bad_input(self):
        bad = [
            (dict(PK, run_id="../x"), "diff", "launched", None),
            ({"host": "h"}, "diff", "launched", None),
            (PK, "other", "launched", None),
            (PK, "diff", "sideways", None),
            (PK, "diff", "ran", {"Bad Key": 1}),
            (PK, "diff", "ran", {"k": [1]}),
        ]
        for pk, child, disposition, data in bad:
            with self.subTest(child=child, disposition=disposition, data=data):
                with self.assertRaises(trial.TrialError):
                    trial.queue_child_update(pk, child, disposition, data)
        self.assertEqual(trial.operations.outbox_depth(), 0)

    def test_queued_file_is_private_and_complete(self):
        path = trial.queue_child_update(PK, "diff", "ran", {"n": 1})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        rec = json.loads(path.read_text())
        self.assertEqual(
            (rec["pair_key"], rec["child"], rec["disposition"], rec["data"]),
            (PK, "diff", "ran", {"n": 1}),
        )
        self.assertIn("queued_at", rec)
        self.assertRegex(path.name, r"^\d{20}-\d+-[0-9a-f]{4}\.json$")

    def test_a_held_outbox_lock_is_contended_and_touches_nothing(self):
        trial.queue_child_update(PK, "diff", "launched")
        with (self.state / "outbox.lock").open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with mock.patch.object(trial.operations, "OUTBOX_LOCK_WAIT_SECONDS", 0.1):
                code, out = self.flush()
        self.assertEqual((code, out["outcome"]), (4, "contended"))
        self.assertEqual(len(self.queued()), 1)

    def test_a_filesystem_without_flock_is_an_error_not_contended(self):
        trial.queue_child_update(PK, "diff", "launched")
        nolock = OSError(errno.ENOLCK, "No locks available")
        started = time.monotonic()
        with mock.patch.object(trial.fcntl, "flock", side_effect=nolock):
            code, out = self.flush()
        self.assertLess(
            time.monotonic() - started, trial.operations.OUTBOX_LOCK_WAIT_SECONDS
        )
        self.assertEqual((code, out["outcome"]), (2, "error"))
        self.assertIn("No locks available", out["reason"])
        self.assertEqual(len(self.queued()), 1)

    def test_a_backward_clock_step_keeps_queue_order(self):
        clock = iter([5_000, 4_000, 3_000, 2_000])
        with mock.patch.object(trial.time, "time_ns", lambda: next(clock)):
            with mock.patch.object(trial.operations, "_last_outbox_ns", 0):
                first = trial.queue_child_update(PK, "diff", "launched")
                second = trial.queue_child_update(PK, "diff", "ran")
                # A new process: no memory of its own, only the queued names.
                trial.operations._last_outbox_ns = 0
                third = trial.queue_child_update(PK, "repo", "launched")
        self.assertEqual(self.queued(), [first.name, second.name, third.name])
        self.assertEqual([int(n[:20]) for n in self.queued()], [5_000, 5_001, 5_002])

    def test_flush_with_no_remote_is_an_error(self):
        trial.queue_child_update(PK, "diff", "launched")
        self.proto["reservation_store"]["remote"] = None
        self.save_protocol()
        code, out = self.flush()
        self.assertEqual((code, out["outcome"]), (2, "error"))
        self.assertEqual(len(self.queued()), 1)

    def test_detached_flush_returns_at_once_and_leaves_a_receipt(self):
        self.assertEqual(self.reserve()[0], 0)
        trial.queue_child_update(PK, "diff", "launched")
        # The subprocess reads the shipped protocol, so point it at ours.
        script = self.tmp / "scripts" / "co-review-trial.py"
        shutil.copytree(
            SCRIPT.parent / "co-review-trial", script.parent / "co-review-trial"
        )
        shipped_default = '"repo-access-v3.core.json"'
        source = SCRIPT.read_text()
        self.assertEqual(source.count(shipped_default), 1)
        script.write_text(source.replace(shipped_default, '"ours.json"'))
        shutil.copy(SCRIPT.parent / "co_review_verdicts.py", script.parent)
        # arms.py takes the reviewer pointers from coreview-dispatch.py and codex
        # helpers from coreview-codex-access.py, and launcher.py judges an
        # output by coreview_classify.py.
        for name in (
            "coreview-dispatch.py",
            "coreview-codex-access.py",
            "agy_roster.py",
            "coreview_classify.py",
        ):
            shutil.copy(SCRIPT.parent / name, script.parent)
        shutil.copy(self.protocol_path, script.parent / "co-review-trial" / "ours.json")
        env = dict(os.environ, HOME=str(self.home))
        started = time.monotonic()
        proc = subprocess.run(
            [sys.executable, str(script), "flush", "--detach"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertLess(time.monotonic() - started, 10)
        out = json.loads(proc.stdout)
        self.assertIs(out["detached"], True)
        log = Path(out["log"])
        self.assertEqual(log, self.state / "last-flush.log")
        deadline = time.monotonic() + 10
        while not log.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        receipt = json.loads(log.read_text())
        self.assertEqual((receipt["outcome"], receipt["flushed"]), ("flushed", 1))


class DetachedFlushFailureTests(LocalRemoteCase):
    """The --detach paths that cannot run a real fork in-process: os.fork and
    os._exit are patched, and _exit raises SystemExit so the test regains
    control where the process would have ended."""

    def setUp(self):
        super().setUp()
        self.log = self.state / "last-flush.log"
        patch = mock.patch.object(trial.os, "_exit", side_effect=SystemExit)
        patch.start()
        self.addCleanup(patch.stop)

    def flush_detached(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            trial.main(["flush", "--detach"])
        self.assertEqual(out.getvalue(), "")
        return json.loads(self.log.read_text())

    def test_a_detach_failing_after_the_first_fork_leaves_an_error_receipt(self):
        refused = PermissionError(1, "setsid refused")
        with mock.patch.object(trial.os, "fork", return_value=0):
            with mock.patch.object(trial.os, "setsid", side_effect=refused):
                receipt = self.flush_detached()
        self.assertEqual(receipt["outcome"], "error")
        self.assertIn("detach failed", receipt["reason"])
        self.assertIn("setsid refused", receipt["reason"])

    def test_an_exception_in_the_detached_flush_leaves_an_error_receipt(self):
        boom = RuntimeError("unexpected")
        with mock.patch.object(trial, "detach", return_value="detached"):
            with mock.patch.object(trial.operations, "flush_outbox", side_effect=boom):
                receipt = self.flush_detached()
        self.assertEqual(receipt["outcome"], "error")
        self.assertIn("flush failed: RuntimeError: unexpected", receipt["reason"])

    def test_a_failed_first_fork_flushes_in_the_foreground(self):
        self.assertEqual(self.reserve()[0], 0)
        trial.queue_child_update(PK, "diff", "launched")
        with mock.patch.object(trial.os, "fork", side_effect=OSError(11, "EAGAIN")):
            code, out = self.run_main("flush", "--detach")
        self.assertEqual((code, out["outcome"], out["flushed"]), (0, "flushed", 1))
        self.assertNotIn("detached", out)
        self.assertEqual(json.loads(self.log.read_text()), out)


class PermanentRefusalTests(LocalRemoteCase):
    def test_a_pre_receive_refusal_exits_2_not_4(self):
        hook = Path(self.remote) / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        sleeps: list[float] = []
        real = trial.store.GitStore.__init__

        def init(gs, *a, **kw):
            real(gs, *a, **kw)
            gs.sleep = sleeps.append

        with mock.patch.object(trial.store.GitStore, "__init__", init):
            code, out = self.reserve()
        self.assertEqual(code, 2)
        self.assertIn("refused", out["error"])
        self.assertNotIn(self.remote, out["error"])
        self.assertEqual(sleeps, [])

    def test_a_remote_rejected_push_exits_2(self):
        def push(gs, sha):
            raise trial.store.StoreError("the store remote refused the push: x")

        with mock.patch.object(trial.store.GitStore, "push", push):
            code, out = self.reserve()
        self.assertEqual(code, 2)
        self.assertIn("refused", out["error"])


class SubprocessTests(unittest.TestCase):
    def test_real_cli_with_home(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            gate = subprocess.run(
                [sys.executable, str(SCRIPT), "gate", "codex"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gate.returncode, 1, gate.stderr)
            self.assertEqual(
                json.loads(gate.stdout)["missing"], list(trial.GATE_RECORDS)
            )

            state = Path(home) / ".claude" / "co-review-trial"
            write(state / "consent.json", {REPO: ["codex"]})
            write(state / "cohorts.json", {"codex": {"status": "open", "enrolled": 3}})
            argv = [
                sys.executable,
                str(SCRIPT),
                "eligible",
                "codex",
                "--repo",
                REPO,
                "--mode",
                "unattended",
                "--reconciler-model",
                "claude-opus-5-5",
                "--own-repo",
                "--selected",
            ]
            ok = subprocess.run(argv, env=env, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["eligible"], "yes")

            bad = subprocess.run(
                argv[:3] + ["nope"], env=env, capture_output=True, text=True
            )
            self.assertEqual(bad.returncode, 2)
            self.assertIn("error", json.loads(bad.stdout))


class DetectTests(TrialCase):
    """`detect`: the re-verification `gate` starts, without a review."""

    def setUp(self):
        super().setUp()
        # One version registered beside the default, whatever ships.
        other = copy.deepcopy(self.proto)
        other["trial_version"] = OTHER
        write(self.tmp / "registered" / "other.json", other)
        patch = mock.patch.object(trial, "PROTOCOL_DIR", self.tmp / "registered")
        patch.start()
        self.addCleanup(patch.stop)

    def detect(self, *argv):
        out = io.StringIO()
        with (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
            contextlib.redirect_stdout(out),
        ):
            code = trial.main(["detect", *argv])
        self.assertEqual(code, 0, out.getvalue())
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def codex(self):
        return self.detect("--trial-version", VERSION)[0]

    def agy(self):
        return self.detect("--trial-version", VERSION)[1]

    def permit_agy(self):
        write(
            self.state / "permissions" / "agy.json",
            {"trial_version": VERSION, "reviewer": "agy", "passed": True},
        )

    def test_a_new_version_starts_a_run(self):
        self.installed = "codex-cli 0.175.0"
        want = {
            "reviewer": "codex",
            "installed": "0.175.0",
            "reverify": "0.175.0",
            "reason": None,
            "trial_version": VERSION,
        }
        self.assertEqual(self.codex(), want)
        self.assertEqual(self.reverify_calls, ["codex"])
        # `gate`, milliseconds later in the same `candidates`, starts no other.
        self.assertIsNone(self.gate()[1]["reverify"])
        self.assertEqual(self.codex(), dict(want, reverify=None))
        self.assertEqual(self.reverify_calls, ["codex"])

    def test_a_verified_version_starts_none_and_asks_nobody(self):
        with mock.patch.object(trial, "store_available") as store_available:
            line = self.codex()
        self.assertEqual((line["installed"], line["reverify"]), (CLI_PIN, None))
        store_available.assert_not_called()

    def test_any_other_missing_record_starts_none(self):
        self.installed = "codex-cli 0.175.0"
        for name, mutate in (
            ("consent", lambda: write(self.state / "consent.json", {REPO: []})),
            ("store", lambda: (self.state / "store.json").unlink()),
            ("key", lambda: (self.state / "hmac.key").unlink()),
            (
                "permissions",
                lambda: (self.state / "permissions" / "codex.json").unlink(),
            ),
            (
                "frozen",
                lambda: write(self.plugin / "scripts" / "agy_roster.py", "edited"),
            ),
        ):
            with self.subTest(name):
                self.setUp()
                self.installed = "codex-cli 0.175.0"
                mutate()
                with mock.patch.object(
                    trial, "store_available", return_value=True
                ) as store_available:
                    self.assertIsNone(self.codex()["reverify"])
                self.assertEqual(self.reverify_calls, [])
                # Another local record already rules a run out.
                store_available.assert_not_called()

    def test_an_unreachable_store_starts_none(self):
        self.installed = "codex-cli 0.175.0"
        with mock.patch.object(trial, "store_available", return_value=False):
            self.assertIsNone(self.codex()["reverify"])
        self.assertEqual(self.reverify_calls, [])

    def test_no_consent_reads_no_version(self):
        write(self.state / "consent.json", {REPO: ["agy"]})
        self.assertIsNone(self.codex()["installed"])
        self.assertNotIn(self.proto["cli"]["codex"]["version_command"],
                         self.version_calls)  # fmt: skip

    def test_an_unavailable_model_is_the_reason(self):
        self.permit_agy()
        self.installed = "1.6.1"
        dispatch = trial.driver._DISPATCH
        for error, reason in (
            (None, "model_unavailable: repo-access-v2 pins Gemini 4 Hydrogen (High),"
             " co-review resolves gemini-4-hydrogen-high"),
            (dispatch.Unresolvable("agy models failed"),
             "model_unavailable: agy models failed"),
            (dispatch.Refused("cannot resolve agy"), "resolve error: cannot resolve agy"),
        ):  # fmt: skip
            with self.subTest(reason):

                def resolve(reviewer, error=error):
                    if reviewer == "codex":
                        return dict(CODEX_MODEL)
                    if error is not None:
                        raise error
                    return dict(AGY_BY_ID)

                self.resolve.side_effect = resolve
                with mock.patch.object(trial, "store_available") as store_available:
                    line = self.agy()
                self.assertEqual((line["reverify"], line["reason"]), (None, reason))
                self.assertNotIn("agy", self.reverify_calls)
                attempt = self.state / "verification" / "agy.attempt.json"
                self.assertFalse(attempt.exists())
                # Only codex can have got as far as the store.
                self.assertLessEqual(store_available.call_count, 1)
        self.resolve.side_effect = fake_resolve
        self.assertEqual(self.agy()["reverify"], "1.6.1")

    def test_a_codex_model_is_checked_too(self):
        self.installed = "codex-cli 0.175.0"
        self.resolve.side_effect = trial.driver._DISPATCH.Unresolvable("no effort")
        line = self.codex()
        self.assertEqual(
            (line["reverify"], line["reason"]), (None, "model_unavailable: no effort")
        )
        self.assertEqual(self.reverify_calls, [])

    def test_the_resolver_is_not_asked_without_the_store_record(self):
        self.permit_agy()
        self.installed = "1.6.1"
        (self.state / "store.json").unlink()
        with mock.patch.object(trial, "store_available") as store_available:
            self.assertIsNone(self.agy()["reason"])
        self.resolve.assert_not_called()
        store_available.assert_not_called()

    def test_a_malformed_record_stops_only_its_own_reviewer(self):
        self.permit_agy()
        self.installed = "1.6.1"
        write(self.state / "verification" / "codex.attempt.json", "{")
        lines = self.detect()
        self.assertEqual(len(lines), 4)
        self.assertIn("malformed JSON", lines[0]["reason"])
        self.assertIsNone(lines[0]["reverify"])
        self.assertEqual(lines[1]["reverify"], "1.6.1")
        self.assertEqual(self.reverify_calls, ["agy"])

    def test_the_resolver_is_not_asked_during_a_backoff(self):
        self.permit_agy()
        self.installed = "1.6.1"
        self.agy()
        self.end_run("failed", "1.6.1", "agy")
        self.end_run("failed", "1.6.1", "codex")
        self.resolve.reset_mock()
        self.assertIsNone(self.agy()["reverify"])
        self.resolve.assert_not_called()

    def test_covers_every_registered_version(self):
        self.installed = "codex-cli 0.175.0"
        lines = self.detect()
        self.assertEqual(
            [(x["trial_version"], x["reviewer"]) for x in lines],
            [(v, r) for v in (VERSION, OTHER) for r in ("codex", "agy")],
        )
        # The other version keeps its own records, and has none here.
        self.assertEqual([x["reverify"] for x in lines], ["0.175.0", None, None, None])

    def test_an_unregistered_version_is_an_error(self):
        code, out = self.run_main("detect", "--trial-version", "repo-access-v9")
        self.assertEqual(code, 2)
        self.assertIn("not registered", out["error"])


HYDROGEN, NEON = "gemini-4-hydrogen", "gemini-4-neon"


class KeyedVerificationTests(TrialCase):
    """A protocol with no models.reviewers: records are keyed by CLI version
    and by the model family co-review resolves, beside a structural one the
    families share."""

    AGY = "1.6.1"

    def setUp(self):
        super().setUp()
        del self.proto["models"]["reviewers"]
        self.pin_isolation_files()
        self.save_protocol()
        write(
            self.state / "permissions" / "agy.json",
            {"trial_version": VERSION, "reviewer": "agy", "passed": True},
        )
        # `detect` covers both reviewers; only the one under test may start.
        write(self.state / "consent.json", {REPO: ["agy"]})
        self.installed = self.AGY
        self.resolves_to(NEON)

    def resolves_to(self, family, reviewer="agy"):
        model = {"model_id": f"{family}-high", "model_family": family, "effort": "high"}
        self.resolve.side_effect = lambda r: (
            dict(model) if r == reviewer else fake_resolve(r)
        )

    def record(self, family, version=AGY, reviewer="agy", **over):
        """The structural record and `family`'s, whose path it returns;
        `over` is for the family's."""
        self.keyed_record(reviewer, version)
        return self.keyed_record(reviewer, version, family, **over)

    def verified(self, family=NEON, reviewer="agy"):
        return trial.verified_version(
            reviewer, trial.load_protocol(self.protocol_path), family
        )

    def due(self, family=NEON, reviewer="agy", version=AGY):
        proto = trial.load_protocol(self.protocol_path)
        return trial.operations.reverify_due(reviewer, proto, version, family)

    def edit_protocol(self, change):
        change(self.proto)
        self.save_protocol()

    def force_codex_hooks(self, *commands):
        """codex under test, on a host whose system layer forces hooks on."""
        system = self.tmp / "codex-system"
        write(system / "managed_config.toml", "[features]\nhooks = true\n")
        hooks = [{"type": "command", "command": c} for c in commands]
        write(system / "hooks.json", {"hooks": {"PreToolUse": [{"hooks": hooks}]}})
        write(self.state / "consent.json", {REPO: ["codex"]})
        self.installed = f"codex-cli {CLI_PIN}"
        where = {"CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR": str(system)}
        patch = mock.patch.dict(os.environ, where)
        patch.start()
        self.addCleanup(patch.stop)

    def detect(self):
        out = io.StringIO()
        with (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(trial.main(["detect", "--trial-version", VERSION]), 0)
        return json.loads(out.getvalue().splitlines()[1])

    def test_the_mode_is_per_reviewer(self):
        proto = {"models": {"reviewers": {"codex": "m"}}}
        self.assertFalse(trial.keyed_verification(proto, "codex"))
        self.assertTrue(trial.keyed_verification(proto, "agy"))

    def test_only_the_resolved_familys_record_opens_the_gate(self):
        # Neither the legacy record nor another family's vouches for Neon.
        path = self.record(HYDROGEN)
        write(self.state / "verification" / "agy.json", path.read_text())
        self.assertIn("cli_verification", self.gate("agy")[1]["missing"])
        # Nor does one at Neon's path that names another family or version.
        for over in ({"model_family": HYDROGEN}, {"cli_version": "1.6.0"}):
            with self.subTest(over):
                self.record(NEON, **over)
                self.assertIn("cli_verification", self.gate("agy")[1]["missing"])
        self.record(NEON)
        self.assertEqual(self.gate("agy")[1]["missing"], [])
        self.installed = "1.6.2"
        self.assertIn("cli_verification", self.gate("agy")[1]["missing"])

    def test_a_keyed_record_may_list_fewer_exclusions_than_the_protocol(self):
        for found in ([], ["GEMINI.md"], ["AGENTS.md", "GEMINI.md"]):
            with self.subTest(found):
                self.record(NEON, extra_exclusions=found)
                out = self.gate("agy")[1]
                self.assertEqual((out["missing"], out["cause"]), ([], None))

    def test_a_keyed_record_with_an_exclusion_off_the_list_closes_the_gate(self):
        # None drops the field. The others are not lists of paths.
        refused: List[object] = [
            ["GEMINI.md", "pkg/AGENTS.md"], None, "GEMINI.md", [1], [[]],
        ]  # fmt: skip
        for found in refused:
            with self.subTest(found):
                self.record(NEON, extra_exclusions=found)
                code, out = self.gate("agy")
                self.assertEqual((code, out["missing"]), (1, ["cli_verification"]))
                self.assertEqual(out["cause"], "isolation_failed")
                # The record passed, so no other run starts.
                self.assertIsNone(out["reverify"])
                self.assertIsNone(self.detect()["reverify"])
        self.assertEqual(self.reverify_calls, [])

    def test_both_records_are_needed_and_a_run_is_due_without_either(self):
        for missing in ("structural", NEON):
            with self.subTest(missing):
                path = self.record(NEON)
                self.assertEqual((self.verified(), self.due()), (self.AGY, False))
                path.with_name(f"{missing}.json").unlink()
                self.assertEqual((self.verified(), self.due()), (None, True))

    def test_a_record_that_is_not_current_counts_as_absent(self):
        cases: List[dict] = [
            {"binding_sha256": None},  # one written before bindings
            {"binding_sha256": "0" * 64},
            {"passed": False},
            {"cli_version": "1.6.0"},
        ]
        for over in cases:
            for family in (None, NEON):
                with self.subTest(over, family=family):
                    self.record(NEON)
                    self.keyed_record("agy", self.AGY, family, **over)
                    self.assertEqual((self.verified(), self.due()), (None, True))

    def test_a_malformed_structural_record_counts_as_absent(self):
        path = self.record(NEON).with_name("structural.json")
        for text in ("{", "[]"):
            with self.subTest(text):
                path.write_text(text)
                self.assertIsNone(self.verified())
                self.assertTrue(self.due())

    def test_a_change_to_the_cli_entry_makes_a_run_due(self):
        self.record(NEON)
        self.assertEqual(self.gate("agy")[1]["missing"], [])
        self.edit_protocol(lambda p: p["cli"]["agy"].update(note="changed"))
        self.assertEqual((self.verified(), self.due()), (None, True))
        self.assertEqual(self.gate("agy")[1]["reverify"], self.AGY)

    def test_no_binding_closes_the_gate_and_starts_nothing(self):
        self.record(NEON)
        self.edit_protocol(lambda p: p["cli"]["agy"].pop("invocations"))
        self.assertEqual((self.verified(), self.due()), (None, False))
        code, out = self.gate("agy")
        self.assertEqual((code, out["missing"]), (1, ["cli_verification"]))
        self.assertIsNone(out["reverify"])
        line = self.detect()
        self.assertIsNone(line["reverify"])
        self.assertIn("cli.agy.invocations", line["reason"])
        self.assertEqual(self.reverify_calls, [])

    def test_no_family_can_name_the_structural_record(self):
        for family in ("structural", "Structural"):
            with self.subTest(family):
                with self.assertRaisesRegex(trial.TrialError, "cannot key a record"):
                    trial.keyed_record_file("agy", self.AGY, family)
        with self.assertRaisesRegex(trial.TrialError, "cannot key a record"):
            trial.keyed_structural_file("agy", "1.6.1/../x")

    def test_forced_hooks_need_an_allow_list_in_both_records(self):
        self.force_codex_hooks(AIWATCH)
        family = CODEX_MODEL["model_family"]
        listed = {"allowed_managed_hooks": [AIWATCH]}
        for structural, own in (({}, listed), (listed, {}), ({}, {})):
            with self.subTest(structural=structural, own=own):
                self.keyed_record("codex", CLI_PIN, **structural)
                self.keyed_record("codex", CLI_PIN, family, **own)
                out = self.gate()[1]
                self.assertEqual(out["missing"], ["cli_verification"])
                # Only the owner can approve a hook, so no run starts.
                self.assertIsNone(out["reverify"])
        self.assertEqual(self.reverify_calls, [])
        self.keyed_record("codex", CLI_PIN, **listed)
        self.keyed_record("codex", CLI_PIN, family, **listed)
        self.assertEqual(self.gate()[1]["missing"], [])

    def test_the_structural_records_allow_list_is_carried_first(self):
        self.force_codex_hooks(AIWATCH, "other")
        carried = trial.carried_managed_hooks
        first = {"allowed_managed_hooks": [AIWATCH]}
        other = {"allowed_managed_hooks": ["other"]}
        self.assertEqual(carried("codex", other, other, first), [AIWATCH])
        self.assertEqual(carried("codex", first, other, {"passed": True}), [AIWATCH])
        # The run for a family with no record gets it.
        self.keyed_record("codex", CLI_PIN, **first)
        self.assertEqual(self.gate()[1]["reverify"], CLI_PIN)
        self.assertEqual(self.reverify_hooks, [[AIWATCH]])

    def test_a_resolver_that_raises_closes_the_gate(self):
        self.record(NEON)
        dispatch = trial.driver._DISPATCH
        for error in (dispatch.Unresolvable("gone"), dispatch.Refused("no")):
            with self.subTest(error):
                self.resolve.side_effect = error
                code, out = self.gate("agy")
                self.assertEqual((code, out["missing"]), (1, ["cli_verification"]))
                self.assertIsNone(out["reverify"])
        self.assertEqual(self.reverify_calls, [])

    def test_a_key_that_is_no_path_segment_fails_closed(self):
        for family, installed in (("../agy", self.AGY), ("a/b", self.AGY),
                                  (NEON, "1.6.1/../x")):  # fmt: skip
            with self.subTest(family=family, installed=installed):
                self.resolves_to(family)
                self.installed = installed
                code, out = self.gate("agy")
                self.assertEqual((code, out["missing"]), (1, ["cli_verification"]))
                self.assertIn("cannot key a record", self.detect()["reason"])
        self.assertEqual(self.reverify_calls, [])

    def test_a_new_family_starts_one_run_and_claims_it(self):
        self.record(HYDROGEN)
        self.assertEqual(self.detect()["reverify"], self.AGY)
        self.assertEqual(self.attempt("agy")["model_family"], NEON)
        self.assertIsNone(self.gate("agy")[1]["reverify"])
        self.assertEqual(self.reverify_calls, ["agy"])
        # Another family has its own turn, whatever this one's backoff.
        self.end_run("failed", self.AGY, "agy")
        self.assertIsNone(self.gate("agy")[1]["reverify"])
        self.resolves_to("gemini-4-other")
        self.assertEqual(self.gate("agy")[1]["reverify"], self.AGY)

    def test_a_verified_family_starts_none_and_does_not_ask_the_store(self):
        self.record(NEON)
        with mock.patch.object(trial, "store_available") as store_available:
            self.assertIsNone(self.detect()["reverify"])
        store_available.assert_not_called()

    def test_reverify_due_counts_only_the_same_family(self):
        trial.record_outcome("agy", self.proto, "failed", self.AGY, time.time(),
                             None, HYDROGEN)  # fmt: skip
        self.assertFalse(self.due(HYDROGEN))
        self.assertTrue(self.due(NEON))
        self.record(NEON)
        self.assertFalse(self.due(NEON))
        # With no family yet, only a run in flight says no.
        self.assertTrue(self.due(None))
        lock = trial.hold_running_lock("agy")
        self.addCleanup(lock.close)
        self.assertFalse(self.due(None))

    def test_an_outcome_without_a_family_keeps_the_claims(self):
        # A setup error before the resolve: without the claim's family every
        # review would start another run.
        self.gate("agy")
        self.end_run("setup_error", self.AGY, "agy")
        self.assertEqual(self.attempt("agy")["model_family"], NEON)
        self.assertIsNone(self.gate("agy")[1]["reverify"])
        self.assertEqual(self.reverify_calls, ["agy"])

    def test_a_pinned_protocols_attempt_names_no_family(self):
        proto = json.loads(V2.read_text())
        trial.record_outcome("agy", proto, "failed", self.AGY, 1.0, None, NEON)
        self.assertNotIn("model_family", self.attempt("agy"))

    def test_the_allow_list_carries_to_a_family_with_no_record(self):
        self.force_codex_hooks(AIWATCH)
        self.record("old", CLI_PIN, "codex", allowed_managed_hooks=[AIWATCH])
        trial.record_outcome("codex", self.proto, "passed", CLI_PIN, time.time(),
                             [AIWATCH], "old")  # fmt: skip
        self.resolves_to("new", "codex")
        self.assertEqual(self.gate()[1]["reverify"], CLI_PIN)
        self.assertEqual(self.reverify_hooks, [[AIWATCH]])
        attempt = self.attempt()
        self.assertEqual(attempt["allowed_managed_hooks"], [AIWATCH])
        self.assertEqual(attempt["model_family"], "new")

    def clock(self):
        """Stop the clock; the result moves it on by some seconds."""
        now = [time.time()]
        patch = mock.patch.object(trial.time, "time", lambda: now[0])
        patch.start()
        self.addCleanup(patch.stop)

        def later(seconds):
            now[0] += seconds

        return later

    def turn(self, family, outcome, ran=None):
        """A review resolves `family` and starts a run, whose verifier then
        resolves `ran` (the same one by default) and ends as `outcome`; None
        is a run that crashed."""
        self.resolves_to(family)
        self.assertEqual(self.gate("agy")[1]["reverify"], self.installed)
        self.assertEqual(self.attempt("agy")["model_family"], family)
        trial.record_start("agy", self.proto, self.installed, time.time(), None,
                           ran or family)  # fmt: skip
        if outcome is not None:
            self.end_run(outcome, self.installed, "agy")

    def refuse_to_spawn(self, reviewer="agy"):
        """A review whose run cannot be spawned."""
        with mock.patch.object(trial, "spawn_reverify", side_effect=OSError("no")):
            self.assertIsNone(self.gate(reviewer)[1]["reverify"])

    def test_a_familys_backoff_outlives_another_familys_run(self):
        later = self.clock()
        for outcome, wait in (
            ("failed", trial.operations.REVERIFY_RETRY_SECONDS),
            ("not_run", trial.operations.REVERIFY_NOT_RUN_SECONDS),
            (None, trial.operations.REVERIFY_NOT_RUN_SECONDS),
        ):
            with self.subTest(outcome):
                self.turn(HYDROGEN, outcome)
                self.turn(NEON, "failed")
                later(wait - 60)
                self.assertFalse(self.due(HYDROGEN))
                later(60)
                self.assertTrue(self.due(HYDROGEN))
                later(trial.operations.REVERIFY_RETRY_SECONDS)

    def test_a_claim_whose_run_verified_another_family_waits_as_a_crash_does(self):
        later = self.clock()
        self.turn(HYDROGEN, "failed")
        self.turn(NEON, "not_run", ran=HYDROGEN)
        self.assertEqual(list(self.attempt("agy")["families"]), [NEON])
        later(trial.operations.REVERIFY_NOT_RUN_SECONDS - 60)
        self.assertEqual((self.due(NEON), self.due(HYDROGEN)), (False, False))
        later(60)
        # HYDROGEN's day-long wait went with the run this one replaced.
        self.assertEqual((self.due(NEON), self.due(HYDROGEN)), (True, True))

    def test_a_spawn_that_fails_keeps_the_other_families_waits(self):
        self.turn(HYDROGEN, "failed")
        self.resolves_to(NEON)
        self.refuse_to_spawn()
        self.assertNotIn("allowed_managed_hooks", self.attempt("agy"))
        self.assertEqual((self.due(HYDROGEN), self.due(NEON)), (False, True))
        # Nor does a setup error lose them, with no run to name itself after.
        self.end_run("setup_error", None, "agy")
        self.assertIsNone(self.attempt("agy")["model_family"])
        self.assertFalse(self.due(HYDROGEN))

    def test_a_spawn_that_fails_keeps_the_waits_and_the_allow_list(self):
        self.force_codex_hooks(AIWATCH)
        trial.record_outcome("codex", self.proto, "failed", CLI_PIN, time.time(),
                             [AIWATCH], "old")  # fmt: skip
        self.resolves_to("new", "codex")
        self.refuse_to_spawn("codex")
        self.assertEqual(self.attempt()["allowed_managed_hooks"], [AIWATCH])
        self.assertFalse(self.due("old", "codex", CLI_PIN))
        self.assertTrue(self.due("new", "codex", CLI_PIN))

    def test_another_cli_versions_runs_hold_nothing_back(self):
        self.turn(HYDROGEN, "failed")
        self.turn(NEON, "failed")
        self.installed = "1.6.2"
        self.assertFalse(self.due(HYDROGEN))
        self.assertTrue(self.due(HYDROGEN, version="1.6.2"))
        self.turn(NEON, "failed")
        self.assertNotIn("families", self.attempt("agy"))

    def cause(self):
        return self.gate("agy")[1]["cause"]

    def test_the_cause_is_the_resolved_familys_last_run(self):
        self.resolves_to(HYDROGEN)
        self.gate("agy")
        login = "agy did not run: not logged in"
        self.end_run("not_run", self.AGY, "agy", login)
        self.turn(NEON, "failed")
        self.assertEqual(self.attempt("agy")["families"][HYDROGEN]["error"], login)
        self.assertEqual(self.cause(), "isolation_failed")
        self.resolves_to(HYDROGEN)
        self.assertEqual(self.cause(), "cli_verification")
        self.assertEqual(self.reverify_calls, ["agy", "agy"])
        # Another family's run, or another version's, is not this key's.
        for version, family in (
            (self.AGY, "gemini-4-other"),
            ("1.6.2", NEON),
            ("1.6.2", HYDROGEN),
        ):
            with self.subTest(version=version, family=family):
                self.assertIsNone(
                    trial.operations.last_run("agy", self.proto, version, family)
                )

    def test_the_resolvers_answer_comes_before_a_run_in_flight(self):
        lock = trial.hold_running_lock("agy")
        self.addCleanup(lock.close)
        self.assertEqual(self.cause(), "verification_pending")
        dispatch = trial.driver._DISPATCH
        self.resolve.side_effect = dispatch.Unresolvable("gone")
        self.assertEqual(self.cause(), "model_unavailable")
        self.resolve.side_effect = dispatch.Refused("no")
        self.assertEqual(self.cause(), "cli_verification")

    def test_a_key_or_a_binding_that_cannot_be_computed_is_cli_verification(self):
        lock = trial.hold_running_lock("agy")
        self.resolves_to("a/b")
        self.assertEqual(self.cause(), "cli_verification")
        self.resolves_to(NEON)
        self.edit_protocol(lambda p: p["cli"]["agy"].pop("invocations"))
        self.assertEqual(self.cause(), "cli_verification")
        lock.close()
        self.assertEqual(self.cause(), "cli_verification")
        self.assertEqual(self.reverify_calls, [])

    def test_a_pass_whose_record_is_not_current_is_pending(self):
        self.turn(NEON, "passed")
        self.record(NEON, binding_sha256="0" * 64)
        self.assertEqual(self.cause(), "verification_pending")
        self.assertEqual(self.reverify_calls, ["agy"])

    def test_a_run_just_started_outweighs_an_earlier_resolver_failure(self):
        model = {"model_id": f"{NEON}-high", "model_family": NEON, "effort": "high"}
        self.resolve.side_effect = [trial.driver._DISPATCH.Unresolvable("busy"), model]
        out = self.gate("agy")[1]
        self.assertEqual(
            (out["reverify"], out["cause"]), (self.AGY, "verification_pending")
        )

    def test_a_keyed_gate_asks_the_resolver_no_more_than_it_did(self):
        self.gate("agy")
        self.assertEqual(self.reverify_calls, ["agy"])
        self.assertEqual(self.resolve.call_count, 2)
        self.record(NEON)
        self.resolve.reset_mock()
        self.assertEqual(self.gate("agy")[0], 0)
        self.assertEqual(self.resolve.call_count, 1)

    def test_malformed_family_entries_are_dropped(self):
        run = {"cli_version": self.AGY, "started_at": 1.0}
        bad: List[object] = [
            None,
            {"cli_version": self.AGY},
            dict(run, started_at="x"),
            dict(run, outcome="failed"),
            dict(run, outcome=1),
        ]
        last = {"families": {"good": run, **{str(i): b for i, b in enumerate(bad)}}}
        self.assertEqual(trial.other_families(last, NEON, self.AGY), {"good": run})
        ended = dict(run, outcome="not_run", finished_at=2.0)
        last = {"families": {"good": dict(ended, error=1)}}
        self.assertEqual(trial.other_families(last, NEON, self.AGY), {"good": ended})
        self.assertEqual(trial.other_families({"families": []}, NEON, self.AGY), {})

    def test_a_pass_under_another_binding_is_retried_after_the_short_floor(self):
        later = self.clock()
        self.turn(NEON, "passed")
        self.record(NEON, binding_sha256="0" * 64)
        later(trial.operations.REVERIFY_NOT_RUN_SECONDS - 60)
        self.assertFalse(self.due())
        # A family that did not just pass is not delayed.
        self.assertTrue(self.due(HYDROGEN))
        later(60)
        self.assertTrue(self.due())

    def reserve(self, family, run_id="run-1"):
        model = {"model_id": f"{family}-high", "model_family": family, "effort": "high"}
        with (
            mock.patch.object(trial, "DEFAULT_PROTOCOL", self.protocol_path),
            mock.patch.dict(os.environ, {"CO_REVIEW_HOST": "host-a"}),
        ):
            os.environ.pop("CO_REVIEW_LEDGER_REMOTE", None)
            return self.run_main(
                "reserve", "--reviewer", "agy", "--run-id", run_id,
                "--capture-digest", "ab" * 32, *model_args(model),
            )  # fmt: skip

    def store_commits(self):
        argv = ["git", f"--git-dir={self.origin}", "rev-list", "--all", "--count"]
        return int(subprocess.run(argv, check=True, capture_output=True).stdout)

    def test_reserve_takes_no_slot_for_an_unverified_family_and_starts_its_run(self):
        self.record(HYDROGEN)
        pending = {
            "outcome": "verification_pending",
            "reason": f"agy {NEON}: not verified for the installed CLI version",
        }
        for _ in range(2):  # the second is inside the first one's backoff
            self.assertEqual(self.reserve(NEON), (5, pending))
            self.assertEqual(self.reverify_calls, ["agy"])
        self.assertEqual(self.attempt("agy")["model_family"], NEON)
        self.assertEqual(self.store_commits(), 0)
        code, out = self.reserve(HYDROGEN)
        self.assertEqual((code, out["outcome"]), (0, "reserved"))
        self.assertGreater(self.store_commits(), 0)

    def test_reserve_starts_no_run_that_gate_would_not(self):
        # The model changed again since the pair's was resolved, to a
        # verified family; then another gate record is missing.
        self.record(NEON)
        self.assertEqual(self.reserve(HYDROGEN)[0], 5)
        self.resolves_to(HYDROGEN)
        (self.state / "permissions" / "agy.json").unlink()
        self.assertEqual(self.reserve(HYDROGEN)[0], 5)
        self.assertEqual((self.reverify_calls, self.store_commits()), ([], 0))


class SpawnReverifyTests(unittest.TestCase):
    """The real seam every gate test replaces: the verifier it names exists
    and takes the flag, detached, with its output in the log."""

    def test_starts_the_verifier_detached_into_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "agy.reverify.log"
            with mock.patch.object(trial.subprocess, "Popen") as popen:
                trial.spawn_reverify("agy", log, [])
            (argv,), kwargs = popen.call_args
            self.assertEqual(argv[0], sys.executable)
            self.assertTrue(Path(argv[1]).is_file(), argv[1])
            self.assertEqual(Path(argv[1]).name, "co-review-trial-verify.py")
            self.assertEqual(argv[2:], ["--reviewer", "agy"])
            self.assertIn("--reviewer", Path(argv[1]).read_text())
            self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs["stdout"].name, str(log))
            self.assertTrue(log.exists())

    def test_each_allowed_hook_becomes_one_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "codex.reverify.log"
            with mock.patch.object(trial.subprocess, "Popen") as popen:
                trial.spawn_reverify("codex", log, ["a hook", "b"])
            (argv,), _ = popen.call_args
            self.assertEqual(
                argv[2:],
                [
                    "--reviewer",
                    "codex",
                    "--allow-managed-hook",
                    "a hook",
                    "--allow-managed-hook",
                    "b",
                ],
            )


class SpawnDetachedFlushTests(unittest.TestCase):
    """The flush it starts ignores the child's exit code, so a script path that
    names no file would show nowhere else."""

    def test_runs_flush_from_the_trial_script(self):
        with mock.patch.object(trial.operations.subprocess, "run") as run:
            trial.operations.spawn_detached_flush()
        (argv,), _ = run.call_args
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(Path(argv[1]), SCRIPT.resolve())
        self.assertTrue(Path(argv[1]).is_file(), argv[1])
        self.assertEqual(argv[2:], ["flush", "--detach"])


class RunVersionTests(unittest.TestCase):
    """The real version probe every gate test replaces: it runs the CLI with
    agy's updater off, so a launch-time update cannot change the version
    between the probe and the children."""

    def test_probe_runs_with_agy_auto_update_disabled(self):
        argv = [
            sys.executable,
            "-c",
            "import os; print(os.environ.get('AGY_CLI_DISABLE_AUTO_UPDATE'))",
        ]
        with mock.patch.dict(os.environ):
            os.environ.pop("AGY_CLI_DISABLE_AUTO_UPDATE", None)
            out = trial.run_version(argv)
        self.assertEqual(out, "true\n")


if __name__ == "__main__":
    unittest.main()
