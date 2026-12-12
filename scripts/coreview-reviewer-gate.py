#!/usr/bin/env python3
"""coreview-reviewer-gate.py — co-review's per-reviewer gate and output classifier.

Two subcommands, one per end of a reviewer dispatch.

`pre <agent>` runs the reviewer's pre-flight gate and prints one line:

    GATE: pass agent=<agent> gate=<gate>
    GATE: skip agent=<agent> gate=<gate> reason=<text>

Exit 0 is pass, 1 is skip. A skip is never fatal to the run: note the reason
and do not dispatch that reviewer. The gates:

    agy      auth probe    `agy models` exits 0. A dead token otherwise costs a
                           30s OAuth timeout on every dispatch.
    devin    auth probe    `devin auth status` exits 0. It proves login, not
                           entitlement; `classify` catches the entitlement miss.
    crush    version       `crush --version` equals CRUSH_VERSION byte for byte.
                           Its read-only posture is a denylist written against
                           one release, so another release fails open.
    grok     telemetry     scripts/grok-telemetry-gate.py exits 0, then
             + version     the second field of `grok --version` equals
                           GROK_VERSION. The build hash after it may move.
    book     cli probe     `the-book --version` exits 0. A mise shim with no
                           version set exits non-zero, and a review without the
                           Book's rules would be a plain review under its name.
    codex, copilot,        no gate. copilot's auth is caught by `classify`.
    any custom agent

The probe binaries run directly, with no `timeout` wrapper, so a missing
wrapper can never read as a failed login. Each is bounded by PROBE_TIMEOUT_S.
agy and devin need network: run `pre` unsandboxed.

`classify <agent> --output <file> --stamps <file>` reads a finished dispatch's
captured output and prints one line:

    DISPOSITION: ran agent=<agent> verdict=PASS|FINDINGS
    DISPOSITION: ran agent=<agent> verdict=missing
    DISPOSITION: failed agent=<agent> class=auth|error reason=<text>
    DISPOSITION: pending agent=<agent> reason=<text>
    DISPOSITION: stale agent=<agent> reason=<text>

Exit 0 is ran, 1 is failed, 3 is pending or stale.

`--stamps` is the dispatch's own stamp file, `<INPUT>.<run_id>.time`. Before
the output is read, it must prove the output belongs to this dispatch:

  pending  The stamp file has no closing line yet, so the dispatch is still
           running. Wait for its own task to finish, then classify again.
  stale    The output was last written before the dispatch's opening stamp,
           so this dispatch never wrote it: it is an earlier run's leftover at
           a reused path. Never send it to the reconciler. If the dispatch has
           finished, the reviewer produced nothing for this run.

Neither is a verdict on the reviewer, so neither may be recorded as one. A
reviewer captured to `<INPUT>.<run_id>.out` cannot go stale, because no other
run writes that name; the check exists for a path that was reused anyway. The
stamps are whole seconds, so it catches only output written before the
dispatch began, not output another run wrote to a reused path after that.

A finished dispatch with no output file at all is `failed class=error
reason=no output`: its capture redirect never ran, most often because its
input lock exited 3 and the `&&` chain skipped the reviewer.

When the output holds a line that is exactly
`</stdin>`, codex's echo of its prompt ends there and only what follows is
read. The rules, in order:

  1. A line that is only `REVIEW_COMPLETE: PASS` or `REVIEW_COMPLETE: FINDINGS`
     (markdown emphasis allowed) means it ran. The last such line is the
     verdict.
  2. An auth, policy or entitlement error means failed with class=auth: the
     first non-empty line matches AUTH_FIRST_LINE (copilot's policy and login
     errors, devin's unauthorized and organization-policy errors, agy's OAuth
     timeout, crush's out-of-credits) and is not itself a `path:line` finding,
     or a line that is not itself a `path:line` finding holds devin's
     `/upgrade to access this model`.
  3. Output that is exactly `NO INPUT` means failed (class=error).
  4. A crash or transport error (a Go or Rust panic, a Python traceback,
     `dial tcp`) means failed (class=error), whatever paths its trace names.
  5. A `path:line`-shaped line with no verdict means ran, verdict=missing: a
     formatting miss, so its findings still go to the reconciler.
  6. Anything else, empty output included, means failed (class=error).

Call `classify` only after the dispatch itself has finished (its Bash call
returned, or its background task completed). A stamp file with its closing
line is the floor `classify` enforces, not a substitute for that wait. A
dispatch killed at its time bound is `timed-out`; do not classify it.

Exit 2 is a usage error, or an output or stamp file that cannot be read.
"""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# The version pins. Bumping one is a deliberate act: re-validate the reviewer's
# read-only posture first (reviewers/crush.md, reviewers/grok.md say how).
CRUSH_VERSION = "crush version v0.105.0"
GROK_VERSION = "1.0.34"

