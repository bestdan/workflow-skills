"""The trial's orchestration: the outbox transport, the store probe, the
verifier's schedule and the wording of `gate`'s `cause`.

co-review-trial.py loads this file by path and calls it as `operations`. A
fault here shows in `audit` or in `gate`'s line, or keeps the gate closed;
what decides which pairs count, or what the verifier is told, stays there.
So a protocol with an operations file pins this one in it, and a change here
is a logged amendment (dev_docs/designs/2026-12-18-trial-reviewer-model-rule.md,
"Which pinned files are core").

Everything here that belongs to co-review-trial.py, its sibling modules
included, is reached as `core.<name>` and looked up when it is used, so a
name patched there is seen here. Nothing may use `core` while this file
loads, a default argument included: bind() has not run yet.

These subcommands are co-review-trial.py's. Its docstring has the others and
the state layout (T, the outbox and the keyed records):

- `flush` sends the queued child updates (the outbox) to the store,
  oldest first, and prints {"outcome": "flushed"|"unreachable"|"contended"|
  "error", "flushed", "rejected", "remaining", "reason"?}. Exit 0 flushed:
  every update queued when the flush listed the outbox was sent or set aside;
  one queued while it ran is not sent, stays queued for the next flush, and
  is counted in `remaining`, the queue depth when the flush returned. Exit 3
  unreachable, 4 contended (another flush holds the outbox lock), 2 error (a
  lock the filesystem cannot take included). `--detach` forks into its own
  session and returns at once with {"detached": true, "log"}; the detached
  flush writes its own result line to T/last-flush.log, and
  {"outcome": "error", "reason"} there when the flush raised or the detach
  failed after its first fork. When the first fork itself fails, the flush
  runs in the foreground instead: it prints the plain `flush` line and exits
  as `flush` does, and writes the same line to T/last-flush.log.
- `store-check` is what makes the `store` gate record hold. For each
  registered version but a rehearsal, in registry order (or
  --trial-version's alone, which may be one), it reads that protocol, builds
  T/store-clone in that version's root for reservation_store.remote, runs a
  live `ls-remote` and writes T/store.json there, and prints one line; the
  default protocol's line is the one below, and another version's names it, `co-review trial store (<version>)`. It
  exits 0 only when every line is a PASS. Each line is
  `PASS  co-review trial store — ...` (exit 0: the store is off because the
  remote is unset and the outbox holds nothing, queued or rejected, or the
  remote is reachable, the key matches and the outbox is empty) or
  `WARN  ...` (exit 1, naming each problem; with the remote unset, the
  queued and rejected counts). It never prints the remote URL.
- `detect` starts a re-verification as soon as a new CLI version is seen,
  whether or not the review at hand is eligible. For each registered version
  but a rehearsal (or --trial-version's alone, which may be one) and each
  reviewer it enrolls, it starts co-review-trial-verify.py in the background when every gate record but
  `cli_verification` holds, the installed version has no passing record (or,
  under the keyed layout, none for the reviewer's isolation binding) and
  maybe_reverify()'s backoff allows it. It never waits for a run. Each line is
  {"reviewer", "installed", "reverify", "reason", "trial_version"}:
  `installed` is the installed version, null when it cannot be read or was
  not asked for (no consent names the reviewer); `reverify` is the version a
  run was just started for, else null; `reason` is `model_unavailable:
  <why>` when co-review resolves no model for the reviewer or the version
  pins another, `resolve error: <why>` when the resolver refused it, the
  error when no record can be keyed or bound (maybe_reverify()), or the
  error when one of the reviewer's state records is unreadable or malformed,
  else null. Exit 0 whether or not a run started. The cheap checks come
  first: the resolver (`agy models`, or `codex debug models` when the
  operator's config sets no effort) and the store probe (`git ls-remote`)
  run only when a run would otherwise start.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

OUTBOX_LOCK_WAIT_SECONDS = 2.0
FLUSH_EXIT = {"flushed": 0, "unreachable": 3, "contended": 4, "error": 2}
STORE_CHECK_NAME = "co-review trial store"

# co-review-trial.py's names, from bind().
core: Any = None


def bind(lookup: Any) -> None:
    """Take the object whose attributes are co-review-trial.py's names."""
    global core
    core = lookup


# --- gate's cause ------------------------------------------------------------

