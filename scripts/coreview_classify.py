"""coreview_classify.py — decides what a finished reviewer dispatch's output says.

The `classify` half of coreview-reviewer-gate.py, which is its command line and
documents the contract: the dispositions, the stamps and the exit codes.
co-review-trial/grade.py loads this file for VERDICT_RE and _is_finding.

It is separate because the repo-access trial freezes how an output is read,
while the gate's version pins and probes change with ordinary reviewer
upgrades. Keep anything that decides a disposition here. Besides that it holds
only the small text helpers the gate shares.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

REASON_MAX = 200

# The whole line must be the verdict, so the rubric's own bullets describing
# the two verdicts (echoed back by codex) never read as one.
VERDICT_RE = re.compile(r"^[\s*`_>#-]*REVIEW_COMPLETE:\s*(PASS|FINDINGS)[\s*`_.]*$")
# codex echoes its whole prompt, ending at this line, before its answer.
ECHO_END = "</stdin>"
# Match diagnostic prefixes so a finding can quote an error in its prose.
CRASH_RE = re.compile(
    r"^(panic:|goroutine |Traceback \(most recent call last\)|thread .* panicked at "
    r"|(?:Error:\s*)?dial tcp )"
)
SKILL_LOAD_RE = re.compile(
    r"^(?:⚠\s*)?(?:(?:error|warning):\s*|\d{4}-\d{2}-\d{2}T\S+\s+"
    r"(?:ERROR|WARN)\s+[\w:]+:\s*)?(?:failed to load (?:\d+ )?skills?\b|"
    r"\d+ skills? failed to load\b)",
    re.IGNORECASE,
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
# Match the terminal CLI diagnostic, excluding transport fallback warnings.
CODEX_MODEL_REJECTION = re.compile(
    r"^ERROR: unexpected status 404 Not Found:\s*"
    r"The model `[^\s`]+` does not exist or you do not have\s+access to it\.",
    re.MULTILINE,
)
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


def classify(text: str, stderr: str = "") -> Tuple[bool, str]:
    """(ran, the fields after the agent) for one finished dispatch's output."""
    raw = text.splitlines()
    if ECHO_END in raw:
        raw = raw[len(raw) - raw[::-1].index(ECHO_END) :]
    lines = [line.strip() for line in raw if line.strip()]
    if any(SKILL_LOAD_RE.match(line.strip()) for line in stderr.splitlines() + lines):
        return False, "class=error reason=startup failed: failed to load skill"
    first = lines[0] if lines else ""
    if AUTH_FIRST_LINE.search(first) and not _is_finding(first):
        return False, f"class=auth reason={_short(first)}"
    if lines == ["NO INPUT"]:
        return False, "class=error reason=NO INPUT"
    crash = next((line for line in lines if CRASH_RE.search(line)), None)
    if crash is not None:
        return False, f"class=error reason=crashed: {_short(crash)}"
    verdicts = [m.group(1) for m in map(VERDICT_RE.match, lines) if m]
    if verdicts:
        return True, f"verdict={verdicts[-1]}"
    if any(_is_finding(line) for line in lines):
        return True, "verdict=missing"
    if not lines:
        return False, "class=error reason=empty output"
    return False, "class=error reason=no REVIEW_COMPLETE line and no findings"


def provenance(stamps: List[str], output: Path) -> Optional[Tuple[str, str]]:
    """(disposition, reason) when the output is not this dispatch's, else None.

    `stamps` contains the opening epoch, then the closing epoch with an
    optional exit status. Raises ValueError when the
    opening or closing line is not an integer, and FileNotFoundError when a
    finished dispatch left no output file.
    """
    if not stamps:
        raise ValueError("stamp file is empty")
    start = int(stamps[0])
    if len(stamps) < 2:
        # Checked before the output exists: a reviewer still waiting on the
        # input lock has not opened its capture file yet.
        return (
            "pending",
            "the dispatch has not written its closing stamp; "
            "wait for its own task to finish",
        )
    int(stamps[1].partition(" exit=")[0])
    written = int(output.stat().st_mtime)
    if written < start:
        return (
            "stale",
            f"output last written at {written}, before this dispatch began at "
            f"{start}; it is an earlier run's leftover",
        )
    return None


def classify_dispatch(agent: str, output: Path, stamps: Path) -> Tuple[int, str]:
    """(exit code, line) for one dispatch, from its capture and stamp files.

    The line is the `DISPOSITION:` line, or the stderr message on exit 2.
    """
    try:
        stamp_text = stamps.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return 2, f"coreview-reviewer-gate: cannot read stamps: {exc}"
    stamp_lines = [line.strip() for line in stamp_text.splitlines() if line.strip()]
    try:
        closing = stamp_lines[1] if len(stamp_lines) >= 2 else ""
        _, has_status, status = closing.partition(" exit=")
        exit_code = int(status) if has_status else 0
        not_ours = provenance(stamp_lines, output)
    except ValueError as exc:
        return 2, f"coreview-reviewer-gate: bad stamp file: {exc}"
    except FileNotFoundError:
        return 1, (
            f"DISPOSITION: failed agent={agent} class=error reason=no output: "
            "the dispatch finished without creating its capture file"
        )
    except OSError as exc:
        return 2, f"coreview-reviewer-gate: cannot read output: {exc}"
    if not_ours is not None:
        state, reason = not_ours
        return 3, f"DISPOSITION: {state} agent={agent} reason={reason}"
    stderr = ""
    try:
        text = output.read_bytes().decode("utf-8", "replace") if not exit_code else ""
        err = output.with_suffix(".err")
        if (
            (not exit_code or agent == "codex")
            and err.is_file()
            and int(err.stat().st_mtime) >= int(stamp_lines[0])
        ):
            stderr = err.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        # A nonzero exit already establishes failure. The optional diagnostic
        # can refine its reason when readable.
        if not exit_code:
            return 2, f"coreview-reviewer-gate: cannot read output: {exc}"
    if exit_code:
        ran = False
        if agent == "codex" and CODEX_MODEL_REJECTION.search(stderr):
            fields = "class=error reason=pinned model unservable"
        else:
            fields = f"class=error reason=dispatch exited {exit_code}"
    else:
        ran, fields = classify(text, stderr)
    line = f"DISPOSITION: {'ran' if ran else 'failed'} agent={agent} {fields}"
    return (0 if ran else 1), line
