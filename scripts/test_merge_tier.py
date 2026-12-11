#!/usr/bin/env python3
"""Hermetic tests for scripts/merge-tier.py: one fixture per tier rule.

Each case writes a policy file and a PR-facts file to a temp directory, runs
main(), and asserts both the tier and the reason text, so a rule that fires for
the wrong reason fails as surely as one that does not fire.
"""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "merge-tier.py"

_spec = importlib.util.spec_from_file_location("merge_tier", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
tier_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tier_mod)

POLICY = """\
# fixture policy
auto:
  - "scripts/**"
  - tests/*.py
always_human:
  - scripts/deploy.sh
size_cap: 50
allowed_types: [chore, test, fix]
repo_rules:
  - prompt-paths-need-releasing-type
"""


def pr(files=None, title="chore(scripts): tidy the helper", body="", labels=()):
    if files is None:
        files = [("scripts/helper.py", 5, 2)]
    return {
        "files": [
            {"path": p, "additions": a, "deletions": d, "status": "modified"}
            for p, a, d in files
        ],
        "title": title,
        "body": body,
        "labels": list(labels),
    }


class TierHarness(unittest.TestCase):
    """Runs merge-tier.py's main() on a fixture policy and PR; no tests."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_tier(self, facts, policy=POLICY, extra=()):
        pr_file = self.tmp / "pr.json"
        pr_file.write_text(json.dumps(facts))
        argv = ["--pr-json", str(pr_file)]
        if policy is not None:
            policy_file = self.tmp / "merge-policy.yml"
            policy_file.write_text(policy)
            argv += ["--policy", str(policy_file)]
        else:
            argv += ["--policy", str(self.tmp / "absent.yml")]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tier_mod.main([*argv, *extra])
        self.assertEqual(code, 0)
        lines = out.getvalue().splitlines()
        result = json.loads(lines[0])
        self.assertEqual(lines[-1], f"TIER: {result['tier']}")
        return result

    def assert_human(self, result, reason):
        self.assertEqual(result["tier"], "human")
        self.assertTrue(
            any(reason in r for r in result["reasons"]),
            f"no reason containing {reason!r} in {result['reasons']}",
        )


class TierTests(TierHarness):
    # --- the auto path ------------------------------------------------------

    def test_a_clean_pr_inside_auto_globs_is_auto(self):
        result = self.run_tier(pr())
        self.assertEqual(result["tier"], "auto")
        self.assertEqual(len(result["reasons"]), 1)
        self.assertIn("all 1 paths match auto", result["reasons"][0])

    def test_single_star_stays_in_one_directory(self):
        self.assertEqual(
            self.run_tier(pr(files=[("tests/a.py", 1, 0)]))["tier"], "auto"
        )
        self.assert_human(
            self.run_tier(pr(files=[("tests/sub/a.py", 1, 0)])),
            "tests/sub/a.py matches no auto glob",
        )

    # --- path rules ---------------------------------------------------------

    def test_a_path_matching_no_auto_glob_is_human(self):
        result = self.run_tier(pr(files=[("scripts/x.py", 1, 0), ("README.md", 1, 0)]))
        self.assert_human(result, "README.md matches no auto glob")

    def test_always_human_beats_auto(self):
        result = self.run_tier(pr(files=[("scripts/deploy.sh", 1, 0)]))
        self.assert_human(result, "scripts/deploy.sh matches always_human")

    def test_the_policy_file_is_always_human(self):
        policy = POLICY.replace(
            '  - "scripts/**"', '  - "scripts/**"\n  - ".github/**"'
        )
        result = self.run_tier(
            pr(files=[(".github/merge-policy.yml", 1, 0)]), policy=policy
        )
        self.assert_human(
            result,
            ".github/merge-policy.yml is part of the landing gate",
        )

    def test_the_tier_script_is_always_human(self):
        result = self.run_tier(pr(files=[("scripts/merge-tier.py", 1, 0)]))
        self.assert_human(result, "scripts/merge-tier.py is part of the landing gate")

    def test_no_changed_files_is_human(self):
        self.assert_human(self.run_tier(pr(files=[])), "no changed files")

    def test_an_empty_auto_list_makes_everything_human(self):
        policy = "allowed_types: [chore]\n"
        self.assert_human(self.run_tier(pr(), policy=policy), "matches no auto glob")

    # --- demotions ----------------------------------------------------------

    def test_bang_title_is_human(self):
        result = self.run_tier(pr(title="chore(scripts)!: drop the old flag"))
        self.assert_human(result, "breaking change: title ends its type with `!`")

    def test_breaking_change_footer_is_human(self):
        result = self.run_tier(pr(body="Tidy.\n\nBREAKING CHANGE: --old is gone"))
        self.assert_human(result, "breaking change: BREAKING CHANGE footer")

    def test_breaking_change_mid_line_is_not_a_footer(self):
        result = self.run_tier(pr(body="This is not a BREAKING CHANGE: no"))
        self.assertEqual(result["tier"], "auto")

    def test_size_over_cap_is_human(self):
        result = self.run_tier(pr(files=[("scripts/a.py", 40, 11)]))
        self.assert_human(result, "size 51 changed lines over size_cap 50")

    def test_size_at_cap_is_auto(self):
        self.assertEqual(
            self.run_tier(pr(files=[("scripts/a.py", 40, 10)]))["tier"], "auto"
        )

    def test_uncapped_additions_leave_test_lines_out_of_size_but_not_deletions(self):
        policy = POLICY + "uncapped_additions:\n  - tests/*.py\n"
        rows = [
            (
                "code at cap, many test lines added",
                [("scripts/a.py", 50, 0), ("tests/t.py", 200, 0)],
                None,
            ),
            (
                "code at cap, one test line removed",
                [("scripts/a.py", 50, 0), ("tests/t.py", 0, 1)],
                "size 51 changed lines over size_cap 50",
            ),
            (
                "code over cap, test lines named",
                [("scripts/a.py", 51, 0), ("tests/t.py", 200, 0)],
                "size 51 changed lines over size_cap 50 (largest: scripts/a.py 51;"
                " 200 added lines in uncapped_additions not counted)",
            ),
            (
                "the two largest counted files are named, uncapped ones left out",
                [
                    ("scripts/a.py", 30, 0),
                    ("scripts/b.py", 20, 5),
                    ("scripts/c.py", 1, 0),
                    ("tests/t.py", 200, 0),
                ],
                "size 56 changed lines over size_cap 50 (largest: scripts/a.py 30,"
                " scripts/b.py 25; 200 added lines in uncapped_additions not counted)",
            ),
        ]
        for label, files, reason in rows:
            with self.subTest(label):
                result = self.run_tier(pr(files=files), policy=policy)
                if reason is None:
                    self.assertEqual(result["tier"], "auto")
                else:
                    self.assert_human(result, reason)

    def test_default_size_cap_is_300(self):
        policy = 'auto:\n  - "scripts/**"\nallowed_types: [chore]\n'
        self.assertEqual(
            self.run_tier(pr(files=[("scripts/a.py", 300, 0)]), policy=policy)["tier"],
            "auto",
        )
        self.assert_human(
            self.run_tier(pr(files=[("scripts/a.py", 301, 0)]), policy=policy),
            "over size_cap 300",
        )

    def test_hold_label_is_human(self):
        self.assert_human(self.run_tier(pr(labels=["merge:hold"])), "label merge:hold")

    def test_agent_land_off_is_human(self):
        result = self.run_tier(pr(), extra=["--agent-land", "off"])
        self.assert_human(result, "AGENT_LAND=off")

    def test_type_outside_allowed_types_is_human(self):
        result = self.run_tier(pr(title="feat(scripts): add a flag"))
        self.assert_human(result, "title type `feat` not in allowed_types")

    def test_unconventional_title_is_human(self):
        self.assert_human(
            self.run_tier(pr(title="Tidy the helper")),
            "title is not a Conventional Commit",
        )

    def test_prompt_path_with_non_releasing_type_trips_the_repo_rule(self):
        policy = POLICY.replace('  - "scripts/**"', '  - "scripts/**"\n  - "skills/**"')
        result = self.run_tier(pr(files=[("skills/x/SKILL.md", 1, 0)]), policy=policy)
        self.assert_human(
            result,
            "repo rule prompt-paths-need-releasing-type: skills/x/SKILL.md changes with non-releasing type `chore`",
        )

    def test_prompt_path_with_releasing_type_passes_the_repo_rule(self):
        policy = POLICY.replace('  - "scripts/**"', '  - "commands/**"')
        result = self.run_tier(
            pr(files=[("commands/x.md", 1, 0)], title="fix(x): word"), policy=policy
        )
        self.assertEqual(result["tier"], "auto")

    def test_every_firing_rule_is_reported(self):
        result = self.run_tier(
            pr(files=[("README.md", 400, 0)], title="feat!: x", labels=["merge:hold"]),
            extra=["--agent-land", "off"],
        )
        self.assertEqual(result["tier"], "human")
        self.assertEqual(len(result["reasons"]), 6, result["reasons"])

    # --- fail closed --------------------------------------------------------

    def test_missing_policy_is_human(self):
        self.assert_human(
            self.run_tier(pr(), policy=None), "policy invalid: cannot read"
        )

    def test_malformed_policy_is_human(self):
        self.assert_human(
            self.run_tier(pr(), policy="auto: scripts/**\n"),
            "policy invalid: line 1: `auto` must be a list",
        )
        self.assert_human(
            self.run_tier(pr(), policy="auto:\n  scripts/**\n"),
            "policy invalid: line 2: unexpected indented line",
        )
        self.assert_human(
            self.run_tier(pr(), policy="size_cap: big\n"),
            "policy invalid: `size_cap` must be a positive integer",
        )

    def test_the_lander_and_its_evidence_reader_are_always_human(self):
        for path in (
            "scripts/land-pr.sh",
            "scripts/land-pr-shadow.sh",
            "scripts/land-pr.py",
            "scripts/co-review-evidence.py",
            "scripts/co-review-stamp.py",
        ):
            self.assert_human(
                self.run_tier(pr(files=[(path, 1, 0)])),
                f"{path} is part of the landing gate",
            )

    def test_consult_bar_is_validated(self):
        result = self.run_tier(pr(), policy=POLICY + "consult_bar: 90\n")
        self.assertEqual(result["tier"], "auto")
        for bad in ("101", "-1", "high", "85.5"):
            self.assert_human(
                self.run_tier(pr(), policy=POLICY + f"consult_bar: {bad}\n"),
                "policy invalid: `consult_bar` must be an integer 0-100",
            )

    def test_evaluate_returns_the_consult_bar_default_85(self):
        pr_file = self.tmp / "pr.json"
        pr_file.write_text(json.dumps(pr()))
        policy_file = self.tmp / "p.yml"
        for text, bar in ((POLICY, 85), (POLICY + "consult_bar: 70\n", 70)):
            policy_file.write_text(text)
            tier, _, policy, _ = tier_mod.evaluate(str(pr_file), str(policy_file), "on")
            self.assertEqual((tier, policy["consult_bar"]), ("auto", bar))

    def test_unknown_key_is_human(self):
        result = self.run_tier(pr(), policy=POLICY + "auto_merge: yes\n")
        self.assert_human(result, "policy invalid: line 11: unknown key `auto_merge`")

    def test_unknown_repo_rule_is_human(self):
        result = self.run_tier(pr(), policy=POLICY + "  - no-such-rule\n")
        self.assert_human(result, "policy invalid: unknown repo rule `no-such-rule`")

    def test_duplicate_key_is_human(self):
        result = self.run_tier(pr(), policy=POLICY + "size_cap: 10\n")
        self.assert_human(result, "policy invalid: line 11: duplicate key `size_cap`")

    def test_malformed_pr_input_is_human(self):
        facts = pr()
        facts["files"][0]["additions"] = "5"
        self.assert_human(self.run_tier(facts), "input invalid")

    def test_a_rename_out_of_always_human_is_human(self):
        facts = pr(files=[("scripts/land.sh", 0, 0)])
        facts["files"][0].update(status="renamed", previous_path="scripts/deploy.sh")
        self.assert_human(
            self.run_tier(facts), "scripts/deploy.sh matches always_human"
        )

    def test_a_rename_of_the_tier_script_is_human(self):
        facts = pr(files=[("scripts/tier.py", 0, 0)])
        facts["files"][0].update(
            status="renamed", previous_path="scripts/merge-tier.py"
        )
        self.assert_human(
            self.run_tier(facts),
            "scripts/merge-tier.py is part of the landing gate",
        )

    def test_a_rename_without_previous_path_is_human(self):
        facts = pr(files=[("scripts/land.sh", 0, 0)])
        facts["files"][0]["status"] = "renamed"
        self.assert_human(
            self.run_tier(facts), "scripts/land.sh is renamed with no previous_path"
        )

    def test_a_file_without_a_known_status_is_human(self):
        for status in (None, "moved"):
            with self.subTest(status=status):
                facts = pr()
                if status is None:
                    del facts["files"][0]["status"]
                else:
                    facts["files"][0]["status"] = status
                self.assert_human(
                    self.run_tier(facts),
                    "input invalid: scripts/helper.py: `status` must be one of",
                )

    def test_graphql_upper_case_status_is_understood(self):
        facts = pr(files=[("scripts/ok.py", 0, 0)])
        facts["files"][0]["status"] = "RENAMED"
        self.assert_human(
            self.run_tier(facts), "scripts/ok.py is renamed with no previous_path"
        )

    def test_a_rename_within_auto_globs_stays_auto(self):
        facts = pr(files=[("scripts/new.py", 0, 0)])
        facts["files"][0].update(status="renamed", previous_path="scripts/old.py")
        self.assertEqual(self.run_tier(facts)["tier"], "auto")

    def test_glob_forms(self):
        table = [
            ("scripts/*.py", "scripts/a.py", True),
            ("scripts/*.py", "scripts/x/a.py", False),
            ("a?.md", "ab.md", True),
            ("a?.md", "a/.md", False),
            ("docs/**", "docs/x/y/z.md", True),
            ("**/README.md", "README.md", True),
            ("**/README.md", "x/y/README.md", True),
            ("**/README.md", "xREADME.md", False),
        ]
        for glob, path, expected in table:
            with self.subTest(glob=glob, path=path):
                self.assertEqual(bool(tier_mod.glob_regex(glob).match(path)), expected)

    def test_inline_comment_is_stripped(self):
        policy = POLICY.replace("  - tests/*.py", "  - tests/*.py  # unit tests")
        self.assertEqual(
            self.run_tier(pr(files=[("tests/a.py", 1, 0)]), policy=policy)["tier"],
            "auto",
        )

    def test_a_copy_of_an_always_human_path_is_human(self):
        facts = pr(files=[("scripts/land-copy.sh", 1, 0)])
        facts["files"][0].update(status="copied", previous_path="scripts/deploy.sh")
        self.assert_human(
            self.run_tier(facts), "scripts/deploy.sh matches always_human"
        )

    def test_unconventional_title_on_a_prompt_path_gives_one_title_reason(self):
        policy = POLICY.replace('  - "scripts/**"', '  - "skills/**"')
        result = self.run_tier(
            pr(files=[("skills/x.md", 1, 0)], title="bad"), policy=policy
        )
        self.assert_human(result, "title is not a Conventional Commit")
        self.assertFalse(
            any("`None`" in r for r in result["reasons"]), result["reasons"]
        )

    def test_pr_json_from_stdin(self):
        policy_file = self.tmp / "p.yml"
        policy_file.write_text(POLICY)
        out = io.StringIO()
        with (
            mock.patch("sys.stdin", io.StringIO(json.dumps(pr()))),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(
                tier_mod.main(["--pr-json", "-", "--policy", str(policy_file)]), 0
            )
        self.assertEqual(out.getvalue().splitlines()[-1], "TIER: auto")

    def test_negative_or_bool_line_counts_are_human(self):
        for bad in (-900, True):
            with self.subTest(bad=bad):
                facts = pr(files=[("scripts/a.py", 1000, 0)])
                facts["files"][0]["deletions"] = bad
                self.assert_human(self.run_tier(facts), "input invalid")

    def test_non_utf8_policy_or_input_is_human(self):
        bad = self.tmp / "bad.bin"
        bad.write_bytes(b"auto: [\xff]\n")
        good_pr = self.tmp / "good.json"
        good_pr.write_text(json.dumps(pr()))
        good_policy = self.tmp / "good.yml"
        good_policy.write_text(POLICY)
        for argv, reason in (
            (
                ["--pr-json", str(good_pr), "--policy", str(bad)],
                "policy invalid: cannot decode",
            ),
            (
                ["--pr-json", str(bad), "--policy", str(good_policy)],
                "input invalid: cannot read PR input",
            ),
        ):
            with self.subTest(reason=reason):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(tier_mod.main(argv), 0)
                self.assert_human(json.loads(out.getvalue().splitlines()[0]), reason)

    def test_missing_required_flag_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                tier_mod.main(["--pr-json", "-"])
        self.assertEqual(cm.exception.code, 2)


class ForecastTests(unittest.TestCase):
    """--forecast tiers a task's expected paths with the path rules alone."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.policy = self.tmp / "merge-policy.yml"
        self.policy.write_text(POLICY)

    def run_forecast(self, task, policy=None):
        task_file = self.tmp / "task.json"
        task_file.write_text(task if isinstance(task, str) else json.dumps(task))
        argv = ["--forecast", str(task_file), "--policy", str(policy or self.policy)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(tier_mod.main(argv), 0)
        lines = out.getvalue().splitlines()
        result = json.loads(lines[0])
        self.assertEqual(lines[-1], f"TIER: {result['tier']}")
        for reason in result["reasons"]:
            self.assertTrue(reason.startswith("forecast: "), reason)
        return result

    def assert_forecast(self, paths, tier, reason):
        result = self.run_forecast({"paths": paths})
        self.assertEqual(result["tier"], tier)
        self.assertTrue(
            any(reason in r for r in result["reasons"]),
            f"no reason containing {reason!r} in {result['reasons']}",
        )

    def test_an_auto_path_is_auto(self):
        self.assert_forecast(["scripts/helper.py"], "auto", "all 1 paths match auto")

    def test_a_prompt_path_is_human(self):
        self.assert_forecast(
            ["skills/task/SKILL.md"],
            "human",
            "skills/task/SKILL.md matches no auto glob",
        )

    def test_a_mix_is_human(self):
        result = self.run_forecast(
            {"paths": ["scripts/helper.py", "scripts/deploy.sh"]}
        )
        self.assertEqual(result["tier"], "human")
        self.assertEqual(
            result["reasons"], ["forecast: scripts/deploy.sh matches always_human"]
        )

    def test_an_empty_path_list_is_human(self):
        self.assert_forecast([], "human", "no paths identified")

    def test_a_landing_gate_path_is_human(self):
        self.assert_forecast(
            ["scripts/merge-tier.py"], "human", "part of the landing gate, always human"
        )

    def test_paths_are_normalized_before_tiering(self):
        for path, tier, reason in (
            (
                "scripts/../skills/x/SKILL.md",
                "human",
                "skills/x/SKILL.md matches no auto glob",
            ),
            (
                "scripts/./merge-tier.py",
                "human",
                "scripts/merge-tier.py is part of the landing gate",
            ),
            ("scripts//deploy.sh", "human", "scripts/deploy.sh matches always_human"),
            ("./scripts/helper.py", "auto", "all 1 paths match auto"),
        ):
            with self.subTest(path=path):
                self.assert_forecast([path], tier, reason)

    def test_paths_outside_the_repo_are_human_under_a_catch_all_policy(self):
        policy = self.tmp / "catch-all.yml"
        policy.write_text('auto:\n  - "**"\n')
        for path, shown in (
            ("../scripts/helper.py", "../scripts/helper.py"),
            ("/scripts/helper.py", "/scripts/helper.py"),
            ("scripts/../..", ".."),
            ("", "."),
        ):
            with self.subTest(path=path):
                result = self.run_forecast({"paths": [path]}, policy)
                self.assertEqual(result["tier"], "human")
                self.assertEqual(
                    result["reasons"],
                    [f"forecast: {shown} is not a repo-relative path"],
                )

    def test_forecast_from_stdin(self):
        out = io.StringIO()
        stdin = io.StringIO(json.dumps({"paths": ["scripts/helper.py"]}))
        with mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out):
            self.assertEqual(
                tier_mod.main(["--forecast", "-", "--policy", str(self.policy)]), 0
            )
        self.assertEqual(out.getvalue().splitlines()[-1], "TIER: auto")

    def test_repo_rules_do_not_run(self):
        # A policy that makes skills/ auto and enables the prompt-path rule still
        # forecasts auto: the rule needs a title type, which a task does not have.
        policy = self.tmp / "skills-auto.yml"
        policy.write_text(
            "auto:\n  - skills/**\nrepo_rules:\n  - prompt-paths-need-releasing-type\n"
        )
        result = self.run_forecast({"paths": ["skills/x/SKILL.md"]}, policy)
        self.assertEqual(result["tier"], "auto")

    def test_bad_input_and_policy_are_human(self):
        for task, policy, reason in (
            ("not json", None, "forecast: input invalid"),
            ({"paths": "scripts/a.py"}, None, "forecast: input invalid"),
            ({"paths": [1]}, None, "forecast: input invalid"),
            (
                {"paths": ["scripts/a.py"]},
                self.tmp / "absent.yml",
                "forecast: policy invalid",
            ),
        ):
            with self.subTest(task=task, policy=policy):
                result = self.run_forecast(task, policy)
                self.assertEqual(result["tier"], "human")
                self.assertTrue(
                    result["reasons"][0].startswith(reason), result["reasons"]
                )

    def test_forecast_and_pr_json_are_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                tier_mod.main(
                    ["--forecast", "-", "--pr-json", "-", "--policy", str(self.policy)]
                )
        self.assertEqual(cm.exception.code, 2)


