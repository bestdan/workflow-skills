# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml==6.0.2"]
# ///
"""Repo-native structural & consistency validator for the workflow-skills plugin.

Dev/CI-only tooling — this script is never loaded by Claude Code as a plugin
component and never reaches plugin consumers at runtime. It enforces the
repo-specific rules that `claude plugin validate` and `dprint` don't cover:
frontmatter shape, name == directory, manifest version sync, task-file
frontmatter under dev_docs/tasks/, and the README component-count sentence.

Run via: `uv run scripts/validate.py [task_dir]` (deps are hash-locked in
validate.py.lock). Every check except the task-file frontmatter checks always
runs against this repo's own tree (ROOT, derived from __file__) — those are
plugin-repo structural rules, not something a consumer repo has. The task-file
checks run against `task_dir` if given, else default to `ROOT/dev_docs/tasks`
(this repo's own tasks — preserves today's CI behavior). Passing a consumer
repo's task dir here is how `/doctor` validates the *consumer's* cards instead
of the plugin's own — see commands/doctor.md check 4.

Exits 0 when clean, 1 with a list of `path: message` failures otherwise.

Length policy: `description` is capped at 1024 chars (Anthropic skill-authoring
hard limit); Claude Code itself truncates description+when_to_use at 1536.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9-]+$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
# "<" and ">" are matched so a documentation placeholder
# (${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/<script>.py, linear-common.md)
# is captured whole and skipped below. Excluding them instead ends the match at
# the "<" and checks the parent directory, which passes silently when it exists
# and otherwise reports a path nobody wrote. The trailing class still excludes
# "." so a reference ending a sentence doesn't capture the period.
PLUGIN_ROOT_REF_RE = re.compile(
    r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_./<>-]*[A-Za-z0-9_/<>-])"
)
# --- dev_docs/ documentation references ---
# A skill or command body that points the user at a dev_docs/ file is handing
# out a path in runtime prompt text: when the target is gone the agent reports
# a missing file mid-session, which is a behavior change rather than a 404
# someone shrugs at. Nothing else in the gate checks these — see
# https://github.com/bestdan/workflow-skills/issues/774.
#
# Most dev_docs/ references are not ours to check. The skills create and read
# these trees in the *consumer's* repo, where they legitimately do not exist
# here, so the prefixes below are exempt.
DEV_DOCS_CONSUMER_PREFIXES = (
    "dev_docs/tasks",  # /add-task cards, /plan-with-docs plan dirs, task config
    "dev_docs/co-review",  # /co-review config and ledger
    "dev_docs/orchestrate-coders",  # /orchestrate-coders .coders.yml
    "dev_docs/todos",  # legacy card dirs, both spellings, pre-tasks/
    "dev_docs/todo",
    # The research-spike tutorial walks a disposable tree under two example
    # project names; every path beneath them is illustrative, never shipped.
    "dev_docs/research/onboarding",
    "dev_docs/research/demo",
)
# Repo-root-relative mentions. The lookbehind excludes a leading "/" or "." so
# each other form is left to the check that owns it: "${CLAUDE_PLUGIN_ROOT}/
# dev_docs/..." to PLUGIN_ROOT_REF_RE above, and "../dev_docs/..." to
# DEV_DOCS_LINK_RE below. Shell-expansion forms ("$ROOT/dev_docs/...",
# "$(...)/dev_docs/...") also put a "/" before dev_docs, so they are skipped
# here too.
DEV_DOCS_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_/.-])(dev_docs/[A-Za-z0-9_./<>*-]*[A-Za-z0-9_/<>*-])"
)
# Relative markdown links resolve against the linking file's own directory
# rather than ROOT, so a link carrying the wrong number of "../" is a distinct
# failure that the repo-root form above cannot see. The destination stops at
# whitespace as well as at ")" and "#": a link may carry an optional title —
# [doc](../dev_docs/x.md "details") — and swallowing that into the path turns
# a valid link into a false failure. Only "../" destinations are checked: a
# "./dev_docs/..." or bare "dev_docs/..." link cannot resolve from these files'
# depth anyway, and none exists, so that form is a known gap, not an oversight.
DEV_DOCS_LINK_RE = re.compile(r"\]\((\.\./[^)\s]*dev_docs/[^)#\s]*)")
# --- wording runtime prose must not carry ---
# Each row is (paths, pattern, what the wording is). A path is a file, or a
# directory scanned whole, so a reference file added later is covered without
# anyone registering it. These are the repo's absence pins on prompt text, kept
# as one table here rather than one grep per test file; a pin on wording that
# must be PRESENT does not belong here, because it fails on every intended
# edit and on no bug.
_TIME_OF_DAY = (
    "overnight|tonight|3am|goes to bed|user wakes to|whole night|morning report"
    "|morning summary|morning handoff|morning reader|next morning|multi-night"
    "|light nights"
)
FORBIDDEN_WORDING = (
    # Every auto-pilot guarantee serves a run with no human attached, which
    # holds at 10am as much as at night. Time-of-day framing produced real
    # design errors, so it is guarded rather than just edited out.
    (
        (
            "skills/auto-pilot",
            "commands/auto-pilot.md",
            "dev_docs/auto-pilot.md",
            "dev_docs/auto-pilot-hardening.md",
            "skills/deliver-task",
        ),
        re.compile(rf"(?<!\w)(?:{_TIME_OF_DAY})(?!\w)", re.IGNORECASE),
        "time-of-day framing: an auto-pilot run is unattended, not nocturnal, "
        "so say what the run needs with no human attached",
    ),
    # The skill was written from a user-level copy of the same reference that
    # described one machine's own setup; plugin users have none of it (#933).
    (
        ("skills/pinned-checkout",),
        re.compile(r"dotfiles|bestdan|DOTFILES_"),
        "owner-specific setup that a plugin user does not have",
    ),
    (
        ("skills/pinned-checkout",),
        re.compile(r"switch -C|--no-track"),
        "a worktree route: skills/worktree-entry is that material's one home, "
        "so link to it",
    ),
    # Moved from a personal config whose teardown half named `dli` recipes.
    (
        ("skills/worktree-entry/SKILL.md",),
        re.compile(r"(?<![A-Za-z0-9_])dli(?![A-Za-z0-9_])|just --justfile"),
        "a dli/just recipe this plugin does not ship",
    ),
)
# A `workflow-skills:<name>` pointer in a script's output or a prompt tells an
# agent to load that skill, command or agent, so one that names nothing dead-
# ends mid-session (#933).
COMPONENT_POINTER_RE = re.compile(r"workflow-skills:([a-z0-9]+(?:-[a-z0-9]+)*)")
# --- shell logic in runtime markdown ---
# A fenced shell block in a skill/command/handler/agent body is runtime prompt
# text. `scripts/lint-shell.sh` globs only `*.sh`/`*.bash`/`*.bats` from
# `git ls-files`, so nothing in the gate ever syntax-checks, shellchecks or runs
# such a block — see the "Logic goes in a typed file" section of CONTRIBUTING.md
# for the incident that produced this check.
SHELL_FENCE_RE = re.compile(r"^\s*```(bash|sh|shell|zsh)\s*$")
SHELL_OPENER_RE = re.compile(r"^\s*(if|for|while|until|case)\s")
# The prose filter. Several fenced `bash` blocks here are not shell at all —
# `repo-pr-execute.md` and `repo-pr.md` are `claude --remote "..."` prompt
# payloads, English with placeholders — and their sentences start with the words
# "if", "for" and "while" often enough that opener-counting alone flags them
# (measured: 11 hits in a block with zero lines of shell). A bare `fi`/`done`/
# `esac` on its own line is the thing English never writes, so requiring one is
# what separates a program from a paragraph. It also exempts guarded one-liners
# for free: `if ...; then ...; fi` keeps its terminator on the opener's line.
SHELL_TERMINATOR_RE = re.compile(r"^\s*(fi|done|esac)\s*(;|&&|\|\||#.*)?\s*$")
# One multi-line construct still reads inline; two openers is a program.
SHELL_OPENER_MAX = 1
# The second shape: no control flow at all, but a pipeline doing the work. A
# block like `refs=$(git ls-remote ...) || exit 1` followed by
# `grep | cut | sed` shipped four defects in a row (a greedy sed, a masked exit
# status, grep exiting 1 on no match, a raw-line comparison) while the opener
# count above saw nothing. Only shell-level syntax counts — see shell_code(): a
# raw `|` count also flags pipes inside quoted jq/regex strings, `<a|b|c>`
# placeholders and `|| true` fallbacks, none of them a pipeline.
SHELL_PIPE_MAX = 2
SHELL_PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)")
# Exit-status handling: a guard that ends the script. `|| true` and `|| echo`
# fallbacks are deliberately absent — CONTRIBUTING.md names a one-liner with a
# `||` fallback as fine inline.
SHELL_EXIT_GUARD_RE = re.compile(r"\|\|\s*(exit|return)\b")
# A `<a|b c>` placeholder: words, single spaces between them, and `|` with no
# space beside it. A space beside a `|` is what keeps a redirect pair such as
# `jq . <in.json | sort >out` from matching and hiding its pipes.
SHELL_PLACEHOLDER_ALT = r"[A-Za-z][^\s<>|]*(?: [^\s<>|]+)*"
SHELL_PLACEHOLDER_RE = re.compile(
    rf"<{SHELL_PLACEHOLDER_ALT}(?:\|{SHELL_PLACEHOLDER_ALT})*>"
)
SHELL_HEREDOC_RE = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_]\w*)\2")
# Blocks that predate the check, with the count they are allowed to keep. A new
# offending block anywhere — including a third one here — fails. Shrink an entry
# when you extract one; never raise one to make a new block pass.
#
# skills/local-review/SKILL.md: real logic, but written against a literal
# `<scratch>` placeholder, so it is not valid shell and needs parameterising
# before it can move to a file. Declared out of scope by
# https://github.com/bestdan/workflow-skills/issues/465.
SHELL_LOGIC_ALLOWLIST = {"skills/local-review/SKILL.md": 2}

DESC_MAX = 1024
BODY_MAX_LINES = 500
BODY_WARN_LINES = 450
# A byte budget replaces the line cap for skills whose line count stops
# tracking context cost. co-review's SKILL.md loads on every co-review run and
# has lines thousands of bytes long, so 500 lines could carry any number of
# bytes. Counted over the whole file as UTF-8, frontmatter included; the line
# cap stays on for it as a warning only. Set to the file's size on main when
# the budget landed (#944): lower it in the PR that shrinks the file, and raise
# it only in a PR that says why the growth is worth every run's context.
CO_REVIEW_MAX_BYTES = 108305
SKILL_BYTE_BUDGETS = {"co-review": CO_REVIEW_MAX_BYTES}
FIBONACCI = {1, 2, 3, 5}
TASK_PRIORITIES = {"low", "medium", "high", "urgent"}
EPIC_STATUSES = {"active", "done", "abandoned"}
TASK_STATUSES = {
    "new",
    "needs_refinement",
    "ready",
    "in_progress",
    "blocked",
    "needs_review",
    "done",
}
# Non-epic required fields per "Field reference" in skills/task/SKILL.md —
# the canonical source; kept in sync with that table, not re-derived.
REQUIRED_TASK_FIELDS = (
    "title",
    "priority",
    "size",
    "status",
    "created",
    "source_branch",
    "related_files",
    "expires",
)
# Mirrors scripts/task-scan.py's TERMINAL_STATUSES — a card stops counting as
# "expired" once it reaches a terminal status, `done` today.
TERMINAL_STATUSES = {"done"}

errors: list[str] = []
warnings: list[str] = []


def err(path, msg: str) -> None:
    errors.append(f"{path}: {msg}")


def warn(path, msg: str) -> None:
    warnings.append(f"{path}: {msg}")


def split_frontmatter(path: Path):
    """Return (data, body). data is a dict, or an Exception if YAML is invalid,
    or None if there is no frontmatter block."""
    text = path.read_text()
    if not text.startswith("---"):
        return None, text
    m = re.search(r"\n---\s*\n", text)
    if not m:
        return None, text
    try:
        data = yaml.safe_load(text[3 : m.start()]) or {}
    except yaml.YAMLError as e:
        return e, text[m.end() :]
    return data, text[m.end() :]


def check_name(path, name, field: str = "name") -> None:
    if not isinstance(name, str) or not name:
        err(path, f"{field} must be a non-empty string")
        return
    if not NAME_RE.match(name):
        err(path, f"{field} '{name}' must match ^[a-z0-9-]+$")
    if len(name) > 64:
        err(path, f"{field} '{name}' exceeds 64 chars")
    if "claude" in name.lower() or "anthropic" in name.lower():
        err(path, f"{field} '{name}' must not contain 'claude' or 'anthropic'")


def check_description(path, desc) -> None:
    if not isinstance(desc, str) or not desc.strip():
        err(path, "description must be a non-empty string")
        return
    if len(desc) > DESC_MAX:
        err(path, f"description is {len(desc)} chars (max {DESC_MAX})")


def rel(p: Path) -> Path:
    return p.relative_to(ROOT)


def parse_date(v) -> datetime.date | None:
    """YAML parses unquoted ISO dates (`created: 2026-03-23`) into
    datetime.date already; a quoted string needs an explicit parse. Mirrors
    scripts/task-scan.py's parse_date."""
    if isinstance(v, datetime.datetime):
        # PyYAML parses an unquoted timestamp (`expires: 2026-07-20T12:00:00`)
        # into datetime.datetime, a date subclass — returning it as-is would
        # make `expires < today` (a date) raise TypeError later. A timestamp is
        # not a valid task `expires` value, so reject it as a bad date.
        return None
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str):
        try:
            return datetime.date.fromisoformat(v.strip())
        except ValueError:
            return None
    return None


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "task_dir",
    nargs="?",
    default=None,
    help="Directory to validate task-file frontmatter in (default: "
    "ROOT/dev_docs/tasks, this repo's own tasks)",
)
args = parser.parse_args()
task_dir = Path(args.task_dir) if args.task_dir else ROOT / "dev_docs" / "tasks"


