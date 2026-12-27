#!/usr/bin/env python3
"""Drive a co-review round in phases, so the agent types one command per phase.

The design is dev_docs/designs/2026-12-25-co-review-round-driver.md. This script
calls the co-review scripts that already exist and copies none of their rules:
the PR guard decides whether a PR may be reviewed, the pre-flights decide about
the checkout, and the recorder owns the run's identity.

Usage:
  co-review-round.py prepare --coordinator-model <m> [--no-handoff]
      [--after-route] [--reviewers <a,b>|none] [--invoked-at <epoch>]
      -- <the /co-review arguments>
  co-review-round.py launch --run <id> --route <cli or the host's route>
      [--catalog <file> | --no-catalog] [<answers, below>]
  co-review-round.py abort --run <id> --reason <text>
  co-review-round.py next --run <id>
  co-review-round.py save-reply --run <id> --child <child id>
      (--reviewer <name> | --reconciler) [--attempt <n>]

Run every phase from the session's own checkout. `prepare`, `launch` and `abort` need the
network, so run them outside the sandbox; `next` only reads. `save-reply` needs
to be outside it only for a T3 child.

The last output line is one JSON object:

  result  ok     the phase finished
          ask    put the question in `next` to the owner, then run what it says
          again  take the step in `next`, then run the command it gives. No
                 owner decision is needed, so unattended runs get it too
          stop   end the round and report `reason`
  next    a literal command, or one thing for the agent to do
  reason  why, on anything but a plain ok

prepare
  Resolves the arguments and the reviewer config, finds the PR, saves its
  details, runs the PR guard and the pre-flights, saves the diff, starts the run
  record and posts the pending status. Questions come before the run record and
  the status, so an unanswered one leaves nothing to abort. Each finished
  `prepare` is a new round with a new run ID.
  Only default PR rounds run here. Another mode, and a PR this session may only
  read, come back `ok` with `handed_to`, the section of
  references/written-steps.md to continue from.
  --reviewers    the owner's answer to the missing-config question. It is saved
                 to .co-review.yml, and ignored once a config exists.
  --no-handoff   this session cannot move to another worktree.
  --after-route  the rerun after entering the worktree `prepare` named.
  --invoked-at   when the first `prepare` of this invocation began. The rerun
                 commands carry it.

launch
  Picks the reviewers that can run, builds their input, saves the reviewer plan
  with the awaited bot in it, scores the change's complexity and runs the PR
  guard. Hands back one launch for each reviewer, and starts none: the agent runs
  each line, so the harness's approval rules see it. Run it after the bot wait.
  Answers are remembered, so a rerun carries only the new one. A rerun gives no
  line for a reviewer that has started. A `stop` also aborts the round.
  --route     who launches the reviewers. See references/routes.md.
  --catalog   the host's listing, saved to a file. --no-catalog says it has none.
  --book      the line that `book`'s gate printed.
  --approve   <custom reviewer>, to run its command, or <reviewer>=<model>, to let
              that model replace its pin. --decline <reviewer> goes on without it.
  --searched  <reviewer>=<file>, the lookup that `launch` asked for.
  --provider-instance, --pin
              <reviewer>=<value>, the host account to use, or the model to ask for
              when the config names none.
  --without-conventions
              go on when the review conventions cannot be attached.
  Three report a launch that was refused, and change only that reviewer's. Under
  cheap-single, the next candidate can then take its place:
  --diff-only codex      the harness refused codex's repo-access line.
  --rejected <reviewer>  the host answered model_unavailable. Give its current
                         listing as --catalog.
  --failed <reviewer>[=<status>]
                         the host refused it before it started, for another reason.

abort
  Marks the round aborted, and posts `failure` if this round's own pending
  status is still the live one. It leaves a status another round or a later step
  posted. Works from any checkout and any plugin version.

next
  Says where a round stands. Reads the state file only.

save-reply
  Copies a finished child's reply to the file the later steps read, so nobody
  types it out again: <reviewer>.<run id>.out for a hosted reviewer, and
  reconciler.<run id>.json for the reconciler, both in ~/.claude/co-review-input.
  Works for any run the recorder knows, whether or not `prepare` started it.
  --child    the ID the host gave the child: a Claude sub-agent's agent ID, or a
             T3 child thread's ID.
  --attempt  which launch of that child this is, from 1.
  The child's launch prompt must hold its marker, alone on a line:
      co-review-child: run=<run id> reviewer=<name> attempt=<n>
      co-review-child: run=<run id> role=reconciler attempt=<n>
  It is how a swapped or stale child ID is caught. `again` means nothing was
  saved: the marker is missing, the child has not finished, or the reconciler's
  reply fails co_review_verdicts.py against the run's saved labels.

State is <record dir>/<run id>.inputs/round.json, beside the recorder's own
files, and holds only what they do not. The PR details, the diff and the resolved
arguments are saved as round.<run id>.pr.json, .diff and .args.json in
~/.claude/co-review-input, away from the label mapping the reconciler must not see.

Exit: 0 on ok, ask and again; 1 on stop; 2 on a usage error, with no JSON.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import fcntl
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, NoReturn, Optional, Sequence, Tuple

# Not resolved: a printed command must carry the path the permission rule names.
SELF = Path(os.path.abspath(__file__))
SCRIPTS = SELF.parent
SKILL = SCRIPTS.parent / "skills" / "co-review"
WRITTEN_STEPS = SKILL / "references" / "written-steps.md"

PR_FIELDS = (
    "title,body,files,additions,deletions,baseRefName,baseRefOid,"
    "headRefName,headRefOid,number,url"
)
SECTIONS = {
    "local": "Local review",
    "post": "Posting a review",
    "github-actions": "GitHub Actions review",
    "read-only": "Chat-only review",
}
# Pre-flight stops that a session with no handoff can get past, read-only.
HANDOFF_STOPS = ("cwd-not-reached", "cwd-unknown", "route-none", "route-enter-path")


def load(name: str) -> Any:
    """Import a sibling script by path: the filenames have hyphens."""
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), SCRIPTS / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


args_script = load("co-review-args")
dispatch_script = load("coreview-dispatch")
guard_script = load("coreview-pr-guard")
record = load("co-review-record-inputs")
status_script = load("co-review-status")
verdicts_script = load("co_review_verdicts")


class Done(Exception):
    """A phase's answer: everything the last line says."""

    def __init__(self, result: str, **fields: Any) -> None:
        super().__init__(result)
        self.answer = {"result": result, **fields}


def stop(reason: str, step: str = "Report the reason and end the round.") -> NoReturn:
    raise Done("stop", reason=reason, next=step)


def again(reason: str, step: str) -> NoReturn:
    raise Done("again", reason=reason, next=step)


# --- child processes --------------------------------------------------------