# PR #1888's two registry changes, cut down to the lines around its hunks: it
# rewords a comment and registers one new module in typecheck.sh, and rewords a
# comment and runs one new test file in test-co-review-trial.sh.
TYPECHECK_BASE = """\
#!/usr/bin/env bash
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STRICT_FILES=(scripts/research-spike.py)

# co-review-trial/waits.py, its wait replay, co-review-trial/costs.py, its
# cost outcomes, and co-review-trial/sensitivity.py, its secondary outcomes
# and robustness checks, the same way,
CONSUMER_FILES=(
  scripts/co-review-trial/costs.py
  scripts/co-review-trial/sensitivity.py
  scripts/co-review-snapshot.py
)
EXCLUDED_FROM_TYPECHECK=(
  skills/analysis-pipeline/example/*.py
)
rc=0
python3 "$ROOT/scripts/tier-coverage.py" || rc=1
uvx mypy --strict "${STRICT_FILES[@]}" || rc=1
uvx mypy --check-untyped-defs "${CONSUMER_FILES[@]}" || rc=1
exit "$rc"
"""
TYPECHECK_1888 = TYPECHECK_BASE.replace(
    """\
# cost outcomes, and co-review-trial/sensitivity.py, its secondary outcomes
# and robustness checks, the same way,
""",
    """\
# cost outcomes, co-review-trial/sensitivity.py, its secondary outcomes
# and robustness checks, and co-review-trial/descriptive.py, its grader noise
# and overlap of high findings, the same way,
""",
).replace(
    "  scripts/co-review-trial/sensitivity.py\n",
    "  scripts/co-review-trial/sensitivity.py\n  scripts/co-review-trial/descriptive.py\n",
)
RUNNER_BASE = """\
#!/usr/bin/env bash
# scripts/test_co_review_trial_waits.py, the wait replay in
# co-review-trial/waits.py, and scripts/test_co_review_trial_sensitivity.py,
# the secondary outcomes and robustness checks in
# co-review-trial/sensitivity.py.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
rc=0
python3 "$ROOT/scripts/test_co_review_trial_records.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_sensitivity.py" || rc=1
exit "$rc"
"""
RUNNER_1888 = RUNNER_BASE.replace(
    """\
# co-review-trial/waits.py, and scripts/test_co_review_trial_sensitivity.py,
# the secondary outcomes and robustness checks in
# co-review-trial/sensitivity.py.
""",
    """\
# co-review-trial/waits.py, scripts/test_co_review_trial_sensitivity.py,
# the secondary outcomes and robustness checks in
# co-review-trial/sensitivity.py, and
# scripts/test_co_review_trial_descriptive.py, the grader noise and overlap of
# high findings in co-review-trial/descriptive.py.
""",
).replace(
    'exit "$rc"',
    'python3 "$ROOT/scripts/test_co_review_trial_descriptive.py" || rc=1\nexit "$rc"',
)
ADDITIVE_POLICY = (
    POLICY
    + """\
additive_only:
  - scripts/typecheck.sh
  - scripts/test-co-review-trial.sh
uncapped_additions:
  - scripts/test_*.py
"""
)
TYPECHECK = "scripts/typecheck.sh"
RUNNER = "scripts/test-co-review-trial.sh"


