#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-route.py (stdlib unittest, no network)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Optional
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "co_review_route", HERE / "co-review-route.py"
)
assert spec is not None and spec.loader is not None
cr = importlib.util.module_from_spec(spec)
sys.modules["co_review_route"] = cr
spec.loader.exec_module(cr)

PIN = "gpt-6.1-terra"
REPLACEMENT = "gpt-6.2-sol"


def codex(models: list, **extra: Any) -> Dict[str, Any]:
    return {
        "providerInstanceId": "codex",
        "driverKind": "codex",
        "models": [{"id": m} for m in models],
        "canRunChildTask": True,
        "constraints": [],
        **extra,
    }


# The disabled shape T3 reported for Antigravity: its models still listed.
ANTIGRAVITY_DISABLED = {
    "providerInstanceId": "antigravity",
    "driverKind": "antigravity",
    "models": [{"id": "gemini-4-hydrogen"}],
    "canRunChildTask": False,
    "constraints": ["Provider instance is disabled."],
}


def agy_hydrogen(levels: list, **extra: Any) -> Dict[str, Any]:
    """A runnable Antigravity row listing Gemini 4 Hydrogen with `levels`."""
    model_id = extra.pop("id", "gemini-4-hydrogen")
    row = codex([], driverKind="antigravity", providerInstanceId="antigravity")
    row["models"] = [
        {
            "id": model_id,
            "label": extra.pop("label", "Gemini 4 Hydrogen"),
            "options": [{"id": "thought_level", "values": levels}],
        }
    ]
    row.update(extra)
    return row


