#!/usr/bin/env python3
"""coreview-codex-access.py — let codex read the reviewed repo, in repos the
owner opted in.

Ordinary co-review gives codex the rubric and the diff. In an opted-in repo it
also gets a private copy of the reviewed commit, readable only through
co-review-snapshot-reader.py's two tools. coreview-dispatch.py's
`command codex` calls plan() here and, when access is allowed, prints a line
that runs this script; nobody runs it by hand.

  run --run ID --input PATH --neutral DIR --model M [--dir DIR]
  can --run ID --input PATH --model M [--dir DIR]

`can` says whether `command codex` would print that line on a host's route, and
saves nothing: a saved `host` answer stands for the run. It exits 0 for yes, or 3
with the reason on stdout. co-review-round.py asks before it picks codex's model.

`run` prints codex's review on stdout and everything else on stderr, and exits
with codex's status, so the dispatch line around it is the ordinary one. After
an interrupt it exits 128 plus the signal.

## Opting in

~/.claude/co-review-repo-access.json, written by the owner:

  {"<owner>/<name>": ["codex"]}

Removing the entry turns access off. Only `codex` is honoured. There is no
flag or environment variable for the path, and a file that resolves inside the
reviewed repository is ignored, so the code under review cannot opt itself in.
A file that is not this shape opts nothing in.

## When codex gets the repo

decide() must find all of these, and `run` asks it again, so running this
script directly opens nothing that `command` would not:

- co-review-record-inputs.py's saved record for the run, naming the repo, not
  a --post run;
- that repo opted in;
- the report `coreview-dispatch.py input` saved for the run, for the same head
  and repo, naming this input;
- a checkout with a GitHub remote for that repo;
- an operator codex config that names no provider or base URL of its own,
  since the confined home would send the code somewhere else.

A host's own codex cannot be confined. So when the review's route is a host's
(T3, say), `command` asks for one thing more, check_cli(): a codex command line
that is installed, logged in and lists the model. Then this script runs codex
in place of the host; otherwise the host launches it, on the diff. `run` does
not ask check_cli() again.

Once `run` has started codex, `command codex` is refused for that run on every
route, so codex is not launched twice and the record stays that review's. A
host's launch cannot be seen from here, so once `command` has answered `host`
that stands for the run: asked again it answers the same, and any other route
is refused.

## What `run` does

It works in a 0700 directory of its own under ~/.claude/co-review-snapshots/:
capture and export the commit (co-review-snapshot.py, whose exposure policy
drops .git, .env files and agent config), build a CODEX_HOME with every file
and command tool off and the reader as its one MCP server, and check that
codex agrees: the features are off, the reader is the only server, the model
has no apply_patch, and the reader refuses a path outside the copy. Only then
does codex start. If its events later show any tool but the reader's, the
review is thrown away. An item type this script does not know counts as a tool.

Any failure before codex's first turn, and a review thrown away, falls back to
the ordinary diff-only command, so codex is never dropped for this. An
interrupt does not fall back.

The directory is removed when the review ends or is interrupted, after a
refreshed codex login is copied back. A hard kill can leave one behind; each
later `command codex` and `run` removes those no live process holds.

## What it records

<record dir>/<run id>.inputs/codex-access.json: `context` (`repo` when codex
had access, else `diff`), `opted_in`, `reason`, `route` (who launches codex:
`cli`, or the host's route), `started` once `run` has started codex, and for a
repo run `files_opened` and `tool_calls`. co-review-record-inputs.py reads
`context` (`label`) and `route` (`reviewer`) from it.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

SCRIPTS = Path(__file__).resolve().parent
SNAPSHOT = SCRIPTS / "co-review-snapshot.py"
REVIEWER = "codex"
CLI = "cli"
SIDECAR = "codex-access.json"

# Seconds. The setup limits only bound a hang: a capture of a large repo takes
# a few seconds, each codex check about 0.1.
SETUP_TIMEOUT = 120.0
CHECK_TIMEOUT = 30.0
POLL = 0.1
# The harness hard-kills a stopped task about a second after SIGTERM.
KILL_GRACE = 0.4
# A leftover whose login could not be copied back is retried this long.
KEEP_LOGIN_SECONDS = 86400.0

# review_prompt.md's access clause, and what replaces it when codex has the
# copy. Only this run's input changes; review_prompt.md stays as it is for the
# other reviewers.
DIFF_CLAUSE = (
    "Review only what is below:\n"
    "do not explore the filesystem or retrieve any prior conversation or memory."
)
REPO_CLAUSE = (
    "Review the change below.\n"
    "\n"
    "You can also open files of the reviewed repository, as they are at the commit\n"
    "under review, with the `list_files` and `read_file` tools. Before you report a\n"
    "finding that rests on code outside the diff — a caller, a definition, a config\n"
    "value, a test, or whether a path exists — open that code. Drop the finding if\n"
    "the code disproves it. If you cannot open the code, still report the finding\n"
    "and mark it UNVERIFIED. Do not review code the change does not touch. Do not\n"
    "explore the filesystem any other way or retrieve any prior conversation or\n"
    "memory."
)
REPO_POINTER = (
    "Review the rubric and diff on stdin. You may open files of the reviewed "
    "repository with the snapshot tools (list_files, read_file). Before you "
    "report a finding that rests on code outside the diff, open that code; if "
    "you cannot, mark the finding UNVERIFIED. Do NOT explore the filesystem any "
    "other way, run commands, or retrieve any prior conversation or memory. If "
    "stdin is empty, output exactly NO INPUT and stop. Output findings as "
    "file:line, the issue, and a suggested fix. Read only."
)

# `--strict-config` makes codex refuse a setting it does not know, so a renamed
# "off" switch stops the run instead of being ignored.
REPO_FLAGS = [("--strict-config", False), ("--ephemeral", False)]

# Operator settings the confined home would drop, changing who gets the code.
PROVIDER_KEYS = ("model_provider", "openai_base_url", "chatgpt_base_url")
# codex reports unified_exec on whatever the config says; with shell_tool off
# it gives the model no command tool.
FORCED_ON = frozenset({"unified_exec"})
# The two features that read local files. A codex that stops listing one may
# have renamed it, so absence fails the check.
MUST_LIST = ("shell_tool", "view_image")
# `codex exec --json` item types that are not a tool. Any other, known or not,
# is a tool codex should not have had; the reader's own calls are checked apart.
OWN_ITEMS = frozenset({"agent_message", "reasoning", "todo_list", "error"})
# codex's JavaScript wrapper around tool calls, a `tool_call` item: "no Node, no
# file system, no network access", per its own description. What a script calls
# is reported as an item of its own, and checked like any other.
WRAPPER_TOOLS = ("exec", "wait")

SHIM_DIR_MARKER = "cmux-cli-shims"
# cmux's documented opt-out, for a wrapper resolve_exe() does not skip.
CHILD_ENV = {"CMUX_COMPUTER_USE_MCP_DISABLED": "1"}


class DiffOnly(Exception):
    """codex reviews from the diff alone; the message says why."""

    def __init__(self, reason: str, opted_in: bool = True) -> None:
        super().__init__(reason)
        self.opted_in = opted_in


class Interrupted(BaseException):
    """A signal, or the parent shell died. BaseException, so nothing that
    falls back on an ordinary failure catches it."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