def run(argv: Sequence[str], timeout: int = 300) -> Tuple[int, bytes, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, b"", str(exc)
    return proc.returncode, proc.stdout, proc.stderr.decode(errors="replace")


def text(argv: Sequence[str]) -> Tuple[int, str, str]:
    code, out, err = run(argv)
    return code, out.decode(errors="replace").strip(), err.strip()


def script(name: str, *argv: str) -> Tuple[int, str, str]:
    path = str(SCRIPTS / name)
    return text(
        [sys.executable, path, *argv] if name.endswith(".py") else [path, *argv]
    )


def last_line(value: str) -> str:
    lines = value.strip().splitlines()
    return lines[-1] if lines else ""


def gh(what: str, *argv: str) -> str:
    code, out, err = text(["gh", *argv])
    if code != 0:
        stop(f"could not read {what}: {last_line(err) or f'gh exited {code}'}")
    return out


def guard(phase: str, pr: Dict[str, Any], *extra: str) -> str:
    """Run the PR guard. Returns "" when it passes, else its reason."""
    code, out, err = script(
        "coreview-pr-guard.py",
        phase,
        "--mode=default",
        f"--pr={pr['pr']}",
        f"--repo={pr['repo']}",
        f"--head={pr['head_sha']}",
        f"--branch={pr['head_branch']}",
        f"--base-branch={pr['base_branch']}",
        *extra,
    )
    if code == 0:
        return ""
    line = last_line(out) or last_line(err)
    return line.partition("reason=")[2] or line or f"the PR guard exited {code}"


def require_guard(phase: str, pr: Dict[str, Any]) -> None:
    reason = guard(phase, pr, f"--base={pr['base_sha']}")
    if reason:
        stop(
            f"PR guard {phase}: {reason}",
            "Report the reason. The ways to continue are in "
            f"{SKILL / 'references' / 'pr-guards.md'}.",
        )


# --- state ------------------------------------------------------------------


@contextlib.contextmanager
def round_lock(run_id: str) -> Iterator[Path]:
    """Hold the driver's own lock: `finish` takes the recorder's itself."""
    directory = record.state_dir(record.DEFAULT_DIR, run_id)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".round.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield directory / "round.json"


def saved_round(run_id: str) -> Dict[str, Any]:
    path = record.state_dir(record.DEFAULT_DIR, run_id) / "round.json"
    try:
        state = record.read_json(path)
    except record.InputError as exc:
        stop(str(exc))
    if not isinstance(state, dict):
        stop(
            f"run {run_id} has no round.json, so `prepare` did not start it",
            "Continue it with the written steps. To end it, post the status as "
            f"{SKILL / 'references' / 'status.md'} says.",
        )
    return state


def save_private(name: str, data: bytes) -> str:
    """Write one file only the owner can read. It holds the reviewed code."""
    folder = record.DEFAULT_DIR.parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return str(path)


def replace_private(name: str, data: bytes) -> str:
    """Like `save_private`, but over an earlier copy, and never half written."""
    temporary = save_private(f".{name}.{os.getpid()}", data)
    path = record.DEFAULT_DIR.parent / name
    os.replace(temporary, path)
    return str(path)


# --- prepare ----------------------------------------------------------------


def command(*argv: str) -> str:
    """This script's command line, with the path quoted as the grant spells it."""
    return f'python3 "{SELF}" {shlex.join(argv)}'


def rerun(args: argparse.Namespace, *extra: str) -> str:
    argv = ["prepare", "--coordinator-model", args.coordinator_model]
    argv += ["--invoked-at", str(args.invoked_at)]
    if args.no_handoff:
        argv.append("--no-handoff")
    if args.reviewers is not None:
        argv += ["--reviewers", args.reviewers]
    # --after-route is left out: it describes one attempt, not the round.
    return command(*argv, *extra, "--", *args.argv)


def config_path() -> Optional[Path]:
    code, out, _ = script("coreview-config-dir.sh")
    return Path(out) / ".co-review.yml" if code == 0 else None


def resolve_args(
    config: Optional[Path], argv: Sequence[str], attended: bool = True
) -> Dict[str, Any]:
    options = [f"--config={config}"] if config else []
    if not attended:
        options.append("--non-interactive")
    _, out, err = script("co-review-args.py", *options, "--", *argv)
    try:
        resolved = json.loads(out)
    except ValueError:
        stop(f"co-review-args.py failed: {last_line(err)}")
    action = str(resolved.get("action", ""))
    if action.startswith("error "):
        stop(action[len("error ") :])
    return resolved


def save_reviewers(config: Path, names: List[str]) -> None:
    # Ignore the folder first, so the config is never left where git sees it.
    code, _, err = script("coreview-config-dir.sh", "--ensure-ignored")
    if code != 0:
        stop(f"could not keep the reviewer config out of git: {last_line(err)}")
    # The file can exist with other settings and no reviewer list. Keep those.
    before = config.read_text() if config.exists() else ""
    if before and not before.endswith("\n"):
        before += "\n"
    listed = "".join(f"\n  - {name}" for name in names) or " []"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f"{before}local_reviewers:{listed}\n")


def github_remotes() -> Dict[str, str]:
    """Each remote whose fetch URL is on GitHub, with that repo's name."""
    found = {}
    for remote in text(["git", "remote"])[1].splitlines():
        url = text(["git", "remote", "get-url", "--", remote])[1]
        match = guard_script.GITHUB_URL.fullmatch(url)
        if match:
            found[remote] = match[1]
    return found


def cwd_repo() -> str:
    return gh(
        "this checkout's GitHub repo",
        *("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"),
    )


def find_pr(given: Optional[str], attended: bool) -> Tuple[str, str]:
    """The repo and number of the PR to review."""
    url = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", given or "")
    if url:
        repo, number = url.groups()
        here = sorted(set(github_remotes().values())) or [cwd_repo()]
        if repo.lower() not in {name.lower() for name in here}:
            stop(
                f"the PR is in {repo}; this checkout is {', '.join(here)}",
                "Tell the user both repos and the two ways forward: run /co-review "
                f"from a checkout of {repo}, or add --post, which needs none.",
            )
        return repo, number
    if given:
        return cwd_repo(), given
    branch = text(["git", "branch", "--show-current"])[1]
    if not branch:
        stop("no PR was given, and this checkout is on no branch")
    repo = cwd_repo()
    listed = json.loads(
        gh(
            "the branch's PR",
            *("pr", "list", "--repo", repo, "--head", branch, "--json", "number,url"),
        )
    )
    if not listed:
        stop(
            f"no open PR for {branch} in {repo}",
            "Tell the user. --local reviews the working tree without a PR.",
        )
    if len(listed) > 1:
        # gh matches the branch name alone, so forks' PRs can match too.
        urls = ", ".join(str(pr["url"]) for pr in listed)
        if not attended:
            stop(f"more than one open PR for {branch}: {urls}")
        raise Done(
            "ask",
            reason=f"more than one open PR for {branch}: {urls}",
            next="Ask which PR to review, then run `prepare` again with its URL "
            "added after `--`.",
        )
    return repo, str(listed[0]["number"])


def preflight(
    args: argparse.Namespace, pr: Dict[str, Any], attended: bool
) -> Tuple[str, List[str]]:
    """Run the pre-flights. Returns `proceed` or `review-read-only`, and warnings."""
    argv = ["--mode", "default", "--head", pr["head_branch"]]
    argv += ["--head-sha", pr["head_sha"], "--base", pr["base_branch"]]
    remotes = github_remotes()
    bases = [name for name, r in remotes.items() if r.lower() == pr["repo"].lower()]
    if "origin" not in bases and len(bases) == 1:
        argv += ["--remote", bases[0]]
    if not attended:
        argv.append("--non-interactive")
    if args.no_handoff:
        argv.append("--no-handoff")
    if args.after_route:
        argv.append("--after-route")
    code, out, err = script("coreview-preflight.sh", *argv)
    if out:
        print(out)
    line = last_line(out)
    found = re.match(r"PREFLIGHT: action=(\S+)", line)
    if not found:
        stop(f"the pre-flights failed: {last_line(err) or f'exit {code}'}")
    action = found[1]
    # log= is last on the line and holds free text, so read the rest before it.
    head, _, log = line.partition(' log="')
    log = re.sub(r"\\(.)", r"\1", log[:-1])
    why = dict(part.split("=", 1) for part in head.split()[2:])
    warnings = [w for w in why.get("warn", "").split(",") if w]
    reason = why.get("reason", "")
    if action in ("proceed", "review-read-only"):
        return action, warnings
    if action == "route":
        route = next(x for x in out.splitlines() if x.startswith("ROUTE: "))
        raise Done(
            "again",
            reason=route,
            next="Move this session into the PR's checkout with the harness's own "
            "handoff, such as EnterWorktree with the name or path in `reason`. "
            f"From there run: {rerun(args, '--after-route')} If it cannot get "
            f"there, run from here: {rerun(args, '--no-handoff')}",
        )
    if action == "stop" and reason in ("stale", "conflicting"):
        fix = (
            "update the branch (git pull --ff-only, or fetch and rebase)"
            if reason == "stale"
            else "rebase onto the base branch; the conflicting paths are above"
        )
        raise Done(
            "ask",
            reason=log,
            next=f"Offer to {fix}, and do it only if the user agrees. "
            f"Then run: {rerun(args)}",
        )
    if action == "stop" and reason in HANDOFF_STOPS and not args.no_handoff:
        raise Done(
            "ask",
            reason=log,
            next="Tell the user. If this harness can move a session to another "
            "worktree, they can start again from the PR's checkout. If it cannot, "
            f"review read-only: {rerun(args, '--no-handoff')}",
        )
    stop(log or reason)


def post_pending(run_id: str, pr: Dict[str, Any]) -> Tuple[str, str]:
    """Post the pending status. Returns the state to save, and the script's line."""
    code, out, err = script(
        "co-review-status.py",
        f"--repo={pr['repo']}",
        f"--sha={pr['head_sha']}",
        "--state=pending",
        # `abort` finds this round's own status by the run ID.
        f"--description=co-review {run_id} in progress",
        f"--target-url={pr['url']}",
    )
    line = last_line(out) or last_line(err)
    return {0: "posted", status_script.SKIPPED: "skipped"}.get(code, "failed"), line