def run(argv: list, caps: Optional[dict] = None) -> tuple:
    """Run main() with `caps` in a temp file; return (exit code, parsed stdout)."""
    out, err = io.StringIO(), io.StringIO()
    with (
        tempfile.TemporaryDirectory() as tmp,
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        argv = list(argv)
        if caps is not None:
            path = Path(tmp) / "caps.json"
            path.write_text(json.dumps(caps))
            argv += ["--capabilities", str(path)]
        code = cr.main(argv)
    text = out.getvalue().strip()
    return code, (json.loads(text) if text else {"stderr": err.getvalue()})


def resolve(caps: dict, *extra: str, reviewer: str = "codex", pin: str = PIN) -> tuple:
    return run(
        ["resolve", "--route", "t3", "--reviewer", reviewer, "--pin", pin, *extra], caps
    )


class BareSpecEffortTests(unittest.TestCase):
    def test_constant_agrees_with_select_coder(self) -> None:
        skills = HERE.parent / "skills" / "select-coder"
        picks: Dict[str, Counter] = {}
        for model, effort in re.findall(
            r"`(?:opus|codex):([a-z0-9.-]+)`\*? \((\w+), normal\)",
            (skills / "matrix.md").read_text(),
        ):
            picks.setdefault(model, Counter())[effort] += 1
        self.assertTrue(picks, "no picks read from matrix.md")
        expected = {}
        for model, counts in picks.items():
            # A review has no task label, so take the model's usual effort.
            (effort, most), *rest = counts.most_common()
            self.assertTrue(not rest or rest[0][1] < most, f"{model} has a tie")
            expected[model] = effort
        fallbacks = re.search(
            r"the (\w+) ([\d.]+) and (\w+) ([\d.]+) fallbacks need `(\w+)`",
            (skills / "SKILL.md").read_text(),
        )
        assert fallbacks is not None, "no fallback efforts read from SKILL.md"
        first, first_version, second, second_version, effort = fallbacks.groups()
        for name, version in ((first, first_version), (second, second_version)):
            model = f"claude-{name.lower()}-{version.replace('.', '-')}"
            expected[model] = effort
        self.assertEqual(
            cr.reviewer_options.__globals__["_BARE_SPEC_EFFORT"],
            {m: e for m, e in expected.items() if e != "medium"},
        )


class ResolveTests(unittest.TestCase):
    def test_served_pin_is_used(self) -> None:
        code, r = resolve({"providers": [codex([PIN, REPLACEMENT])]})
        self.assertEqual((code, r["status"], r["model"]), (0, "ok", PIN))

    def test_served_pin_beats_an_approved_replacement(self) -> None:
        code, r = resolve(
            {"providers": [codex([PIN, REPLACEMENT])]}, "--approve", REPLACEMENT
        )
        self.assertEqual((code, r["model"]), (0, PIN))

    def test_missing_pin_names_the_request_and_the_choices(self) -> None:
        code, r = resolve({"providers": [codex([REPLACEMENT])]})
        self.assertEqual(code, 3)
        self.assertEqual(r["status"], "model_unavailable")
        self.assertEqual(r["requested_model"], PIN)
        self.assertEqual(r["available"], [REPLACEMENT])
        self.assertIsNone(r["model"])

    def test_approved_replacement_runs_without_touching_the_pin(self) -> None:
        code, r = resolve(
            {"providers": [codex([REPLACEMENT])]}, "--approve", REPLACEMENT
        )
        self.assertEqual((code, r["status"], r["model"]), (0, "replaced", REPLACEMENT))
        self.assertEqual(r["requested_model"], PIN)

    def test_unbound_replacement_can_use_a_second_account(self) -> None:
        caps = {
            "providers": [
                codex(["other"], providerInstanceId="first"),
                codex([REPLACEMENT], providerInstanceId="second"),
            ]
        }
        _, missing = resolve(caps)
        self.assertEqual(missing["eligible"], ["other", REPLACEMENT])
        self.assertIsNone(missing.get("provider_instance"))
        _, approved = resolve(caps, "--approve", REPLACEMENT)
        self.assertEqual(
            (approved["status"], approved["provider_instance"], approved["model"]),
            ("replaced", "second", REPLACEMENT),
        )
        _, bound = resolve(
            caps,
            "--provider-instance",
            "first",
            "--pin-rejected",
            "--approve",
            REPLACEMENT,
        )
        self.assertEqual(
            (bound["status"], bound["provider_instance"]),
            ("model_unavailable", "first"),
        )

    def test_approved_replacement_must_itself_be_served(self) -> None:
        code, r = resolve({"providers": [codex(["other"])]}, "--approve", REPLACEMENT)
        self.assertEqual((code, r["status"]), (3, "model_unavailable"))
        self.assertIn(REPLACEMENT, r["detail"])

    def test_config_override_replaces_the_pin(self) -> None:
        caps = {"providers": [codex([PIN, "gpt-6.1-luna"])]}
        _, r = resolve(caps, "--override", "gpt-6.1-luna")
        self.assertEqual(
            (r["requested_model"], r["model"]), ("gpt-6.1-luna", "gpt-6.1-luna")
        )
        _, r = resolve({"providers": [codex([PIN])]}, "--override", "gpt-6.1-luna")
        self.assertEqual(
            (r["status"], r["requested_model"]), ("model_unavailable", "gpt-6.1-luna")
        )

    def test_only_the_excluded_codex_model_is_refused(self) -> None:
        caps = {"providers": [codex(["gpt-5.6-sol", "gpt-6.1-sol", REPLACEMENT])]}
        code, r = resolve(caps, "--approve", "gpt-5.6-sol")
        self.assertEqual((code, r["status"]), (3, "replacement_refused"))
        _, r = resolve(caps)
        self.assertEqual(r["eligible"], ["gpt-6.1-sol", REPLACEMENT])
        self.assertIn("gpt-5.6-sol", r["available"])

    def test_launch_rejection_supersedes_cached_pin(self) -> None:
        caps = {"providers": [codex([PIN, REPLACEMENT])]}
        _, result = resolve(caps, "--pin-rejected", "--approve", REPLACEMENT)
        self.assertEqual((result["status"], result["model"]), ("replaced", REPLACEMENT))

    def test_filtered_search_preserves_choices_from_the_same_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            catalog = Path(tmp) / "catalog.json"
            catalog.write_text(
                json.dumps({"providers": [codex([REPLACEMENT], omittedModels=2)]})
            )
            _, result = resolve(
                {"providers": [codex([])]}, "--searched", PIN, "--catalog", str(catalog)
            )
        self.assertEqual(result["status"], "model_unavailable")
        self.assertEqual(result["eligible"], [REPLACEMENT])

    def test_disabled_provider_is_not_a_missing_model(self) -> None:
        code, r = resolve(
            {"providers": [ANTIGRAVITY_DISABLED]},
            "--approve",
            "gemini-4-hydrogen",
            reviewer="agy",
            pin="gemini-4-hydrogen",
        )
        self.assertEqual(
            (code, r["status"], r["disabled"]), (3, "provider_unavailable", True)
        )
        self.assertIn("disabled", r["detail"])
        self.assertNotIn("available", r)

    def test_provider_that_cannot_run_tasks_is_unavailable_not_disabled(self) -> None:
        p = codex([PIN], canRunChildTask=False)
        _, r = resolve({"providers": [p]})
        self.assertEqual((r["status"], r["disabled"]), ("provider_unavailable", False))

    def test_absent_provider_and_unmapped_reviewer(self) -> None:
        _, r = resolve({"providers": []})
        self.assertEqual(r["status"], "provider_unavailable")
        _, r = resolve({"providers": [codex([PIN])]}, reviewer="crush")
        self.assertEqual(r["status"], "provider_unavailable")
        _, r = resolve(
            {"providers": [codex([PIN])]},
            "--provider-instance",
            "codex",
            reviewer="crush",
        )
        self.assertEqual(r["status"], "ok")

    def test_explicit_claude_provider_uses_advertised_options(self) -> None:
        provider = codex([], driverKind="claudeAgent", providerInstanceId="claude")
        effort = {
            "id": "effort",
            "values": ["low", "medium", "high", "xhigh"],
            "default": "low",
        }
        speed = {"id": "fastMode", "values": [True, False], "default": True}
        provider["models"] = [
            {"id": "claude-opus-5-5", "options": [effort, speed]},
            {"id": "claude-opus-5-6", "options": [effort]},
        ]
        for model, expected in (
            ("claude-opus-5-5", {"effort": "xhigh", "fastMode": False}),
            ("claude-opus-5-6", {"effort": "medium"}),
        ):
            with self.subTest(model=model):
                code, result = resolve(
                    {"providers": [provider]},
                    "--provider-instance",
                    "claude",
                    reviewer="crush",
                    pin=model,
                )
                self.assertEqual((code, result.get("options")), (0, expected))

    def test_copilot_and_unleveled_agy_pin_set_offered_effort(self) -> None:
        for driver, reviewer, option in (
            ("acpRegistry", "copilot", "reasoning_effort"),
            ("antigravity", "agy", "thought_level"),
        ):
            with self.subTest(driver=driver):
                provider = codex(
                    [],
                    driverKind=driver,
                    providerInstanceId="acpRegistry_github_copilot"
                    if reviewer == "copilot"
                    else driver,
                )
                provider["models"] = [
                    {
                        "id": "model",
                        "options": [{"id": option, "values": ["low", "Medium"]}],
                    }
                ]
                code, result = resolve(
                    {"providers": [provider]}, reviewer=reviewer, pin="model"
                )
                self.assertEqual((code, result.get("options")), (0, {option: "Medium"}))

    def test_fast_only_codex_model_is_skipped(self) -> None:
        provider = codex([])
        provider["models"] = [
            {"id": PIN, "options": [{"id": "serviceTier", "values": ["priority"]}]}
        ]
        code, result = resolve({"providers": [provider]})
        self.assertEqual((code, result["status"]), (3, "provider_unavailable"))
        self.assertIn("no normal value for serviceTier", result["detail"])

    def test_model_without_the_target_effort_or_lower_is_skipped(self) -> None:
        provider = codex([])
        provider["models"] = [
            {"id": PIN, "options": [{"id": "reasoningEffort", "values": ["high"]}]}
        ]
        code, result = resolve({"providers": [provider]})
        self.assertEqual(
            (code, result["status"], result["model"]),
            (3, "provider_unavailable", None),
        )
        self.assertIn("no reasoningEffort at or below medium", result["detail"])

    def test_served_pin_on_second_runnable_instance_beats_approved_replacement(
        self,
    ) -> None:
        caps = {
            "providers": [
                codex([REPLACEMENT], providerInstanceId="first"),
                codex([PIN], providerInstanceId="second"),
            ]
        }
        _, result = resolve(caps, "--approve", REPLACEMENT)
        self.assertEqual(
            (result["status"], result["model"], result["provider_instance"]),
            ("ok", PIN, "second"),
        )
        _, bound = resolve(
            caps, "--provider-instance", "first", "--approve", REPLACEMENT
        )
        self.assertEqual(
            (bound["status"], bound["provider_instance"]), ("replaced", "first")
        )

    def test_explicit_instance_cannot_change_a_mapped_reviewers_driver(self) -> None:
        caps = {
            "providers": [
                codex(
                    [REPLACEMENT], driverKind="claudeAgent", providerInstanceId="other"
                )
            ]
        }
        code, result = resolve(
            caps, "--provider-instance", "other", "--approve", REPLACEMENT
        )
        self.assertEqual(
            (code, result["status"], result["model"]), (3, "provider_unavailable", None)
        )

    def test_a_second_instance_that_works_is_chosen(self) -> None:
        dead = codex(
            [PIN], canRunChildTask=False, constraints=["Provider instance is disabled."]
        )
        dead["providerInstanceId"] = "codex-old"
        _, r = resolve({"providers": [dead, codex([PIN])]})
        self.assertEqual((r["status"], r["provider_instance"]), ("ok", "codex"))


class HostResolutionTests(unittest.TestCase):
    def test_enabled_agy_needs_approval_for_the_host_model_id(self) -> None:
        provider = dict(ANTIGRAVITY_DISABLED, canRunChildTask=True, constraints=[])
        caps = {"providers": [provider]}
        pin = "Gemini 4 Hydrogen (High)"
        model = "gemini-4-hydrogen"
        code, missing = resolve(caps, reviewer="agy", pin=pin)
        self.assertEqual(
            (code, missing["status"], missing["eligible"]),
            (3, "model_unavailable", [model]),
        )
        code, approved = resolve(caps, "--approve", model, reviewer="agy", pin=pin)
        self.assertEqual(
            (code, approved["status"], approved["requested_model"], approved["model"]),
            (0, "replaced", pin, model),
        )

    def test_agy_pin_matches_the_host_label_and_thinking_level(self) -> None:
        provider = dict(
            ANTIGRAVITY_DISABLED,
            canRunChildTask=True,
            constraints=[],
            models=[
                {
                    "id": "gemini-4-hydrogen",
                    "label": "Gemini 4 Hydrogen",
                    "options": [
                        {"id": "thought_level", "values": ["low", "high", "xhigh"]}
                    ],
                }
            ],
        )
        pin = "Gemini 4 Hydrogen (High)"
        code, r = resolve({"providers": [provider]}, reviewer="agy", pin=pin)
        self.assertEqual(
            (
                code,
                r["status"],
                r["requested_model"],
                r["model"],
                r["options"],
                r["pin_equivalent"],
            ),
            (
                0,
                "ok",
                pin,
                "gemini-4-hydrogen",
                {"thought_level": "high"},
                True,
            ),
        )
        # A level the host does not offer is not the pin.
        code, r = resolve(
            {"providers": [provider]}, reviewer="agy", pin="Gemini 4 Hydrogen (Max)"
        )
        self.assertEqual((code, r["status"]), (3, "model_unavailable"))
        # A standing replacement approval does not displace a served pin.
        code, r = resolve(
            {"providers": [provider]},
            "--approve",
            "gemini-4-helium",
            reviewer="agy",
            pin=pin,
        )
        self.assertEqual((code, r["status"], r["pin_equivalent"]), (0, "ok", True))

    def test_agy_id_pin_and_label_pin_run_the_same_target(self) -> None:
        for label in ("Gemini 4 Hydrogen", "Gemini Hydrogen"):
            caps = {"providers": [agy_hydrogen(["low", "high"], label=label)]}
            for pin in ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)"):
                with self.subTest(label=label, pin=pin):
                    self.assertEqual(
                        cr.pin_equivalent(caps, "antigravity", None, pin),
                        ("gemini-4-hydrogen", {"thought_level": "high"}, "antigravity"),
                    )

    def test_id_pin_needs_its_model_and_level_and_yields_to_an_exact_id(self) -> None:
        pin = "gemini-4-hydrogen-high"
        exact = agy_hydrogen(["high"])
        exact["models"].append({"id": pin})
        for row in (
            agy_hydrogen(["low"]),
            agy_hydrogen(["high"], id="gemini-5-hydrogen"),
            exact,
        ):
            self.assertIsNone(
                cr.pin_equivalent({"providers": [row]}, "antigravity", None, pin)
            )
        code, r = resolve({"providers": [exact]}, reviewer="agy", pin=pin)
        self.assertEqual((code, r["model"]), (0, pin))
        self.assertNotIn("options", r)

    def test_pin_search_drops_only_a_thinking_level(self) -> None:
        for pin, term in (
            ("gemini-4-hydrogen-high", "gemini-4-hydrogen"),
            ("Gemini 4 Hydrogen (High)", "Gemini 4 Hydrogen"),
            ("gpt-6.1-terra", "gpt-6.1-terra"),
        ):
            self.assertEqual(cr.pin_search(pin), term)

    def test_agy_pin_level_matches_in_any_case_and_keeps_the_hosts_spelling(
        self,
    ) -> None:
        provider = agy_hydrogen(["Low", "High"])
        code, r = resolve(
            {"providers": [provider]}, reviewer="agy", pin="Gemini 4 Hydrogen (High)"
        )
        self.assertEqual((code, r["options"]), (0, {"thought_level": "High"}))

    def test_agy_pin_binds_to_the_account_that_offers_the_level(self) -> None:
        disabled = agy_hydrogen(
            ["high"],
            id="gemini-4-hydrogen-preview",
            providerInstanceId="old",
            canRunChildTask=False,
        )
        low_only = agy_hydrogen(["low"], providerInstanceId="first")
        high = agy_hydrogen(["low", "high"], providerInstanceId="second")
        caps = {"providers": [disabled, low_only, high]}
        code, r = resolve(caps, reviewer="agy", pin="Gemini 4 Hydrogen (High)")
        self.assertEqual(
            (code, r["status"], r["model"], r["provider_instance"]),
            (0, "ok", "gemini-4-hydrogen", "second"),
        )

    def test_capabilities_from_stdin_are_read_once(self) -> None:
        caps = {"providers": [agy_hydrogen(["high"])]}
        argv = ["resolve", "--route", "t3", "--reviewer", "agy"]
        argv += ["--pin", "Gemini 4 Hydrogen (High)", "--capabilities", "-"]
        cr._STDIN.clear()
        try:
            with mock.patch("sys.stdin", io.StringIO(json.dumps(caps))):
                code, r = run(argv)
        finally:
            cr._STDIN.clear()
        self.assertEqual((code, r["model"]), (0, "gemini-4-hydrogen"))

    def test_host_managed_grok_is_skipped_before_review_input_is_sent(self) -> None:
        args = [
            "resolve",
            "--route",
            "editor",
            "--reviewer",
            "grok",
            "--pin",
            "model-v2",
        ]
        for snapshot in (
            None,
            {"instance": "workspace", "runnable": True, "models": ["model-v2"]},
        ):
            code, result = run(args, snapshot)
            self.assertEqual(
                (code, result["status"], result["model"]),
                (3, "provider_unavailable", None),
            )
            self.assertIn("telemetry", result["detail"])

    def test_another_hosts_catalog_drives_the_review(self) -> None:
        args = ["resolve", "--route", "editor", "--reviewer", "codex", "--pin", PIN]
        snapshot = {
            "instance": "workspace-account",
            "runnable": True,
            "models": [REPLACEMENT],
        }
        _, missing = run(args, snapshot)
        self.assertEqual(
            (missing["route"], missing["provider_instance"], missing["eligible"]),
            ("editor", "workspace-account", [REPLACEMENT]),
        )
        code, approved = run(args + ["--approve", REPLACEMENT], snapshot)
        self.assertEqual(
            (code, approved["status"], approved["model"]), (0, "replaced", REPLACEMENT)
        )
        _, unavailable = run(
            args + ["--provider-instance", "another-account"], snapshot
        )
        self.assertEqual(unavailable["status"], "provider_unavailable")
        code, invalid = run(args, dict(snapshot, runnable="false"))
        self.assertEqual(code, 2)
        self.assertIn("boolean runnable", invalid["stderr"])

    def test_policy_is_supplied_by_the_caller(self) -> None:
        from agent_host import Provider, resolve_model

        model = "gpt-5.6-sol"
        provider = Provider("account", (model,), True)
        self.assertEqual(resolve_model(model, [provider])["model"], model)
        _, review = resolve({"providers": [codex([model])]}, pin=model)
        self.assertEqual((review["status"], review["model"]), ("model_refused", None))


