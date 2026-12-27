#!/usr/bin/env python3
"""Count co-review rounds, and what each cost in shell commands, from transcripts.

This is the measure in section 7 of
dev_docs/designs/2026-12-25-co-review-round-driver.md. Run it over the same
length of time before and after a driver phase ships, and compare.

Usage:
  co-review-round-counter.py --since 2026-12-19 --until 2026-12-25 [--json]
      [--projects <dir>] [--jobs <n>]

Both dates are UTC days and both are included. A round belongs to the day in
its run ID, so pick an --until whose last rounds have had time to finish.

It reads Claude Code transcripts (~/.claude/projects/**/*.jsonl) and prints
counts only: no command text, path, repo name or run ID. It never opens the
co-review ledger or the saved run inputs. Rounds led by Codex leave no Claude
Code transcript, so they are not counted.

What each count means:

started     A run ID that `co-review-record-inputs.py init` reported as
            initialised, or that `co-review-round.py prepare` returned. When the
            transcript holds no such line (the output was discarded or too long
            to keep), an `init` that ran without error and names one run ID
            counts, and so does a `finish` whose success line is visible.
completed   A started round that reached the ledger: `finish` printed its
            success line in either form, or the driver's `record` or `close`
            returned `ok`. `record` runs `finish --record-only`, so both periods
            use one test. A `finish` whose output was discarded does not count,
            because nothing shows that it worked.
abandoned   Every other started round.
window      The transcript has no marker for where a round begins, so it is
            inferred. Going back from the start, it opens at the earliest step-1
            command (config, arguments, PR guard `prepare`, pre-flight, `mint`)
            that comes after the previous round's end and is not cut off by more
            than OPENING_GAP unrelated Bash calls. It ends at the round's own
            last closing step, or the last call whose command or output names
            its run ID. In a transcript that picks up a round begun elsewhere,
            the start is the resumed `init` or the first driver phase that
            names the run.
co-review   A Bash call in the window that names one of the plugin's co-review
            scripts, a saved input or config file, or a co-review skill file.
            Several scripts in one call are one command. Refused and failed
            calls count, because the agent typed them.
launch      A co-review command that starts a CLI reviewer. Reported apart and
            left out of the per-round median.
push        The `git push` calls in the window after the start, up to the first
            that ran without error. A push after the round's last closing step
            is outside the window and is not counted. The command the PR guard
            prints, which leases the branch's full ref, is itself a closing step.
refused     A co-review command, push or `prepare` command that the harness or a
            hook stopped before it ran. Other refused calls in the window, such
            as a test run, are left out: the driver cannot remove them. A command
            that ran and failed is not a refusal.
prepare     A refused call at or before the start that does what `prepare` does:
            reads the config, saves the PR details or the diff, runs the PR
            guard's `prepare` or the pre-flights, or mints or starts the run.
            A refused `pending` status post counts wherever it falls.
trial       A co-review command that names no co-review script or file except
            those of the repo-access trial, which ended on 2026-12-25. The
            median is printed with and without them.

A transcript deleted while the counter runs is skipped, and the report says how many.

A resumed or forked session copies its history into a new transcript, so calls
are counted once by tool-use ID.

Exit 0 on success, 1 when the range holds no started round, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import mmap
import os
import re
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple

RUN_ID = r"\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z-[0-9a-f]{4}"
RUN_ID_RE = re.compile(RUN_ID)

TRIAL_RE = re.compile(r"co-review-trial[\w-]*|co_review_trial\w*")
NAMED_RE = re.compile(
    r"co-review-[\w-]+\.py|co_review_\w+\.py|coreview[-_][\w-]+\.(?:py|sh)"
    r"|(?:await-pr-review|pr-fix-guard|tree-drift-guard|land-pr-shadow)\.sh"
    r"|(?:pr-complexity|diff-anchor-check|grok-telemetry-gate)\.py"
    r"|co-review-input\b|\.co-review\.yml|skills/co-review/"
)
# The scripts are often held in a shell variable, so a subcommand is matched on
# its own, and only inside a command that names the script somewhere.
INIT_RE = re.compile(r"\binit\s+(?:\\\n\s*)?--|record-inputs\.py[\"']?\s+init\b")
MINT_RE = re.compile(r"\bmint\b")
FINISH_RE = re.compile(r"\bfinish\s+(?:\\\n\s*)?--")
DRIVER = "co-review-round.py"
DRIVER_RE = re.compile(
    r"(?:co-review-round\.py|\$\{?\w+\}?)[\"']?\s+(?:\\\n\s*)?"
    r"(prepare|launch|collect|record|fix-check|push|post|close|abort|next|save-reply)\b"
)
DRIVER_CLOSING = {"record", "fix-check", "push", "post", "close", "abort"}

STEP_ONE_RE = re.compile(
    r"coreview-config-dir\.sh|co-review-args\.py"
    r"|coreview-preflight\.sh|preflight-(?:cwd|freshness|conflict)\.sh"
)
GUARD_PREPARE_RE = re.compile(r"--phase[ =]prepare\b|\bprepare\b")
GH_PREPARE_RE = re.compile(r"\bgh pr diff\b|\bgh pr view\b[^\n]*headRefOid")
CLOSING_RE = re.compile(r"co-review-(?:stamp|carry|evidence)\.py|land-pr-shadow\.sh")
# `push` as git's own subcommand, after its global options: not `git stash push`,
# and not the word in a commit message. Each option must match in one way only, or
# a long option list takes exponential time.
PUSH_RE = re.compile(
    r"\bgit(?:\s+(?:-[Cc]\s+(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'])+"
    r"|-(?![Cc]\s)[\w-]+(?:=\S+)?))*\s+push\b"
)
# The push that `coreview-pr-guard.py push` prints. The driver's `push` phase hands
# it back, so it follows a closing step and may be a round's last.
GUARD_PUSH_RE = re.compile(r"--force-with-lease=['\"]?refs/heads/")
# coreview-dispatch.py's rendered line stamps <reviewer>.<run>.time and captures
# to .out beside it; codex with repo access runs through its own script.
LAUNCH_RE = re.compile(
    r"date \+%s >+ [^\n;]*\.time[\"']?\s*;.*?>\s*[^\n;]*\.out[\"']? 2>", re.S
)

STARTED_LINE = re.compile(rf"^INPUTS: initialised ({RUN_ID})", re.M)
RESUMED_LINE = re.compile(rf"^INPUTS: resumed ({RUN_ID})", re.M)
# `build` prints the same words with a summary after the ID, and records nothing.
DONE_LINE = re.compile(
    rf"^(?:INPUTS: built ({RUN_ID})[ \t]*$|EVIDENCE: \S*?({RUN_ID})\.evidence\.json)",
    re.M,
)
INPUT_ERROR_RE = re.compile(r"^co-review-record-inputs(?:\.py)?: ", re.M)
DRIVER_OK_RE = re.compile(r'"result":\s*"ok"')
DRIVER_RUN_RE = re.compile(rf'"run_id":\s*"({RUN_ID})"')

REFUSAL_PREFIXES = (
    ("PreToolUse:Bash hook", "hook"),
    ("Permission for this", "auto mode or permission rule"),
    ("This session is isolated in the worktree", "worktree isolation"),
)
MARKERS = (
    b"INPUTS: initialised",
    b"INPUTS: built",
    b"EVIDENCE:",
    b"co-review-record-inputs",
    b"co-review-round.py",
)
OPENING_GAP = 10


class Call(NamedTuple):
    """One Bash call and what its result said."""

    tool_id: str
    command: str
    text: str
    is_error: bool
    refusal: str  # "" when it was allowed to run


class Tally(NamedTuple):
    """What one call adds to its round. Holds no text, so it can leave a worker."""

    co_review: bool
    trial_only: bool
    launch: bool
    push: bool
    prepare: bool
    refusal: str


class FileResult(NamedTuple):
    started: set[str]
    completed: set[str]
    calls: dict[str, dict[str, Tally]]  # run ID -> tool-use ID -> tally
    bad_lines: int
    gone: bool = False  # the transcript was deleted before it was read


def result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )
    return ""


def refusal_source(record: dict[str, Any], text: str, is_error: bool) -> str:
    """Name what refused the call, or "" when it ran."""
    if not is_error:
        return ""
    for prefix, source in REFUSAL_PREFIXES:
        if text.startswith(prefix):
            return source
    decision = record.get("permissionDecision")
    if isinstance(decision, dict) and decision.get("decision") == "reject":
        return "other"
    return ""


def read_calls(path: Path) -> tuple[list[Call], int]:
    """Every Bash call in one transcript, in order, joined to its result."""
    commands: dict[str, str] = {}
    results: dict[str, tuple[str, bool, str]] = {}
    bad = 0
    with path.open("rb") as handle:
        for line in handle:
            if b'"tool_use"' not in line and b'"tool_result"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                bad += 1
                continue
            message = record.get("message") if isinstance(record, dict) else None
            blocks = message.get("content") if isinstance(message, dict) else None
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("name") == "Bash":
                    tool_input = block.get("input")
                    if isinstance(tool_input, dict):
                        commands.setdefault(
                            str(block.get("id")), str(tool_input.get("command", ""))
                        )
                elif block.get("type") == "tool_result":
                    text = result_text(block.get("content"))
                    is_error = block.get("is_error") is True
                    results.setdefault(
                        str(block.get("tool_use_id")),
                        (text, is_error, refusal_source(record, text, is_error)),
                    )
    calls = []
    for tool_id, command in commands.items():
        # With no result, nothing shows that the call ran, so it is no success.
        text, is_error, refusal = results.get(tool_id, ("", True, ""))
        calls.append(
            Call(
                tool_id=tool_id,
                command=command,
                text=text,
                is_error=is_error,
                refusal=refusal,
            )
        )
    return calls, bad


def driver_phases(call: Call) -> set[str]:
    if DRIVER not in call.command:
        return set()
    return set(DRIVER_RE.findall(call.command))


def started_runs(call: Call) -> list[str]:
    if call.refusal:
        return []
    if "prepare" in driver_phases(call):
        # `prepare` may only have asked a question, which starts nothing.
        return (
            RUN_ID_RE.findall(call.text)[-1:] if DRIVER_OK_RE.search(call.text) else []
        )
    # A saved shell script can hold the call, so the printed line is enough.
    printed = STARTED_LINE.findall(call.text)
    if printed:
        return printed
    named = set(RUN_ID_RE.findall(call.command))
    if (
        "co-review-record-inputs" in call.command
        and INIT_RE.search(call.command)
        and len(named) == 1
        and not call.is_error
        and not INPUT_ERROR_RE.search(call.text)
        and not RESUMED_LINE.search(call.text)
    ):
        return list(named)
    return sorted(completed_runs(call))


def completed_runs(call: Call) -> set[str]:
    done = {a or b for a, b in DONE_LINE.findall(call.text)}
    if driver_phases(call) & {"record", "close"} and DRIVER_OK_RE.search(call.text):
        # The reply names the run when a shell variable held it.
        done.update(
            RUN_ID_RE.findall(call.command) or RUN_ID_RE.findall(call.text)[-1:]
        )
    return done


def is_step_one(call: Call) -> bool:
    command = call.command
    return bool(
        STEP_ONE_RE.search(command)
        or "prepare" in driver_phases(call)
        or ("coreview-pr-guard" in command and GUARD_PREPARE_RE.search(command))
        or ("co-review-record-inputs" in command and MINT_RE.search(command))
    )


def is_closing(call: Call) -> bool:
    command = call.command
    return bool(
        CLOSING_RE.search(command)
        or (PUSH_RE.search(command) and GUARD_PUSH_RE.search(command))
        or driver_phases(call) & DRIVER_CLOSING
        or ("co-review-status.py" in command and not posts_pending(call))
        or ("co-review-record-inputs" in command and FINISH_RE.search(command))
        or completed_runs(call)
    )


def does_prepare_work(call: Call) -> bool:
    command = call.command
    return bool(
        is_step_one(call)
        or ".co-review.yml" in command
        or ("co-review-record-inputs" in command and INIT_RE.search(command))
        or GH_PREPARE_RE.search(command)
    )


def related(call: Call) -> bool:
    return bool(NAMED_RE.search(call.command) or GH_PREPARE_RE.search(call.command))


def posts_pending(call: Call) -> bool:
    return "co-review-status.py" in call.command and "pending" in call.command


def tally(call: Call, before_start: bool, push: bool) -> Tally:
    co_review = bool(NAMED_RE.search(call.command))
    launch = bool(
        co_review
        and (LAUNCH_RE.search(call.command) or "codex-access.py run" in call.command)
    )
    return Tally(
        co_review=co_review,
        trial_only=co_review and not NAMED_RE.search(TRIAL_RE.sub("", call.command)),
        launch=launch,
        push=push,
        prepare=(before_start and does_prepare_work(call)) or posts_pending(call),
        refusal=call.refusal,
    )


def window(
    calls: list[Call], starts: list[tuple[int, str]], position: int
) -> tuple[int, int]:
    """The first and last index of the round at `starts[position]`."""

    def last_touch(low: int, high: int, run: str) -> int:
        """The round's last closing step or mention in (low, high), else low."""
        for index in range(high - 1, low, -1):
            call = calls[index]
            if is_closing(call) or run in call.command or run in call.text:
                return index
        return low

    start, run = starts[position]
    floor = -1
    if position:
        before, previous = starts[position - 1]
        floor = last_touch(before, start, previous)
    first = start
    gap = 0
    for index in range(start - 1, floor, -1):
        if is_step_one(calls[index]):
            first = index
        if related(calls[index]):
            gap = 0
        else:
            gap += 1
            if gap > OPENING_GAP:
                break
    ceiling = starts[position + 1][0] if position + 1 < len(starts) else len(calls)
    return first, last_touch(start, ceiling, run)