# The auth probes. scripts/probe-coders.sh runs the same two commands for
# select-coder's availability cache.
AUTH_PROBES = {
    "agy": ["agy", "models"],
    "devin": ["devin", "auth", "status"],
}

# Probes that prove a local CLI runs, not that anyone is logged in.
CLI_PROBES = {
    "book": ["the-book", "--version"],
}

PROBE_TIMEOUT_S = 20
REASON_MAX = 200

TELEMETRY_GATE = Path(__file__).resolve().parent / "grok-telemetry-gate.py"

# The whole line must be the verdict, so the rubric's own bullets describing
# the two verdicts (echoed back by codex) never read as one.
VERDICT_RE = re.compile(r"^[\s*`_>#-]*REVIEW_COMPLETE:\s*(PASS|FINDINGS)[\s*`_.]*$")
# codex echoes its whole prompt, ending at this line, before its answer.
ECHO_END = "</stdin>"
# A crash or transport error with no verdict is not a review, however many
# `path:line` tokens its trace carries.
CRASH_RE = re.compile(
    r"^(panic:|goroutine |Traceback \(most recent call last\)|thread .* panicked at )"
    r"|dial tcp"
)
AUTH_FIRST_LINE = re.compile(
    r"access denied by policy"
    r"|restricted by your organization'?s policy"
    r"|^error:.*\bunauthorized\b"
    r"|^(?:\d{3}\s+)?unauthorized\W*$"
    r"|not authenticated"
    r"|not logged in"
    r"|please (sign|log) ?in"
    r"|authentication failed"
    r"|payment required"
    r"|out of credits",
    re.IGNORECASE,
)
DEVIN_ENTITLEMENT = "/upgrade to access this model"
FINDING_RE = re.compile(r"[\w./-]+\.[A-Za-z0-9]+:\d+")
# A URL's host:port is not a path:line, so URLs are dropped before matching.
URL_RE = re.compile(r"https?://\S+")


def _is_finding(line: str) -> bool:
    return bool(FINDING_RE.search(URL_RE.sub("", line)))


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return _short(line.strip())
    return ""


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= REASON_MAX else text[: REASON_MAX - 1] + "…"


def _run(argv: List[str]) -> Tuple[Optional[int], str]:
    """Run a probe; (rc, combined output). rc is None on a timeout."""
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, ""
    return done.returncode, done.stdout.decode("utf-8", "replace")


def _probe_failure(argv: List[str]) -> Optional[str]:
    """Run `argv` and return a skip reason, or None when it exits 0."""
    cmd = " ".join(argv)
    if shutil.which(argv[0]) is None:
        return f"{argv[0]} is not on PATH"
    rc, out = _run(argv)
    if rc is None:
        return f"{cmd} did not finish in {PROBE_TIMEOUT_S}s"
    if rc == 0:
        return None
    first = _first_line(out)
    return f"{cmd} exited {rc}: {first}" if first else f"{cmd} exited {rc}"


def _version_output(argv: List[str]) -> Tuple[Optional[str], str]:
    """(skip reason or None, the first output line) for a version probe."""
    if shutil.which(argv[0]) is None:
        return f"{argv[0]} is not on PATH", ""
    rc, out = _run(argv)
    cmd = " ".join(argv)
    if rc is None:
        return f"{cmd} did not finish in {PROBE_TIMEOUT_S}s", ""
    line = out.strip().splitlines()[0].strip() if out.strip() else ""
    if rc != 0:
        return (
            f"{cmd} exited {rc}: {_short(line)}" if line else f"{cmd} exited {rc}"
        ), line
    return None, line


def gate(agent: str) -> Tuple[str, Optional[str]]:
    """(gate name, skip reason or None) for one reviewer."""
    if agent in AUTH_PROBES:
        return "auth-probe", _probe_failure(AUTH_PROBES[agent])
    if agent in CLI_PROBES:
        return "cli-probe", _probe_failure(CLI_PROBES[agent])
    if agent == "crush":
        reason, line = _version_output(["crush", "--version"])
        if reason is None and line != CRUSH_VERSION:
            reason = (
                f"crush {line or '(no version)'} is not validated — re-check the "
                "tool roster against assets/crush-readonly.json, then bump "
                "CRUSH_VERSION in scripts/coreview-reviewer-gate.py"
            )
        return "version", reason
    if agent == "grok":
        rc, out = _run([sys.executable, str(TELEMETRY_GATE)])
        if rc is None:
            return (
                "telemetry",
                f"telemetry pin check did not finish in {PROBE_TIMEOUT_S}s",
            )
        if rc != 0:
            why = _first_line(out) or f"exited {rc}"
            return "telemetry", f"telemetry pin check failed: {why}"
        reason, line = _version_output(["grok", "--version"])
        fields = line.split()
        found = fields[1] if len(fields) > 1 else ""
        if reason is None and found != GROK_VERSION:
            reason = (
                f"grok {found or '(no version)'} is not validated — re-verify the "
                "telemetry pin and the tool allowlist, then bump GROK_VERSION in "
                "scripts/coreview-reviewer-gate.py"
            )
        return "telemetry+version", reason
    return "none", None


