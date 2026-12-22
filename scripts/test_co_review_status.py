#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-status.py.

Most cases replace the module's run_gh() seam with a recorder, so the API
path, the context and the state are asserted without a network. One case runs
the script as a subprocess with a stub `gh` first on PATH, so the real
subprocess call is exercised too.
"""

import contextlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-status.py"

_spec = importlib.util.spec_from_file_location("co_review_status", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
status_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(status_mod)

REPO = "owner/name"
SHA = "a" * 40
PR_URL = f"https://github.com/{REPO}/pull/42"
OWNERS = status_mod.OWNERS_ENV


def without_owner_list():
    """Patch the owner list out, so the caller's own setting cannot skip a case."""
    env = {k: v for k, v in os.environ.items() if k != OWNERS}
    return mock.patch.dict(os.environ, env, clear=True)


class FakeGh:
    """Records each `gh` call and answers like the statuses endpoint."""

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def run_gh(self, args, stdin=None):
        self.calls.append((args, json.loads(stdin) if stdin else None))
        if self.fail:
            return 1, "", "HTTP 422: Validation Failed\n"
        payload = json.loads(stdin)
        return (
            0,
            json.dumps(
                {
                    "url": f"https://api.github.com/repos/{REPO}/statuses/{SHA}",
                    "state": payload["state"],
                    "context": payload["context"],
                    "target_url": payload.get("target_url"),
                }
            ),
            "",
        )


class StatusCase(unittest.TestCase):
    """Helpers for the in-process cases; holds no tests of its own."""

    def setUp(self):
        patcher = without_owner_list()
        patcher.start()
        self.addCleanup(patcher.stop)

    def use(self, fake):
        orig = status_mod.run_gh
        status_mod.run_gh = fake.run_gh
        self.addCleanup(setattr, status_mod, "run_gh", orig)
        return fake

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = status_mod.main(argv)
        return code, out.getvalue(), err.getvalue()

    def argv(self, state, sha=SHA, **extra):
        args = ["--repo", REPO, "--sha", sha, "--state", state, "--description", "d"]
        for key, value in extra.items():
            args += [f"--{key.replace('_', '-')}", value]
        return args


class StatusTests(StatusCase):
    def test_each_state_posts_the_co_review_context_on_the_sha(self):
        for state in ("pending", "failure"):
            with self.subTest(state=state):
                fake = self.use(FakeGh())
                code, out, _ = self.run_main(self.argv(state, target_url=PR_URL))
                self.assertEqual(code, 0)
                self.assertEqual(len(fake.calls), 1)
                args, payload = fake.calls[0]
                self.assertEqual(args[:3], ["api", "--method", "POST"])
                self.assertEqual(args[3], f"repos/{REPO}/statuses/{SHA}")
                self.assertEqual(payload["context"], "co-review")
                self.assertEqual(payload["state"], state)
                self.assertEqual(payload["target_url"], PR_URL)
                self.assertEqual(out, f"STATUS: {state} sha={SHA[:7]} url={PR_URL}\n")

    def test_without_a_target_url_the_line_names_the_status_api_url(self):
        fake = self.use(FakeGh())
        code, out, _ = self.run_main(self.argv("failure"))
        self.assertEqual(code, 0)
        self.assertNotIn("target_url", fake.calls[0][1])
        self.assertTrue(
            out.endswith(f"url=https://api.github.com/repos/{REPO}/statuses/{SHA}\n"),
            out,
        )

    def test_description_is_one_line_and_within_the_api_limit(self):
        fake = self.use(FakeGh())
        self.run_main(
            [
                "--repo",
                REPO,
                "--sha",
                SHA,
                "--state",
                "failure",
                "--description",
                "two\nlines " + "x" * 300,
            ]
        )
        description = fake.calls[0][1]["description"]
        self.assertNotIn("\n", description)
        self.assertLessEqual(len(description), 140)
        self.assertTrue(description.startswith("two lines "))

    def test_a_bad_sha_exits_2_without_calling_gh(self):
        fake = self.use(FakeGh())
        for bad in ("abc1234", "A" * 40, "g" * 40):
            with self.subTest(bad=bad), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    status_mod.main(self.argv("failure", sha=bad))
                self.assertEqual(cm.exception.code, 2)
        self.assertEqual(fake.calls, [])

    def test_a_repo_without_a_slash_exits_2_without_calling_gh(self):
        fake = self.use(FakeGh())
        argv = [
            "--repo",
            "noslash",
            "--sha",
            SHA,
            "--state",
            "failure",
            "--description",
            "d",
        ]
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                status_mod.main(argv)
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(fake.calls, [])

    def test_a_blank_description_exits_2_without_calling_gh(self):
        fake = self.use(FakeGh())
        argv = [
            "--repo",
            REPO,
            "--sha",
            SHA,
            "--state",
            "failure",
            "--description",
            "   ",
        ]
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                status_mod.main(argv)
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(fake.calls, [])

    def test_an_unknown_state_exits_2_without_calling_gh(self):
        fake = self.use(FakeGh())
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                status_mod.main(self.argv("error"))
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(fake.calls, [])

    def test_explicit_success_is_refused(self):
        fake = self.use(FakeGh())
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                status_mod.main(self.argv("success"))
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(fake.calls, [])

    def test_a_gh_failure_exits_nonzero_with_a_status_error_line(self):
        self.use(FakeGh(fail=True))
        code, out, _ = self.run_main(self.argv("failure"))
        self.assertEqual(code, 1)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertTrue(out.startswith(f"STATUS: error sha={SHA[:7]} reason="), out)
        self.assertIn("Validation Failed", out)
        self.assertNotIn("Traceback", out)


