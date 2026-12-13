#!/usr/bin/env python3
"""coreview-dispatch.py — build co-review's reviewer input and each reviewer's command.

co-review step 5 used to have the agent stitch the reviewer input together
from three scripts and copy each reviewer's dispatch line out of its playbook,
every round. This script does both, so the command shapes live here rather
than in prose (#1908).

  input    build one run's reviewer input and print where it is
  command  print the exact dispatch for one built-in reviewer

## input

  input (--pr N --repo OWNER/NAME | --local [--base REF]) --head SHA --run ID
        [--raw PATH] [--config YML] [--root DIR] [--requests REVIEWER=PATH]...
        [--dir DIR]

--head must be the full 40-character commit id (64 for a SHA-256 repo); a
short one is refused, since only a full id names one commit. With --pr the
PR's head is read before and after the diff fetch and must equal --head both
times, so the input is the diff of that commit and no other. --raw names a diff
already captured (the read-only fallback's pinned capture) and skips the fetch.
--local diffs the working tree against its merge-base with --base (default
main), untracked files included, and --head must be the checkout's HEAD.

The diff goes through coreview-reviewer-diff.py (generated files stubbed, with
--config and --root passed through), and the conventions come from
coreview-conventions.sh. The input is review_prompt.md, the conventions and the
reviewer diff, in that order, written whole to
<dir>/co-review-input.<run>; a reviewer named in --requests gets its own copy,
<dir>/co-review-input.<run>.<reviewer>, with that file's text before the diff.
<dir> defaults to $HOME/.claude/co-review-input, which names one file on both
sides of the sandbox boundary.

Prints one JSON object: {run, head, input, inputs, raw, reviewer_diff, kept,
omitted, conventions}. `inputs` maps each requested reviewer to its own input.
`omitted` is coreview-reviewer-diff.py's list, the evidence record's
`generated_omitted`. `conventions.status` is `attached`, `absent` (none
installed) or `misconfigured` (AGENT_GUIDANCE_DIR names no plugin root);
`note` carries the resolver's stderr.

Exit: 0 written; 2 usage (a short SHA, a bad run id, a missing --requests
file); 3 the diff is empty; 4 the diff or head could not be read, or the head
moved off --head. Nothing is left at the input path unless it exits 0.

## command

  command REVIEWER --input PATH --run ID [--route ROUTE] [--model M]
          [--neutral DIR] [--fixed-input PATH] [--lock-wait S]
          [--settings FILE]... [--dir DIR] [--json]

Built-in reviewers only (codex, agy, copilot, crush, grok). A custom agent
keeps the approval gate in SKILL.md and `book` is a subagent, so both are
refused (exit 2). On the cli route (the default) it prints the one Bash line
to run: the start stamp, the reviewer's chain, the output capture and the end
stamp, with the stamps at <dir>/<reviewer>.<run>.time and the output at
<dir>/<reviewer>.<run>.out. Each reviewer's tail is byte-for-byte the
exact-match allow-rule its playbook documents (a test holds them together).
agy and grok copy the input to their fixed path under coreview-input-lock.py,
whose exit 3 skips the reviewer.

`<NEUTRAL>` and the fixed `<INPUT>` are the operator's: an explicit flag wins,
then the value the operator's own allow-rule in ~/.claude/settings.json names
(never a repository's settings, which the reviewed repo could write), then the
default below. --settings replaces that file.

On any other route the host launches the reviewer, so it prints JSON instead,
{route, reviewer, dispatch: "host", model, input, output, stamps}; host-managed
grok is skipped (exit 3), because its telemetry and upload checks cover only
the CLI. --json prints the same object on the cli route, with `command` added.

Exit: 0 printed; 2 usage (an unknown or custom reviewer, an unsafe value, a
missing input); 3 skip this reviewer on this route.

Every value spliced into the command sits inside double quotes, so a value
holding `"`, a backtick, a backslash, a newline or a `$` (other than a leading
`$HOME/`) is refused rather than escaped. A home-rooted path is respelled
`$HOME/…`, the spelling the allow-rules match; `~` is refused.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPTS = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPTS.parent
SKILL_DIR = PLUGIN_ROOT / "skills" / "co-review"
RUBRIC = SKILL_DIR / "review_prompt.md"
REVIEWERS_DIR = SKILL_DIR / "reviewers"
CRUSH_CONFIG = REVIEWERS_DIR / "assets" / "crush-readonly.json"
LOCK = SCRIPTS / "coreview-input-lock.py"

# The stdin reviewers' pointer. arms.py (the repo-access trial) imports it, so
# the trial's control arm and ordinary dispatch send the same words.
POINTER = (
    "Review ONLY the rubric and diff on stdin. Do NOT explore the filesystem, "
    "run commands, or retrieve any prior conversation or memory. If stdin is "
    "empty, output exactly NO INPUT and stop. Output findings as file:line, the "
    "issue, and a suggested fix. Read only."
)
# agy reads no stdin, so its pointer names the input file (reviewers/agy.md).
AGY_POINTER = (
    "Your entire input is the file at <INPUT> (a review rubric followed by a "
    "diff). Read that file and review ONLY it. Do NOT explore any other file, "
    "run commands, or retrieve any prior conversation or memory. If that file "
    "is missing or empty, output exactly NO INPUT and stop. Output findings as "
    "file:line, the issue, and a suggested fix. Read only."
)

# Each built-in's pinned model; copilot pins none (its `auto` routing).
PINS = {
    "codex": "gpt-6.1-terra",
    "agy": "Gemini 4 Hydrogen (High)",
    "copilot": None,
    "crush": "hyper/deepseek-v4.1-flash-1017",
    "grok": "grok-4.6",
}
BUILTINS = tuple(PINS)

# Defaults for the operator's paths, used when neither a flag nor an allow-rule
# names one. grok's input must sit inside its <NEUTRAL>.
DEFAULT_NEUTRAL = {
    "codex": "$HOME/.claude/co-review-cwd",
    "crush": "$HOME/.claude/co-review-cwd-crush",
    "grok": "$HOME/.claude/co-review-cwd-grok",
}
DEFAULT_FIXED_INPUT = {
    "agy": "$HOME/.claude/co-review-input/co-review-input.agy",
    "grok": "$HOME/.claude/co-review-cwd-grok/co-review-input.grok",
}

HEX_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
UNSAFE = re.compile(r'["`\\\n\r$]')

EXIT_USAGE = 2
EXIT_EMPTY = 3
EXIT_SKIP = 3
EXIT_READ = 4


class Refused(Exception):
    """A usage error: print the message and exit 2."""


def warn(msg: str) -> None:
    print(f"coreview-dispatch: {msg}", file=sys.stderr)


def home() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def default_dir() -> str:
    return os.path.join(home(), ".claude", "co-review-input")


def expand(path: str) -> str:
    """A `$HOME/…` spelling as the shell will see it."""
    if path.startswith("$HOME/"):
        return home() + path[len("$HOME") :]
    return path


def spell(path: str, what: str) -> str:
    """The path as it goes into a command: absolute, `$HOME/…` when under home."""
    if path.startswith("~"):
        raise Refused(f"{what}: spell a home path $HOME/…, not ~ ({path})")
    if UNSAFE.search(
        path.replace("$HOME/", "", 1) if path.startswith("$HOME/") else path
    ):
        raise Refused(
            f"{what}: refusing a path with a quote, $, backslash or newline: {path!r}"
        )
    if path.startswith("$HOME/"):
        return path
    if not os.path.isabs(path):
        raise Refused(f"{what}: must be an absolute path: {path}")
    norm = os.path.normpath(path)
    h = os.path.normpath(home())
    if norm == h or norm.startswith(h + os.sep):
        return "$HOME" + norm[len(h) :]
    return norm


def safe_value(value: str, what: str) -> str:
    if not value or UNSAFE.search(value):
        raise Refused(
            f"{what}: refusing an empty value or one with a quote, $, backslash or newline: {value!r}"
        )
    return value


def check_run(run: str) -> str:
    if not RUN_ID.fullmatch(run):
        raise Refused(f"--run must match {RUN_ID.pattern}: {run!r}")
    return run


# --- input ------------------------------------------------------------------------


def run_cmd(argv: List[str], **kw: Any) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, **kw)


def pr_head(pr: str, repo: str) -> str:
    p = run_cmd(
        [
            "gh",
            "pr",
            "view",
            pr,
            "--repo",
            repo,
            "--json",
            "headRefOid",
            "--jq",
            ".headRefOid",
        ]
    )
    if p.returncode != 0:
        raise OSError(f"gh pr view {pr}: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout.decode().strip()


def git(*args: str) -> str:
    p = run_cmd(["git", *args])
    if p.returncode != 0:
        raise OSError(
            f"git {' '.join(args)}: {p.stderr.decode(errors='replace').strip()}"
        )
    return p.stdout.decode()


def fetch_raw(args: argparse.Namespace) -> Tuple[bytes, List[str]]:
    """The unified diff to review, and the untracked files to append."""
    if args.raw:
        return Path(args.raw).read_bytes(), []
    if args.local:
        head = git("rev-parse", "HEAD").strip()
        if head != args.head:
            raise OSError(f"HEAD is {head}, not --head {args.head}")
        base = git("merge-base", args.base, "HEAD").strip()
        p = run_cmd(["git", "diff", "--src-prefix=a/", "--dst-prefix=b/", base])
        if p.returncode != 0:
            raise OSError(f"git diff: {p.stderr.decode(errors='replace').strip()}")
        untracked = [
            u
            for u in git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
            if u
        ]
        return p.stdout, untracked
    before = pr_head(args.pr, args.repo)
    if before != args.head:
        raise OSError(f"PR #{args.pr}'s head is {before}, not --head {args.head}")
    p = run_cmd(["gh", "pr", "diff", args.pr, "--repo", args.repo])
    if p.returncode != 0:
        raise OSError(
            f"gh pr diff {args.pr}: {p.stderr.decode(errors='replace').strip()}"
        )
    after = pr_head(args.pr, args.repo)
    if after != args.head:
        raise OSError(f"PR #{args.pr}'s head moved to {after} during the fetch")
    return p.stdout, []


def conventions() -> Tuple[Dict[str, Any], List[bytes]]:
    p = run_cmd(["bash", str(SCRIPTS / "coreview-conventions.sh")])
    note = p.stderr.decode(errors="replace").strip()
    if p.returncode == 0:
        files = [line for line in p.stdout.decode().splitlines() if line]
        return {"status": "attached", "files": files, "note": note}, [
            Path(f).read_bytes() for f in files
        ]
    status = "misconfigured" if p.returncode == 1 else "absent"
    return {"status": status, "files": [], "note": note}, []


def ends_line(part: bytes) -> bytes:
    """A part of the input, ending in a newline so the next part starts a line."""
    return part if not part or part.endswith(b"\n") else part + b"\n"


def write_whole(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def parse_requests(items: List[str]) -> Dict[str, bytes]:
    out: Dict[str, bytes] = {}
    for item in items:
        name, sep, path = item.partition("=")
        if not sep or name not in BUILTINS or not path:
            raise Refused(
                f"--requests takes REVIEWER=PATH with a built-in reviewer: {item!r}"
            )
        try:
            out[name] = Path(path).read_bytes()
        except OSError as exc:
            raise Refused(f"--requests {name}: {exc}")
    return out


def cmd_input(args: argparse.Namespace) -> int:
    if not HEX_SHA.fullmatch(args.head):
        raise Refused(f"--head must be a full commit id, not {args.head!r}")
    check_run(args.run)
    if args.local == bool(args.pr):
        raise Refused("give exactly one of --pr or --local")
    if args.pr and not (args.pr.isdigit() and args.repo and REPO.fullmatch(args.repo)):
        raise Refused("--pr takes a number, with --repo OWNER/NAME")
    requests = parse_requests(args.requests)
    out_dir = args.dir or default_dir()
    os.makedirs(out_dir, exist_ok=True)
    raw_path = os.path.join(out_dir, f"co-review-diff.{args.run}.raw")
    rdiff = os.path.join(out_dir, f"co-review-diff.{args.run}.reviewer")
    base_in = os.path.join(out_dir, f"co-review-input.{args.run}")
    for stale in [base_in] + [f"{base_in}.{r}" for r in requests]:
        if os.path.exists(stale):
            os.remove(stale)

    try:
        raw, untracked = fetch_raw(args)
    except OSError as exc:
        warn(str(exc))
        return EXIT_READ
    if not args.raw:
        write_whole(raw_path, raw)

    argv = [
        sys.executable,
        str(SCRIPTS / "coreview-reviewer-diff.py"),
        "--json",
        "--out",
        rdiff,
    ]
    if args.config:
        argv += ["--config", args.config]
    if args.root:
        argv += ["--root", args.root]
    for u in untracked:
        argv += ["--untracked", u]
    p = run_cmd(argv, input=raw)
    sys.stderr.write(p.stderr.decode(errors="replace"))
    if p.returncode == EXIT_EMPTY:
        return EXIT_EMPTY
    if p.returncode != 0:
        return EXIT_READ
    report = json.loads(p.stdout.decode())

    conv, conv_bytes = conventions()
    head = b"".join(ends_line(b) for b in [RUBRIC.read_bytes(), *conv_bytes])
    diff = Path(rdiff).read_bytes()
    write_whole(base_in, head + diff)
    inputs = {}
    for name, text in requests.items():
        inputs[name] = f"{base_in}.{name}"
        write_whole(inputs[name], head + ends_line(text) + diff)

    print(
        json.dumps(
            {
                "run": args.run,
                "head": args.head,
                "input": base_in,
                "inputs": inputs,
                "raw": args.raw or raw_path,
                "reviewer_diff": rdiff,
                "kept": report.get("kept"),
                "omitted": report.get("omitted", []),
                "conventions": conv,
            },
            indent=2,
        )
    )
    return 0


# --- the operator's paths ----------------------------------------------------------


def _drift() -> Any:
    spec = importlib.util.spec_from_file_location(
        "coreview_rule_drift", SCRIPTS / "coreview-rule-drift.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def user_rules(paths: Optional[List[str]]) -> List[str]:
    files = (
        [Path(p) for p in paths]
        if paths
        else [Path(home()) / ".claude" / "settings.json"]
    )
    rules: List[str] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        allow = (
            data.get("permissions", {}).get("allow", [])
            if isinstance(data, dict)
            else []
        )
        if isinstance(allow, list):
            rules.extend(r for r in allow if isinstance(r, str))
    return rules


def from_rules(reviewer: str, rules: List[str]) -> Dict[str, List[str]]:
    """Each placeholder's values in the operator's rules for this reviewer.

    Only the reviewer's own templates count: `mkdir -p "<NEUTRAL>"` is shared
    by codex, crush and grok, so it says nothing about whose directory it is."""
    drift = _drift()
    found: Dict[str, List[str]] = {}
    for template in drift.parse_templates(REVIEWERS_DIR / f"{reviewer}.md"):
        if template.startswith("Bash(mkdir "):
            continue
        rx, names = drift.template_to_regex(template)
        for rule in rules:
            m = rx.match(rule)
            if not m:
                continue
            # A synced settings file carries other machines' rules too: a rule
            # none of whose paths has a parent here is one of those. Judge the
            # rule whole, not each path: grok's <INPUT> sits inside <NEUTRAL>,
            # which only the dispatch's own mkdir creates.
            if not any(
                os.path.isdir(os.path.dirname(expand(v).rstrip("/")))
                for v in m.groups()
            ):
                continue
            for name, value in zip(names, m.groups()):
                seen = found.setdefault(name, [])
                if expand(value) not in [expand(v) for v in seen]:
                    seen.append(value)
    return found


def pick(flag: Optional[str], found: List[str], default: str, what: str) -> str:
    if flag:
        return spell(flag, what)
    if found:
        if len(found) > 1:
            choice = default if default in found else found[0]
            warn(
                f"{what}: allow-rules name {len(found)} paths ({', '.join(found)}); using {choice}"
            )
            return spell(choice, what)
        return spell(found[0], what)
    return spell(default, what)


# --- command -----------------------------------------------------------------------


def q(s: str) -> str:
    return f'"{s}"'


def chain(
    reviewer: str, args: argparse.Namespace, inp: str, out: str, model: Optional[str]
) -> str:
    found = (
        from_rules(reviewer, user_rules(args.settings)) if reviewer != "copilot" else {}
    )
    lock_tail = f" --wait {args.lock_wait:g}" if args.lock_wait is not None else ""
    lock = f"python3 {q(str(LOCK))} {reviewer}{lock_tail}"

    if reviewer == "codex":
        n = pick(
            args.neutral,
            found.get("<NEUTRAL>", []),
            DEFAULT_NEUTRAL["codex"],
            "<NEUTRAL>",
        )
        return (
            f"mkdir -p {q(n)} && cd {q(n)} && cat {q(inp)} | codex exec --skip-git-repo-check "
            f"--sandbox read-only -c project_doc_max_bytes=0 --model {q(model or '')} {q(POINTER)} > {q(out)}"
        )
    if reviewer == "agy":
        fixed = pick(
            args.fixed_input,
            found.get("<INPUT>", []),
            DEFAULT_FIXED_INPUT["agy"],
            "<INPUT>",
        )
        fixed_dir = os.path.dirname(fixed)
        if not args.fixed_input:
            fixed_dir = pick(
                None, found.get("<INPUT-DIR>", []), fixed_dir, "<INPUT-DIR>"
            )
        return (
            f"{lock} && cat {q(inp)} > {q(fixed)} && agy --sandbox --add-dir {q(fixed_dir)} "
            f"-p {q(AGY_POINTER.replace('<INPUT>', fixed))} --model {q(model or '')} > {q(out)} 2>&1"
        )
    if reviewer == "copilot":
        tail = f" --model {q(model)}" if model else ""
        return f"[ -s {q(inp)} ] && cat {q(inp)} | copilot -s --no-ask-user --no-custom-instructions{tail} > {q(out)} 2>&1"
    if reviewer == "crush":
        n = pick(
            args.neutral,
            found.get("<NEUTRAL>", []),
            DEFAULT_NEUTRAL["crush"],
            "<NEUTRAL>",
        )
        return (
            f"mkdir -p {q(n)} && cat {q(spell(str(CRUSH_CONFIG), 'crush config'))} > {q(n + '/crush.json')} && "
            f"cat {q(inp)} | crush run --cwd {q(n)} -q -m {q(model or '')} {q(POINTER)} > {q(out)} 2>&1"
        )
    # grok
    n = pick(
        args.neutral, found.get("<NEUTRAL>", []), DEFAULT_NEUTRAL["grok"], "<NEUTRAL>"
    )
    fixed_default = (
        n + "/co-review-input.grok" if args.neutral else DEFAULT_FIXED_INPUT["grok"]
    )
    fixed = pick(args.fixed_input, found.get("<INPUT>", []), fixed_default, "<INPUT>")
    if os.path.dirname(expand(fixed)) != expand(n):
        raise Refused(
            f"grok's <INPUT> ({fixed}) must sit directly inside its <NEUTRAL> ({n})"
        )
    return (
        f"mkdir -p {q(n)} && {lock} && cat {q(inp)} > {q(fixed)} && [ -s {q(fixed)} ] && "
        f"grok --cwd {q(n)} --sandbox strict --permission-mode auto --tools read_file "
        f"--prompt-file {q(fixed)} --model {q(model or '')} > {q(out)} 2>&1"
    )


def cmd_command(args: argparse.Namespace) -> int:
    reviewer = args.reviewer
    if reviewer == "book":
        raise Refused(
            "book is a subagent, not a command: dispatch it per reviewers/book.md"
        )
    if reviewer not in BUILTINS:
        raise Refused(
            f"{reviewer!r} is not a built-in reviewer; a custom command keeps SKILL.md's approval gate"
        )
    check_run(args.run)
    if not re.fullmatch(r"[a-z0-9-]+", args.route):
        raise Refused(f"--route must be a route name: {args.route!r}")
    model = safe_value(args.model, "--model") if args.model else PINS[reviewer]
    if (
        not os.path.isfile(expand(args.input))
        or os.path.getsize(expand(args.input)) == 0
    ):
        raise Refused(
            f"--input {args.input} is missing or empty; build it with `input` first"
        )
    out_dir = args.dir or default_dir()
    stamps = os.path.join(out_dir, f"{reviewer}.{args.run}.time")
    output = os.path.join(out_dir, f"{reviewer}.{args.run}.out")
    obj: Dict[str, Any] = {
        "route": args.route,
        "reviewer": reviewer,
        "model": model,
        "input": expand(args.input),
        "output": output,
        "stamps": stamps,
    }
    if args.route != "cli":
        if reviewer == "grok":
            warn(
                "host-managed grok is skipped: its telemetry and upload checks cover only the CLI"
            )
            return EXIT_SKIP
        obj["dispatch"] = "host"
        print(json.dumps(obj, indent=2))
        return 0
    inp = spell(args.input, "--input")
    t = q(spell(stamps, "stamps"))
    line = f"date +%s > {t}; {chain(reviewer, args, inp, spell(output, 'output'), model)}; date +%s >> {t}"
    if args.json:
        obj["dispatch"] = "cli"
        obj["command"] = line
        print(json.dumps(obj, indent=2))
    else:
        print(line)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0] if __doc__ else None
    )
    sub = parser.add_subparsers(dest="verb", required=True)

    pi = sub.add_parser("input", help="build one run's reviewer input")
    pi.add_argument("--pr")
    pi.add_argument("--repo")
    pi.add_argument("--local", action="store_true")
    pi.add_argument("--base", default="main")
    pi.add_argument("--head", required=True)
    pi.add_argument("--run", required=True)
    pi.add_argument("--raw")
    pi.add_argument("--config")
    pi.add_argument("--root")
    pi.add_argument("--requests", action="append", default=[])
    pi.add_argument("--dir")

    pc = sub.add_parser("command", help="print one reviewer's dispatch")
    pc.add_argument("reviewer")
    pc.add_argument("--input", required=True)
    pc.add_argument("--run", required=True)
    pc.add_argument("--route", default="cli")
    pc.add_argument("--model")
    pc.add_argument("--neutral")
    pc.add_argument("--fixed-input")
    pc.add_argument("--lock-wait", type=float)
    pc.add_argument("--settings", action="append")
    pc.add_argument("--dir")
    pc.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        return cmd_input(args) if args.verb == "input" else cmd_command(args)
    except Refused as exc:
        warn(str(exc))
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