# How an attempt's `error` says the model is unavailable: driver.py's
# resolve_failure() and arms.py's codex catalog check, then arms.py's agy
# roster check. A builder's text sits inside not_run_error()'s sentence.
MODEL_UNAVAILABLE_TEXTS = ("model_unavailable: ", "agy model unavailable: ")


def gate_cause(missing: List[str]) -> Optional[str]:
    """The one name for why the gate is closed, by precedence; None when it is
    open. A bad key also closes `store`, so it comes first of the two. The
    others go by their own names, but `cli_verification`, whose cause is
    verification_cause()'s and only matters once no other record is missing:
    `gate` starts no run before that."""
    if "consent" in missing:
        return "consent_missing"
    if "key_commitment" in missing:
        return "key_mismatch"
    own_name = ("store", "permissions", "frozen")
    return next((name for name in own_name if name in missing), None)


def verification_cause(
    reviewer: str,
    proto: Dict[str, Any],
    installed: Optional[str],
    family: Optional[str],
    failures: List[str],
) -> str:
    """Why `cli_verification` alone keeps the gate closed when `gate` started
    no run, the first that applies:

    - `model_unavailable`: the resolver has no model this version can run
      (`failures`, what it and maybe_reverify() gave as the reason);
    - `cli_verification`: no run can start as things are;
    - `verification_pending`: a run is in flight;
    - `isolation_failed`: the record passed and is current, so agy's
      exclusions or codex's hooks close the gate, or this key's last run
      failed;
    - by the `error` of this key's last run, `model_unavailable`, or
      `cli_verification` when someone has to read it;
    - `verification_pending`: anything else, which heals by itself.

    "This key" is `installed` and, under a keyed protocol, `family`. The files
    are read in reverify_due()'s order, the lock first, so that a malformed one
    is an error only where it already was."""
    if any(f.startswith(MODEL_UNAVAILABLE_TEXTS) for f in failures):
        return "model_unavailable"
    # A key or a binding is asked for again because a run in flight stops
    # maybe_reverify() before it looks.
    if (
        installed is None
        or failures
        or key_problem(reviewer, proto, installed, family) is not None
    ):
        return "cli_verification"
    try:
        if core.verifying(reviewer):
            return "verification_pending"
    except OSError:  # reverify_due() starts no run on it either
        return "cli_verification"
    if record_passed(reviewer, proto, installed, family):
        return "isolation_failed"
    run = last_run(reviewer, proto, installed, family)
    outcome, error = core.get(run, "outcome"), core.get(run, "error")
    if outcome == "failed":
        return "isolation_failed"
    if outcome not in ("setup_error", "not_run"):
        return "verification_pending"
    if not isinstance(error, str):  # an attempt from before errors were kept
        error = ""
    if any(text in error for text in MODEL_UNAVAILABLE_TEXTS):
        return "model_unavailable"
    if outcome == "not_run" and (
        not error or error.startswith(core.quota_error(reviewer))
    ):
        return "verification_pending"
    return "cli_verification"


# --- detect ------------------------------------------------------------------


def detect_reviewer(reviewer: str, proto: Dict[str, Any]) -> Dict[str, Any]:
    """`detect`'s line for one reviewer of the active version."""
    checks = core.gate_checks(
        reviewer,
        proto,
        core.PLUGIN_ROOT,
        core.protocol_files(core.active_protocol_path()),
    )
    installed = reverify = reason = None
    if checks["consent"]():
        installed = core.reverifiable_version(reviewer, proto)
    # The other local records, before maybe_reverify() asks a CLI and the store.
    if (
        installed is not None
        and reverify_due(reviewer, proto, installed)
        and all(checks[n]() for n in ("store_record", "permissions", "frozen"))
    ):
        reverify, reason = maybe_reverify(reviewer, proto, installed, checks["store"])
    return {
        "reviewer": reviewer,
        "installed": installed,
        "reverify": reverify,
        "reason": reason,
        "trial_version": proto["trial_version"],
    }


def cmd_detect(args: argparse.Namespace) -> int:
    versions = (
        list(core.live_registry())
        if args.trial_version is None
        else [args.trial_version]
    )
    for version in versions:
        core.activate(version)
        proto = core.active_protocol()
        for reviewer in proto["reviewers"]:
            try:
                line = detect_reviewer(reviewer, proto)
            except core.TrialError as exc:  # its records; the others still count
                line = {
                    "reviewer": reviewer,
                    "installed": None,
                    "reverify": None,
                    "reason": str(exc),
                    "trial_version": version,
                }
            core.emit(line)
    core.activate(None)
    return 0