def rel_task(p: Path) -> Path:
    """Like rel(), but relative to task_dir's parent — task_dir may be
    outside ROOT when an explicit consumer-repo dir is passed."""
    try:
        return p.relative_to(ROOT)
    except ValueError:
        return p.relative_to(task_dir.parent)


# --- skills ---
skill_dirs = sorted(p for p in (ROOT / "skills").iterdir() if p.is_dir())
for d in skill_dirs:
    sk = d / "SKILL.md"
    if not sk.exists():
        err(rel(d), "missing SKILL.md")
        continue
    data, body = split_frontmatter(sk)
    if not isinstance(data, dict):
        err(rel(sk), f"missing or unparseable frontmatter: {data}")
        continue
    check_description(rel(sk), data.get("description"))
    if "name" in data:
        check_name(rel(sk), data["name"])
        if data["name"] != d.name:
            err(rel(sk), f"name '{data['name']}' != directory '{d.name}'")
    n_lines = body.count("\n") + 1
    byte_budget = SKILL_BYTE_BUDGETS.get(d.name)
    if byte_budget is not None:
        n_bytes = len(sk.read_bytes())
        if n_bytes > byte_budget:
            err(
                rel(sk),
                f"is {n_bytes} bytes, over its budget of {byte_budget} "
                "(whole file, UTF-8, frontmatter included). Delete text that "
                "restates a rule stated elsewhere first, and record the ablation "
                "that shows the deletion changes no behavior (evals/ablation/). "
                "Move content to references/ only when a run reaches it on one "
                "branch. Raise the budget only in a PR that says why the growth "
                "is worth its cost on every run",
            )
        if n_lines > BODY_MAX_LINES:
            warn(
                rel(sk),
                f"body is {n_lines} lines (over {BODY_MAX_LINES}; advisory "
                "here — the byte budget is this skill's cap)",
            )
    elif n_lines > BODY_MAX_LINES:
        err(rel(sk), f"body is {n_lines} lines (max {BODY_MAX_LINES})")
    elif n_lines > BODY_WARN_LINES:
        warn(
            rel(sk),
            f"body is {n_lines} lines (warn above {BODY_WARN_LINES}, "
            f"hard cap {BODY_MAX_LINES}) — move content to references/ before it's full",
        )

