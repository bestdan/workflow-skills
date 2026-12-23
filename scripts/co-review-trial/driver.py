"""The trial's driver: the five subcommands co-review calls at its hooks.

co-review-trial.py loads this file by path (its directory has a hyphen) for
`candidates`, `start`, `wait-diff`, `submit` and `appendix`; that module's
docstring holds each one's arguments and JSON line. The design is
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md; the issue is #1817.

Each subcommand composes primitives that already exist and keep their own
contracts: `detect`, `eligible`, `gate`, `reserve`, `launch` and `grade` (run as
subprocesses of co-review-trial.py, so their exit codes and the launcher's
detach are exactly what a caller of the CLI gets), co-review-snapshot.py
`capture` and `diff`, and coreview-reviewer-gate.py `classify`. The skill
branches on the JSON these print instead of on prose.

Every child process goes through Env.run, the clock through Env.now and
Env.sleep, and the detached grade through Env.spawn_grade, so the tests run
every branch against stubbed children and a fake store.

## Run state

Under T/runs/<run_id>/ (T is co-review-trial.py's state root), 0700:

    start.json          {"run_id", "mode", "planned_reconciler": <model>,
                        "capture": {"capture_id", "digest"}|null,
                        "reviewer_diff": <path>, "reviewers":
                        [{"reviewer", "status": "enrolled"|"fallback",
                        "stage"?, "reason"?, "reserved", "abandoned"?,
                        "pair_key"?, "run_dir"?}]}
    <reviewer>.pair.json  reserve's output line, launch's --pair
    <reviewer>.time     the opening stamp, then the closing one wait-diff adds
    <reviewer>.input    the assembled review input, launch's --input
    <reviewer>/         launch's run dir (diff.done, diff.out, ...)
    <reviewer>.wait.json  wait-diff's result, so a repeat call never re-stamps
    submit.json         {"started", "skipped_line", "grade_started_at"?,
                        "shown_at"?, "enrolled", "not_enrolled",
                        "reconciler": {"planned", "actual", "substituted",
                        "changed", "reason"?}}
    grade/              grade.json and live-findings.json (submit), and
                        grade's own appendix.json; grade.out, grade.err and
                        grade.exit come from the detached wrapper
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

# The ordinary input is assembled by coreview-dispatch.py; the trial uses the
# same function so its parts end where the ordinary input's do (#1908).
_DISPATCH_SPEC = importlib.util.spec_from_file_location(
    "coreview_dispatch_for_driver",
    Path(__file__).resolve().parents[1] / "coreview-dispatch.py",
)
assert _DISPATCH_SPEC is not None and _DISPATCH_SPEC.loader is not None
_DISPATCH = importlib.util.module_from_spec(_DISPATCH_SPEC)
_DISPATCH_SPEC.loader.exec_module(_DISPATCH)

GRACE_S = 60
POLL_S = 1.0
CAPTURE_TIMEOUT_S = 600.0
RESERVE_TIMEOUT_S = 300.0
LAUNCH_TIMEOUT_S = 120.0
QUICK_TIMEOUT_S = 120.0
# The `cause` names of `gate` that `candidates` reports in place of the missing
# records (gate_cause() and verification_cause() in operations.py).
NAMED_CAUSES = (
    "consent_missing",
    "key_mismatch",
    "model_unavailable",
    "verification_pending",
    "isolation_failed",
)
CHILD_DISPOSITIONS = ("ran", "failed", "timed-out", "abandoned")
# A pair's two children, as store.CHILDREN names them.
PAIR_CHILDREN = ("diff", "repo")
# run_process's exit code for a child it killed at its timeout.
TIMED_OUT = 124
NONE_ENROLLED = "➖ none — no reviewer enrolled"
HEADING = "## Repo-access appendix"
LABEL_PLACEHOLDER = "<label>"
GITHUB_RE = re.compile(
    r"^(?:https://(?:[^@/\s]+@)?github\.com/|git@github\.com:"
    r"|ssh://git@github\.com/)([^/\s]+)/([^/\s]+?)(?:\.git)?/?$"
)
DISPOSITION_RE = re.compile(r"^DISPOSITION: (\S+) agent=(\S+)(.*)$")
ExitCode = int
Result = Tuple[Dict[str, Any], ExitCode]


class DriverError(Exception):
    """Bad arguments or unusable state; the caller exits 2."""


class ModelUnavailable(Exception):
    """The reviewer has no model this protocol can run; the message says why."""


# The resolver's refusal of a reviewer it never resolves. The trial enrolls
# only codex and agy, so callers report it as an error, not as unavailable.
ResolveRefused = _DISPATCH.Refused


@dataclass
class Proc:
    code: int
    stdout: str
    stderr: str


def run_process(argv: List[str], timeout: Optional[float]) -> Proc:
    """The default Env.run: no stdin, output captured, a hang or a missing
    binary reported as an exit code rather than raised."""
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return Proc(TIMED_OUT, "", f"timed out after {timeout}s")
    except OSError as exc:
        return Proc(127, "", str(exc))
    return Proc(proc.returncode, proc.stdout, proc.stderr)


def spawn_grade_process(
    python: str, script: Path, grade_dir: Path, *extra: str
) -> None:
    """The default Env.spawn_grade: start `grade --run-dir` and `extra` (the
    active version's flag) in its own session and return at once. A small
    sh wrapper outlives this process and records grade's stdout, stderr and
    exit status in grade_dir, the exit status last and atomically, so
    `appendix` can tell a running grade from one that exited."""
    wrapper = (
        'py="$1" s="$2" d="$3"; shift 3; '
        '"$py" "$s" grade --run-dir "$d" "$@" > "$d/grade.out" 2> "$d/grade.err"; '
        'echo $? > "$d/.grade.exit.tmp" && mv -f "$d/.grade.exit.tmp" "$d/grade.exit"'
    )
    subprocess.Popen(
        ["sh", "-c", wrapper, "sh", python, str(script), str(grade_dir), *extra],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


@dataclass
class Env:
    """Everything the driver touches outside its own run dir."""

    trial: Path
    snapshot: Path
    gate: Path
    review_prompt: Path
    state_root: Path
    rows_path: Path
    proto: Dict[str, Any]
    host: str
    capture_re: Pattern[str]
    sha_re: Pattern[str]
    is_segment: Callable[[str], bool]
    check_grade_input: Callable[[Any], None]
    append_rows: Callable[[Path, List[Dict[str, Any]]], None]
    run: Callable[[List[str], Optional[float]], Proc] = run_process
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    spawn_grade: Optional[Callable[[Path], None]] = None
    # Queues both children of a reserved pair `abandoned`, with the stage and
    # reason, and starts the outbox flush; raises on failure.
    abandon: Optional[Callable[[Dict[str, Any], str, str], None]] = None
    python: str = sys.executable
    # The active version's flag, which every child of this script inherits.
    version_args: Tuple[str, ...] = ()

    def trial_argv(self, *args: str) -> List[str]:
        return [self.python, str(self.trial), *args, *self.version_args]


# --- helpers -------------------------------------------------------------------


def last_json(text: str) -> Optional[Dict[str, Any]]:
    """The last non-empty stdout line as a JSON object, else None."""
    for line in reversed(text.splitlines()):
        if line.strip():
            try:
                obj = json.loads(line)
            except ValueError:
                return None
            return obj if isinstance(obj, dict) else None
    return None


def error_of(proc: Proc) -> str:
    """A child's own error text: its JSON `error`, else its last stderr line,
    else its exit status."""
    out = last_json(proc.stdout)
    if out is not None and isinstance(out.get("error"), str):
        return str(out["error"])
    lines = [line for line in proc.stderr.splitlines() if line.strip()]
    return lines[-1].strip() if lines else f"exit {proc.code}"


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def write_json(path: Path, obj: Any) -> None:
    write_atomic(path, (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode())


def read_json_file(path: Path) -> Optional[Any]:
    """Parsed JSON, None when absent; DriverError when unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise DriverError(f"{path}: unreadable: {exc}")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise DriverError(f"{path}: malformed JSON: {exc}")


def deadline_s(proto: Dict[str, Any], key: str) -> int:
    value = (proto.get("deadlines") or {}).get(key)
    if type(value) is not int or value <= 0:
        raise DriverError(f"the protocol has no deadlines.{key}")
    return value


def run_dir(env: Env, run_id: str) -> Path:
    if not env.is_segment(run_id):
        raise DriverError("--run-id must match [A-Za-z0-9._-]+")
    return env.state_root / "runs" / run_id


def load_start(env: Env, run_id: str) -> Optional[Dict[str, Any]]:
    data = read_json_file(run_dir(env, run_id) / "start.json")
    if data is not None and not isinstance(data, dict):
        raise DriverError("start.json: expected a JSON object")
    return data


def launched(start: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The reviewers `start` enrolled, in its order."""
    if start is None:
        return []
    return [r for r in start.get("reviewers") or [] if r.get("status") == "enrolled"]


def origin_repo(env: Env, root: Path) -> Optional[str]:
    """origin's OWNER/NAME when it is a GitHub remote, else None."""
    proc = env.run(
        ["git", "-C", str(root), "remote", "get-url", "origin"], QUICK_TIMEOUT_S
    )
    if proc.code != 0:
        return None
    match = GITHUB_RE.match(proc.stdout.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


# --- the reviewer's model --------------------------------------------------------


def legacy_pin_problem(
    proto: Dict[str, Any], reviewer: str, model_id: str
) -> Optional[str]:
    """Why a protocol that still pins the reviewer's literal model cannot run
    `model_id`, else None. Its frozen invocation sends that literal whatever
    the pair says, so a pair reserved for another model would record one it
    never ran."""
    pinned = ((proto.get("models") or {}).get("reviewers") or {}).get(reviewer)
    if pinned is None or pinned == model_id:
        return None
    return f"{proto['trial_version']} pins {pinned}, co-review resolves {model_id}"


def trial_model(reviewer: str, proto: Dict[str, Any]) -> Dict[str, str]:
    """The {model_id, model_family, effort} co-review runs `reviewer` at.
    ModelUnavailable when it resolves none, or one `proto` cannot run;
    ResolveRefused passes through.

    No codex_home is passed: the effort is the operator's, the one an
    ordinary co-review runs at, never the default a trial child's own home
    gives. store.py's docstring says when the children do not run at it."""
    try:
        model: Dict[str, str] = _DISPATCH.resolve_reviewer(reviewer)
    except _DISPATCH.Unresolvable as exc:
        raise ModelUnavailable(str(exc)) from exc
    problem = legacy_pin_problem(proto, reviewer, model["model_id"])
    if problem:
        raise ModelUnavailable(problem)
    return model


def resolve_failure(exc: Exception) -> str:
    """The `reason` for a trial_model() that raised."""
    kind = "model_unavailable" if isinstance(exc, ModelUnavailable) else "resolve error"
    return f"{kind}: {exc}"


# --- the reconciler --------------------------------------------------------------


def reconciler_matches(proto: Dict[str, Any], model: str) -> bool:
    """Whether `proto`'s cohort takes reviews `model` reconciles. The rule is
    `eligibility.reconciler_vendor`, a pattern matched from the start of the
    model ID, or, in a protocol without one, the exact
    `eligibility.reconciler_model`. ValueError on an unusable pattern."""
    eligibility = proto.get("eligibility")
    if not isinstance(eligibility, dict):
        return False
    if "reconciler_vendor" not in eligibility:
        return bool(model == eligibility.get("reconciler_model"))
    vendor = eligibility["reconciler_vendor"]
    where = f"{proto.get('trial_version')}: eligibility.reconciler_vendor {vendor!r}"
    if not isinstance(vendor, str) or not vendor:
        # "" would match every model.
        raise ValueError(f"{where} is not a non-empty string")
    try:
        return re.match(vendor, model) is not None
    except re.error as exc:
        raise ValueError(f"{where} is not a pattern: {exc}") from exc


# --- candidates ------------------------------------------------------------------


def candidates(
    env: Env,
    mode: str,
    repo: Optional[str],
    review_mode: str,
    reconciler_model: str,
    reconciler_available: bool,
    selected: List[str],
    root: Path,
) -> Result:
    """`detect` once, then `eligible`, trial_model() and `gate` for every
    reviewer the protocol enrolls. Exit 0 when any reviewer is a candidate,
    else 1.

    `reconciler_model` is the planned reconciler, fixed before this call,
    not the coordinator's model. When its path is unavailable no reviewer is
    a candidate, so no pair is reserved against a reconciler that cannot run."""
    unknown = sorted(set(selected) - set(env.proto["reviewers"]))
    if unknown:
        raise DriverError(f"not a trial reviewer: {', '.join(unknown)}")
    if repo is None:
        if mode == "pr":
            raise DriverError("--repo is required with --mode pr")
        repo = origin_repo(env, root)
    # Not trial_argv(): a new CLI version is looked for under every registered
    # version, whatever this review enrolls in. Its result changes nothing here.
    env.run([env.python, str(env.trial), "detect"], QUICK_TIMEOUT_S)
    entries: List[Dict[str, Any]] = []
    for reviewer in env.proto["reviewers"]:
        entry: Dict[str, Any] = {
            "reviewer": reviewer,
            "candidate": False,
            "eligible": None,
            "model": None,
            "gate": None,
        }
        entries.append(entry)
        if reviewer not in selected:
            entry["reason"] = "not selected"
            continue
        if repo is None:
            entry["reason"] = "no GitHub origin"
            continue
        if not reconciler_available:
            entry["reason"] = f"planned reconciler {reconciler_model} unavailable"
            continue
        el = env.run(
            env.trial_argv(
                "eligible",
                reviewer,
                "--repo",
                repo,
                "--mode",
                review_mode,
                "--reconciler-model",
                reconciler_model,
                "--own-repo",
                "--selected",
            ),
            QUICK_TIMEOUT_S,
        )
        entry["eligible"] = last_json(el.stdout)
        if el.code == 1:
            reasons = (entry["eligible"] or {}).get("reasons") or []
            entry["reason"] = "not eligible: " + (
                ", ".join(str(r) for r in reasons) or "no reason given"
            )
            continue
        if el.code != 0:
            entry["reason"] = f"eligible error: {error_of(el)}"
            continue
        # After `eligible`, so a host without consent or an open cohort never
        # asks a CLI for its models.
        try:
            entry["model"] = trial_model(reviewer, env.proto)
        except (ModelUnavailable, ResolveRefused) as exc:
            entry["reason"] = resolve_failure(exc)
            continue
        gt = env.run(env.trial_argv("gate", reviewer), QUICK_TIMEOUT_S)
        entry["gate"] = last_json(gt.stdout)
        if gt.code == 0:
            entry["candidate"] = True
            entry["reason"] = "eligible, gate open"
        elif gt.code == 1:
            line = entry["gate"] or {}
            cause = line.get("cause")
            names = [cause] if cause in NAMED_CAUSES else line.get("missing") or []
            entry["reason"] = "gate closed: " + (
                ", ".join(str(n) for n in names) or "no record named"
            )
        else:
            entry["reason"] = f"gate error: {error_of(gt)}"
    out = {
        "mode": mode,
        "repo": repo,
        "trial_version": env.proto["trial_version"],
        "candidates": entries,
    }
    return out, 0 if any(e["candidate"] for e in entries) else 1


# --- start -----------------------------------------------------------------------


RESERVE_REASONS = {
    1: "refused (target reached)",
    3: "unreachable",
    4: "contended",
    5: "verification_pending",
}


def _reserve_reason(proc: Proc) -> str:
    out = last_json(proc.stdout) or {}
    if proc.code == 2:
        return f"reserve error: {error_of(proc)}"
    if proc.code == 1 and out.get("outcome") != "refused":
        # An uncaught crash also exits 1; only reserve's own line says refused.
        return f"reserve failed: {error_of(proc)}"
    if proc.code in RESERVE_REASONS:
        return f"reserve {RESERVE_REASONS[proc.code]}"
    return f"reserve failed: {error_of(proc)}"


def start(
    env: Env,
    run_id: str,
    mode: str,
    reviewer_diff: Path,
    input_parts: List[Path],
    head: Optional[str],
    raw_diff: Optional[Path],
    base: Optional[str],
    config: Path,
    root: Path,
    chosen: List[str],
    planned_reconciler: str,
) -> Result:
    """Capture once, write the reviewer diff from it, then resolve the model,
    reserve, assemble and launch for each candidate. Exit 0 when any reviewer
    is enrolled, else 1. `planned_reconciler` is the model `candidates` was
    given; it is recorded for submit and never checked against the cohort."""
    tdir = run_dir(env, run_id)
    if not planned_reconciler:
        raise DriverError("--reconciler-model is empty")
    if mode == "pr" and (not head or raw_diff is None or base is not None):
        raise DriverError("--mode pr takes --head and --raw-diff, not --base")
    if mode == "local" and (not base or head is not None or raw_diff is not None):
        raise DriverError("--mode local takes --base, not --head or --raw-diff")
    if not chosen:
        raise DriverError("start needs at least one --candidate")
    if len(set(chosen)) != len(chosen):
        raise DriverError("a --candidate is repeated")
    unknown = sorted(set(chosen) - set(env.proto["reviewers"]))
    if unknown:
        raise DriverError(f"not a trial reviewer: {', '.join(unknown)}")
    if (tdir / "start.json").exists():
        raise DriverError(f"run {run_id} has already started")
    reviewer_diff = reviewer_diff.absolute()

    entries: List[Dict[str, Any]] = [
        {"reviewer": r, "status": "fallback", "reserved": False} for r in chosen
    ]
    out: Dict[str, Any] = {
        "run_id": run_id,
        "trial_dir": str(tdir),
        "capture": None,
        "reviewer_diff": {"written": False, "path": str(reviewer_diff)},
        "reviewers": entries,
    }

    def nobody(stage: str, reason: str) -> Result:
        for e in entries:
            e.update(stage=stage, reason=reason)
        return out, 1

    argv = [env.python, str(env.snapshot), "capture", "--mode", mode]
    if mode == "pr":
        assert head is not None and raw_diff is not None
        argv += ["--head", head, "--raw-diff", str(raw_diff)]
    else:
        assert base is not None
        argv += ["--base", base]
    argv += ["--repo", str(root)]
    cap = env.run(argv, CAPTURE_TIMEOUT_S)
    receipt = last_json(cap.stdout) or {}
    capture_id, digest = receipt.get("capture_id"), receipt.get("digest")
    if (
        cap.code != 0
        or not isinstance(capture_id, str)
        or not env.capture_re.match(capture_id)
        or not isinstance(digest, str)
        or not env.sha_re.match(digest)
    ):
        return nobody("capture", f"capture failed: {error_of(cap)}")
    out["capture"] = {"capture_id": capture_id, "digest": digest}

    # Written beside OUT and renamed, so a failed diff leaves OUT unwritten
    # and the skill writes it the ordinary way.
    tmp = reviewer_diff.with_name(f".{reviewer_diff.name}.{os.getpid()}.tmp")
    diff = env.run(
        [
            env.python,
            str(env.snapshot),
            "diff",
            "--capture",
            capture_id,
            "--config",
            str(config),
            "--root",
            str(root),
            "--repo",
            str(root),
            "--json",
            "--out",
            str(tmp),
        ],
        CAPTURE_TIMEOUT_S,
    )
    report = last_json(diff.stdout)
    if report is not None:
        # It names the temporary file, renamed below; `path` is the one to read.
        report.pop("out", None)
    if diff.code not in (0, 3):
        try:
            tmp.unlink()
        except OSError:
            pass
        return nobody("diff", f"reviewer diff failed: {error_of(diff)}")
    try:
        if tmp.exists():
            os.replace(tmp, reviewer_diff)
    except OSError as exc:
        return nobody("diff", f"reviewer diff failed: {exc}")
    out["reviewer_diff"] = {
        "written": reviewer_diff.exists(),
        "path": str(reviewer_diff),
        "exit": diff.code,
        "report": report,
    }
    if diff.code == 3:
        # Empty, as for the ordinary writer: nothing to review.
        return nobody("diff", "the reviewer diff is empty")

    try:
        tdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(tdir, 0o700)
    except OSError as exc:
        return nobody("reserve", f"trial dir unusable: {exc}")

    def save() -> None:
        write_json(
            tdir / "start.json",
            {
                "run_id": run_id,
                "mode": mode,
                "planned_reconciler": planned_reconciler,
                "capture": out["capture"],
                "reviewer_diff": str(reviewer_diff),
                "reviewers": entries,
            },
        )

    save()
    for e in entries:
        _start_one(env, run_id, tdir, e, capture_id, digest, input_parts, reviewer_diff)
        save()
    return out, 0 if launched({"reviewers": entries}) else 1


def _start_one(
    env: Env,
    run_id: str,
    tdir: Path,
    e: Dict[str, Any],
    capture_id: str,
    digest: str,
    input_parts: List[Path],
    reviewer_diff: Path,
) -> None:
    reviewer = e["reviewer"]
    pair_file = tdir / f"{reviewer}.pair.json"
    # Resolved again, not read from `candidates`, which was another process:
    # the model must be fixed when the slot is taken, and an unavailable one
    # must not take it.
    try:
        model = trial_model(reviewer, env.proto)
    except (ModelUnavailable, ResolveRefused) as exc:
        e.update(stage="resolve", reason=resolve_failure(exc))
        return
    res = env.run(
        env.trial_argv(
            "reserve",
            "--reviewer",
            reviewer,
            "--run-id",
            run_id,
            "--capture-digest",
            digest,
            "--model-id",
            model["model_id"],
            "--model-family",
            model["model_family"],
            "--effort",
            model["effort"],
        ),
        RESERVE_TIMEOUT_S,
    )
    line = last_json(res.stdout) or {}
    e["outcome"] = line.get("outcome")
    if res.code != 0:
        e.update(stage="reserve", reason=_reserve_reason(res))
        return
    raw_pair = line.get("pair")
    pair: Dict[str, Any] = raw_pair if isinstance(raw_pair, dict) else {}
    pk = pair.get("pair_key")
    # From here the slot is consumed, whatever happens next (the design: "an
    # aborted pair consumes its slot").
    e["reserved"] = True
    if not isinstance(pk, dict):
        e.update(stage="reserve", reason="reserve printed no pair")
        return
    e["pair_key"] = pk
    stamps = tdir / f"{reviewer}.time"
    input_file = tdir / f"{reviewer}.input"
    child_dir = tdir / reviewer
    try:
        write_atomic(pair_file, (json.dumps(line) + "\n").encode())
        write_atomic(stamps, f"{int(env.now())}\n".encode())
        data = _DISPATCH.assemble(
            env.review_prompt.read_bytes(),
            [part.read_bytes() for part in input_parts],
            reviewer_diff.read_bytes(),
        )
        write_atomic(input_file, data)
    except OSError as exc:
        e.update(stage="input", reason=f"input: {exc}")
        _abandon(env, e, pair, child_dir)
        return
    lau = env.run(
        env.trial_argv(
            "launch",
            "--pair",
            str(pair_file),
            "--capture",
            capture_id,
            "--input",
            str(input_file),
            "--run-dir",
            str(child_dir),
        ),
        LAUNCH_TIMEOUT_S,
    )
    if lau.code != 0 or not isinstance(
        (last_json(lau.stdout) or {}).get("run_dir"), str
    ):
        what = "error" if lau.code == 2 else "failed"
        e.update(stage="launch", reason=f"launch {what}: {error_of(lau)}")
        # A launch that exited 0 without its run dir may have detached, and
        # one that timed out may have detached after the kill: either can
        # still record its children, so only a refused launch is abandoned.
        if lau.code not in (0, TIMED_OUT):
            _abandon(env, e, pair, child_dir)
        return
    e.update(status="enrolled", run_dir=str(child_dir))
    e.pop("stage", None)
    e.pop("reason", None)


def _abandon(
    env: Env, e: Dict[str, Any], pair: Dict[str, Any], child_dir: Path
) -> None:
    """Record a reserved pair that never launched as `abandoned` (both
    children), so the store holds its outcome and `audit` lists it under
    `aborted`. A run dir with launch.json means a launcher started and owns
    the children's dispositions, so it is left alone. So is a pair whose
    children reserve did not report as all still `reserved`: a retried
    reservation (`existing`) can return a pair an earlier launch already
    moved on, and its outcome is that launch's to record."""
    if (child_dir / "launch.json").exists():
        return
    children = pair.get("children")
    moved = [
        c
        for c in PAIR_CHILDREN
        if not isinstance(children, dict)
        or not isinstance(children.get(c), dict)
        or children[c].get("disposition") != "reserved"
    ]
    if moved:
        e["abandoned"] = False
        e["reason"] += f"; not recorded abandoned: {', '.join(moved)} not reserved"
        return
    if env.abandon is None:
        e["abandoned"] = False
        return
    try:
        env.abandon(pair["pair_key"], e["stage"], e["reason"])
    except Exception as exc:  # a store problem never fails the review
        e["abandoned"] = False
        e["reason"] += f"; not recorded abandoned: {exc}"
        return
    e["abandoned"] = True


# --- wait-diff -------------------------------------------------------------------


def parse_disposition(text: str) -> Optional[Dict[str, Any]]:
    """classify's `DISPOSITION:` line as {"disposition", "agent", "verdict"?,
    "class"?, "reason"?}, else None."""
    for line in text.splitlines():
        match = DISPOSITION_RE.match(line.strip())
        if not match:
            continue
        out: Dict[str, Any] = {"disposition": match.group(1), "agent": match.group(2)}
        rest = match.group(3)
        reason = re.search(r"\breason=(.*)$", rest)
        if reason:
            out["reason"] = reason.group(1).strip()
            rest = rest[: reason.start()]
        for key, value in re.findall(r"\b(verdict|class)=(\S+)", rest):
            out[key] = value
        return out
    return None


def _enrolled_entry(start: Optional[Dict[str, Any]], reviewer: str) -> Dict[str, Any]:
    for e in launched(start):
        if e.get("reviewer") == reviewer:
            return e
    raise DriverError(f"{reviewer} is not enrolled in this run")


def read_stamps(stamps: Path) -> Tuple[int, Optional[int]]:
    """The opening stamp, and the closing one when an earlier wait-diff
    wrote it but not its result."""
    try:
        lines = [
            x for x in stamps.read_text(encoding="utf-8").splitlines() if x.strip()
        ]
        opening = int(lines[0].strip())
        closing = int(lines[1].strip()) if len(lines) > 1 else None
    except (OSError, ValueError, IndexError):
        raise DriverError(f"{stamps}: no opening stamp")
    return opening, closing


def _written_after(done: Path, closed: Optional[int]) -> bool:
    """True when a reused closing stamp predates `done`: the child finished
    after the wait already closed at the deadline, so it counts as timed
    out, as it did for the call that wrote the stamp."""
    if closed is None:
        return False
    try:
        return int(done.stat().st_mtime) > closed
    except OSError:
        return False


def _finished_at(record: Any, opening: int, closing: int) -> int:
    """When the child finished, as its `diff.done` says, in whole seconds;
    `closing`, when the wait first saw it, if that is earlier or the record
    gives no usable time."""
    timings = record.get("timings") if isinstance(record, dict) else None
    ended = timings.get("ended_at") if isinstance(timings, dict) else None
    if isinstance(ended, bool) or not isinstance(ended, (int, float)):
        return closing
    return int(ended) if opening <= ended < closing else closing


def wait_diff(
    env: Env, run_id: str, reviewer: str, max_wait: Optional[float]
) -> Result:
    """Wait for `diff.done` up to the shared deadline plus GRACE_S from the
    opening stamp, close the stamp file and classify a `ran` output. The
    closing stamp is when this call saw the child done, which can be long
    after it finished when the caller was waiting on something else;
    `ready_at` is when it finished, and `duration_s` ends there. Exit 0
    when the output may reach the reconciler, 1 when it may not, 3 when
    --max-wait ran out first (nothing stamped; call again)."""
    tdir = run_dir(env, run_id)
    entry = _enrolled_entry(load_start(env, run_id), reviewer)
    saved = tdir / f"{reviewer}.wait.json"
    prior = read_json_file(saved)
    if isinstance(prior, dict):
        return prior, 0 if prior.get("output") else 1
    stamps = tdir / f"{reviewer}.time"
    opening, closed = read_stamps(stamps)
    deadline = opening + deadline_s(env.proto, "shared_deadline_seconds") + GRACE_S
    child_dir = Path(str(entry["run_dir"]))
    done = child_dir / "diff.done"
    began = env.now()
    while closed is None and not done.is_file():
        now = env.now()
        if now >= deadline:
            break
        if max_wait is not None and now - began >= max_wait:
            return {"reviewer": reviewer, "pending": True}, 3
        env.sleep(max(0.0, min(POLL_S, deadline - now)))

    if closed is not None:
        # A retry after the result failed to save: classify reads the stamp
        # file, so it keeps exactly two lines.
        closing = closed
    else:
        closing = int(env.now())
        try:
            with stamps.open("a", encoding="utf-8") as fh:
                fh.write(f"{closing}\n")
        except OSError as exc:
            raise DriverError(f"{stamps}: cannot close: {exc}")
    reason: Optional[str] = None
    ready_at = closing
    if done.is_file() and not _written_after(done, closed):
        try:
            record = read_json_file(done)
        except DriverError:
            record = None
        ready_at = _finished_at(record, opening, closing)
        disposition = record.get("disposition") if isinstance(record, dict) else None
        if disposition not in CHILD_DISPOSITIONS:
            disposition, reason = "failed", "diff.done unreadable"
        elif isinstance(record, dict) and record.get("rejected"):
            # It exited 0 and the launcher, by classify's own rule, ended it
            # `failed` for the store. The live review reads it as it always
            # has: a child that ran, with classify's rejection below.
            disposition = "ran"
        elif isinstance(record, dict) and isinstance(record.get("reason"), str):
            reason = record["reason"]
    else:
        disposition, reason = "timed-out", "no diff.done by the deadline"

    classify: Optional[Dict[str, Any]] = None
    output: Optional[str] = None
    diff_out = child_dir / "diff.out"
    if disposition == "ran":
        proc = env.run(
            [
                env.python,
                str(env.gate),
                "classify",
                reviewer,
                "--output",
                str(diff_out),
                "--stamps",
                str(stamps),
            ],
            QUICK_TIMEOUT_S,
        )
        classify = parse_disposition(proc.stdout) or {
            "disposition": "failed",
            "reason": f"classify printed no disposition ({error_of(proc)})",
        }
        if classify["disposition"] == "ran":
            output = str(diff_out)
    if output is not None:
        record_as = "ran"
    elif disposition == "timed-out":
        record_as = "timed-out"
    else:
        record_as = "failed"
    result = {
        "reviewer": reviewer,
        "disposition": disposition,
        "reason": reason,
        "classify": classify,
        "record": record_as,
        "ready_at": ready_at,
        "duration_s": ready_at - opening,
        "output": output,
    }
    write_json(saved, result)
    return result, 0 if output else 1


# --- submit ----------------------------------------------------------------------


def _read_list(path: Path, what: str) -> List[Any]:
    data = read_json_file(path)
    if not isinstance(data, list):
        raise DriverError(f"{path}: {what} must be a JSON array")
    return data


def _sources(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, src in enumerate(_read_list(path, "sources")):
        where = f"{path}: sources[{i}]"
        if not isinstance(src, dict):
            raise DriverError(f"{where} must be an object")
        if not isinstance(src.get("label"), str) or not isinstance(
            src.get("findings"), str
        ):
            raise DriverError(f"{where} needs a string label and findings")
        if "reviewer" in src and not isinstance(src["reviewer"], str):
            raise DriverError(f"{where}: reviewer must be a string")
        out.append(src)
    return out


def _live_findings(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, f in enumerate(_read_list(path, "findings")):
        where = f"{path}: findings[{i}]"
        if not isinstance(f, dict):
            raise DriverError(f"{where} must be an object")
        severity = f.get("verdict", f.get("severity"))
        # A finding about the change as a whole names no file: null, as
        # co_review_verdicts.py accepts it.
        file = f.get("file")
        if not (
            "file" in f
            and (file is None or isinstance(file, str))
            and isinstance(f.get("issue"), str)
            and isinstance(severity, str)
        ):
            raise DriverError(
                f"{where} needs a string issue and verdict, and a string or null file"
            )
        line = f.get("line")
        out.append(
            {
                "file": file,
                "line": line if type(line) is int else None,
                "issue": f["issue"],
                "severity": severity,
            }
        )
    return out


def _mishandled(reviewer: str, wait: Any, tagged: bool) -> str:
    """Why the live review's own handling leaves `reviewer` ungraded, "" when
    it does not. This says nothing about either child: records.py reads a child
    that ran as missing data here, never as a failure."""
    if not isinstance(wait, dict):
        return f"{reviewer}'s diff child was never waited on"
    if wait.get("output") and not tagged:
        return f"{reviewer}'s diff.out did not reach the reconciler"
    return ""


def _diff_failure(reviewer: str, wait: Any) -> str:
    """Why `reviewer`'s diff child gave the live review nothing, "" when it
    gave something."""
    if wait.get("output"):
        return ""
    disposition = wait.get("disposition")
    classify = wait.get("classify")
    if disposition == "ran" and isinstance(classify, dict):
        why = f"{reviewer}'s diff child ran, but classify said {classify.get('disposition')}"
        if classify.get("reason"):
            why += f" ({classify['reason']})"
        return why
    return f"{reviewer}'s diff child {disposition}"


LABEL_RE = re.compile(r"Reviewer ([A-Z]{1,2})")


def next_label(labels: List[str]) -> str:
    """The neutral label that follows the last of `labels`, as the live review
    would have given it: no letter is skipped or used twice, so a packet with
    it reads like any other."""
    used = [m.group(1) for m in map(LABEL_RE.fullmatch, labels) if m]
    if not used:
        return "Reviewer A"
    last = max(used, key=lambda s: (len(s), s))
    if last == "ZZ":
        raise DriverError("no neutral label is left")
    if last[-1] != "Z":
        return f"Reviewer {last[:-1]}{chr(ord(last[-1]) + 1)}"
    return "Reviewer AA" if len(last) == 1 else f"Reviewer {chr(ord(last[0]) + 1)}A"


def _skip_rows(
    env: Env, run_id: str, skipped: List[Tuple[Dict[str, Any], str]]
) -> List[Dict[str, Any]]:
    """One no-input row per ungraded repo half, shaped like grade's own
    no-input rows, so the owner's `audit` lists it under `no_input`. records.py
    reads no failure from it: a grading that did not happen is missing data."""
    grading_id = uuid.uuid4().hex
    rows = []
    for e, reason in skipped:
        rows.append(
            {
                "schema": 1,
                "trial_version": env.proto["trial_version"],
                "host": env.host,
                "run_id": run_id,
                "grading_id": grading_id,
                "seed": None,
                "packet": "swap",
                "target": e["reviewer"],
                "dispatch_index": None,
                "status": "no-input",
                "reason": f"not graded: {reason}",
                "pair_keys": {e["reviewer"]: e.get("pair_key")},
                "source_contexts": {},
                "sources": None,
                "file": None,
                "line": None,
                "verdict": None,
                "omitted_path": None,
                "issue": None,
                "recommended_fix": None,
                "rationale": None,
                "base_matches_live": None,
                "diff_no_output": [],
                "graded_at": None,
                "submit_skip": True,
            }
        )
    return rows


def reconciler_record(
    env: Env,
    start_state: Optional[Dict[str, Any]],
    actual: Optional[str],
    reason: Optional[str],
) -> Dict[str, Any]:
    """The reconciler that ran against the one the pair was reserved for.
    `planned` is what `start` recorded; a run started before it recorded one
    has the protocol's exact model, or null when the protocol names none.
    `substituted`: the cohort's rule rejects `actual`, or `actual` is None, a
    reconciler whose model is unknown. `changed`: the rule accepts it, but it
    is not the planned one. Either pair keeps its slot and is still graded;
    `audit` lists both."""
    state = start_state or {}
    if "planned_reconciler" in state:
        planned = state["planned_reconciler"]
    else:
        planned = (env.proto.get("eligibility") or {}).get("reconciler_model")
    try:
        matches = actual is not None and reconciler_matches(env.proto, actual)
    except ValueError as exc:
        raise DriverError(str(exc)) from exc
    rec: Dict[str, Any] = {
        "planned": planned,
        "actual": actual,
        "substituted": not matches,
        "changed": matches and planned is not None and actual != planned,
    }
    if reason:
        rec["reason"] = reason
    return rec


def submit(
    env: Env,
    run_id: str,
    sources_path: Path,
    findings_path: Path,
    diff_path: Optional[Path],
    reconciler_model: Optional[str] = None,
    reconciler_reason: Optional[str] = None,
) -> Result:
    """Write grade.json and live-findings.json and start `grade` detached;
    with no enrolled reviewer left, record the skip and start nothing. A
    reviewer whose diff child failed is still graded, for its repo child: the
    live packet has no section for it, so it gets the next free label, which
    only its own swap packet will carry. Two such reviewers share that label,
    since no packet carries both, and a packet with the second letter alone
    would show that one is missing. Exit 0
    when grade started, 1 when it did not. `reconciler_model` is the model
    that produced the live verdicts, None when unknown."""
    tdir = run_dir(env, run_id)
    start_state = load_start(env, run_id)
    reconciler = reconciler_record(
        env, start_state, reconciler_model, reconciler_reason
    )
    marker = tdir / "submit.json"
    if marker.exists():
        raise DriverError(f"run {run_id} was already submitted; grade never runs twice")
    sources = _sources(sources_path)
    live = _live_findings(findings_path)
    tags = [s["reviewer"] for s in sources if "reviewer" in s]
    if len(set(tags)) != len(tags):
        raise DriverError("a reviewer tags more than one source")
    runs = launched(start_state)
    stray = sorted(set(tags) - {e["reviewer"] for e in runs})
    if stray:
        raise DriverError(f"a source is tagged with an unlaunched reviewer: {stray[0]}")
    if not runs:
        return {
            "started": False,
            "skipped_line": NONE_ENROLLED,
            "enrolled": [],
            "not_enrolled": [],
            "diff_failed": [],
            "reconciler": reconciler,
        }, 1

    enrolled: List[Dict[str, Any]] = []
    graded_runs: List[Dict[str, Any]] = []
    not_enrolled: List[Tuple[Dict[str, Any], str]] = []
    diff_failed: List[Dict[str, str]] = []
    unlisted = next_label([s["label"] for s in sources])
    for e in runs:
        reviewer = e["reviewer"]
        wait = read_json_file(tdir / f"{reviewer}.wait.json")
        tagged = next((s for s in sources if s.get("reviewer") == reviewer), None)
        why = _mishandled(reviewer, wait, tagged is not None)
        failure = "" if why else _diff_failure(reviewer, wait)
        if tagged and (why or failure):
            # wait-diff gave the live review nothing to paste. An empty section
            # would put a "(none)" in the base packet, which tells its grader
            # that a review failed.
            raise DriverError(
                f"source {tagged['label']!r} is tagged {reviewer}, but "
                f"{why or failure}: a reviewer with no output has no source"
            )
        if why:
            not_enrolled.append((e, why))
            continue
        if failure:
            diff_failed.append({"reviewer": reviewer, "reason": failure})
        graded_runs.append(e)
        enrolled.append(
            {
                "reviewer": reviewer,
                "label": tagged["label"] if tagged else unlisted,
                "live": tagged is not None,
                "pair_key": e.get("pair_key"),
                "launch_dir": str(Path(str(e["run_dir"])).absolute()),
            }
        )
    state: Dict[str, Any] = {
        "enrolled": [x["reviewer"] for x in enrolled],
        "not_enrolled": [
            {"reviewer": e["reviewer"], "reason": r} for e, r in not_enrolled
        ],
        "diff_failed": diff_failed,
        "reconciler": reconciler,
    }
    out: Dict[str, Any] = dict(state)

    def record_skips(skipped: List[Tuple[Dict[str, Any], str]]) -> None:
        # Its repo child may finish later, but no grading will ever name it;
        # this row is how `audit` sees the ungraded repo half. It runs only
        # after the marker is written: any earlier failure exits with no
        # marker, and the marker refuses the retry that would append the rows
        # a second time.
        if not skipped:
            return
        try:
            env.append_rows(env.rows_path, _skip_rows(env, run_id, skipped))
        except OSError as exc:
            out["record_error"] = str(exc)

    if not enrolled:
        line = "➖ skipped — " + "; ".join(r for _, r in not_enrolled)
        state.update(started=False, skipped_line=line)
        write_json(marker, state)
        record_skips(not_enrolled)
        out.update(started=False, skipped_line=line)
        return out, 1

    capture = (start_state or {}).get("capture") or {}
    diff_file = diff_path or Path(str((start_state or {}).get("reviewer_diff")))
    try:
        diff_text = diff_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DriverError(f"{diff_file}: unreadable live diff: {exc}")
    packet = {
        "trial_version": env.proto["trial_version"],
        "run_id": run_id,
        "host": env.host,
        "capture": capture.get("capture_id"),
        "reconciler": {k: reconciler[k] for k in ("planned", "actual")},
        "live": {
            "diff": diff_text,
            "sources": [
                {"label": s["label"], "findings": s["findings"]} for s in sources
            ],
        },
        "enrolled": enrolled,
    }
    env.check_grade_input(packet)
    grade_dir = tdir / "grade"
    try:
        grade_dir.mkdir(mode=0o700, exist_ok=True)
        write_json(grade_dir / "grade.json", packet)
        write_json(grade_dir / "live-findings.json", live)
    except OSError as exc:
        raise DriverError(f"{grade_dir}: cannot write: {exc}")
    if env.spawn_grade is None:
        raise DriverError("no grade launcher")
    started_at = env.now()
    # The marker goes first: a crash after the spawn must never let a second
    # submit start grade again.
    state.update(started=True, skipped_line=None, grade_started_at=started_at)
    write_json(marker, state)
    record_skips(not_enrolled)
    try:
        env.spawn_grade(grade_dir)
    except OSError as exc:
        # No grade will ever write grade.exit, so a marker left saying
        # "started" would hold `appendix` until the grading deadline. Say
        # why nothing started, and record the halves no grading will name.
        reason = f"grade did not start: {exc}"
        line = f"➖ skipped — {reason}"
        del state["grade_started_at"]
        state.update(started=False, skipped_line=line)
        try:
            write_json(marker, state)
        except OSError:
            # A marker left saying "started" is the deadline wait this path
            # exists to avoid. With none, appendix fails at once and submit
            # can be run again; that retry appends the not_enrolled rows a
            # second time, which costs less than waiting out the grading
            # deadline.
            try:
                marker.unlink()
            except OSError:
                pass
            raise
        record_skips([(e, reason) for e in graded_runs])
        out.update(started=False, skipped_line=line)
        return out, 1
    try:
        state["shown_at"] = env.now()
        write_json(marker, state)
    except OSError as exc:
        # grade is running; appendix measures from its start instead.
        out["shown_at_error"] = str(exc)
    out.update(started=True, skipped_line=None)
    return out, 0


# --- appendix --------------------------------------------------------------------


def _finding_line(f: Dict[str, Any]) -> str:
    if f["file"] is None:
        where = "no file"
    elif f.get("line") is None:
        where = f"`{f['file']}`"
    else:
        where = f"`{f['file']}:{f['line']}`"
    return (
        f"- ❓ {LABEL_PLACEHOLDER}: {f['issue']} — {where} · raised by "
        f"{', '.join(f['raised_by'])} · fix: {f['recommended_fix']}"
    )


# Why a reviewer's swap has no grade, by its run's status.
NOT_GRADED = {
    "invalid": "the grader's answer was invalid",
    "missing": "grading did not finish",
    "no-input": "its repo review gave no output to grade",
}


def render(
    outcome: str,
    summary: str,
    findings: List[Dict[str, Any]],
    extra_time_s: Optional[int],
    ungraded: Tuple[Dict[str, str], ...] = (),
) -> Dict[str, Any]:
    lines = [HEADING, "", summary]
    if findings:
        lines.append("")
        lines.extend(_finding_line(f) for f in findings)
    if ungraded:
        named = "; ".join(
            f"{u['reviewer']} ({NOT_GRADED.get(u['status'], u['status'])})"
            for u in ungraded
        )
        lines += ["", f"**Not graded, extra findings unknown:** {named}"]
    extra = None
    if extra_time_s is not None:
        extra = f"**Extra time:** {extra_time_s}s after the live report, apart from its latency"
        lines += ["", extra]
    return {
        "outcome": outcome,
        "summary": summary,
        "findings": findings,
        "ungraded": list(ungraded),
        "extra_time_s": extra_time_s,
        "extra_time": extra,
        "markdown": "\n".join(lines) + "\n",
    }


def _appendix_findings(data: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    raw = data.get("findings")
    if not isinstance(raw, list):
        return None
    out = []
    for f in raw:
        if not isinstance(f, dict):
            return None
        raised, file = f.get("raised_by"), f.get("file")
        if (
            "file" not in f
            or not (file is None or isinstance(file, str))
            or not isinstance(f.get("issue"), str)
            or not isinstance(raised, list)
            or not all(isinstance(r, str) for r in raised)
        ):
            return None
        line = f.get("line")
        fix = f.get("recommended_fix")
        out.append(
            {
                "file": file,
                "line": line if type(line) is int else None,
                "issue": f["issue"],
                "severity": "high",
                "recommended_fix": fix if isinstance(fix, str) else "",
                "raised_by": sorted(raised),
            }
        )
    return out


def _appendix_ungraded(data: Dict[str, Any]) -> Optional[Tuple[Dict[str, str], ...]]:
    """The reviewers appendix.json says have no graded swap; None when that
    list is malformed. A file from before the list has none to name."""
    raw = data.get("ungraded", [])
    if not isinstance(raw, list) or not all(
        isinstance(u, dict)
        and isinstance(u.get("reviewer"), str)
        and isinstance(u.get("status"), str)
        for u in raw
    ):
        return None
    return tuple({k: u[k] for k in ("reviewer", "status")} for u in raw)


def _grade_failure(grade_dir: Path) -> str:
    try:
        status = (grade_dir / "grade.exit").read_text(encoding="utf-8").strip()
    except OSError:
        status = "?"
    try:
        stdout = (grade_dir / "grade.out").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        stdout = ""
    line = last_json(stdout)
    if line is not None and isinstance(line.get("error"), str) and line["error"]:
        return str(line["error"])
    return f"exit status {status}"


def appendix(env: Env, run_id: str, max_wait: Optional[float]) -> Result:
    """Wait for the detached grade, bounded by the shared plus the grading
    deadline from grade's start, and render the appendix. Never starts or
    re-runs `grade`. Exit 0, or 3 when --max-wait ran out first."""
    tdir = run_dir(env, run_id)
    if not launched(load_start(env, run_id)):
        return render("none-enrolled", NONE_ENROLLED, [], None), 0
    state = read_json_file(tdir / "submit.json")
    if not isinstance(state, dict):
        raise DriverError(f"run {run_id} has not been submitted")
    if not state.get("started"):
        line = state.get("skipped_line")
        return render("skipped", str(line or NONE_ENROLLED), [], None), 0
    started_at = state.get("grade_started_at")
    shown_at = state.get("shown_at", started_at)
    if not isinstance(started_at, (int, float)) or not isinstance(
        shown_at, (int, float)
    ):
        raise DriverError("submit.json has no grade start time")
    grade_dir = tdir / "grade"
    exit_file = grade_dir / "grade.exit"
    deadline = (
        started_at
        + deadline_s(env.proto, "shared_deadline_seconds")
        + deadline_s(env.proto, "grading_deadline_seconds")
    )
    began = env.now()
    while not exit_file.is_file():
        now = env.now()
        if now >= deadline:
            break
        if max_wait is not None and now - began >= max_wait:
            return {"pending": True}, 3
        env.sleep(max(0.0, min(POLL_S, deadline - now)))
    exited = exit_file.is_file()
    extra = max(0, int(round(env.now() - shown_at)))

    try:
        data = read_json_file(grade_dir / "appendix.json")
    except DriverError:
        return render(
            "grading-failed",
            "➖ skipped — grading failed: appendix.json unreadable",
            [],
            extra,
        ), 0
    if data is None:
        if not exited:
            # grade keeps running; it is never re-run.
            return render(
                "grading-deadline", "➖ skipped — grading deadline", [], extra
            ), 0
        why = _grade_failure(grade_dir)
        return render(
            "grading-failed", f"➖ skipped — grading failed: {why}", [], extra
        ), 0
    if not isinstance(data, dict):
        return render(
            "grading-failed",
            "➖ skipped — grading failed: appendix.json malformed",
            [],
            extra,
        ), 0
    if "skipped" in data:
        return render("skipped", f"➖ skipped — {data['skipped']}", [], extra), 0
    findings = _appendix_findings(data)
    ungraded = _appendix_ungraded(data)
    if findings is None or ungraded is None:
        return render(
            "grading-failed",
            "➖ skipped — grading failed: appendix.json malformed",
            [],
            extra,
        ), 0
    if ungraded and not findings:
        # Never "no extra findings": nobody looked at these reviewers' swaps.
        missing = {u["reviewer"] for u in ungraded}
        summary = (
            "➖ unknown — no reviewer's swap graded"
            if missing >= set(state.get("enrolled") or [])
            else "➖ incomplete — the swaps that graded add nothing"
        )
        return render("swaps-ungraded", summary, [], extra, ungraded), 0
    if not findings:
        return render("no-findings", "➖ none — no extra findings", [], extra), 0
    n = len(findings)
    summary = f"{n} judgment call{'s' if n != 1 else ''}, never fixes:"
    return render("findings", summary, findings, extra, ungraded), 0