# --- the outbox ----------------------------------------------------------------


def outbox_dir() -> Path:
    return core.state_root() / "outbox"


def outbox_files() -> List[Path]:
    """Queued update files, oldest first; dotfiles and rejected/ are not queued."""
    box = outbox_dir()
    try:
        names = sorted(
            n for n in os.listdir(box) if n.endswith(".json") and not n.startswith(".")
        )
    except OSError:
        return []
    return [box / n for n in names if (box / n).is_file()]


def outbox_depth() -> int:
    return len(outbox_files())


def rejected_depth() -> int:
    try:
        names = os.listdir(outbox_dir() / "rejected")
    except OSError:
        return 0
    return sum(1 for n in names if n.endswith(".json"))


OUTBOX_NAME_RE = re.compile(r"^(\d{20})-")
OUTBOX_NS_MAX = 10**20 - 1
# The last timestamp this process put in an outbox name.
_last_outbox_ns = 0


def outbox_ns() -> int:
    """The timestamp for the next outbox name: the wall clock, raised to one
    past the last name this process used and one past the newest name still
    queued, so a backward clock step never sorts a later update first. Only
    queued names matter to queue order, so the floor needs no other record.
    Two processes reading the floor at once can tie; that order does not
    matter, because each pair's updates come from one process."""
    global _last_outbox_ns
    floor = _last_outbox_ns
    for path in outbox_files():
        found = OUTBOX_NAME_RE.match(path.name)
        if found:
            floor = max(floor, int(found.group(1)))
    _last_outbox_ns = min(max(time.time_ns(), floor + 1), OUTBOX_NS_MAX)
    return _last_outbox_ns


def load_queued(path: Path) -> Optional[Dict[str, Any]]:
    """The queued update, or None when the file is not a valid one."""
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rec, dict):
            return None
        core.validate_update(
            rec.get("pair_key"),
            rec.get("child"),
            rec.get("disposition"),
            rec.get("data"),
        )
    except (OSError, ValueError, core.TrialError):
        return None
    return rec


def dead_letter(path: Path) -> None:
    dest = outbox_dir() / "rejected"
    dest.mkdir(parents=True, exist_ok=True)
    os.replace(path, dest / path.name)


def lock_outbox() -> Optional[Any]:
    """The held outbox lock, or None when another flush keeps it past a short
    wait. flush reports an OSError here as `error`."""
    root = core.state_root()
    root.mkdir(parents=True, exist_ok=True)
    return core.lock_within(root / "outbox.lock", OUTBOX_LOCK_WAIT_SECONDS)


def flush_outbox() -> Dict[str, Any]:
    """Send the queue to the store in order. It stops at the first update the
    store cannot take now, so a later one never overtakes it."""
    result: Dict[str, Any] = {"flushed": 0, "rejected": 0, "remaining": outbox_depth()}
    try:
        lock = lock_outbox()
        if lock is None:
            return dict(result, outcome="contended")
        with lock:
            return _flush_locked(result)
    except (core.TrialError, core.store.StoreError, OSError) as exc:
        result["remaining"] = outbox_depth()
        return dict(result, outcome="error", reason=str(exc))


def _flush_locked(result: Dict[str, Any]) -> Dict[str, Any]:
    proto = core.active_protocol()
    remote = core.get(proto, "reservation_store", "remote")
    if not isinstance(remote, str) or not remote:
        raise core.TrialError("the protocol has no reservation_store.remote")
    gs = core.store.GitStore(core.state_root(), remote)
    for path in outbox_files():
        rec = load_queued(path)
        if rec is None:
            dead_letter(path)
            result["rejected"] += 1
            continue
        out = gs.update_child(
            rec["pair_key"], rec["child"], rec["disposition"], rec.get("data") or None
        )
        outcome = out.get("outcome")
        if outcome in ("updated", "noop"):
            path.unlink(missing_ok=True)
            result["flushed"] += 1
        elif outcome == "rejected":
            dead_letter(path)
            result["rejected"] += 1
        else:
            result["remaining"] = outbox_depth()
            if outcome not in ("unreachable", "contended"):
                outcome = "error"
            extra = {"reason": out["reason"]} if out.get("reason") else {}
            return dict(result, outcome=outcome, **extra)
    result["remaining"] = outbox_depth()
    return dict(result, outcome="flushed")