class OwnerListTests(StatusCase):
    def test_an_unset_or_blank_list_posts_everywhere(self):
        for raw in (None, "", " , "):
            with self.subTest(raw=raw):
                env = {} if raw is None else {OWNERS: raw}
                self.assertIsNone(status_mod.owner_skip_reason(REPO, env))

    def test_a_listed_owner_posts_whatever_the_case(self):
        env = {OWNERS: "someone, OWNER"}
        self.assertIsNone(status_mod.owner_skip_reason(REPO, env))

    def test_an_unlisted_owner_is_skipped_without_calling_gh(self):
        fake = self.use(FakeGh())
        with mock.patch.dict(os.environ, {OWNERS: "someone"}):
            code, out, _ = self.run_main(self.argv("pending", target_url=PR_URL))
        self.assertEqual(code, status_mod.SKIPPED)
        self.assertEqual(fake.calls, [])
        self.assertEqual(
            out,
            f"STATUS: skipped sha={SHA[:7]} reason=owner owner is not in {OWNERS}\n",
        )

    def test_a_listed_owner_still_posts(self):
        fake = self.use(FakeGh())
        with mock.patch.dict(os.environ, {OWNERS: "owner"}):
            code, _, _ = self.run_main(self.argv("failure"))
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)


class SubprocessTests(unittest.TestCase):
    """The real `gh` call, against a stub first on PATH."""

    STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$GH_STUB_LOG"
if [ "$1" = pr ] && [ "$2" = view ]; then
    printf '%s\\n' "$GH_STUB_HEAD"
    exit 0