def registry_file(path, base, head, status="modified"):
    return {
        "path": path,
        "additions": 4,
        "deletions": 2,
        "status": status,
        "base_text": base,
        "head_text": head,
    }


class AdditiveOnlyTests(TierHarness):
    """additive_only: a registry may gain entries and keep its tier; losing
    one, or any change to its code, is human, and each says why."""

    def run_registry(self, head, path=TYPECHECK, base=None, policy=ADDITIVE_POLICY):
        if base is None:
            base = TYPECHECK_BASE if path == TYPECHECK else RUNNER_BASE
        facts = pr(files=[])
        facts["files"] = [registry_file(path, base, head)]
        return self.run_tier(facts, policy=policy)

    def test_1888_registers_a_module_and_a_test_and_stays_auto(self):
        facts = pr(files=[("scripts/co-review-trial/descriptive.py", 20, 0)])
        facts["files"] += [
            registry_file(TYPECHECK, TYPECHECK_BASE, TYPECHECK_1888),
            registry_file(RUNNER, RUNNER_BASE, RUNNER_1888),
            {
                "path": "scripts/test_co_review_trial_descriptive.py",
                "additions": 314,
                "deletions": 0,
                "status": "added",
            },
        ]
        result = self.run_tier(facts, policy=ADDITIVE_POLICY)
        self.assertEqual(result["tier"], "auto", result["reasons"])
        self.assertEqual(
            result["notes"],
            [
                f"{TYPECHECK} only adds entries: 1 entry"
                " (scripts/co-review-trial/descriptive.py) added to CONSUMER_FILES",
                f"{RUNNER} only adds entries: 1 entry"
                " (scripts/test_co_review_trial_descriptive.py) added to test"
                " invocations",
            ],
        )

    def test_the_allowance_is_reported_when_another_rule_holds(self):
        facts = pr(files=[("scripts/big.py", 400, 0)])
        facts["files"].append(registry_file(TYPECHECK, TYPECHECK_BASE, TYPECHECK_1888))
        result = self.run_tier(facts, policy=ADDITIVE_POLICY)
        self.assert_human(result, "size 406 changed lines over size_cap 50")
        self.assertFalse(any(f"{TYPECHECK}:" in r for r in result["reasons"]))
        self.assertEqual(len(result["notes"]), 1)

    def test_removing_an_entry_is_human_and_names_it(self):
        head = TYPECHECK_BASE.replace("  scripts/co-review-trial/sensitivity.py\n", "")
        result = self.run_registry(head)
        self.assertEqual(
            result["reasons"],
            [
                f"{TYPECHECK}: 1 entry (scripts/co-review-trial/sensitivity.py)"
                " removed from CONSUMER_FILES"
            ],
        )
        self.assertEqual(result["notes"], [])

    def test_unregistering_a_test_is_human(self):
        head = RUNNER_BASE.replace(
            'python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1\n', ""
        )
        self.assert_human(
            self.run_registry(head, path=RUNNER),
            f"{RUNNER}: 1 entry (scripts/test_co_review_trial_waits.py) removed"
            " from test invocations",
        )

    def test_moving_an_entry_to_another_list_is_a_removal(self):
        head = TYPECHECK_BASE.replace(
            "STRICT_FILES=(scripts/research-spike.py)",
            "STRICT_FILES=(scripts/research-spike.py scripts/co-review-snapshot.py)",
        ).replace("  scripts/co-review-snapshot.py\n", "")
        self.assert_human(
            self.run_registry(head),
            "1 entry (scripts/co-review-snapshot.py) removed from CONSUMER_FILES",
        )

    def test_growing_an_exemption_list_is_human(self):
        head = TYPECHECK_BASE.replace(
            "  skills/analysis-pipeline/example/*.py\n",
            "  skills/analysis-pipeline/example/*.py\n  scripts/co-review-route.py\n",
        )
        self.assert_human(
            self.run_registry(head),
            f"{TYPECHECK}: 1 entry (scripts/co-review-route.py) added to"
            " EXCLUDED_FROM_TYPECHECK, a list that exempts paths from a check",
        )

    def test_many_removed_entries_are_sampled(self):
        head = TYPECHECK_BASE.replace(
            "  scripts/co-review-trial/costs.py\n"
            "  scripts/co-review-trial/sensitivity.py\n"
            "  scripts/co-review-snapshot.py\n",
            "",
        ).replace("STRICT_FILES=(scripts/research-spike.py)", "STRICT_FILES=()")
        base = TYPECHECK_BASE.replace(
            "  scripts/co-review-snapshot.py\n",
            "  scripts/co-review-snapshot.py\n  scripts/a.py\n",
        )
        result = self.run_registry(head, base=base)
        self.assertIn(
            f"{TYPECHECK}: 4 entries (scripts/a.py, scripts/co-review-snapshot.py,"
            " scripts/co-review-trial/costs.py, +1 more)"
            " removed from CONSUMER_FILES",
            result["reasons"],
        )
        self.assertIn(
            f"{TYPECHECK}: 1 entry (scripts/research-spike.py) removed from STRICT_FILES",
            result["reasons"],
        )

    def test_code_outside_the_lists_is_human_and_quoted(self):
        cases = (
            (
                "an early exit",
                TYPECHECK_BASE.replace("rc=0\n", "rc=0\nexit 0\n"),
                "1 line of code outside its entry lists changed (first: `+ exit 0`)",
            ),
            (
                "a flag smuggled into a file list",
                TYPECHECK_BASE.replace(
                    "  scripts/co-review-snapshot.py\n",
                    "  scripts/co-review-snapshot.py\n  --ignore-missing-imports\n",
                ),
                "(first: `+ --ignore-missing-imports`)",
            ),
            (
                "a command substitution in a file list",
                TYPECHECK_BASE.replace(
                    "  scripts/co-review-snapshot.py\n",
                    "  scripts/co-review-snapshot.py\n  $(touch x)\n",
                ),
                "(first: `+ $(touch x)`)",
            ),
            (
                "a check's flags changed",
                TYPECHECK_BASE.replace("mypy --strict", "mypy"),
                "1 line of code outside its entry lists changed (first:"
                ' `uvx mypy --strict "${STRICT_FILES[@]}" || rc=1` became'
                ' `uvx mypy "${STRICT_FILES[@]}" || rc=1`)',
            ),
        )
        for label, head, reason in cases:
            with self.subTest(label):
                self.assert_human(self.run_registry(head), f"{TYPECHECK}: ")
                self.assert_human(self.run_registry(head), reason)

    def test_a_test_run_moved_past_the_exit_is_human(self):
        line = 'python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1\n'
        head = RUNNER_BASE.replace(line, "").replace(
            'exit "$rc"\n', f'exit "$rc"\n{line}'
        )
        self.assert_human(
            self.run_registry(head, path=RUNNER),
            "1 line of code outside its entry lists changed",
        )

    def test_an_exec_run_is_code_not_an_entry(self):
        head = RUNNER_BASE.replace(
            "rc=0\n",
            'rc=0\nexec python3 "$ROOT/scripts/test_co_review_trial_waits.py"\n',
        )
        self.assert_human(self.run_registry(head, path=RUNNER), "of code outside")

    def test_a_comment_only_change_is_allowed(self):
        head = TYPECHECK_BASE.replace("the same way,", "the same way, as before,")
        result = self.run_registry(head)
        self.assertEqual(result["tier"], "auto")
        self.assertEqual(
            result["notes"], [f"{TYPECHECK} changes only comments or blank lines"]
        )

    def test_a_registry_without_its_text_is_human(self):
        facts = pr(files=[(TYPECHECK, 1, 0)])
        self.assert_human(
            self.run_tier(facts, policy=ADDITIVE_POLICY),
            f"{TYPECHECK} is additive_only, but its text at the merge base and head"
            " was not supplied",
        )

    def test_a_registry_may_only_be_modified(self):
        for status in ("added", "removed", "renamed"):
            with self.subTest(status=status):
                f = registry_file(TYPECHECK, TYPECHECK_BASE, TYPECHECK_1888, status)
                if status == "renamed":
                    f["path"], f["previous_path"] = "scripts/tc.sh", TYPECHECK
                facts = pr(files=[])
                facts["files"] = [f]
                self.assert_human(
                    self.run_tier(facts, policy=ADDITIVE_POLICY),
                    f"is {status}; an additive_only file may only be modified",
                )

    def test_always_human_beats_additive_only(self):
        policy = ADDITIVE_POLICY.replace(
            "  - scripts/deploy.sh\n",
            "  - scripts/deploy.sh\n  - scripts/typecheck.sh\n",
        )
        result = self.run_registry(TYPECHECK_1888, policy=policy)
        self.assert_human(result, f"{TYPECHECK} matches always_human")
        self.assertEqual(result["notes"], [])

    def test_a_registry_outside_auto_still_needs_an_auto_glob(self):
        policy = ADDITIVE_POLICY.replace(
            "  - scripts/test-co-review-trial.sh\n",
            "  - scripts/test-co-review-trial.sh\n  - tools/registry.sh\n",
        )
        result = self.run_registry(
            TYPECHECK_1888,
            path="tools/registry.sh",
            base=TYPECHECK_BASE,
            policy=policy,
        )
        self.assertEqual(result["reasons"], ["tools/registry.sh matches no auto glob"])
        # The registry itself was read and judged additive; only the path holds.
        self.assertEqual(len(result["notes"]), 1, result)

    def test_a_brace_expansion_is_code_not_an_entry(self):
        head = TYPECHECK_BASE.replace(
            "  scripts/co-review-snapshot.py\n",
            "  scripts/co-review-snapshot.py\n  {--ignore-missing-imports,scripts/a.py}\n",
        )
        self.assert_human(
            self.run_registry(head), "1 line of code outside its entry lists changed"
        )

    def test_an_indexed_member_is_code_not_an_entry(self):
        # `[0]=x` replaces the first member, so it removes one, not adds one.
        head = TYPECHECK_BASE.replace(
            "  scripts/co-review-snapshot.py\n",
            "  scripts/co-review-snapshot.py\n  [0]=scripts/x.py\n",
        )
        self.assert_human(
            self.run_registry(head), "1 line of code outside its entry lists changed"
        )

    def test_a_comment_that_splits_a_continued_command_is_code(self):
        base = TYPECHECK_BASE.replace(
            'uvx mypy --strict "${STRICT_FILES[@]}" || rc=1',
            'uvx mypy --strict \\\n  "${STRICT_FILES[@]}" || rc=1',
        )
        head = base.replace("--strict \\\n", "--strict \\\n# split\n")
        self.assert_human(self.run_registry(head, base=base), "`+ # split`")
        head = base.replace("--strict \\\n", "--strict \\\n\n")
        self.assert_human(self.run_registry(head, base=base), "`+ <blank>`")

    def test_a_line_continued_from_a_prefix_is_code(self):
        # `FOO=1 \` applies to the line after it, so a test inserted there
        # takes the prefix from the test that had it.
        prefixed = (
            'FOO=1 \\\npython3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1'
        )
        base = RUNNER_BASE.replace(
            'python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1', prefixed
        )
        head = base.replace(
            "FOO=1 \\\n", 'FOO=1 \\\npython3 "$ROOT/scripts/test_new.py" || rc=1\n'
        )
        self.assert_human(self.run_registry(head, path=RUNNER, base=base), "of code")
        array_base = TYPECHECK_BASE.replace(
            "STRICT_FILES=(scripts/research-spike.py)",
            "X=1 \\\nSTRICT_FILES=(scripts/research-spike.py)",
        )
        array_head = array_base.replace("research-spike.py)", "research-spike.py b.py)")
        self.assert_human(self.run_registry(array_head, base=array_base), "of code")

    def test_a_carriage_return_does_not_hide_a_removal(self):
        run = 'python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1'
        for sep in ("\r", "\v", "\f", "\x85", "\u2028"):
            with self.subTest(sep=repr(sep)):
                head = RUNNER_BASE.replace(run, f"# {sep}{run}")
                self.assert_human(self.run_registry(head, path=RUNNER), "of code")

    def test_a_test_put_in_front_of_a_run_is_code(self):
        # Each line before the run passes something on to the run's first
        # test: a gate, a prefix, a pipe. A new first test would take it over.
        first = 'python3 "$ROOT/scripts/test_co_review_trial_records.py" || rc=1'
        new = 'python3 "$ROOT/scripts/test_new.py" || rc=1\n'
        for before in ("true &&", "printf x |", "X=\x01 \\", "FOO=1\\\n# x \\"):
            with self.subTest(before=before):
                base = RUNNER_BASE.replace(first, f"{before}\n{first}")
                head = base.replace(f"{before}\n", f"{before}\n{new}")
                self.assert_human(
                    self.run_registry(head, path=RUNNER, base=base), "of code"
                )

    def test_appending_to_a_run_after_a_gate_stays_additive(self):
        last = 'python3 "$ROOT/scripts/test_co_review_trial_sensitivity.py" || rc=1'
        base = RUNNER_BASE.replace("rc=0\n", "rc=0\ntrue &&\n")
        head = base.replace(
            last, last + '\npython3 "$ROOT/scripts/test_new.py" || rc=1'
        )
        self.assertEqual(
            self.run_registry(head, path=RUNNER, base=base)["tier"], "auto"
        )

    def test_an_array_ends_its_entries_at_any_other_line(self):
        for closing in ("  scripts/a.py \\\n)", "  scripts/a.py)"):
            with self.subTest(closing=closing):
                base = TYPECHECK_BASE.replace(
                    "  scripts/co-review-snapshot.py\n)",
                    "  scripts/co-review-snapshot.py\n" + closing,
                )
                head = base.replace(closing, closing + "\nexit 0")
                self.assert_human(self.run_registry(head, base=base), "of code")

    def test_whitespace_inside_a_code_line_counts(self):
        base = TYPECHECK_BASE.replace("rc=0\n", 'rc=0\ngrep -q "a  b" x\n')
        head = base.replace('"a  b"', '"a b"')
        self.assert_human(self.run_registry(head, base=base), "became")

    def test_whitespace_that_changes_a_continuation_counts(self):
        cont = 'uvx mypy --strict \\\n  "${STRICT_FILES[@]}" || rc=1'
        base = TYPECHECK_BASE.replace(
            'uvx mypy --strict "${STRICT_FILES[@]}" || rc=1', cont
        )
        # `\ ` with a space after it continues nothing in bash.
        head = base.replace("--strict \\\n", "--strict \\ \n")
        self.assert_human(self.run_registry(head, base=base), "whitespace in")
        # The indent of a continued line is inside the joined command.
        joined = base.replace("--strict \\\n", "--strict\\\n")
        unindented = joined.replace('\n  "${STRICT', '\n"${STRICT')
        self.assert_human(self.run_registry(unindented, base=joined), "whitespace in")

    def test_a_heredoc_split_by_a_continuation_is_still_one(self):
        base = RUNNER_BASE.replace("rc=0\n", "rc=0\ncat <\\\n<EOF\nx\nEOF\n")
        head = base.replace(
            'exit "$rc"', 'python3 "$ROOT/scripts/test_new.py" || rc=1\nexit "$rc"'
        )
        self.assert_human(self.run_registry(head, path=RUNNER, base=base), "of code")

    def test_a_file_with_a_heredoc_is_all_code(self):
        base = RUNNER_BASE.replace("rc=0\n", "rc=0\ncat <<EOF\n# not a comment\nEOF\n")
        head = base.replace(
            'exit "$rc"', 'python3 "$ROOT/scripts/test_new.py" || rc=1\nexit "$rc"'
        )
        self.assert_human(self.run_registry(head, path=RUNNER, base=base), "of code")

    def test_every_exemption_word_marks_a_list(self):
        for word in (
            "EXEMPT",
            "OMIT",
            "EXCEPT",
            "WAIVE",
            "SUPPRESS",
            "BYPASS",
            "KNOWN_FAIL",
        ):
            with self.subTest(word=word):
                name = f"{word}_FILES"
                base = TYPECHECK_BASE.replace("EXCLUDED_FROM_TYPECHECK", name)
                head = base.replace(
                    "  skills/analysis-pipeline/example/*.py\n",
                    "  skills/analysis-pipeline/example/*.py\n  scripts/x.py\n",
                )
                self.assert_human(
                    self.run_registry(head, base=base),
                    f"added to {name}, a list that exempts",
                )

    def test_a_comment_ending_in_a_backslash_continues_nothing(self):
        base = TYPECHECK_1888.replace(
            "# co-review-trial/waits.py", "# note \\\n# co-review-trial/waits.py"
        )
        head = base.replace(
            "# co-review-trial/waits.py", "# co-review-trial/waits.py, reworded"
        )
        self.assertEqual(self.run_registry(head, base=base)["tier"], "auto")

    def test_a_changed_shebang_is_code(self):
        head = TYPECHECK_1888.replace("#!/usr/bin/env bash", "#!/bin/true", 1)
        self.assert_human(
            self.run_registry(head),
            "`#!/usr/bin/env bash` became `#!/bin/true`",
        )

    def test_a_lower_case_exemption_list_is_still_one(self):
        base = TYPECHECK_BASE.replace("EXCLUDED_FROM_TYPECHECK", "excluded_files")
        head = base.replace(
            "  skills/analysis-pipeline/example/*.py\n",
            "  skills/analysis-pipeline/example/*.py\n  scripts/x.py\n",
        )
        self.assert_human(
            self.run_registry(head, base=base),
            "added to excluded_files, a list that exempts",
        )

    def test_moving_a_test_between_run_blocks_is_human(self):
        base = RUNNER_BASE.replace(
            'exit "$rc"',
            'exit "$rc"\npython3 "$ROOT/scripts/test_never_run.py" || rc=1',
        )
        head = base.replace(
            'python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1\n', ""
        ).replace(
            'python3 "$ROOT/scripts/test_never_run.py" || rc=1',
            'python3 "$ROOT/scripts/test_never_run.py" || rc=1\n'
            'python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1',
        )
        self.assert_human(
            self.run_registry(head, path=RUNNER, base=base),
            f"{RUNNER}: 1 entry (scripts/test_co_review_trial_waits.py) removed"
            " from test invocations",
        )

    def test_texts_must_be_strings(self):
        facts = pr(files=[])
        facts["files"] = [registry_file(TYPECHECK, 1, TYPECHECK_1888)]
        self.assert_human(self.run_tier(facts, policy=ADDITIVE_POLICY), "input invalid")