class PartialListTests(unittest.TestCase):
    def partial(self, models: list, omitted: Any = 3) -> dict:
        return {"providers": [codex(models, omittedModels=omitted)]}

    def test_search_for_a_hidden_pin_across_accounts_before_binding(self) -> None:
        initial = {
            "providers": [
                codex([REPLACEMENT], providerInstanceId="first"),
                codex([], providerInstanceId="second", omittedModels=1),
            ]
        }
        code, result = resolve(initial, "--approve", REPLACEMENT)
        self.assertEqual((code, result["status"]), (3, "model_unconfirmed"))
        self.assertEqual(
            (result["search"], result.get("provider_instance")), (PIN, None)
        )
        for approval in (REPLACEMENT, PIN):
            _, still_partial = resolve(
                initial, "--searched", PIN, "--approve", approval
            )
            self.assertEqual(
                (still_partial["status"], still_partial["search"]),
                ("model_unconfirmed", None),
            )
        filtered = {
            "providers": [
                codex([], providerInstanceId="first"),
                codex([PIN], providerInstanceId="second"),
            ]
        }
        _, found = resolve(filtered, "--searched", PIN, "--approve", REPLACEMENT)
        self.assertEqual((found["model"], found["provider_instance"]), (PIN, "second"))
        _, bound = resolve(initial, "--provider-instance", "second")
        self.assertEqual((bound["search"], bound["provider_instance"]), (PIN, "second"))

    def test_partial_list_never_proves_absence(self) -> None:
        for omitted in (3, True, ["x"]):
            code, r = resolve(self.partial([REPLACEMENT], omitted))
            self.assertEqual(
                (code, r["status"], r["search"]), (3, "model_unconfirmed", PIN)
            )
            self.assertTrue(r["partial"])

    def test_pin_found_in_a_partial_list_is_still_served(self) -> None:
        self.assertEqual(resolve(self.partial([PIN]))[1]["status"], "ok")

    def test_top_level_omitted_models_counts(self) -> None:
        caps = {"providers": [codex([REPLACEMENT])], "omittedModels": 2}
        self.assertEqual(resolve(caps)[1]["status"], "model_unconfirmed")

    def test_zero_or_empty_omitted_is_complete(self) -> None:
        omitted_values: list = [0, [], False, None]
        for omitted in omitted_values:
            caps = {"providers": [codex([REPLACEMENT], omittedModels=omitted)]}
            self.assertEqual(resolve(caps)[1]["status"], "model_unavailable")

    def test_targeted_search_finds_the_pin(self) -> None:
        _, r = resolve({"providers": [codex([PIN])]}, "--searched", PIN)
        self.assertEqual((r["status"], r["model"]), ("ok", PIN))

    def test_targeted_search_confirms_absence_then_searches_the_replacement(
        self,
    ) -> None:
        _, r = resolve(
            {"providers": [codex([])]}, "--searched", PIN, "--approve", REPLACEMENT
        )
        self.assertEqual((r["status"], r["search"]), ("model_unconfirmed", REPLACEMENT))
        _, r = resolve(
            {"providers": [codex([REPLACEMENT])]},
            "--searched",
            REPLACEMENT,
            "--approve",
            REPLACEMENT,
        )
        self.assertEqual((r["status"], r["model"]), ("replaced", REPLACEMENT))

    def test_missing_replacement_after_its_own_search_is_unavailable(self) -> None:
        _, r = resolve(
            {"providers": [codex([])]},
            "--searched",
            REPLACEMENT,
            "--approve",
            REPLACEMENT,
        )
        self.assertEqual(r["status"], "model_unavailable")

    def test_a_search_that_is_itself_partial_stays_unconfirmed(self) -> None:
        _, r = resolve(self.partial([]), "--searched", PIN)
        self.assertEqual((r["status"], r["search"]), ("model_unconfirmed", None))

    def test_no_approval_after_a_confirmed_miss_is_unavailable(self) -> None:
        _, r = resolve({"providers": [codex([])]}, "--searched", PIN)
        self.assertEqual(r["status"], "model_unavailable")