fi
cat >> "$GH_STUB_LOG"
printf '\\n'  >> "$GH_STUB_LOG"
if [ -n "$GH_STUB_FAIL" ]; then echo "HTTP 500" >&2; exit 1; fi
echo '{"url": "https://api.github.com/x", "target_url": null}'
"""

    def run_script(self, *argv, fail=False, current_head=SHA, current_base="main"):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "gh"
            stub.write_text(self.STUB)
            stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
            log = Path(tmp) / "log"
            env = dict(
                {k: v for k, v in os.environ.items() if k != OWNERS},
                PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}",
                GH_STUB_LOG=str(log),
                GH_STUB_HEAD=json.dumps(
                    {"headRefOid": current_head, "baseRefName": current_base}
                ),
            )
            if fail:
                env["GH_STUB_FAIL"] = "1"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), *argv],
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
            return proc, log.read_text() if log.exists() else ""

    def test_posts_through_gh_on_path(self):
        proc, log = self.run_script(
            "--repo", REPO, "--sha", SHA, "--state", "pending", "--description", "d"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"api --method POST repos/{REPO}/statuses/{SHA} --input -", log)
        self.assertIn('"context": "co-review"', log)
        self.assertEqual(
            proc.stdout, f"STATUS: pending sha={SHA[:7]} url=https://api.github.com/x\n"
        )

    def test_saved_plan_gates_normal_terminal_status_publication(self):
        inputs = ROOT / "scripts" / "co-review-record-inputs.py"
        run_id = "2026-12-13T09-00-00Z-1234"
        with tempfile.TemporaryDirectory() as tmp:
            records = Path(tmp)
            metadata = records / "pr.json"
            metadata.write_text(
                json.dumps(
                    {
                        "headRefOid": SHA,
                        "baseRefOid": "b" * 40,
                        "baseRefName": "main",
                        "additions": 10,
                        "deletions": 2,
                        "number": 42,
                    }
                )
            )

            def save(command, *args, expected=0):
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(inputs),
                        command,
                        "--dir",
                        tmp,
                        "--run-id",
                        run_id,
                        *args,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(proc.returncode, expected, proc.stderr)
                return proc

            def reviewer(name, disposition, *extra, expected=0):
                return save(
                    "reviewer",
                    "--name",
                    name,
                    "--disposition",
                    disposition,
                    *extra,
                    expected=expected,
                )

            def publish(sha=SHA, *, current_head=SHA, current_base="main"):
                return self.run_script(
                    "--repo",
                    REPO,
                    "--sha",
                    sha,
                    "--from-run",
                    run_id,
                    "--dir",
                    tmp,
                    "--target-url",
                    PR_URL,
                    current_head=current_head,
                    current_base=current_base,
                )

            save(
                "init",
                "--repo",
                REPO,
                "--head-sha",
                SHA,
                "--pr",
                "42",
                "--metadata",
                str(metadata),
                "--coordinator-model",
                "fixture",
            )
            save("plan", "--reviewer", "claude")
            reviewer("claude", "ran")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('"state": "failure"', writes)
            self.assertIn("1 reviewer ran (need 2)", writes)

            save("plan", "--reviewer", "claude", "--reviewer", "codex", expected=1)
            run_id = "2026-12-13T09-00-00Z-4321"
            save(
                "init",
                "--repo",
                REPO,
                "--head-sha",
                SHA,
                "--pr",
                "42",
                "--metadata",
                str(metadata),
                "--coordinator-model",
                "fixture",
            )
            save(
                "plan",
                "--reviewer",
                "claude",
                "--reviewer",
                "codex",
                "--reviewer",
                "agy",
                "--reviewer",
                "copilot",
                "--reviewer",
                "book",
                "--reviewer",
                "bot:copilot",
            )
            reviewer("claude", "ran")
            reviewer(
                "codex",
                "ran",
                "--route",
                "t3",
                "--ready-at",
                "10",
                "--ready-disposition",
                "ran",
            )
            reviewer("book", "skipped", "--reason", "not installed")
            bot = "bot:copilot-pull-request-reviewer"
            reviewer(bot, "skipped", "--reason", "not requested")
            reviewer(
                "copilot",
                "failed",
                "--reason",
                "not entitled",
                "--failure-class",
                "auth",
            )
            reviewer("agy", "pending", expected=2)
            save("completion", expected=1)
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("agy", proc.stdout)
            self.assertEqual(writes, "")

            reviewer("agy", "failed", "--reason", "stale output")
            self.assertEqual(
                json.loads(save("completion").stdout)["failures"], ["agy failed"]
            )
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn('"state": "failure"', writes)
            self.assertIn("agy failed", writes)

            reviewer("agy", "skipped", "--replace", "--reason", "disabled")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("no reconciler array saved", proc.stdout)
            self.assertEqual(writes, "")

            grades = records / "grades.json"
            grades.write_text("[]")
            save("findings", "--findings", str(grades))
            save("reconciler", "--model", "fixture")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("no labels saved", proc.stdout)
            self.assertEqual(writes, "")

            save("label", "--label", "Reviewer A", "--reviewer", "claude")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("missing blind labels for: codex", proc.stdout)
            self.assertEqual(writes, "")

            save("label", "--label", "Reviewer C", "--human")
            save("label", "--label", "Reviewer D", "--reviewer", "claude")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("missing blind labels for: codex", proc.stdout)
            self.assertEqual(writes, "")

            save("label", "--label", "Reviewer B", "--reviewer", "codex")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn('"state": "success"', writes)
            save("timing", "--reconciled-at", "30")
            finding = {
                "file": "review.py",
                "line": 42,
                "issue": "fixture",
                "sources": ["Reviewer A"],
                "verdict": "high",
                "evidence": "static",
                "recommended_fix": "fix the fixture",
                "rationale": "confirmed at review.py:42",
            }
            grades.write_text(json.dumps([finding]))
            save("findings", "--findings", str(grades), "--replace")
            saved_grades = records / f"{run_id}.inputs" / "findings.json"
            saved_grades.write_text(json.dumps([{**finding, "evidence": "hypothesis"}]))
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("needs reproduced or static evidence", proc.stdout)
            self.assertEqual(writes, "")
            save("findings", "--findings", str(grades), "--replace")

            proc, writes = publish(current_head="c" * 40)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("stale PR head", proc.stdout)
            self.assertIn("pr view 42", writes)
            self.assertNotIn("--method POST", writes)

            proc, writes = publish(current_base="release")
            self.assertEqual(proc.returncode, 1)
            self.assertIn("base branch", proc.stdout)
            self.assertIn("pr view 42", writes)
            self.assertNotIn("--method POST", writes)

            meta = saved_grades.with_name("meta.json")
            pinned = json.loads(meta.read_text())
            meta.write_text(
                json.dumps({k: v for k, v in pinned.items() if k != "base_branch"})
            )
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertIn("no pinned PR base branch", proc.stdout)
            self.assertEqual(writes, "")
            meta.write_text(json.dumps(pinned))

            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertLess(writes.index("pr view 42"), writes.index("--method POST"))
            self.assertIn('"state": "success"', writes)
            self.assertIn("2 reviewers ran", writes)
            self.assertEqual(writes.count("--method POST"), 1)

            reviewer(bot, "timed-out", "--replace", "--reason", "deadline expired")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn('"state": "failure"', writes)
            self.assertIn(f"{bot} timed-out", writes)
            reviewer(bot, "skipped", "--replace", "--reason", "not requested")

            reviewer(
                "agy",
                "timed-out",
                "--replace",
                "--ready-at",
                "20",
                "--ready-disposition",
                "timed-out",
                "--reason",
                "deadline expired",
            )
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn("agy timed-out", writes)

            reviewer("agy", "skipped", "--replace", "--reason", "disabled", expected=1)
            reviewer(
                "agy",
                "ran",
                "--replace",
                "--ready-at",
                "21",
                "--ready-disposition",
                "ran",
            )
            self.assertEqual(
                json.loads(save("completion").stdout),
                {
                    "state": "success",
                    "description": "3 reviewers ran",
                    "ran": ["agy", "claude", "codex"],
                    "skipped": ["book", bot, "copilot"],
                    "failures": [],
                    "reasons": {
                        "book": "not installed",
                        bot: "not requested",
                        "copilot": "not entitled",
                    },
                },
            )
            save("label", "--label", "Reviewer E", "--reviewer", "agy")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn('"state": "success"', writes)
            self.assertIn("3 reviewers ran", writes)

            reviewer(bot, "ran", "--replace")
            save("label", "--label", "Reviewer F", "--reviewer", "bot:copilot")
            mapping = saved_grades.with_name("mapping.json")
            saved_mapping = json.loads(mapping.read_text())
            saved_mapping["Reviewer F"]["name"] = "bot:copilot"
            mapping.write_text(json.dumps(saved_mapping))
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn('"state": "success"', writes)
            self.assertIn("4 reviewers ran", writes)

            reviewer("claude", "skipped", "--replace", "--reason", "unavailable")
            proc, writes = publish()
            self.assertEqual(proc.returncode, 0)
            self.assertIn('"state": "failure"', writes)
            self.assertIn("claude skipped", writes)

            proc, writes = publish("c" * 40)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(writes, "")

            saved = records / f"{run_id}.inputs" / "meta.json"
            payload = json.loads(saved.read_text())
            payload["reviewer_plan"].append(None)
            payload["reviewers"].append({"name": None, "disposition": "ran"})
            saved.write_text(json.dumps(payload))
            save("completion", expected=1)
            proc, writes = publish()
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(writes, "")

    def test_bad_sha_never_reaches_gh(self):
        proc, log = self.run_script(
            "--repo", REPO, "--sha", "abc", "--state", "pending", "--description", "d"
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(log, "")

    def test_gh_failure_is_a_status_error_line(self):
        proc, _ = self.run_script(
            "--repo",
            REPO,
            "--sha",
            SHA,
            "--state",
            "failure",
            "--description",
            "d",
            fail=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.startswith("STATUS: error "), proc.stdout)


if __name__ == "__main__":
    unittest.main()