def prepare(args: argparse.Namespace) -> NoReturn:
    config = config_path()
    resolved = resolve_args(config, args.argv)
    if resolved["mode"] is None:
        question = str(resolved["action"])[len("ask-user ") :]
        raise Done(
            "ask",
            reason=question,
            next="Ask that, then run `prepare` again without the flag the user drops.",
        )
    if resolved["mode"] != "pr":
        section = SECTIONS[resolved["mode"]]
        raise Done(
            "ok",
            handed_to=section,
            next=f'Continue from "{section}" in {WRITTEN_STEPS}.',
        )
    attended = not resolved["flags"]["non_interactive"]

    repo, number = find_pr(resolved["flags"]["pr"], attended)
    details = gh(
        f"{repo}#{number}",
        *("pr", "view", number, "--repo", repo, "--json", PR_FIELDS),
    )
    view = json.loads(details)
    pr = {
        "pr": int(number),
        "repo": repo,
        "url": view["url"],
        "head_sha": view["headRefOid"],
        "head_branch": view["headRefName"],
        "base_sha": view["baseRefOid"],
        "base_branch": view["baseRefName"],
    }
    require_guard("prepare", pr)
    action, warnings = preflight(args, pr, attended)
    code, run_id, err = script("co-review-record-inputs.py", "mint")
    if code != 0 or not run_id:
        stop(f"could not mint a run ID: {last_line(err) or f'exit {code}'}")
    checkout = text(["git", "rev-parse", "--show-toplevel"])[1]
    state: Dict[str, Any] = {
        "run_id": run_id,
        "outcome": None,
        "phases": {},
        "pending": None,
        "bot_deadline": None,
        "checkout": checkout,
        "args": resolved,
        "config": None,
        # The recorder pins the rest of the PR's identity in meta.json.
        "url": pr["url"],
        "head_branch": pr["head_branch"],
    }

    if action == "review-read-only":
        section = SECTIONS["read-only"]
        state["outcome"] = "written-steps"
        finish_prepare(
            args,
            state,
            pr,
            handed_to=section,
            metadata=save_private(f"round.{run_id}.pr.json", details.encode()),
            warnings=warnings,
            next=f'This session may not edit the PR. Continue from "{section}" in '
            f"{WRITTEN_STEPS} with these values.",
        )

    if resolved.get("config") == "absent" and "action" in resolved:
        resolved = state["args"] = answer_config(args, config)

    code, diff, err = run(["gh", "pr", "diff", number, "--repo", repo])
    if code != 0:
        stop(f"could not read the diff: {last_line(err)}")
    if not diff.strip():
        stop("the PR's diff is empty")
    require_guard("dispatch", pr)

    metadata = save_private(f"round.{run_id}.pr.json", details.encode())
    raw = save_private(f"round.{run_id}.diff", diff)
    # `co-review-route.py select` reads the resolved arguments from a file.
    saved_args = save_private(
        f"round.{run_id}.args.json", json.dumps(resolved, indent=2).encode()
    )
    if config and config.is_file():
        state["config"] = {"path": str(config), "text": config.read_text()}
    code, _, err = script(
        "co-review-record-inputs.py",
        "init",
        f"--run-id={run_id}",
        f"--repo={repo}",
        f"--head-sha={pr['head_sha']}",
        f"--pr={number}",
        f"--metadata={metadata}",
        f"--invoked-at={args.invoked_at}",
        f"--coordinator-model={args.coordinator_model}",
        *([] if attended else ["--non-interactive"]),
    )
    if code != 0:
        stop(f"could not start the run record: {last_line(err)}")

    reason = guard("publish", pr)
    if reason:
        with round_lock(run_id) as path:
            why = f"PR guard publish: {reason}"
            record.write_json(
                path, {**state, "outcome": "aborted", "abort_reason": why}
            )
        stop(why)
    # Saved first, so `abort` still looks if this process dies while posting.
    with round_lock(run_id) as path:
        record.write_json(path, {**state, "pending": "posting"})
    # The answer comes after the post, and `abort` needs the ID if it never does.
    print(f"ROUND: run_id={run_id}", flush=True)
    state["pending"], line = post_pending(run_id, pr)

    wait = f'"{SCRIPTS / "await-pr-review.sh"}" ' + shlex.join(
        ["--pr", number, "--repo", repo, "--grace", "30", "--commit", pr["head_sha"]]
        + ([] if attended else ["--timeout", "1200"])
    )
    finish_prepare(
        args,
        state,
        pr,
        metadata=metadata,
        raw=raw,
        arguments=saved_args,
        config=str(config) if config else None,
        checkout=checkout,
        reviewers=resolved["reviewers"],
        select=resolved["select"],
        ignored=resolved["ignored"],
        warnings=warnings,
        status=line,
        next=f"Continue from step 3 of SKILL.md. Wait for the bot review: "
        f"{wait} || true",
    )


def answer_config(args: argparse.Namespace, config: Optional[Path]) -> Dict[str, Any]:
    """Settle a missing reviewer config with the owner's answer, or ask for it."""
    if config is None:
        # There is no main checkout to save an answer in, so take the defaults.
        return resolve_args(None, args.argv, attended=False)
    if args.reviewers is None:
        known = ", ".join(args_script.BUILTINS)
        raise Done(
            "ask",
            reason="no local reviewers are configured",
            next=f"Check which of these this session can run ({known}), as "
            f"{SKILL / 'references' / 'routes.md'} says. Ask the user which should "
            "review. `none` is a valid answer, and either is remembered. Then run "
            "this with their answer in place of ANSWER, comma-separated: "
            + rerun(args, "--reviewers", "ANSWER"),
        )
    save_reviewers(config, args.reviewer_names)
    return resolve_args(config, args.argv)


def finish_prepare(
    args: argparse.Namespace,
    state: Dict[str, Any],
    pr: Dict[str, Any],
    **fields: Any,
) -> NoReturn:
    answer = Done(
        "ok",
        run_id=state["run_id"],
        **pr,
        invoked_at=args.invoked_at,
        non_interactive=state["args"]["flags"]["non_interactive"],
        **fields,
    )
    inputs = json.dumps([args.argv, args.reviewers, args.coordinator_model, pr])
    state["phases"]["prepare"] = {
        "inputs": hashlib.sha256(inputs.encode()).hexdigest(),
        "finished_at": int(time.time()),
        "answer": answer.answer,
    }
    with round_lock(state["run_id"]) as path:
        # `abort` can have run while the pending status was being posted. Then
        # the round stays aborted, and that status is still to be failed.
        saved = record.read_json(path, {})
        aborted = saved.get("outcome") == "aborted"
        if aborted:
            if saved["pending"] != "resolved":
                saved["pending"] = state["pending"]
            state = saved
        record.write_json(path, state)
    if aborted:
        posted, why = settle_status(state["run_id"], state["abort_reason"])
        raise Done(
            "stop",
            run_id=state["run_id"],
            reason=f"the round was aborted: {state['abort_reason']}",
            status_posted=posted,
            **({} if posted else {"status_reason": why}),
            next="Report the reason and end the round.",
        )
    raise answer


# --- abort and next ---------------------------------------------------------


def live_status(repo: str, sha: str) -> Optional[Dict[str, Any]]:
    """The newest co-review status on the commit, or None when it has none."""
    size = 100
    for page in itertools.count(1):
        where = f"repos/{repo}/commits/{sha}/statuses?per_page={size}&page={page}"
        code, out, err = text(["gh", "api", where])
        if code != 0:
            raise ValueError(last_line(err) or f"gh exited {code}")
        # GitHub lists the newest first.
        listed = json.loads(out)
        for status in listed:
            if status.get("context") == status_script.CONTEXT:
                return dict(status)
        if len(listed) < size:
            break
    return None


def fail_status(state: Dict[str, Any], reason: str) -> Tuple[bool, str]:
    """Post `failure` over this round's own pending. Returns (posted, why not)."""
    run_id = state["run_id"]
    pr = {
        **record.load_meta(record.state_dir(record.DEFAULT_DIR, run_id), run_id),
        "head_branch": state["head_branch"],
    }
    try:
        live = live_status(pr["repo"], pr["head_sha"])
    except ValueError as exc:
        return False, f"could not read the live status: {exc}"
    if live is None or live.get("state") != "pending":
        return False, "no pending status is live on the reviewed commit"
    if run_id not in str(live.get("description")):
        return False, "the live pending status belongs to another round"
    blocked = guard("publish", pr)
    if blocked:
        return False, f"PR guard publish: {blocked}"
    code, out, err = script(
        "co-review-status.py",
        f"--repo={pr['repo']}",
        f"--sha={pr['head_sha']}",
        "--state=failure",
        f"--description={reason}",
        f"--target-url={state['url']}",
    )
    return (True, "") if code == 0 else (False, last_line(out) or last_line(err))


def settle_status(run_id: str, reason: str) -> Tuple[bool, str]:
    """Fail an ended round's pending status. Returns (posted, why not)."""
    state = saved_round(run_id)
    # A repeated abort answers as the first one did.
    if state["pending"] == "resolved":
        return True, ""
    # A failed or interrupted post may still have reached GitHub.
    if state["pending"] not in ("posting", "posted", "failed"):
        return False, "this round posted no pending status"
    try:
        posted, why = fail_status(state, reason)
    except record.InputError as exc:
        return False, str(exc)
    if posted:
        with round_lock(run_id) as path:
            record.write_json(path, {**record.read_json(path), "pending": "resolved"})
    return posted, why