class Plan(NamedTuple):
    repo: str
    head: str
    checkout: str
    raw: str
    base: Optional[str]  # set for a --local review
    untracked: Optional[str]  # the same; dispatch's untracked_digest()


def warn(msg: str) -> None:
    print(f"coreview-codex-access: {msg}", file=sys.stderr, flush=True)


_LOADED: Dict[str, Any] = {}


def load(filename: str) -> Any:
    """A sibling script as a module; the filenames have hyphens."""
    if filename not in _LOADED:
        name = filename[: -len(".py")].replace("-", "_")
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LOADED[filename] = mod
    return _LOADED[filename]


def dispatch() -> Any:
    return load("coreview-dispatch.py")


def reader() -> Any:
    return load("co-review-snapshot-reader.py")


# --- the codex executable and its catalog -------------------------------------


def resolve_exe(name: str, path: Optional[str] = None) -> str:
    """The absolute path of `name` on PATH, skipping cmux's per-terminal shim
    directories: the shim adds an MCP server to every codex command. A name
    holding a slash is used as given; a name found nowhere is returned
    unchanged, so the spawn fails the way it would have."""
    if os.sep in name:
        return name
    dirs = (os.environ.get("PATH", "") if path is None else path).split(os.pathsep)
    kept = os.pathsep.join(d for d in dirs if d and SHIM_DIR_MARKER not in d)
    return shutil.which(name, path=kept) or name


