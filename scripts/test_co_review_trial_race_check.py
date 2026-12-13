#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-trial-race-check.py.

The remote is a local bare repo in a temp dir, so nothing touches a network.
The judges are tested on hand-built results; one case runs the whole check
against the local remote.
"""

import importlib.util
import io
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial-race-check.py"

# Keep the developer's global config (hooks, signing, insteadOf) out of every
# fixture, as test_co_review_trial_store.py does.
os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

_spec = importlib.util.spec_from_file_location("race_check", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


def git(*args: str) -> None:
    subprocess.run(["git", *args], check=True, capture_output=True)


def bare(tmp: Path, name: str = "store.git") -> str:
    path = tmp / name
    git("init", "-q", "--bare", "-b", "main", str(path))
    return str(path)


def seed(tmp: Path, remote: str, path: str) -> None:
    work = tmp / "seed"
    git("init", "-q", "-b", "main", str(work))
    (work / path).parent.mkdir(parents=True, exist_ok=True)
    (work / path).write_text("x\n")
    git("-C", str(work), "add", path)
    git(
        "-C",
        str(work),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-qm",
        "seed",
    )
    git("-C", str(work), "push", "-q", remote, "main")


def heads(remote: str) -> str:
    return subprocess.run(
        ["git", "--git-dir", remote, "for-each-ref", "refs/heads"],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip


class ClassifyLossTests(unittest.TestCase):
    def test_where_git_saw_the_loss_and_how_the_store_reads_it(self):
        cases = [
            (" ! [remote rejected] abc -> main (incorrect old value provided)\n",
             "server", "race"),
            (" ! [remote rejected] abc -> main (cannot lock ref 'refs/heads/main':"
             " is at " + "a" * 40 + " but expected " + "b" * 40 + ")\n",
             "server", "race"),
            (" ! [rejected]        abc -> main (fetch first)\n", "client", "race"),
            (" ! [remote rejected] abc -> main (pre-receive hook declined)\n",
             "server", "error"),
            ("fatal: unable to access 'x': Could not resolve host\n", "none", "unreachable"),
        ]  # fmt: skip
        for stderr, seen, verdict in cases:
            with self.subTest(stderr=stderr):
                got = rc.classify_loss(stderr)
                self.assertEqual((got["seen"], got["store"]), (seen, verdict))
                if verdict != "race":
                    self.assertTrue(got["reason"])


def loser(host: int, seen: str = "server", verdict: str = "race") -> dict:
    return {"host": host, "won": False, "seen": seen, "store": verdict, "status": "s"}


class JudgePushTests(unittest.TestCase):
    def test_one_winner_and_races_pass(self):
        rounds = [
            {
                "round": 1,
                "hosts": [{"host": 0, "won": True}, loser(1), loser(2, "client")],
            }
        ]
        self.assertEqual(rc.judge_push(rounds), ([], 1))

    def test_a_loss_the_store_misreads_fails(self):
        rounds = [
            {"round": 1, "hosts": [{"host": 0, "won": True}, loser(1, verdict="error")]}
        ]
        problems, _ = rc.judge_push(rounds)
        self.assertEqual(len(problems), 1)
        self.assertIn("as error, not a race", problems[0])

    def test_a_round_without_exactly_one_winner_fails(self):
        for hosts in (
            [loser(0), loser(1)],
            [{"host": 0, "won": True}, {"host": 1, "won": True}],
        ):
            with self.subTest(hosts=hosts):
                problems, _ = rc.judge_push([{"round": 1, "hosts": hosts}])
                self.assertTrue(any("winners, not 1" in p for p in problems))


def pair(position: int, outcome: str = "reserved") -> dict:
    return {"outcome": outcome, "pair": {"position": position}}


class JudgeReserveTests(unittest.TestCase):
    def test_distinct_shared_and_count(self):
        distinct = [pair(2), pair(1), pair(3)]
        shared = [pair(4), pair(4, "existing"), pair(4, "existing")]
        events = [{"type": "reserve"}] * 4
        self.assertEqual(rc.judge_reserve(distinct, shared, events), [])
        self.assertTrue(rc.judge_reserve(distinct, shared, events[:3]))
        twice = [pair(4), pair(5), pair(4, "existing")]
        self.assertTrue(rc.judge_reserve(distinct, twice, events))
        # Hosts that built the same commit both see `reserved`; one
        # reservation, so the same position and the event count still hold.
        same_commit = [pair(4), pair(4), pair(4, "existing")]
        self.assertEqual(rc.judge_reserve(distinct, same_commit, events), [])
        self.assertTrue(rc.judge_reserve(distinct, same_commit, events + events[:1]))
        # A shared pair that reuses a distinct pair's slot is wrong even when
        # every host agrees and the event count holds.
        reused = [pair(1), pair(1, "existing"), pair(1, "existing")]
        self.assertTrue(
            any("not 4" in p for p in rc.judge_reserve(distinct, reused, events))
        )
        none = [pair(4, "existing")] * 3
        self.assertTrue(rc.judge_reserve(distinct, none, events))
        errored = distinct[:2] + [{"outcome": "error", "reason": "boom"}]
        self.assertTrue(
            any("boom" in p for p in rc.judge_reserve(errored, shared, events))
        )


class PreflightTests(unittest.TestCase):
    def test_a_store_in_use_is_refused_unless_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            seed(Path(tmp), remote, "pairs/repo-access-v1/codex.jsonl")
            with self.assertRaises(rc.SetupError):
                rc.preflight(Path(tmp) / "a", remote, False)
            rc.preflight(Path(tmp) / "b", remote, True)

    def test_earlier_race_check_files_are_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            seed(
                Path(tmp), remote, "pairs/race-check-20261213T051315Z-0e9f/codex.jsonl"
            )
            rc.preflight(Path(tmp) / "a", remote, False)

    def test_a_trial_version_that_only_looks_like_one_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            seed(Path(tmp), remote, "pairs/race-check-production/codex.jsonl")
            with self.assertRaises(rc.SetupError):
                rc.preflight(Path(tmp) / "a", remote, False)

    def test_the_ledger_remote_is_always_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            with mock.patch.dict(os.environ, {"CO_REVIEW_LEDGER_REMOTE": remote}):
                with self.assertRaises(rc.SetupError):
                    rc.preflight(Path(tmp) / "a", remote, True)


class EndToEndTests(unittest.TestCase):
    def test_a_local_remote_passes_and_ends_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            result = rc.run(remote, 4, 2, False, Path(tmp) / "hosts")
            self.assertEqual(result["problems"], [])
            self.assertIn(result["verdict"], ("pass", "inconclusive"))
            # Hosts that build the same commit in the same second both see
            # `reserved`, so only the outcome set is fixed; `problems` above
            # already holds the one-reservation invariant.
            shared = [r["outcome"] for r in result["reserve"]["shared"]]
            self.assertEqual(len(shared), 4)
            self.assertIn("reserved", shared)
            self.assertLessEqual(set(shared), {"reserved", "existing"})

    def test_a_scratch_branch_races_and_is_deleted_leaving_main_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            seed(Path(tmp), remote, "README.md")
            before = heads(remote)
            result = rc.run(remote, 3, 2, False, Path(tmp) / "hosts", scratch=True)
            self.assertEqual(result["problems"], [])
            self.assertTrue(result["branch"].startswith("race-check/race-check-"))
            self.assertIsNone(result["branch_not_deleted"])
            self.assertEqual(heads(remote), before)
            self.assertEqual(rc.store.BRANCH, "main")
            self.assertEqual(rc.store.TIP, "refs/remotes/origin/main")

    def test_an_interrupted_race_still_reports_a_branch_it_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            seed(Path(tmp), remote, "README.md")
            with (
                mock.patch.object(rc, "race", side_effect=KeyboardInterrupt),
                mock.patch.object(rc, "close_scratch", return_value="delete denied"),
                mock.patch("sys.stderr", new_callable=io.StringIO) as err,
            ):
                with self.assertRaises(KeyboardInterrupt):
                    rc.run(remote, 2, 1, False, Path(tmp) / "hosts", scratch=True)
            self.assertIn("was not deleted (delete denied)", err.getvalue())
            self.assertEqual(rc.store.BRANCH, "main")

    def test_exit_codes_follow_the_verdict(self):
        for verdict, code in (("pass", 0), ("fail", 1), ("inconclusive", 3)):
            fake = {
                "verdict": verdict, "branch": "main", "remote": "r", "workers": 2, "rounds": 1,
                "tag": "t", "server_losses": 0, "client_losses": 0,
                "problems": [], "push": [],
            }  # fmt: skip
            with (
                self.subTest(verdict=verdict),
                mock.patch.object(rc, "run", return_value=fake),
            ):
                with mock.patch("builtins.print"):
                    self.assertEqual(rc.main(["--remote", "r"]), code)
        left = dict(fake, verdict="pass", branch_not_deleted="timed out")
        with mock.patch.object(rc, "run", return_value=left):
            with mock.patch("builtins.print"):
                self.assertEqual(rc.main(["--remote", "r", "--scratch-branch"]), 2)
        too_many = str(rc.store.MAX_ATTEMPTS + 1)
        with mock.patch("builtins.print"):
            for workers in ("1", too_many):
                self.assertEqual(rc.main(["--remote", "r", "--workers", workers]), 2)


class RunAllTests(unittest.TestCase):
    def test_an_unhandled_error_releases_the_other_hosts_at_once(self):
        def work(i, barrier):
            if i == 0:
                raise OSError("disk full")
            barrier.wait()

        start = time.monotonic()
        with self.assertRaises(OSError):
            rc.run_all(3, work)
        self.assertLess(time.monotonic() - start, 30)


class ScratchBranchFailureTests(unittest.TestCase):
    """A scratch-branch push that times out or cannot run is reported, never
    a traceback."""

    def test_a_create_that_times_out_is_a_setup_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = bare(Path(tmp))
            real = rc.store.GitStore.git

            def git(self, *args, **kw):
                if args[0] == "push":
                    raise rc.store._Unreachable()
                return real(self, *args, **kw)

            with mock.patch.object(rc.store.GitStore, "git", git):
                with self.assertRaisesRegex(rc.SetupError, "timed out"):
                    rc.open_scratch(Path(tmp), remote, "race-check/x", "race-check-x")

    def test_a_delete_that_fails_returns_why(self):
        for exc, why in (
            (rc.store._Unreachable(), "timed out"),
            (rc.store.StoreError("cannot run git"), "cannot run git"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                remote = bare(Path(tmp))
                with (
                    self.subTest(why=why),
                    mock.patch.object(rc.store.GitStore, "git", side_effect=exc),
                ):
                    got = rc.close_scratch(Path(tmp), remote, "race-check/x")
                    self.assertIn(why, got or "")


if __name__ == "__main__":
    unittest.main()
