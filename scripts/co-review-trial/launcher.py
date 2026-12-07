"""Run both children of one reserved trial pair from one start barrier.

co-review-trial.py loads this file by path (its directory has a hyphen) and
calls run_pair() from its detached `launch` subcommand. The design is
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "Eligibility and
assignment" and "Outcomes"; the issue is #1760.

run_pair() is reviewer-agnostic. It takes one Builder per child, which turns
the child's prepared ChildContext into a ChildSpec (argv, cwd, env, stdin).
The builders are internal functions (#1766); no CLI entry point accepts an
argv, a command, a cwd or an environment, and tests pass fake CLIs here.

## One run

1. Reclaim expired exports a dead launcher left behind (`exporter.reclaim`).
2. Setup, per child in the fixed order diff, repo: a private workspace, the
   repo child's snapshot export, then the builder. A setup failure ends that
   child `failed` and never stops its sibling. A deadline already past ends it
   `timed-out`.
3. The start barrier: once both setups are over, every child that set up is
   spawned in the reservation's slot order, back to back, each in its own
   session and process group. Each is recorded `launched` in the outbox, and
   the repo child's export is leased to its pid.
4. Each child is polled until it exits (`ran` on exit 0, else `failed`) or
   its deadline passes (`timed-out`: SIGTERM to the group, then SIGKILL after
   KILL_GRACE_S). SIGTERM, SIGINT or SIGHUP to the launcher ends every child
   not yet terminal as `abandoned`.
5. When a child is terminal: its group is killed to sweep stragglers, the
   process is reaped, its output is copied into the run dir, its export is
   released, `<child>.done` is written and its terminal update is queued.
   The diff child's files land as soon as it is terminal, so a caller waits on
   `diff.done` and never on the repo child.
6. At exit, in a `finally`: any child still open is killed and ended
   `abandoned`, every export is released, every workspace is removed, and the
   outbox flush is started (`flush --detach`).

## The run dir

    <run_dir>/launch.json      {"pid", "pair_key", "slot_order", "status":
                               "running"|"done", "children": {child: done}}
    <run_dir>/<child>.out      the child's stdout (its findings)
    <run_dir>/<child>.err      the child's stderr
    <run_dir>/<child>.reads    the child's read log, when its reader wrote one
    <run_dir>/<child>.done     {"child", "disposition", "reason"?, "exit_code"?,
                               "slot"?, "timings": {...}}, written after the .out

`<child>.done` is written once that child is terminal (ran, failed, timed-out
or abandoned), atomically and last, so its presence means the other files for
that child are complete. `.out`, `.err` and `.reads` exist only for a child
that was spawned, and `slot` only for one that was. `launch.json` reaches
`"status": "done"` once both children are terminal.

## Isolation

Each child's workspace is a fresh 0700 directory with a random name under
WORKSPACES (0300: the owner can create and remove entries by name but cannot
list it), holding `input/` (0700), the output files and the read log. Nothing
in a child's argv, cwd or environment names its sibling's workspace. This
stops a child from finding its sibling's input by path, not a same-user
process that learns the path another way (/proc/<pid>/cmdline): the
reviewers' own file-tool confinement is that boundary.

## Timings

The launcher's own clock, epoch seconds with sub-second resolution:

- prep_s     the child's setup, its snapshot export included
- queue_s    setup end to spawn: waiting on the sibling's setup and the slot
- dispatch_s spawn to exit, or to the moment the deadline or a cancellation
             was noticed; the kill grace (up to KILL_GRACE_S) is not counted
- elapsed_s  the reservation's reserved_at to terminal, the deadline's span
- started_at, ended_at (taken before the kill), slot (0 or 1), exit_code, reason

A field with no value (a child that never started) is omitted.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

CHILDREN = ("diff", "repo")
KILL_GRACE_S = 2.0
POLL_S = 0.02
REASON_MAX = 200
SNAPSHOT = Path(__file__).resolve().parents[1] / "co-review-snapshot.py"
CANCEL_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class SetupError(Exception):
    """A child could not be set up; it ends `failed`."""


@dataclass
class ChildContext:
    """What a builder gets: everything private to one child."""

    child: str
    pair: Dict[str, Any]
    workspace: Path
    input_dir: Path
    read_log: Path
    lock: Path
    export_path: Optional[Path] = None


@dataclass
class ChildSpec:
    """What a builder returns. cwd defaults to the child's workspace; env None
    inherits the launcher's; stdin None is /dev/null."""

    argv: List[str]
    cwd: Optional[Path] = None
    env: Optional[Dict[str, str]] = None
    stdin: Optional[Path] = None