# --- commands (top-level only) ---
# commands/handlers/*.md are reference procedures bundled into the task skill,
# not slash commands, and are intentionally skipped. The CLI still discovers
# them as commands, so each carries a stub frontmatter that satisfies
# `claude plugin validate --strict` and hides it from both callers:
# disable-model-invocation: true (Claude's routing) and user-invocable: false
# (the / menu).
command_files = sorted((ROOT / "commands").glob("*.md"))
for c in command_files:
    data, _ = split_frontmatter(c)
    if not isinstance(data, dict):
        err(rel(c), f"missing or unparseable frontmatter: {data}")
        continue
    check_description(rel(c), data.get("description"))
    at = data.get("allowed-tools")
    if at is not None and not isinstance(at, (str, list)):
        err(rel(c), "allowed-tools must be a string or list")

# --- agents ---
agent_files = sorted((ROOT / "agents").glob("*.md"))
for a in agent_files:
    data, _ = split_frontmatter(a)
    if not isinstance(data, dict):
        err(rel(a), f"missing or unparseable frontmatter: {data}")
        continue
    if "name" in data:
        check_name(rel(a), data["name"])
    else:
        err(rel(a), "missing name")
    check_description(rel(a), data.get("description"))
    if not data.get("tools"):
        err(rel(a), "missing tools")

