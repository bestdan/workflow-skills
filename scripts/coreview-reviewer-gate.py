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
agy needs network: run `pre` unsandboxed.

`classify <agent> --output <file> --stamps <file>` reads a finished dispatch's
captured output and prints one line:

    DISPOSITION: ran agent=<agent> verdict=PASS|FINDINGS
    DISPOSITION: ran agent=<agent> verdict=missing
    DISPOSITION: failed agent=<agent> class=auth|error reason=<text>
    DISPOSITION: pending agent=<agent> reason=<text>
    DISPOSITION: stale agent=<agent> reason=<text>

Exit 0 is ran, 1 is failed, 3 is pending or stale.

`--stamps` is the dispatch's own stamp file, `<reviewer>.<run_id>.time`. Before
the output is read, it must prove the output belongs to this dispatch:

  pending  The stamp file has no closing line yet, so the dispatch is still
           running. Wait for its own task to finish, then classify again.
  stale    The output was last written before the dispatch's opening stamp,
           so this dispatch never wrote it: it is an earlier run's leftover at
           a reused path. Never send it to the reconciler. If the dispatch has
           finished, the reviewer produced nothing for this run.

Neither is a verdict on the reviewer, so neither may be recorded as one. A
reviewer captured to `<reviewer>.<run_id>.out` cannot go stale, because no other
run writes that name; the check exists for a path that was reused anyway. The
stamps are whole seconds, so it catches only output written before the
dispatch began, not output another run wrote to a reused path after that.

A finished dispatch with no output file at all is `failed class=error
reason=no output`: its capture redirect never ran, most often because its
input lock exited 3 and the `&&` chain skipped the reviewer.

The CLI closing stamp has an optional ` exit=<code>` suffix. After the
provenance check, a nonzero code fails regardless of the captured verdict.
Historical and host-managed stamps contain only the timestamps.

For Codex stdout, only text after the last standalone `</stdin>` is review
output. A skill-load diagnostic in the review text or fresh sibling .err
capture, a first-line auth or policy error, NO INPUT, or a crash overrides
any verdict. Otherwise the last standalone REVIEW_COMPLETE line wins.
A path:line finding without a verdict is ran with verdict=missing. Other
output, including empty output, fails.

Call `classify` only after the dispatch itself has finished (its Bash call
returned, or its background task completed). A stamp file with its closing
line is the floor `classify` enforces, not a substitute for that wait. A
dispatch killed at its time bound is `timed-out`; do not classify it.

Exit 2 is a usage error, or an output or stamp file that cannot be read.
"""

import argparse
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# `classify` lives in a module of its own so that this file, with its version
# pins and probes, can change without changing how an output is read. Loaded by
# path, so it works both when this file runs as a script and when it is itself
# loaded by path.
_SPEC = importlib.util.spec_from_file_location(
    "coreview_classify", Path(__file__).resolve().parent / "coreview_classify.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_classify = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_classify)

REASON_MAX = _classify.REASON_MAX
VERDICT_RE = _classify.VERDICT_RE
ECHO_END = _classify.ECHO_END
CRASH_RE = _classify.CRASH_RE
SKILL_LOAD_RE = _classify.SKILL_LOAD_RE
AUTH_FIRST_LINE = _classify.AUTH_FIRST_LINE
CODEX_MODEL_REJECTION = _classify.CODEX_MODEL_REJECTION
FINDING_RE = _classify.FINDING_RE
URL_RE = _classify.URL_RE
_is_finding = _classify._is_finding
_first_line = _classify._first_line
_short = _classify._short
classify = _classify.classify
provenance = _classify.provenance
classify_dispatch = _classify.classify_dispatch

# The version pins. Bumping one is a deliberate act: re-validate the reviewer's
# read-only posture first (reviewers/crush.md, reviewers/grok.md say how).
CRUSH_VERSION = "crush version v0.105.0"
GROK_VERSION = "1.0.34"

# The auth probes. scripts/probe-coders.sh runs the same command for
# select-coder's availability cache.
AUTH_PROBES = {
    "agy": ["agy", "models"],
}

# Probes that prove a local CLI runs, not that anyone is logged in.
CLI_PROBES = {
    "book": ["the-book", "--version"],
}

PROBE_TIMEOUT_S = 20

TELEMETRY_GATE = Path(__file__).resolve().parent / "grok-telemetry-gate.py"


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
        help="the dispatch's own stamp file, <reviewer>.<run_id>.time",
    )
    args = ap.parse_args(argv)

    if args.cmd == "pre":
        name, reason = gate(args.agent)
        if reason is None:
            print(f"GATE: pass agent={args.agent} gate={name}")
            return 0
        print(f"GATE: skip agent={args.agent} gate={name} reason={reason}")
        return 1

    code, line = classify_dispatch(args.agent, Path(args.output), Path(args.stamps))
    print(line, file=sys.stderr if code == 2 else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
