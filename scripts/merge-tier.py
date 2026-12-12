#!/usr/bin/env python3
"""Classify a pull request as `auto` or `human` merge tier.

Rules decide the tier and nothing else does: the inputs are the PR's changed
paths and line counts, its title, body and labels, the repo's merge policy,
and the AGENT_LAND kill switch. No model output and no co-review evidence is
read here; review evidence can only demote a PR further, and the lander
(land-pr.py, run as land-pr.sh) applies those demotions after this script.

The default is `human`. A PR is `auto` only when no rule below demotes it.
Every rule that fires is reported, so a human tier always says why.

Usage:
  python3 scripts/merge-tier.py --pr-json <file|-> --policy <file> \
    [--agent-land on|off]
  python3 scripts/merge-tier.py --forecast <file|-> --policy <file>

`--pr-json` holds one object:
  {"files": [{"path": "...", "additions": N, "deletions": N,
               "status": "...", "previous_path": "..."}, ...],
   "title": "...", "body": "...", "labels": ["...", ...]}
`status` is required and `previous_path` optional; they are GitHub REST's
`status` and `previous_filename` from `pulls/<n>/files`. A file matching
`additive_only` also needs `base_text` and `head_text`, its contents at the
merge base and at the head; without them it is human. A missing or unknown
`status` makes the input invalid, because a file the caller did not describe
could be a rename. The path rules check a renamed or copied file under both its
paths, so a move out of an always-human path stays human, and a `renamed` or
`copied` file without `previous_path` is human.

`--policy` is the repo's `.github/merge-policy.yml`, read by the caller from
the PR's base branch, never from its head. It must use the YAML subset
`load_policy` accepts; anything outside it fails closed. Keys:
  auto:          path globs a PR may touch and stay `auto`
  always_human:  path globs that force `human`, whatever `auto` says
  additive_only: path globs of registry files, such as the list of files a
                 check covers, where adding an entry is safe and removing one
                 is not. A modified file here keeps its tier when the change
                 only adds entries; removing an entry, adding one to an
                 exemption list, or changing any line outside its entry lists
                 is `human`, as is adding, deleting or moving the file itself.
                 `always_human` wins over it. The caller supplies the file's
                 text at the merge base and the head; see ADDITIVE ONLY below
  size_cap:      most changed lines (additions + deletions) for `auto`; default 300
  uncapped_additions:
                 path globs whose added lines do not count toward size_cap,
                 for tests and fixtures; their removed lines still count, so
                 deleting or rewriting a test is never free
  allowed_types: Conventional Commit title types allowed `auto`
  repo_rules:    ids of repo-specific lints from REPO_RULES
  consult_bar:   least consult confidence, 0-100, that keeps a PR landable;
                 default 85. This script validates it and never applies it:
                 the lander reads it with `evaluate` for its evidence demotion

Globs: `**` matches across directories, `*` and `?` within one path segment.

ADDITIVE ONLY. A registry file is read as shell. Its entries are the members of
its arrays (`NAME=(a b)`, or `NAME=(` with one member per line up to `)`) and
its test invocations (`python3 "$ROOT/scripts/test_x.py" || rc=1`, also with
`bash` or `bats`). A member counts as an entry only when it is a literal path
or glob that does not start with `-`, so a flag or a `$(...)` is code. Every
other line that is not blank or a comment is code. The change is additive when
the code is the same at both ends, in the same order, and each list only
gains entries. Comment-only changes are allowed. A list whose name says it
exempts (see EXEMPTION_LIST_RE) weakens a check when it grows, so an entry
added to one is human. Lines end only at a newline, as in bash; a line after a
trailing backslash, or one holding a control or non-ASCII blank character, is
code. Each allowed file is reported in `notes`, so
the log shows what the rule let through.

`--forecast` tiers a task before any PR exists, from `{"paths": ["..."]}`: the
paths the task is expected to change. A task has no line counts, no Conventional
Commit title and no labels, so only the path rules run: SELF_PATHS,
`always_human`, `auto`. Size, title type, breaking change, the hold label,
AGENT_LAND and `repo_rules` are skipped. Each path is normalized first
(`scripts/../skills/x` is `skills/x`). Every reason starts `forecast:`, and an
empty path list is `human`. The lander re-tiers the real PR at merge, so a
forecast only says where the owner's review would be needed.

Output: one JSON object `{"tier": ..., "reasons": [...], "notes": [...]}`
on stdout, where `notes` lists the additive_only changes allowed, then a
final `TIER: auto|human` line. Exit 0 for any verdict, `human` included. Any
input or policy error is a `human` verdict, never a crash: a missing,
unreadable or malformed policy gives the reason `policy invalid: <detail>`.
A usage error exits 2.
"""

