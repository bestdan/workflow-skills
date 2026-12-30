#!/usr/bin/env python3
"""Resolve a /co-review invocation and its .co-review.yml into a mode and reviewers.

    co-review-args.py [--config PATH] [--interactive | --non-interactive] -- ARGV...

ARGV is the /co-review invocation as the user wrote it. --config names the
`.co-review.yml` that `coreview-config-dir.sh` located; leave it out when that
script exited 1. --non-interactive says no one can be asked or written for, so
an absent config falls back to the built-in defaults and an unapproved custom
reviewer is ignored. ARGV's own `--non-interactive` implies it. An
--allow-command match approves a custom reviewer in either mode.

Prints one JSON object: `mode` (`pr`, `github-actions`, `local` or `post`, null when the flags
conflict), `interactive`, `flags`, and then either

  reviewers  candidates, each {name, kind: builtin|custom, model?, command?,
             approved?}, with `select` (`all`, or `first-available` for
             cheap-single), `config` (absent|empty|entries|not-read) and
             `ignored` ([{name, reason}], each to note in the run summary).
             A custom reviewer's name must be [a-z0-9-]+, since it names its
             capture files; any other is ignored, approved or not.
  action     `ask-user <question>` or `error <reason>`. An ask with `mode`
             null is a flag conflict; one with `config: absent` is the
             reviewer-setup question.

This decides which reviewers are candidates, never whether they run: route
resolution, PATH probes and gates stay with the caller.

Exit codes: 0 reviewers or ask-user, 1 error, 2 usage error in this script's own
arguments.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

BUILTINS = ("codex", "agy", "copilot", "crush", "grok", "book")
# Unattended fallback when no reviewer list is configured. Copilot, Crush,
# Grok, and the bundled book subagent are available through explicit
# configuration. Grok's CLI has a record of uploading repo contents, so running
# it is a per-repo choice.
DEFAULT_AGENTS = ("codex", "agy")
CHEAP_SINGLE = ("codex", "agy")
# A custom reviewer's name becomes its capture paths (<name>.<run_id>.time and
# .out), so it must be the same safe file-name token coreview-input-lock.py
# accepts for a reviewer.
NAME_TOKEN = re.compile(r"[a-z0-9-]+")
RETIRED = {
    "gemini": "retired: the Gemini CLI was sunset",
    "devin": "retired: devin is no longer a built-in reviewer",
}
PR_URL = re.compile(
    r"^https://github\.com/[^/]+/[^/]+/pull/\d+(?:/[^\s?#]*)?(?:[?#]\S*)?$"
)

FLAGS = ("--local", "--remote", "--post", "--non-interactive", "--github-actions")
VALUED = ("--reviewer-set", "--reviewer-model", "--allow-command", "--base")


class Refusal(Exception):
    """An invocation co-review cannot run: becomes `error <reason>`."""


# --- argv ---------------------------------------------------------------------


def parse_argv(argv: List[str]) -> Dict[str, Any]:
    flags: Dict[str, Any] = {
        "local": False,
        "remote": False,
        "post": False,
        "github_actions": False,
        "non_interactive": False,
        "reviewer_set": None,
        "reviewer_models": {},
        "allow_commands": [],
        "base": None,
        "pr": None,
    }
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, inline = arg.partition("=")
        if arg in FLAGS:
            flags[arg[2:].replace("-", "_")] = True
        elif name in VALUED:
            if eq:
                value = inline
            elif i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                i += 1
                value = argv[i]
            else:
                raise Refusal(f"{name} needs a value")
            if not value:
                raise Refusal(f"{name} needs a value")
            if name == "--reviewer-set":
                flags["reviewer_set"] = value
            elif name == "--base":
                flags["base"] = value
            elif name == "--allow-command":
                flags["allow_commands"].append(value)
            else:
                reviewer, sep, model = value.partition("=")
                if not (sep and reviewer and model):
                    raise Refusal(
                        f"--reviewer-model wants <reviewer>=<model>, got {value!r}"
                    )
                flags["reviewer_models"][reviewer] = model
        elif arg.startswith("-"):
            raise Refusal(f"unknown flag {arg}")
        elif flags["pr"] is not None:
            raise Refusal(f"more than one PR given: {flags['pr']} and {arg}")
        elif arg.isdigit() or PR_URL.match(arg):
            flags["pr"] = arg
        else:
            raise Refusal(f"not a PR number or PR URL: {arg!r}")
        i += 1
    return flags


def conflict(flags: Dict[str, Any]) -> Optional[str]:
    """The first mutually exclusive pair present, as a question to ask."""
    if flags["github_actions"] and (flags["local"] or flags["post"]):
        return "--github-actions conflicts with --local and --post: which mode did you mean?"
    for other in ("remote", "post"):
        if flags["local"] and flags[other]:
            return f"--local and --{other} are mutually exclusive: which did you mean?"
    return None


def check_reviewer_set(flags: Dict[str, Any]) -> None:
    """cheap-single needs the invocation's own --non-interactive, not ours."""
    value = flags["reviewer_set"]
    if value is None:
        return
    if value != "cheap-single":
        raise Refusal(
            f"unknown --reviewer-set {value!r}; the only value is cheap-single"
        )
    if not flags["non_interactive"]:
        raise Refusal("--reviewer-set cheap-single requires --non-interactive")