def end_round(run_id: str, reason: str) -> Tuple[bool, str]:
    """Mark the round aborted, then fail its status. The mark comes first, so a
    phase still running sees it. The lock is not held while GitHub is called."""
    with round_lock(run_id) as path:
        state = record.read_json(path)
        state["outcome"] = "aborted"
        state.setdefault("abort_reason", reason)
        record.write_json(path, state)
    return settle_status(run_id, reason)


def abort(args: argparse.Namespace) -> NoReturn:
    saved_round(args.run)
    posted, why = end_round(args.run, args.reason)
    raise Done(
        "ok",
        run_id=args.run,
        status_posted=posted,
        **({} if posted else {"reason": why}),
        next="Report that the round was aborted, and whether the status was posted.",
    )


def next_step(args: argparse.Namespace) -> NoReturn:
    state = saved_round(args.run)
    fields = {"run_id": args.run, "outcome": state["outcome"], "url": state["url"]}
    if state["outcome"] == "aborted":
        raise Done(
            "ok",
            **fields,
            reason=state["abort_reason"],
            next="Nothing. A new round needs `prepare`.",
        )
    finished = state["phases"].get("prepare")
    if finished is None:
        raise Done(
            "ok",
            **fields,
            reason="`prepare` did not finish",
            next=f"Abort this round: {command('abort', '--run', args.run)} "
            "--reason 'prepare was interrupted'. Then run `prepare` again.",
        )
    if "launch" in state["phases"]:
        step = (
            "`launch` finished. For its launches, and which have started, run this "
            f"from the checkout: {launch_line(args.run)} The steps after it are "
            "written ones, which leave no mark here. Continue after the last one "
            "that ran."
        )
    elif "launch" in state:
        step = (
            f"`launch` is not finished. From the checkout, run: {launch_line(args.run)}"
        )
    else:
        step = (
            "`prepare` finished. If the bot wait has not run, take the step in "
            "`prepare.next`. Then take step 4 of SKILL.md, `launch`."
        )
    raise Done(
        "ok",
        **fields,
        checkout=state["checkout"],
        prepare=finished["answer"],
        next=step,
    )


# --- save-reply -------------------------------------------------------------

MARKER = "co-review-child:"


def refuse(reason: str, step: str) -> NoReturn:
    """Save nothing. Every refusal here is one the agent can act on."""
    again(reason, f"Nothing was saved. {step}")


def blocks(message: Dict[str, Any]) -> List[Dict[str, Any]]:
    content = message.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def joined_text(message: Dict[str, Any]) -> str:
    return "\n".join(b["text"] for b in blocks(message) if b.get("type") == "text")


def claude_reply(child: str) -> Tuple[Optional[str], Optional[str]]:
    """A Claude sub-agent's launch prompt, and its reply once it has finished."""
    found = list(
        (Path.home() / ".claude" / "projects").glob(
            f"*/*/subagents/**/agent-{child}.jsonl"
        )
    )
    if len(found) != 1:
        refuse(
            f"{len(found)} transcripts for Claude sub-agent {child}",
            "Check the ID the Agent tool gave for this child.",
        )
    turns = []
    for line in found[0].read_text(errors="replace").splitlines():
        # The last line can be half written while the child still runs.
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if row.get("type") in ("user", "assistant"):
                turns.append(row)
    if not turns:
        return None, None
    prompt = joined_text(turns[0]["message"])
    last = turns[-1]
    if last["type"] == "user":
        # A hand-back is the last act of a finished child, and its result follows it.
        results = {
            b.get("tool_use_id"): b.get("is_error")
            for b in blocks(last["message"])
            if b.get("type") == "tool_result"
        }
        for row in reversed(turns[:-1]):
            if row["type"] != "assistant":
                break
            for block in blocks(row["message"]):
                if (
                    block.get("name") == "SubagentHandback"
                    and block.get("id") in results
                    and not results[block["id"]]
                ):
                    return prompt, block["input"].get("message")
        return prompt, None
    if (
        last.get("isApiErrorMessage")
        or last["message"].get("stop_reason") != "end_turn"
    ):
        return prompt, None
    # One message is written as a line per block, all with the message's ID.
    parts = [
        joined_text(row["message"])
        for row in turns
        if row["type"] == "assistant"
        and row["message"].get("id") == last["message"].get("id")
    ]
    return prompt, "\n".join(part for part in parts if part)


def t3_reply(child: str) -> Tuple[Optional[str], Optional[str]]:
    """A T3 child thread's launch prompt, and its reply once it has finished."""
    code, out, err = text(
        ["t3", "thread", "show", child, "--json", "--messages", "1000"]
    )
    if code != 0:
        refuse(
            f"could not read T3 thread {child}: {last_line(err) or f'exit {code}'}",
            "Check the thread ID, and run this outside the sandbox.",
        )
    try:
        shown = json.loads(out)
        thread, messages = shown["thread"], shown["messages"]
        if not messages:
            return None, None
        if messages[0]["role"] != "user":
            return "", None
        last = messages[-1]
        done = (
            thread["status"] == "completed"
            and not thread["activeRunId"]
            and not shown.get("error")
            and last["role"] == "assistant"
            and last["runId"] == thread["latestRunId"]
        )
        return messages[0]["text"] or "", last["text"] if done else None
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        refuse(
            f"cannot read what `t3 thread show {child}` returned: {exc!r}",
            "Run this once more. If it repeats, the child failed: report the reason.",
        )


def checked_verdicts(run_id: str, reply: str) -> str:
    """The reconciler's array, once co_review_verdicts.py accepts it."""
    # Some models fence the array. Nothing else around it is dropped.
    fenced = re.fullmatch(r"```(?:json)?\n(.*)\n```", reply.strip(), re.DOTALL)
    array = fenced[1] if fenced else reply
    folder = record.state_dir(record.DEFAULT_DIR, run_id)
    labels = record.read_json(folder / "mapping.json", {})
    if not labels:
        refuse(
            f"run {run_id} has no saved labels to check the verdicts against",
            "Save each label with co-review-record-inputs.py, then run this again.",
        )
    try:
        verdicts_script.validate_verdicts(json.loads(array), labels)
    except ValueError as exc:
        refuse(
            f"the reconciler's reply is not valid: {exc}",
            "Ask the same child to correct its output and return the whole array, "
            "then run this again. If that fails too, the review is incomplete: end "
            "the round as step 8 of SKILL.md says.",
        )
    return array


def save_reply(args: argparse.Namespace) -> NoReturn:
    folder = record.state_dir(record.DEFAULT_DIR, args.run)
    try:
        meta = record.load_meta(folder, args.run)
        plan = meta.get("reviewer_plan")
        if args.reviewer and plan is not None and args.reviewer not in plan:
            refuse(
                f"{args.reviewer} is not in the run's saved reviewer plan",
                "Check the reviewer's name.",
            )
        who = f"reviewer={args.reviewer}" if args.reviewer else "role=reconciler"
        marker = f"{MARKER} run={args.run} {who} attempt={args.attempt}"
        # T3's thread IDs hold a colon or are UUIDs. A sub-agent's ID is neither.
        on_t3 = ":" in args.child or args.child.count("-") == 4
        prompt, reply = (t3_reply if on_t3 else claude_reply)(args.child)
        lines = [line.strip() for line in (prompt or "").splitlines()]
        found = [line for line in lines if line.startswith(MARKER)]
        # No prompt at all is a child that has barely started, refused below.
        if prompt is not None and found != [marker]:
            refuse(
                f"the child's launch prompt does not hold the line `{marker}`"
                + (f"; it holds {found}" if found else ""),
                "Check the child ID, name and attempt. A child launched without "
                "its marker has to be launched again with it.",
            )
        if not reply or not reply.strip():
            refuse(
                "the child has not finished, or it ended without a reply",
                "Join the child through its host, then run this again. If the host "
                "says it has ended, it failed.",
            )
        if args.reviewer:
            # `book` prints a `Rules read:` line beside its verdict.
            findings = [
                line
                for line in map(str.strip, reply.splitlines())
                if line and not line.startswith(("Rules read:", "REVIEW_COMPLETE:"))
            ]
            if not findings and "REVIEW_COMPLETE: FINDINGS" in reply:
                refuse(
                    "the child's last message holds a verdict and no findings",
                    "Ask the same child to return every finding and the verdict in "
                    "one final message, then run this again. If that fails too, it "
                    "failed.",
                )
            name = f"{args.reviewer}.{args.run}.out"
        else:
            reply = checked_verdicts(args.run, reply)
            name = f"reconciler.{args.run}.json"
    except record.InputError as exc:
        stop(str(exc), "Check the run ID, or the file it names.")
    path = replace_private(name, (reply.rstrip("\n") + "\n").encode())
    raise Done(
        "ok",
        run_id=args.run,
        saved=path,
        next="Append the closing stamp if it is not there yet, then classify the file."
        if args.reviewer
        else "Continue step 8 of SKILL.md with this file as the reconciler's array.",
    )


# --- launch -----------------------------------------------------------------

