"""Exercise PR guard phases with fixture GitHub responses and a real Git tree."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "guard", Path(__file__).with_name("coreview-pr-guard.py")
)
assert SPEC and SPEC.loader
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
SKILL_DIR = Path(__file__).resolve().parents[1] / "skills" / "co-review"


class GuardTests(unittest.TestCase):
    def git(self, *args):
        return guard.read("git", *args).strip()

    def setUp(self):
        git_env = patch.dict(
            os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        )
        git_env.start()
        self.addCleanup(git_env.stop)
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG_COUNT"):
            os.environ.pop(key, None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = Path.cwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        self.git("init", "-b", "topic")
        self.git("config", "user.email", "example@example.com")
        self.git("config", "user.name", "Test User")
        self.git("remote", "add", "origin", "git@github.com:bestdan/demo.git")
        Path("tracked").write_text("before\n")
        self.git("add", "tracked")
        self.git("commit", "-m", "reviewed")
        self.head = self.git("rev-parse", "HEAD")
        self.base = "a" * 40
        self.pr = {
            "state": "OPEN",
            "headRefOid": self.head,
            "baseRefOid": self.base,
            "baseRefName": "release",
            "headRefName": "topic",
            "author": {"login": "bestdan-bot"},
            "headRepository": {"nameWithOwner": "bestdan/demo"},
        }
        self.viewer = "bestdan-bot"
        self.repo = "bestdan/demo"
        self.defaults = {"bestdan/demo": "trunk", "bestdan-bot/demo": "fork-main"}
        self.queries = []

    def run_guard(
        self,
        phase,
        *extra,
        mode="default",
        reason=None,
        missing_pin=None,
        invalid=False,
    ):
        real_read = guard.read

        def fixture(*command):
            if command[0] != "gh":
                return real_read(*command)
            self.queries.append(command)
            if command[1] == "api":
                return self.viewer
            if command[1:3] == ("repo", "view"):
                name = self.defaults.get(command[3])
                return json.dumps(
                    {"defaultBranchRef": {"name": name} if name else None}
                )
            self.assertEqual(
                command[1:7], ("pr", "view", "23", "--repo", self.repo, "--json")
            )
            return json.dumps({k: self.pr.get(k) for k in command[7].split(",")})

        output = io.StringIO()
        args = [
            phase,
            "--mode",
            mode,
            "--head",
            self.head,
            "--repo",
            self.repo,
            "--pr",
            "23",
            "--branch",
            "topic",
            *extra,
        ]
        if mode != "local" and missing_pin != "branch" and "--base-branch" not in extra:
            args += ["--base-branch", "release"]
        if (
            mode != "local"
            and missing_pin != "sha"
            and phase in ("prepare", "dispatch")
        ):
            args += ["--base", self.base]
        with (
            patch.object(guard, "read", side_effect=fixture),
            contextlib.redirect_stdout(output),
        ):
            if missing_pin or invalid:
                with (
                    self.assertRaises(SystemExit) as raised,
                    contextlib.redirect_stderr(output),
                ):
                    guard.main(args)
                self.assertEqual(raised.exception.code, 2)
                return output.getvalue()
            self.assertEqual(
                guard.main(args), int(reason is not None), output.getvalue()
            )
        if reason:
            # The whole output: a blocked check never prints a push command.
            self.assertEqual(
                output.getvalue(), f"PRCHECK: blocked phase={phase} reason={reason}\n"
            )
        return output.getvalue()

    def test_missing_upstream_uses_unique_matching_push_remote(self):
        self.git("remote", "rename", "origin", "publish")
        self.git("remote", "add", "other", "git@github.com:someone/demo.git")
        plan = self.run_guard("fix")
        self.assertIn('"remote": "publish"', plan)
        self.assertIn('"ref": "refs/heads/topic"', plan)
        self.git("remote", "add", "mirror", "https://github.com/bestdan/demo")
        self.run_guard("fix", reason="ambiguous-head-remote")
        self.run_guard("fix", "--remote", "publish")

    def test_upstream_must_match_branch_and_head_repository(self):
        self.git("remote", "add", "fork", "git@github.com:bestdan-bot/demo.git")
        self.git("config", "branch.topic.remote", "fork")
        self.git("config", "branch.topic.merge", "refs/heads/topic")
        self.run_guard("fix", reason="wrong-head-remote")
        self.pr["headRepository"] = {"nameWithOwner": "bestdan-bot/demo"}
        self.assertIn('"remote": "fork"', self.run_guard("fix"))
        self.run_guard("fix", "--remote", "origin", reason="wrong-upstream")
        self.git("config", "branch.topic.merge", "refs/heads/another")
        self.run_guard("fix", reason="wrong-upstream")

    def test_detached_default_and_unknown_are_refused_before_edit(self):
        self.git("switch", "--detach")
        self.run_guard("fix", reason="detached-head")
        self.run_guard("fix", mode="local", reason="detached-head")
        self.git("switch", "topic")
        self.defaults["bestdan/demo"] = "topic"
        self.run_guard("fix", reason="default-branch")
        self.run_guard("fix", mode="local", reason="default-branch")
        self.defaults["bestdan/demo"] = "invalid branch"
        self.run_guard("fix", reason="unknown-default-branch")
        del self.defaults["bestdan/demo"]
        self.run_guard("fix", reason="unknown-default-branch")

    def test_local_push_rechecks_pinned_destination_and_commit(self):
        plan = self.run_guard("fix", mode="local")
        self.assertIn('"remote": "origin"', plan)
        self.assertNotIn("git push", plan)
        self.git("commit", "--allow-empty", "-m", "fix")
        fix = self.git("rev-parse", "HEAD")
        options = ("--remote", "origin", "--fix-commit", fix)
        Path("unrelated").write_text("keep local\n")
        check, command = self.run_guard("push", *options, mode="local").splitlines()
        self.assertIn(f'"head": "{fix}"', check)
        self.assertEqual(
            command, f"git push --no-follow-tags -- origin {fix}:refs/heads/topic"
        )
        self.defaults["bestdan/demo"] = "topic"
        self.run_guard("push", *options, mode="local", reason="default-branch")
        self.git(
            "remote", "set-url", "--push", "origin", "git@github.com:elsewhere/demo"
        )
        self.run_guard("push", *options, mode="local", reason="wrong-head-remote")

    def test_explicit_pr_lease_rejects_remote_rewind_in_bare_fixture(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        bare = Path(temp.name)
        self.git("init", "--bare", str(bare))
        self.git("push", str(bare), "HEAD:refs/heads/topic")
        self.git("commit", "--allow-empty", "-m", "review fix")
        fix = self.git("rev-parse", "HEAD")
        check, command = self.run_guard("push", "--fix-commit", fix).splitlines()
        self.assertEqual(
            check,
            'PRCHECK: ok phase=push {"remote": "origin", "repo": "bestdan/demo", '
            f'"ref": "refs/heads/topic", "head": "{fix}"}}',
        )
        self.assertEqual(
            command,
            "git push --no-follow-tags "
            f"--force-with-lease=refs/heads/topic:{self.head} "
            f"-- origin {fix}:refs/heads/topic",
        )
        # Run the printed line as is, with the checked remote now a local fixture.
        self.git("remote", "set-url", "--push", "origin", str(bare))
        ref = "refs/heads/topic"
        self.git("push", str(bare), f":{ref}")
        with self.assertRaises(subprocess.CalledProcessError) as raised:
            guard.read("sh", "-c", command)
        self.assertIn("stale info", raised.exception.stderr)
        self.git("push", str(bare), f"{self.head}:{ref}")
        guard.read("sh", "-c", command)
        self.assertEqual(self.git("--git-dir", str(bare), "rev-parse", ref), fix)

    def test_printed_push_quotes_shell_characters_in_the_branch(self):
        branch = "odd$HOME;'x"
        self.git("switch", "-c", branch)
        self.git("commit", "--allow-empty", "-m", "fix")
        fix = self.git("rev-parse", "HEAD")
        options = ("--branch", branch, "--remote", "origin", "--fix-commit", fix)
        command = self.run_guard("push", *options, mode="local").splitlines()[1]
        self.assertEqual(
            guard.read("sh", "-c", f"printf '%s\\n' {command}").splitlines()[-1],
            f"{fix}:refs/heads/{branch}",
        )

    def test_clean_own_pr_and_owner_bot_pair(self):
        self.run_guard("prepare")
        self.run_guard("dispatch")
        self.viewer = "bestdan"
        self.run_guard("fix")
        self.pr["author"] = {"login": "bestdan"}
        self.viewer = "bestdan-bot"
        self.run_guard("dispatch")

    def test_dependabot_review_requires_same_repo_and_its_operator(self):
        self.pr["author"] = {"login": "app/dependabot", "is_bot": True}
        self.run_guard("dispatch")
        self.viewer = "bestdan"
        self.run_guard("publish")
        self.viewer = "unrelated"
        self.run_guard("publish", reason="foreign-author")
        self.viewer = "bestdan-bot"
        self.pr["headRepository"] = {"nameWithOwner": "bestdan/fork"}
        self.run_guard("prepare", reason="foreign-head-repo")
        self.repo = "another/demo"
        self.pr["headRepository"] = {"nameWithOwner": self.repo}
        self.run_guard("prepare", reason="foreign-author")
        self.viewer = "another"
        self.run_guard("prepare")

    def test_bot_name_alone_does_not_grant_review_access(self):
        for author in (
            {"login": "app/dependabot"},
            {"login": "app/dependabot", "is_bot": False},
            {"login": "app/dependabot", "is_bot": "true"},
            {"login": "app/other", "is_bot": True},
        ):
            with self.subTest(author=author):
                self.pr["author"] = author
                self.run_guard("prepare", reason="unknown-owner")
        self.pr["author"] = {"login": "dependabot", "is_bot": False}
        self.run_guard("prepare", reason="foreign-author")

    def test_actions_review_never_produces_a_push_target(self):
        self.pr.update(
            author={"login": "app/github-actions", "is_bot": True},
            url="https://github.com/bestdan/demo/pull/23",
        )
        self.run_guard("prepare", reason="unknown-owner")
        self.run_guard("fix", reason="unknown-owner")
        self.run_guard("prepare", mode="github-actions")
        self.git("switch", "--detach")
        self.assertEqual(
            self.run_guard("dispatch", mode="github-actions"),
            "PRCHECK: ok phase=dispatch\n",
        )
        self.viewer = "bestdan"
        self.run_guard("publish", "--base", self.base, mode="github-actions")
        self.run_guard("publish", mode="github-actions", missing_pin="sha")
        for phase in ("fix", "push", "base-target"):
            with self.subTest(phase=phase):
                self.run_guard(
                    phase,
                    "--base",
                    self.base,
                    "--fix-commit",
                    "d" * 40,
                    mode="github-actions",
                    invalid=True,
                )

    def test_actions_publication_rechecks_identity_and_both_tips(self):
        self.pr.update(
            author={"login": "app/github-actions", "is_bot": True},
            url="https://github.com/bestdan/demo/pull/23",
        )
        for key, value, reason in (
            ("author", {"login": "app/github-actions"}, "unknown-owner"),
            (
                "author",
                {"login": "app/github-actions", "is_bot": "true"},
                "unknown-owner",
            ),
            (
                "author",
                {"login": "app/github-actions-fake", "is_bot": True},
                "unknown-owner",
            ),
            ("author", {"login": "app/dependabot", "is_bot": True}, "unknown-owner"),
            ("author", {"login": "bestdan-bot"}, "unknown-owner"),
            ("headRepository", None, "unknown-head-repo"),
            ("headRepository", {"nameWithOwner": "bestdan/fork"}, "foreign-head-repo"),
            ("url", "https://github.com/other/demo/pull/23", "unexpected-pr"),
            ("headRefName", "other", "unexpected-head-branch"),
            ("headRefOid", "c" * 40, "head-moved"),
            ("baseRefOid", "d" * 40, "base-moved"),
            ("baseRefName", "other", "base-branch-moved"),
            ("state", "CLOSED", "closed"),
            ("state", "MERGED", "merged"),
        ):
            with self.subTest(key=key, value=value), patch.dict(self.pr, {key: value}):
                self.run_guard(
                    "publish", "--base", self.base, mode="github-actions", reason=reason
                )
        self.viewer = "unrelated"
        self.run_guard(
            "publish",
            "--base",
            self.base,
            mode="github-actions",
            reason="foreign-author",
        )

    def test_foreign_and_unknown_metadata(self):
        self.pr["author"] = {"login": "somebody-else"}
        self.run_guard("prepare", reason="foreign-author")
        self.pr["author"] = None
        self.run_guard("dispatch", reason="unknown-owner")
        self.pr["state"] = None
        self.run_guard("dispatch", reason="unknown-state")
        self.pr["state"] = "OPEN"
        self.pr["headRefOid"] = None
        self.run_guard("dispatch", reason="unknown-head")

    def test_foreign_head_and_wrong_checkout(self):
        self.pr["headRepository"] = {"nameWithOwner": "fork/demo"}
        self.run_guard("prepare", reason="foreign-head-repo")
        self.pr["headRepository"] = {"nameWithOwner": "bestdan/demo"}
        self.git("switch", "-c", "unrelated")
        self.run_guard("dispatch", reason="wrong-branch")

    def test_own_fork_requires_matching_checkout_remote(self):
        self.pr["headRepository"] = {"nameWithOwner": "bestdan-bot/demo"}
        self.run_guard("prepare")
        self.run_guard("dispatch", reason="wrong-head-remote")
        self.git("remote", "set-url", "origin", "git@github.com:bestdan-bot/demo.git")
        self.run_guard("dispatch")
        self.run_guard("fix")

    def test_base_target_resolves_fetch_remote_separately_from_fork_push(self):
        fix = "d" * 40
        args = ("--base-branch", "release", "--fix-commit", fix)
        self.pr["headRepository"] = {"nameWithOwner": "bestdan-bot/demo"}
        self.git("remote", "set-url", "origin", "git@github.com:bestdan-bot/demo.git")
        self.run_guard("base-target", *args, reason="missing-base-remote")
        self.git("remote", "add", "upstream", "git@github.com:bestdan/demo.git")
        self.git(
            "remote",
            "set-url",
            "--push",
            "upstream",
            "git@github.com:elsewhere/demo.git",
        )
        self.assertIn("base-remote=upstream\n", self.run_guard("base-target", *args))
        self.pr.update(state="MERGED", headRefOid=fix)
        self.assertIn("base-remote=upstream\n", self.run_guard("base-target", *args))
        self.git("remote", "add", "mirror", "https://github.com/bestdan/demo")
        self.run_guard("base-target", *args, reason="ambiguous-base-remote")

    def test_base_target_blocks_retargeting_and_unrelated_head(self):
        args = ("--base-branch", "release", "--fix-commit", "d" * 40)
        self.pr["baseRefName"] = "main"
        self.run_guard("base-target", *args, reason="base-branch-moved")
        self.pr.update(baseRefName="release", headRefOid="e" * 40)
        self.run_guard("base-target", *args, reason="head-moved")

    def test_dirty_and_local_mode(self):
        Path("untracked").write_text("other session\n")
        self.run_guard("dispatch", reason="dirty-checkout")
        Path("untracked").unlink()
        Path("tracked").write_text("my edits\n")
        self.git("add", "tracked")
        self.run_guard("fix", reason="dirty-checkout")
        self.run_guard("fix", "--with-edits")
        self.queries.clear()
        self.run_guard("dispatch", mode="local")
        self.assertFalse(self.queries)

    def test_read_only_and_explicit_post(self):
        Path("untracked").touch()
        self.pr["author"] = None
        self.run_guard("dispatch", mode="post")
        self.run_guard("publish", mode="post")
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                self.pr["state"] = state
                self.run_guard("prepare", reason=state.lower())
                self.run_guard("fix", reason=state.lower())
                self.run_guard("publish", mode="post", reason=state.lower())
                self.run_guard("dispatch", mode="read-only")

    def test_remote_head_and_base_drift(self):
        self.pr["baseRefOid"] = "b" * 40
        self.run_guard("dispatch", reason="base-moved")
        self.pr["headRefOid"] = "c" * 40
        for phase, options in (
            ("prepare", ()),
            ("dispatch", ()),
            ("fix", ()),
            ("push", ("--fix-commit", self.head, "--remote", "origin")),
        ):
            with self.subTest(phase=phase):
                self.run_guard(phase, *options, reason="head-moved")
        self.run_guard("publish", mode="post", reason="head-moved")

    def test_retarget_and_missing_base_branch_block_each_pr_phase(self):
        fix = ("--fix-commit", "d" * 40)
        phases = (
            ("prepare", "default", ()),
            ("dispatch", "default", ()),
            ("dispatch", "post", ()),
            ("dispatch", "read-only", ()),
            ("fix", "default", ()),
            ("push", "default", fix),
            ("publish", "post", ()),
            ("publish", "default", ()),
            ("base-target", "default", fix),
        )
        for phase, mode, options in phases:
            with self.subTest(phase=phase, mode=mode):
                self.pr["baseRefName"] = "main"
                self.run_guard(phase, *options, mode=mode, reason="base-branch-moved")
                self.pr.pop("baseRefName")
                self.run_guard(phase, *options, mode=mode, reason="unknown-base-branch")
                self.assertIn(
                    "require --base-branch",
                    self.run_guard(phase, *options, mode=mode, missing_pin="branch"),
                )

    def test_base_tip_is_pinned_early_and_can_advance_later(self):
        for phase in ("prepare", "dispatch"):
            with self.subTest(phase=phase):
                self.pr.pop("baseRefOid", None)
                self.run_guard(phase, reason="unknown-base")
                self.assertIn(
                    "requires a full --base SHA",
                    self.run_guard(phase, missing_pin="sha"),
                )
                self.pr["baseRefOid"] = "b" * 40
                self.run_guard(phase, reason="base-moved")
        self.run_guard("fix")
        self.run_guard("publish", mode="post")
        self.git("commit", "--allow-empty", "-m", "review fixes")
        fix = self.git("rev-parse", "HEAD")
        self.run_guard("push", "--fix-commit", fix)
        self.run_guard("base-target", "--fix-commit", fix)

    def test_default_publication_uses_live_fix_head_without_checkout_check(self):
        self.run_guard("publish")
        self.pr["baseRefOid"] = "b" * 40
        self.run_guard("publish")
        self.git("commit", "--allow-empty", "-m", "review fixes")
        fix = self.git("rev-parse", "HEAD")
        self.pr["headRefOid"] = fix
        self.run_guard("publish", "--head", fix)
        self.pr["baseRefName"] = "main"
        self.run_guard("publish", "--head", fix, reason="base-branch-moved")

    def test_push_allows_only_the_intended_fix_commit(self):
        self.git("commit", "--allow-empty", "-m", "review fixes")
        fix = self.git("rev-parse", "HEAD")
        options = ("--fix-commit", fix, "--remote", "origin")
        self.run_guard("fix", reason="checkout-head-moved")
        self.run_guard("push", *options)
        self.pr["state"] = "MERGED"
        self.defaults.clear()
        self.run_guard("push", *options, reason="merged")
        self.pr["state"] = "OPEN"
        self.git(
            "remote", "set-url", "--push", "origin", "git@github.com:foreign/demo.git"
        )
        self.run_guard("push", *options, reason="wrong-head-remote")
        self.git("commit", "--allow-empty", "-m", "unrelated")
        self.run_guard("push", *options, reason="unexpected-fix-commit")
        self.run_guard(
            "push",
            "--fix-commit",
            self.git("rev-parse", "HEAD"),
            "--remote",
            "origin",
            reason="unexpected-fix-commit",
        )

    def test_unreadable_metadata_fails_closed(self):
        with patch.object(
            guard, "read", side_effect=subprocess.TimeoutExpired("gh", 30)
        ):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = guard.main(
                    [
                        "prepare",
                        "--mode",
                        "default",
                        "--pr",
                        "23",
                        "--repo",
                        "bestdan/demo",
                        "--head",
                        self.head,
                        "--base-branch",
                        "release",
                        "--base",
                        self.base,
                    ]
                )
        self.assertEqual(code, 1)
        self.assertIn("reason=read-failed", output.getvalue())


class SkillGuardTests(unittest.TestCase):
    def test_step_three_saves_only_successful_nonempty_pr_diff(self):
        steps = (SKILL_DIR / "references" / "written-steps.md").read_text()
        self.assertRegex(
            steps,
            r"Save `gh pr diff <n> --repo <owner>/<name>` to an absolute file in a "
            r"fresh private temp directory for this run\. On failure or empty output, "
            r"discard the file and stop\.",
        )

    def test_scope_rechecks_even_without_reviewers_and_scores_saved_diff(self):
        steps = (SKILL_DIR / "references" / "written-steps.md").read_text()
        scope = re.search(r"(?ms)^### Step 6: .*?(?=^### )", steps)
        self.assertIsNotNone(scope)
        assert scope is not None
        self.assertRegex(
            scope.group(),
            r"dispatch` with the pinned head and base after the bot wait, "
            r"even if step 5 launched nobody, and stop on failure\.",
        )
        self.assertIn(
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pr-complexity.py"', scope.group()
        )
        complexity = (SKILL_DIR / "references" / "complexity.md").read_text()
        self.assertIn('--diff-file "<step-3-saved-diff>"', complexity)
        self.assertNotIn("gh pr diff", complexity)

    def test_post_push_reversal_overrides_recommendation_before_evidence(self):
        skill = (SKILL_DIR / "SKILL.md").read_text()
        step = re.search(
            r"(?ms)^12\. \*\*Commit .*?(?=^\*\*`--post` disposition)", skill
        )
        self.assertIsNotNone(step)
        assert step is not None
        self.assertIn(
            "In an attended default or `github-actions` round, ask whether to proceed with publication",
            step.group(),
        )
        self.assertIn(
            "wait for the reply before finishing evidence or carrying status",
            step.group(),
        )
        self.assertIn(
            "In local or unattended runs, record the recommendation in the summary without asking",
            step.group(),
        )
        self.assertRegex(
            step.group(),
            r"If the user declines publication, end with the chat summary and skip "
            r"final evidence, re-stamping, carry and shadow landing(?s:.*)"
            r"Finish the driver's round(?s:.*)`--declined`",
        )
        self.assertRegex(
            step.group(),
            r"overturns a decided item after push and before publishing evidence, "
            r"record the deferred reversal, set the recommendation to "
            r"`another round` before finishing evidence, and skip carry",
        )


if __name__ == "__main__":
    unittest.main()