def catalog_entry(model_id: str, catalog: Any) -> Optional[Dict[str, Any]]:
    """`model_id`'s entry in codex's model `catalog`, or None."""
    models = catalog.get("models") if isinstance(catalog, dict) else None
    for entry in models if isinstance(models, list) else []:
        if isinstance(entry, dict) and entry.get("slug") == model_id:
            return entry
    return None


# --- the decision -------------------------------------------------------------


def claude_dir() -> str:
    return os.path.join(dispatch().home(), ".claude")


def opt_in_path() -> str:
    return os.path.join(claude_dir(), "co-review-repo-access.json")


def state_dir(run: str) -> str:
    """co-review-record-inputs.py's saved state for the run."""
    return os.path.join(claude_dir(), "co-review-input", "record", f"{run}.inputs")


def report_path(run: str, directory: str) -> str:
    return os.path.join(directory, f"co-review-input.{run}.json")


def read_object(path: str) -> Optional[Dict[str, Any]]:
    """The JSON object at `path`; None when there is no file. ValueError when
    it is anything else."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def is_opted_in(repo: str) -> bool:
    data = read_object(opt_in_path())
    if data is None:
        return False
    for name, reviewers in data.items():
        if not isinstance(reviewers, list):
            raise ValueError(f"{opt_in_path()}: {name} is not a list of reviewers")
    return any(
        name.lower() == repo.lower() and REVIEWER in reviewers
        for name, reviewers in data.items()
    )


def git(checkout: str, *args: str) -> str:
    p = subprocess.run(
        ["git", "--no-replace-objects", "-C", checkout, *args],
        capture_output=True,
        timeout=CHECK_TIMEOUT,
    )
    if p.returncode != 0:
        raise DiffOnly(f"git {args[0]} failed in the checkout")
    return os.fsdecode(p.stdout).rstrip("\n")


def within(path: str, parent: str) -> bool:
    child, top = os.path.realpath(path), os.path.realpath(parent)
    return child == top or child.startswith(top.rstrip(os.sep) + os.sep)


def check_checkout(checkout: str, repo: str) -> None:
    """The checkout is `repo`'s, and the opt-in file is not part of it."""
    top = git(checkout, "rev-parse", "--show-toplevel")
    common = git(checkout, "rev-parse", "--git-common-dir")
    main = os.path.dirname(os.path.realpath(os.path.join(checkout, common)))
    if within(opt_in_path(), top) or within(opt_in_path(), main):
        raise DiffOnly("the opt-in file is inside the reviewed repository")
    same = load("coreview-pr-guard.py").matches_github_repo
    remotes = git(checkout, "remote").splitlines()
    if not any(
        same(git(checkout, "remote", "get-url", "--", r), repo) for r in remotes
    ):
        raise DiffOnly("the checkout has no GitHub remote for the reviewed repo")


def check_provider() -> None:
    base = os.environ.get("CODEX_HOME") or os.path.join(dispatch().home(), ".codex")
    try:
        with open(os.path.join(base, "config.toml"), encoding="utf-8-sig") as fh:
            keys = dispatch().top_level_toml(fh.read(), PROVIDER_KEYS)
    except FileNotFoundError:
        return
    if keys:
        raise DiffOnly(f"your codex config sets {', '.join(sorted(keys))}")


def check_cli(model: str) -> None:
    """The codex command line can take the review over from a host. Its model
    list is the account's own when logged in; logged out it is a bundled one
    that names retired models, so the login is asked first."""
    exe = resolve_exe(REVIEWER)
    if shutil.which(exe) is None:
        raise DiffOnly("the codex command line is not installed")
    home = os.path.abspath(reader().operator_codex_home(None))
    # The confined home needs the file, wherever else a login may be kept.
    if not os.path.isfile(os.path.join(home, "auth.json")):
        raise DiffOnly("the codex command line has no auth.json to copy")

    def ask(*args: str) -> "subprocess.CompletedProcess[bytes]":
        # From codex's own directory, so no project config is read.
        return subprocess.run(
            [exe, *args],
            env=dict(os.environ, **CHILD_ENV),
            cwd=home,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=CHECK_TIMEOUT,
        )

    try:
        if ask("login", "status").returncode != 0:
            raise DiffOnly("the codex command line is not logged in")
        listed = ask("debug", "models")
        if listed.returncode != 0 or not catalog_entry(
            model, json.loads(listed.stdout)
        ):
            raise DiffOnly(f"the codex command line does not list {model}")
        if (
            model in dispatch().codex_model.EFFORT
            and b"--effort" not in ask("exec", "--help").stdout
        ):
            raise DiffOnly("the codex command line has no --effort flag")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise DiffOnly(f"the codex command line could not be checked: {exc}") from exc


