#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-trial/store.py.

The remote is a local bare repo in a temp dir, and each "host" is its own state
dir with its own clone, so nothing touches a network. The concurrency and
lost-result cases run real subprocesses through WORKER.
"""

import errno
import fcntl
import hashlib
import hmac
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "scripts" / "co-review-trial" / "store.py"

# The store's git inherits this process's environment; keep the developer's
# global config (hooks, signing, insteadOf) out of every fixture.
os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

_spec = importlib.util.spec_from_file_location("co_review_trial_store", STORE)
assert _spec is not None and _spec.loader is not None, f"cannot load {STORE}"
store = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(store)

VERSION = "repo-access-v2"
DIGEST = "ab" * 32
KEY = b"k" * 32
NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
PATH = f"pairs/{VERSION}/codex.jsonl"

# One reserve call in its own process. argv[1] is a JSON object of arguments;
# with "kill_after_push" the process dies right after its push landed, before
# it can report the outcome.
WORKER = r"""
import importlib.util, json, os, sys, time
from pathlib import Path
a = json.loads(sys.argv[1])
spec = importlib.util.spec_from_file_location("store", a["store"])
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)
delay = a.get("start_at", 0) - time.time()
if delay > 0:
    time.sleep(delay)
after = (lambda event: os._exit(17)) if a.get("kill_after_push") else None
g = s.GitStore(Path(a["state"]), a["remote"], after_push=after)
pk = s.make_pair_key(a["version"], a["host"], a["run_id"], "codex")
print(json.dumps(g.reserve(pk, a["target"], a["digest"], 900, bytes.fromhex(a["key"]))))
"""


MODEL = {
    "model_id": "gpt-6.1-terra",
    "model_family": "gpt-6.1-terra",
    "effort": "high",
}


def git(*args, check=True):
    proc = subprocess.run(
        ["git", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args}: {proc.stderr}")
    return proc


def pk(run_id="run-1", host="host-a", reviewer="codex"):
    return store.make_pair_key(VERSION, host, run_id, reviewer)


def reserve_event(events, key, target=5, model=None):
    kind, pair, event = store.decide_reserve(
        events, key, target, DIGEST, 900, KEY, NOW, model
    )
    return kind, pair, event


def child_event(events, key, child, disposition, data=None):
    return store.decide_child_update(events, key, child, disposition, data, NOW)


class GitCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.remote = str(self.tmp / "remote.git")
        git("init", "-q", "--bare", self.remote)

    def host(self, name="host-a", remote=None, **kw):
        return store.GitStore(self.tmp / name, remote or self.remote, **kw)

    def remote_text(self, remote=None):
        proc = git(
            f"--git-dir={remote or self.remote}", "show", f"main:{PATH}", check=False
        )
        return proc.stdout if proc.returncode == 0 else ""

    def remote_events(self, remote=None):
        return store.parse_events(self.remote_text(remote))

    def commits(self):
        proc = git(
            f"--git-dir={self.remote}", "rev-list", "--parents", "main", check=False
        )
        return proc.stdout.splitlines() if proc.returncode == 0 else []

    def worker(self, state, host, run_id, target, **extra):
        args = dict(
            store=str(STORE), state=str(state), remote=self.remote, version=VERSION,
            host=host, run_id=run_id, target=target, digest=DIGEST, key=KEY.hex(),
            **extra,
        )  # fmt: skip
        return subprocess.Popen(
            [sys.executable, "-c", WORKER, json.dumps(args)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )


class ConcurrencyTests(GitCase):
    def test_twenty_hosts_reserve_exactly_the_target(self):
        start_at = time.time() + 1.0
        procs = [
            self.worker(
                self.tmp / f"h{i:02d}", f"h{i:02d}", f"run-{i}", 5, start_at=start_at
            )
            for i in range(20)
        ]
        outcomes = []
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            self.assertEqual(proc.returncode, 0, err)
            outcomes.append(json.loads(out))
        kinds = sorted(o["outcome"] for o in outcomes)
        self.assertEqual(kinds, ["refused"] * 15 + ["reserved"] * 5)

        events = self.remote_events()
        self.assertEqual([e["type"] for e in events], ["reserve"] * 5)
        self.assertEqual([e["position"] for e in events], [1, 2, 3, 4, 5])
        won = sorted(o["pair"]["pair_key"]["host"] for o in outcomes if o["pair"])
        self.assertEqual(sorted(e["pair_key"]["host"] for e in events), won)
        self.assertEqual(
            sorted(o["pair"]["position"] for o in outcomes if o["pair"]),
            [1, 2, 3, 4, 5],
        )
        # Linear: no merges, every commit has at most one parent.
        self.assertEqual(
            git(f"--git-dir={self.remote}", "rev-list", "--merges", "main").stdout, ""
        )
        commits = self.commits()
        self.assertEqual(len(commits), 5)
        self.assertTrue(all(len(line.split()) <= 2 for line in commits))


class LostResultTests(GitCase):
    def test_retry_after_a_lost_push_result_gets_the_same_pair(self):
        state = self.tmp / "host-a"
        proc = self.worker(state, "host-a", "run-1", 1, kill_after_push=True)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 17, err)
        self.assertEqual(out, "")
        first = self.remote_events()
        self.assertEqual(len(first), 1)

        # Target 1 is now reached, so only the existing check can answer.
        proc = self.worker(state, "host-a", "run-1", 1)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        result = json.loads(out)
        self.assertEqual(result["outcome"], "existing")
        self.assertEqual(result["pair"]["position"], 1)
        self.assertEqual(result["pair"]["children"], first[0]["children"])
        self.assertEqual(result["pair"]["slot_order"], first[0]["slot_order"])
        self.assertEqual(self.remote_events(), first)
        self.assertEqual(len(self.commits()), 1)

    def test_in_process_retry_returns_the_pair_unchanged(self):
        g = self.host()
        first = g.reserve(pk(), 5, DIGEST, 900, KEY)
        self.assertEqual(first["outcome"], "reserved")
        again = g.reserve(pk(), 5, "cd" * 32, 900, KEY)
        self.assertEqual(again["outcome"], "existing")
        self.assertEqual(again["pair"], first["pair"])
        self.assertEqual(len(self.commits()), 1)


class GitBackendTests(GitCase):
    def test_push_url_mismatch_is_refused_before_any_push(self):
        g = self.host()
        self.assertEqual(
            g.reserve(pk("run-1"), 5, DIGEST, 900, KEY)["outcome"], "reserved"
        )
        other = str(self.tmp / "other.git")
        git("init", "-q", "--bare", other)
        git(f"--git-dir={g.clone}", "config", "remote.origin.pushurl", other)
        result = g.reserve(pk("run-2"), 5, DIGEST, 900, KEY)
        self.assertEqual(result["outcome"], "error")
        self.assertIn("pushurl", result["reason"])
        self.assertEqual(git(f"--git-dir={other}", "for-each-ref").stdout, "")
        self.assertEqual(len(self.remote_events()), 1)
        # The same pushurl as the store remote is not a mismatch.
        git(f"--git-dir={g.clone}", "config", "remote.origin.pushurl", self.remote)
        self.assertEqual(
            g.reserve(pk("run-2"), 5, DIGEST, 900, KEY)["outcome"], "reserved"
        )

    def test_a_permanent_refusal_is_an_error_after_one_push(self):
        hook = Path(self.remote) / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        sleeps: list[float] = []
        g = self.host(sleep=sleeps.append)
        result = g.reserve(pk(), 5, DIGEST, 900, KEY)
        self.assertEqual(result["outcome"], "error")
        self.assertIn("refused", result["reason"])
        self.assertNotIn(self.remote, result["reason"])
        self.assertEqual(sleeps, [])

    def test_push_classifies_stderr(self):
        g = self.host()
        g.ensure_clone()

        def push(stderr):
            proc = subprocess.CompletedProcess([], 1, "", stderr)
            real = g.git

            def fake(*args, **kw):
                return proc if args[0] == "push" else real(*args, **kw)

            with mock.patch.object(g, "git", fake):
                return g.push("abc")

        self.assertIs(push(" ! [rejected] abc -> main (fetch first)\n"), False)
        self.assertIs(push(" ! [rejected] abc -> main (non-fast-forward)\n"), False)
        # Local transport reports a lost race as a remote rejection.
        self.assertIs(
            push(" ! [remote rejected] abc -> main (reference already exists)\n"), False
        )
        self.assertIs(
            push(" ! [remote rejected] abc -> main (failed to update ref)\n"), False
        )
        with self.assertRaises(store.StoreError) as ctx:
            push(" ! [remote rejected] abc -> main (pre-receive hook declined)\n")
        self.assertIn("pre-receive hook declined", str(ctx.exception))
        with self.assertRaises(store._Unreachable):
            push(
                "fatal: unable to access 'https://x.example/': Could not resolve host\n"
            )

    def test_a_url_rewrite_that_sends_the_push_elsewhere_is_refused(self):
        other = str(self.tmp / "other.git")
        git("init", "-q", "--bare", other)
        global_config = self.tmp / "gitconfig"
        for name, where, key in (
            ("pushInsteadOf in the clone", "clone", "pushInsteadOf"),
            ("insteadOf in the clone", "clone", "insteadOf"),
            ("pushInsteadOf in global config", "global", "pushInsteadOf"),
        ):
            with self.subTest(name):
                g = self.host(name.replace(" ", "-"))
                g.ensure_clone()
                self.assertTrue(g.origin_ok())
                setting = [f"url.{other}.{key}", self.remote]
                env = {}
                if where == "clone":
                    git(f"--git-dir={g.clone}", "config", *setting)
                else:
                    git("config", "--file", str(global_config), *setting)
                    env = {"GIT_CONFIG_GLOBAL": str(global_config)}
                with mock.patch.dict(os.environ, env):
                    # The raw remote.origin.* values still name the store.
                    self.assertTrue(g.usable())
                    self.assertFalse(g.origin_ok())
                    result = g.reserve(pk(), 5, DIGEST, 900, KEY)
                self.assertEqual(result["outcome"], "error")
                self.assertIn("pushurl", result["reason"])
                self.assertEqual(git(f"--git-dir={other}", "for-each-ref").stdout, "")
                self.assertEqual(self.remote_events(), [])

    def test_a_fetch_rewrite_to_a_populated_repo_reads_nothing_from_it(self):
        # The substitute already holds this pair, so a decision made from its
        # events would be `existing` and never reach the push-time check.
        other = str(self.tmp / "other.git")
        git("init", "-q", "--bare", other)
        self.assertEqual(
            self.host("seed", remote=other).reserve(pk(), 5, DIGEST, 900, KEY)[
                "outcome"
            ],
            "reserved",
        )
        g = self.host()
        g.ensure_clone()
        git(f"--git-dir={g.clone}", "config", f"url.{other}.insteadOf", self.remote)
        result = g.reserve(pk(), 5, DIGEST, 900, KEY)
        self.assertEqual(result["outcome"], "error")
        self.assertIn("fetch URL", result["reason"])
        self.assertEqual(g.update_child(pk(), "diff", "launched")["outcome"], "error")
        with self.assertRaises(store.StoreError):
            g.events(VERSION, "codex")
        self.assertEqual(self.remote_events(), [])

    def test_origin_ok_and_ls_remote(self):
        g = self.host()
        self.assertFalse(g.origin_ok())
        g.ensure_clone()
        self.assertTrue(g.origin_ok())
        self.assertTrue(g.ls_remote())
        git(f"--git-dir={g.clone}", "config", "remote.origin.pushurl", "ssh://x/y")
        self.assertFalse(g.origin_ok())
        git(f"--git-dir={g.clone}", "config", "remote.origin.pushurl", self.remote)
        self.assertTrue(g.origin_ok())
        missing = self.host("host-b", remote=str(self.tmp / "missing.git"))
        missing.ensure_clone()
        self.assertFalse(missing.ls_remote())

    def test_unreachable_and_contended_are_distinct(self):
        missing = self.host(remote=str(self.tmp / "missing.git"))
        self.assertEqual(
            missing.reserve(pk(), 5, DIGEST, 900, KEY)["outcome"], "unreachable"
        )
        g = self.host("host-b", sleep=lambda s: None)
        with mock.patch.object(store.GitStore, "push", return_value=False):
            result = g.reserve(pk(), 5, DIGEST, 900, KEY)
        self.assertEqual(result["outcome"], "contended")
        self.assertEqual(self.remote_events(), [])

    def test_a_clone_of_another_remote_is_recloned(self):
        g = self.host()
        g.reserve(pk("run-1"), 5, DIGEST, 900, KEY)
        git(
            f"--git-dir={g.clone}",
            "config",
            "remote.origin.url",
            str(self.tmp / "x.git"),
        )
        self.assertEqual(
            g.reserve(pk("run-2"), 5, DIGEST, 900, KEY)["outcome"], "reserved"
        )
        self.assertEqual(
            git(f"--git-dir={g.clone}", "config", "remote.origin.url").stdout.strip(),
            self.remote,
        )

    def test_remote_with_branches_but_no_main_is_an_error(self):
        g = self.host()
        g.ensure_clone()
        sha = g.commit(None, "README", "x\n", "not main")
        git(f"--git-dir={g.clone}", "push", "-q", "origin", f"{sha}:refs/heads/other")
        result = g.reserve(pk(), 5, DIGEST, 900, KEY)
        self.assertEqual(result["outcome"], "error")

    def test_a_malformed_store_file_is_an_error(self):
        g = self.host()
        g.reserve(pk("run-1"), 5, DIGEST, 900, KEY)
        bad = json.loads(self.remote_text().splitlines()[0])
        del bad["children"]
        tip = g.fetch()
        sha = g.commit(tip, PATH, self.remote_text() + store.dumps(bad) + "\n", "x")
        self.assertIs(g.push(sha), True)
        for call in (
            lambda: g.reserve(pk("run-1"), 5, DIGEST, 900, KEY),
            lambda: g.update_child(pk("run-1"), "diff", "launched"),
        ):
            result = call()
            self.assertEqual(result["outcome"], "error")
            self.assertIn("line 2", result["reason"])

    def test_a_held_store_lock_is_contended(self):
        g = self.host()
        g.root.mkdir(parents=True)
        with (g.root / "store.lock").open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with mock.patch.object(store, "LOCK_TIMEOUT_S", 0.1):
                result = g.reserve(pk(), 5, DIGEST, 900, KEY)
        self.assertEqual(result["outcome"], "contended")
        self.assertEqual(self.remote_events(), [])

    def test_a_filesystem_without_flock_is_an_error_at_once(self):
        g = self.host()
        nolock = OSError(errno.ENOLCK, "No locks available")
        started = time.monotonic()
        with mock.patch.object(store.fcntl, "flock", side_effect=nolock):
            result = g.reserve(pk(), 5, DIGEST, 900, KEY)
            with self.assertRaises(store.StoreError):
                g.events(VERSION, "codex")
        self.assertLess(time.monotonic() - started, store.LOCK_TIMEOUT_S)
        self.assertEqual(result["outcome"], "error")
        self.assertIn("No locks available", result["reason"])

    def test_child_updates_through_git(self):
        g = self.host()
        g.reserve(pk(), 5, DIGEST, 900, KEY)
        up = g.update_child(pk(), "repo", "launched", {"prep_s": 1.5, "queue_s": 0})
        self.assertEqual(up["outcome"], "updated")
        self.assertEqual(
            up["pair"]["children"]["repo"]["data"], {"prep_s": 1.5, "queue_s": 0}
        )
        self.assertEqual(
            g.update_child(pk(), "repo", "launched", {"prep_s": 1.5})["outcome"], "noop"
        )
        self.assertEqual(
            g.update_child(pk(), "repo", "reserved")["outcome"], "rejected"
        )
        self.assertEqual(
            g.update_child(pk("other"), "repo", "ran")["outcome"], "rejected"
        )
        self.assertEqual(len(self.commits()), 2)
        pair = store.get_pair(g.events(VERSION, "codex"), pk())
        self.assertEqual(pair["children"]["repo"]["disposition"], "launched")
        self.assertEqual(pair["children"]["diff"]["disposition"], "reserved")


class FoldAndDecideTests(unittest.TestCase):
    def test_reserve_event_shape(self):
        kind, pair, event = reserve_event([], pk(), target=5)
        self.assertEqual((kind, pair), ("new", None))
        self.assertEqual(event["position"], 1)
        self.assertEqual(event["reserved_at"], "2026-12-06T12:00:00Z")
        for c in ("diff", "repo"):
            self.assertEqual(
                event["children"][c],
                {
                    "condition": c,
                    "deadline": "2026-12-06T12:15:00Z",
                    "disposition": "reserved",
                },
            )
        self.assertEqual(event["slot_order"], store.slot_order(KEY, pk()))

    def test_a_pair_keeps_the_model_it_was_reserved_for(self):
        kind, _, event = reserve_event([], pk(), model=MODEL)
        self.assertEqual((kind, event["model"]), ("new", MODEL))
        events = store.parse_events(store.dumps(event) + "\n")
        kind, pair, _ = reserve_event(events, pk(), model=MODEL)
        self.assertEqual((kind, pair["model"]), ("existing", MODEL))
        for other in (dict(MODEL, effort="low"), None):
            with (
                self.subTest(other),
                self.assertRaisesRegex(store.StoreError, "reserved for model"),
            ):
                reserve_event(events, pk(), model=other)

    def test_a_reservation_without_a_model_still_folds(self):
        _, _, event = reserve_event([], pk())
        self.assertNotIn("model", event)
        events = store.parse_events(store.dumps(event) + "\n")
        self.assertIsNone(store.get_pair(events, pk())["model"])
        self.assertEqual(reserve_event(events, pk())[0], "existing")

    def test_aborted_pair_still_counts_toward_the_target(self):
        events: list = []
        for run in ("a", "b"):
            kind, _, event = reserve_event(events, pk(run), target=2)
            self.assertEqual(kind, "new")
            events.append(event)
        for c in ("diff", "repo"):
            kind, _, event = child_event(events, pk("a"), c, "abandoned")
            self.assertEqual(kind, "new")
            events.append(event)
        self.assertEqual(reserve_event(events, pk("c"), target=2)[0], "refused")
        pairs = store.list_pairs(events)
        self.assertEqual([p["position"] for p in pairs], [1, 2])
        self.assertEqual(pairs[0]["children"]["diff"]["disposition"], "abandoned")
        # A retry of a reserved pair is still answered once the target is hit.
        self.assertEqual(reserve_event(events, pk("a"), target=2)[0], "existing")

    def test_dispositions_only_move_forward(self):
        _, _, event = reserve_event([], pk())
        events = [event]
        kind, _, launched = child_event(events, pk(), "diff", "launched", {"prep_s": 2})
        self.assertEqual(kind, "new")
        events.append(launched)
        # Backward.
        kind, reason, ev = child_event(events, pk(), "diff", "reserved")
        self.assertEqual((kind, ev), ("rejected", None))
        self.assertIn("launched", reason)
        # Idempotent repeat, with or without the data already merged.
        self.assertEqual(
            child_event(events, pk(), "diff", "launched", {"prep_s": 2})[0], "noop"
        )
        self.assertEqual(child_event(events, pk(), "diff", "launched")[0], "noop")
        # The same disposition with new data is not a repeat; True is not 2.
        self.assertEqual(
            child_event(events, pk(), "diff", "launched", {"prep_s": 3})[0], "rejected"
        )
        self.assertEqual(
            child_event(events, pk(), "diff", "launched", {"prep_s": True})[0],
            "rejected",
        )
        kind, _, ran = child_event(events, pk(), "diff", "ran", {"elapsed_s": 40.5})
        self.assertEqual(kind, "new")
        events.append(ran)
        # Terminal to terminal.
        for other in ("failed", "timed-out", "abandoned", "crossed-over"):
            self.assertEqual(child_event(events, pk(), "diff", other)[0], "rejected")
        self.assertEqual(child_event(events, pk(), "diff", "ran")[0], "noop")
        # Skipping launched is still forward.
        self.assertEqual(child_event(events, pk(), "repo", "timed-out")[0], "new")
        # Unreserved pair.
        self.assertEqual(
            child_event(events, pk("nope"), "diff", "launched")[0], "rejected"
        )
        pair = store.get_pair(events, pk())
        self.assertEqual(pair["children"]["diff"]["disposition"], "ran")
        self.assertEqual(
            pair["children"]["diff"]["data"], {"prep_s": 2, "elapsed_s": 40.5}
        )

    def test_fold_ignores_a_backward_event_in_the_file(self):
        _, _, event = reserve_event([], pk())
        events = [event]
        events.append(child_event(events, pk(), "diff", "ran")[2])
        events.append(
            {
                "type": "child",
                "pair_key": pk(),
                "child": "diff",
                "disposition": "launched",
                "at": "x",
            }
        )
        self.assertEqual(
            store.get_pair(events, pk())["children"]["diff"]["disposition"], "ran"
        )

    def test_bad_inputs_are_errors(self):
        for bad in ("..", ".", "a/b", "", "x" * 129, "sp ace"):
            with self.subTest(bad):
                with self.assertRaises(store.StoreError):
                    store.make_pair_key(VERSION, "host", bad, "codex")
        with self.assertRaises(store.StoreError):
            store.decide_reserve([], pk(), 5, "not-a-digest", 900, KEY, NOW)
        with self.assertRaises(store.StoreError):
            store.decide_reserve([], pk(), True, DIGEST, 900, KEY, NOW)
        with self.assertRaises(store.StoreError):
            child_event([], pk(), "diff", "exploded")
        with self.assertRaises(store.StoreError):
            child_event([], pk(), "diff", "ran", {"x": [1]})
        with self.assertRaises(store.StoreError):
            child_event([], pk(), "diff", "ran", {"x": float("nan")})
        for text in ("not json\n", "[1]\n", '{"type":"other","pair_key":{}}\n'):
            with self.subTest(text):
                with self.assertRaises(store.StoreError):
                    store.parse_events(text)


class ParseEventsTests(unittest.TestCase):
    def test_every_malformed_event_is_a_store_error(self):
        _, _, reserve = reserve_event([], pk())
        _, _, child = child_event([reserve], pk(), "diff", "launched", {"n": 1})
        store.fold(store.parse_events(store.dumps(reserve) + "\n"))

        def without(event, key):
            return {k: v for k, v in event.items() if k != key}

        def with_child(**over):
            return dict(reserve, children=dict(reserve["children"], **over))

        bad = {
            "reserve: no children": without(reserve, "children"),
            "reserve: children a list": dict(reserve, children=["diff", "repo"]),
            "reserve: one child": dict(
                reserve, children={"diff": reserve["children"]["diff"]}
            ),
            "reserve: child not an object": with_child(diff="reserved"),
            "reserve: child starts past reserved": with_child(
                diff=dict(reserve["children"]["diff"], disposition="ran")
            ),
            "reserve: child disposition unknown": with_child(
                diff=dict(reserve["children"]["diff"], disposition="sideways")
            ),
            "reserve: child disposition unhashable": with_child(
                diff=dict(reserve["children"]["diff"], disposition=["ran"])
            ),
            "reserve: child data a list": with_child(
                diff=dict(reserve["children"]["diff"], data=[1])
            ),
            "reserve: child without deadline": with_child(
                diff=without(reserve["children"]["diff"], "deadline")
            ),
            "reserve: position a string": dict(reserve, position="1"),
            "reserve: position zero": dict(reserve, position=0),
            "reserve: position true": dict(reserve, position=True),
            "reserve: no target": without(reserve, "target"),
            "reserve: bad digest": dict(reserve, capture_digest="x"),
            "reserve: slot_order one child": dict(reserve, slot_order=["repo"]),
            "reserve: slot_order a string": dict(reserve, slot_order="repo,diff"),
            "reserve: model null": dict(reserve, model=None),
            "reserve: model without effort": dict(
                reserve, model=without(MODEL, "effort")
            ),
            "reserve: model effort empty": dict(reserve, model=dict(MODEL, effort="")),
            "reserve: model effort a number": dict(
                reserve, model=dict(MODEL, effort=3)
            ),
            "child: child a list": dict(child, child=["diff"]),
            "child: unknown child": dict(child, child="other"),
            "child: disposition an object": dict(child, disposition={}),
            "child: data a list": dict(child, data=[1]),
            "child: data with a bad key": dict(child, data={"1": 1}),
        }
        for name, event in bad.items():
            with self.subTest(name):
                text = store.dumps(reserve) + "\n" + store.dumps(event) + "\n"
                with self.assertRaises(store.StoreError) as ctx:
                    store.parse_events(text)
                self.assertIn("line 2", str(ctx.exception))


class RemoteIdentityTests(unittest.TestCase):
    def test_same_remote(self):
        same = [
            ("git@github.com:owner/repo", "git@github.com:owner/repo.git"),
            ("git@github.com:owner/repo", "ssh://git@github.com/owner/repo"),
            ("git@github.com:owner/repo", "https://github.com/owner/repo"),
            ("https://github.com/owner/repo/", "https://GitHub.com/owner/repo.git"),
            ("https://user@github.com:443/owner/repo", "github.com:owner/repo"),
            ("ssh://git@github.com:22/owner/repo.git/", "git@github.com:/owner/repo"),
            ("/srv/git/store.git", "/srv/git/store"),
            ("/srv/git/store/", "file:///srv/git/store.git"),
            ("git@[::1]:o/r", "ssh://git@[::1]/o/r.git"),
        ]
        different: list = [
            ("git@github.com:owner/repo", "git@github.com:owner/other"),
            ("git@github.com:owner/repo", "git@gitlab.com:owner/repo"),
            ("https://github.com/owner/repo", "https://github.com/Owner/repo"),
            ("/srv/git/store", "/srv/git/other"),
            ("/srv/git/store", "ssh://srv/git/store"),
            ("host/repo", "ssh://host/repo"),
            ("2222/repo", "ssh://local:2222/repo"),
            ("git@[::1]:o/r", "git@[::2]:o/r"),
            ("git@github.com:owner/repo", ""),
            ("git@github.com:owner/repo", None),
        ]
        for a, b in same:
            with self.subTest(same=(a, b)):
                self.assertTrue(store.same_remote(a, b))
                self.assertTrue(store.same_remote(b, a))
        for a, b in different:
            with self.subTest(different=(a, b)):
                self.assertFalse(store.same_remote(a, b))
                self.assertFalse(store.same_remote(b, a))
        # The push guard compares ports, the scheme's default aside; every
        # pair above means the same with ports compared.
        port_only = [
            ("ssh://host:2222/o/r", "ssh://host/o/r"),
            ("ssh://host:443/o/r", "ssh://host/o/r"),
            ("https://host:8443/o/r", "https://host/o/r"),
            ("ssh://git@[::1]:2222/o/r", "ssh://[::1]/o/r"),
        ]
        for a, b in same:
            with self.subTest(same_with_port=(a, b)):
                self.assertTrue(store.same_remote(a, b, port=True))
        for a, b in different:
            with self.subTest(different_with_port=(a, b)):
                self.assertFalse(store.same_remote(a, b, port=True))
        for a, b in port_only:
            with self.subTest(port_only=(a, b)):
                self.assertTrue(store.same_remote(a, b))
                self.assertFalse(store.same_remote(a, b, port=True))
                self.assertFalse(store.same_remote(b, a, port=True))

    def test_the_push_guard_refuses_a_rewrite_to_another_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = store.GitStore(Path(tmp), "ssh://store.example/o/r")
            g.ensure_clone()
            self.assertIsNone(g.url_problem())
            git(
                f"--git-dir={g.clone}", "config",
                "url.ssh://store.example:2222/o/r.pushInsteadOf",
                "ssh://store.example/o/r",
            )  # fmt: skip
            self.assertIn("push URL", g.url_problem() or "")


class PushFailureTests(unittest.TestCase):
    def test_the_remote_rejected_reason_is_read_before_race_markers(self):
        def classify(reason):
            return store.push_failure(
                f"To x\n ! [remote rejected] main -> main ({reason})\n"
                "error: failed to push some refs to 'x'\n"
            )

        for reason in (
            "incorrect old value provided",
            "reference already exists",
            "failed to update ref",
            "cannot lock ref 'refs/heads/main': is at "
            + "a" * 40
            + " but expected "
            + "b" * 40,
        ):
            with self.subTest(race=reason):
                self.assertIs(classify(reason), False)
        for reason in (
            "cannot lock ref: branch frozen by policy",
            "pre-receive hook declined: failed to update ref, frozen",
            "protected branch (cannot lock ref 'refs/heads/main')",
        ):
            with self.subTest(refusal=reason):
                with self.assertRaises(store.StoreError) as ctx:
                    classify(reason)
                self.assertIn(reason, str(ctx.exception))
        # A hook's own output can quote a marker; the reason still decides.
        with self.assertRaises(store.StoreError):
            store.push_failure(
                "remote: non-fast-forward pushes are not allowed\n"
                " ! [remote rejected] main -> main (pre-receive hook declined)\n"
            )
        # Only git's own status line is read: a sideband line quoting a race
        # reason, or the bare marker, is not one.
        with self.assertRaises(store.StoreError) as ctx:
            store.push_failure(
                "remote: ! [remote rejected] main -> main (failed to lock)\n"
                " ! [remote rejected] main -> main (pre-receive hook declined)\n"
            )
        self.assertIn("pre-receive hook declined", str(ctx.exception))
        with self.assertRaises(store._Unreachable):
            store.push_failure(
                "remote: previous [remote rejected] note\nfatal: the remote hung up\n"
            )


class SlotOrderTests(unittest.TestCase):
    def test_deterministic_and_defined_by_the_hmac(self):
        key = pk("run-7", host="mini")
        self.assertEqual(store.slot_order(KEY, key), store.slot_order(KEY, key))
        message = b'["repo-access-v2","mini","run-7","codex"]'
        self.assertEqual(store.canonical(key), message)
        bit = hmac.new(KEY, message, hashlib.sha256).digest()[-1] & 1
        self.assertEqual(
            store.slot_order(KEY, key), [["repo", "diff"], ["diff", "repo"]][bit]
        )

    def test_repo_first_share_is_balanced(self):
        n = 10000
        first = sum(
            store.slot_order(KEY, pk(f"run-{i}", host=f"h{i % 7}"))[0] == "repo"
            for i in range(n)
        )
        self.assertGreaterEqual(first / n, 0.48)
        self.assertLessEqual(first / n, 0.52)


if __name__ == "__main__":
    unittest.main()