from __future__ import annotations

import argparse
import difflib
import json
import posixpath
import re
import sys
from collections import Counter
from pathlib import Path

DEFAULT_SIZE_CAP = 300
DEFAULT_CONSULT_BAR = 85
# The landing gate is always human-tier: the policy that grants autonomy, this
# script, the lander, and the evidence reader and parser it demotes on. A PR
# must not be able to widen its own tier.
SELF_PATHS = (
    ".github/merge-policy.yml",
    "scripts/merge-tier.py",
    "scripts/land-pr.py",
    "scripts/land-pr.sh",
    "scripts/land-pr-shadow.sh",
    "scripts/co-review-evidence.py",
    "scripts/co-review-stamp.py",
)
# Title types that cut a release in this plugin (.github/workflows/release.yml).
RELEASING_TYPES = ("feat", "fix", "perf")
POLICY_KEYS = (
    "auto",
    "always_human",
    "additive_only",
    "size_cap",
    "uncapped_additions",
    "allowed_types",
    "repo_rules",
    "consult_bar",
)
LIST_KEYS = (
    "auto",
    "always_human",
    "additive_only",
    "uncapped_additions",
    "allowed_types",
    "repo_rules",
)
TITLE_RE = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]*\))?(?P<bang>!)?: \S")
BREAKING_RE = re.compile(r"^BREAKING[ -]CHANGE: ", re.MULTILINE)
HOLD_LABEL = "merge:hold"
FORECAST = "forecast:"
MOVE_STATUSES = ("renamed", "copied")
# GitHub's file statuses, REST spelling; GraphQL's upper-case ones are accepted.
FILE_STATUSES = ("added", "removed", "modified", "changed", "unchanged", *MOVE_STATUSES)
# The statuses an additive_only file may have and keep its tier.
EDIT_STATUSES = ("modified", "changed")
# Registry parsing, for additive_only files.
ARRAY_OPEN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=\($")
ARRAY_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=\((.*)\)$")
# A literal path or glob. No `$`, quote, backtick, paren, `;`, `|`, `&`,
# redirect, backslash, brace or `=`, and no leading `-`, so it can be neither
# code nor a flag handed to the checker: `{--flag,a.py}` brace-expands to a
# flag, and `[0]=a.py` overwrites an existing member.
ENTRY_RE = re.compile(r"^[A-Za-z0-9_.*?\[][A-Za-z0-9_./*?\[\]-]*$")
RUN_RE = re.compile(r'^(?:python3|bash|bats) "\$ROOT/([A-Za-z0-9_./-]+)" \|\| rc=1$')
# Entries key for test invocations. Each run of consecutive ones is also one
# code line, so moving one past an `exit` changes the code.
RUNS = "test invocations"
# Control characters and the non-ASCII characters str.split() takes for
# whitespace; tab is the one control bash treats as a blank.
ODD_CHAR_RE = re.compile(
    "[\\x00-\\x08\\x0b-\\x1f\\x7f\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029"
    "\\u202f\\u205f\\u3000\\ufeff]"
)
# Best effort: a list is read as an exemption list only by its name, so a new
# one must be named to match, or its growth would keep the tier. A new list is
# a code change, so adding one is human and gets that look.
EXEMPTION_LIST_RE = re.compile(
    r"EXCLUD|SKIP|IGNOR|DISABL|ALLOW|EXEMPT|OMIT|EXCEPT|WAIVE|SUPPRESS|BYPASS"
    r"|KNOWN_FAIL",
    re.IGNORECASE,
)
SAMPLE = 3


class PolicyError(Exception):
    pass


# --- policy -----------------------------------------------------------------


def _scalar(text, where):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    if not text:
        raise PolicyError(f"{where}: empty value")
    return text


def _strip_comment(line):
    # A comment starts at a `#` that opens the line or follows whitespace.
    match = re.search(r"(^|\s)#", line)
    return line[: match.start()] if match else line


def load_policy(path):
    """Parse the policy file at `path`; see parse_policy."""
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise PolicyError(f"cannot read {path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise PolicyError(f"cannot decode {path}: {exc}") from exc
    return parse_policy(text)


def parse_policy(text):
    """Parse the policy subset: `key: scalar`, `key: [a, b]`, and `key:`
    followed by `  - item` lines. Anything else raises PolicyError."""
    raw: dict = {}
    current = None
    for lineno, line in enumerate(text.splitlines(), start=1):
        where = f"line {lineno}"
        line = _strip_comment(line).rstrip()
        if not line.strip():
            continue
        if line.startswith(" "):
            item = line.strip()
            if current is None or not item.startswith("- "):
                raise PolicyError(f"{where}: unexpected indented line")
            raw[current].append(_scalar(item[2:], where))
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or not re.fullmatch(r"[a-z_]+", key):
            raise PolicyError(f"{where}: expected `key: value`")
        if key not in POLICY_KEYS:
            raise PolicyError(f"{where}: unknown key `{key}`")
        if key in raw:
            raise PolicyError(f"{where}: duplicate key `{key}`")
        value = value.strip()
        current = None
        if key in LIST_KEYS:
            if not value:
                raw[key] = []
                current = key
            elif value.startswith("[") and value.endswith("]"):
                inner = value[1:-1].strip()
                raw[key] = (
                    [_scalar(v, where) for v in inner.split(",")] if inner else []
                )
            else:
                raise PolicyError(f"{where}: `{key}` must be a list")
        else:
            raw[key] = value

    return _validate(raw)


def _validate(raw):
    policy: dict = {k: list(raw.get(k, [])) for k in LIST_KEYS}
    cap = raw.get("size_cap", str(DEFAULT_SIZE_CAP))
    if not re.fullmatch(r"[1-9][0-9]*", cap):
        raise PolicyError(f"`size_cap` must be a positive integer, got `{cap}`")
    policy["size_cap"] = int(cap)
    bar = raw.get("consult_bar", str(DEFAULT_CONSULT_BAR))
    if not re.fullmatch(r"[0-9]+", bar) or int(bar) > 100:
        raise PolicyError(f"`consult_bar` must be an integer 0-100, got `{bar}`")
    policy["consult_bar"] = int(bar)
    for rule in policy["repo_rules"]:
        if rule not in REPO_RULES:
            raise PolicyError(f"unknown repo rule `{rule}`")
    return policy


# --- globs ------------------------------------------------------------------


def glob_regex(glob):
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches(path, globs):
    return any(glob_regex(g).match(path) for g in globs)


# --- repo rules -------------------------------------------------------------


def prompt_paths_need_releasing_type(pr, title_type):
    """skills/ and commands/ are runtime prompt text: a change there reaches
    every installed user only when its title cuts a release."""
    prompt = [
        p
        for f in pr["files"]
        for p in file_paths(f)
        if p.startswith(("skills/", "commands/"))
    ]
    # No type at all is already reported as an unconventional title.
    if prompt and title_type is not None and title_type not in RELEASING_TYPES:
        return [
            f"repo rule prompt-paths-need-releasing-type: {prompt[0]} changes with "
            f"non-releasing type `{title_type}`"
        ]
    return []


REPO_RULES = {"prompt-paths-need-releasing-type": prompt_paths_need_releasing_type}


# --- tiering ----------------------------------------------------------------


def file_paths(f):
    """A file's path, and its previous path when it was renamed or copied."""
    previous = f.get("previous_path")
    return [f["path"], previous] if previous and previous != f["path"] else [f["path"]]


def _count(value):
    # bool is an int subclass, and a negative count would shrink the size total.
    return type(value) is int and value >= 0


def load_pr(source):
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
        pr = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read PR input: {exc}") from exc
    if not isinstance(pr, dict):
        raise ValueError("PR input must be a JSON object")
    files = pr.get("files")
    if not isinstance(files, list):
        raise ValueError("`files` must be a list")
    for f in files:
        if not (
            isinstance(f, dict)
            and isinstance(f.get("path"), str)
            and _count(f.get("additions"))
            and _count(f.get("deletions"))
            and isinstance(f.get("previous_path", ""), str)
            and isinstance(f.get("base_text", ""), str)
            and isinstance(f.get("head_text", ""), str)
        ):
            raise ValueError(
                "each file needs a string `path` and non-negative integer"
                " `additions`/`deletions`; `previous_path`, `base_text` and"
                " `head_text` are strings when given"
            )
        status = f.get("status")
        if not (isinstance(status, str) and status.lower() in FILE_STATUSES):
            raise ValueError(
                f"{f['path']}: `status` must be one of {', '.join(FILE_STATUSES)}"
            )
        f["status"] = status.lower()
    for key in ("title", "body"):
        if not isinstance(pr.get(key, ""), str):
            raise ValueError(f"`{key}` must be a string")
    labels = pr.get("labels", [])
    if not (isinstance(labels, list) and all(isinstance(x, str) for x in labels)):
        raise ValueError("`labels` must be a list of strings")
    return {
        "files": files,
        "title": pr.get("title", ""),
        "body": pr.get("body") or "",
        "labels": labels,
    }


def _path_reason(path, policy):
    """Why one path makes the tier human, or None when it may stay auto."""
    if path in SELF_PATHS:
        return f"{path} is part of the landing gate, always human"
    if matches(path, policy["always_human"]):
        return f"{path} matches always_human"
    if not matches(path, policy["auto"]):
        return f"{path} matches no auto glob"
    return None


def is_additive(path, policy):
    """Whether a path is judged by its diff rather than by its path alone."""
    return (
        path not in SELF_PATHS
        and matches(path, policy["additive_only"])
        and not matches(path, policy["always_human"])
    )


def registry(text):
    """(code, entries) of a registry file read as shell.

    code is every line that is neither blank, a comment nor an entry, in order
    and exactly as written, so a whitespace change to code counts; each array keeps its
    opening and closing lines there, and a run of test invocations is one line
    naming the run's first file, so a test put in front of a run, where it could
    take over what the line before passed on (`x &&`, `FOO=1 \\`), changes the
    code. entries maps a list's name to a Counter of its entries. A second
    array of the same name, and each run block after the first, gets its own
    `#N` key, so an entry moved between two of them counts as removed from one;
    a new array or block changes the code, so the numbering of the others never
    shifts on an additive change. A `#!` first line is code: it chooses the
    interpreter. Anything inside an array that is not a plain entry line ends
    the entries of that array, and a file with `<<` anywhere, comments too, is
    all code: neither is read the way bash reads it, so both fail closed. A
    string spanning lines is not tracked. A test added in front of a run's
    first test is held for the same reason, so a new test goes after one.
    """
    lines = text.split("\n")
    # A heredoc body is not shell, and this reader cannot tell where one ends.
    # Bash joins a backslash-newline first, so `<\` then `<EOF` is one too.
    if "<<" in text.replace("\\\n", ""):
        return list(lines), {}
    code: list = []
    entries: dict = {}
    seen: Counter = Counter()
    array = None
    runs, block = RUNS, None
    continued = False
    # Lines end only at `\n`, as in bash: Python's splitlines() also breaks on
    # `\r`, `\v`, `\f` and others, so `# \r<run line>` would read as a comment
    # and an unchanged run line where bash sees a single comment.
    for lineno, raw in enumerate(lines):
        # A line holding any other control or non-ASCII character is code, raw:
        # str.split() treats some of them as blanks, bash does not.
        if ODD_CHAR_RE.search(raw):
            continued, array = raw.endswith("\\"), None
            code.append(raw)
            continue
        line = raw.strip(" \t")
        # A line after a trailing backslash is part of the command it
        # continues, so it is code, whatever it looks like on its own, and it
        # may continue in turn even when it starts with `#`; so is a `#!` first
        # line.
        if (lineno == 0 and line.startswith("#!")) or continued:
            continued, array = raw.endswith("\\"), None
            code.append(raw or "<blank>")
            continue
        if not line or line.startswith("#"):
            continue
        # Only a backslash that is the last byte continues: `\\ ` does not.
        continued = raw.endswith("\\")
        if array is not None:
            words = line.split()
            if all(ENTRY_RE.match(w) for w in words):
                entries.setdefault(array, Counter()).update(words)
            else:
                array = None
                code.append(raw)
            continue
        opened = ARRAY_OPEN_RE.match(line)
        if opened:
            array = _occurrence(opened.group(1), seen)
            code.append(raw)
            continue
        one_line = ARRAY_LINE_RE.match(line)
        if one_line and all(ENTRY_RE.match(w) for w in one_line.group(2).split()):
            name = one_line.group(1)
            key = _occurrence(name, seen)
            entries.setdefault(key, Counter()).update(one_line.group(2).split())
            code.append(f"{name}=(...)")
            continue
        run = RUN_RE.match(line)
        if run:
            if not code or code[-1] is not block:
                runs = _occurrence(RUNS, seen)
                block = f"<test invocations from {run.group(1)}>"
                code.append(block)
            entries.setdefault(runs, Counter())[run.group(1)] += 1
            continue
        code.append(raw)
    return code, entries


def _occurrence(name, seen):
    """`name` the first time it is seen, then `name #2`, `name #3`, ..."""
    seen[name] += 1
    return name if seen[name] == 1 else f"{name} #{seen[name]}"


def _entries(items):
    n = len(items)
    shown = ", ".join(items[:SAMPLE]) + (f", +{n - SAMPLE} more" if n > SAMPLE else "")
    return f"{n} {'entry' if n == 1 else 'entries'} ({shown})"


def _code_change(before, after):
    """How the code lines differ: a count and the first changed line."""
    changed, first = 0, None
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "equal":
            continue
        changed += max(a2 - a1, b2 - b1)
        # Lines compare as written; they are shown without their indent.
        if first is None and op == "replace":
            old, new = before[a1].strip(), after[b1].strip()
            first = (
                f"`{old}` became `{new}`" if old != new else f"whitespace in `{new}`"
            )
        elif first is None:
            first = (
                f"`+ {after[b1].strip()}`"
                if op == "insert"
                else f"`- {before[a1].strip()}`"
            )
    lines = "line" if changed == 1 else "lines"
    return f"{changed} {lines} of code outside its entry lists changed (first: {first})"


def registry_change(path, base_text, head_text):
    """(hold reasons, allowance notes) for one additive_only file's change."""
    base_code, base_entries = registry(base_text)
    head_code, head_entries = registry(head_text)
    holds, added_to = [], []
    for name in sorted(set(base_entries) | set(head_entries)):
        before = base_entries.get(name, Counter())
        after = head_entries.get(name, Counter())
        removed = sorted((before - after).elements())
        added = sorted((after - before).elements())
        if removed:
            holds.append(f"{path}: {_entries(removed)} removed from {name}")
        if added and EXEMPTION_LIST_RE.search(name):
            holds.append(
                f"{path}: {_entries(added)} added to {name}, a list that exempts"
                " paths from a check"
            )
        elif added:
            added_to.append(f"{_entries(added)} added to {name}")
    if base_code != head_code:
        holds.append(f"{path}: {_code_change(base_code, head_code)}")
    if holds:
        return holds, []
    if added_to:
        return [], [f"{path} only adds entries: {'; '.join(added_to)}"]
    return [], [f"{path} changes only comments or blank lines"]


def additive_reasons(f):
    """(hold reasons, allowance notes) for a file with an additive_only path."""
    path = f["path"]
    if f["status"] not in EDIT_STATUSES:
        return [
            f"{path} is {f['status']}; an additive_only file may only be modified"
        ], []
    base, head = f.get("base_text"), f.get("head_text")
    if base is None or head is None:
        return [
            f"{path} is additive_only, but its text at the merge base and head"
            " was not supplied, so its entries could not be compared"
        ], []
    return registry_change(path, base, head)


def load_forecast(source):
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
        task = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read forecast input: {exc}") from exc
    paths = task.get("paths") if isinstance(task, dict) else None
    if not (isinstance(paths, list) and all(isinstance(p, str) for p in paths)):
        raise ValueError(
            "forecast input must be an object with a `paths` list of strings"
        )
    return paths


def forecast(paths, policy):
    """The tier a task's expected paths would get: the path rules only.

    A model writes these paths, so each is normalized first: `scripts/../skills/x`
    is tiered as `skills/x`, and `./scripts/x.py` as `scripts/x.py`, which is the
    canonical path the lander will see at merge. An absolute, escaping or empty
    path is human whatever the policy, because a catch-all glob like `**` would
    otherwise match it.
    """
    if not paths:
        return "human", [f"{FORECAST} no paths identified"]
    reasons = []
    for p in (posixpath.normpath(p) for p in paths):
        if p in (".", "..") or p.startswith(("/", "../")):
            reasons.append(f"{FORECAST} {p} is not a repo-relative path")
            continue
        reason = _path_reason(p, policy)
        if reason:
            reasons.append(f"{FORECAST} {reason}")
    if reasons:
        return "human", reasons
    return "auto", [f"{FORECAST} all {len(paths)} paths match auto"]


def classify(pr, policy, agent_land):
    reasons = []
    if agent_land == "off":
        reasons.append("AGENT_LAND=off: agent landing is switched off")
    if HOLD_LABEL in pr["labels"]:
        reasons.append(f"label {HOLD_LABEL}")

    title = TITLE_RE.match(pr["title"])
    title_type = title.group("type") if title else None
    if not title:
        reasons.append("title is not a Conventional Commit")
    else:
        if title.group("bang"):
            reasons.append("breaking change: title ends its type with `!`")
        if title_type not in policy["allowed_types"]:
            reasons.append(f"title type `{title_type}` not in allowed_types")
    if BREAKING_RE.search(pr["body"]):
        reasons.append("breaking change: BREAKING CHANGE footer")

    notes = []
    if not pr["files"]:
        reasons.append("no changed files")
    for f in pr["files"]:
        if f["status"] in MOVE_STATUSES and not f.get("previous_path"):
            reasons.append(f"{f['path']} is {f['status']} with no previous_path")
        for path in file_paths(f):
            reason = _path_reason(path, policy)
            if reason:
                reasons.append(reason)
        if any(is_additive(p, policy) for p in file_paths(f)):
            holds, allowed = additive_reasons(f)
            reasons.extend(holds)
            notes.extend(allowed)

    counted: dict = {}
    uncapped = 0
    for f in pr["files"]:
        free = f["additions"] if matches(f["path"], policy["uncapped_additions"]) else 0
        uncapped += free
        counted[f["path"]] = (
            counted.get(f["path"], 0) + f["additions"] + f["deletions"] - free
        )
    size = sum(counted.values())
    if size > policy["size_cap"]:
        largest = sorted(
            (item for item in counted.items() if item[1]),
            key=lambda kv: (-kv[1], kv[0]),
        )[:2]
        parts = ["largest: " + ", ".join(f"{p} {n}" for p, n in largest)]
        if uncapped:
            parts.append(f"{uncapped} added lines in uncapped_additions not counted")
        reasons.append(
            f"size {size} changed lines over size_cap {policy['size_cap']}"
            f" ({'; '.join(parts)})"
        )

    for rule in policy["repo_rules"]:
        reasons.extend(REPO_RULES[rule](pr, title_type))

    if reasons:
        return "human", reasons, notes
    return (
        "auto",
        [
            f"all {len(pr['files'])} paths match auto, size {size} within cap, type `{title_type}` allowed"
        ],
        notes,
    )


def evaluate(pr_source, policy_path, agent_land):
    """(tier, reasons, policy, notes) for one PR; policy is None when it is
    invalid, and notes lists the additive_only changes allowed."""
    try:
        pr = load_pr(pr_source)
    except ValueError as exc:
        return "human", [f"input invalid: {exc}"], None, []
    try:
        policy = load_policy(policy_path)
    except PolicyError as exc:
        return "human", [f"policy invalid: {exc}"], None, []
    tier, reasons, notes = classify(pr, policy, agent_land)
    return tier, reasons, policy, notes


def evaluate_forecast(source, policy_path):
    """(tier, reasons) for a task's expected paths; every reason says forecast."""
    try:
        paths = load_forecast(source)
    except ValueError as exc:
        return "human", [f"{FORECAST} input invalid: {exc}"]
    try:
        policy = load_policy(policy_path)
    except PolicyError as exc:
        return "human", [f"{FORECAST} policy invalid: {exc}"]
    return forecast(paths, policy)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--pr-json", help="PR facts as JSON, or - for stdin")
    source.add_argument(
        "--forecast", help="a task's expected paths as JSON, or - for stdin"
    )
    p.add_argument("--policy", required=True, help="the repo's merge policy file")
    p.add_argument(
        "--agent-land",
        choices=("on", "off"),
        default="on",
        help="the repo's AGENT_LAND variable; off forces human (ignored with --forecast)",
    )
    args = p.parse_args(argv)

    notes: list = []
    if args.forecast is not None:
        tier, reasons = evaluate_forecast(args.forecast, args.policy)
    else:
        tier, reasons, _, notes = evaluate(args.pr_json, args.policy, args.agent_land)
    print(json.dumps({"tier": tier, "reasons": reasons, "notes": notes}))
    print(f"TIER: {tier}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
