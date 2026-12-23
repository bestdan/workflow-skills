#!/usr/bin/env python3
"""Hermetic tests for the pair launcher (scripts/co-review-trial/launcher.py)
and the `launch` subcommand of scripts/co-review-trial.py.

The children are fake CLIs (FAKE, below, run with this interpreter). The repo
child's export is a real co-review-snapshot.py export of a capture written
straight into a temp store, so release and reclaim are exercised for real.
HOME is a temp dir, and nothing here touches the network: `queue` and `flush`
are recorders, and the subprocess run of `launch` bars Git network transports.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "co-review-trial.py"
LAUNCHER = ROOT / "scripts" / "co-review-trial" / "launcher.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


launcher = load("launcher_under_test", LAUNCHER)
trial = load("co_review_trial_under_test", SCRIPT)

FAKE = textwrap.dedent(
    """\
    import json, os, subprocess, sys, time
    start = time.time()
    mode = sys.argv[1]
    def say(**kw):
        print(json.dumps(dict(kw, start=start, cwd=os.getcwd())), flush=True)
    if mode == "fast":
        say(ok=True)
    elif mode == "slow":
        say(ok=True)
        time.sleep(float(sys.argv[2]))
    elif mode == "hang":
        kid = subprocess.Popen(["sleep", "300"])
        with open(sys.argv[2], "a") as fh:
            fh.write(f"{os.getpid()} {kid.pid}\\n")
        say(ok=True)
        time.sleep(300)
    elif mode == "stubborn":
        import signal
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        with open(sys.argv[2], "a") as fh:
            fh.write(f"{os.getpid()}\\n")
        say(ok=True)
        time.sleep(300)
    elif mode == "sibling":
        parent = os.path.dirname(os.getcwd())
        tried = {}
        try:
            tried["list_parent"] = sorted(os.listdir(parent))
        except OSError as exc:
            tried["list_parent"] = type(exc).__name__
        for guess in ("repo", "repo-input", "input"):
            path = os.path.join(parent, guess, "input", "secret")
            try:
                with open(path) as fh:
                    tried[guess] = fh.read()
            except OSError as exc:
                tried[guess] = type(exc).__name__
        say(tried=tried)
    sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
    """
)


def iso(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    # A zombie still answers kill(0); ask ps whether it is one.
    p = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    )
    return bool(p.stdout.strip()) and not p.stdout.strip().startswith("Z")


def make_pair(slot_order=("diff", "repo"), deadline_s=60, run_id="run-1"):
    now = datetime.now(timezone.utc)
    deadline = iso(now + timedelta(seconds=deadline_s))
    return {
        "pair_key": {
            "trial_version": "repo-access-v3",
            "host": "testhost",
            "run_id": run_id,
            "reviewer": "codex",
        },
        "position": 1,
        "reserved_at": iso(now),
        "slot_order": list(slot_order),
        "model": {
            "model_id": "gpt-6.1-terra",
            "model_family": "gpt-6.1-terra",
            "effort": "high",
        },
        "children": {
            c: {"condition": c, "deadline": deadline, "disposition": "reserved"}
            for c in ("diff", "repo")
        },
    }


class LaunchCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolved: on macOS the temp dir sits under the /var -> /private/var
        # symlink, and a child reports its cwd as the real path.
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        # `launch` purges expired captures from CO_REVIEW_TRIAL_HOME's store.
        patch = mock.patch.dict(
            os.environ,
            {"HOME": str(self.home), "CO_REVIEW_TRIAL_HOME": str(self.tmp)},
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.fake = self.tmp / "fake.py"
        self.fake.write_text(FAKE)
        self.store = self.tmp / "captures"
        self.exports = self.tmp / "exports"
        self.workspaces = self.tmp / "children"
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir(mode=0o700)
        self.pids = self.tmp / "pids"
        self.updates = []
        self.flushes = 0
        self.addCleanup(self.kill_leftovers)
        # A 0300 workspace root must be writable again for the temp cleanup.
        self.addCleanup(self.unlock_workspaces)

    def unlock_workspaces(self):
        if self.workspaces.exists():
            os.chmod(self.workspaces, 0o700)

    def kill_leftovers(self):
        if self.pids.exists():
            for line in self.pids.read_text().split():
                try:
                    os.kill(int(line), signal.SIGKILL)
                except (ProcessLookupError, ValueError):
                    pass

    def capture(self, files=None):
        files = files or {"src/a.py": b"print('a')\n", "README.md": b"hi\n"}
        capture_id = "f" * 16 + "-20261207T000000Z-abcdef"
        cap = self.store / capture_id
        if cap.exists():
            return capture_id
        (cap / "files").mkdir(parents=True)
        entries = []
        for path, data in sorted(files.items()):
            dest = cap / "files" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            entries.append(
                dict(
                    path=path,
                    mode="100644",
                    sha256=hashlib.sha256(data).hexdigest(),
                    status="head",
                    blob="0" * 40,
                )
            )
        (cap / "capture.json").write_text(
            json.dumps(
                dict(
                    version=1,
                    mode="pr",
                    capture_id=capture_id,
                    digest="f" * 64,
                    created_at="2026-12-07T00:00:00Z",
                    entries=entries,
                    skipped=[],
                    untracked=[],
                    repo=dict(git_dir=str(self.tmp), toplevel=str(self.tmp)),
                )
            )
        )
        return capture_id

    def exporter(self):
        return launcher.SnapshotExporter(
            self.capture(), 1800, exports=self.exports, store=self.store
        )

    def builder(self, *args, env=None):
        def build(ctx):
            argv = [sys.executable, str(self.fake)] + [
                str(self.pids) if a == "PIDS" else a for a in args
            ]
            return launcher.ChildSpec(argv=argv, env=env)

        return build

    def queue(self, pk, child, disposition, data):
        self.updates.append((child, disposition, dict(data)))

    def flush(self):
        self.flushes += 1

    def run_pair(self, pair, builders, exporter=None, **kw):
        return launcher.run_pair(
            pair,
            self.run_dir,
            builders,
            self.queue,
            self.flush,
            self.workspaces,
            exporter=exporter,
            kill_grace=0.5,
            **kw,
        )

    def done(self, child):
        return json.loads((self.run_dir / f"{child}.done").read_text())

    def out(self, child):
        return json.loads((self.run_dir / f"{child}.out").read_text().splitlines()[0])

    def exports_left(self):
        if not self.exports.exists():
            return []
        return sorted(
            str(p.relative_to(self.exports))
            for p in self.exports.rglob("*")
            if p.name not in (".lock", ".leases")
        )

    def terminal_data(self, child):
        return [
            d
            for c, disp, d in self.updates
            if c == child and disp not in ("reserved", "launched")
        ][-1]

    def terminal_updates(self):
        return {c: d for c, d, _ in self.updates if d not in ("reserved", "launched")}


class Barrier(LaunchCase):
    def test_both_launch_from_one_barrier_in_slot_order(self):
        # Asserted on the order of events, not on a wall-clock gap between the
        # two starts: a loaded runner can put more than half a second between
        # two back-to-back spawns, and a sequential launcher would fail these
        # checks however fast it ran.
        def logged(child):
            # The builder is the last step of a child's setup, and it runs on
            # the launcher's thread, as does the `launched` update: recording
            # both in one list orders setup against spawn with no clock.
            inner = self.builder("fast")

            def build(ctx):
                self.updates.append((child, "built", {}))
                return inner(ctx)

            return build

        for order in (("diff", "repo"), ("repo", "diff")):
            with self.subTest(order=order):
                self.updates = []
                for f in self.run_dir.iterdir():
                    f.unlink()
                pair = make_pair(slot_order=order, run_id="run-" + order[0])
                result = self.run_pair(
                    pair,
                    {"diff": logged("diff"), "repo": logged("repo")},
                    exporter=self.exporter(),
                )
                self.assertEqual(
                    {c: r["disposition"] for c, r in result.items()},
                    {"diff": "ran", "repo": "ran"},
                )
                events = [(c, d) for c, d, _ in self.updates]
                # Both setups end before either child is launched.
                built = [i for i, (_, d) in enumerate(events) if d == "built"]
                first_launch = events.index((order[0], "launched"))
                self.assertEqual(len(built), 2, events)
                self.assertLess(max(built), first_launch, events)
                # Both are launched, in slot order, before either is reaped.
                rest = [e for e in events if e[1] != "built"]
                self.assertEqual(
                    rest[:2], [(order[0], "launched"), (order[1], "launched")]
                )
                self.assertEqual(sorted(rest[2:]), [("diff", "ran"), ("repo", "ran")])
                # Neither child process runs before both setups are over. The
                # timings are rounded to the millisecond, hence the 0.002 slack.
                timings = {c: self.done(c)["timings"] for c in order}
                setups_over = max(
                    t["started_at"] - t["queue_s"] for t in timings.values()
                )
                for c in order:
                    self.assertGreaterEqual(
                        self.out(c)["start"], setups_over - 0.002, c
                    )
                self.assertEqual([self.done(c)["slot"] for c in order], [0, 1])
                for c in order:
                    t = self.done(c)["timings"]
                    for k in ("prep_s", "queue_s", "dispatch_s", "elapsed_s"):
                        self.assertGreaterEqual(t[k], 0, (c, k))
                self.assertEqual(self.exports_left(), [])

    def test_setup_failure_on_one_child_still_runs_the_other(self):
        def broken(ctx):
            raise RuntimeError("the arm could not be assembled")

        result = self.run_pair(
            make_pair(),
            {"diff": self.builder("fast"), "repo": broken},
            exporter=self.exporter(),
        )
        self.assertEqual(result["diff"]["disposition"], "ran")
        self.assertEqual(result["repo"]["disposition"], "failed")
        self.assertIn("setup", result["repo"]["reason"])
        self.assertEqual(self.terminal_updates(), {"diff": "ran", "repo": "failed"})
        self.assertNotIn("repo", [c for c, d, _ in self.updates if d == "launched"])
        self.assertEqual(self.exports_left(), [])
        self.assertEqual(self.flushes, 1)

    def test_nonzero_exit_is_failed(self):
        result = self.run_pair(
            make_pair(),
            {
                "diff": self.builder("fast"),
                "repo": self.builder("fast", env=dict(os.environ, FAKE_EXIT="3")),
            },
        )
        self.assertEqual(result["repo"]["disposition"], "failed")
        self.assertEqual(result["repo"]["exit_code"], 3)

    def test_a_deadline_already_past_never_starts(self):
        pair = make_pair(deadline_s=-5)
        result = self.run_pair(
            pair, {"diff": self.builder("fast"), "repo": self.builder("fast")}
        )
        self.assertEqual(
            {c: r["disposition"] for c, r in result.items()},
            {"diff": "timed-out", "repo": "timed-out"},
        )
        self.assertFalse([u for u in self.updates if u[1] == "launched"])

    def test_setup_that_outlasts_the_deadline_never_starts_a_child(self):
        def slow(ctx):
            time.sleep(2.2)
            return self.builder("fast")(ctx)

        result = self.run_pair(
            make_pair(deadline_s=2), {"diff": self.builder("fast"), "repo": slow}
        )
        self.assertEqual(
            {c: r["disposition"] for c, r in result.items()},
            {"diff": "timed-out", "repo": "timed-out"},
        )
        self.assertEqual(result["diff"]["reason"], "deadline passed before launch")
        self.assertNotIn("slot", result["diff"])
        self.assertFalse([u for u in self.updates if u[1] == "launched"])

    def test_a_failed_spawn_has_no_slot_and_no_output(self):
        def missing(ctx):
            return launcher.ChildSpec(argv=[str(self.tmp / "no-such-cli")])

        result = self.run_pair(
            make_pair(), {"diff": self.builder("fast"), "repo": missing}
        )
        self.assertEqual(result["repo"]["disposition"], "failed")
        self.assertIn("spawn", result["repo"]["reason"])
        self.assertNotIn("slot", result["repo"])
        self.assertNotIn("slot", self.done("repo"))
        self.assertNotIn("slot", self.terminal_data("repo"))
        for suffix in ("out", "err", "reads"):
            self.assertFalse((self.run_dir / f"repo.{suffix}").exists(), suffix)
        self.assertEqual(self.done("diff")["disposition"], "ran")
        self.assertIn("slot", self.done("diff"))

    def test_a_killed_childs_timings_leave_out_the_kill_grace(self):
        result = launcher.run_pair(
            make_pair(deadline_s=2),
            self.run_dir,
            {"diff": self.builder("fast"), "repo": self.builder("stubborn", "PIDS")},
            self.queue,
            self.flush,
            self.workspaces,
            kill_grace=4.0,
        )
        self.assertEqual(result["repo"]["disposition"], "timed-out")
        t = self.done("repo")["timings"]
        # The child ignores SIGTERM, so the kill takes the whole grace; the
        # deadline is at most 2s out, so dispatch_s stays well under it.
        self.assertLess(t["dispatch_s"], 3.0)
        self.assertLess(t["ended_at"] - t["started_at"], 3.0)


class Hardening(LaunchCase):
    def test_a_failed_flush_is_written_to_launch_json(self):
        def broken_flush():
            raise RuntimeError("store unreachable")

        launcher.run_pair(
            make_pair(),
            self.run_dir,
            {"diff": self.builder("fast"), "repo": self.builder("fast")},
            self.queue,
            broken_flush,
            self.workspaces,
            kill_grace=0.5,
        )
        state = json.loads((self.run_dir / "launch.json").read_text())
        self.assertEqual(state["status"], "done")
        self.assertIn("flush: store unreachable", state["errors"])

    def test_an_export_that_ignores_sigterm_is_killed(self):
        pidfile = self.tmp / "export.pid"
        snapshot = self.tmp / "stubborn-snapshot.py"
        snapshot.write_text(
            textwrap.dedent(
                f"""\
                import os, signal, time
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                with open({str(pidfile)!r}, "w") as fh:
                    fh.write(str(os.getpid()))
                time.sleep(300)
                """
            )
        )
        stop = lambda: "deadline passed" if pidfile.exists() else None  # noqa: E731
        with (
            mock.patch.object(launcher, "SNAPSHOT", snapshot),
            mock.patch.object(launcher, "KILL_GRACE_S", 0.2),
        ):
            began = time.time()
            with self.assertRaisesRegex(launcher.SetupError, "export deadline passed"):
                launcher.SnapshotExporter("cap", 1800).build(os.getpid(), stop)
        self.assertLess(time.time() - began, 20)
        self.assertFalse(pid_alive(int(pidfile.read_text())))


class Detach(LaunchCase):
    def test_diff_done_appears_before_the_slow_repo_child_finishes(self):
        result = {}
        t = threading.Thread(
            target=lambda: result.update(
                self.run_pair(
                    make_pair(),
                    {"diff": self.builder("fast"), "repo": self.builder("slow", "3")},
                )
            )
        )
        t.start()
        try:
            deadline = time.time() + 10
            while not (self.run_dir / "diff.done").exists() and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue((self.run_dir / "diff.done").exists())
            self.assertFalse((self.run_dir / "repo.done").exists())
            self.assertTrue((self.run_dir / "diff.out").exists())
            self.assertEqual(self.done("diff")["disposition"], "ran")
        finally:
            t.join(30)
        self.assertEqual(result["repo"]["disposition"], "ran")


class JudgedOutput(LaunchCase):
    def test_either_childs_output_is_judged_by_one_rule(self):
        # The fake prints JSON, which is no review.
        builders = {"diff": self.builder("fast"), "repo": self.builder("fast")}
        for judge, disposition in ((launcher.judge_output, "failed"), (None, "ran")):
            with self.subTest(disposition=disposition):
                self.updates = []
                for f in self.run_dir.iterdir():
                    f.unlink()
                self.run_pair(make_pair(), builders, judge=judge)
                self.assertEqual(
                    self.terminal_updates(), {"diff": disposition, "repo": disposition}
                )
                reason = "no REVIEW_COMPLETE line and no findings"
                for child in ("diff", "repo"):
                    done = self.done(child)
                    self.assertEqual(done["disposition"], disposition)
                    self.assertEqual(done["exit_code"], 0)
                    if judge is None:
                        self.assertNotIn("rejected", done)
                        continue
                    self.assertEqual(
                        done["rejected"], {"class": "error", "reason": reason}
                    )
                    self.assertEqual(
                        self.terminal_data(child)["reason"],
                        f"output rejected: {reason}",
                    )

    def test_the_stored_kind_never_quotes_the_child(self):
        for out, err, kind in (
            (b"Please log in as me@example.com\n", b"", "auth"),
            (b"panic: secret path\n", b"", "crashed"),
            (b"NO INPUT\n", b"", "NO INPUT"),
            (b"x.py:1 bug\n", b"error: failed to load skill: me\n", "startup failed"),
            (b"", b"", "empty output"),
            (None, b"", "no output"),
        ):
            with self.subTest(kind=kind):
                rejected = launcher.judge_output(out, err)
                self.assertEqual(launcher.rejection_kind(rejected), kind)


class Deadline(LaunchCase):
    def test_child_past_its_deadline_is_killed_with_its_group(self):
        pair = make_pair(deadline_s=2)
        result = self.run_pair(
            pair,
            {"diff": self.builder("fast"), "repo": self.builder("hang", "PIDS")},
            exporter=self.exporter(),
        )
        self.assertEqual(result["diff"]["disposition"], "ran")
        self.assertEqual(result["repo"]["disposition"], "timed-out")
        self.assertEqual(self.terminal_updates()["repo"], "timed-out")
        pids = [int(p) for p in self.pids.read_text().split()]
        self.assertEqual(len(pids), 2)
        for pid in pids:
            self.assertFalse(pid_alive(pid), pid)
        self.assertEqual(self.exports_left(), [])


HELPER = textwrap.dedent(
    """\
    import importlib.util, json, sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("launcher_helper", sys.argv[1])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["launcher_helper"] = mod
    spec.loader.exec_module(mod)
    args = json.loads(sys.argv[2])
    def builder(*a):
        def build(ctx):
            return mod.ChildSpec(argv=[sys.executable, args["fake"], *a])
        return build
    def queue(pk, child, disposition, data):
        with open(args["updates"], "a") as fh:
            fh.write(json.dumps([child, disposition]) + "\\n")
    mod.run_pair(
        args["pair"], Path(args["run_dir"]),
        {"diff": builder("hang", args["pids"]), "repo": builder("hang", args["pids"])},
        queue, lambda: None, Path(args["workspaces"]),
        exporter=mod.SnapshotExporter(
            args["capture"], 1800, exports=Path(args["exports"]),
            store=Path(args["store"])),
        kill_grace=0.5,
    )
    """
)


class Cancel(LaunchCase):
    def test_sigterm_to_the_launcher_leaves_nothing_running(self):
        helper = self.tmp / "helper.py"
        helper.write_text(HELPER)
        updates = self.tmp / "updates.jsonl"
        args = dict(
            pair=make_pair(),
            run_dir=str(self.run_dir),
            fake=str(self.fake),
            pids=str(self.pids),
            updates=str(updates),
            workspaces=str(self.workspaces),
            capture=self.capture(),
            exports=str(self.exports),
            store=str(self.store),
        )
        proc = subprocess.Popen(
            [sys.executable, str(helper), str(LAUNCHER), json.dumps(args)]
        )
        try:
            deadline = time.time() + 20
            while time.time() < deadline:
                if self.pids.exists() and len(self.pids.read_text().split()) == 4:
                    break
                time.sleep(0.05)
            self.assertEqual(len(self.pids.read_text().split()), 4)
            self.assertNotEqual(self.exports_left(), [])
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(30), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
        for c in ("diff", "repo"):
            self.assertEqual(self.done(c)["disposition"], "abandoned")
        lines = [json.loads(x) for x in updates.read_text().splitlines()]
        self.assertEqual({c for c, d in lines if d == "abandoned"}, {"diff", "repo"})
        for pid in (int(p) for p in self.pids.read_text().split()):
            self.assertFalse(pid_alive(pid), pid)
        self.assertEqual(self.exports_left(), [])
        os.chmod(self.workspaces, 0o700)
        self.assertEqual(list(self.workspaces.iterdir()), [])

    def test_a_cancel_during_setup_launches_nothing(self):
        called = []

        def cancelling(ctx):
            # The handler run_pair installed marks the run cancelled.
            os.kill(os.getpid(), signal.SIGTERM)
            return self.builder("fast")(ctx)

        def repo(ctx):
            called.append("repo")
            return self.builder("fast")(ctx)

        result = self.run_pair(
            make_pair(), {"diff": cancelling, "repo": repo}, exporter=self.exporter()
        )
        self.assertEqual(
            {c: r["disposition"] for c, r in result.items()},
            {"diff": "abandoned", "repo": "abandoned"},
        )
        self.assertEqual(called, [])
        self.assertFalse([u for u in self.updates if u[1] == "launched"])
        for c in ("diff", "repo"):
            self.assertNotIn("slot", self.done(c))
            self.assertFalse((self.run_dir / f"{c}.out").exists(), c)
        self.assertEqual(self.flushes, 1)
        self.assertEqual(self.exports_left(), [])
        os.chmod(self.workspaces, 0o700)
        self.assertEqual(list(self.workspaces.iterdir()), [])


class PublishedText(LaunchCase):
    """A child's own directories never reach `<child>.out`."""

    def test_each_spelling_of_a_root_and_what_follows_it(self):
        ws = "/t/children/diff-a1_b"
        roots = [Path(ws + "/cwd"), Path("/t/exports/ex 1"), Path(ws)]
        encoded = "".join(f"%{ord(c):02x}" for c in ws + "/cwd/")
        for text, want in (
            (f"see {ws}/cwd/src/a.py:3", "see src/a.py:3"),
            (f"[a]({ws}/cwd/src/a.py#L3-L9)", "[a](src/a.py#L3-L9)"),
            (f"file://{ws}/cwd/src/a%20b.py#L3", "src/a%20b.py#L3"),
            (f"FILE:{ws}/cwd/a.py file://localhost{ws}/cwd/b.py", "a.py b.py"),
            (f"profile:{ws}/cwd/a.py", "profile:a.py"),
            (f"file://{encoded}src/a.py", "src/a.py"),
            ("file:///t%2Fchildren%2Fdiff-a1%5Fb%2fcwd%2Fa.py", "a.py"),
            ("/t/exports/ex 1/a.py file:///t/exports/ex%201/a.py", "a.py a.py"),
            # The input a prompt points at is outside the cwd.
            (f"{ws}/input/input:12", "input/input:12"),
            # The directory itself.
            (f"in {ws}/cwd. ({ws}/cwd/) {ws}/cwd", "in .. (./) ."),
            (f"{ws}/cwd/", "./"),
            # A glob under it stays a relative glob.
            (f"{ws}/cwd/*.py {ws}/cwd/**/*.py", "./*.py ./**/*.py"),
            (f"file://{ws}/cwd/*.py file://{encoded}*.py", "./*.py ./*.py"),
            (f"{ws}%2Fcwd%2F?.py", "./?.py"),
            (f"**{ws}/cwd/**", "**./**"),
            # A root inside a longer path goes too: left in, it names the arm.
            (f"/backup{ws}/cwd/a.py", "/backupa.py"),
            # Other paths, a longer name included.
            ("/t/children/diff-a1_bc/cwd/a.py", None),
            ("/t/exports/ex 1.bak/a.py", None),
            ("/usr/lib/a.py file:///etc/hosts src/cwd/a.py", None),
        ):
            with self.subTest(text=text):
                got = launcher.strip_roots(text.encode(), roots)
                self.assertEqual(got.decode(), text if want is None else want)
        # Bytes that are not UTF-8 pass through.
        got = launcher.strip_roots(b"\xff " + ws.encode() + b"/cwd/\xe9.py", roots)
        self.assertEqual(got, b"\xff \xe9.py")

    def test_both_arms_publish_repo_relative_text_and_keep_the_raw_bytes(self):
        # The launcher is handed a symlink and the child sees the real path.
        real = self.tmp / "real-children"
        real.mkdir()
        self.workspaces.symlink_to(real)
        self.addCleanup(os.chmod, real, 0o700)
        wrote = {}

        def build(collects):
            def builder(ctx):
                cwd = ctx.workspace / "cwd"
                cwd.mkdir()
                roots = [cwd, cwd.resolve()]
                if ctx.export_path is not None:
                    roots.append(ctx.export_path)
                text = "".join(
                    f"{r}/src/a.py:1 [x](file://{quote(str(r))}/src/a.py#L1)\n"
                    for r in roots
                )
                text += "/usr/lib/other.py:4 stays\n"
                wrote[ctx.child] = (text, len(roots))

                def collect(stdout, exit_code):
                    return launcher.Collected(
                        out=stdout.read_bytes(), usage=launcher.UNKNOWN_USAGE
                    )

                return launcher.ChildSpec(
                    argv=[
                        sys.executable,
                        "-c",
                        "import sys; sys.stdout.write(sys.argv[1])",
                        text,
                    ],
                    cwd=cwd,
                    collect=collect if collects else None,
                )

            return builder

        # One arm publishes its stdout, the other what its collect hook gave.
        self.run_pair(
            make_pair(),
            {"diff": build(False), "repo": build(True)},
            exporter=self.exporter(),
        )
        self.assertEqual(wrote["repo"][1], 3)
        for child, (text, roots) in wrote.items():
            published = (self.run_dir / f"{child}.out").read_text()
            self.assertEqual(
                published,
                "src/a.py:1 [x](src/a.py#L1)\n" * roots + "/usr/lib/other.py:4 stays\n",
            )
            raw = self.run_dir / f"{child}.raw"
            self.assertEqual(raw.read_text(), text)
            self.assertEqual(raw.stat().st_mode & 0o777, 0o600)