# --- .co-review.yml -----------------------------------------------------------
#
# A deliberately small reader: only `local_reviewers`, as the skill documents
# it. Consumers run this as bare python3, with no PyYAML to lean on. As in
# YAML, a quote opens a string only at the start of a value (or of a flow
# item), and ` #` outside a string starts a comment. In single quotes '' is a quote; in double
# quotes only \" and \\ are unescaped, and other backslashes are kept.


# Everything before a line's value: indent, a `- ` marker, a `key: ` prefix.
_VALUE_START = re.compile(r"^\s*(?:-(?:\s+|$))?(?:[A-Za-z_][\w-]*:(?:\s+|$))?")


def _close_quote(text: str, i: int) -> int:
    """The index just past the quoted string that opens at text[i]."""
    quote, j = text[i], i + 1
    while j < len(text):
        if quote == '"' and text[j] == "\\":
            j += 2
        elif text[j] == quote and quote == "'" and text[j + 1 : j + 2] == "'":
            j += 2
        elif text[j] == quote:
            return j + 1
        else:
            j += 1
    return len(text)


def _flow_scan(text: str) -> Iterator[Tuple[int, str]]:
    """Yield (index, char) outside quotes in a flow collection's text."""
    i, prev = 0, ""
    while i < len(text):
        ch = text[i]
        if ch in "'\"" and prev in ("", "[", "{", ",", ":"):
            i, prev = _close_quote(text, i), "'"
            continue
        yield i, ch
        if ch not in " \t":
            prev = ch
        i += 1


def _comment_at(text: str, i: int) -> bool:
    return text[i] == "#" and (i == 0 or text[i - 1] in " \t")


def _strip_comment(raw: str) -> str:
    start = _VALUE_START.match(raw).end()  # type: ignore[union-attr]
    value = raw[start:]
    if value[:1] in ("[", "{"):
        for i, _ in _flow_scan(value):
            if _comment_at(value, i):
                return raw[: start + i].rstrip()
        return raw.rstrip()
    if value[:1] in ("'", '"'):
        start += _close_quote(value, 0)
    for i in range(start, len(raw)):
        if _comment_at(raw, i):
            return raw[:i].rstrip()
    return raw.rstrip()


def _scalar(text: str, where: str) -> str:
    text = text.strip()
    # The sentinel space is never a quote, so a scan that runs past the text's
    # own end found no closing quote.
    if text[:1] in ("'", '"') and _close_quote(text + " ", 0) > len(text):
        raise ValueError(f"{where}: unterminated quoted value {text!r}")
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        body = text[1:-1]
        if text[0] == "'":
            return body.replace("''", "'")
        return re.sub(r'\\(["\\])', r"\1", body)
    return text


def _split_flow(body: str) -> List[str]:
    parts, start, depth = [], 0, 0
    for i, ch in _flow_scan(body):
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    parts.append(body[start:])
    return [p.strip() for p in parts if p.strip()]


def _pair(text: str, where: str) -> Tuple[str, str]:
    key, sep, value = text.partition(":")
    if not sep or not key.strip():
        raise ValueError(f"{where}: expected key: value, got {text!r}")
    return key.strip(), _scalar(value, where)


def _item(text: str, where: str) -> Any:
    if text.startswith("{") and text.endswith("}"):
        return dict(_pair(p, where) for p in _split_flow(text[1:-1]))
    if re.match(r"^[A-Za-z_][\w-]*:(\s|$)", text):
        key, value = _pair(text, where)
        return {key: value}
    return _scalar(text, where)


def read_reviewers(path: Path) -> Optional[List[Any]]:
    """`local_reviewers` as a list, or None when the file does not set it."""
    lines = [_strip_comment(raw) for raw in path.read_text().splitlines()]
    entries: Optional[List[Any]] = None
    in_key = key_seen = False
    current: Optional[Dict[str, str]] = None
    dash_indent = -1
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        where = f"{path}:{n}"
        indent = len(line) - len(line.lstrip())
        text = line.strip()
        if indent == 0 and text != "-" and not text.startswith("- "):
            in_key = False
            key, _, value = text.partition(":")
            if key.strip() != "local_reviewers":
                continue
            in_key = key_seen = True
            value = value.strip()
            if value.startswith("[") and value.endswith("]"):
                entries = [_item(p, where) for p in _split_flow(value[1:-1])]
                in_key = False
            elif value:
                raise ValueError(f"{where}: local_reviewers must be a list")
            continue
        if not in_key:
            continue
        if text == "-" or text.startswith("- "):
            item: Any = {} if text == "-" else _item(text[1:].strip(), where)
            entries = (entries or []) + [item]
            current = item if isinstance(item, dict) else None
            dash_indent = indent
        elif current is not None and indent > dash_indent:
            key, value = _pair(text, where)
            current[key] = value
        else:
            raise ValueError(
                f"{where}: unexpected line under local_reviewers: {text!r}"
            )
    if key_seen and entries is None:
        raise ValueError("local_reviewers is set but lists nothing")
    return entries