def write_receipt(log: Path, result: Dict[str, Any]) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    tmp = log.with_name(f".{log.name}.{os.getpid()}")
    tmp.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8")
    os.replace(tmp, log)


def write_receipt_safely(log: Path, result: Dict[str, Any]) -> None:
    """write_receipt that never raises: when `result` cannot be written, an
    error receipt naming why is tried instead, and then nothing."""
    try:
        write_receipt(log, result)
    except Exception as exc:
        try:
            write_receipt(log, {"outcome": "error", "reason": f"receipt: {exc}"})
        except Exception:
            pass


def error_receipt(why: str, exc: BaseException) -> Dict[str, Any]:
    return {"outcome": "error", "reason": f"{why}: {type(exc).__name__}: {exc}"}


def cmd_flush(args: argparse.Namespace) -> int:
    log = core.state_root() / "last-flush.log"
    if not args.detach:
        result = flush_outbox()
        core.emit(result)
        return FLUSH_EXIT.get(result["outcome"], 2)

    def detach_failed(exc: BaseException) -> None:
        write_receipt_safely(log, error_receipt("detach failed", exc))

    role = core.detach(on_fail=detach_failed)
    if role == "parent":
        core.emit({"detached": True, "log": str(log)})
        return 0
    if role == "detached":
        try:
            try:
                result = flush_outbox()
            except BaseException as exc:
                result = error_receipt("flush failed", exc)
            write_receipt_safely(log, result)
        finally:
            os._exit(0)
    # "inline": no fork, so the flush runs here and is reported as a plain
    # flush, its receipt written as well.
    result = flush_outbox()
    write_receipt_safely(log, result)
    core.emit(result)
    return FLUSH_EXIT.get(result["outcome"], 2)


def spawn_detached_flush() -> None:
    """Start `flush --detach`; it returns at once and the flush runs on."""
    subprocess.run(
        [
            sys.executable,
            str(Path(core.__file__).resolve()),
            "flush",
            "--detach",
            *core.version_args(),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )


# --- store-check -----------------------------------------------------------------


def write_store_record(proto: Dict[str, Any], remote: str, reachable: bool) -> None:
    root = core.state_root()
    root.mkdir(parents=True, exist_ok=True)
    record = {
        "trial_version": proto["trial_version"],
        "remote": remote,
        "reachable": reachable,
        "checked_at": core.store.iso(core.store.utcnow()),
    }
    tmp = root / f".store.json.{os.getpid()}"
    tmp.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, root / "store.json")


def store_check_line(name: str = STORE_CHECK_NAME) -> str:
    """The active version's /doctor line, under `name`."""
    proto = core.active_protocol()
    remote = core.get(proto, "reservation_store", "remote")
    if not isinstance(remote, str) or not remote:
        queued, rejected = outbox_depth(), rejected_depth()
        if queued or rejected:
            # Updates queued for a store that is now switched off are never
            # sent; that is worth a look, not a quiet PASS.
            return (
                f"WARN  {name} — off (reservation_store.remote unset),"
                f" but the outbox holds {queued} queued, {rejected} rejected"
            )
        return f"PASS  {name} — off (reservation_store.remote unset)"
    problems = []
    reachable = False
    if core.is_ledger_remote(remote):
        problems.append(
            "reservation_store.remote is the co-review ledger remote; it must be distinct"
        )
    else:
        gs = core.store.GitStore(core.state_root(), remote)
        gs.ensure_clone()
        reachable = gs.ls_remote()
        if not reachable:
            problems.append(
                "remote unreachable (check network and access to reservation_store.remote)"
            )
        elif not gs.origin_ok():
            # gate checks this too, so a PASS here must mean the record holds.
            problems.append(
                "T/store-clone fetches or pushes elsewhere (remote.origin.pushurl"
                " differs, or a url.<base>.insteadOf or pushInsteadOf rewrite"
                " applies); fix that config, or remove T/store-clone and re-run"
                " store-check"
            )
    write_store_record(proto, remote, reachable)
    key = core.key_status(proto)
    if key != "match":
        # keygen refuses while a key exists, so only absent/no-commitment get it.
        hint = {
            "absent": "copy the key matching launch_slots.key_commitment to"
            " T/hmac.key (0600), or run keygen and update the commitment",
            "mismatch": "replace T/hmac.key with the key matching"
            " launch_slots.key_commitment",
            "no-commitment": "run keygen and set launch_slots.key_commitment",
        }.get(key, "run co-review-trial.py check-key")
        problems.append(f"launch-slot key: {key} ({hint})")
    queued, rejected = outbox_depth(), rejected_depth()
    outbox = f"outbox {queued} queued"
    if rejected:
        outbox += f", {rejected} rejected"
    if queued and reachable:
        problems.append(f"{outbox} (run co-review-trial.py flush)")
    elif problems or rejected:
        problems.append(outbox)
    if problems:
        return f"WARN  {name} — " + "; ".join(problems)
    return f"PASS  {name} — remote reachable, key matches, {outbox}"