@unittest.skipIf(os.geteuid() == 0, "root reads every directory")
class Isolation(LaunchCase):
    def test_a_child_cannot_find_or_open_its_siblings_input(self):
        seen = {}

        def repo(ctx):
            (ctx.input_dir / "secret").write_text("repo-only")
            seen["repo"] = ctx
            return launcher.ChildSpec(argv=[sys.executable, str(self.fake), "fast"])

        def diff(ctx):
            seen["diff"] = ctx
            return launcher.ChildSpec(argv=[sys.executable, str(self.fake), "sibling"])

        result = self.run_pair(make_pair(), {"diff": diff, "repo": repo})
        self.assertEqual(result["diff"]["disposition"], "ran")
        tried = self.out("diff")["tried"]
        self.assertEqual(tried["list_parent"], "PermissionError")
        for guess in ("repo", "repo-input", "input"):
            self.assertIn(tried[guess], ("FileNotFoundError", "PermissionError"))
        self.assertNotIn("repo-only", (self.run_dir / "diff.out").read_text())
        ws = {c: seen[c].workspace for c in ("diff", "repo")}
        self.assertNotEqual(ws["diff"], ws["repo"])
        raw = json.loads((self.run_dir / "diff.raw").read_text())
        self.assertEqual(raw["cwd"], str(ws["diff"]))
        # Workspaces are removed at the end of the run.
        self.assertFalse(ws["diff"].exists() or ws["repo"].exists())