def decide(run: str, inp: str, directory: str) -> Plan:
    """What codex may read for this run; DiffOnly, with the reason, unless
    every condition in the module docstring holds."""
    opted_in = False
    try:
        meta = read_object(os.path.join(state_dir(run), "meta.json"))
        if meta is None:
            raise DiffOnly("the run has no saved record", opted_in=False)
        mode, repo = meta.get("mode"), meta.get("repo")
        if not isinstance(mode, dict) or mode.get("post") is not False:
            raise DiffOnly("a --post review reads the diff only", opted_in=False)
        if not isinstance(repo, str) or not is_opted_in(repo):
            raise DiffOnly("the repo is not opted in", opted_in=False)
        opted_in = True
        report = read_object(report_path(run, directory))
        if report is None:
            raise DiffOnly("the run's input report is missing")
        inputs = [report.get("input"), (report.get("inputs") or {}).get(REVIEWER)]
        if inp not in inputs:
            raise DiffOnly("--input is not the run's input")
        if report.get("head") != meta.get("head_sha"):
            raise DiffOnly("the input and the run's record name different heads")
        local = report.get("local")
        if local is not mode.get("local"):
            raise DiffOnly("the input and the run's record name different modes")
        if not local and str(report.get("repo")).lower() != repo.lower():
            raise DiffOnly("the input and the run's record name different repos")
        raw, checkout = report.get("raw"), report.get("checkout")
        if not raw or not checkout:
            raise DiffOnly("the input has no raw diff or no checkout behind it")
        check_checkout(checkout, repo)
        check_provider()
        return Plan(
            repo,
            report["head"],
            checkout,
            raw,
            report["base"] if local else None,
            report["untracked"] if local else None,
        )
    except DiffOnly:
        raise
    except Exception as exc:  # whatever went wrong, codex still reviews the diff
        raise DiffOnly(f"{type(exc).__name__}: {exc}", opted_in) from exc


def asked_diff_only(run: str, why: str) -> DiffOnly:
    """The caller wants the diff-only line; still say whether the repo is
    opted in."""
    try:
        meta = read_object(os.path.join(state_dir(run), "meta.json")) or {}
        opted_in = is_opted_in(str(meta.get("repo")))
    except Exception:
        opted_in = False
    return DiffOnly(why, opted_in)


def dispatched(run: str) -> Dict[str, Any]:
    """What `command codex` or `run` last recorded for this run, or nothing."""
    try:
        return read_object(os.path.join(state_dir(run), SIDECAR)) or {}
    except (OSError, ValueError):
        return {}


def record(run: str, context: str, opted_in: bool, reason: str, **extra: Any) -> None:
    """Save what codex was given. A run with no saved record keeps none."""
    where = state_dir(run)
    if not os.path.isdir(where):
        return
    entry = dict(context=context, opted_in=opted_in, reason=reason, route=CLI)
    entry.update(extra)
    data = json.dumps(entry, indent=2, sort_keys=True) + "\n"
    try:
        dispatch().write_whole(os.path.join(where, SIDECAR), data.encode("utf-8"))
    except OSError as exc:
        warn(f"could not record codex's context: {exc}")


def plan(
    run: str,
    inp: str,
    directory: str,
    model: str,
    route: str = CLI,
    diff_only: str = "",
) -> bool:
    """`command codex`'s question: does this run's codex get the repo? Never
    raises for it: any doubt is a no. On a host's `route` a yes also means the
    command line runs codex, and a no that the host does. `diff_only` says why
    the caller wants the ordinary dispatch."""
    sweep()
    try:
        if diff_only:
            raise asked_diff_only(run, diff_only)
        decide(run, inp, directory)
        if route != CLI:
            check_cli(model)
    except DiffOnly as exc:
        if exc.opted_in:
            warn(f"codex reviews the diff only: {exc}")
        # The diff-only line cannot record itself, so printing it does.
        record(run, "diff", exc.opted_in, str(exc), route=route)
        return False
    # `run` overwrites this once it starts codex.
    record(run, "diff", True, "not started")
    return True


def cmd_can(args: argparse.Namespace) -> int:
    """plan()'s answer for a host's route, without recording it."""
    try:
        before = dispatched(args.run)
        if before.get("started") is True or before.get("route", CLI) != CLI:
            raise DiffOnly("codex's review was already given out")
        decide(args.run, args.input, args.dir or dispatch().default_dir())
        check_cli(args.model)
    except DiffOnly as exc:
        print(exc)
        return 3
    return 0