class CliAndInputTests(unittest.TestCase):
    def test_cli_route_uses_the_pin_unverified(self) -> None:
        code, r = run(
            ["resolve", "--reviewer", "codex", "--pin", PIN, "--route", "cli"]
        )
        self.assertEqual(
            (code, r["status"], r["model"], r["verified"]), (0, "ok", PIN, False)
        )

    def test_cli_route_keeps_a_config_override(self) -> None:
        _, r = run(
            [
                "resolve",
                "--reviewer",
                "copilot",
                "--pin",
                "auto",
                "--route",
                "cli",
                "--override",
                "claude-sonnet-5-5",
            ]
        )
        self.assertEqual(
            (r["requested_model"], r["model"]),
            ("claude-sonnet-5-5", "claude-sonnet-5-5"),
        )

    def test_host_without_catalog_checks_policy_before_attempting_the_pin(self) -> None:
        args = [
            "resolve",
            "--route",
            "editor",
            "--reviewer",
            "codex",
            "--no-catalog",
            "--approve",
            REPLACEMENT,
        ]
        _, refused = run(args + ["--pin", "gpt-5.6-sol"])
        self.assertEqual((refused["status"], refused["model"]), ("model_refused", None))
        _, attempt = run(args + ["--pin", PIN])
        self.assertEqual((attempt["model"], attempt["verified"]), (PIN, False))
        _, rejected = run(args + ["--pin", PIN, "--pin-rejected"])
        self.assertEqual(
            (rejected["status"], rejected["model"]), ("model_unavailable", None)
        )

    def test_t3_route_needs_capabilities(self) -> None:
        code, r = run(["resolve", "--route", "t3", "--reviewer", "codex", "--pin", PIN])
        self.assertEqual(code, 2)
        self.assertIn("--capabilities", r["stderr"])

    def test_unreadable_or_malformed_capabilities_exit_2(self) -> None:
        code, _ = run(
            [
                "resolve",
                "--reviewer",
                "codex",
                "--pin",
                PIN,
                "--capabilities",
                "/nonexistent",
                "--route",
                "t3",
            ]
        )
        self.assertEqual(code, 2)
        code, _ = resolve({"nope": []})
        self.assertEqual(code, 2)