def cmd_store_check(args: argparse.Namespace) -> int:
    # The one subcommand that prints /doctor lines, not JSON, and never exits
    # 2: every failure is a WARN naming its reason. One line per live version
    # (core.live_registry()), or for --trial-version alone; the default's line
    # is unnamed, so with one protocol registered the output is the one line it was.
    try:
        default = next(iter(core.registry()))
        if args.trial_version is None:
            versions = list(core.live_registry())
        else:
            core.activate(args.trial_version)
            versions = [args.trial_version]
    except (core.TrialError, OSError) as exc:
        print(f"WARN  {STORE_CHECK_NAME} — {exc}")
        return 1
    lines = []
    for version in versions:
        name = (
            STORE_CHECK_NAME
            if version == default
            else f"{STORE_CHECK_NAME} ({version})"
        )
        try:
            core.activate(version)
            line = store_check_line(name)
        except (core.TrialError, core.store.StoreError, OSError) as exc:
            line = f"WARN  {name} — {exc}"
        lines.append(line)
    core.activate(None)
    for line in lines:
        print(line)
    return 0 if all(line.startswith("PASS") for line in lines) else 1


# --- re-verification scheduling ----------------------------------------------

# maybe_reverify()'s two backoffs, by what the last run showed.
REVERIFY_RETRY_SECONDS = 24 * 3600
REVERIFY_NOT_RUN_SECONDS = 15 * 60


def record_passed(
    reviewer: str, proto: Dict[str, Any], installed: str, family: Optional[str]
) -> Optional[bool]:
    """Whether a passing, current record exists for this key: `installed`, and
    under a keyed protocol `family` and the isolation binding now, in both
    records (keyed_record_holds()). When it does and the gate is still closed,
    agy's exclusions or codex's hook blockers close it, which are not asked
    here. None when the binding cannot be computed; TrialError when the key is
    no safe path."""
    record = core.current_record(
        core.record_file(reviewer, proto, installed, family), proto
    )
    if not core.keyed_verification(proto, reviewer):
        return (
            core.get(record, "cli_version") == installed
            and core.get(record, "passed") is True
        )
    try:
        binding = core.isolation_binding_sha256(proto, reviewer)
    except core.TrialError:
        return None
    structural = core.keyed_structural_record(reviewer, proto, installed)
    return core.keyed_record_holds(
        structural, reviewer, installed, binding
    ) and core.keyed_record_holds(record, reviewer, installed, binding, family)


def last_run(
    reviewer: str, proto: Dict[str, Any], installed: str, family: Optional[str]
) -> Optional[Dict[str, Any]]:
    """The last run for this key, `installed` and under a keyed protocol
    `family`: the attempt's own when it was this key's, else `family`'s entry
    in `families`. None when there is none."""
    attempt = core.current_record(core.attempt_file(reviewer), proto)
    runs = [attempt]
    if core.keyed_verification(proto, reviewer):
        if core.get(attempt, "model_family") != family:
            runs = []
        if family is not None:
            runs.append(core.get(attempt, "families", family))
    return next((r for r in runs if core.get(r, "cli_version") == installed), None)


