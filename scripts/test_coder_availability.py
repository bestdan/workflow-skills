#!/usr/bin/env python3
"""Hermetic tests for commands/handlers/assets/coder-availability.py.

The probe is a fake script that counts its runs, so nothing reaches a real
coder CLI or the network. The load-bearing properties:

- a linked worktree with no cache (every /deliver-task run) gets probed and
  the cache written, and the next call trusts it without probing again;
- the probe replaces only `availability:`, keeping the file's other keys;
- the legacy scalar shape (`codex: available`) is re-probed, not trusted;
- `--non-interactive` ignores age but still probes an absent cache;
- a failed probe exits 1 and leaves the file as it was;
- the cache ends up git-ignored even from a linked worktree, whose own
  info/exclude git never reads.
"""

from __future__ import annotations

import contextlib
import datetime
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ASSET = (
    Path(__file__).resolve().parents[1]
    / "commands"
    / "handlers"
    / "assets"
    / "coder-availability.py"
)
_spec = importlib.util.spec_from_file_location("coder_availability", ASSET)
assert _spec is not None and _spec.loader is not None, f"cannot load {ASSET}"
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)

TODAY = "2026-12-11"
PROBE_BLOCK = f"""availability:
  probed_at: {TODAY}
  opus:
    models: []
  codex:
    installed: true
    default_model: gpt-6.1-sol
    auth: chatgpt
  agy:
    installed: false
    logged_in: false
"""
GOOD_OLD_BLOCK = PROBE_BLOCK.replace(TODAY, "2026-10-01")
LEGACY_BLOCK = """availability:
  probed_at: 2026-12-01
  opus: available
  codex: available   # on PATH; auth not probed
  agy: absent
  devin: absent
"""

GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        env=GIT_ENV,
    )


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name).resolve()
        self.main = base / "repo"
        self.main.mkdir()
        git(self.main, "init", "-q", "-b", "main")
        git(self.main, "config", "user.email", "t@example.com")
        git(self.main, "config", "user.name", "t")
        (self.main / "README").write_text("x\n")
        git(self.main, "add", "README")
        git(self.main, "commit", "-q", "-m", "init")
        self.wt = base / "wt"
        git(self.main, "worktree", "add", "-q", "-b", "task", str(self.wt))
        self.count = base / "probe-count"
        self.probe = base / "probe.sh"
        self.set_probe(PROBE_BLOCK)
        self._env = os.environ.copy()
        os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)
        self._tmp.cleanup()

    def set_probe(self, output: str, status: int = 0) -> None:
        self.probe.write_text(
            "#!/usr/bin/env bash\n"
            f'echo x >> "{self.count}"\n'
            f"cat <<'EOF'\n{output}EOF\n"
            f"exit {status}\n"
        )

    def probes(self) -> int:
        return len(self.count.read_text().splitlines()) if self.count.exists() else 0

    def cache(self, root: Path) -> Path:
        return root / "dev_docs" / "orchestrate-coders" / ".coders.yml"

    def run_cli(self, root: Path, *extra: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = ca.main(
                [
                    "--root",
                    str(root),
                    "--probe",
                    str(self.probe),
                    "--today",
                    TODAY,
                    *extra,
                ]
            )
        return code, out.getvalue().strip()


class MissingCache(Fixture):
    def test_fresh_worktree_is_probed_then_trusted(self) -> None:
        code, line = self.run_cli(self.wt, "--non-interactive")
        self.assertEqual(code, 0)
        self.assertIn("probed reason=absent", line)
        self.assertEqual(self.cache(self.wt).read_text(), PROBE_BLOCK)

        code, line = self.run_cli(self.wt, "--non-interactive")
        self.assertEqual(code, 0)
        self.assertIn("cached path=", line)
        self.assertIn(f"probed_at={TODAY}", line)
        self.assertEqual(self.probes(), 1)

    def test_cache_is_ignored_from_a_linked_worktree(self) -> None:
        self.run_cli(self.wt)
        proc = subprocess.run(
            ["git", "-C", str(self.wt), "status", "--porcelain"],
            capture_output=True,
            text=True,
            env=GIT_ENV,
            check=True,
        )
        self.assertEqual(proc.stdout, "")

    def test_file_without_block_keeps_its_keys(self) -> None:
        path = self.cache(self.wt)
        path.parent.mkdir(parents=True)
        path.write_text("default_coder: opus:claude-sonnet-5\n")
        code, line = self.run_cli(self.wt)
        self.assertEqual(code, 0)
        self.assertIn("reason=absent", line)
        text = path.read_text()
        self.assertTrue(text.startswith("default_coder: opus:claude-sonnet-5\n"))
        self.assertIn(PROBE_BLOCK, text)


class ExistingCache(Fixture):
    def write(self, text: str) -> Path:
        path = self.cache(self.wt)
        path.parent.mkdir(parents=True)
        path.write_text(text)
        return path

    def test_legacy_scalar_shape_is_reprobed(self) -> None:
        self.write(LEGACY_BLOCK)
        code, line = self.run_cli(self.wt, "--non-interactive")
        self.assertEqual(code, 0)
        self.assertIn("reason=malformed", line)
        self.assertEqual(self.probes(), 1)

    def test_stale_block_probed_only_when_interactive(self) -> None:
        self.write(GOOD_OLD_BLOCK)
        code, line = self.run_cli(self.wt, "--non-interactive")
        self.assertIn("cached", line)
        self.assertEqual(self.probes(), 0)
        code, line = self.run_cli(self.wt)
        self.assertIn("reason=stale", line)
        self.assertEqual(self.probes(), 1)

    def test_refresh_replaces_block_and_keeps_other_keys(self) -> None:
        path = self.write(
            "default_coder: codex:gpt-5.6-sol\n\n"
            + GOOD_OLD_BLOCK
            + "\ncoders:\n  cao-codex:\n    command: cao {SPEC}\n"
        )
        code, line = self.run_cli(self.wt, "--refresh", "--non-interactive")
        self.assertEqual(code, 0)
        self.assertIn("reason=refresh", line)
        self.assertEqual(
            path.read_text(),
            "default_coder: codex:gpt-5.6-sol\n\n"
            + PROBE_BLOCK
            + "\ncoders:\n  cao-codex:\n    command: cao {SPEC}\n",
        )

    def test_failed_probe_leaves_file_alone(self) -> None:
        path = self.write(LEGACY_BLOCK)
        self.set_probe("not yaml\n", status=0)
        code, line = self.run_cli(self.wt)
        self.assertEqual(code, 1)
        self.assertIn("error reason=probe-failed", line)
        self.assertEqual(path.read_text(), LEGACY_BLOCK)

    def test_incomplete_probe_output_is_rejected(self) -> None:
        path = self.write(GOOD_OLD_BLOCK)
        self.set_probe(f"availability:\n  probed_at: {TODAY}\n  codex:\n")
        code, line = self.run_cli(self.wt, "--refresh")
        self.assertEqual(code, 1)
        self.assertIn("error reason=probe-failed", line)
        self.assertEqual(path.read_text(), GOOD_OLD_BLOCK)

    def test_inline_availability_is_replaced_not_duplicated(self) -> None:
        path = self.write("default_coder: opus:x\navailability: {}\n")
        code, line = self.run_cli(self.wt)
        self.assertIn("reason=malformed", line)
        text = path.read_text()
        self.assertEqual(text.count("availability:"), 1)
        self.assertEqual(text, "default_coder: opus:x\n" + PROBE_BLOCK)

    def test_comment_heading_next_key_survives_rewrite(self) -> None:
        tail = "\n# my coders\ncoders:\n  a:\n    command: x {SPEC}\n"
        path = self.write(GOOD_OLD_BLOCK + tail)
        self.run_cli(self.wt, "--refresh")
        self.assertEqual(path.read_text(), PROBE_BLOCK + tail)

    def test_unreadable_cache_reports_read_failed(self) -> None:
        path = self.cache(self.wt)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"availability:\n  probed_at: \xff\xfe\n")
        code, line = self.run_cli(self.wt)
        self.assertEqual(code, 1)
        self.assertIn("error reason=read-failed", line)
        self.assertEqual(self.probes(), 0)


