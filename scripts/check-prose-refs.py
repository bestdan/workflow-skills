#!/usr/bin/env python3
"""check-prose-refs.py — keep PR, issue and ticket references out of
convention prose.

A convention doc states the rule as it stands; the history of how it got there
belongs in a dated record. A bare `#1234` or `PRE-650` in a skill, a command or
a top-level dev_docs/<topic>.md file sends every reader off to a tracker for
context the prose should carry itself, and it costs tokens in every installed
user's context. This check fails on any such reference that the ignore index
does not explain.

Scope: every tracked `*.md` file, except records (the record directories under
dev_docs/, `.handoffs/`, and any path carrying a YYYY-MM-DD date),
CHANGELOG.md, vendored code and test fixtures. Code spans and fenced blocks
are scanned too.

The ignore index, scripts/prose-refs-allow.txt, holds one `<path> <ref>
<reason>` line per allowed reference: keyed by path and reference, never by
line number, so it does not drift when a file is edited. <reason> starts with
one of the REASONS below. The check fails on an unindexed hit, an index line
whose reason is missing, TODO or unknown, and an index line that matches
nothing (stale).

Usage:
  scripts/check-prose-refs.py                 check (the gate runs this)
  scripts/check-prose-refs.py --write-index   rewrite the index from the
                                              current hits; new entries get
                                              the reason TODO, which fails the
                                              check until triaged by hand
  scripts/check-prose-refs.py --check-open    also ask GitHub (via `gh`) that
                                              every open-work entry is still
                                              open; needs the network, so the
                                              gate does not run it

Exit status: 0 clean, 1 violations, 2 usage or environment error.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX_REL = "scripts/prose-refs-allow.txt"

REASONS = ("placeholder", "syntax-example", "vendor-evidence", "open-work")

# --- scope --------------------------------------------------------------------

RECORD_DIRS = tuple(
    f"dev_docs/{d}/"
    for d in ("research", "designs", "decisions", "workflow-review", "tasks")
)
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def in_scope(path: str) -> bool:
    """True for a tracked .md path whose prose must stay reference-free."""
    if not path.endswith(".md"):
        return False
    if path == "CHANGELOG.md" or path.startswith(RECORD_DIRS):
        return False
    parts = path.split("/")
    if ".handoffs" in parts or "fixtures" in parts:
        return False
    if path.startswith("test/vendor/"):
        return False
    # The layout convention: a date in the name makes a file a record. Checked
    # over the whole path so a dated record bundle's own files count too.
    return not DATE_RE.search(path)


# --- detection ----------------------------------------------------------------

# Each pattern yields (canonical ref, matched text). The canonical form keys
# the index, so `#12`, `PR 12` and `issue #12` are one entry per file, and a
# GitHub URL keys as `owner/repo#N`. A milestone shares no number space with
# issues and PRs, so it keys as `owner/repo/milestone#N` (`milestone#N` when
# relative).
_URL_RE = re.compile(
    r"github\.com/(?P<repo>[\w.-]+/[\w.-]+)/(?P<kind>pull|pulls|issues|milestone)/(?P<num>\d+)"
)
# A host-less `/pull/N`, `/issues/N` or `/milestone/N` path segment not glued to
# a word: `../pull/12`, `(https://…/pull/188)`, but not `docs/issues/12`.
_REL_URL_RE = re.compile(
    r"(?<!\w)/(?P<kind>pull|issues|milestone)/(?P<num>\d+)(?![\w-])"
)
_REPO_HASH_RE = re.compile(
    r"(?<![\w./-])(?P<repo>[A-Za-z0-9][\w.-]*/[\w.-]+)#(?P<num>\d+)(?![\w-])"
)
# Two or more digits, never a leading 0 (an all-digit hex colour such as
# #000000), and not glued to a word, a path or an entity (`file.md#12`, `&#12;`).
_HASH_RE = re.compile(r"(?<![\w&#./-])#(?P<num>[1-9]\d+)(?![\w-])")
# Two or more digits, as for a bare #N: `PR 1, then PR 2` is an ordinal.
_WORDS_RE = re.compile(
    r"\b(?:PRs?|[Pp]ull [Rr]equests?|[Ii]ssues?)\s+#?(?P<num>[1-9]\d+)(?![\w-])"
)
_FINDING_RE = re.compile(r"\b[Ff]indings?\s+#(?P<num>\d+)(?![\w-])")
_KEY_RE = re.compile(r"(?<![\w.-])(?P<key>[A-Z][A-Z0-9]+-\d+)(?![\w-]|\.\d)")
# Uppercase-dash-number shapes that are standards, encodings and model names,
# not tracker keys.
NOT_TRACKER_PREFIXES = frozenset(
    {"AES", "CVE", "GPT", "HTTP", "ISO", "RFC", "SHA", "TLS", "UTF", "X"}
)


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    ref: str
    text: str


def _milestone(m: re.Match[str]) -> str:
    return "/milestone" if m["kind"] == "milestone" else ""


def find_refs(text: str) -> list[tuple[int, str, str]]:
    """(line number, canonical ref, matched text) for every reference.

    Patterns run most-specific first, and a span already claimed by an earlier
    pattern is not matched again, so `owner/repo#12` is not also `#12`."""
    out: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        claimed: list[tuple[int, int]] = []

        def take(m: re.Match[str], ref: str, line: str = line) -> None:
            s, e = m.span()
            if any(s < ce and cs < e for cs, ce in claimed):
                return
            claimed.append((s, e))
            out.append((lineno, ref, line[s:e]))

        for m in _URL_RE.finditer(line):
            take(m, f"{m['repo']}{_milestone(m)}#{m['num']}")
        for m in _REL_URL_RE.finditer(line):
            take(m, f"{_milestone(m).lstrip('/')}#{m['num']}")
        for m in _REPO_HASH_RE.finditer(line):
            take(m, f"{m['repo']}#{m['num']}")
        for m in _FINDING_RE.finditer(line):
            take(m, f"finding#{m['num']}")
        for m in _WORDS_RE.finditer(line):
            take(m, f"#{m['num']}")
        for m in _HASH_RE.finditer(line):
            take(m, f"#{m['num']}")
        for m in _KEY_RE.finditer(line):
            if m["key"].split("-", 1)[0] not in NOT_TRACKER_PREFIXES:
                take(m, m["key"])
    return out


def scan(root: Path, paths: list[str]) -> list[Hit]:
    hits: list[Hit] = []
    for path in paths:
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        hits += [Hit(path, n, ref, t) for n, ref, t in find_refs(text)]
    return hits


def tracked_markdown(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--", "*.md"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(p for p in out.split("\0") if p and in_scope(p))


# --- the index ----------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    lineno: int
    path: str
    ref: str
    reason: str


def read_index(index: Path) -> tuple[list[Entry], list[str]]:
    """Entries, plus a problem for each line too short to be one."""
    entries: list[Entry] = []
    problems: list[str] = []
    if not index.exists():
        return entries, problems
    for n, raw in enumerate(index.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) < 2:
            problems.append(f"{INDEX_REL}:{n}: expected `<path> <ref> <reason>`")
            continue
        reason = parts[2] if len(parts) == 3 else ""
        entries.append(Entry(n, parts[0], parts[1], reason))
    return entries, problems


def reason_problem(reason: str) -> str | None:
    kind = reason.split(None, 1)[0] if reason else ""
    if not kind:
        return "has no reason"
    if kind == "TODO":
        return "still says TODO: triage it"
    if kind not in REASONS:
        return f"reason {kind!r} is not one of: {', '.join(REASONS)}"
    return None


FIX = (
    "Convention prose states the rule as it stands; PR, issue and ticket\n"
    "references are history, and history lives in dated records\n"
    "(dev_docs/README.md). For each hit, either:\n"
    "  - state the rule or fact in words, so the reader needs no tracker;\n"
    "  - move the history into a dated record under dev_docs/ and link that; or\n"
    f"  - add `<path> <ref> <reason>` to {INDEX_REL}, with a reason of\n"
    f"    {', '.join(REASONS)}."
)


def check(hits: list[Hit], entries: list[Entry], problems: list[str]) -> list[str]:
    keys = {(e.path, e.ref) for e in entries}
    hit_keys = {(h.path, h.ref) for h in hits}
    out = list(problems)
    for h in hits:
        if (h.path, h.ref) not in keys:
            out.append(f"{h.path}:{h.line}: {h.text!r} ({h.ref}) is not indexed")
    seen: set[tuple[str, str]] = set()
    for e in entries:
        where = f"{INDEX_REL}:{e.lineno}: {e.path} {e.ref}"
        if (e.path, e.ref) in seen:
            out.append(f"{where}: duplicate entry")
        seen.add((e.path, e.ref))
        if (e.path, e.ref) not in hit_keys:
            out.append(f"{where}: stale — matches nothing; delete the line")
        problem = reason_problem(e.reason)
        if problem:
            out.append(f"{where}: {problem}")
    return out


def render_index(hits: list[Hit], entries: list[Entry]) -> str:
    """The index for the current hits, keeping each surviving entry's reason."""
    reasons = {(e.path, e.ref): e.reason for e in entries}
    keys = sorted({(h.path, h.ref) for h in hits})
    lines = [
        "# PR, issue and ticket references allowed in convention prose.",
        "# <path> <ref> <reason>; reason is one of: " + ", ".join(REASONS) + ".",
        "# Checked by scripts/check-prose-refs.py; regenerate with --write-index.",
    ]
    lines += [f"{p} {r} {reasons.get((p, r)) or 'TODO'}" for p, r in keys]
    return "\n".join(lines) + "\n"