Builder = Callable[[ChildContext], ChildSpec]


@dataclass
class _Child:
    name: str
    deadline: float
    disposition: str = "reserved"
    ctx: Optional[ChildContext] = None
    spec: Optional[ChildSpec] = None
    proc: Optional[subprocess.Popen] = None
    export_id: Optional[str] = None
    prep_start: Optional[float] = None
    prep_end: Optional[float] = None
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    exit_code: Optional[int] = None
    reason: Optional[str] = None
    slot: Optional[int] = None
    files: List[Any] = field(default_factory=list)

    @property
    def terminal(self) -> bool:
        return self.disposition not in ("reserved", "launched")


# --- exports -----------------------------------------------------------------


class SnapshotExporter:
    """An export through co-review-snapshot.py: the repo child's (`purpose`
    "reviewer") or a grading run's ("grader", always the base policy, so it
    takes no exclude file). Run with this interpreter, never through `uv run`,
    so the snapshot's parent is the caller; --owner-pid is passed explicitly
    all the same."""

    def __init__(
        self,
        capture: str,
        lease_seconds: int,
        exclude_file: Optional[Path] = None,
        exports: Optional[Path] = None,
        store: Optional[Path] = None,
        purpose: str = "reviewer",
    ):
        if purpose not in ("reviewer", "grader"):
            raise ValueError(f"unknown export purpose {purpose!r}")
        if purpose == "grader" and exclude_file is not None:
            raise ValueError("a grader export always uses the base policy")
        self.capture = capture
        self.lease_seconds = lease_seconds
        self.exclude_file = exclude_file
        self.exports = exports
        self.store = store
        self.purpose = purpose

    def _cmd(self, *args: str) -> List[str]:
        cmd = [sys.executable, str(SNAPSHOT)]
        if self.store is not None:
            cmd += ["--store", str(self.store)]
        if self.exports is not None:
            cmd += ["--exports", str(self.exports)]
        return cmd + list(args)

    def _run(self, *args: str) -> str:
        p = subprocess.run(
            self._cmd(*args),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if p.returncode != 0:
            raise SetupError(f"snapshot {args[0]}: {p.stderr.strip()[:REASON_MAX]}")
        return p.stdout

    def reclaim(self) -> None:
        self._run("reclaim")

    def build(
        self, owner_pid: int, stop: Callable[[], Optional[str]]
    ) -> Tuple[str, Path]:
        """(export_id, path). `stop` returns a reason to abandon the build
        (cancellation or the deadline); the snapshot cleans up on SIGTERM."""
        args = [
            "export",
            "--capture",
            self.capture,
            "--purpose",
            self.purpose,
            "--owner-pid",
            str(owner_pid),
            "--lease-seconds",
            str(self.lease_seconds),
        ]
        if self.exclude_file is not None:
            args += ["--exclude-file", str(self.exclude_file)]
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(
                self._cmd(*args), stdin=subprocess.DEVNULL, stdout=out, stderr=err
            )
            while proc.poll() is None:
                why = stop()
                if why:
                    proc.terminate()
                    proc.wait()
                    raise SetupError(f"export {why}")
                time.sleep(POLL_S)
            out.seek(0)
            err.seek(0)
            if proc.returncode != 0:
                msg = err.read().decode("utf-8", "replace").strip()
                raise SetupError(f"export failed: {msg[:REASON_MAX]}")
            try:
                receipt = json.loads(out.read().decode("utf-8"))
                return str(receipt["export_id"]), Path(receipt["path"])
            except (ValueError, KeyError, TypeError) as exc:
                raise SetupError(f"export receipt unreadable: {exc}")

    def lease(self, export_id: str, reader_pid: int) -> None:
        self._run("lease", "--export", export_id, "--reader-pid", str(reader_pid))

    def release(self, export_id: str) -> None:
        self._run("release", "--export", export_id)


# --- helpers -----------------------------------------------------------------


def parse_deadline(text: Any) -> float:
    try:
        moment = datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise SetupError(f"unreadable deadline {text!r}")
    return moment.replace(tzinfo=timezone.utc).timestamp()


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def copy_private(src: Path, dest: Path) -> None:
    """Copy src to dest (0600) atomically; an absent src writes nothing."""
    if not src.is_file():
        return
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
        shutil.copyfileobj(inp, out)
    os.replace(tmp, dest)


def private_workspace_root(root: Path) -> Path:
    """`root`, created 0300 so a child can neither list it nor find its
    sibling's workspace through it."""
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o300)
    return root


