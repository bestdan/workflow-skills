#!/usr/bin/env python3
"""Make sure select-coder's availability cache exists before anything reads it.

select-coder caches what `scripts/probe-coders.sh` found under `availability:`
in `dev_docs/orchestrate-coders/.coders.yml`. That file is git-ignored and lives
in the checkout, so a linked worktree, where every /deliver-task run works,
never has it. This script is the one place the probe-or-trust decision is made,
so a reader cannot take a missing cache for missing config and skip the probe.

    coder-availability.py [--refresh] [--non-interactive] [--max-age-days N]
                          [--root DIR] [--probe PATH] [--today YYYY-MM-DD]

Decision, in order:

1. `--refresh`                       -> probe (reason=refresh)
2. no file, or no `availability:`    -> probe (reason=absent)
3. block unreadable: no `probed_at`, or a backend key missing or written as a
   scalar (the pre-probe-coders.sh shape `codex: available`)
                                     -> probe (reason=malformed)
4. `probed_at` older than N days and not `--non-interactive`
                                     -> probe (reason=stale)
5. otherwise                         -> trust it (cached)

`--non-interactive` skips only the age test, matching the skill's rule that an
unattended run never re-probes a present block on age alone.

A probe replaces the `availability:` block in place, keeping every other key
(`default_coder:`, `coders:`, `data_policy:`), and writes the file atomically.
`opus.models` comes back `[]`: the session's model list is not visible to a
shell, so the caller fills it in, as before.

On exit 0 or 1, prints exactly one line on stdout:

    CODER_AVAILABILITY: cached path="<p>" probed_at=<date>          exit 0
    CODER_AVAILABILITY: probed reason=<r> path="<p>" probed_at=<date> exit 0
    CODER_AVAILABILITY: error reason=<r> path="<p>"                 exit 1

Exit 2 on a usage error or when not run inside a git checkout, with no
stdout line; callers treat that as `error`.
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CACHE_REL = Path("dev_docs") / "orchestrate-coders" / ".coders.yml"
_EXCLUDE_LINE = "dev_docs/orchestrate-coders/"
BACKENDS = ("opus", "codex", "agy", "devin")
DEFAULT_MAX_AGE_DAYS = 30
DEFAULT_PROBE = Path(__file__).resolve().parents[3] / "scripts" / "probe-coders.sh"

# Any top-level `availability:` line, inline value or not: an inline value
# (`availability: {}`) has no children, so it is classed malformed and replaced.
_TOP_KEY = re.compile(r"^availability:(.*)$")
_PROBED_AT = re.compile(r"^  probed_at:\s*(\d{4}-\d{2}-\d{2})\s*(#.*)?$")


def _is_top_level(line: str) -> bool:
    """A line that starts a new top-level key (not indented, not a comment)."""
    return bool(line) and not line[0].isspace() and not line.startswith("#")


def find_block(lines: list[str]) -> tuple[int, int] | None:
    """Return [start, end) of the `availability:` block, or None."""
    for i, line in enumerate(lines):
        if _TOP_KEY.match(line):
            end = i + 1
            while end < len(lines) and not _is_top_level(lines[end]):
                end += 1
            # Blank lines and column-0 comments before the next key belong to
            # that key, not to this block, so a rewrite keeps them.
            while end > i + 1 and (
                not lines[end - 1].strip() or lines[end - 1].startswith("#")
            ):
                end -= 1
            return i, end
    return None


def block_state(
    block: list[str],
) -> tuple[str, datetime.date | None]:
    """Classify a block as ok or malformed, and return its probe date."""
    probed_at = None
    for line in block:
        m = _PROBED_AT.match(line)
        if m:
            try:
                probed_at = datetime.date.fromisoformat(m.group(1))
            except ValueError:
                return "malformed", None
    if probed_at is None:
        return "malformed", None
    for name in BACKENDS:
        key = re.compile(rf"^  {name}:(.*)$")
        values = [m.group(1) for line in block if (m := key.match(line))]
        if not values:
            return "malformed", probed_at
        # A mapping key carries nothing after the colon but a comment.
        if values[0].split("#", 1)[0].strip():
            return "malformed", probed_at
    return "ok", probed_at


def decide(
    text: str | None,
    *,
    refresh: bool,
    non_interactive: bool,
    max_age_days: int,
    today: datetime.date,
) -> tuple[str, datetime.date | None]:
    """Return (reason, probed_at); reason is 'cached' or why to probe."""
    if refresh:
        return "refresh", None
    if text is None:
        return "absent", None
    lines = text.splitlines()
    span = find_block(lines)
    if span is None:
        return "absent", None
    state, probed_at = block_state(lines[span[0] + 1 : span[1]])
    if state != "ok":
        return "malformed", probed_at
    assert probed_at is not None
    if not non_interactive and (today - probed_at).days > max_age_days:
        return "stale", probed_at
    return "cached", probed_at


def merge(text: str | None, new_block: str) -> str:
    """Put `new_block` in place of the existing availability block."""
    new_lines = new_block.rstrip("\n").splitlines()
    if not text:
        return "\n".join(new_lines) + "\n"
    lines = text.splitlines()
    span = find_block(lines)
    if span is None:
        while lines and not lines[-1].strip():
            lines.pop()
        merged = lines + [""] + new_lines if lines else new_lines
    else:
        merged = lines[: span[0]] + new_lines + lines[span[1] :]
    return "\n".join(merged) + "\n"


def run_probe(probe: Path) -> str | None:
    """Run the probe; return its availability block or None on failure."""
    try:
        proc = subprocess.run(
            ["bash", str(probe)],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _probe_failed(f"{probe}: {exc}")
        return None
    out = proc.stdout
    if proc.returncode != 0:
        last = (proc.stderr.strip().splitlines() or [""])[-1]
        _probe_failed(f"{probe} exited {proc.returncode}: {last}")
        return None
    if not out.startswith("availability:"):
        _probe_failed(f"{probe} printed no availability: block")
        return None
    # A block missing a backend, or in the legacy scalar shape, must not
    # replace a good one: validate before writing.
    if block_state(out.splitlines()[1:])[0] != "ok":
        _probe_failed(f"{probe} output failed validation")
        return None
    return out


def _probe_failed(detail: str) -> None:
    print(f"coder-availability: probe failed: {detail}", file=sys.stderr)


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".coders.yml.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def ensure_excluded(root: Path) -> None:
    """Keep the cache out of git. Best effort: a failure is only a warning."""
    rel = str(CACHE_REL)
    if _git(root, "check-ignore", "-q", rel).returncode == 0:
        return
    # info/exclude is read from the common dir, never a linked worktree's own.
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode != 0:
        print("coder-availability: could not locate .git to exclude", file=sys.stderr)
        return
    exclude = Path(common.stdout.strip()) / "info" / "exclude"
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_bytes() if exclude.is_file() else b""
        # check-ignore says "not ignored" for a tracked file whatever the
        # exclude says, so look for our line before appending it again.
        if _EXCLUDE_LINE.encode() in (ln.strip() for ln in existing.splitlines()):
            return
        # Appending onto a last line with no newline would corrupt both patterns.
        lead = "\n" if existing and not existing.endswith(b"\n") else ""
        with exclude.open("a", encoding="utf-8") as fh:
            fh.write(f"{lead}{_EXCLUDE_LINE}\n")
    except OSError as exc:
        print(f"coder-availability: could not write {exclude}: {exc}", file=sys.stderr)


def checkout_root(start: Path) -> Path | None:
    proc = _git(start, "rev-parse", "--show-toplevel")
    if proc.returncode != 0:
        return None
    return Path(proc.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--non-interactive", action="store_true")
    ap.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    ap.add_argument("--root", type=Path, default=Path.cwd())
    ap.add_argument("--probe", type=Path, default=DEFAULT_PROBE)
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=None)
    args = ap.parse_args(argv)

    root = checkout_root(args.root)
    if root is None:
        print(
            f"coder-availability: {args.root} is not in a git checkout", file=sys.stderr
        )
        return 2
    path = root / CACHE_REL
    today = args.today or datetime.date.today()
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError) as exc:
        print(f"coder-availability: {exc}", file=sys.stderr)
        print(f'CODER_AVAILABILITY: error reason=read-failed path="{path}"')
        return 1

    reason, probed_at = decide(
        text,
        refresh=args.refresh,
        non_interactive=args.non_interactive,
        max_age_days=args.max_age_days,
        today=today,
    )
    if reason == "cached":
        # Retry an exclude write an earlier run could not make.
        ensure_excluded(root)
        print(f'CODER_AVAILABILITY: cached path="{path}" probed_at={probed_at}')
        return 0

    block = run_probe(args.probe)
    if block is None:
        print(f'CODER_AVAILABILITY: error reason=probe-failed path="{path}"')
        return 1
    try:
        write_atomic(path, merge(text, block))
    except OSError as exc:
        print(f"coder-availability: {exc}", file=sys.stderr)
        print(f'CODER_AVAILABILITY: error reason=write-failed path="{path}"')
        return 1
    ensure_excluded(root)
    _, new_date = block_state(block.splitlines()[1:])
    print(
        f'CODER_AVAILABILITY: probed reason={reason} path="{path}" probed_at={new_date}'
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