def count_file(path: Path) -> FileResult:
    try:
        return count_transcript(path)
    except FileNotFoundError:
        return FileResult(set(), set(), {}, bad_lines=0, gone=True)


def count_transcript(path: Path) -> FileResult:
    empty = FileResult(started=set(), completed=set(), calls={}, bad_lines=0)
    if path.stat().st_size == 0:
        return empty
    # Most transcripts hold no round, and searching bytes is far cheaper than
    # parsing them.
    with path.open("rb") as handle:
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
            if all(data.find(marker) < 0 for marker in MARKERS):
                return empty

    calls, bad = read_calls(path)
    starts: list[tuple[int, str]] = []
    started: set[str] = set()
    completed: set[str] = set()
    seen: set[str] = set()
    for index, call in enumerate(calls):
        begun = started_runs(call)
        started.update(begun)
        # A session that picks a round up names it in a driver phase, and that call
        # opens the round here even if it was refused.
        phases = driver_phases(call)
        named = RUN_ID_RE.findall(call.command) if phases else []
        if "next" in phases and not named:
            # `next --pr` names the run it found only in its answer.
            named = DRIVER_RUN_RE.findall(call.text) if "--pr" in call.command else []
            named = named if len(named) == 1 else []
        for run in [*begun, *RESUMED_LINE.findall(call.text), *named]:
            if run not in seen:
                seen.add(run)
                starts.append((index, run))
        completed |= completed_runs(call)

    rounds: dict[str, dict[str, Tally]] = {}
    for position, (start, run) in enumerate(starts):
        first, last = window(calls, starts, position)
        members: dict[str, Tally] = {}
        pushed = False
        for index in range(first, last + 1):
            call = calls[index]
            push = index > start and not pushed and bool(PUSH_RE.search(call.command))
            pushed = pushed or (push and not call.is_error)
            entry = tally(call, before_start=index <= start, push=push)
            if entry.co_review or entry.push or entry.prepare:
                members[call.tool_id] = entry
        rounds[run] = members
    return FileResult(started=started, completed=completed, calls=rounds, bad_lines=bad)