# The bot every PR round waits for. The recorder refuses a reviewer that the plan
# does not name, so it is planned whether or not anyone requested it.
BOT = record.reviewer_name("bot:copilot")
# Checkout blocks a person can clear. The round can go on once they have.
FIXABLE = ("dirty-checkout", "detached-head", "wrong-branch", "checkout-head-moved")
UNSELECTED = "another reviewer was selected"
# `co-review-route.py` wants a pin for each reviewer. Copilot has none: `auto` is
# its own default routing.
NO_PIN = "auto"


def launch_line(run_id: str, *extra: str) -> str:
    return command("launch", "--run", run_id, *extra)


def save_launch(run_id: str, plan: Dict[str, Any], finished: bool = False) -> None:
    with round_lock(run_id) as path:
        state = record.read_json(path)
        if state["outcome"] == "aborted":
            stop("the round was aborted while `launch` ran")
        state["launch"] = plan
        state["phases"].pop("launch", None)
        if finished:
            facts = json.dumps(plan["facts"], sort_keys=True)
            state["phases"]["launch"] = {
                "inputs": hashlib.sha256(facts.encode()).hexdigest(),
                "finished_at": int(time.time()),
            }
        record.write_json(path, state)


def launch(args: argparse.Namespace) -> NoReturn:
    state = saved_round(args.run)
    stop_if_aborted(state)
    if state["outcome"]:
        stop("this round was handed to the written steps", "Continue it there.")
    if "prepare" not in state["phases"]:
        stop(
            "`prepare` did not finish",
            f"Abort this round: {command('abort', '--run', args.run)} "
            "--reason 'prepare was interrupted'. Then run `prepare` again.",
        )
    lock = record.state_dir(record.DEFAULT_DIR, args.run) / ".launch.lock"
    # Not `round_lock`: `abort` takes that, and must not wait for a launch.
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            launch_round(args, saved_round(args.run))
        except (record.InputError, dispatch_script.Refused) as exc:
            again(str(exc), f"Fix that, then run: {launch_line(args.run)}")
        except OSError as exc:
            again(
                f"could not read or write a file: {exc}",
                f"Fix that, then run: {launch_line(args.run)}",
            )
        except Done as done:
            if done.answer["result"] != "stop":
                raise
            posted, why = end_round(args.run, done.answer["reason"])
            raise Done(
                "stop",
                reason=done.answer["reason"],
                status_posted=posted,
                **({} if posted else {"status_reason": why}),
                next=f"Cancel any reviewer that has started. {done.answer['next']}",
            )


def launch_round(args: argparse.Namespace, state: Dict[str, Any]) -> NoReturn:
    run_id = args.run
    meta = record.load_meta(record.state_dir(record.DEFAULT_DIR, run_id), run_id)
    version = record.plugin_version(SCRIPTS.parent)
    if meta["co_review_version"] != version:
        stop(
            f"the round began on plugin {meta['co_review_version']}, and this is "
            f"{version}",
            "Report the reason and start a new round.",
        )
    here = text(["git", "rev-parse", "--show-toplevel"])[1]
    if here != state["checkout"]:
        again(
            f"this is {here or 'no checkout'}, not the round's own",
            f"Go back to {state['checkout']} and run the same command there.",
        )
    plan = state.get("launch") or {
        "facts": {},
        "entries": {},
        "attempts": {},
        "search": {},
        "recorded": {},
    }
    plan = learn(args, plan, state)
    finished = "launch" in state["phases"] and not plan.pop("reopened", False)
    plan.pop("reopened", None)
    if not finished:
        save_launch(run_id, plan)
        settle_reviewers(run_id, state, plan)
        record_plan(run_id, state, plan)
        if "report" not in plan:
            plan["report"] = report(state)
    if not finished or any(unstarted(run_id, e) for e in plan["entries"].values()):
        check_dispatch(run_id, state)
    if not finished:
        save_launch(run_id, plan, finished=True)
    # An abort can land during the calls above, and a finished launch saves nothing.
    stop_if_aborted(saved_round(run_id))
    answer_launch(run_id, plan)


def stop_if_aborted(state: Dict[str, Any]) -> None:
    if state["outcome"] == "aborted":
        stop(f"the round was aborted: {state['abort_reason']}")


def check_dispatch(run_id: str, state: Dict[str, Any]) -> None:
    pr = state["phases"]["prepare"]["answer"]
    reason = guard("dispatch", pr, f"--base={pr['base_sha']}")
    if reason == "read-failed":
        again(
            "the PR guard could not read the PR",
            f"Run this once more: {launch_line(run_id)} If it repeats, abort the round.",
        )
    if reason in FIXABLE and state["args"]["interactive"]:
        again(
            f"PR guard dispatch: {reason}",
            "Put the checkout back on the reviewed commit, clean, without a stash. "
            f"Then run: {launch_line(run_id)} If that is not possible, abort the "
            "round.",
        )
    if reason:
        stop(
            f"PR guard dispatch: {reason}",
            "Report the reason. The ways to continue are in "
            f"{SKILL / 'references' / 'pr-guards.md'}.",
        )


# What the caller has found out, kept so that a rerun carries only what is new.


def save_listing(run_id: str, given: str) -> str:
    """Keep a copy of a host listing: a later call can still need this one."""
    try:
        data = Path(given).read_bytes()
        json.loads(data)
    except (OSError, ValueError) as exc:
        again(
            f"cannot read the host's listing {given}: {exc}",
            "Save it as JSON and run the same command again.",
        )
    digest = hashlib.sha256(data).hexdigest()[:12]
    return replace_private(f"round.{run_id}.listing-{digest}.json", data)


def learn(
    args: argparse.Namespace, saved: Dict[str, Any], state: Dict[str, Any]
) -> Dict[str, Any]:
    """The saved plan with this call's answers in it. Changes nothing on disk but
    listings and the stamp of a launch the host refused."""
    run_id = args.run
    plan = copy.deepcopy(saved)
    facts, entries = plan["facts"], plan["entries"]
    kinds = {r["name"]: r["kind"] for r in state["args"]["reviewers"]}
    keyed = (args.searched, args.provider_instance, args.pin, args.approve)
    named = [name for flag in keyed for name, _ in flag] + args.decline
    named += [args.rejected, args.failed[0], args.diff_only]
    for name in named:
        if name and name not in kinds:
            again(
                f"{name} is not one of this round's reviewers: {', '.join(kinds)}",
                "Check the name and run the command again.",
            )

    if args.route:
        if entries and args.route != facts.get("route"):
            again(
                f"this round's reviewers were launched on route {facts.get('route')}",
                f"Run it without `--route`: {launch_line(run_id)}",
            )
        facts["route"] = args.route
    stale = reopen(args, plan)
    if args.catalog:
        listing = save_listing(run_id, args.catalog)
        if args.rejected:
            if stale:
                # Keep the listing that authorized the refused launch.
                before = facts.get("listings", {}).get(args.rejected)
                before = before or facts.get("catalog")
                if before:
                    facts.setdefault("authorized", {})[args.rejected] = before
                facts.get("searched", {}).pop(args.rejected, None)
            facts.setdefault("listings", {})[args.rejected] = listing
        else:
            facts["catalog"] = listing
    if args.no_catalog:
        facts["no_catalog"] = True
    for name, value in args.searched:
        if name not in plan["search"]:
            again(
                f"no lookup was asked for {name}",
                f"Run this without `--searched`: {launch_line(run_id)}",
            )
        facts.setdefault("listings", {})[name] = save_listing(run_id, value)
        facts.setdefault("searched", {})[name] = plan["search"][name]
    for flag, values in (
        ("instances", args.provider_instance),
        ("pins", args.pin),
        ("approved", args.approve),
    ):
        for name, value in values:
            facts.setdefault(flag, {})[name] = value
    for name, value in args.approve:
        if (kinds[name] == "custom") != (value is None):
            again(
                f"--approve {name} does not fit a {kinds[name]} reviewer",
                "A custom command is approved by name, and a replacement model as "
                "<reviewer>=<model>.",
            )
        if not state["args"]["interactive"]:
            again(
                "nobody is here to approve anything",
                f"Run it without `--approve`: {launch_line(run_id)}",
            )
    declined = set(facts.get("declined", [])) | set(args.decline)
    if declined:
        facts["declined"] = sorted(declined)
    if args.book:
        facts["book"] = args.book
    if args.without_conventions:
        facts["without_conventions"] = True

    if "launch" in state["phases"] and not stale and facts != saved["facts"]:
        again(
            "`launch` has already finished with other answers",
            f"Its launches stand. To see them, run: {launch_line(run_id)}",
        )
    # Before the plan is saved: a refused launch's stamp left beside its successor
    # would read as a reviewer that has started.
    for entry in stale:
        Path(entry["stamps"]).unlink(missing_ok=True)
        plan["reopened"] = True
    return plan