# --- plugin-root script paths ---
# Skills/commands are markdown instruction files an agent reads at runtime; a
# stale ${CLAUDE_PLUGIN_ROOT}/<path> reference surfaces as "file not found" in
# a user's session and is otherwise invisible to CI.
BARE_ASSET_RUN_RE = re.compile(
    r"\b(?:python3|bash|sh|uv run)(?:\s+-\S+)*\s+[\"']?commands/handlers/assets/"
)
plugin_root_ref_files = sorted(
    [
        *(ROOT / "skills").rglob("*.md"),
        *(ROOT / "commands").rglob("*.md"),
        *(ROOT / "agents").rglob("*.md"),
    ]
)
for f in plugin_root_ref_files:
    for n, line in enumerate(f.read_text().splitlines(), start=1):
        for ref in PLUGIN_ROOT_REF_RE.finditer(line):
            captured = ref.group(1)
            if "<" in captured:
                continue  # a <placeholder>, not a literal path
            if not (ROOT / captured).exists():
                err(
                    rel(f),
                    f"line {n}: ${{CLAUDE_PLUGIN_ROOT}}/{captured} does not exist",
                )
        # A bare asset invocation runs from the consumer repo's cwd, where the
        # plugin's commands/handlers/assets/ does not exist.
        if BARE_ASSET_RUN_RE.search(line):
            err(
                rel(f),
                f"line {n}: runs a plugin asset by a bare path — write "
                f'"${{CLAUDE_PLUGIN_ROOT}}/commands/handlers/assets/<name>", which '
                f"resolves from any cwd",
            )

# --- bare handler paths in command and skill bodies ---
# Claude Code substitutes ${CLAUDE_PLUGIN_ROOT} into command and SKILL.md text,
# so a prefixed handler path names the running plugin. A bare
# commands/handlers/... does not resolve from a consumer repo: the agent Globs,
# finds the installed copy under ~/.claude/plugins/cache/, and under
# --plugin-dir silently runs released code instead of the checkout.
# Handler files and references/ are Read later and never substituted, so they
# are out of scope. "*/" allows a Glob fallback; the unbraced
# $CLAUDE_PLUGIN_ROOT/ is the shell spelling do-tasks inlines into remote
# prompts, where the dispatched session's own environment expands it.
BARE_HANDLER_RE = re.compile(
    r"(?<!\$\{CLAUDE_PLUGIN_ROOT\}/)(?<!\$CLAUDE_PLUGIN_ROOT/)(?<!\*/)commands/handlers/"
)
for f in [*command_files, *sorted((ROOT / "skills").glob("*/SKILL.md"))]:
    lines = f.read_text().splitlines()
    start = 0
    if lines and lines[0] == "---":
        start = next((i + 1 for i in range(1, len(lines)) if lines[i] == "---"), 0)
    for n, line in enumerate(lines[start:], start=start + 1):
        if BARE_HANDLER_RE.search(line):
            err(
                rel(f),
                f"line {n}: names commands/handlers/... by a bare relative path "
                "— write ${CLAUDE_PLUGIN_ROOT}/commands/handlers/...",
            )

# --- dev_docs/ documentation references ---
# Same scan set as above: the bodies an agent actually reads at runtime.
for f in plugin_root_ref_files:
    for n, line in enumerate(f.read_text().splitlines(), start=1):
        for ref in DEV_DOCS_REF_RE.finditer(line):
            captured = ref.group(1)
            if "<" in captured or "*" in captured:
                continue  # a <placeholder> or a glob, not a literal path
            stem = captured.rstrip("/")
            if any(
                stem == p or stem.startswith(p + "/")
                for p in DEV_DOCS_CONSUMER_PREFIXES
            ):
                continue  # a tree the skill creates in the consumer's repo
            if not (ROOT / captured).exists():
                err(rel(f), f"line {n}: {captured} does not exist")
        for link in DEV_DOCS_LINK_RE.finditer(line):
            target = link.group(1)
            if "<" in target or "*" in target:
                continue
            # Containment, not just existence. An over-deep "../" that lands on
            # a real dev_docs path *outside* the repo would otherwise be
            # accepted, making the verdict depend on what sits beside the
            # checkout rather than on the repo. .resolve() follows symlinks, so
            # a dev_docs/ symlinked out of the tree is rejected on the same
            # grounds.
            resolved = (f.parent / target).resolve()
            if not (resolved.is_relative_to(ROOT) and resolved.exists()):
                err(rel(f), f"line {n}: relative link {target} does not resolve")


# --- wording runtime prose must not carry ---
for pin_paths, pin_re, pin_what in FORBIDDEN_WORDING:
    pin_present = [ROOT / p for p in pin_paths if (ROOT / p).exists()]
    # A rename must not silently retire a pin, so a path that is gone while its
    # siblings remain is an error. All absent is the quiet case: the tree does
    # not ship that surface at all.
    if pin_present:
        for p in pin_paths:
            if not (ROOT / p).exists():
                err(p, "is scanned for forbidden wording but does not exist")
    for top in pin_present:
        for f in sorted(top.rglob("*")) if top.is_dir() else [top]:
            if not f.is_file():
                continue
            pin_lines = f.read_text(errors="replace").splitlines()
            for n, line in enumerate(pin_lines, start=1):
                hit = pin_re.search(line)
                if hit:
                    err(rel(f), f"line {n}: '{hit.group(0)}' is {pin_what}")

# --- workflow-skills:<name> pointers ---
component_names = (
    {d.name for d in skill_dirs}
    | {c.stem for c in command_files}
    | {a.stem for a in agent_files}
)
pointer_files = [
    *plugin_root_ref_files,
    *(
        f
        for pat in ("*.py", "*.sh")
        for f in sorted((ROOT / "scripts").glob(pat))
        if not f.name.startswith(("test_", "test-")) and f.name != "validate.py"
    ),
]
for f in pointer_files:
    for n, line in enumerate(f.read_text().splitlines(), start=1):
        for ref in COMPONENT_POINTER_RE.finditer(line):
            if ref.group(1) not in component_names:
                err(
                    rel(f),
                    f"line {n}: {ref.group(0)} names no skill, command or agent",
                )