def percentile(values: list[int], share: float) -> int:
    """Nearest-rank percentile, so the answer is a count some round had."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def spread(values: list[int]) -> dict[str, float]:
    return {"median": statistics.median(values), "p90": percentile(values, 0.9)}


def summarise(results: list[FileResult], since: str, until: str) -> dict[str, Any]:
    started: set[str] = set()
    completed: set[str] = set()
    rounds: dict[str, dict[str, Tally]] = {}
    owner: dict[str, str] = {}  # tool-use ID -> the round that has it
    for result in results:
        started |= result.started
        completed |= result.completed
        for run, calls in result.calls.items():
            kept = rounds.setdefault(run, {})
            for tool_id, entry in calls.items():
                if owner.setdefault(tool_id, run) == run:
                    kept[tool_id] = entry

    in_range = sorted(run for run in started if since <= run[:10] <= until)
    if not in_range:
        return {"rounds": {"started": 0}}

    commands: list[int] = []
    without_trial: list[int] = []
    launches: list[int] = []
    sources: dict[str, int] = {}
    refused = prepare_refused = rounds_refused = rounds_prepare_refused = 0
    for run in in_range:
        entries = list(rounds.get(run, {}).values())
        typed = [e for e in entries if (e.co_review or e.push) and not e.launch]
        commands.append(len(typed))
        without_trial.append(sum(e.push or not e.trial_only for e in typed))
        launches.append(sum(e.launch for e in entries))
        stopped = [e for e in entries if e.refusal]
        for entry in stopped:
            sources[entry.refusal] = sources.get(entry.refusal, 0) + 1
        in_prepare = sum(e.prepare for e in stopped)
        refused += len(stopped)
        prepare_refused += in_prepare
        rounds_refused += bool(stopped)
        rounds_prepare_refused += bool(in_prepare)

    total = len(in_range)
    done = len(completed.intersection(in_range))
    return {
        "since": since,
        "until": until,
        "rounds": {"started": total, "completed": done, "abandoned": total - done},
        "commands_per_round": spread(commands),
        "commands_per_round_without_trial": spread(without_trial),
        "cli_launches": {
            "total": sum(launches),
            "rounds_with_one": sum(bool(n) for n in launches),
        },
        "refused": {
            "commands": refused,
            "by_source": dict(sorted(sources.items())),
            "rounds": rounds_refused,
            "share_of_rounds": round(rounds_refused / total, 4),
        },
        "refused_prepare": {
            "commands": prepare_refused,
            "per_round": round(prepare_refused / total, 4),
            "rounds": rounds_prepare_refused,
        },
        "unreadable_lines": sum(result.bad_lines for result in results),
        "transcripts_gone": sum(result.gone for result in results),
    }


def render(summary: dict[str, Any]) -> str:
    rounds = summary["rounds"]
    commands = summary["commands_per_round"]
    bare = summary["commands_per_round_without_trial"]
    launches = summary["cli_launches"]
    refused = summary["refused"]
    prepare = summary["refused_prepare"]
    sources = ", ".join(f"{n} {name}" for name, n in refused["by_source"].items())
    return "\n".join(
        [
            f"Rounds started {summary['since']} to {summary['until']} (UTC): "
            f"{rounds['started']} ({rounds['completed']} completed, "
            f"{rounds['abandoned']} abandoned)",
            "Refused commands doing prepare's work: "
            f"{prepare['commands']}, or {prepare['per_round']:.2f} per round, "
            f"in {prepare['rounds']} rounds",
            "Co-review commands plus the push, per round: "
            f"median {commands['median']:g}, 90th percentile {commands['p90']}",
            "  without repo-access trial commands: "
            f"median {bare['median']:g}, 90th percentile {bare['p90']}",
            f"CLI reviewer launches, counted apart: {launches['total']}, "
            f"in {launches['rounds_with_one']} rounds",
            f"Rounds with a refusal: {refused['rounds']} "
            f"({refused['share_of_rounds']:.0%}), {refused['commands']} refused "
            f"commands" + (f" ({sources})" if sources else ""),
            f"Transcript lines that could not be read: {summary['unreadable_lines']}",
            f"Transcripts deleted before they were read: {summary['transcripts_gone']}",
        ]
    )


def transcripts(projects: Path, since: str) -> list[Path]:
    """Transcripts touched since the range began, largest first."""
    floor = dt.datetime.fromisoformat(since).replace(tzinfo=dt.timezone.utc).timestamp()
    found = []
    for path in projects.rglob("*.jsonl"):
        try:
            stat = path.stat()
        except FileNotFoundError:
            # Listed, so `count_file` can say that it went.
            found.append((0, path))
            continue
        if stat.st_mtime >= floor:
            found.append((stat.st_size, path))
    return [path for _, path in sorted(found, reverse=True)]


def day(value: str) -> str:
    return dt.date.fromisoformat(value).isoformat()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Count co-review rounds and their shell commands."
    )
    parser.add_argument("--since", type=day, required=True, help="first UTC day")
    parser.add_argument("--until", type=day, required=True, help="last UTC day")
    parser.add_argument(
        "--projects", type=Path, default=Path.home() / ".claude" / "projects"
    )
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.until < args.since:
        parser.error("--until is before --since")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")

    paths = transcripts(args.projects, args.since)
    if args.jobs == 1:
        results = [count_file(path) for path in paths]
    else:
        with ProcessPoolExecutor(args.jobs) as pool:
            results = list(pool.map(count_file, paths, chunksize=8))
    summary = summarise(results, args.since, args.until)
    if not summary["rounds"]["started"]:
        print(
            f"co-review-round-counter: no round started in {args.since} to "
            f"{args.until} in {len(paths)} transcripts",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(summary, indent=2) if args.json else render(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