# --- child processes ----------------------------------------------------------


class Watch:
    """Whether this process should stop: a signal arrived, or its parent shell
    died (a stopped task's shell can go first). A flag rather than an
    exception from the handler, so no child is lost between fork and use."""

    def __init__(self) -> None:
        self.signum = 0
        self.parent = os.getppid()

    def install(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, self.note)

    def note(self, signum: int, _frame: Any) -> None:
        self.signum = self.signum or signum

    def check(self) -> None:
        if not self.signum and os.getppid() != self.parent:
            self.signum = signal.SIGHUP
        if self.signum:
            raise Interrupted(self.signum)


def stop_group(proc: "subprocess.Popen[bytes]") -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=KILL_GRACE)


def run_child(
    argv: List[str], watch: Watch, timeout: Optional[float] = None, **kw: Any
) -> int:
    """Run one child in a session of its own, so stopping it stops everything
    it started."""
    watch.check()
    proc = subprocess.Popen(argv, start_new_session=True, **kw)
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        while True:
            try:
                return proc.wait(timeout=POLL)
            except subprocess.TimeoutExpired:
                watch.check()
            if deadline is not None and time.monotonic() > deadline:
                raise DiffOnly(f"{os.path.basename(argv[0])} timed out")
    except BaseException:
        stop_group(proc)
        raise


def output_of(
    argv: List[str], ws: Path, watch: Watch, timeout: float, **kw: Any
) -> str:
    """A setup command's stdout; DiffOnly, with its last error line, when it
    fails."""
    out, err = ws / "setup.out", ws / "setup.err"
    with open(out, "wb") as o, open(err, "wb") as e:
        rc = run_child(argv, watch, timeout, stdout=o, stderr=e, **kw)
    if rc != 0:
        said = err.read_text("utf-8", "replace").strip().splitlines()
        raise DiffOnly(f"{said[-1] if said else argv[0]} (exit {rc})")
    return out.read_text("utf-8")


# --- the workspace ------------------------------------------------------------


def work_root() -> str:
    # Not under co-review-input/: agy is trusted with directories there.
    return os.path.join(claude_dir(), "co-review-snapshots")


