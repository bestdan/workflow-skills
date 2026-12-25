#!/usr/bin/env python3
"""Build co-review-record.py's three input files from saved run decisions.

The agent used to write <run_id>.run.json, .findings.json and .mapping.json by
hand, and the recorder rejected what the prose led it to write (#1904). This
script builds them instead. Each subcommand saves one explicit decision for
one run, and `build` turns the saved decisions into the three files.

Usage:
  co-review-record-inputs.py mint
  co-review-record-inputs.py init --run-id <id> --repo <owner/name> \
      --head-sha <sha> --coordinator-model <m> \
      (--pr <n> --metadata <gh-pr-view.json> | --local --base-sha <sha> --diff-lines <n>) \
      [--post | --github-actions] [--non-interactive] [--invoked-at <epoch>]
  co-review-record-inputs.py reviewer --run-id <id> --name <reviewer> \
      [--disposition ran|skipped|timed-out|failed] [--reason <r>] [--model <m>] \
      [--command <tail>] [--duration-s <s> | --stamps <file>] [--route <r>] \
      [--requested-model <m>] [--dispatch-model <id>] [--dispatch-options <json>] \
      [--ready-at <epoch>] \
      [--ready-disposition ran|failed|timed-out] [--replace]
  co-review-record-inputs.py label --run-id <id> --label "Reviewer A" \
      (--reviewer <name> | --human) [--context diff|repo|null]
  co-review-record-inputs.py findings --run-id <id> --findings <reconciler.json> [--replace]
  co-review-record-inputs.py timing --run-id <id> [--prereqs-ready-at <epoch>] \
      [--reconciled-at <epoch>] [--replace]
  co-review-record-inputs.py reconciler-plan --run-id <id> --model <m> \
      (--available | --unavailable) [--replace]
  co-review-record-inputs.py reconciler --run-id <id> (--model <m> | --unknown) [--replace]
  co-review-record-inputs.py build --run-id <id> --head-sha <sha>
  co-review-record-inputs.py handoff --run-id <id> --repo <owner/name> --pr <n> --head-sha <sha>
  co-review-record-inputs.py finish --run-id <id> --head-sha <sha> [--pr <n>]
      (--record-only | --next-round <decision> --verification-open <n>
       [--post-release <n>] [--fix-head <sha> --applied-behavioural <n>])

Every subcommand takes --dir (default ~/.claude/co-review-input/record).

What it derives, and from what. The run's identity is pinned once, by `init`:
`ts` comes from the run id, `pr`, `base_sha`, `head_sha` and `diff_lines` from
step 3's saved `gh pr view` JSON (`--metadata`), and `co_review_version` from
the plugin's own manifest. --head-sha must equal the metadata's headRefOid, and
`build` takes it again and refuses a head other than the pinned one, so the
files never describe a head the run did not review. Nothing is filled in by
guessing: a reviewer's model, reason and timing are what the caller passes, and
an unmeasured duration is null.

Two models, kept apart. `coordinator_model` is pinned by `init`: the model of
the session running the review. `reconciler_model` is the model that produced
the verdicts, saved by `reconciler` once the reconciler has returned, and
`build` refuses a run without that decision. The two differ when the
coordinator hands reconciliation to a child on another model. The plan saved
by `reconciler-plan` (the reconciler the coordinator intends to run, and
whether its path is available) never fills `reconciler_model`: a reconciler
that fell back to another model is recorded as the model that ran, and an
unreported one as `--unknown` (null), never as the planned or requested model.
The plan stays out of the run record.

Blinding. The reconciler sees only neutral labels. The label -> identity
mapping is saved apart from the reconciler's array, and `findings` refuses an
array whose sources are anything but "Reviewer <letters>" labels, since a
reviewer's name there means the grade was not blind. `label` refuses to point
one label at two identities. codex's `context` comes from what
coreview-codex-access.py saved for the run, when it saved anything. So does its
`route` once it ran, and a --route that disagrees is refused.

Saved state lives in <dir>/<run_id>.inputs/ and is written under a per-run
lock, by atomic replace. Re-running a subcommand with the same values is a
no-op, so a resumed run recovers the same inputs. A different value for a saved
decision is refused (exit 1) unless --replace is given, so a resume never
silently loses one; the pinned identity and labels cannot be replaced at all.
Nothing outside this run's own paths is read or written.

`build` checks completeness before it writes: every finding source must be in
the mapping, and every agent the mapping names must have a `ran` reviewer
entry. It then validates the result with co-review-record.py's own validator
and writes the three files beside the state. It never opens the ledger:
recording stays co-review-record.py's job. Use `finish` to rebuild and record
under one lock, optionally preparing final evidence and checking carry. It
never publishes a GitHub comment, review or status.

Exit 0 on success, 1 on invalid input, a conflict or a mismatched head (with
nothing written), 2 on a usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import fcntl
import importlib.util
import json
import math
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

SCRIPTS = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPTS.parent
DEFAULT_DIR = Path.home() / ".claude" / "co-review-input" / "record"

# Loaded by path: the filename has a hyphen. The recorder's validator is the
# one `build` checks against, so the files cannot pass here and fail there.
_SPEC = importlib.util.spec_from_file_location(
    "co_review_record", SCRIPTS / "co-review-record.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_record = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_record)

_CARRY_SPEC = importlib.util.spec_from_file_location(
    "co_review_carry", SCRIPTS / "co-review-carry.py"
)
assert _CARRY_SPEC is not None and _CARRY_SPEC.loader is not None
_carry = importlib.util.module_from_spec(_CARRY_SPEC)
_CARRY_SPEC.loader.exec_module(_carry)

_VERDICTS_SPEC = importlib.util.spec_from_file_location(
    "co_review_verdicts", SCRIPTS / "co_review_verdicts.py"
)
assert _VERDICTS_SPEC is not None and _VERDICTS_SPEC.loader is not None
_verdicts = importlib.util.module_from_spec(_VERDICTS_SPEC)
_VERDICTS_SPEC.loader.exec_module(_verdicts)

RUN_ID_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})Z-[0-9a-f]{4}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
LABEL_RE = re.compile(r"^Reviewer [A-Z]{1,2}$")
DISPOSITIONS = ("ran", "skipped", "timed-out", "failed")
TIMING_FIELDS = ("invoked_at", "prereqs_ready_at", "reconciled_at")


class InputError(Exception):
    pass


# --- state -----------------------------------------------------------------


def state_dir(base: Path, run_id: str) -> Path:
    return base / f"{run_id}.inputs"


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def write_json(path: Path, value: Any) -> None:
    """Replace path atomically, so an interrupted write leaves the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(value, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def locked(base: Path, run_id: str) -> Iterator[Path]:
    """Hold this run's lock: parallel reviewers may record at once."""
    sdir = state_dir(base, run_id)
    sdir.mkdir(parents=True, exist_ok=True)
    with (sdir / ".lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield sdir


def merge(
    target: dict, updates: dict, where: str, replace: bool, fillable: tuple = ()
) -> bool:
    """Set each update on target; refuse to change a saved value unless replace.

    A key in fillable may replace a saved null: that null records a measurement
    not yet taken, not a decision. Returns whether anything changed, so a
    repeated call writes nothing.
    """
    for key, value in updates.items():
        filling = key in fillable and target.get(key) is None
        if key in target and target[key] != value and not (replace or filling):
            raise InputError(
                f"{where}: {key} is already saved as {target[key]!r}, not "
                f"{value!r}; pass --replace to change a saved decision"
            )
    changed = any(target.get(k, object()) != v for k, v in updates.items())
    target.update(updates)
    return changed


def load_meta(sdir: Path, run_id: str) -> dict:
    meta = read_json(sdir / "meta.json")
    if meta is None:
        raise InputError(f"run {run_id} has no saved identity; run `init` first")
    return meta


# --- argument checks -------------------------------------------------------


def run_id_ts(run_id: str) -> str:
    m = RUN_ID_RE.match(run_id)
    if not m:
        raise InputError(
            f"run id {run_id!r} must look like 2026-07-14T15-02-11Z-a3f9 "
            "(use the `mint` subcommand)"
        )
    return f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}Z"


def full_sha(value: Any, what: str) -> str:
    if not isinstance(value, str) or not SHA_RE.match(value):
        raise InputError(f"{what} must be a full 40-character lowercase hex sha")
    return value


def epoch(value: str) -> float | int:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not epoch seconds: {value!r}") from exc
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError(f"not epoch seconds: {value!r}")
    return int(number) if number.is_integer() else number


def stamps_duration(path: str) -> float | int | None:
    """Last stamp minus first, or None when the file has fewer than two."""
    try:
        lines = [ln.strip() for ln in Path(path).read_text().splitlines()]
    except OSError as exc:
        raise InputError(f"--stamps: cannot read {path}: {exc}") from exc
    values = [ln for ln in lines if ln]
    if len(values) < 2:
        return None
    try:
        first, last = float(values[0]), float(values[-1].partition(" exit=")[0])
    except ValueError as exc:
        raise InputError(f"--stamps: {path} holds a non-numeric stamp") from exc
    if last < first:
        raise InputError(f"--stamps: {path} ends before it starts")
    duration = last - first
    return int(duration) if duration.is_integer() else duration


def plugin_version(root: Path) -> str:
    manifest = read_json(root / ".claude-plugin" / "plugin.json")
    version = manifest.get("version") if isinstance(manifest, dict) else None
    if not isinstance(version, str) or not version:
        raise InputError(f"no version in {root}/.claude-plugin/plugin.json")
    return version


# --- subcommands -----------------------------------------------------------


def model_name(value: Any, flag: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{flag} must be a non-empty model name")
    return value.strip()


def cmd_mint(args: argparse.Namespace) -> str:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    return f"{now}-{secrets.token_hex(2)}"


def pinned_identity(args: argparse.Namespace) -> dict:
    base_branch = None
    if args.github_actions and (args.local or args.post):
        raise InputError("--github-actions conflicts with --local and --post")
    actions = {}
    ts = run_id_ts(args.run_id)
    head = full_sha(args.head_sha, "--head-sha")
    if args.local:
        if args.pr is not None or args.metadata or args.post:
            raise InputError("--local takes no --pr, --metadata or --post")
        if args.base_sha is None or args.diff_lines is None:
            raise InputError("--local needs --base-sha and --diff-lines")
        base, pr, diff_lines = (
            full_sha(args.base_sha, "--base-sha"),
            None,
            args.diff_lines,
        )
    else:
        if args.pr is None or not args.metadata:
            raise InputError("a PR run needs --pr and --metadata (step 3's gh pr view)")
        if args.base_sha is not None or args.diff_lines is not None:
            raise InputError(
                "a PR run reads base_sha and diff_lines from --metadata, not flags"
            )
        meta = read_json(Path(args.metadata))
        if not isinstance(meta, dict):
            raise InputError(f"--metadata: {args.metadata} is not a JSON object")
        pinned = full_sha(meta.get("headRefOid"), "--metadata headRefOid")
        if pinned != head:
            raise InputError(
                f"mismatched head: the pinned review is at {pinned}, not {head}"
            )
        # `number` is optional: step 3's field list does not ask for it today.
        # The headRefOid match above is what binds the metadata to this run.
        if "number" in meta and meta["number"] != args.pr:
            raise InputError(f"--metadata is PR {meta['number']!r}, not --pr {args.pr}")
        base = full_sha(meta.get("baseRefOid"), "--metadata baseRefOid")
        if args.github_actions:
            branch = meta.get("headRefName")
            if not isinstance(branch, str) or not branch.strip():
                raise InputError("--github-actions requires headRefName")
            actions = {"github_actions": True, "head_branch": branch}
        base_branch = meta.get("baseRefName")
        if not isinstance(base_branch, str) or not base_branch.strip():
            raise InputError("--metadata needs baseRefName")
        sizes = [meta.get("additions"), meta.get("deletions")]
        if not all(
            isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in sizes
        ):
            raise InputError("--metadata needs non-negative additions and deletions")
        pr, diff_lines = args.pr, int(sizes[0]) + int(sizes[1])  # type: ignore[arg-type]
    return {
        "run_id": args.run_id,
        "ts": ts,
        "repo": args.repo,
        "pr": pr,
        "base_sha": base,
        "base_branch": base_branch,
        "head_sha": head,
        "mode": {
            **actions,
            "local": bool(args.local),
            "post": bool(args.post),
            "non_interactive": bool(args.non_interactive),
        },
        "diff_lines": diff_lines,
        "co_review_version": plugin_version(Path(args.plugin_root)),
        "coordinator_model": model_name(args.coordinator_model, "--coordinator-model"),
    }


def cmd_init(args: argparse.Namespace) -> str:
    if not re.match(r"^[^/\s]+/[^/\s]+$", args.repo):
        raise InputError("--repo must be <owner>/<name>")
    if args.diff_lines is not None and args.diff_lines < 0:
        raise InputError("--diff-lines must be non-negative")
    identity = pinned_identity(args)
    with locked(args.dir, args.run_id) as sdir:
        saved = read_json(sdir / "meta.json")
        if saved is None:
            saved = {**identity, "reviewers": [], "timing": {}}
            if args.invoked_at is not None:
                saved["timing"]["invoked_at"] = args.invoked_at
            write_json(sdir / "meta.json", saved)
            return f"INPUTS: initialised {args.run_id}"
        if saved.get("head_sha") != identity["head_sha"]:
            raise InputError(
                f"mismatched head: run {args.run_id} is pinned to "
                f"{saved.get('head_sha')}, not {identity['head_sha']}"
            )
        # The plugin may update between sessions; the run keeps the version
        # it started under.
        for key, value in identity.items():
            if key != "co_review_version" and saved.get(key) != value:
                raise InputError(
                    f"run {args.run_id} is pinned with {key}={saved.get(key)!r}, "
                    f"not {value!r}; a different review needs a new run id"
                )
        changed = False
        if args.invoked_at is not None:
            changed = merge(
                saved["timing"],
                {"invoked_at": args.invoked_at},
                "timing",
                replace=False,
            )
        if changed:
            write_json(sdir / "meta.json", saved)
        return f"INPUTS: resumed {args.run_id}"


def reviewer_updates(args: argparse.Namespace) -> dict:
    updates: dict = {}
    if args.disposition is not None:
        updates["disposition"] = args.disposition
    for flag in (
        "reason",
        "model",
        "command",
        "route",
        "requested_model",
        "dispatch_model",
        "failure_class",
        "ready_at",
        "ready_disposition",
    ):
        value = getattr(args, flag)
        if value is not None:
            updates[flag] = value
    if args.dispatch_options is not None:
        updates["dispatch_options"] = json.loads(args.dispatch_options)
    if args.stamps is not None:
        updates["duration_s"] = stamps_duration(args.stamps)
    elif args.duration_s is not None:
        updates["duration_s"] = args.duration_s
    return updates


def check_reviewer(entry: dict, name: str) -> None:
    if "dispatch_model" in entry or "dispatch_options" in entry:
        model = entry.get("dispatch_model")
        if not isinstance(model, str) or not model.strip():
            raise InputError(
                f"reviewer {name}: dispatch_model must be a non-empty string"
            )
        options = entry.get("dispatch_options", {})
        if not isinstance(options, dict) or any(
            not key.strip() or not isinstance(value, (str, bool))
            for key, value in options.items()
        ):
            raise InputError(
                f"reviewer {name}: dispatch_options must map names to strings or booleans"
            )
    disposition = entry.get("disposition")
    if disposition not in DISPOSITIONS:
        raise InputError(f"reviewer {name}: needs a terminal --disposition")
    if entry.get("failure_class") is not None and (
        disposition != "failed" or entry["failure_class"] != "auth"
    ):
        raise InputError(f"reviewer {name}: invalid failure class")
    if disposition in ("skipped", "failed") and not entry.get("reason"):
        raise InputError(f"reviewer {name}: a {disposition} reviewer needs --reason")
    if disposition == "skipped":
        if entry.get("duration_s") is not None:
            raise InputError(
                f"reviewer {name}: a skipped reviewer was never dispatched, "
                "so it has no duration"
            )
        if entry.get("ready_at") is not None or entry.get("ready_disposition"):
            raise InputError(f"reviewer {name}: a skipped reviewer has no readiness")


def reviewer_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError("reviewer name must be non-empty")
    return _record.canonical_reviewer(value.strip())


def cmd_reviewer(args: argparse.Namespace) -> str:
    name = reviewer_name(args.name)
    updates = reviewer_updates(args)
    with locked(args.dir, args.run_id) as sdir:
        meta = load_meta(sdir, args.run_id)
        if "reviewer_plan" in meta and name not in meta["reviewer_plan"]:
            raise InputError(f"reviewer {name}: outside the saved plan")
        entry = next((r for r in meta["reviewers"] if r["name"] == name), None)
        given = codex_dispatch(sdir).get("route") if name == "codex" else None
        if given is not None:
            if updates.get("route", given) != given:
                raise InputError(
                    f"--route {args.route} contradicts codex's dispatch, "
                    f"which was {given!r}"
                )
            # Only a review that ran: with a route the ledger refuses a model
            # on any other row, and an agent may well have named one.
            if args.disposition == "ran":
                updates["route"] = given
        fresh = entry is None
        candidate = copy.deepcopy(entry) if entry else {"name": name}
        if (
            args.replace
            and args.dispatch_model is not None
            and args.dispatch_model != candidate.get("dispatch_model")
        ):
            candidate.pop("dispatch_options", None)
        # A killed reviewer's stamp file can gain its closing stamp after a
        # first record saved duration_s as null (recording.md), so the
        # measurement may fill that null.
        changed = merge(
            candidate,
            updates,
            f"reviewer {name}",
            args.replace,
            fillable=("duration_s",),
        )
        if candidate.get("disposition") == "skipped":
            candidate.setdefault("duration_s", None)
        if args.replace and args.disposition is not None:
            if args.failure_class is None:
                changed = candidate.pop("failure_class", None) is not None or changed
            if args.disposition == "ran" and args.reason is None:
                changed = candidate.pop("reason", None) is not None or changed
            # With a route the ledger refuses a model on a row that did not run.
            if (
                args.disposition != "ran"
                and args.model is None
                and "route" in candidate
            ):
                changed = candidate.pop("model", None) is not None or changed
        check_reviewer(candidate, name)
        if fresh:
            meta["reviewers"].append(candidate)
        elif changed:
            meta["reviewers"] = [
                candidate if r["name"] == name else r for r in meta["reviewers"]
            ]
        if fresh or changed:
            write_json(sdir / "meta.json", meta)
        verb = "saved" if fresh or changed else "unchanged"
        return f"INPUTS: reviewer {name} {verb}"


def cmd_plan(args: argparse.Namespace) -> str:
    names = sorted({reviewer_name(name) for name in args.reviewer})
    if "claude" not in names:
        raise InputError("reviewer plan must include the main review (claude)")
    with locked(args.dir, args.run_id) as sdir:
        meta = load_meta(sdir, args.run_id)
        extra = {row["name"] for row in meta["reviewers"]}.difference(names)
        if extra:
            raise InputError(
                f"already saved outside the plan: {', '.join(sorted(extra))}"
            )
        if merge(meta, {"reviewer_plan": names}, "reviewer plan", replace=False):
            write_json(sdir / "meta.json", meta)
    return f"INPUTS: planned {', '.join(names)}"


def completion(meta: dict) -> dict:
    """Join the pinned roster to terminal dispositions. Findings are separate."""
    plan = meta.get("reviewer_plan")
    if (
        not isinstance(plan, list)
        or "claude" not in plan
        or any(reviewer_name(name) != name for name in plan)
        or len(set(plan)) != len(plan)
    ):
        raise InputError("missing or invalid reviewer plan")
    rows = meta.get("reviewers")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or reviewer_name(row.get("name")) != row["name"]
        for row in rows
    ):
        raise InputError("invalid saved reviewer results")
    reviewers = {row["name"]: row for row in rows}
    if len(reviewers) != len(rows) or reviewers.keys() - set(plan):
        raise InputError("saved reviewer results do not match the plan")
    pending = sorted(set(plan) - reviewers.keys())
    if pending:
        raise InputError(f"reviewer results still outstanding: {', '.join(pending)}")
    ran = []
    skipped = []
    failures = []
    reasons = {}
    for name in plan:
        row = reviewers[name]
        check_reviewer(row, name)
        disposition = row["disposition"]
        if disposition == "timed-out" and not row.get("reason"):
            raise InputError(f"reviewer {name}: a timed-out reviewer needs --reason")
        if row.get("reason"):
            reasons[name] = row["reason"]
        if disposition == "ran":
            ran.append(name)
        elif name != "claude" and (
            disposition == "skipped" or row.get("failure_class") == "auth"
        ):
            skipped.append(name)
        else:
            failures.append(f"{name} {disposition}")
    coverage = "1 reviewer ran" if len(ran) == 1 else f"{len(ran)} reviewers ran"
    problems = failures + ([f"{coverage} (need 2)"] if len(ran) < 2 else [])
    return {
        "state": "failure" if problems else "success",
        "description": "; ".join(problems) if problems else coverage,
        "ran": ran,
        "skipped": skipped,
        "failures": failures,
        "reasons": reasons,
    }


def cmd_completion(args: argparse.Namespace) -> str:
    with locked(args.dir, args.run_id) as sdir:
        return json.dumps(completion(load_meta(sdir, args.run_id)))


def validate_completed_review(
    sdir: Path, run_id: str, head: str, ran: list[str]
) -> dict:
    run, findings, mapping = validated_inputs(sdir, run_id, head)
    require_reconciliation(findings, mapping, ran)
    return run


def require_reconciliation(findings: list, mapping: dict, ran: list[str]) -> None:
    _verdicts.validate_verdicts(findings, mapping)
    labeled = {
        reviewer_name(identity["name"])
        for identity in mapping.values()
        if identity["kind"] == "agent"
    }
    missing = sorted(set(ran) - labeled)
    if missing:
        raise InputError(f"missing blind labels for: {', '.join(missing)}")


def cmd_handoff(args: argparse.Namespace) -> str:
    head = full_sha(args.head_sha, "--head-sha")
    with locked(args.dir, args.run_id) as sdir:
        meta = load_meta(sdir, args.run_id)
        if meta["repo"].lower() != args.repo.lower() or meta["pr"] != args.pr:
            raise InputError("hand-off target does not match the saved repo and PR")
        if meta["mode"]["local"] or meta["mode"]["post"]:
            raise InputError("hand-off needs a default PR review")
        result = completion(meta)
        if result["state"] != "success":
            raise InputError(result["description"])
        run = validate_completed_review(sdir, args.run_id, head, result["ran"])
        if run["mode"].get("github_actions"):
            require_run_pr_target(run, head)
        else:
            _carry.stamp_mod.require_pr_base_branch(
                run["repo"], run["pr"], pinned_base_branch(run)
            )
        return json.dumps(result)


@contextlib.contextmanager
def status_from_run(base: Path, run_id: str, repo: str, head: str) -> Iterator[dict]:
    """Keep the decisions stable until the separately approved write finishes."""
    run_id_ts(run_id)
    with locked(base, run_id) as sdir:
        meta = load_meta(sdir, run_id)
        if meta["repo"].lower() != repo.lower() or meta["head_sha"] != head:
            raise InputError("status target does not match the saved repo and head")
        if meta["mode"]["local"] or meta["mode"]["post"]:
            raise InputError("only a default PR review can publish status")
        result = completion(meta)
        if result["state"] == "success":
            run = validate_completed_review(sdir, run_id, head, result["ran"])
        else:
            run = meta
        if result["state"] == "success" or run["mode"].get("github_actions"):
            try:
                require_run_pr_target(run, head)
            except _carry.stamp_mod.StampError as exc:
                raise InputError(str(exc)) from exc
        yield result


def cmd_label(args: argparse.Namespace) -> str:
    if not LABEL_RE.match(args.label):
        raise InputError(
            f"label {args.label!r} must be a neutral 'Reviewer <A-Z>' label"
        )
    if args.human:
        identity: dict = {"kind": "human"}
    else:
        identity = {"name": _record.canonical_reviewer(args.reviewer), "kind": "agent"}
    if args.context is not None:
        identity["context"] = None if args.context == "null" else args.context
    with locked(args.dir, args.run_id) as sdir:
        load_meta(sdir, args.run_id)
        given = dispatched_context(sdir) if identity.get("name") == "codex" else None
        if given is not None:
            if identity.setdefault("context", given) != given:
                raise InputError(
                    f"--context {args.context} contradicts codex's dispatch, "
                    f"which gave it {given!r}; omit --context for codex"
                )
        mapping = read_json(sdir / "mapping.json", {})
        saved = mapping.get(args.label)
        if saved is not None and saved != identity:
            raise InputError(
                f"ambiguous mapping: {args.label} already stands for "
                f"{describe(saved)}, not {describe(identity)}"
            )
        if saved is None:
            mapping[args.label] = identity
            write_json(sdir / "mapping.json", mapping)
            return f"INPUTS: {args.label} saved"
        return f"INPUTS: {args.label} unchanged"


def dispatched_context(sdir: Path) -> str | None:
    """What codex was given to read, as coreview-codex-access.py saved it for
    the run; None when nothing was saved."""
    saved = codex_dispatch(sdir)
    if not saved:
        return None
    context = saved.get("context")
    if context not in ("diff", "repo"):
        raise InputError(f"{sdir / 'codex-access.json'} names no context")
    return context


def codex_dispatch(sdir: Path) -> dict:
    saved = read_json(sdir / "codex-access.json", {})
    if not isinstance(saved, dict):
        raise InputError(f"{sdir / 'codex-access.json'} is not a JSON object")
    return saved


def describe(identity: dict) -> str:
    who = identity.get("name") if identity.get("kind") == "agent" else "a human"
    if "context" in identity:
        return f"{who} (context {identity['context']!r})"
    return str(who)


def check_blind(findings: Any) -> None:
    if not isinstance(findings, list):
        raise InputError("findings: expected the reconciler's JSON array")
    for i, finding in enumerate(findings):
        if not isinstance(finding, dict):
            raise InputError(f"findings[{i}]: expected an object")
        sources = finding.get("sources")
        if not isinstance(sources, list) or not sources:
            raise InputError(f"findings[{i}]: sources must be a non-empty list")
        for source in sources:
            if not isinstance(source, str) or not LABEL_RE.match(source):
                raise InputError(
                    f"findings[{i}]: source {source!r} is not a neutral label; "
                    "the reconciler must grade labels only"
                )


def cmd_findings(args: argparse.Namespace) -> str:
    findings = read_json(Path(args.findings))
    if findings is None:
        raise InputError(f"--findings: {args.findings} does not exist")
    check_blind(findings)
    with locked(args.dir, args.run_id) as sdir:
        load_meta(sdir, args.run_id)
        saved = read_json(sdir / "findings.json")
        if saved is not None and saved != findings and not args.replace:
            raise InputError(
                "findings: a different reconciler array is already saved for "
                f"{args.run_id}; pass --replace to change it"
            )
        if saved != findings:
            _verdicts.validate_verdicts(findings, read_json(sdir / "mapping.json", {}))
            write_json(sdir / "findings.json", findings)
            return f"INPUTS: {len(findings)} findings saved"
        return f"INPUTS: {len(findings)} findings unchanged"


def cmd_timing(args: argparse.Namespace) -> str:
    updates = {
        k: getattr(args, k) for k in TIMING_FIELDS if getattr(args, k) is not None
    }
    if not updates:
        raise InputError(
            "timing: pass at least one of "
            + ", ".join(f"--{k.replace('_', '-')}" for k in TIMING_FIELDS)
        )
    with locked(args.dir, args.run_id) as sdir:
        meta = load_meta(sdir, args.run_id)
        if merge(meta["timing"], updates, "timing", args.replace):
            write_json(sdir / "meta.json", meta)
            return "INPUTS: timing saved"
        return "INPUTS: timing unchanged"


def cmd_reconciler_plan(args: argparse.Namespace) -> str:
    plan = {
        "model": model_name(args.model, "--model"),
        "available": bool(args.available),
    }
    with locked(args.dir, args.run_id) as sdir:
        meta = load_meta(sdir, args.run_id)
        saved = meta.get("reconciler_plan")
        if saved is not None and saved != plan and not args.replace:
            raise InputError(
                f"reconciler plan is already saved as {saved!r}, not {plan!r}; "
                "pass --replace to change a saved decision"
            )
        verb = "unchanged" if saved == plan else "saved"
        if saved != plan:
            meta["reconciler_plan"] = plan
            write_json(sdir / "meta.json", meta)
    available = "yes" if plan["available"] else "no"
    return (
        f"INPUTS: reconciler plan {verb}; candidates takes "
        f"--reconciler-model {plan['model']} --reconciler-available {available}"
    )


def cmd_reconciler(args: argparse.Namespace) -> str:
    model = None if args.unknown else model_name(args.model, "--model")
    with locked(args.dir, args.run_id) as sdir:
        meta = load_meta(sdir, args.run_id)
        changed = merge(meta, {"reconciler_model": model}, "reconciler", args.replace)
        if changed:
            write_json(sdir / "meta.json", meta)
        plan = (meta.get("reconciler_plan") or {}).get("model")
    shown = model if model is not None else "unknown (null)"
    note = (
        f"; planned {plan}, recorded as the model that ran"
        if plan is not None and plan != model
        else ""
    )
    return f"INPUTS: reconciler {shown} {'saved' if changed else 'unchanged'}{note}"


def assemble(meta: dict, mapping: dict, findings: list) -> dict:
    """The recorder's run object, after checking the decisions are complete."""
    problems: list[str] = []
    if not mapping:
        problems.append(
            "no labels saved; run `label` for every reviewer the reconciler saw"
        )
    missing = sorted({s for f in findings for s in f["sources"] if s not in mapping})
    for label in missing:
        problems.append(f"findings name {label}, which has no saved label")
    ran = {
        reviewer_name(row["name"])
        for row in meta["reviewers"]
        if row.get("disposition") == "ran"
    }
    for label, ident in sorted(mapping.items()):
        if ident["kind"] == "agent" and reviewer_name(ident["name"]) not in ran:
            problems.append(
                f"{label} stands for {ident['name']}, which has no `ran` reviewer entry"
            )
    if "reconciler_model" not in meta:
        problems.append(
            "no reconciler model saved; run `reconciler` with the model that "
            "produced the verdicts, or --unknown"
        )
    if problems:
        raise InputError("incomplete: " + "; ".join(problems))
    run = {
        k: v
        for k, v in meta.items()
        if k not in ("reviewers", "timing", "reviewer_plan", "reconciler_plan")
    }
    run["reviewers"] = [{"duration_s": None, **r} for r in meta["reviewers"]]
    run.update(meta["timing"])
    return run


def validated_inputs(sdir: Path, run_id: str, head: str) -> tuple[dict, list, dict]:
    meta = load_meta(sdir, run_id)
    if meta["head_sha"] != head:
        raise InputError(
            f"mismatched head: run {run_id} reviewed {meta['head_sha']}, not {head}"
        )
    if "reviewer_plan" in meta:
        completion(meta)
    findings = read_json(sdir / "findings.json")
    if findings is None:
        raise InputError("incomplete: no reconciler array saved; run `findings`")
    mapping = read_json(sdir / "mapping.json", {})
    run = assemble(meta, mapping, findings)
    # The recorder's validator mutates what it checks (it fills `host`), so
    # it gets copies: the files carry only what was decided here.
    try:
        checked_run = _record.validate_run(copy.deepcopy(run))
        checked_map = _record.validate_mapping(copy.deepcopy(mapping))
        _, rejections = _record.join_findings(
            copy.deepcopy(findings),
            checked_map,
            checked_run["run_id"],
            checked_run["host"],
        )
    except _record.InputError as exc:
        raise InputError(f"co-review-record would refuse it: {exc}") from exc
    if rejections:
        raise InputError("co-review-record would reject: " + "; ".join(rejections))
    return run, findings, mapping


def write_inputs(
    args: argparse.Namespace, run: dict, findings: list, mapping: dict
) -> dict[str, Path]:
    outputs = {
        "run": args.dir / f"{args.run_id}.run.json",
        "findings": args.dir / f"{args.run_id}.findings.json",
        "mapping": args.dir / f"{args.run_id}.mapping.json",
    }
    write_json(outputs["run"], run)
    write_json(outputs["findings"], findings)
    write_json(outputs["mapping"], mapping)
    return outputs


def cmd_build(args: argparse.Namespace) -> str:
    head = full_sha(args.head_sha, "--head-sha")
    with locked(args.dir, args.run_id) as sdir:
        run, findings, mapping = validated_inputs(sdir, args.run_id, head)
        outputs = write_inputs(args, run, findings, mapping)
    flags = " ".join(f'--{k} "{v}"' for k, v in outputs.items())
    return (
        f"INPUTS: built {args.run_id} ({len(findings)} findings, "
        f"{len(run['reviewers'])} reviewers)\n"
        f'RECORD: python3 "{SCRIPTS / "co-review-record.py"}" {flags}'
    )


def finish_evidence(
    args: argparse.Namespace, findings: list, run: dict
) -> tuple[dict, str]:
    diff = args.dir / f"{args.run_id}.reviewer-diff.json"
    evidence_args = argparse.Namespace(
        head=args.head_sha,
        consult_calls=args.dir / f"{args.run_id}.consult-calls.json",
        reviewer_diff=diff if diff.exists() else None,
        next_round=args.next_round,
        verification_open=args.verification_open,
        post_release=args.post_release,
    )
    final_path = args.dir / f"{args.run_id}.final-findings.json"
    final = _carry.evidence_mod.validate_findings(
        _carry.evidence_mod.read_build_input(final_path), final=True
    )
    if run["mode"].get("github_actions") and any(
        f["disposition"] in ("fixed", "posted") for f in final
    ):
        raise InputError("GitHub Actions reviews cannot fix or post findings")
    if [f["verdict"] for f in final] != [f["verdict"] for f in findings]:
        raise InputError(
            "final findings must cover every saved grade in reconciler order"
        )
    evidence = _carry.evidence_mod.evidence_record(evidence_args, final)
    if args.fix_head is None:
        return evidence, "CARRY: skipped (no fix commit)"
    carry_args = argparse.Namespace(
        repo=run["repo"],
        reviewed=args.head_sha,
        head=args.fix_head,
        findings=final_path,
        applied_behavioural=args.applied_behavioural,
    )
    _carry.derive_counts(carry_args, evidence, final)
    diff = _carry.compare(run["repo"], args.head_sha, args.fix_head)
    ahead = diff.get("ahead_by")
    if diff.get("behind_by") != 0 or type(ahead) is not int or ahead < 1:
        raise InputError(
            "stale reviewed head: --fix-head does not descend from --head-sha"
        )
    try:
        note = _carry.check(carry_args, evidence, diff=diff)
    except _carry.Refused as exc:
        return evidence, f"CARRY: refused reason={exc}"
    except _carry.stamp_mod.StampError as exc:
        return evidence, f"CARRY: error reason={exc}"
    result = f"CARRY: {_carry.eligibility(carry_args.verdict)}"
    return evidence, f"{result}; {note}" if note else result


def pinned_base_branch(run: dict) -> str:
    branch = run.get("base_branch")
    if not isinstance(branch, str) or not branch.strip():
        raise InputError("run has no pinned PR base branch; start a new round")
    return branch


def require_run_pr_target(run: dict, head: str) -> None:
    if run["mode"].get("github_actions"):
        _carry.stamp_mod.require_actions_target(
            run["repo"],
            run["pr"],
            head,
            pinned_base_branch(run),
            run["mode"]["head_branch"],
            run["base_sha"],
        )
        return
    _carry.stamp_mod.require_pr_head(
        run["repo"], run["pr"], head, expected_base_branch=pinned_base_branch(run)
    )


def cmd_finish(args: argparse.Namespace) -> str | None:
    head = full_sha(args.head_sha, "--head-sha")
    if args.fix_head is not None:
        full_sha(args.fix_head, "--fix-head")
        if args.fix_head == head:
            raise InputError("--fix-head must differ from --head-sha")
    if args.record_only:
        if (
            args.next_round is not None
            or args.verification_open is not None
            or args.post_release
            or args.fix_head
            or args.applied_behavioural is not None
        ):
            raise InputError("--record-only takes no final decisions")
    elif args.next_round is None or args.verification_open is None:
        raise InputError("final evidence needs --next-round and --verification-open")
    if (args.fix_head is None) != (args.applied_behavioural is None):
        raise InputError(
            "--fix-head and --applied-behavioural must be supplied together"
        )
    if args.applied_behavioural is not None and args.applied_behavioural < 0:
        raise InputError("--applied-behavioural must not be negative")

    with locked(args.dir, args.run_id) as sdir:
        run, findings, mapping = validated_inputs(sdir, args.run_id, head)
        if run["pr"] != args.pr:
            raise InputError(f"mismatched PR: run records {run['pr']}, got {args.pr}")
        if run["mode"].get("github_actions"):
            if args.fix_head:
                raise InputError("GitHub Actions reviews cannot carry fixes")
            if not args.record_only:
                result = completion(load_meta(sdir, args.run_id))
                if result["state"] != "success":
                    raise InputError(result["description"])
                require_reconciliation(findings, mapping, result["ran"])
        evidence = None
        if not args.record_only:
            if run["mode"]["local"] or run["mode"]["post"]:
                raise InputError("only a default PR review builds final evidence")
            evidence, carry = finish_evidence(args, findings, run)

        if args.pr is not None:
            require_run_pr_target(run, args.fix_head or head)
        outputs = write_inputs(args, run, findings, mapping)
        evidence_path = args.dir / f"{args.run_id}.evidence.json"
        if evidence is not None:
            write_json(evidence_path, evidence)

        # The ledger call is reachable only through this invocation's complete
        # build, under the same lock. Old outputs are never a resume signal.
        flags = [
            arg for name, path in outputs.items() for arg in (f"--{name}", str(path))
        ]
        if _record.main([*flags, "--ledger", str(args.ledger)]):
            print("LEDGER: failed after input preflight", file=sys.stderr)
            return None
    if evidence is None:
        return f"INPUTS: built {args.run_id}"
    return f"EVIDENCE: {evidence_path}\n{carry}"


# --- CLI -------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="SHAs must be full 40-character lowercase hex. Dispositions: "
        + ", ".join(DISPOSITIONS)
        + ".",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name: str, help_: str, run_id: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_)
        p.add_argument("--dir", type=Path, default=DEFAULT_DIR)
        if run_id:
            p.add_argument("--run-id", required=True)
        return p

    add("mint", "print a new run id", run_id=False)

    p = add("init", "pin the run's identity from step 3's metadata")
    p.add_argument("--repo", required=True)
    p.add_argument("--head-sha", required=True)
    p.add_argument(
        "--coordinator-model", required=True, help="the model running this review"
    )
    p.add_argument("--pr", type=int)
    p.add_argument("--metadata", help="step 3's saved `gh pr view` JSON")
    p.add_argument("--local", action="store_true")
    p.add_argument("--base-sha")
    p.add_argument("--diff-lines", type=int)
    p.add_argument("--post", action="store_true")
    p.add_argument("--github-actions", action="store_true")
    p.add_argument("--non-interactive", action="store_true")
    p.add_argument("--invoked-at", type=epoch)
    p.add_argument("--plugin-root", default=str(PLUGIN_ROOT), help=argparse.SUPPRESS)

    p = add("plan", "pin every reviewer expected to have a terminal disposition")
    p.add_argument("--reviewer", action="append", required=True)
    add("completion", "join saved reviewer results without publishing")

    p = add("handoff", "validate successful coverage and reconciliation for delivery")
    p.add_argument("--repo", required=True)
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--head-sha", required=True)

    p = add("reviewer", "save one reviewer's disposition and measurements")
    p.add_argument("--name", required=True)
    p.add_argument("--disposition", choices=DISPOSITIONS)
    p.add_argument("--reason")
    p.add_argument("--failure-class", choices=("auth",))
    p.add_argument("--model")
    p.add_argument("--command")
    timing = p.add_mutually_exclusive_group()
    timing.add_argument("--duration-s", type=epoch)
    timing.add_argument("--stamps", help="the reviewer's <INPUT>.<run_id>.time file")
    p.add_argument("--route")
    p.add_argument("--requested-model")
    p.add_argument("--dispatch-model", help="model ID sent to the launcher")
    p.add_argument("--dispatch-options", help="launcher options as a JSON object")
    p.add_argument("--ready-at", type=epoch)
    p.add_argument("--ready-disposition", choices=("ran", "failed", "timed-out"))
    p.add_argument("--replace", action="store_true")

    p = add("label", "save which identity a neutral label stands for")
    p.add_argument("--label", required=True)
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--reviewer")
    who.add_argument("--human", action="store_true")
    p.add_argument("--context", choices=("diff", "repo", "null"))

    p = add("findings", "save the reconciler's array as it returned it")
    p.add_argument("--findings", required=True)
    p.add_argument("--replace", action="store_true")

    p = add("timing", "save run-level readiness and timing stamps")
    for field in TIMING_FIELDS:
        p.add_argument(f"--{field.replace('_', '-')}", type=epoch)
    p.add_argument("--replace", action="store_true")

    p = add("reconciler-plan", "fix the planned reconciler and its availability")
    p.add_argument("--model", required=True, help="the model planned to reconcile")
    path = p.add_mutually_exclusive_group(required=True)
    path.add_argument("--available", action="store_true")
    path.add_argument("--unavailable", action="store_true")
    p.add_argument("--replace", action="store_true")

    p = add("reconciler", "save the model that produced the verdicts")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--model", help="from the reconciler's execution metadata")
    which.add_argument("--unknown", action="store_true")
    p.add_argument("--replace", action="store_true")

    p = add("build", "check the saved decisions and write the recorder's inputs")
    p.add_argument("--head-sha", required=True)
    p = add("finish", "rebuild, record, and prepare evidence without publishing")
    p.add_argument("--head-sha", required=True)
    p.add_argument("--pr", type=int)
    p.add_argument("--record-only", action="store_true")
    p.add_argument("--next-round", choices=_carry.stamp_mod.NEXT_ROUNDS)
    p.add_argument("--verification-open", type=int)
    p.add_argument("--post-release", type=int, default=0)
    p.add_argument("--fix-head")
    p.add_argument("--applied-behavioural", type=int)
    p.add_argument("--ledger", type=Path, default=_record.DEFAULT_LEDGER)
    return ap


COMMANDS = {
    "mint": cmd_mint,
    "init": cmd_init,
    "reviewer": cmd_reviewer,
    "plan": cmd_plan,
    "completion": cmd_completion,
    "handoff": cmd_handoff,
    "label": cmd_label,
    "findings": cmd_findings,
    "timing": cmd_timing,
    "reconciler-plan": cmd_reconciler_plan,
    "reconciler": cmd_reconciler,
    "build": cmd_build,
    "finish": cmd_finish,
}


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.cmd != "mint":
            run_id_ts(args.run_id)
        result = COMMANDS[args.cmd](args)
        if result is None:
            return 3
        print(result)
    except (InputError, ValueError, OSError, _carry.stamp_mod.StampError) as exc:
        print(f"co-review-record-inputs: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