FORBIDDEN = (
    "argv",
    "arg",
    "args",
    "cmd",
    "command",
    "commands",
    "exec",
    "program",
    "shell",
    "cwd",
    "workdir",
    "working",
    "env",
    "environ",
    "environment",
)


class NoCommandInput(unittest.TestCase):
    def test_no_subcommand_option_accepts_argv_a_command_a_cwd_or_env(self):
        parser = trial.build_parser()
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        self.assertEqual(len(subs), 1)
        self.assertIn("launch", subs[0].choices)
        for name, sub in subs[0].choices.items():
            for action in sub._actions:
                if isinstance(action, argparse._HelpAction):
                    continue
                words: set = set()
                for s in [action.dest, *action.option_strings]:
                    words.update(
                        w for w in s.strip("-").replace("_", "-").split("-") if w
                    )
                bad = words & set(FORBIDDEN)
                self.assertFalse(
                    bad, f"{name} {action.option_strings or action.dest}: {bad}"
                )
                self.assertNotIn(
                    action.nargs,
                    ("*", "+", argparse.REMAINDER),
                    f"{name} {action.dest} takes a list",
                )


RUBRIC = ROOT / "skills" / "co-review" / "review_prompt.md"
CLI_VERSION = "9.9.9"


class LaunchCli(LaunchCase):
    def setUp(self):
        super().setUp()
        # Every test here may replace builders; the shipped ones come back.
        patch = mock.patch.dict(trial.ARM_BUILDERS)
        patch.start()
        self.addCleanup(patch.stop)
        self.real_verified_version = trial.verified_version
        # The gate's version check has its own tests; here every CLI is
        # verified unless a test says otherwise.
        verified = mock.patch.object(
            trial, "verified_version", return_value=CLI_VERSION
        )
        verified.start()
        self.addCleanup(verified.stop)

    def write_pair(self, pair):
        path = self.tmp / "pair.json"
        path.write_text(json.dumps({"outcome": "reserved", "pair": pair}))
        return path

    def write_input(self, body=b"diff --git a/x b/x\n"):
        path = self.tmp / "review-input"
        path.write_bytes(RUBRIC.read_bytes() + body)
        return path

    def launch_args(self, pair, run_dir, review_input=None):
        return trial.build_parser().parse_args(
            [
                "launch",
                "--pair",
                str(self.write_pair(pair)),
                "--capture",
                "f" * 16 + "-20261207T000000Z-abcdef",
                "--input",
                str(review_input or self.write_input()),
                "--run-dir",
                str(run_dir),
            ]
        )

    def test_an_unverified_cli_version_launches_nothing(self):
        trial.ARM_BUILDERS["codex"] = {
            "diff": lambda ctx: None,
            "repo": lambda ctx: None,
        }
        run_dir = self.tmp / "unverified"
        with (
            mock.patch.object(trial, "verified_version", return_value=None),
            mock.patch.object(trial, "detach", side_effect=AssertionError("ran")),
        ):
            with self.assertRaisesRegex(trial.TrialError, "not verified"):
                trial.cmd_launch(self.launch_args(make_pair(), run_dir))
        self.assertFalse(any(run_dir.iterdir()) if run_dir.exists() else False)

    def test_refuses_a_reviewer_with_no_arm_builders(self):
        with mock.patch.dict(trial.ARM_BUILDERS, {}, clear=True):
            with self.assertRaisesRegex(trial.TrialError, "no arm builders"):
                trial.cmd_launch(self.launch_args(make_pair(), self.tmp / "new"))
        self.assertFalse((self.tmp / "new").exists())

    def test_refuses_a_partial_arm_builders_entry(self):
        build = self.builder("fast")
        for entry in (
            {"diff": build},
            {"repo": build},
            {"diff": build, "repo": None},
            {"diff": build, "repo": build, "extra": build},
        ):
            with mock.patch.dict(trial.ARM_BUILDERS, {"codex": entry}):
                with self.assertRaisesRegex(trial.TrialError, "each of diff, repo"):
                    trial.cmd_launch(self.launch_args(make_pair(), self.tmp / "p"))
        self.assertFalse((self.tmp / "p").exists())

    def test_refuses_an_input_that_does_not_open_with_the_rubric(self):
        bad = self.tmp / "bad-input"
        for data in (b"", b"diff --git a/x b/x\n", RUBRIC.read_bytes()):
            bad.write_bytes(data)
            with self.assertRaisesRegex(trial.TrialError, "review"):
                trial.cmd_launch(
                    self.launch_args(make_pair(), self.tmp / "i", review_input=bad)
                )
        self.assertFalse((self.tmp / "i").exists())

    def test_refuses_a_bad_pair_or_a_used_run_dir(self):
        # A non-empty builder map, so each case reaches the check it names
        # instead of stopping at "no arm builders".
        trial.ARM_BUILDERS["codex"] = {
            "diff": lambda ctx: None,
            "repo": lambda ctx: None,
        }
        bad = make_pair()
        bad["slot_order"] = ["diff", "diff"]
        (self.run_dir / "stale").write_text("x")
        for pair, run_dir, message in (
            (bad, self.tmp / "a", "slot_order"),
            (dict(make_pair(), slot_order=["diff", 1]), self.tmp / "c", "slot_order"),
            (
                dict(
                    make_pair(),
                    pair_key=dict(make_pair()["pair_key"], trial_version="x"),
                ),
                self.tmp / "b",
                "is not from",
            ),
            (make_pair(), self.run_dir, "run dir must not exist or be empty"),
        ):
            args = self.launch_args(pair, run_dir)
            with self.assertRaisesRegex(trial.TrialError, message):
                trial.cmd_launch(args)

    def test_refuses_a_pair_that_has_already_launched(self):
        trial.ARM_BUILDERS["codex"] = {
            "diff": lambda ctx: None,
            "repo": lambda ctx: None,
        }
        for i, disposition in enumerate(("launched", "ran", None)):
            pair = make_pair()
            if disposition is None:
                del pair["children"]["repo"]["disposition"]
            else:
                pair["children"]["repo"]["disposition"] = disposition
            run_dir = self.tmp / f"again-{i}"
            with self.subTest(disposition=disposition):
                with self.assertRaisesRegex(trial.TrialError, "already launched"):
                    trial.cmd_launch(self.launch_args(pair, run_dir))
                self.assertFalse(run_dir.exists())

    def test_refuses_a_pair_whose_model_is_missing_or_not_the_pinned_one(self):
        # A protocol that names a model, as the retired ones do.
        proto = trial.load_protocol(trial.DEFAULT_PROTOCOL)
        proto["models"]["reviewers"] = {"codex": "gpt-6.1-terra"}
        pinned = mock.patch.object(trial, "active_protocol", return_value=proto)
        pinned.start()
        self.addCleanup(pinned.stop)
        trial.ARM_BUILDERS["codex"] = {
            "diff": lambda ctx: None,
            "repo": lambda ctx: None,
        }
        unmodelled = make_pair()
        del unmodelled["model"]
        other = make_pair()
        other["model"]["model_id"] = "gpt-6-astra"
        for pair, message in (
            (unmodelled, "model needs a non-empty"),
            (other, "pins gpt-6.1-terra, co-review resolves gpt-6-astra"),
        ):
            run_dir = self.tmp / "no-model"
            with (
                self.subTest(message),
                mock.patch.object(trial, "detach", side_effect=AssertionError("ran")),
            ):
                with self.assertRaisesRegex(trial.TrialError, message):
                    trial.cmd_launch(self.launch_args(pair, run_dir))
                self.assertFalse(run_dir.exists())

    def test_a_failed_fork_refuses_instead_of_running_inline(self):
        trial.ARM_BUILDERS["codex"] = {
            "diff": lambda ctx: None,
            "repo": lambda ctx: None,
        }
        args = self.launch_args(make_pair(), self.tmp / "fork")
        with (
            mock.patch.object(trial, "detach", return_value="inline"),
            mock.patch.object(
                trial.launcher, "run_pair", side_effect=AssertionError("ran inline")
            ),
        ):
            with self.assertRaisesRegex(trial.TrialError, "fork failed"):
                trial.cmd_launch(args)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                code = trial.main(
                    [
                        "launch",
                        "--pair",
                        str(args.pair),
                        "--capture",
                        args.capture,
                        "--input",
                        str(args.input),
                        "--run-dir",
                        str(args.run_dir),
                    ]
                )
            self.assertEqual(code, 2)

    def test_an_unusable_workspace_root_fails_before_detaching(self):
        trial.ARM_BUILDERS["codex"] = {
            "diff": lambda ctx: None,
            "repo": lambda ctx: None,
        }
        blocker = self.tmp / "not-a-dir"
        blocker.write_text("x")
        args = self.launch_args(make_pair(), self.tmp / "fresh")
        with (
            mock.patch.object(trial, "state_root", return_value=blocker),
            mock.patch.object(trial, "detach", side_effect=AssertionError("detached")),
        ):
            with self.assertRaisesRegex(trial.TrialError, "unusable workspace root"):
                trial.cmd_launch(args)

    def test_only_agy_exports_use_verified_exclusions(self):
        pair = make_pair()
        record = dict(
            pair["pair_key"],
            reviewer="agy",
            passed=True,
            cli_version="1.5.30",
            extra_exclusions=["AGENTS.md", "GEMINI.md"],
        )
        with (
            mock.patch.object(trial, "current_record", return_value=record),
            mock.patch.object(trial, "detach", return_value="parent"),
            mock.patch.object(trial, "emit"),
            mock.patch.object(trial.launcher, "SnapshotExporter") as exporter,
        ):
            trial.cmd_launch(self.launch_args(pair, self.tmp / "codex"))
            self.assertIsNone(exporter.call_args.kwargs["exclude_file"])
            pair["pair_key"]["reviewer"] = "agy"
            pair["model"]["model_id"] = "Gemini 4 Hydrogen (High)"
            trial.cmd_launch(self.launch_args(pair, self.tmp / "agy"))
            path = exporter.call_args.kwargs["exclude_file"]
            self.assertEqual(path.read_text(), "AGENTS.md\nGEMINI.md\n")
            # Fewer is a pass; a file the protocol does not list is not.
            record["extra_exclusions"] = ["AGENTS.md", "CLAUDE.md"]
            with self.assertRaisesRegex(trial.TrialError, "exclusions"):
                trial.cmd_launch(self.launch_args(pair, self.tmp / "drift"))
            self.assertEqual(exporter.call_count, 2)

    def test_a_keyed_launch_needs_the_reserved_familys_record(self):
        proto = trial.load_protocol(trial.DEFAULT_PROTOCOL)
        pair = make_pair()
        pair["pair_key"]["reviewer"] = "agy"
        pair["model"] = {
            "model_id": "gemini-4-hydrogen-high",
            "model_family": "gemini-4-hydrogen",
            "effort": "high",
        }
        now = {"model_id": "gemini-4-neon-high", "model_family": "gemini-4-neon",
               "effort": "high"}  # fmt: skip
        keyed = trial.state_root() / "verification" / "agy" / CLI_VERSION
        keyed.mkdir(parents=True)

        shared = {
            "trial_version": "repo-access-v3",
            "reviewer": "agy",
            "cli_version": CLI_VERSION,
            "passed": True,
            "binding_sha256": trial.isolation_binding_sha256(proto, "agy"),
        }
        (keyed / "structural.json").write_text(json.dumps(shared))

        def verified(family):
            record = dict(shared, model_family=family, extra_exclusions=["GEMINI.md"])
            (keyed / f"{family}.json").write_text(json.dumps(record))

        verified("gemini-4-neon")
        with (
            mock.patch.object(trial, "verified_version", self.real_verified_version),
            mock.patch.object(trial, "run_version", return_value=CLI_VERSION),
            mock.patch.object(
                trial.driver._DISPATCH, "resolve_reviewer", return_value=now
            ) as resolve,
            mock.patch.object(trial, "detach", return_value="parent") as detach,
            mock.patch.object(trial, "emit"),
            mock.patch.object(trial.launcher, "SnapshotExporter") as exporter,
        ):
            with self.assertRaisesRegex(trial.TrialError, "not verified"):
                trial.cmd_launch(self.launch_args(pair, self.tmp / "refused"))
            detach.assert_not_called()
            verified("gemini-4-hydrogen")
            trial.cmd_launch(self.launch_args(pair, self.tmp / "launched"))
            detach.assert_called_once()
            # The protocol's whole list, though the record names one of its files.
            excluded = exporter.call_args.kwargs["exclude_file"]
            self.assertEqual(excluded.read_text(), "AGENTS.md\nGEMINI.md\n")
            resolve.assert_not_called()

    def test_launch_detaches_and_finishes_both_children(self):
        helper = self.tmp / "cli.py"
        helper.write_text(
            textwrap.dedent(
                f"""\
            import importlib.util, sys
            spec = importlib.util.spec_from_file_location("trial_cli", {str(SCRIPT)!r})
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            def build(ctx):
                return mod.launcher.ChildSpec(
                    argv=[sys.executable, "-c", "print('REVIEW_COMPLETE: PASS')"],
                    store_data=ctx.pair["model"],
                )
            mod.ARM_BUILDERS["codex"] = {{"diff": build, "repo": build}}
            mod.verified_version = lambda reviewer, proto, family=None: {CLI_VERSION!r}
            sys.exit(mod.main(sys.argv[1:]))
            """
            )
        )
        self.capture()
        run_dir = self.tmp / "cli-run"
        env = dict(
            os.environ,
            HOME=str(self.home),
            CO_REVIEW_TRIAL_HOME=str(self.tmp),
            GIT_ALLOW_PROTOCOL="file",
        )
        p = subprocess.run(
            [
                sys.executable,
                str(helper),
                "launch",
                "--pair",
                str(self.write_pair(make_pair())),
                "--capture",
                "f" * 16 + "-20261207T000000Z-abcdef",
                "--input",
                str(self.write_input()),
                "--run-dir",
                str(run_dir),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(
            json.loads(p.stdout), {"detached": True, "run_dir": str(run_dir)}
        )
        state = {}
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                state = json.loads((run_dir / "launch.json").read_text())
            except (OSError, ValueError):
                state = {}
            if state.get("status") == "done":
                break
            time.sleep(0.05)
        self.assertEqual(state.get("status"), "done", state)
        self.assertEqual(
            {c: r["disposition"] for c, r in state["children"].items()},
            {"diff": "ran", "repo": "ran"},
        )
        outbox = self.home / ".claude" / "co-review-trial" / "outbox"
        queued = [json.loads(f.read_text()) for f in sorted(outbox.glob("*.json"))]
        self.assertEqual(
            sorted((q["child"], q["disposition"]) for q in queued),
            sorted(
                [
                    ("diff", "launched"),
                    ("diff", "ran"),
                    ("repo", "launched"),
                    ("repo", "ran"),
                ]
            ),
        )
        # Every update carries the verified version the pair ran on.
        self.assertEqual({q["data"]["cli_version"] for q in queued}, {CLI_VERSION})
        # And the model and effort its builder set, which audit then accepts.
        pair = make_pair()
        for q in queued:
            self.assertEqual(
                {k: q["data"][k] for k in trial.accounting.MODEL_FIELDS}, pair["model"]
            )
            if q["disposition"] == "ran":
                self.assertIn("started_at", q["data"])
                pair["children"][q["child"]]["data"] = q["data"]
        self.assertEqual(
            trial.accounting.model_checks({"codex": [pair]}),
            {"model_mismatch": [], "model_unrecorded": []},
        )
        # And the protocol and plugin it ran under.
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        shas = {
            side: hashlib.sha256(
                (trial.PROTOCOL_DIR / f"repo-access-v3.{side}.json").read_bytes()
            ).hexdigest()
            for side in ("core", "ops")
        }
        for q in queued:
            self.assertEqual(
                {k: q["data"][k] for k in trial.accounting.STAMPS},
                {
                    "core_sha256": shas["core"],
                    "ops_sha256": shas["ops"],
                    "plugin_version": plugin["version"],
                },
            )
        self.assertEqual(oct(run_dir.stat().st_mode & 0o777), "0o700")
        # launch.json reads done before the detached flush runs; wait for
        # its receipt so it does not write into HOME during cleanup.
        receipt = self.home / ".claude" / "co-review-trial" / "last-flush.log"
        end = time.time() + 30
        while not receipt.exists() and time.time() < end:
            time.sleep(0.05)
        self.assertTrue(receipt.exists())


if __name__ == "__main__":
    unittest.main()