# --- shell logic in runtime markdown ---
# Reuses plugin_root_ref_files: the same skills/commands/agents bodies, which is
# exactly the set an agent executes at runtime.
def shell_code(block: str) -> str:
    """Return the block with quoted strings, comments, heredoc bodies and
    <placeholders> removed.

    What is left is the shell-level syntax, so a `|` that survives is a pipe.
    Quote state carries across lines, which is what drops a multi-line
    `claude --remote "..."` prompt payload whole. A `$(...)` inside double
    quotes is shell code again, so `x="$(a | b)"` keeps its pipe. A heredoc
    opens only at shell level, so a `<<` inside quotes or a comment is not one;
    a heredoc whose terminator never comes keeps its lines, so the miss cannot
    hide pipes.
    """
    block = SHELL_PLACEHOLDER_RE.sub("", block)
    out: list[str] = []
    heredocs: list[tuple[str, bool]] = []
    n = len(block)

    def scan(i: int, in_subst: bool) -> int:
        """Copy shell-level code from i; inside a `$(`, stop past its `)`."""
        nonlocal heredocs
        depth = 0
        while i < n:
            c = block[i]
            if in_subst and c == ")" and depth == 0:
                return i + 1
            if block.startswith("<<<", i):
                out.append("<<<")
                i += 3
            elif c == "<" and (m := SHELL_HEREDOC_RE.match(block, i)):
                heredocs.append((m.group(3), m.group(1) == "-"))
                i = m.end()
            elif c == "\n" and heredocs:
                out.append(c)
                i += 1
                for word, dash in heredocs:
                    body = i
                    while i < n:
                        end = block.find("\n", i)
                        line = block[i:] if end < 0 else block[i:end]
                        i = n if end < 0 else end + 1
                        if (line.lstrip("\t") if dash else line) == word:
                            break
                    else:
                        i = body
                heredocs = []
            elif c == "\\":
                i += 2
            elif c == "'":
                end = block.find("'", i + 1)
                i = n if end < 0 else end + 1
            elif c == '"':
                i += 1
                while i < n and block[i] != '"':
                    if block.startswith("$(", i):
                        out.append(" ")
                        i = scan(i + 2, True)
                        out.append(" ")
                    else:
                        i += 2 if block[i] == "\\" else 1
                i += 1
            elif c == "#" and (i == 0 or block[i - 1] in " \t\n;|&()"):
                end = block.find("\n", i)
                i = n if end < 0 else end
            else:
                depth += {"(": 1, ")": -1}.get(c, 0)
                out.append(c)
                i += 1
        return i

    scan(0, False)
    return "".join(out)