class CountTests(unittest.TestCase):
    def count(self, reviewers: list) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps({"reviewers": reviewers}))
            return run(["count", "--run", str(path)])[1]

    def test_only_reviewers_that_returned_a_review_count(self) -> None:
        r = self.count(
            [
                {"name": "claude", "disposition": "ran"},
                {
                    "name": "codex",
                    "disposition": "skipped",
                    "reason": "model_unavailable",
                },
                {
                    "name": "agy",
                    "disposition": "skipped",
                    "reason": "provider_unavailable",
                },
            ]
        )
        self.assertEqual((r["ran"], r["minimum_met"]), (1, False))
        self.assertEqual(
            [s["reason"] for s in r["skipped"]],
            ["model_unavailable", "provider_unavailable"],
        )

    def test_two_ran_meets_the_minimum(self) -> None:
        r = self.count(
            [{"disposition": "ran"}, {"disposition": "ran"}, {"disposition": "skipped"}]
        )
        self.assertTrue(r["minimum_met"])

    def test_ledger_failure_does_not_change_the_number_of_returned_reviews(
        self,
    ) -> None:
        for bad in ("failed", "timed-out"):
            r = self.count(
                [{"disposition": "ran"}, {"disposition": "ran"}, {"disposition": bad}]
            )
            self.assertEqual((r["failed"], r["minimum_met"]), (1, True))


AGY_PIN = "gemini-4-hydrogen-high"


def agy(models: list, **extra: Any) -> Dict[str, Any]:
    return codex(
        models, providerInstanceId="antigravity", driverKind="antigravity", **extra
    )


def cheap(**models: str) -> Dict[str, Any]:
    """co-review-args.py output for `--non-interactive --reviewer-set cheap-single`."""
    return {
        "interactive": False,
        "flags": {"reviewer_models": models},
        "select": "first-available",
        "reviewers": [
            {"name": "codex", "kind": "builtin"},
            {"name": "agy", "kind": "builtin"},
        ],
    }


AGY_ONLY = {"name": "agy", "kind": "builtin"}

NATIVE = "githubCopilot"
REGISTRY = "acpRegistry_github_copilot"


def copilot(instance: str, enabled: bool = True, **extra: Any) -> Dict[str, Any]:
    """A copilot row as T3 lists it; a disabled one still lists `auto`."""
    row = codex(
        ["auto"],
        providerInstanceId=instance,
        driverKind=NATIVE if instance == NATIVE else "acpRegistry",
        displayName="GitHub Copilot",
        **extra,
    )
    if not enabled:
        row["canRunChildTask"] = False
        row["constraints"] = ["Provider instance is disabled."]
    return row