def classify(text: str) -> Tuple[bool, str]:
    """(ran, the fields after the agent) for one finished dispatch's output."""
    raw = text.splitlines()
    if ECHO_END in raw:
        raw = raw[len(raw) - raw[::-1].index(ECHO_END) :]
    lines = [line.strip() for line in raw if line.strip()]
    verdicts = [m.group(1) for m in map(VERDICT_RE.match, lines) if m]
    if verdicts:
        return True, f"verdict={verdicts[-1]}"
    first = lines[0] if lines else ""
    if AUTH_FIRST_LINE.search(first) and not _is_finding(first):
        return False, f"class=auth reason={_short(first)}"
    if any(DEVIN_ENTITLEMENT in line and not _is_finding(line) for line in lines):
        return False, f"class=auth reason=model not entitled: {DEVIN_ENTITLEMENT}"
    if lines == ["NO INPUT"]:
        return False, "class=error reason=NO INPUT"
    crash = next((line for line in lines if CRASH_RE.search(line)), None)
    if crash is not None:
        return False, f"class=error reason=crashed: {_short(crash)}"
    if any(_is_finding(line) for line in lines):
        return True, "verdict=missing"
    if not lines:
        return False, "class=error reason=empty output"
    return False, "class=error reason=no REVIEW_COMPLETE line and no findings"


def provenance(stamps: str, output: Path) -> Optional[Tuple[str, str]]:
    """(disposition, reason) when the output is not this dispatch's, else None.

    `stamps` is the stamp file's text: the opening `date +%s` line, then the
    closing one once the dispatch has ended. Raises ValueError when the
    opening or closing line is not an integer, and FileNotFoundError when a
    finished dispatch left no output file.
    """
    lines = [line.strip() for line in stamps.splitlines() if line.strip()]
    if not lines:
        raise ValueError("stamp file is empty")
    start = int(lines[0])
    if len(lines) < 2:
        # Checked before the output exists: a reviewer still waiting on the
        # input lock has not opened its capture file yet.
        return (
            "pending",
            "the dispatch has not written its closing stamp; "
            "wait for its own task to finish",
        )
    int(lines[1])
    written = int(output.stat().st_mtime)
    if written < start:
        return (
            "stale",
            f"output last written at {written}, before this dispatch began at "
            f"{start}; it is an earlier run's leftover",
        )
    return None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pre = sub.add_parser("pre", help="run a reviewer's pre-flight gate")
    pre.add_argument("agent")
    cls = sub.add_parser("classify", help="classify a finished dispatch's output")
    cls.add_argument("agent")
    cls.add_argument("--output", required=True, help="the captured output file")
    cls.add_argument(
        "--stamps",
        required=True,
        help="the dispatch's own stamp file, <INPUT>.<run_id>.time",
    )
    args = ap.parse_args(argv)

    if args.cmd == "pre":
        name, reason = gate(args.agent)
        if reason is None:
            print(f"GATE: pass agent={args.agent} gate={name}")
            return 0
        print(f"GATE: skip agent={args.agent} gate={name} reason={reason}")
        return 1

    try:
        stamps = Path(args.stamps).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"coreview-reviewer-gate: cannot read stamps: {exc}", file=sys.stderr)
        return 2
    output = Path(args.output)
    try:
        not_ours = provenance(stamps, output)
    except ValueError as exc:
        print(f"coreview-reviewer-gate: bad stamp file: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError:
        print(
            f"DISPOSITION: failed agent={args.agent} class=error reason=no output: "
            "the dispatch finished without creating its capture file"
        )
        return 1
    except OSError as exc:
        print(f"coreview-reviewer-gate: cannot read output: {exc}", file=sys.stderr)
        return 2
    if not_ours is not None:
        state, reason = not_ours
        print(f"DISPOSITION: {state} agent={args.agent} reason={reason}")
        return 3
    try:
        text = output.read_bytes().decode("utf-8", "replace")
    except OSError as exc:
        print(f"coreview-reviewer-gate: cannot read output: {exc}", file=sys.stderr)
        return 2
    ran, fields = classify(text)
    print(f"DISPOSITION: {'ran' if ran else 'failed'} agent={args.agent} {fields}")
    return 0 if ran else 1


if __name__ == "__main__":
    sys.exit(main())