def shell_logic_blocks(text: str):
    """Yield (start_line, reason) for each fenced shell block with logic."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if SHELL_FENCE_RE.match(lines[i]):
            i += 1
            start = i
            openers = 0
            terminators = 0
            while i < len(lines) and not lines[i].strip().startswith("```"):
                if SHELL_OPENER_RE.match(lines[i]):
                    openers += 1
                if SHELL_TERMINATOR_RE.match(lines[i]):
                    terminators += 1
                i += 1
            code = shell_code("\n".join(lines[start:i]))
            pipes = len(SHELL_PIPE_RE.findall(code))
            if openers > SHELL_OPENER_MAX and terminators:
                yield (
                    start,
                    (
                        f"carries {openers} control-flow statements (max {SHELL_OPENER_MAX})"
                    ),
                )
            elif pipes > SHELL_PIPE_MAX:
                yield start, f"carries {pipes} pipes (max {SHELL_PIPE_MAX})"
            elif pipes and SHELL_EXIT_GUARD_RE.search(code):
                yield (
                    start,
                    "pipes a result and handles an exit status with `|| exit`/`|| return`",
                )
        i += 1


for f in plugin_root_ref_files:
    offenders = list(shell_logic_blocks(f.read_text()))
    allowed = SHELL_LOGIC_ALLOWLIST.get(str(rel(f)), 0)
    if len(offenders) > allowed:
        for line_no, reason in offenders[allowed:]:
            err(
                rel(f),
                f"line {line_no}: fenced shell block {reason}. Nothing in the gate can "
                f"lint or run shell inside markdown — move the logic to a typed file "
                f"(commands/handlers/assets/<name>.py or scripts/<name>.sh) and call it "
                f"from here. See CONTRIBUTING.md, 'Logic goes in a typed file'.",
            )
# An allowlist entry with more headroom than the file needs is stale config
# pretending to be a rule; fail on it so extractions actually shrink the list.
# A *missing* file is skipped rather than flagged: validate.py is copied into
# the fixture plugins scripts/test-validate.sh builds, and those carry none of
# this repo's own skills.
for allowed_path, count in SHELL_LOGIC_ALLOWLIST.items():
    target = ROOT / allowed_path
    if not target.exists():
        continue
    present = len(list(shell_logic_blocks(target.read_text())))
    if present < count:
        err(
            "scripts/validate.py",
            f"SHELL_LOGIC_ALLOWLIST allows {count} block(s) in {allowed_path} but it "
            f"has {present} — lower the entry, or drop it if the count is 0",
        )

# --- task files (task_dir/**/*.md, default ROOT/dev_docs/tasks) ---
# The repo-native task store (see skills/task/SKILL.md). Lenient like the rest
# of this script: validate the shape of fields that are present, don't hard-
# reject unknown keys, and skip non-task files. Files with no frontmatter
# (e.g. a legacy plan overview) are not task cards — skip them. Epic files
# (`type: epic`) are validated against the epic shape, not the task shape.
# A missing required field, or an expired non-terminal card, is reported as a
# warning (not an error) — those are pre-existing hygiene gaps in real repos
# (e.g. cards predating the `expires` field), not authoring mistakes to fail
# CI over. `/doctor` classifies them into FAIL/WARN itself (see check 4/5 in
# commands/doctor.md) using the field name in the message.
today = datetime.date.today()
if task_dir.is_dir():
    for t in sorted(task_dir.rglob("*.md")):
        data, _ = split_frontmatter(t)
        if data is None:
            # split_frontmatter returns None both for a file with no
            # frontmatter and for one that opens with `---` but never closes
            # it. The former (e.g. a plan overview) is a legit non-task file;
            # the latter is a malformed card we should flag.
            if t.read_text().startswith("---"):
                err(rel_task(t), "malformed frontmatter: missing closing '---'")
            continue  # genuinely no frontmatter — not a task card
        if not isinstance(data, dict):
            err(rel_task(t), f"unparseable frontmatter: {data}")
            continue
        if data.get("type") == "epic":
            # Epic rollup files (see "Epics" in skills/task/SKILL.md), not task
            # cards. Validate the epic shape — title and status required, owner
            # optional (typed when present) — instead of the task shape, then
            # skip the task-specific checks below.
            title = data.get("title")
            if not isinstance(title, str) or not title.strip():
                err(rel_task(t), "epic title must be a non-empty string")
            est = data.get("status")
            if est is None or est not in EPIC_STATUSES:
                err(
                    rel_task(t),
                    f"epic status '{est}' must be one of {sorted(EPIC_STATUSES)}",
                )
            owner = data.get("owner")
            if owner is not None and (not isinstance(owner, str) or not owner.strip()):
                err(rel_task(t), "epic owner must be a non-empty string")
            # An epic pushed to a tracker (see "plan→tracker sync") records the
            # grouping container's id the same way a task records its issue id.
            for field in ("tracker_id", "tracker_url"):
                v = data.get(field)
                if v is not None and not isinstance(v, str):
                    err(rel_task(t), f"{field} must be a string")
            continue
        dtype = data.get("type")
        if dtype is not None and dtype != "task":
            # Non-task reference docs (e.g. `type: design`, `type: notes`) may
            # live under dev_docs/tasks/ alongside cards. They are not task
            # cards, so the task-shape checks don't apply; scans key off
            # status new/ready, so they stay invisible to /do-tasks and
            # /promote-tasks regardless.
            continue
        for field in ("size", "impact"):
            v = data.get(field)
            # bool is an int subclass (True == 1) and 3.0 == 3, so a bare
            # `in FIBONACCI` test would let `size: true`/`impact: 3.0` pass.
            if v is not None and (
                not isinstance(v, int) or isinstance(v, bool) or v not in FIBONACCI
            ):
                err(rel_task(t), f"{field} '{v}' must be one of 1/2/3/5")
        pr = data.get("priority")
        if pr is not None and pr not in TASK_PRIORITIES:
            err(
                rel_task(t), f"priority '{pr}' must be one of {sorted(TASK_PRIORITIES)}"
            )
        st = data.get("status")
        if st is not None and st not in TASK_STATUSES:
            err(rel_task(t), f"status '{st}' must be one of {sorted(TASK_STATUSES)}")
        blk = data.get("is_blocked_by")
        if blk is not None and not (
            isinstance(blk, str)
            or (isinstance(blk, list) and all(isinstance(x, str) for x in blk))
        ):
            err(rel_task(t), "is_blocked_by must be a string or a list of strings")
        # Type-only guard: the content is freeform (a handle, an id, a slug, a
        # tracker identifier/URL recorded by plan→tracker sync), but a list/dict
        # here is a YAML authoring slip, like is_blocked_by above.
        for field in ("assignee", "parent", "tracker_id", "tracker_url"):
            v = data.get(field)
            if v is not None and not isinstance(v, str):
                err(rel_task(t), f"{field} must be a string")
        # 4.2 — missing required fields, per the "Field reference" table in
        # skills/task/SKILL.md (the canonical source).
        for field in REQUIRED_TASK_FIELDS:
            if data.get(field) in (None, ""):
                warn(rel_task(t), f"missing required field '{field}'")
        # expires semantics: shape (must be a valid ISO date when present)
        # and the check-5 expired computation (mirrors task-scan.py) — a
        # non-terminal card whose expires date has passed.
        raw_expires = data.get("expires")
        if raw_expires is not None:
            expires = parse_date(raw_expires)
            if expires is None:
                err(rel_task(t), f"expires '{raw_expires}' is not a valid ISO date")
            elif expires < today and st not in TERMINAL_STATUSES:
                warn(
                    rel_task(t),
                    f"expired: expires {expires} < today ({today}) and "
                    f"status '{st}' is non-terminal",
                )

# --- manifests: version sync + cross-consistency ---
plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
entry = next(
    (p for p in market.get("plugins", []) if p.get("name") == plugin.get("name")), None
)

pv = plugin.get("version")
if not (isinstance(pv, str) and SEMVER_RE.match(pv)):
    err(".claude-plugin/plugin.json", f"version '{pv}' is not semver")
if not plugin.get("description"):
    err(".claude-plugin/plugin.json", "missing description")
if not market.get("description"):
    err(".claude-plugin/marketplace.json", "marketplace missing top-level description")
if entry is None:
    err(
        ".claude-plugin/marketplace.json",
        f"no plugin entry named '{plugin.get('name')}'",
    )
else:
    if entry.get("version") != pv:
        err(
            ".claude-plugin/marketplace.json",
            f"version '{entry.get('version')}' != plugin.json '{pv}' (keep them synced)",
        )
    if not entry.get("description"):
        err(".claude-plugin/marketplace.json", "plugin entry missing description")

# --- README component counts ---
readme = (ROOT / "README.md").read_text()
m = re.search(
    r"(\d+)\s+skills?,\s+(\d+)\s+commands?,\s+and\s+(\d+)\s+subagents?", readme
)
if not m:
    err(
        "README.md", "could not find 'N skills, M commands, and K subagent(s)' sentence"
    )
else:
    claimed = tuple(int(x) for x in m.groups())
    actual = (len(skill_dirs), len(command_files), len(agent_files))
    if claimed != actual:
        err(
            "README.md",
            f"claims (skills,commands,subagents)={claimed} but actual={actual} — "
            f"update that sentence in README.md in the same PR that adds or removes one",
        )


# --- handler capability matrix vs handler files ---
# commands/task-config.md's matrix is what /task-config reads to tell a user
# which verbs a handler supports. For the verbs dispatched to a per-handler
# file, `commands/handlers/<handler>-<suffix>.md`, a supported cell (anything
# but `no`/`n/a`) must have that file and an unsupported one must not.
MATRIX_DOC = ROOT / "commands" / "task-config.md"
MATRIX_FILE_VERBS = {
    "archive": "archive",
    "reoptimize": "reoptimize",
    "reconcile": "reconcile",
    "garden": "garden",
    "sweep for complete": "sweep-complete",
}
MATRIX_UNSUPPORTED = {"no", "n/a"}
if MATRIX_DOC.exists():
    lines = MATRIX_DOC.read_text().splitlines()
    heading = "## Handler capability matrix"
    rows = []
    if heading not in lines:
        err(rel(MATRIX_DOC), f"missing the '{heading}' heading")
    else:
        for line in lines[lines.index(heading) + 1 :]:
            if line.startswith("## "):
                break
            if line.startswith("|"):
                rows.append([c.strip() for c in line.strip("|").split("|")])
    if len(rows) < 3:
        if heading in lines:
            err(rel(MATRIX_DOC), "capability matrix table not found")
    else:
        handlers = [h.strip("`") for h in rows[0][1:]]
        seen = set()
        for row in rows[2:]:
            label = row[0].split("(")[0].strip().lower()
            suffix = MATRIX_FILE_VERBS.get(label)
            if suffix is None:
                continue
            seen.add(label)
            for handler, cell in zip(handlers, row[1:]):
                supported = cell.lower() not in MATRIX_UNSUPPORTED
                f = ROOT / "commands" / "handlers" / f"{handler}-{suffix}.md"
                if supported != f.exists():
                    err(
                        rel(MATRIX_DOC),
                        f"capability matrix says `{handler}` {label} is '{cell}' but "
                        f"{rel(f)} {'does not exist' if supported else 'exists'} — "
                        f"update the matrix row or the handler file",
                    )
        for label in sorted(set(MATRIX_FILE_VERBS) - seen):
            err(rel(MATRIX_DOC), f"capability matrix has no '{label}' row")

# --- git fixtures in tests pin the global config ---
# A `git init` fixture otherwise inherits the developer's global config: a
# machine-wide core.hooksPath whose pre-commit refuses commits to main makes
# the suite pass in CI and fail on a laptop. A test passes if it assigns
# GIT_CONFIG_GLOBAL itself, or loads/sources a helper that exports it and
# reaches the export: at source time when the helper exports at top level,
# otherwise by calling the function that exports it (or one that calls it).
GIT_INIT_RE = re.compile(
    r"\bgit\b(?:\s+-[cC]\s+\S+)*\s+init\b"
    r"|[\"']git[\"']\s*,(?:\s*[^,\]\n]+,){0,4}\s*[\"']init[\"']"
)
# An assignment (shell `X=`, `env["X"] =`, `{"X": …}`) or an env-setting call
# (`setenv("X", …)`, `setdefault("X", …)`), never a read such as `${X:-}`, a
# comparison, or a comment.
GIT_PIN_RE = re.compile(
    r"(?<![{\w])GIT_CONFIG_GLOBAL=(?!=)"
    r"|[\"']GIT_CONFIG_GLOBAL[\"']\]?\s*=(?!=)"
    r"|[\"']GIT_CONFIG_GLOBAL[\"']\s*:"
    r"|(?:setenv|setdefault)\(\s*[\"']GIT_CONFIG_GLOBAL[\"']\s*,"
)
SHELL_FUNC_RE = re.compile(r"^(?:function\s+)?(\w+)\s*(?:\(\))?\s*\{")


def _code_lines(text: str) -> list[str]:
    """Lines with shell/Python comments removed: whole-line ones, and a
    trailing `  # …` after code."""
    return [
        re.sub(r"\s#\s.*$", "", line)
        for line in text.splitlines()
        if not line.lstrip().startswith("#")
    ]


test_files = [
    p
    for pattern in ("scripts/test-*.sh", "scripts/test_*.py", "test/*.bats")
    for p in sorted(ROOT.glob(pattern))
]


def _pin_entry(helper: Path) -> set[str] | None:
    """Names a test must call to reach the helper's GIT_CONFIG_GLOBAL export;
    None when the export runs at source time."""
    func: str | None = None
    pinning: set[str] = set()
    calls: dict[str, list[str]] = {}
    for line in _code_lines(helper.read_text()):
        m = SHELL_FUNC_RE.match(line)
        if m:
            func = m.group(1)
            calls[func] = []
        if "export GIT_CONFIG_GLOBAL" in line:
            if func is None:
                return None
            pinning.add(func)
        elif func is not None and not m:
            calls[func].append(line)
        # A function ends at a bare `}`, or on its own line when written inline.
        if func is not None and (
            line.rstrip() == "}" or (m and line.rstrip().endswith("}"))
        ):
            func = None
    callers = {
        f
        for f, body in calls.items()
        for n in pinning
        for b in body
        if re.search(rf"\b{n}\b", b)
    }
    return pinning | callers


pin_helpers = {
    p.stem: _pin_entry(p)
    for pattern in ("test/*.bash", "scripts/lib/*.sh")
    for p in ROOT.glob(pattern)
    if any("export GIT_CONFIG_GLOBAL" in line for line in _code_lines(p.read_text()))
}
for t in test_files:
    text = t.read_text()
    code = "\n".join(_code_lines(text))
    if not GIT_INIT_RE.search(code) or GIT_PIN_RE.search(code):
        continue
    if any(
        re.search(rf"(load|source|\.)\s+\S*{re.escape(h)}", text)
        and (entry is None or any(re.search(rf"\b{e}\b", text) for e in entry))
        for h, entry in pin_helpers.items()
    ):
        continue
    err(
        rel(t),
        "runs `git init` without pinning GIT_CONFIG_GLOBAL — set it to /dev/null or "
        "a fixture gitconfig (or load test/test_helper.bash and call setup_test), so a developer's "
        "global hooks cannot leak into the fixture",
    )

# --- co-review reviewer pointers match their allow-rules ---
# A reviewer's `-p "<pointer>"` is substituted by hand from a blockquoted
# pointer in its reviewer file or SKILL.md, and the exact-match allow-rule only
# matches a byte-identical command. A literal pointer in an allow-rule must
# therefore equal one of those blockquotes exactly — backticks in the quote
# once made a literal copy run `<INPUT>` as command substitution.
REVIEWERS = ROOT / "skills" / "co-review" / "reviewers"
POINTER_ARG_RE = re.compile(r' -p \\"(.*?)\\"')
if REVIEWERS.is_dir():
    quoted = {
        line[2:].strip()
        for f in [*REVIEWERS.glob("*.md"), REVIEWERS.parent / "SKILL.md"]
        if f.exists()
        for line in f.read_text().splitlines()
        if line.startswith("> ")
    }
    for f in sorted(REVIEWERS.glob("*.md")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if not line.lstrip().startswith('"Bash('):
                continue
            for m in POINTER_ARG_RE.finditer(line):
                arg = m.group(1)
                if re.fullmatch(r"<[A-Z-]+>", arg) or arg in quoted:
                    continue
                err(
                    rel(f),
                    f"line {n}: allow-rule pointer matches no blockquoted pointer "
                    f"byte-for-byte, so a pointer copied from the quote will not "
                    f"match this rule — make the quote and the rule identical",
                )

# --- crush reviewer asset drift ---
# skills/co-review/reviewers/crush.md carries three prose facts that must stay
# in sync with skills/co-review/reviewers/assets/crush-readonly.json and the
# version gate: the pinned version (CRUSH_VERSION in
# scripts/coreview-reviewer-gate.py vs. the config.go link crush.md points at),
# the disabled-tool count, and the disabled-tool names
# themselves. Nothing else in the gate reads either file, so drift between
# them is silent until a live upgrade — see scripts/test-crush-roster-live.sh
# for the check that actually re-derives the roster from upstream; this one
# only catches the asset and the prose disagreeing with EACH OTHER.
CRUSH_MD = ROOT / "skills" / "co-review" / "reviewers" / "crush.md"
CRUSH_ASSET = (
    ROOT / "skills" / "co-review" / "reviewers" / "assets" / "crush-readonly.json"
)
CRUSH_GATE = ROOT / "scripts" / "coreview-reviewer-gate.py"
CRUSH_GATE_VERSION_RE = re.compile(
    r'^CRUSH_VERSION = "crush version v(\d+\.\d+\.\d+)"$', re.MULTILINE
)
CRUSH_LINK_VERSION_RE = re.compile(
    r"\]\(https://github\.com/charmbracelet/crush/blob/v(\d+\.\d+\.\d+)/internal/config/config\.go\)"
)
# Captures the tool count and the backtick-quoted roster between "... is" and
# the sentence-ending period before "The asset disables all of them" — DOTALL
# because the roster line-wraps in the source.
CRUSH_ROSTER_SENTENCE_RE = re.compile(
    r"The list the asset was built against \((\d+) tools,.*?\) is (.+?)\.\s"
    r"The asset disables all of them",
    re.DOTALL,
)
# Each roster token is either a bare tool name (`agent`) or the abbreviated
# `` `lsp_*` (8) `` form standing in for 8 lsp_-prefixed names.
CRUSH_TOKEN_RE = re.compile(r"`([a-zA-Z0-9_*]+)`(?:\s*\((\d+)\))?")

# A rename or move of either file must not silently retire this check, so a
# one-sided disappearance is an error. Both absent is the only quiet case: a
# plugin that ships no crush reviewer at all has nothing to keep in sync.
if CRUSH_MD.exists() != CRUSH_ASSET.exists():
    err(
        rel(CRUSH_MD if CRUSH_ASSET.exists() else CRUSH_ASSET),
        "crush reviewer prose and asset must exist together — one is missing, "
        "so the roster drift check cannot run",
    )
if CRUSH_MD.exists() and CRUSH_ASSET.exists():
    crush_text = CRUSH_MD.read_text()
    gate_m = (
        CRUSH_GATE_VERSION_RE.search(CRUSH_GATE.read_text())
        if CRUSH_GATE.exists()
        else None
    )
    link_m = CRUSH_LINK_VERSION_RE.search(crush_text)
    roster_m = CRUSH_ROSTER_SENTENCE_RE.search(crush_text)
    if not gate_m:
        err(
            rel(CRUSH_GATE),
            'could not find CRUSH_VERSION = "crush version vX.Y.Z"',
        )
    if not link_m:
        err(
            rel(CRUSH_MD),
            "could not find the config.go roster link carrying the pinned tag",
        )
    if not roster_m:
        err(
            rel(CRUSH_MD),
            "could not find the 'The list the asset was built against (N tools, ...) "
            "is ...' roster sentence",
        )
    if gate_m and link_m and gate_m.group(1) != link_m.group(1):
        err(
            rel(CRUSH_MD),
            f"CRUSH_VERSION 'v{gate_m.group(1)}' in {rel(CRUSH_GATE)} != "
            f"roster link tag 'v{link_m.group(1)}'",
        )
    if roster_m:
        prose_count = int(roster_m.group(1))
        prose_names: set[str] = set()
        prose_lsp_count = None
        for tok in CRUSH_TOKEN_RE.finditer(roster_m.group(2)):
            name, paren = tok.group(1), tok.group(2)
            if name == "lsp_*":
                prose_lsp_count = int(paren) if paren else 0
            else:
                prose_names.add(name)
        asset = json.loads(CRUSH_ASSET.read_text())
        disabled = asset.get("options", {}).get("disabled_tools", [])
        if not isinstance(disabled, list):
            err(rel(CRUSH_ASSET), "options.disabled_tools must be a list")
        else:
            asset_names = set(disabled)
            asset_lsp = {n for n in asset_names if n.startswith("lsp_")}
            asset_other = asset_names - asset_lsp
            if prose_count != len(disabled):
                err(
                    rel(CRUSH_MD),
                    f"roster prose claims {prose_count} tools but "
                    f"{rel(CRUSH_ASSET)} disables {len(disabled)}",
                )
            if prose_lsp_count is None:
                err(rel(CRUSH_MD), "roster prose is missing the 'lsp_*' (K) token")
            elif prose_lsp_count != len(asset_lsp):
                err(
                    rel(CRUSH_MD),
                    f"roster prose claims {prose_lsp_count} lsp_ tools but "
                    f"{rel(CRUSH_ASSET)} has {len(asset_lsp)}",
                )
            if prose_names != asset_other:
                missing_from_prose = asset_other - prose_names
                missing_from_asset = prose_names - asset_other
                detail = []
                if missing_from_prose:
                    detail.append(
                        f"in asset but not prose: {sorted(missing_from_prose)}"
                    )
                if missing_from_asset:
                    detail.append(
                        f"in prose but not asset: {sorted(missing_from_asset)}"
                    )
                err(
                    rel(CRUSH_MD),
                    f"roster prose names disagree with {rel(CRUSH_ASSET)} ({'; '.join(detail)})",
                )

for w in warnings:
    print(f"  ⚠ {w}")

if errors:
    print("validate.py: FAIL")
    for e in errors:
        print(f"  ✘ {e}")
    sys.exit(1)
print("validate.py: OK")