def write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# --- --check-open -------------------------------------------------------------

_SLUG_RE = re.compile(r"github\.com[:/](?P<slug>[\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def origin_slug(root: Path) -> str | None:
    r = subprocess.run(
        ["git", "-C", str(root), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
    )
    m = _SLUG_RE.search(r.stdout.strip())
    return m["slug"] if m else None


def gh_state(slug: str, num: str) -> str | None:
    """`open` or `closed` for an issue or PR, None when gh cannot say."""
    r = subprocess.run(
        ["gh", "api", f"repos/{slug}/issues/{num}", "--jq", ".state"],
        capture_output=True,
        text=True,
    )
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def check_open(root: Path, entries: list[Entry]) -> tuple[list[str], list[str]]:
    """(failures, notes) for every open-work entry."""
    failures: list[str] = []
    notes: list[str] = []
    origin = origin_slug(root)
    for e in entries:
        if not e.reason.startswith("open-work"):
            continue
        where = f"{INDEX_REL}:{e.lineno}: {e.path} {e.ref}"
        m = re.fullmatch(r"(?P<repo>[\w.-]+/[\w.-]+)?#(?P<num>\d+)", e.ref)
        slug = (m["repo"] or origin) if m else None
        if not m or not slug:
            notes.append(f"{where}: not a GitHub reference; check it by hand")
            continue
        state = gh_state(slug, m["num"])
        if state is None:
            failures.append(f"{where}: gh could not read {slug}#{m['num']}")
        elif state != "open":
            failures.append(
                f"{where}: {slug}#{m['num']} is {state}; the work is done, so "
                "state the outcome in words and drop the reference"
            )
    return failures, notes


# --- main ---------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write-index", action="store_true")
    mode.add_argument("--check-open", action="store_true")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    root: Path = args.root
    index = root / INDEX_REL
    try:
        hits = scan(root, tracked_markdown(root))
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"check-prose-refs: cannot list tracked files: {exc}", file=sys.stderr)
        return 2
    entries, problems = read_index(index)

    if args.write_index:
        for problem in problems:
            print(f"check-prose-refs: dropped {problem}", file=sys.stderr)
        write_atomic(index, render_index(hits, entries))
        todo = sum(1 for e in read_index(index)[0] if e.reason == "TODO")
        print(f"check-prose-refs: wrote {INDEX_REL}; {todo} entr(y/ies) need a reason")
        return 0

    failures = check(hits, entries, problems)
    notes: list[str] = []
    if args.check_open and not failures:
        failures, notes = check_open(root, entries)
    for n in notes:
        print(f"note: {n}")
    if failures:
        for f in failures:
            print(f)
        print()
        print(FIX)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