class Plumbing(Fixture):
    def test_exclude_without_trailing_newline_keeps_last_pattern(self) -> None:
        exclude = self.main / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("*.log")
        self.run_cli(self.wt)
        self.assertEqual(
            exclude.read_text().splitlines()[-2:],
            ["*.log", "dev_docs/orchestrate-coders/"],
        )

    def test_cached_run_retries_a_missed_exclude(self) -> None:
        path = self.cache(self.wt)
        path.parent.mkdir(parents=True)
        path.write_text(PROBE_BLOCK)
        code, line = self.run_cli(self.wt, "--non-interactive")
        self.assertIn("cached", line)
        self.assertEqual(self.probes(), 0)
        exclude = self.main / ".git" / "info" / "exclude"
        self.assertIn("dev_docs/orchestrate-coders/", exclude.read_text())

    def test_tracked_cache_adds_exclude_line_once(self) -> None:
        path = self.cache(self.wt)
        path.parent.mkdir(parents=True)
        path.write_text(PROBE_BLOCK)
        git(self.wt, "add", "-f", str(path))
        self.run_cli(self.wt, "--non-interactive")
        self.run_cli(self.wt, "--non-interactive")
        exclude = (self.main / ".git" / "info" / "exclude").read_text()
        self.assertEqual(exclude.splitlines().count("dev_docs/orchestrate-coders/"), 1)

    def test_missing_probe_says_why_on_stderr(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        missing = Path(self._tmp.name) / "no-such-probe.sh"
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ca.main(["--root", str(self.wt), "--probe", str(missing)])
        self.assertEqual(code, 1)
        self.assertIn("error reason=probe-failed", out.getvalue())
        self.assertIn("probe failed:", err.getvalue())
        self.assertIn("no-such-probe.sh", err.getvalue())

    def test_non_git_root_exits_2(self) -> None:
        outside = Path(self._tmp.name) / "plain"
        outside.mkdir()
        os.environ["GIT_CEILING_DIRECTORIES"] = self._tmp.name
        code, _ = self.run_cli(outside)
        self.assertEqual(code, 2)
        self.assertEqual(self.probes(), 0)


class Decide(unittest.TestCase):
    today = datetime.date.fromisoformat(TODAY)

    def decide(self, text: str | None, **kw: bool) -> str:
        opts = dict(refresh=False, non_interactive=False)
        opts.update(kw)
        reason, _ = ca.decide(text, max_age_days=30, today=self.today, **opts)
        return reason

    def test_missing_backend_is_malformed(self) -> None:
        text = PROBE_BLOCK.replace("  agy:\n", "  other:\n")
        self.assertEqual(self.decide(text), "malformed")

    def test_a_cached_devin_entry_from_an_older_probe_is_tolerated(self) -> None:
        text = PROBE_BLOCK + "  devin:\n    installed: false\n    logged_in: false\n"
        self.assertEqual(self.decide(text), "cached")

    def test_no_probed_at_is_malformed(self) -> None:
        text = PROBE_BLOCK.replace(f"  probed_at: {TODAY}\n", "")
        self.assertEqual(self.decide(text), "malformed")

    def test_fresh_block_is_cached(self) -> None:
        self.assertEqual(self.decide(PROBE_BLOCK), "cached")

    def test_nested_probed_at_does_not_override_the_block(self) -> None:
        text = PROBE_BLOCK.replace(
            "    auth: chatgpt\n", "    auth: chatgpt\n    probed_at: 2020-01-01\n"
        )
        self.assertEqual(self.decide(text), "cached")


if __name__ == "__main__":
    unittest.main(verbosity=1)