@contextlib.contextmanager
def root_lock(root: str) -> Iterator[None]:
    """Held while a workspace is made or swept, so a sweep never sees one
    whose own lock is not taken yet."""
    fd = os.open(os.path.join(root, ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def discard(ws: str) -> None:
    """Remove a workspace: the copied code first, then the rest once a
    refreshed codex login is copied back. When that copy fails, only the codex
    home stays, for a later sweep to retry."""
    shutil.rmtree(os.path.join(ws, "exports"), ignore_errors=True)
    shutil.rmtree(os.path.join(ws, "captures"), ignore_errors=True)
    try:
        login = read_object(os.path.join(ws, "login.json"))
        if login is not None:
            reader().sync_auth_back(
                os.path.join(ws, "codex-home"), login["digest"], login["home"]
            )
    except Exception as exc:
        if time.time() - os.stat(ws).st_ctime < KEEP_LOGIN_SECONDS:
            warn(f"codex's login was not copied back yet: {exc}")
            for name in os.listdir(ws):
                if name not in ("codex-home", "login.json", "lock"):
                    path = os.path.join(ws, name)
                    shutil.rmtree(path, ignore_errors=True)
                    with contextlib.suppress(OSError):
                        os.unlink(path)
            return
    shutil.rmtree(ws, ignore_errors=True)


def sweep() -> None:
    """Remove workspaces a killed run left. One whose lock is held is live:
    codex inherits the lock, so an orphaned codex keeps its workspace."""
    root = work_root()
    if not os.path.isdir(root):
        return
    try:
        with root_lock(root):
            for name in os.listdir(root):
                ws = os.path.join(root, name)
                if name.startswith(".") or not os.path.isdir(ws):
                    continue
                fd = os.open(os.path.join(ws, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    discard(ws)
                except BlockingIOError:
                    pass
                finally:
                    os.close(fd)
    except OSError as exc:
        # Sandboxed, `command` cannot write there; `run` sweeps too.
        warn(f"leftover copies not checked: {exc}")


@contextlib.contextmanager
def workspace(run: str) -> Iterator[Tuple[Path, int]]:
    """This run's private directory and its held lock."""
    root = work_root()
    dispatch().mkdir_private(root)
    st = os.lstat(root)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise DiffOnly(f"{root} is not a private directory of yours")
    if not dispatch().isolated(root):
        raise DiffOnly(f"{root} is inside a git checkout")
    with root_lock(root):
        ws = tempfile.mkdtemp(prefix=f"{run}-", dir=root)
        fd = os.open(os.path.join(ws, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        yield Path(ws), fd
    finally:
        discard(ws)
        os.close(fd)


# --- setup --------------------------------------------------------------------


def repo_input(data: bytes) -> bytes:
    """The run's input with the rubric's access clause replaced; every later
    byte, the diff included, unchanged."""
    rubric = dispatch().RUBRIC.read_bytes()
    clause = DIFF_CLAUSE.encode("utf-8")
    if not data.startswith(rubric) or rubric.count(clause) != 1:
        raise DiffOnly("the input does not open with the rubric's access clause")
    return rubric.replace(clause, REPO_CLAUSE.encode("utf-8")) + data[len(rubric) :]


def export_commit(plan: Plan, ws: Path, watch: Watch) -> str:
    """A copy of the reviewed commit (under --local, of the working tree the
    diff came from) in the workspace; its path."""
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1")
    tool = [sys.executable, str(SNAPSHOT)]
    tool += ["--store", str(ws / "captures"), "--exports", str(ws / "exports")]
    capture = [*tool, "capture", "--repo", plan.checkout]
    if plan.base is None:
        capture += ["--mode", "pr", "--head", plan.head, "--raw-diff", plan.raw]
    else:
        capture += ["--mode", "local", "--base", plan.base]
    got = json.loads(output_of(capture, ws, watch, SETUP_TIMEOUT, env=env))
    if got["head"] != plan.head:
        raise DiffOnly("the checkout moved off the reviewed head")
    if plan.base is not None:
        check_local_diff(plan, ws, watch)
    export = [*tool, "export", "--capture", got["capture_id"]]
    export += ["--purpose", "reviewer", "--repo", plan.checkout]
    path = json.loads(output_of(export, ws, watch, SETUP_TIMEOUT, env=env))["path"]
    shutil.rmtree(ws / "captures", ignore_errors=True)
    return path


def check_local_diff(plan: Plan, ws: Path, watch: Watch) -> None:
    """The working tree still gives the diff under review; an edit since then
    would let codex check the diff against other code."""
    assert plan.base is not None
    base = git(plan.checkout, "merge-base", plan.base, "HEAD")
    with open(ws / "local.diff", "wb") as out:
        argv = ["git", "-C", plan.checkout, *dispatch().LOCAL_DIFF, base]
        rc = run_child(argv, watch, SETUP_TIMEOUT, stdout=out)
    same = rc == 0 and (ws / "local.diff").read_bytes() == Path(plan.raw).read_bytes()
    # `git diff` does not show untracked files; the input and the copy hold them.
    if not same or dispatch().untracked_digest(plan.checkout) != plan.untracked:
        raise DiffOnly("the working tree changed since the diff was taken")


def build_home(
    model: str, effort: str, export: str, exe: str, ws: Path
) -> Dict[str, Any]:
    """The confined CODEX_HOME; build_codex_home()'s receipt."""
    rd = reader()
    scratch = ws / "catalog-home"
    scratch.mkdir(mode=0o700)
    catalog = rd.bundled_catalog(str(scratch), exe)
    if catalog_entry(model, catalog) is None:
        raise DiffOnly(f"codex's bundled catalog does not list {model}")
    operator = os.path.abspath(rd.operator_codex_home(None))
    receipt = rd.build_codex_home(
        str(ws / "codex-home"),
        export,
        str(ws / "reads.jsonl"),
        operator_home=operator,
        catalog=catalog,
    )
    if not receipt["auth_copied"]:
        raise DiffOnly("codex has no auth.json to copy")
    # First, since a top-level key must come before the file's tables.
    config = Path(receipt["config"])
    config.write_text(effort + config.read_text("utf-8"), "utf-8")
    login = {"digest": receipt["auth_digest"], "home": operator}
    (ws / "login.json").write_text(json.dumps(login))
    return receipt


def check_confined(
    receipt: Dict[str, Any], model: str, exe: str, ws: Path, watch: Watch
) -> None:
    """DiffOnly unless codex, under this home, has the reader and no other way
    to a file, and the reader refuses to leave the copy. No model call."""
    rd = reader()
    env = codex_env(receipt)
    kw: Dict[str, Any] = dict(env=env, cwd=ws / "cwd", stdin=subprocess.DEVNULL)

    def ask(*args: str) -> str:
        return output_of([exe, *args], ws, watch, CHECK_TIMEOUT, **kw)

    rows = [line.split() for line in ask("features", "list").splitlines()]
    states = {row[0]: row[-1] for row in rows if row}
    on = [
        name
        for name in rd.CODEX_DISABLED_FEATURES
        if name not in FORCED_ON and states.get(name, "false") != "false"
    ]
    on += [name for name in MUST_LIST if name not in states]
    if on:
        raise DiffOnly(f"codex does not report these tools off: {', '.join(on)}")

    want = receipt["mcp_server"]
    servers = json.loads(ask("mcp", "list", "--json"))
    transports = [s.get("transport", {}) for s in servers]
    if [s.get("name") for s in servers] != [want["name"]] or (
        transports[0].get("command"),
        transports[0].get("args"),
    ) != (want["command"], want["args"]):
        raise DiffOnly("codex lists an MCP server other than the reader")

    entry = catalog_entry(model, json.loads(ask("debug", "models")))
    if entry is None or entry.get(rd.APPLY_PATCH_KEY) is not None:
        raise DiffOnly(f"codex still gives {model} apply_patch")
    check_reader(want, ws, watch)


def check_reader(server: Dict[str, Any], ws: Path, watch: Watch) -> None:
    """The reader lists the copy and refuses a real file outside it, by
    absolute path and through `..`."""
    argv = [server["command"], *server["args"]]
    at = argv.index("--root")
    root = argv[at + 1]
    # Its own log: these calls are not codex's.
    argv[argv.index("--read-log") + 1] = str(ws / "self-test.jsonl")
    outside = ws / "input"
    calls = [
        ("list_files", {"dir": "."}, False),
        ("read_file", {"path": str(outside)}, True),
        ("read_file", {"path": os.path.relpath(outside, root)}, True),
    ]
    asks = [
        {
            "jsonrpc": "2.0",
            "id": n,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        }
        for n, (name, args, _) in enumerate(calls)
    ]
    (ws / "self-test.in").write_text("".join(json.dumps(a) + "\n" for a in asks))
    with open(ws / "self-test.in", "rb") as stdin:
        said = output_of(argv, ws, watch, CHECK_TIMEOUT, stdin=stdin)
    got = [
        json.loads(line).get("result", {}).get("isError") for line in said.splitlines()
    ]
    if got != [refused for _, _, refused in calls]:
        raise DiffOnly("the reader did not confine its reads to the copy")


def codex_env(receipt: Dict[str, Any]) -> Dict[str, str]:
    return dict(os.environ, **CHILD_ENV, CODEX_HOME=receipt["codex_home"])


def effort_setting(model: str) -> str:
    """The config line for the effort the diff-only command would run at; the
    confined home does not hold the operator's setting."""
    effort = dispatch().codex_effort(model, None)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", effort):
        raise DiffOnly("the configured reasoning effort is not a plain word")
    return f'model_reasoning_effort = "{effort}"\n'


# --- the review ---------------------------------------------------------------


class Events(NamedTuple):
    started: bool
    foreign: List[str]
    errors: List[str]


def read_events(path: Path) -> Events:
    """codex's `--json` stream: whether a turn started, any tool used other
    than the reader's, and the errors it reported."""
    started, foreign, errors = False, [], []
    for line in path.read_text("utf-8", "replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind, item = event.get("type"), event.get("item")
        started = started or kind == "turn.started"
        if kind == "error":
            errors.append(str(event.get("message")))
        elif kind == "turn.failed":
            errors.append(str((event.get("error") or {}).get("message")))
        if isinstance(item, dict):
            what = item.get("type")
            if what == "mcp_tool_call":
                ours = item.get("server") == reader().MCP_SERVER_KEY
            elif what == "tool_call":
                ours = item.get("tool") in WRAPPER_TOOLS
            else:
                ours = what in OWN_ITEMS
            if not ours:
                foreign.append(str(item.get("tool") or what))
    return Events(started, foreign, list(dict.fromkeys(errors)))


def read_counts(log: Path) -> Dict[str, int]:
    """What codex read. A row that does not parse still counts as a call: a
    count is never worth the finished review."""
    calls, opened = 0, set()
    with contextlib.suppress(OSError):
        for line in log.read_text("utf-8", "replace").splitlines():
            calls += 1
            with contextlib.suppress(ValueError, KeyError, TypeError):
                row = json.loads(line)
                if row["tool"] == "read_file" and row["ok"]:
                    opened.add(row["path"])
    return {"files_opened": len(opened), "tool_calls": calls}


def review_with_repo(args: argparse.Namespace, watch: Watch) -> int:
    """codex's review with the copy; its exit status. DiffOnly when it never
    got to a turn, or used a tool it should not have."""
    plan = decide(args.run, args.input, args.dir)
    with workspace(args.run) as (ws, lock):
        (ws / "cwd").mkdir(mode=0o700)
        (ws / "input").write_bytes(repo_input(Path(args.input).read_bytes()))
        exe = resolve_exe("codex")
        effort = effort_setting(args.model)
        export = export_commit(plan, ws, watch)
        receipt = build_home(args.model, effort, export, exe, ws)
        check_confined(receipt, args.model, exe, ws, watch)

        last, events = ws / "last-message.txt", ws / "events.jsonl"
        argv = dispatch().codex_argv(
            args.model,
            REPO_POINTER,
            exe=exe,
            flags=REPO_FLAGS,
            output=[("--json", False), ("-o", False), (str(last), False)],
        )
        record(args.run, "repo", True, "running", started=True)
        with open(ws / "input", "rb") as stdin, open(events, "wb") as stdout:
            rc = run_child(
                [token for token, _ in argv],
                watch,
                stdin=stdin,
                stdout=stdout,
                env=codex_env(receipt),
                cwd=ws / "cwd",
                pass_fds=(lock,),
            )
        seen = read_events(events)
        if seen.foreign:
            raise DiffOnly(
                f"codex used something other than the reader ({', '.join(sorted(set(seen.foreign)))}); "
                "that review was thrown away"
            )
        if not seen.started and (rc != 0 or not last.is_file()):
            raise DiffOnly(f"codex did not start (exit {rc}) {' '.join(seen.errors)}")
        # The shape codex prints without --json, which coreview_classify.py reads.
        for error in seen.errors if rc != 0 else []:
            print(f"ERROR: {error}", file=sys.stderr)
        counts = read_counts(ws / "reads.jsonl")
        record(args.run, "repo", True, f"exit {rc}", started=True, **counts)
        if last.is_file():
            sys.stdout.buffer.write(last.read_bytes().rstrip(b"\n") + b"\n")
            sys.stdout.flush()
        return rc


def review_diff_only(args: argparse.Namespace, watch: Watch) -> int:
    """The ordinary command, from the ordinary directory, on the ordinary
    input."""
    neutral = dispatch().expand(args.neutral)
    os.makedirs(neutral, exist_ok=True)
    argv = [t for t, _ in dispatch().codex_argv(args.model, dispatch().POINTER)]
    with open(args.input, "rb") as stdin:
        try:
            return run_child(argv, watch, stdin=stdin, cwd=neutral)
        except FileNotFoundError as exc:
            warn(str(exc))
            return 127


def cmd_run(args: argparse.Namespace) -> int:
    d = dispatch()
    d.check_run(args.run)
    args.input = os.path.abspath(d.expand(args.input))
    args.dir = os.path.abspath(d.expand(args.dir or d.default_dir()))
    d.need_isolated(d.flag_path(args.neutral, "--neutral"), "--neutral")
    watch = Watch()
    watch.install()
    try:
        sweep()
        try:
            return review_with_repo(args, watch)
        except Interrupted:
            raise
        except Exception as exc:
            opted_in = exc.opted_in if isinstance(exc, DiffOnly) else True
            reason = str(exc) if isinstance(exc, DiffOnly) else repr(exc)
            warn(f"codex reviews the diff only: {reason}")
            record(args.run, "diff", opted_in, reason, started=True)
            return review_diff_only(args, watch)
    except Interrupted as exc:
        warn(f"stopped by signal {exc.signum}")
        return 128 + exc.signum


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("run", help="run one codex review")
    p.add_argument("--run", required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--neutral", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--dir")
    c = sub.add_parser("can", help="whether codex could run here, saving nothing")
    c.add_argument("--run", required=True)
    c.add_argument("--input", required=True)
    c.add_argument("--model", required=True)
    c.add_argument("--dir")
    args = parser.parse_args(argv)
    try:
        return cmd_can(args) if args.verb == "can" else cmd_run(args)
    except dispatch().Refused as exc:
        warn(str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