def reopen(args: argparse.Namespace, plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Take back a launch the host or harness refused. Returns what was taken."""
    facts, entries = plan["facts"], plan["entries"]
    name = args.rejected or args.failed[0] or args.diff_only
    if not name:
        return []
    entry = entries.get(name)
    if args.diff_only:
        if facts.get("diff_only"):
            return []
        if entry and not entry.get("repo_access"):
            again(
                "codex's launch already gives it the diff only",
                f"See the saved launches: {launch_line(args.run)}",
            )
    # The same report again, after it was dealt with.
    elif args.failed[0] and name in facts.get("failed", {}):
        return []
    elif args.rejected and name in facts.get("rejected", {}):
        if not entry or entry["how"] == "skipped" or not stamped(entry):
            return []
    if not entry and args.diff_only:
        facts["diff_only"] = True
        return []
    if not entry or entry["how"] == "skipped":
        again(
            f"{name} has no launch to take back",
            f"See the saved launches: {launch_line(args.run)}",
        )
    if args.diff_only:
        ran = not unstarted(args.run, entry)
    else:
        ran = Path(entry["output"]).exists()
        if entry["how"] == "cli":
            again(
                f"{name} runs from the command line, not through the host",
                "Record its failure as references/recording.md says.",
            )
    if ran:
        again(f"{name} has already started", "Join it, and launch no other.")
    if args.rejected:
        if entry["how"] != "host":
            again(
                f"{name} has no model for the host to refuse",
                f"Run: {launch_line(args.run, '--failed', name)}",
            )
        if not args.catalog and not facts.get("no_catalog"):
            again(
                f"a new choice of model for {name} needs the host's current listing",
                "Read the host's catalog again and save it to a file. Then run: "
                + launch_line(args.run, "--rejected", name, "--catalog", "FILE"),
            )
        facts.setdefault("rejected", {})[name] = entry["model"]
        if entry.get("provider_instance"):
            facts.setdefault("instances", {})[name] = entry["provider_instance"]
        plan["attempts"][name] = plan["attempts"].get(name, 1) + 1
    elif args.failed[0]:
        facts.setdefault("failed", {})[name] = args.failed[1] or "launch_failed"
    else:
        facts["diff_only"] = True
    del entries[name]
    # Under cheap-single the next candidate can take its place.
    for other in [n for n, e in entries.items() if e.get("reason") == UNSELECTED]:
        del entries[other]
    return [entry]


# Turning each reviewer into a launch or a skip.


def skipped(name: str, reason: str, **fields: Any) -> Dict[str, Any]:
    return {"reviewer": name, "how": "skipped", "reason": reason, **fields}


def settle_reviewers(run_id: str, state: Dict[str, Any], plan: Dict[str, Any]) -> None:
    """Give every reviewer without an entry one, or raise what has to come first."""
    facts, entries = plan["facts"], plan["entries"]
    todo = [r for r in state["args"]["reviewers"] if r["name"] not in entries]
    if not todo:
        return
    ask_about_commands(run_id, facts, todo)
    route = facts.get("route")
    if not route:
        again(
            "`launch` was not told which route launches the reviewers",
            "Read references/routes.md. Then run it with `--route cli`, or with the "
            "host's route and its catalog saved to a file: "
            + launch_line(run_id, "--route", "ROUTE", "--catalog", "FILE"),
        )
    for reviewer in todo:
        name = reviewer["name"]
        if name in facts.get("declined", []):
            custom = reviewer["kind"] == "custom"
            hosted_name = route != "cli" and not custom and name != "book"
            entries[name] = skipped(
                name,
                f"the user {'did not approve its command' if custom else 'declined it'}",
                **(
                    {"route": route, "requested_model": pin_for(facts, reviewer)}
                    if hosted_name
                    else {}
                ),
            )
    todo = [r for r in todo if r["name"] not in entries]
    if not todo:
        return
    names = [r["name"] for r in todo]
    if (
        "book" in names
        and "book" not in facts
        and "book" not in facts.get("failed", {})
    ):
        gate = SCRIPTS / "coreview-reviewer-gate.py"
        again(
            "`book` needs its gate, which must run inside the sandbox",
            f'Run this sandboxed: python3 "{gate}" pre book Then pass the line it '
            "prints in place of LINE: " + launch_line(run_id, "--book", "LINE"),
        )

    hosted: Dict[str, Any] = {"selected": [], "skipped": []}
    local = todo
    if route != "cli":
        routed = [r for r in todo if r["kind"] == "builtin" and r["name"] != "book"]
        local = [r for r in todo if r not in routed]
        if routed:
            hosted = select_hosted(run_id, state, plan, routed)

    built = plan.get("input") or build_input(run_id, state)
    if "error" not in built:
        check_conventions(run_id, state, facts, built)
    plan["input"] = built
    if "error" in built:
        for name in names:
            entries[name] = skipped(name, f"no reviewer input: {built['error']}")
        save_launch(run_id, plan)
        return

    first_only = state["args"]["select"] == "first-available"
    for miss in hosted["skipped"]:
        name, detail = miss["reviewer"], miss.get("detail")
        entries[name] = skipped(
            name,
            miss["status"] + (f": {detail}" if detail else ""),
            route=route,
            requested_model=pin_for(facts, next(r for r in todo if r["name"] == name)),
        )
    for choice in hosted["selected"]:
        entries[choice["reviewer"]] = hosted_entry(run_id, state, plan, choice)
    for reviewer in local:
        name = reviewer["name"]
        entries[name] = local_entry(run_id, state, plan, reviewer)
        if first_only and entries[name]["how"] != "skipped":
            break
    for name in names:
        entries.setdefault(name, skipped(name, UNSELECTED))
    for name in names:
        if entries[name]["how"] != "skipped" and name in plan["recorded"]:
            entries[name]["record_with"] = "--replace"
    save_launch(run_id, plan)


def ask_about_commands(
    run_id: str, facts: Dict[str, Any], todo: List[Dict[str, Any]]
) -> None:
    for reviewer in todo:
        name = reviewer["name"]
        settled = name in facts.get("approved", {}) or name in facts.get("declined", [])
        if reviewer["kind"] != "custom" or reviewer.get("approved") or settled:
            continue
        raise Done(
            "ask",
            reason=f"the custom reviewer {name} has not been approved",
            custom_command=reviewer["command"],
            next="Show the user the reviewer's name and `custom_command` exactly as "
            "they are. The reviewed repo can supply that command, so it is untrusted. "
            f"If they approve it, run: {launch_line(run_id, '--approve', name)} If "
            f"not, run: {launch_line(run_id, '--decline', name)}",
        )


def check_conventions(
    run_id: str, state: Dict[str, Any], facts: Dict[str, Any], built: Dict[str, Any]
) -> None:
    found = built["conventions"]
    if found["status"] != "misconfigured" or facts.get("without_conventions"):
        return
    if state["args"]["interactive"]:
        raise Done(
            "ask",
            reason=str(found.get("note")),
            next="Show the user that note: the review conventions cannot be attached. "
            f"Once they have fixed it, run: {launch_line(run_id)} To go on without "
            f"the conventions, run: {launch_line(run_id, '--without-conventions')}",
        )


def build_input(run_id: str, state: Dict[str, Any]) -> Dict[str, Any]:
    prepared = state["phases"]["prepare"]["answer"]
    code, out, err = script(
        "coreview-dispatch.py",
        "input",
        f"--pr={prepared['pr']}",
        f"--repo={prepared['repo']}",
        f"--head={prepared['head_sha']}",
        f"--run={run_id}",
        f"--raw={prepared['raw']}",
        f"--root={state['checkout']}",
        *([f"--config={state['config']['path']}"] if state["config"] else []),
    )
    if code != 0:
        return {"error": last_line(err) or f"coreview-dispatch.py exited {code}"}
    built = json.loads(out)
    # `co-review-record-inputs.py finish` reads it for the evidence record.
    saved = record.DEFAULT_DIR / f"{run_id}.reviewer-diff.json"
    record.write_json(saved, {"omitted": built["omitted"]})
    kept = ("input", "reviewer_diff", "omitted", "conventions")
    return {key: built[key] for key in kept}


def pin_for(facts: Dict[str, Any], reviewer: Dict[str, Any]) -> str:
    name = reviewer["name"]
    pinned = facts.get("pins", {}).get(name) or dispatch_script.PINS.get(name)
    return str(reviewer.get("model") or pinned or NO_PIN)


def select_hosted(
    run_id: str,
    state: Dict[str, Any],
    plan: Dict[str, Any],
    routed: List[Dict[str, Any]],
) -> Dict[str, Any]:
    facts = plan["facts"]
    if not facts.get("catalog") and not facts.get("no_catalog"):
        again(
            f"route {facts['route']} needs the host's catalog",
            "Read it as references/routes.md says and save it to a file. Then run: "
            f"{launch_line(run_id, '--catalog', 'FILE')} For a host that has none, "
            f"run: {launch_line(run_id, '--no-catalog')}",
        )
    # Only the reviewers still to settle: the others keep their launches.
    chosen = json.dumps({**state["args"], "reviewers": routed}).encode()
    argv = ["--args", replace_private(f"round.{run_id}.launch-args.json", chosen)]
    argv += ["--route", facts["route"]]
    if facts.get("catalog"):
        argv += ["--capabilities", facts["catalog"], "--catalog", facts["catalog"]]
    else:
        argv.append("--no-catalog")
    for reviewer in routed:
        name = reviewer["name"]
        argv += ["--pin", f"{name}={pin_for(facts, reviewer)}"]
        for flag, fact in (
            ("--capabilities", "listings"),
            ("--catalog", "authorized"),
            ("--searched", "searched"),
            ("--provider-instance", "instances"),
            ("--rejected", "rejected"),
            ("--failed", "failed"),
            ("--approve", "approved"),
        ):
            if name in facts.get(fact, {}):
                argv += [flag, f"{name}={facts[fact][name]}"]
    code, out, err = script("co-review-route.py", "select", *argv)
    if code not in (0, 3):
        again(
            f"could not select reviewers: {last_line(err)}",
            f"Correct what it names, then run: {launch_line(run_id)}",
        )
    selection: Dict[str, Any] = json.loads(out)
    action = selection["next"]
    if not action:
        return selection
    name = action["reviewer"]
    if action["action"] == "search":
        plan["search"][name] = action["model"]
        if action.get("provider_instance"):
            facts.setdefault("instances", {})[name] = action["provider_instance"]
        save_launch(run_id, plan)
        again(
            f"the host's listing does not settle {name}'s model",
            f"Search the host's catalog for `{action['model']}` and save the result to "
            "a file. Then run: " + launch_line(run_id, "--searched", f"{name}=FILE"),
        )
    raise Done(
        "ask",
        reason=f"the host does not serve {name}'s model, "
        f"{action['result']['requested_model']}",
        eligible=action["eligible"],
        next=f"Ask the user which model in `eligible` may stand in for {name} in this "
        f"run, then run: {launch_line(run_id, '--approve', f'{name}=MODEL')} To go on "
        f"without {name}, run: {launch_line(run_id, '--decline', name)}",
    )


def files_for(run_id: str, name: str) -> Dict[str, str]:
    folder = record.DEFAULT_DIR.parent
    return {
        "output": str(folder / f"{name}.{run_id}.out"),
        "stamps": str(folder / f"{name}.{run_id}.time"),
    }


def spelled(path: str) -> str:
    """The path in double quotes, as the approval rules spell it."""
    return f'"{dispatch_script.spell(path, "path")}"'


def render(
    run_id: str, plan: Dict[str, Any], name: str, route: str, model: Optional[str]
) -> Dict[str, Any]:
    """`coreview-dispatch.py command`, once: rendering codex saves a decision."""
    argv = ["command", name, "--input", plan["input"]["input"], "--run", run_id]
    argv += ["--route", route, "--json"]
    if model:
        argv += ["--model", model]
    if name == "codex" and plan["facts"].get("diff_only"):
        argv.append("--diff-only")
    code, out, err = script("coreview-dispatch.py", *argv)
    if code != 0:
        return {"error": last_line(err) or f"coreview-dispatch.py exited {code}"}
    rendered: Dict[str, Any] = json.loads(out)
    return rendered


def cli_entry(run_id: str, rendered: Dict[str, Any]) -> Dict[str, Any]:
    entry = {"how": "cli", **rendered}
    entry.pop("dispatch")
    entry.pop("input")
    if "coreview-codex-access.py" in entry["command"]:
        entry["repo_access"] = True
        entry["if_refused"] = launch_line(run_id, "--diff-only", "codex")
    return entry


def local_entry(
    run_id: str, state: Dict[str, Any], plan: Dict[str, Any], reviewer: Dict[str, Any]
) -> Dict[str, Any]:
    name = reviewer["name"]
    if reviewer["kind"] == "custom":
        files = files_for(run_id, name)
        out, stamps = spelled(files["output"]), spelled(files["stamps"])
        # The approved command stands on lines of its own, byte for byte.
        line = (
            f"date +%s > {stamps}; (\n{reviewer['command']}\n) > {out} 2>&1 "
            f"< {spelled(plan['input']['input'])}; date +%s >> {stamps}"
        )
        return {"reviewer": name, "how": "cli", "command": line, **files}
    if name == "book":
        return book_entry(run_id, state, plan)
    if shutil.which(name) is None:
        return skipped(name, f"{name} is not on PATH")
    if name != "agy":  # its roster is checked when its command is rendered
        code, out, err = script("coreview-reviewer-gate.py", "pre", name)
        if code != 0:
            line = last_line(out) or last_line(err)
            return skipped(name, line.partition("reason=")[2] or line)
    # Only copilot reads a configured model on the command line.
    model = reviewer.get("model") if name == "copilot" else None
    rendered = render(run_id, plan, name, "cli", model)
    if "error" in rendered:
        return skipped(name, rendered["error"])
    return cli_entry(run_id, rendered)


def child_entry(
    run_id: str, plan: Dict[str, Any], name: str, how: str, task: str
) -> Dict[str, Any]:
    """A reviewer the agent launches itself, with the prompt to give it."""
    attempt = plan["attempts"].get(name, 1)
    files = files_for(run_id, name)
    return {
        "reviewer": name,
        "how": how,
        "attempt": attempt,
        "stamp_first": f"date +%s > {spelled(files['stamps'])}",
        "prompt": f"{task}\n\nPut every finding and the verdict in one final message: "
        "only your last message is read.\n\n"
        f"{MARKER} run={run_id} reviewer={name} attempt={attempt}",
        **files,
        "if_refused": launch_line(run_id, "--failed", f"{name}=STATUS"),
    }


def book_entry(
    run_id: str, state: Dict[str, Any], plan: Dict[str, Any]
) -> Dict[str, Any]:
    facts = plan["facts"]
    if "book" in facts.get("failed", {}):
        return skipped("book", facts["failed"]["book"])
    if facts["book"].startswith("GATE: skip"):
        return skipped("book", facts["book"].partition("reason=")[2] or facts["book"])
    pr = state["phases"]["prepare"]["answer"]
    entry = child_entry(
        run_id,
        plan,
        "book",
        "subagent",
        f"Review the diff at {plan['input']['reviewer_diff']}.\n"
        f"It is PR {pr['pr']} in {pr['repo']}. Its base is {pr['base_branch']} at "
        f"{pr['base_sha']}.\nInclude the `Rules read:` line.",
    )
    return {**entry, "subagent_type": "workflow-skills:co-review-book-reviewer"}


def hosted_entry(
    run_id: str, state: Dict[str, Any], plan: Dict[str, Any], choice: Dict[str, Any]
) -> Dict[str, Any]:
    name, route = choice["reviewer"], plan["facts"]["route"]
    requested = choice["requested_model"]
    # Codex may run from the command line, which can serve what the host does not.
    model = requested if name == "codex" else choice["model"]
    rendered = render(run_id, plan, name, route, model)
    if "error" in rendered:
        return skipped(name, rendered["error"], route=route, requested_model=requested)
    if rendered["dispatch"] == "cli":
        return cli_entry(run_id, rendered)
    task = (
        f"Review the file at {rendered['input']}, read-only. It holds a review rubric, "
        "then a diff. Review only that file, as the rubric says."
    )
    if rendered.get("file_instructions"):
        task += f"\n\n{rendered['file_instructions']}"
    entry = child_entry(run_id, plan, name, "host", task)
    entry.update(route=route, model=choice["model"], requested_model=requested)
    for key in ("provider_instance", "options", "pin_equivalent"):
        if choice.get(key):
            entry[key] = choice[key]
    entry["if_model_unavailable"] = launch_line(
        run_id, "--rejected", name, "--catalog", "FILE"
    )
    return entry


def record_plan(run_id: str, state: Dict[str, Any], plan: Dict[str, Any]) -> None:
    """Save the plan, and each skip, before anything is launched."""
    skips = {
        name: entry
        for name, entry in plan["entries"].items()
        if entry["how"] == "skipped"
    }
    names = ["claude", *plan["entries"]]
    # A configured reviewer that nobody could approve is still one that was skipped.
    for entry in state["args"]["ignored"]:
        name = entry["name"]
        usable = args_script.NAME_TOKEN.fullmatch(name) and name not in names
        if usable and name not in args_script.RETIRED:
            names.append(name)
            skips[name] = skipped(name, entry["reason"])

    def save(*argv: str) -> None:
        code, _, err = script("co-review-record-inputs.py", *argv)
        if code != 0:
            raise record.InputError(f"could not save the plan: {last_line(err)}")

    save("plan", f"--run-id={run_id}", *(f"--reviewer={n}" for n in [*names, BOT]))
    for name, entry in skips.items():
        if plan["recorded"].get(name) == entry["reason"]:
            continue
        extra = ["--replace"] if name in plan["recorded"] else []
        if entry.get("route"):
            extra += [f"--route={entry['route']}"]
            extra += [f"--requested-model={entry['requested_model']}"]
        save(
            "reviewer",
            f"--run-id={run_id}",
            f"--name={name}",
            "--disposition=skipped",
            f"--reason={entry['reason']}",
            *extra,
        )
        plan["recorded"][name] = entry["reason"]
        save_launch(run_id, plan)


def report(state: Dict[str, Any]) -> Dict[str, Any]:
    """The complexity score and the allow-rule check. Neither can end a round."""
    warnings = []
    code, out, err = script(
        "pr-complexity.py",
        f"--diff-file={state['phases']['prepare']['answer']['raw']}",
        f"--root={state['checkout']}",
        *([f"--config={state['config']['path']}"] if state["config"] else []),
    )
    if code != 0:
        warnings.append(
            f"complexity was not scored: {last_line(err) or last_line(out)}"
        )
    code, drift, err = script(
        "coreview-rule-drift.py", "--plugin-root", str(SCRIPTS.parent), "--json"
    )
    try:
        found = json.loads(drift)
    except ValueError:
        found = {}
        warnings.append(f"the allow-rule check did not run: {last_line(err)}")
    for entry in found.get("reviewers", []):
        if entry["configured"] and entry["missing"]:
            warnings.append(f"{entry['reviewer']}: an allow rule is missing")
    shared = found.get("shared") or {}
    if shared.get("configured") and shared["missing"]:
        warnings.append("a shared allow rule is missing")
    if found.get("stale"):
        warnings.append("some allow rules are dead and can go: see /doctor")
    return {"complexity": out.splitlines() if out else [], "warnings": warnings}


def stamped(entry: Dict[str, Any]) -> bool:
    path = Path(entry["stamps"])
    return path.exists() and path.stat().st_size > 0


def unstarted(run_id: str, entry: Dict[str, Any]) -> bool:
    """Whether this is a launch that nothing shows has begun."""
    if entry["how"] == "skipped" or stamped(entry) or Path(entry["output"]).exists():
        return False
    folder = record.state_dir(record.DEFAULT_DIR, run_id)
    access = record.read_json(folder / "codex-access.json", {})
    return not (entry["reviewer"] == "codex" and access.get("started"))


def answer_launch(run_id: str, plan: Dict[str, Any]) -> NoReturn:
    launches, skips = [], []
    for name, entry in plan["entries"].items():
        if entry["how"] == "skipped":
            skips.append({"reviewer": name, "reason": entry["reason"]})
        elif unstarted(run_id, entry):
            launches.append(entry)
        else:
            # No line to run again: a second copy would review and bill twice.
            hidden = ("command", "prompt", "stamp_first")
            launches.append(
                {
                    **{k: v for k, v in entry.items() if k not in hidden},
                    "started": True,
                    "next": "It has started. Join it through its host or its "
                    "background task, and do not launch it again.",
                }
            )
    built = plan.get("input", {})
    new = any("started" not in entry for entry in launches)
    raise Done(
        "ok",
        run_id=run_id,
        launches=launches,
        skipped=skips,
        bot=BOT,
        **{k: built[k] for k in ("input", "omitted", "conventions") if k in built},
        **plan["report"],
        next=(
            "Start every entry in `launches` that has not started, in parallel, as "
            "step 5 of SKILL.md says. Then go to step 6, and write your own review."
            if new
            else "Go to step 6 of SKILL.md, and write your own review."
        ),
    )


# --- command line -----------------------------------------------------------


def reviewer_names(value: str) -> List[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if names == ["none"]:
        return []
    unknown = [name for name in names if name not in args_script.BUILTINS]
    if unknown or not names:
        raise argparse.ArgumentTypeError(
            f"wants `none` or names from {', '.join(args_script.BUILTINS)}; got {value!r}"
        )
    return list(dict.fromkeys(names))


def named_value(value: str) -> Tuple[str, str]:
    name, _, given = value.partition("=")
    if not name or not given:
        raise argparse.ArgumentTypeError(f"wants <reviewer>=<value>; got {value!r}")
    return name, given


def named(value: str) -> Tuple[str, Optional[str]]:
    name, _, given = value.partition("=")
    if not name:
        raise argparse.ArgumentTypeError(f"names no reviewer: {value!r}")
    return name, given or None


def gate_line(value: str) -> str:
    if not re.match(r"GATE: (pass|skip) agent=book( |$)", value):
        raise argparse.ArgumentTypeError(
            f"wants the `GATE:` line that the book gate printed; got {value!r}"
        )
    return value


def parse(argv: List[str]) -> argparse.Namespace:
    # Split by hand: the /co-review arguments can hold anything, `--` included.
    own, rest = argv, []
    if "--" in argv:
        cut = argv.index("--")
        own, rest = argv[:cut], argv[cut + 1 :]
    parser = argparse.ArgumentParser(
        description="Drive a co-review round in phases.", allow_abbrev=False
    )
    phases = parser.add_subparsers(dest="phase", required=True)
    p = phases.add_parser("prepare", allow_abbrev=False)
    p.add_argument("--coordinator-model", required=True, help="this session's model")
    p.add_argument("--no-handoff", action="store_true")
    p.add_argument("--after-route", action="store_true")
    p.add_argument("--reviewers", help="`none`, or built-in names with commas")
    p.add_argument("--invoked-at", type=int, default=int(time.time()))
    p = phases.add_parser("launch", allow_abbrev=False)
    p.add_argument("--run", required=True)
    p.add_argument("--route", help="`cli`, or the host's route, such as `t3`")
    listing = p.add_mutually_exclusive_group()
    listing.add_argument("--catalog", metavar="FILE")
    listing.add_argument("--no-catalog", action="store_true")
    for flag, kind in (
        ("--searched", named_value),
        ("--provider-instance", named_value),
        ("--pin", named_value),
        ("--approve", named),
    ):
        p.add_argument(flag, action="append", default=[], type=kind)
    p.add_argument("--decline", action="append", default=[], metavar="REVIEWER")
    p.add_argument("--book", type=gate_line, metavar="LINE")
    p.add_argument("--without-conventions", action="store_true")
    refused = p.add_mutually_exclusive_group()
    refused.add_argument("--diff-only", choices=["codex"])
    refused.add_argument("--rejected", metavar="REVIEWER")
    refused.add_argument("--failed", type=named, default=(None, None))
    p = phases.add_parser("abort", allow_abbrev=False)
    p.add_argument("--run", required=True)
    p.add_argument("--reason", required=True)
    p = phases.add_parser("next", allow_abbrev=False)
    p.add_argument("--run", required=True)
    p = phases.add_parser("save-reply", allow_abbrev=False)
    p.add_argument("--run", required=True)
    p.add_argument("--child", required=True, help="the ID the host gave the child")
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--reviewer", help="the hosted reviewer's config name")
    who.add_argument("--reconciler", action="store_true")
    p.add_argument("--attempt", type=int, default=1)
    args = parser.parse_args(own)
    if rest and args.phase != "prepare":
        parser.error(f"{args.phase} takes no /co-review arguments")
    if args.phase != "prepare" and not record.RUN_ID_RE.match(args.run):
        parser.error(f"--run {args.run!r} is not a run ID")
    if args.phase == "save-reply":
        if args.attempt < 1:
            parser.error("--attempt counts from 1")
        # Both go into a path.
        if not re.fullmatch(r"\w[\w:%.-]*", args.child):
            parser.error(f"--child {args.child!r} is not a child ID")
        if args.reviewer and not re.fullmatch(r"\w[\w.-]*", args.reviewer):
            parser.error(f"--reviewer {args.reviewer!r} is not a reviewer name")
    if args.phase == "abort" and not args.reason.strip():
        parser.error("--reason must say why")
    if args.phase == "prepare" and args.reviewers is not None:
        try:
            args.reviewer_names = reviewer_names(args.reviewers)
        except argparse.ArgumentTypeError as exc:
            parser.error(f"--reviewers {exc}")
    args.argv = rest
    return args


def main(argv: Optional[List[str]] = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    phase = {
        "prepare": prepare,
        "launch": launch,
        "abort": abort,
        "next": next_step,
        "save-reply": save_reply,
    }[args.phase]
    try:
        try:
            phase(args)
        except OSError as exc:
            # A full disk or an unwritable folder, perhaps after pending was posted.
            stop(
                f"could not read or write a file: {exc}",
                "Report the reason and end the round. If a ROUND line was printed, "
                "run `abort` with its run ID once the file problem is fixed.",
            )
    except Done as done:
        print(json.dumps({"phase": args.phase, **done.answer}))
        return 1 if done.answer["result"] == "stop" else 0


if __name__ == "__main__":
    sys.exit(main())