def key_problem(
    reviewer: str, proto: Dict[str, Any], installed: str, family: Optional[str]
) -> Optional[str]:
    """Why no verification can be recorded under this key, else None: it is no
    safe path, or a keyed protocol's isolation binding cannot be computed."""
    try:
        core.record_file(reviewer, proto, installed, family)
        if core.keyed_verification(proto, reviewer):
            core.isolation_binding_sha256(proto, reviewer)
    except core.TrialError as exc:
        return str(exc)
    return None


def reverify_due(
    reviewer: str,
    proto: Dict[str, Any],
    installed: str,
    family: Optional[str] = None,
) -> bool:
    """Whether the records allow a run for `installed` now (maybe_reverify()'s
    backoff). False when its passing record already names that version: the
    gate is then closed for another reason, which re-verifying would not
    fix. Reads files only.

    record_passed() says what that takes under a keyed protocol. agy's
    exclusions and codex's hook blockers are such other reasons. So is a
    binding that cannot be computed, which gives False. A backoff counts only
    when it is `family`'s (last_run()). Without a family, before the model is
    resolved, only a run in flight says no. TrialError when the key is no safe path."""
    # The lock first: a verifier writes its record and outcome before it lets
    # go, so once the lock is free both reads below see them.
    try:
        if core.verifying(reviewer):
            return False
    except OSError:
        return False
    keyed = core.keyed_verification(proto, reviewer)
    if keyed and family is None:
        return True

    passed = record_passed(reviewer, proto, installed, family)
    if passed is None or passed:
        return False
    run = last_run(reviewer, proto, installed, family)
    if run is None:
        return True
    outcome = core.get(run, "outcome")
    if outcome == "passed" and not keyed:
        return True  # its record is gone
    since = core.get(run, "started_at" if outcome is None else "finished_at")
    wait = REVERIFY_RETRY_SECONDS if outcome == "failed" else REVERIFY_NOT_RUN_SECONDS
    return not isinstance(since, (int, float)) or time.time() - since >= wait


def maybe_reverify(
    reviewer: str,
    proto: Dict[str, Any],
    installed: Optional[str],
    store_holds: Optional[Callable[[], bool]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Start co-review-trial-verify.py, detached, for the installed version
    (reverifiable_version()) when this host has no passing record for it: the
    step that lets a CLI update re-open the gate. The caller has checked
    every other gate record but the one `store_holds` checks, which runs last
    because it goes to the network. Returns the version a run was started
    for, else None, and `detect`'s reason when the reviewer's model is why
    not: a verification of a model the protocol cannot run could only end
    `not_run`. So could one whose key or isolation binding cannot be computed.

    Under a keyed protocol "for it" means for the installed version, the
    family co-review resolves now and the isolation binding now
    (reverify_due()), so the model is resolved before the records are read.
    Each family has its own backoff, whatever other families run in between
    (other_families()).

    Backoff, from the attempt record of a run for the installed version:
    - a run in flight, of any version: nothing starts;
    - it `failed`: nothing until REVERIFY_RETRY_SECONDS after it finished;
    - it ended `not_run` or `setup_error`: REVERIFY_NOT_RUN_SECONDS after it
      finished, so a CLI out of quota is not re-run on every review;
    - it `passed` but its record is not current: at once, or under a keyed
      protocol REVERIFY_NOT_RUN_SECONDS after it finished, so two plugin
      versions with different isolation bindings, each reading the other's
      record as stale, do not start a run on every review;
    - it has no outcome: REVERIFY_NOT_RUN_SECONDS after it started. It
      crashed, or it was started a moment ago and does not hold its lock yet."""
    if installed is None or not reverify_due(reviewer, proto, installed):
        return None, None
    try:
        model = core.driver.trial_model(reviewer, proto)
    except (core.driver.ModelUnavailable, core.driver.ResolveRefused) as exc:
        return None, core.driver.resolve_failure(exc)
    family = None
    if core.keyed_verification(proto, reviewer):
        family = model["model_family"]
    problem = key_problem(reviewer, proto, installed, family)
    if problem is not None:  # the verifier would refuse it too
        return None, problem
    # The first call knew no family, so a keyed protocol's records are unread.
    if family is not None and not reverify_due(reviewer, proto, installed, family):
        return None, None
    if store_holds is not None and not store_holds():
        return None, None
    if core.claim_and_spawn(
        reviewer,
        proto,
        installed,
        family,
        lambda: reverify_due(reviewer, proto, installed, family),
    ):
        return installed, None
    return None, None