def resolve_entries(
    entries: List[Any], allow: List[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    reviewers: List[Dict[str, Any]] = []
    ignored: List[Dict[str, str]] = []
    seen = set()
    for entry in entries:
        spec = entry if isinstance(entry, dict) else {"name": entry}
        name = str(spec.get("name") or "").strip()
        command = spec.get("command")
        if not name:
            ignored.append({"name": "", "reason": "entry has no name"})
            continue
        if name in RETIRED:
            ignored.append({"name": name, "reason": RETIRED[name]})
            continue
        if name in seen:
            ignored.append(
                {"name": name, "reason": "duplicate entry; the first one is used"}
            )
            continue
        seen.add(name)
        if command and not NAME_TOKEN.fullmatch(name):
            # Checked before approval counts: an approved command still has
            # its capture paths built from this name.
            ignored.append(
                {
                    "name": name,
                    "reason": "custom reviewer name is not a safe file name "
                    "(lowercase letters, digits and '-')",
                }
            )
            continue
        if command:
            reviewers.append(
                {
                    "name": name,
                    "kind": "custom",
                    "command": command,
                    "approved": command in allow,
                }
            )
        elif name in BUILTINS:
            reviewer: Dict[str, Any] = {"name": name, "kind": "builtin"}
            if spec.get("model"):
                reviewer["model"] = spec["model"]
            reviewers.append(reviewer)
        else:
            ignored.append(
                {"name": name, "reason": "not a built-in reviewer and has no command"}
            )
    return reviewers, ignored


# --- resolution ---------------------------------------------------------------


def builtins(names: Tuple[str, ...]) -> List[Dict[str, Any]]:
    return [{"name": n, "kind": "builtin"} for n in names]


def resolve(
    config: Optional[str], interactive: bool, argv: List[str]
) -> Dict[str, Any]:
    result: Dict[str, Any] = {"mode": None, "interactive": interactive, "flags": None}
    try:
        flags = parse_argv(argv)
    except Refusal as exc:
        result["action"] = f"error {exc}"
        return result
    interactive = interactive and not flags["non_interactive"]
    result.update(interactive=interactive, flags=flags)
    question = conflict(flags)
    if question:
        result["action"] = (
            f"ask-user {question}" if interactive else f"error {question}"
        )
        return result
    try:
        check_reviewer_set(flags)
    except Refusal as exc:
        result["action"] = f"error {exc}"
        return result
    result["mode"] = "local" if flags["local"] else "post" if flags["post"] else "pr"
    if flags["github_actions"]:
        result["mode"] = "github-actions"

    reviewers: List[Dict[str, Any]] = []
    ignored: List[Dict[str, str]] = []
    select, state = "all", "not-read"
    if flags["remote"]:
        pass
    elif flags["reviewer_set"] == "cheap-single":
        reviewers, select = builtins(CHEAP_SINGLE), "first-available"
    else:
        path = Path(config) if config else None
        try:
            entries = read_reviewers(path) if path and path.is_file() else None
        except (OSError, ValueError) as exc:
            result["action"] = f"error cannot read {config}: {exc}"
            return result
        if entries is None:
            state = "absent"
            if interactive:
                result["config"] = state
                result["action"] = (
                    "ask-user No local reviewers are configured. Which of the available"
                    " agents should review (none is a valid answer, and is remembered)?"
                )
                return result
            reviewers = builtins(DEFAULT_AGENTS)
        elif not entries:
            state = "empty"
        else:
            state = "entries"
            reviewers, ignored = resolve_entries(entries, flags["allow_commands"])
            if not interactive:
                for r in [
                    r for r in reviewers if r["kind"] == "custom" and not r["approved"]
                ]:
                    reviewers.remove(r)
                    ignored.append(
                        {
                            "name": r["name"],
                            "reason": "custom command not pre-approved by --allow-command",
                        }
                    )
    result.update(config=state, select=select, reviewers=reviewers, ignored=ignored)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument(
        "--config", help="the .co-review.yml coreview-config-dir.sh located"
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--interactive", dest="interactive", action="store_true", default=True
    )
    mode.add_argument("--non-interactive", dest="interactive", action="store_false")
    ap.add_argument(
        "argv", nargs=argparse.REMAINDER, help="-- then the /co-review arguments"
    )
    args = ap.parse_args(argv)
    rest = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    result = resolve(args.config, args.interactive, rest)
    print(json.dumps(result, indent=2))
    return 1 if str(result.get("action", "")).startswith("error ") else 0


if __name__ == "__main__":
    sys.exit(main())