class RepoPolicyTests(unittest.TestCase):
    """This repo's own .github/merge-policy.yml parses and tiers as designed."""

    def setUp(self):
        self.policy = tier_mod.load_policy(ROOT / ".github" / "merge-policy.yml")

    def tier(self, path, title="fix(scripts): handle the empty case"):
        return tier_mod.classify(pr([(path, 10, 2)], title=title), self.policy, "on")[0]

    def test_scripts_and_tests_are_auto(self):
        self.assertEqual(self.tier("scripts/research-spike.py"), "auto")
        self.assertEqual(self.tier("test/branch-remove.bats", "test: cover it"), "auto")

    def test_prompt_text_docs_and_gate_are_human(self):
        for path in (
            "skills/co-review/SKILL.md",
            "commands/handlers/assets/gh-issue-claim.py",
            "dev_docs/releasing.md",
            ".github/workflows/ci.yml",
            ".claude-plugin/plugin.json",
            "scripts/land-pr.py",
            "scripts/check.sh",
            "scripts/lint-shell.sh",
            "README.md",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.tier(path), "human")

    def test_typecheck_sh_registers_additively(self):
        facts = pr([], title="feat(scripts): add a module")
        facts["files"] = [registry_file(TYPECHECK, TYPECHECK_BASE, TYPECHECK_1888)]
        tier, reasons, notes = tier_mod.classify(facts, self.policy, "on")
        self.assertEqual(tier, "auto", reasons)
        self.assertEqual(len(notes), 1)
        facts["files"] = [registry_file(TYPECHECK, TYPECHECK_1888, TYPECHECK_BASE)]
        self.assertEqual(tier_mod.classify(facts, self.policy, "on")[0], "human")

    def test_the_test_runner_registers_additively(self):
        facts = pr([], title="feat(scripts): add a test")
        facts["files"] = [registry_file(RUNNER, RUNNER_BASE, RUNNER_1888)]
        tier, reasons, notes = tier_mod.classify(facts, self.policy, "on")
        self.assertEqual(tier, "auto", reasons)
        self.assertEqual(len(notes), 1)
        facts["files"] = [registry_file(RUNNER, RUNNER_1888, RUNNER_BASE)]
        self.assertEqual(tier_mod.classify(facts, self.policy, "on")[0], "human")

    def test_dated_records_are_auto_and_live_docs_human(self):
        for path, want in (
            ("dev_docs/research/2026-12-01-x.md", "auto"),
            ("dev_docs/decisions/2026-12-01-x.md", "auto"),
            ("dev_docs/README.md", "human"),
            ("dev_docs/designs/2026-12-01-x.md", "human"),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.tier(path, "docs: record it"), want)

    def test_added_test_lines_stay_out_of_size_cap(self):
        for path, want in (
            ("scripts/test_x.py", "auto"),
            ("scripts/test-x.sh", "auto"),
            ("scripts/task-dashboard/fixtures/x.json", "auto"),
            ("test/x.bats", "auto"),
            ("scripts/x.py", "human"),
        ):
            with self.subTest(path=path):
                files = [("scripts/a.py", 10, 0), (path, 400, 0)]
                self.assertEqual(
                    tier_mod.classify(pr(files), self.policy, "on")[0], want
                )

    def test_forecast_splits_a_skills_task_from_a_scripts_task(self):
        self.assertEqual(
            tier_mod.forecast(["skills/task/SKILL.md"], self.policy)[0], "human"
        )
        self.assertEqual(
            tier_mod.forecast(["scripts/task-scan.py"], self.policy)[0], "auto"
        )


if __name__ == "__main__":
    unittest.main()