class SelectTests(unittest.TestCase):
    def select(
        self,
        args: dict,
        caps: Optional[dict] = None,
        *extra: str,
        route: str = "t3",
        files: Optional[Dict[str, Any]] = None,
    ) -> tuple:
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["select", "--route", route, "--args", f"{tmp}/args.json"]
            argv += ["--pin", f"codex={PIN}", "--pin", f"agy={AGY_PIN}"]
            Path(tmp, "args.json").write_text(json.dumps(args))
            for name, body in (files or {}).items():
                Path(tmp, name).write_text(json.dumps(body))
            argv += [a.replace("{tmp}", tmp) for a in extra]
            return run(argv, caps)

    def assert_falls_through(self, codex_provider: dict, status: str) -> None:
        caps = {"providers": [codex_provider, agy([AGY_PIN])]}
        code, r = self.select(cheap(), caps)
        self.assertEqual(code, 0)
        self.assertEqual([s["reviewer"] for s in r["selected"]], ["agy"])
        self.assertEqual(r["skipped"][0]["reviewer"], "codex")
        self.assertEqual(r["skipped"][0]["status"], status)
        self.assertIsNone(r["next"])

    def test_first_served_candidate_is_the_only_one_selected(self) -> None:
        caps = {"providers": [codex([PIN]), agy([AGY_PIN])]}
        code, r = self.select(cheap(), caps)
        self.assertEqual(code, 0)
        self.assertEqual(
            [(s["reviewer"], s["model"]) for s in r["selected"]], [("codex", PIN)]
        )
        self.assertEqual(r["skipped"], [])

    def copilot(self, providers: list, *extra: str, **kw: Any) -> tuple:
        args = dict(cheap(), reviewers=[{"name": "copilot", "kind": "builtin"}])
        code, r = self.select(
            args, {"providers": providers}, "--pin", "copilot=auto", *extra, **kw
        )
        return code, r

    def test_copilot_runs_on_its_one_enabled_provider(self) -> None:
        other = copilot("acpRegistry_gemini_cli")
        for providers, owner in (
            ([copilot(NATIVE), copilot(REGISTRY, False)], NATIVE),
            # The registry row's model list is cut short, as T3 returns it.
            ([copilot(NATIVE, False), copilot(REGISTRY, omittedModels=18)], REGISTRY),
            ([copilot(f"{REGISTRY}_2")], f"{REGISTRY}_2"),
            ([other, copilot(NATIVE)], NATIVE),
        ):
            with self.subTest(owner=owner, rows=len(providers)):
                code, r = self.copilot(providers)
                self.assertEqual((code, r["skipped"]), (0, []))
                (chosen,) = r["selected"]
                self.assertEqual(
                    (chosen["model"], chosen["provider_instance"]), ("auto", owner)
                )

    def test_copilot_without_one_enabled_provider_is_skipped_with_a_list(self) -> None:
        off = "(Provider instance is disabled.)"
        for providers, named in (
            ([copilot(NATIVE), copilot(REGISTRY)], [NATIVE, REGISTRY, "more than one"]),
            (
                [copilot(NATIVE, False), copilot(REGISTRY, False)],
                [f"{NATIVE} {off}", f"{REGISTRY} {off}"],
            ),
            # Every ACP agent shares the driver, so another one is not copilot.
            ([copilot("acpRegistry_gemini_cli")], ["no matching provider"]),
            ([copilot("acpRegistry_github_copilot_helper")], ["no matching provider"]),
        ):
            with self.subTest(named=named):
                code, r = self.copilot(providers)
                self.assertEqual((code, r["selected"], r["next"]), (0, [], None))
                (skip,) = r["skipped"]
                self.assertEqual(skip["status"], "provider_unavailable")
                for text in named:
                    self.assertIn(text, skip["detail"])

    def test_copilot_provider_can_be_named(self) -> None:
        relabelled = "acpRegistry_work_agent"
        rows = [copilot(NATIVE), copilot(REGISTRY), copilot(relabelled)]
        for owner in (NATIVE, REGISTRY, relabelled):
            _, r = self.copilot(rows, "--provider-instance", f"copilot={owner}")
            self.assertEqual(r["selected"][0]["provider_instance"], owner)
        # Naming another agent's provider must not run it as copilot.
        _, r = self.copilot(
            [*rows, codex(["auto"])], "--provider-instance", "copilot=codex"
        )
        self.assertEqual(r["selected"], [])
        self.assertEqual(r["skipped"][0]["status"], "provider_unavailable")

    def test_copilot_model_missing_from_a_cut_listing_is_searched(self) -> None:
        rows = [copilot(NATIVE, False), copilot(REGISTRY, omittedModels=18)]
        code, r = self.copilot(rows, "--pin", "copilot=m1")
        self.assertEqual(
            (code, r["next"]["action"], r["next"]["provider_instance"]),
            (3, "search", REGISTRY),
        )

    def test_provider_unavailable_falls_through(self) -> None:
        self.assert_falls_through(
            codex([PIN], canRunChildTask=False), "provider_unavailable"
        )

    def test_unconfirmed_without_a_search_falls_through(self) -> None:
        caps = {"providers": [codex([], omittedModels=2), agy([AGY_PIN])]}
        code, r = self.select(cheap(), caps, "--searched", f"codex={PIN}")
        self.assertEqual(code, 0)
        self.assertEqual(r["skipped"][0]["status"], "model_unconfirmed")
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_unapproved_missing_pin_falls_through(self) -> None:
        self.assert_falls_through(codex([REPLACEMENT]), "model_unavailable")

    def test_refused_pin_falls_through(self) -> None:
        caps = {"providers": [codex(["gpt-5.6-sol"]), agy([AGY_PIN])]}
        code, r = self.select(cheap(), caps, "--pin", "codex=gpt-5.6-sol")
        self.assertEqual((code, r["skipped"][0]["status"]), (0, "model_refused"))
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_refused_replacement_falls_through(self) -> None:
        caps = {"providers": [codex(["gpt-5.6-sol"]), agy([AGY_PIN])]}
        code, r = self.select(cheap(codex="gpt-5.6-sol"), caps)
        self.assertEqual(r["skipped"][0]["status"], "replacement_refused")
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_approved_replacement_is_selected(self) -> None:
        caps = {"providers": [codex([REPLACEMENT]), agy([AGY_PIN])]}
        code, r = self.select(cheap(codex=REPLACEMENT), caps)
        self.assertEqual(code, 0)
        self.assertEqual(
            [(s["reviewer"], s["status"], s["model"]) for s in r["selected"]],
            [("codex", "replaced", REPLACEMENT)],
        )

    def test_unserved_approved_replacement_falls_through(self) -> None:
        caps = {"providers": [codex(["other"]), agy([AGY_PIN])]}
        code, r = self.select(cheap(codex=REPLACEMENT), caps)
        self.assertEqual(r["skipped"][0]["status"], "model_unavailable")
        self.assertIn(REPLACEMENT, r["skipped"][0]["detail"])
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_none_available_selects_nothing(self) -> None:
        code, r = self.select(cheap(), {"providers": []})
        self.assertEqual((code, r["selected"], r["next"]), (0, [], None))
        self.assertEqual([s["reviewer"] for s in r["skipped"]], ["codex", "agy"])

    def test_partial_listing_asks_for_a_search_before_falling_through(self) -> None:
        caps = {
            "providers": [
                codex([], providerInstanceId="first", omittedModels=2),
                agy([AGY_PIN]),
            ]
        }
        code, r = self.select(cheap(), caps)
        self.assertEqual(code, 3)
        action = r["next"]
        self.assertEqual(
            (action["action"], action["reviewer"], action["model"]),
            ("search", "codex", PIN),
        )
        self.assertEqual(action["provider_instance"], "first")
        self.assertEqual(r["selected"], [])
        # Both accounts serve the pin and the other one is listed first, so
        # only the carried binding selects the account that was searched.
        found = {
            "providers": [
                codex([PIN], providerInstanceId="second"),
                codex([PIN], providerInstanceId="first"),
            ]
        }
        follow_up = [
            "--capabilities",
            "codex={tmp}/found.json",
            "--searched",
            f"codex={PIN}",
        ]
        code, r = self.select(
            cheap(),
            caps,
            *follow_up,
            "--provider-instance",
            f"codex={action['provider_instance']}",
            files={"found.json": found},
        )
        self.assertEqual(
            (code, r["selected"][0]["model"], r["selected"][0]["provider_instance"]),
            (0, PIN, "first"),
        )
        _, unbound = self.select(cheap(), caps, *follow_up, files={"found.json": found})
        self.assertEqual(unbound["selected"][0]["provider_instance"], "second")

    def test_rejected_pin_on_two_accounts_needs_the_rejecting_instance(self) -> None:
        caps = {
            "providers": [
                codex([REPLACEMENT], providerInstanceId="first"),
                codex([PIN, REPLACEMENT], providerInstanceId="second"),
                agy([AGY_PIN]),
            ]
        }
        args = cheap(codex=REPLACEMENT)
        code, r = self.select(args, caps, "--rejected", f"codex={PIN}")
        self.assertEqual(code, 2)
        self.assertIn("--provider-instance", r["stderr"])
        code, r = self.select(
            args,
            caps,
            "--rejected",
            f"codex={PIN}",
            "--provider-instance",
            "codex=second",
        )
        self.assertEqual(
            (code, r["selected"][0]["model"], r["selected"][0]["provider_instance"]),
            (0, REPLACEMENT, "second"),
        )

    def test_rejected_pin_retries_with_an_approved_replacement(self) -> None:
        caps = {"providers": [codex([PIN, REPLACEMENT]), agy([AGY_PIN])]}
        code, r = self.select(
            cheap(codex=REPLACEMENT), caps, "--rejected", f"codex={PIN}"
        )
        self.assertEqual(
            (code, r["selected"][0]["reviewer"], r["selected"][0]["model"]),
            (0, "codex", REPLACEMENT),
        )

    def test_rejected_pin_without_approval_falls_through(self) -> None:
        caps = {"providers": [codex([PIN, REPLACEMENT]), agy([AGY_PIN])]}
        code, r = self.select(cheap(), caps, "--rejected", f"codex={PIN}")
        self.assertEqual(r["skipped"][0]["reviewer"], "codex")
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_pre_start_provider_failure_falls_through(self) -> None:
        caps = {"providers": [codex([PIN]), agy([AGY_PIN])]}
        code, r = self.select(cheap(), caps, "--failed", "codex=provider_unavailable")
        self.assertEqual(code, 0, r)
        self.assertIsNone(r["next"])
        self.assertEqual(
            [(s["reviewer"], s["status"]) for s in r["skipped"]],
            [("codex", "provider_unavailable")],
        )
        self.assertEqual([s["reviewer"] for s in r["selected"]], ["agy"])

    def test_agy_full_and_filtered_catalogs_use_the_same_target(self) -> None:
        args = dict(cheap(), interactive=True, reviewers=[AGY_ONLY])
        partial = {"providers": [agy(["gemini-4-neon"], omittedModels=1)]}
        full = {
            "providers": [
                agy_hydrogen(
                    ["low", "medium", "high", "xhigh"], label="Gemini Hydrogen"
                )
            ]
        }
        code, result = self.select(args, partial)
        action = result["next"]
        self.assertEqual(
            (code, action["action"], action["model"]),
            (3, "search", "gemini-4-hydrogen"),
        )
        code, filtered = self.select(
            args,
            partial,
            "--catalog",
            "{tmp}/initial",
            "--capabilities",
            "agy={tmp}/found",
            "--provider-instance",
            f"agy={action['provider_instance']}",
            "--searched",
            f"agy={action['model']}",
            files={"initial": partial, "found": full},
        )
        self.assertEqual(code, 0)
        for selection in (filtered, self.select(args, full)[1]):
            self.assertIsNone(selection["next"])
            (target,) = selection["selected"]
            self.assertTrue(target["pin_equivalent"])
            self.assertEqual(target["requested_model"], AGY_PIN)
            self.assertEqual(target["model"], "gemini-4-hydrogen")
            self.assertEqual(target["provider_instance"], "antigravity")
            self.assertEqual(target["options"], {"thought_level": "high"})

    def test_agy_label_lookup_does_not_repeat_or_relax_the_pin(self) -> None:
        args = dict(cheap(), interactive=True, reviewers=[AGY_ONLY])
        for provider in (
            agy(["gemini-4-neon"]),
            agy_hydrogen(["low"], label="Gemini Hydrogen"),
            agy_hydrogen(["high"], id="gemini-4-hydrogen-preview"),
            agy_hydrogen(["high"], id="gemini-5-hydrogen", label="Gemini Hydrogen"),
        ):
            code, result = self.select(
                args, {"providers": [provider]}, "--searched", "agy=gemini-4-hydrogen"
            )
            self.assertEqual((code, result["next"]["action"]), (3, "approve"))
            self.assertFalse(result["selected"])
        code, result = self.select(
            args,
            {"providers": [agy([], omittedModels=1)]},
            "--searched",
            "agy=gemini-4-hydrogen",
        )
        self.assertEqual((code, result["next"]), (0, None))
        self.assertEqual(result["skipped"][0]["status"], "model_unconfirmed")

    def test_ambiguous_label_requires_approval(self) -> None:
        label = "Gemini Hydrogen"
        args = dict(
            cheap(),
            interactive=True,
            reviewers=[dict(AGY_ONLY, model=f"{label} (High)")],
        )
        visible = agy_hydrogen(["high"], label=label)
        hidden = dict(agy([], omittedModels=1), providerInstanceId="second")
        partial = {"providers": [visible, hidden]}
        code, result = self.select(args, partial)
        self.assertEqual(code, 3)
        self.assertEqual(
            (result["next"]["action"], result["next"]["model"]), ("search", label)
        )
        self.assertNotIn("provider_instance", result["next"])

        lookup = ("--searched", f"agy={label}")
        code, result = self.select(args, partial, *lookup)
        self.assertEqual((code, result["next"], result["selected"]), (0, None, []))
        self.assertEqual(result["skipped"][0]["status"], "model_unconfirmed")

        other = agy_hydrogen(
            ["high"], label=label, id="gemini-5-hydrogen", providerInstanceId="second"
        )
        code, result = self.select(args, {"providers": [visible, other]}, *lookup)
        self.assertEqual((code, result["next"]["action"]), (3, "approve"))
        self.assertFalse(result["selected"])

        code, result = self.select(args, {"providers": [visible]}, *lookup)
        self.assertEqual(
            (code, result["selected"][0]["model"]), (0, "gemini-4-hydrogen")
        )

    def test_partial_catalog_only_confirms_the_versioned_hydrogen_pin(self) -> None:
        provider = agy_hydrogen(["high"], label="Gemini Hydrogen")
        for caps in (
            {"providers": [dict(provider, omittedModels=1)]},
            {"providers": [provider], "omittedModels": 1},
        ):
            code, result = resolve(caps, reviewer="agy", pin=AGY_PIN)
            self.assertEqual((code, result["model"]), (0, "gemini-4-hydrogen"))
            code, result = resolve(caps, reviewer="agy", pin="Gemini Hydrogen (High)")
            self.assertEqual((code, result["status"]), (3, "model_unconfirmed"))

    def test_ambiguous_label_on_one_account_requires_approval(self) -> None:
        provider = agy_hydrogen(["high"], label="Gemini Hydrogen")
        provider["models"].append(dict(provider["models"][0], id="gemini-5-hydrogen"))
        code, result = resolve(
            {"providers": [provider]}, reviewer="agy", pin="Gemini Hydrogen (High)"
        )
        self.assertEqual((code, result["status"]), (3, "model_unavailable"))

    def test_rejected_id_with_missing_metadata_is_never_its_own_retry(self) -> None:
        original = {"providers": [agy_hydrogen(["high"], label="Gemini Hydrogen")]}
        rejected = "gemini-4-hydrogen"
        other = "gemini-4-neon"
        for models in ([other], [rejected, other]):
            for approval in (other, rejected, None):
                args = dict(cheap(), reviewers=[AGY_ONLY], interactive=True)
                code, result = self.select(
                    args,
                    {"providers": [agy(models)]},
                    "--catalog",
                    "agy={tmp}/original",
                    "--rejected",
                    f"agy={rejected}",
                    "--provider-instance",
                    "agy=antigravity",
                    *(["--approve", f"agy={approval}"] if approval else []),
                    files={"original": original},
                )
                if approval is None:
                    self.assertEqual((code, result["next"]["eligible"]), (3, [other]))
                elif approval == other:
                    self.assertEqual((code, result["selected"][0]["model"]), (0, other))
                else:
                    self.assertFalse(result["selected"])

    def test_rejected_pin_equivalent_retries_once(self) -> None:
        hydrogen = {
            "id": "gemini-4-hydrogen",
            "label": "Gemini 4 Hydrogen",
            "options": [{"id": "thought_level", "values": ["low", "high"]}],
        }
        provider = agy(["gemini-4-helium"])
        provider["models"].insert(0, hydrogen)
        caps = {"providers": [provider]}
        code, r = self.select(dict(cheap(), reviewers=[AGY_ONLY]), caps)
        self.assertEqual(
            (code, r["selected"][0]["model"], r["selected"][0]["pin_equivalent"]),
            (0, "gemini-4-hydrogen", True),
        )
        # The launcher names the host ID it was given: still the pin's one retry.
        args = dict(cheap(agy="gemini-4-helium"), reviewers=[AGY_ONLY])
        code, r = self.select(args, caps, "--rejected", "agy=gemini-4-hydrogen")
        self.assertEqual(
            (code, r["selected"][0]["status"], r["selected"][0]["model"]),
            (0, "replaced", "gemini-4-helium"),
        )

    def test_rejected_retry_falls_through(self) -> None:
        caps = {"providers": [codex([PIN, REPLACEMENT]), agy([AGY_PIN])]}
        code, r = self.select(
            cheap(codex=REPLACEMENT), caps, "--rejected", f"codex={REPLACEMENT}"
        )
        self.assertEqual(r["skipped"][0]["status"], "launch_rejected")
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_host_without_catalog_uses_the_launchers_choices(self) -> None:
        snapshot = {"instance": "ws", "runnable": True, "models": [REPLACEMENT]}
        files = {"launcher.json": snapshot}
        args = cheap(codex=REPLACEMENT)
        code, r = self.select(args, None, "--no-catalog", route="editor")
        self.assertEqual(
            (r["selected"][0]["model"], r["selected"][0]["verified"]), (PIN, False)
        )
        code, r = self.select(
            args,
            None,
            "--no-catalog",
            "--rejected",
            f"codex={PIN}",
            "--capabilities",
            "codex={tmp}/launcher.json",
            route="editor",
            files=files,
        )
        self.assertEqual(
            (r["selected"][0]["reviewer"], r["selected"][0]["model"]),
            ("codex", REPLACEMENT),
        )
        code, r = self.select(
            cheap(), None, "--no-catalog", "--rejected", f"codex={PIN}", route="editor"
        )
        self.assertEqual(r["skipped"][0]["status"], "model_unavailable")
        self.assertEqual(r["selected"][0]["reviewer"], "agy")

    def test_interactive_run_asks_the_operator_to_approve(self) -> None:
        args = dict(cheap(), interactive=True, select="all")
        caps = {"providers": [codex([REPLACEMENT]), agy([AGY_PIN])]}
        code, r = self.select(args, caps)
        self.assertEqual(code, 3)
        self.assertEqual(
            (r["next"]["action"], r["next"]["eligible"]), ("approve", [REPLACEMENT])
        )
        code, r = self.select(args, caps, "--approve", f"codex={REPLACEMENT}")
        self.assertEqual(code, 0)
        self.assertEqual([s["reviewer"] for s in r["selected"]], ["codex", "agy"])

    def test_operator_decline_skips_and_resolves_the_next(self) -> None:
        args = dict(cheap(), interactive=True, select="all")
        caps = {"providers": [codex([REPLACEMENT]), agy([AGY_PIN])]}
        self.assertEqual(self.select(args, caps)[1]["next"]["action"], "approve")
        code, r = self.select(args, caps, "--decline", "codex")
        self.assertEqual((code, r["next"]), (0, None))
        self.assertEqual(
            r["skipped"],
            [
                {
                    "reviewer": "codex",
                    "status": "model_unavailable",
                    "detail": "operator declined the replacement",
                }
            ],
        )
        self.assertEqual([s["reviewer"] for s in r["selected"]], ["agy"])

    def test_operator_approval_is_refused_unattended(self) -> None:
        code, r = self.select(
            cheap(), {"providers": []}, "--approve", f"codex={REPLACEMENT}"
        )
        self.assertEqual(code, 2)
        self.assertIn("--reviewer-model", r["stderr"])

    def test_unmanaged_route_needs_no_resolution(self) -> None:
        code, r = self.select(cheap(), None, route="cli")
        self.assertEqual(code, 0)
        self.assertEqual(
            (r["route_resolution"], r["cli"], r["selected"]),
            (False, ["codex", "agy"], []),
        )

    def test_book_and_custom_reviewers_keep_cli_detection(self) -> None:
        args = {
            "interactive": False,
            "flags": {},
            "select": "all",
            "reviewers": [
                {"name": "codex", "kind": "builtin"},
                {"name": "book", "kind": "builtin"},
                {"name": "mine", "kind": "custom", "command": "mine", "approved": True},
            ],
        }
        code, r = self.select(args, {"providers": [codex([PIN])]})
        self.assertEqual((code, r["cli"]), (0, ["book", "mine"]))
        self.assertEqual([s["reviewer"] for s in r["selected"]], ["codex"])

    def test_config_override_is_the_requested_model(self) -> None:
        args = dict(
            cheap(),
            reviewers=[{"name": "codex", "kind": "builtin", "model": REPLACEMENT}],
        )
        _, r = self.select(args, {"providers": [codex([REPLACEMENT])]})
        self.assertEqual(r["selected"][0]["requested_model"], REPLACEMENT)

    def test_missing_pin_is_a_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "args.json").write_text(json.dumps(cheap()))
            code, r = run(
                ["select", "--route", "t3", "--args", f"{tmp}/args.json"],
                {"providers": []},
            )
        self.assertEqual(code, 2)
        self.assertIn("--pin codex=", r["stderr"])


if __name__ == "__main__":
    unittest.main()