def kill_group(proc: subprocess.Popen, grace: float) -> None:
    """SIGTERM the child's group, SIGKILL it after `grace`, reap the leader."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=grace if sig == signal.SIGTERM else None)
            break
        except subprocess.TimeoutExpired:
            continue
    # The leader is gone; sweep anything it left in its group.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def clip(text: str) -> str:
    return " ".join(text.split())[:REASON_MAX]


# --- the run -----------------------------------------------------------------


class _Run:
    def __init__(
        self,
        pair: Dict[str, Any],
        run_dir: Path,
        builders: Dict[str, Builder],
        exporter: Optional[Any],
        queue: Callable[..., Any],
        flush: Callable[[], Any],
        workspaces: Path,
        clock: Callable[[], float],
        kill_grace: float,
    ):
        self.pair = pair
        self.pk = pair["pair_key"]
        self.run_dir = run_dir
        self.builders = builders
        self.exporter = exporter
        self.queue = queue
        self.flush = flush
        self.workspaces = workspaces
        self.clock = clock
        self.kill_grace = kill_grace
        self.cancelled: Optional[str] = None
        self.errors: List[str] = []
        try:
            self.reserved_at: Optional[float] = parse_deadline(pair.get("reserved_at"))
        except SetupError:
            self.reserved_at = None
        self.children = {
            c: _Child(c, parse_deadline(pair["children"][c]["deadline"]))
            for c in CHILDREN
        }

    # -- bookkeeping

    def note(self, what: str) -> None:
        self.errors.append(clip(what))

    def timings(self, ch: _Child) -> Dict[str, Any]:
        t: Dict[str, Any] = {}

        def put(key: str, value: Optional[float]) -> None:
            if value is not None:
                t[key] = round(value, 3)

        if ch.prep_start is not None and ch.prep_end is not None:
            put("prep_s", ch.prep_end - ch.prep_start)
        if ch.started_at is not None and ch.prep_end is not None:
            put("queue_s", ch.started_at - ch.prep_end)
        if ch.started_at is not None and ch.ended_at is not None:
            put("dispatch_s", ch.ended_at - ch.started_at)
        if self.reserved_at is not None and ch.ended_at is not None:
            put("elapsed_s", ch.ended_at - self.reserved_at)
        put("started_at", ch.started_at)
        put("ended_at", ch.ended_at)
        return t

    def store_data(self, ch: _Child) -> Dict[str, Any]:
        data = dict(self.timings(ch))
        if ch.slot is not None:
            data["slot"] = ch.slot
        if ch.exit_code is not None:
            data["exit_code"] = ch.exit_code
        if ch.reason:
            data["reason"] = ch.reason
        return data

    def queue_update(self, ch: _Child, disposition: str) -> None:
        try:
            self.queue(self.pk, ch.name, disposition, self.store_data(ch))
        except Exception as exc:  # a store problem never fails the review
            self.note(f"queue {ch.name} {disposition}: {exc}")

    def write_state(self, status: str) -> None:
        state = {
            "pid": os.getpid(),
            "pair_key": self.pk,
            "slot_order": self.pair.get("slot_order"),
            "status": status,
            "cancelled": self.cancelled,
            "errors": self.errors,
            "children": {c: self.done_record(ch) for c, ch in self.children.items()},
        }
        try:
            write_atomic(self.run_dir / "launch.json", json.dumps(state) + "\n")
        except OSError as exc:
            self.note(f"launch.json: {exc}")

    def done_record(self, ch: _Child) -> Dict[str, Any]:
        rec: Dict[str, Any] = {"child": ch.name, "disposition": ch.disposition}
        if ch.reason:
            rec["reason"] = ch.reason
        if ch.exit_code is not None:
            rec["exit_code"] = ch.exit_code
        if ch.slot is not None:
            rec["slot"] = ch.slot
        rec["timings"] = self.timings(ch)
        return rec

    # -- transitions

    def finish(self, ch: _Child, disposition: str, reason: Optional[str]) -> None:
        """End `ch`: reap and sweep its group, publish its files, release its
        export, queue its terminal update. Idempotent."""
        if ch.terminal:
            return
        # Stamp the end before the kill, so a killed child's timings do not
        # carry the kill grace.
        ch.ended_at = self.clock()
        if ch.proc is not None:
            kill_group(ch.proc, self.kill_grace)
            if ch.exit_code is None and disposition in ("ran", "failed"):
                ch.exit_code = ch.proc.returncode
        for fh in ch.files:
            fh.close()
        ch.files = []
        ch.disposition = disposition
        ch.reason = clip(reason) if reason else None
        if ch.ctx is not None:
            for src, suffix in (
                (ch.ctx.workspace / "stdout", "out"),
                (ch.ctx.workspace / "stderr", "err"),
                (ch.ctx.read_log, "reads"),
            ):
                try:
                    copy_private(src, self.run_dir / f"{ch.name}.{suffix}")
                except OSError as exc:
                    self.note(f"{ch.name}.{suffix}: {exc}")
        self.release(ch)
        try:
            write_atomic(
                self.run_dir / f"{ch.name}.done",
                json.dumps(self.done_record(ch)) + "\n",
            )
        except OSError as exc:
            self.note(f"{ch.name}.done: {exc}")
        self.queue_update(ch, disposition)

    def release(self, ch: _Child) -> None:
        if ch.export_id is None or self.exporter is None:
            return
        try:
            self.exporter.release(ch.export_id)
            ch.export_id = None
        except Exception as exc:
            self.note(f"release {ch.export_id}: {exc}")

    def stop_reason(self, ch: _Child) -> Optional[str]:
        if self.cancelled:
            return f"cancelled ({self.cancelled})"
        if self.clock() >= ch.deadline:
            return "deadline passed"
        return None

    # -- phases

    def setup(self, ch: _Child) -> None:
        ch.prep_start = self.clock()
        try:
            if self.clock() >= ch.deadline:
                ch.prep_end = self.clock()
                self.finish(ch, "timed-out", "deadline passed before setup")
                return
            ws = Path(tempfile.mkdtemp(prefix=f"{ch.name}-", dir=self.workspaces))
            os.chmod(ws, 0o700)
            inp = ws / "input"
            inp.mkdir(mode=0o700)
            ch.ctx = ChildContext(
                child=ch.name,
                pair=self.pair,
                workspace=ws,
                input_dir=inp,
                read_log=ws / "read.log",
                lock=ws / "input.lock",
            )
            if ch.name == "repo" and self.exporter is not None:
                ch.export_id, ch.ctx.export_path = self.exporter.build(
                    os.getpid(), lambda: self.stop_reason(ch)
                )
            builder = self.builders.get(ch.name)
            if builder is None:
                raise SetupError(f"no builder for the {ch.name} child")
            spec = builder(ch.ctx)
            if (
                not isinstance(spec, ChildSpec)
                or not isinstance(spec.argv, list)
                or not spec.argv
                or not all(isinstance(a, str) for a in spec.argv)
            ):
                raise SetupError("the builder returned no usable command")
            ch.spec = spec
            ch.prep_end = self.clock()
        except Exception as exc:
            ch.prep_end = self.clock()
            why = self.stop_reason(ch)
            if self.cancelled:
                self.finish(ch, "abandoned", why)
            elif why:
                self.finish(ch, "timed-out", f"setup: {why}")
            else:
                self.finish(ch, "failed", f"setup: {exc}")

    def spawn(self, ch: _Child) -> None:
        assert ch.ctx is not None and ch.spec is not None
        spec = ch.spec
        try:
            out = (ch.ctx.workspace / "stdout").open("wb")
            ch.files.append(out)
            err = (ch.ctx.workspace / "stderr").open("wb")
            ch.files.append(err)
            inp = spec.stdin.open("rb") if spec.stdin is not None else None
            if inp is not None:
                ch.files.append(inp)
            ch.proc = subprocess.Popen(
                spec.argv,
                cwd=str(spec.cwd or ch.ctx.workspace),
                env=spec.env,
                stdin=inp if inp is not None else subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            ch.started_at = None
            # Never spawned: no slot, and no empty .out/.err to publish.
            ch.slot = None
            for fh in ch.files:
                fh.close()
            ch.files = []
            for name in ("stdout", "stderr"):
                try:
                    (ch.ctx.workspace / name).unlink()
                except OSError:
                    pass
            self.finish(ch, "failed", f"spawn: {exc}")
            return
        ch.started_at = self.clock()
        ch.disposition = "launched"
        self.queue_update(ch, "launched")
        if ch.export_id is not None and self.exporter is not None:
            try:
                self.exporter.lease(ch.export_id, ch.proc.pid)
            except Exception as exc:
                # The export stays leased to this launcher, which releases it.
                self.note(f"lease {ch.export_id}: {exc}")

    def poll(self) -> None:
        for ch in self.children.values():
            if ch.disposition != "launched" or ch.proc is None:
                continue
            rc = ch.proc.poll()
            if rc is not None:
                ch.exit_code = rc
                self.finish(
                    ch,
                    "ran" if rc == 0 else "failed",
                    None if rc == 0 else f"exit {rc}",
                )
            elif self.clock() >= ch.deadline:
                self.finish(ch, "timed-out", "deadline passed")

    def cancel_all(self, why: str) -> None:
        for ch in self.children.values():
            self.finish(ch, "abandoned", why)

    def run(self) -> Dict[str, Any]:
        self.write_state("running")
        try:
            if self.exporter is not None:
                try:
                    self.exporter.reclaim()
                except Exception as exc:
                    self.note(f"reclaim: {exc}")
            for name in CHILDREN:
                if self.cancelled:
                    break
                self.setup(self.children[name])
            order = self.pair["slot_order"]
            for slot, name in enumerate(order):
                ch = self.children[name]
                if self.cancelled:
                    break
                if ch.terminal or ch.spec is None:
                    continue
                if self.clock() >= ch.deadline:
                    # Setup (the repo export, a builder) used up its time.
                    self.finish(ch, "timed-out", "deadline passed before launch")
                    continue
                # Only a child that was actually launched gets a slot.
                ch.slot = slot
                self.spawn(ch)
            while not all(ch.terminal for ch in self.children.values()):
                if self.cancelled:
                    self.cancel_all(f"cancelled ({self.cancelled})")
                    break
                self.poll()
                time.sleep(POLL_S)
        finally:
            why = (
                f"cancelled ({self.cancelled})" if self.cancelled else "launcher error"
            )
            for ch in self.children.values():
                try:
                    self.finish(ch, "abandoned", why)
                except Exception as exc:
                    self.note(f"finish {ch.name}: {exc}")
                self.release(ch)
                if ch.ctx is not None:
                    shutil.rmtree(ch.ctx.workspace, ignore_errors=True)
            self.write_state("done")
            try:
                self.flush()
            except Exception as exc:
                self.note(f"flush: {exc}")
        return {c: self.done_record(ch) for c, ch in self.children.items()}


def run_pair(
    pair: Dict[str, Any],
    run_dir: Path,
    builders: Dict[str, Builder],
    queue: Callable[..., Any],
    flush: Callable[[], Any],
    workspaces: Path,
    exporter: Optional[Any] = None,
    clock: Callable[[], float] = time.time,
    kill_grace: float = KILL_GRACE_S,
) -> Dict[str, Any]:
    """Run one reserved pair to two terminal children; returns each child's
    done record. `pair` is the reservation as the store folds it (pair_key,
    reserved_at, slot_order, children[c].deadline). `queue(pair_key, child,
    disposition, data)` records an update; `flush()` runs once at exit.
    SIGTERM, SIGINT and SIGHUP are handled for the run's duration when it runs
    on the main thread."""
    run = _Run(
        pair,
        run_dir,
        builders,
        exporter,
        queue,
        flush,
        private_workspace_root(workspaces),
        clock,
        kill_grace,
    )

    def on_signal(signum: int, _frame: Any) -> None:
        run.cancelled = signal.Signals(signum).name

    old: Dict[signal.Signals, Any] = {}
    try:
        for sig in CANCEL_SIGNALS:
            old[sig] = signal.signal(sig, on_signal)
    except ValueError:  # not the main thread
        pass
    try:
        return run.run()
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
