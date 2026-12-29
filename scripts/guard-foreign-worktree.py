#!/usr/bin/env python3
"""PreToolUse guard: refuse a write into a worktree this session never entered.

Detecting the problem is not enough: an agent told its edits land outside the
tree it stands in keeps making them. This is the half that refuses.

WHAT GOES WRONG WHEN NOTHING REFUSES. An agent that edits, commits and pushes
into a worktree it never entered diverges from the human's shell, editor,
prompt and build, with no shared signal between them. Their build builds the
tree they are standing in and verifies nothing, their editor shows stale
content, and a "done" report names files they cannot see. ``git -C`` working
*correctly* is what makes it quiet: nothing fails. The rule it breaks is
"stand in the tree you write", in ``agent-guidance``'s ``portable.md``.

There is a second cost. With many concurrent sessions, where a session stands
is how a terminal sidebar or tab title tells them apart. A session that reaches
into a worktree keeps advertising the checkout it launched from while the work
happens elsewhere, so reaching in defeats that coordination signal, not just
the verification.

WHY THE ``Bash`` MATCHER IS THE LOAD-BEARING ONE. Auto mode instructs the model
to prefer Bash for file changes, so a ghost edit typically goes through a
``python3 - <<'PY'`` heredoc and never touches an ``Edit``/``Write`` hook. Registering only on ``Edit|Write|NotebookEdit`` would miss the exact
failure this exists for. Both are registered; Bash is the one that fires.

TWO DECISIONS, ONE HOOK.

  1. A write into a *different* linked worktree of the session's own repo is
     DENIED, with ``EnterWorktree`` named in the refusal: by ``name`` when
     ``worktree-name-for.sh`` gives the worktree one, else by ``path``. So
     is a write into the main checkout from a linked worktree, except writing
     (not removing) an ignored, untracked file, or a fast-forward from
     upstream (`_main_local`).
  2. The first write of a session standing in a MAIN checkout on its default
     branch emits a non-blocking warning: write-work belongs in a worktree.
     Non-blocking so a deliberate one-line fix still goes through.

The second is delivered as ``hookSpecificOutput.additionalContext``, not on
stderr. Claude Code sends stderr from a hook that exits
0 to the debug log only — never the transcript, and the model never sees it —
so an exit-0 stderr warning would have been invisible to the one reader who can
act on it. ``permissionDecision: "allow"`` is deliberately NOT set: that would
short-circuit the permission system for the very calls this is watching, which
is a far larger change than the warning is worth.

READS ARE NOT DENIED, WRITES ARE. Per-command path flags (``rg <pattern>
<path>``, ``git -C <path> log``) are the recommended way to READ another tree
without moving the session; only writes must stand in the tree. A guard that denied reads too would contradict it and false-deny
a taught idiom — and a guard that false-denies gets disabled, which costs the
denials that matter. So a foreign path has to carry *write evidence* before it
is refused. The evidence is enumerated in ``_write_targets`` and is a denylist:
unknown shapes fail open. Prose covers what the parser misses; the hook covers
what prose does not stop.

Bypass one Bash call with ``env WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE=1 <command>``:
an assignment in command position anywhere in the call exempts all of it.
The ``env`` form rather than a bare ``VAR=1`` prefix, because some setups run a
guard that denies an assignment-prefixed git so it can still match a
permission rule.

Reads the hook payload as JSON on stdin; emits a PreToolUse decision on stdout.
Anything not matched produces no output and falls through to the normal flow.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys

# A hook runs as a standalone script, not as part of a package, so the shared
# parser is found by this file's own directory rather than by an install path.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from bash_command import (  # noqa: E402  (needs the sys.path entry above)
    REDIRECT,
    SEGMENT_SPLIT,
    expand,
    git_calls,
    head_index,
    head_word,
    segments,
    tokenize,
)

BYPASS = "WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE"


# git subcommands that change a working tree, an index, or a branch — the ones
# whose damage is the divergence this guard exists for. A denylist rather than
# a read-only allowlist: git has a long tail of read plumbing (`cat-file`,
# `for-each-ref`, `merge-base`, `name-rev`, …) and an allowlist would refuse
# every one it had not been taught, which is a false denial on a read.
#
# `fetch` is deliberately absent. It writes remote-tracking refs into the
# object store that every worktree of the repo shares, so running it from a
# foreign worktree changes nothing the session's own tree would not have seen
# anyway. `pull` is present: it moves the foreign working tree.
_MUTATING_GIT = {
    "add",
    "am",
    "apply",
    "bisect",
    "checkout",
    "cherry-pick",
    "clean",
    "commit",
    "commit-tree",
    "filter-branch",
    "gc",
    "init",
    "merge",
    "mv",
    "prune",
    "pull",
    "push",
    "rebase",
    "repack",
    "replace",
    "reset",
    "restore",
    "revert",
    "rm",
    "sparse-checkout",
    "switch",
    "update-index",
    "update-ref",
    "write-tree",
}

# Subcommands that read or write depending on their arguments. Each maps to the
# first positional that makes it a read; `_git_writes` handles the rest. Left
# out of `_MUTATING_GIT` above so that the common read forms — `git worktree
# list`, `git stash list`, `git config --get` — are not refused.
_DUAL_READ_POSITIONALS = {
    "worktree": {"list"},
    "stash": {"list", "show"},
    "remote": {"show", "get-url"},
    "submodule": {"status", "summary"},
    "notes": {"list", "show"},
    "reflog": {"show"},
}

# `git config`'s read forms are named by a flag, not a positional: the value
# arguments of `config --get user.name` and `config user.name dan` are shaped
# identically, so only the flag separates them.
_CONFIG_READ_FLAGS = {
    "--get",
    "--get-all",
    "--get-regexp",
    "--get-urlmatch",
    "--list",
    "-l",
}
# Their value is not a key, so `config --file .gitmodules <key>` stays a read.
_CONFIG_FLAGS_WITH_VALUE = {"-f", "--file", "--blob", "--type", "--default"}
_CONFIG_WRITE_FLAGS = {
    "--unset",
    "--unset-all",
    "--add",
    "--replace-all",
    "--rename-section",
    "--remove-section",
    "-e",
    "--edit",
}

# `git branch` / `git tag` mutate when one of these is present, and otherwise
# when a bare positional names a ref to create.
_REF_EDIT_FLAGS = {
    "-d",
    "-D",
    "-m",
    "-M",
    "-c",
    "-C",
    "-f",
    "--delete",
    "--move",
    "--copy",
    "--force",
    "--edit-description",
    "--set-upstream-to",
    "--unset-upstream",
}
# Flags of `branch`/`tag` that consume the token after them, so that token is a
# value and not the new ref's name. Without this `git branch --contains HEAD`
# reads as creating a branch called HEAD.
_REF_FLAGS_WITH_VALUE = {
    "--contains",
    "--no-contains",
    "--merged",
    "--no-merged",
    "--points-at",
    "--format",
    "--sort",
    "--color",
    "-u",
    "--set-upstream-to",
}

# Commands whose job is to change a file. A foreign path among their arguments
# is write evidence on its own.
_WRITERS = {
    "tee",
    "cp",
    "mv",
    "rm",
    "rmdir",
    "mkdir",
    "touch",
    "install",
    "ln",
    "truncate",
    "dd",
    "chmod",
    "chown",
    "shred",
    "unlink",
    "patch",
    "rsync",
    "split",
    "tar",
    "unzip",
}

# Of the writers, those whose sources are only read: just the destination is
# written. `mv` is not here, because it removes its source, and neither is
# `ln`: its destination is the source, an alias later writes go through.
_COPIERS = {"cp", "install", "rsync"}

# Of the writers, those that remove every operand (`_deleted`).
_DELETERS = {"rm", "rmdir", "unlink", "shred"}

# Commands known only to read, so running one after a `cd` into a foreign
# worktree is not a write. Anything not listed, run there, still counts as
# reaching in (see `_reads_only`).
_READS = {
    "cat",
    "bat",
    "less",
    "more",
    "head",
    "tail",
    "wc",
    "rg",
    "grep",
    "egrep",
    "fgrep",
    "ag",
    "ls",
    "eza",
    "exa",
    "tree",
    "fd",
    "find",
    "stat",
    "file",
    "du",
    "diff",
    "cmp",
    "comm",
    "jq",
    "yq",
    "sort",
    "uniq",
    "cut",
    "tr",
    "paste",
    "column",
    "nl",
    "od",
    "xxd",
    "hexdump",
    "strings",
    "echo",
    "printf",
    "pwd",
    "true",
    "false",
    "test",
    "[",
    "realpath",
    "readlink",
    "basename",
    "dirname",
    "which",
    "type",
    "shasum",
    "sha1sum",
    "sha256sum",
    "md5",
    "md5sum",
    "cksum",
}
# `sed` and `awk` are deliberately absent: their programs write files and run
# commands with no flag at all (sed's `w` and `e`, awk's `print >` and
# `system()`, or a program read from a file with `awk -f`). One `sed` form is
# allowed, printing by line number; see `_sed_prints_lines`.
#
# Flags that turn one of the reads above into a writer or a runner of other
# commands. A two-character flag also counts anywhere in a short-option
# cluster (`sort -uo out`, `sort -uoout`), and a `--` flag also counts
# abbreviated (`sort --outp=x`), see `_reads_only`.
_READ_TURNS_WRITE = {
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls"),
    "sort": (
        "-o",
        "--output",
        "-T",
        "--temporary-directory",
        "--compress-program",
    ),
    "fd": ("-x", "-X", "--exec", "--exec-batch"),
    "rg": ("--pre", "--hostname-bin"),
    "yq": ("-i", "--inplace", "--in-place", "-s", "--split-exp"),
    "file": ("-C", "--compile"),
    "tree": ("-o",),
    "less": ("-o", "-O", "--log-file", "--LOG-FILE"),
    "bat": ("--pager",),
}
# Reads that write their second operand when given one (`uniq in out`). A
# value-taking flag's value is counted as an operand too (`uniq -f 1 in`), so
# that read is refused: the over-refusal is kept on purpose, since a table of
# value-taking flags is one more place a permissive error could hide. The
# attached form (`uniq -f1 in`) passes. xxd's `-l`, `-s`, `-c` and other value
# flags are refused the same way (`cd <foreign> && xxd -l 16 f`); `-l16` passes.
# Every token after `--` is an operand.
_READ_OUTPUT_OPERAND = {"uniq", "xxd"}

# Shell words that open or close a loop or an `if`, and `read`. They write
# nothing themselves, and the commands in the loop, in its condition or in a
# `$(…)` word list are segments of their own, each graded by `_reads_only`.
_LOOP_WORDS = {"for", "done", "fi", "read"}

# The one `sed` call known only to read: options that cannot edit in place or
# load a script, then a program that is a line number or a range and `p`.
_SED_BARE = {"-n", "-E", "-r", "-nE", "-nr", "-En", "-rn", "--quiet", "--silent"}
_SED_LINES = re.compile(r"[0-9]+(,([0-9]+|\$|\+[0-9]+))?p|\$p")

# Shells. Running one on a script file is a program run like any other; fed a
# heredoc or `-c`, it runs commands this guard has to read as commands.
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# Heads that run the lines of a heredoc as shell commands, so its body is kept.
_RUNS_HEREDOC = _SHELLS | {"eval", "source", ".", "xargs", "ssh"}

# Interpreters. Code fed to one inline is opaque to this guard — the usual ghost
# edit is a foreign path inside a `python3 - <<'PY'` heredoc — so a foreign path
# anywhere in such a command is treated as a write. This is the guard's one
# deliberately fail-CLOSED rule, and the bypass exists for it.
#
# An interpreter running a script FILE is a program run, and a program run is
# not write evidence: neither the script's location nor its arguments are
# graded, exactly as for `./script.py <path>`. `python3 <foreign>/tool.py`
# therefore goes through, as `python3 tool.py --out <foreign>` already did;
# telling either from a read would need the script's code.
_INTERPRETERS = {"python", "python3", "node", "ruby", "perl", "php", "osascript", "uv"}

# The flag that makes each interpreter run code given on its command line. Per
# interpreter, because the letters collide: `python3 -E` ignores the
# environment and `perl -c` only syntax-checks. `uv` has none; only a heredoc
# feeds it code.
_INLINE_FLAGS = {
    "python": {"-c"},
    "python3": {"-c"},
    "node": {"-e", "--eval", "-p", "--print"},
    "ruby": {"-e"},
    "perl": {"-e", "-E"},
    "php": {"-r"},
    "osascript": {"-e"},
}


def _inline_code(head: str, args: list[str]) -> bool:
    """Whether an interpreter's arguments carry code on the command line.

    Beyond the exact flags, a short-option cluster counts when its LAST letter
    is an inline flag (`node -pe`, `python3 -Bc`, `perl -lne`), since the code
    follows it, and so does an attached long form (`node --eval=<code>`).
    """
    flags = _INLINE_FLAGS.get(head, set())
    letters = {f[1] for f in flags if len(f) == 2}
    for arg in args:
        if arg in flags or arg.split("=", 1)[0] in flags:
            return True
        if re.fullmatch(r"-[A-Za-z]+", arg) and arg[-1] in letters:
            return True
    return False


# Options known to take no value, so the token after one is still the program.
# Any other option ahead of the program may take a value (`-W ignore`, `uv run
# --with pkg`) and would be mistaken for it, so that call is not narrowed.
_PYTHON_BARE = {"-I", "-u", "-B", "-E", "-s", "-S", "-O", "-OO", "-q", "-b", "-bb"}
_BARE_FLAGS = {"python": _PYTHON_BARE, "python3": _PYTHON_BARE}


def _program(head: str, args: list[str]) -> tuple[str | None, bool]:
    """The program an interpreter call runs, and whether that is certain.

    ``args`` are every token after the interpreter. The program is the first
    operand, `-` included, and everything after it is the script's own
    arguments. `uv run [<interpreter>] <script>` names it after a subcommand.
    ``(None, True)`` is a call that names no program and so reads its code
    from stdin. ``(None, False)`` is one whose program cannot be picked out:
    another `uv` subcommand, or an option not known to be value-less ahead of
    the program.
    """
    if head == "uv":
        if args[:1] != ["run"]:
            return None, False
        args = args[1:]
        if args[:1] and os.path.basename(args[0]) in _INTERPRETERS:
            head, args = os.path.basename(args[0]), args[1:]
    bare = _BARE_FLAGS.get(head, set())
    for arg in args:
        if arg == "-" or not arg.startswith("-"):
            return arg, True
        if arg not in bare:
            return None, False
    return None, True


# A heredoc operator and its delimiter word, quoted or not. `<<<` is a
# here-string and has no body.
_HEREDOC_OP = re.compile(
    r"""(?<!<) << (?!<) (-?) [ \t]* (?: '([^'\n]*)' | "([^"\n]*)" | \\?([^\s|;&()<>`'"]+) )""",
    re.VERBOSE,
)


def _is_operator(line: str, at: int) -> bool:
    """Whether the `<<` at ``at`` is a heredoc operator rather than quoted text.

    Approximate: it counts quote characters and ignores escapes. Outside any
    quotes it is an operator. Inside double quotes it is one only within a
    command substitution opened after the quote — the usual
    ``git commit -m "$(cat <<'EOF'`` — so `echo "a << b"` is text.
    """
    before = line[:at]
    if before.count("'") % 2:
        return False
    if before.count('"') % 2 == 0:
        return True
    return "$(" in before[before.rindex('"') :]


def _feeds_shell(lines: list[str]) -> bool:
    """Whether any command on these lines runs a heredoc as shell commands."""
    for piece in SEGMENT_SPLIT.split(REDIRECT.sub(" ", "\n".join(lines))):
        for tokens in tokenize(piece):
            if head_word(tokens) in _RUNS_HEREDOC:
                return True
    return False


def _strip_heredoc_bodies(cmd: str) -> str:
    """The command with each heredoc's body and terminator removed.

    A body is data to the command that reads it, so its lines are not
    commands and a `>` or a path in them is not a write: a note written with
    `cat > /tmp/note.md <<EOF` that mentions a worktree is not a write into it.
    Two kinds of body are kept. One fed to a shell, `eval`, `xargs` or `ssh`
    is commands, and is read as commands. And an operator with no terminator
    line, or one inside quotes, is left alone, so a stray `<<` cannot swallow
    the rest of the command. Interpreter heredocs are stripped here but still
    graded: the inline-code rule scans the raw command, bodies included.
    """
    lines = cmd.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        header = lines[i]
        out.append(header)
        i += 1
        ops = [
            m for m in _HEREDOC_OP.finditer(header) if _is_operator(header, m.start())
        ]
        if not ops:
            continue
        j = i
        closed = True
        for m in ops:
            delim = next(g for g in m.group(2, 3, 4) if g is not None)
            while (
                j < len(lines)
                and (lines[j].lstrip("\t") if m.group(1) else lines[j]) != delim
            ):
                j += 1
            if j >= len(lines):
                closed = False
                break
            j += 1  # past the terminator
        if not closed:
            continue
        # A header ending in a pipe or `&&` continues on the line after the
        # body: `cat <<EOF |` … `EOF` … `bash`.
        follow = lines[j : j + 1] if re.search(r"(\||&&|\\)\s*$", header) else []
        if _feeds_shell([header, *follow]):
            continue
        i = j
    return "\n".join(out)


def _sed_prints_lines(args: list[str]) -> bool:
    """Whether a `sed` call only prints lines by number (`sed -n '10,20p' f`).

    An allowlist: any other option, wherever it stands, and any other program
    is refused, since `w`, `e` and `s///w` write or run commands from inside
    one. The caller has checked that the segment's quotes are whole, so a
    program cut at a `;` (`'1p;w out'`) never gets here as its first half.
    """
    operands = [a for a in args if not a.startswith("-")]
    options = {a for a in args if a.startswith("-")}
    return (
        options <= _SED_BARE
        and bool(operands)
        and bool(_SED_LINES.fullmatch(operands[0]))
    )


def _reads_only(
    head: str | None, tokens: list[str], head_at: int, *, whole: bool
) -> bool:
    """Whether a segment run in a foreign directory is known not to write there.

    True for an empty segment, a git call (whose writes `_git_writes` grades
    precisely), a loop word (`_LOOP_WORDS`), a `sed` that prints lines by
    number, and a command in `_READS` without a flag that makes it write.
    ``whole`` is false when the split cut a quoted string in this segment.
    Anything else run after a `cd` into a foreign worktree is graded as
    reaching in, as every `cd` into one was before. That includes a script,
    run by path or through an interpreter or shell: it runs with the foreign
    tree as its working directory, so any relative write it makes lands
    there, the same risk as `make` or `just check`. A script run without a
    `cd` into a foreign tree never reaches this function: its working
    directory is this tree, and it is a read (see `_INTERPRETERS`).
    """
    if head is None or head == "git" or head in _LOOP_WORDS:
        return True
    if head == "sed":
        return whole and _sed_prints_lines(tokens[head_at + 1 :])
    if head in _READS:
        args = tokens[head_at + 1 :]
        if head in _READ_OUTPUT_OPERAND:
            end = args.index("--") if "--" in args else len(args)
            operands = [a for a in args[:end] if a == "-" or a[:1] != "-"]
            return len(operands) + len(args[end + 1 :]) < 2
        return not any(_turns_write(head, a) for a in args)
    return False


def _turns_write(head: str, arg: str) -> bool:
    """Whether ``arg`` is one of ``head``'s `_READ_TURNS_WRITE` flags.

    A `--` flag matches exactly, with an `=value`, or abbreviated as getopt
    allows (`--outp`), but never as a prefix of a longer name (`rg --pretty`
    is not `--pre`). A two-character flag matches anywhere in a single-dash
    token, attached value included (`-uoout.txt`), so an unrelated cluster
    holding the letter (`fd -etxt`) is refused too. A longer single-dash flag
    (`find -fprint`) matches as a prefix, which covers `-fprintf`. Tokens
    after `--` are still checked: `find -- . -delete` still deletes.
    """
    bad = _READ_TURNS_WRITE.get(head, ())
    if not bad or arg == "--":
        return False
    if arg.startswith("--"):
        name = arg.split("=", 1)[0]
        return len(name) > 2 and any(
            f.startswith("--") and f.startswith(name) for f in bad
        )
    if not arg.startswith("-"):
        return False
    letters = {f[1] for f in bad if len(f) == 2}
    if letters & set(arg[1:]):
        return True
    return any(arg.startswith(f) for f in bad if len(f) > 2 and f[1] != "-")


def _writer_targets(head: str | None, tokens: list[str], head_at: int) -> list[str]:
    """The arguments a writer command writes, unresolved. Empty for any other.

    A copier writes only its destination: the `-t`/`--target-directory`
    value (`cp` and `install`; rsync's `-t` is `--times`), else its last
    operand. When an option follows the first operand, its value may be that
    last token (`rsync -a src/ dst/ --exclude .git`), so every operand counts.
    `install -d` and `rsync --remove-source-files` change every operand. `dd`
    writes its `of=`. Every other writer, and an in-place editor, writes every
    operand.
    """
    args = tokens[head_at + 1 :]
    operands = [t for t in args if not t.startswith("-")]
    if head in _INPLACE and any(t.startswith(("-i", "--in-place")) for t in args):
        return operands
    if head not in _WRITERS:
        return []
    if head == "dd":
        return [a[len("of=") :] for a in args if a.startswith("of=")]
    if head not in _COPIERS:
        return operands
    if "--remove-source-files" in args or (
        head == "install" and ("-d" in args or "--directory" in args)
    ):
        return operands
    if head in {"cp", "install"}:
        for k, arg in enumerate(args):
            if arg in ("-t", "--target-directory") and k + 1 < len(args):
                return [args[k + 1]]
            if arg.startswith("--target-directory="):
                return [arg.split("=", 1)[1]]
    first = next((k for k, a in enumerate(args) if not a.startswith("-")), None)
    if first is not None and any(a.startswith("-") for a in args[first + 1 :]):
        return operands
    return operands[-1:]


def _deleted(head: str | None, args: list[str], targets: list[str]) -> set[str]:
    """Which of a writer's ``targets`` the command removes rather than writes.

    `mv` removes its sources and writes its destination, so
    `mv tmp <main>/.co-review.yml` is a write there. Where an option may name
    the destination in a spelling not read here (`-t<dir>`, `-vt <dir>`,
    `--target=<dir>`), every operand counts as removed.

    A recursive `chmod` or `chown` is graded the same. It removes nothing, but
    it reaches files the target's own path does not show, such as a nested
    `.claude/`.
    """
    if head in _DELETERS:
        return set(targets)
    if head == "tar" and any(a.startswith("--rem") for a in args):  # --remove-files
        return set(targets)
    if head in {"chmod", "chown"} and any(
        a.startswith("--rec") or re.match(r"-[^-]*R", a) for a in args
    ):
        return set(targets)
    if head == "rsync" and any(
        a == "--del" or a.startswith(("--delete", "--remove-source-files"))
        for a in args
    ):
        return set(targets)
    if head != "mv" or not targets:
        return set()
    into = targets[-1]
    for k, arg in enumerate(args):
        if arg == "--":
            break
        if arg in ("-t", "--target-directory") and k + 1 < len(args):
            into = args[k + 1]
        elif arg.startswith("--t") or re.match(r"-[^-]*t", arg):
            return set(targets)
    return set(targets) - {into}


# A stdin redirect from a file. `<<`/`<<<` are heredocs, `<&` duplicates an fd,
# and `<(` is process substitution.
_STDIN_FILE = re.compile(
    r"""
    (?<! [<0-9&] )
    < (?! [<&(] )
    [ \t]*
    ( "[^"]*" | '[^']*' | (?: \\. | [^\s|;&()`{}<>] )+ )
    """,
    re.VERBOSE,
)

# A program name, or a `<` source, that is stdin itself rather than a file.
_STDIN_PATH = re.compile(r"-|/dev/stdin|/dev/fd/0|/proc/[^/]+/fd/0")


def _is_stdin(path: str) -> bool:
    """Whether `path` names stdin, however it is spelled (`//dev/./stdin`)."""
    if path == "-":
        return True
    # normpath keeps a leading `//` on POSIX, so collapse it as well.
    return bool(_STDIN_PATH.fullmatch(re.sub(r"^/+", "/", os.path.normpath(path))))


def _code_in_command(cmd: str, cwd: str) -> bool:
    """Whether an interpreter here runs code that is spelled out in this command.

    Two routes put it there. A heredoc or here-string on an interpreter's own
    command, whatever program it names. Or one anywhere in the command, when
    some interpreter may be reading its code from stdin: it names no certain
    program (or names `-` or a stdin device), and has no `<` file redirect.
    Which command a heredoc feeds is not worked out — pipes, `2>&1` and line
    continuations all move it — so `python3 -I - < script` beside a `cat
    <<EOF` note goes through, and `cat <<PY | python3 -` does not. And a file
    this command writes, by redirect or `tee`, that an interpreter then runs or
    reads on stdin (`cat > s.py <<'PY' … PY` then `python3 s.py`), or that a
    shell or `source` runs, or that is run by its own path (`bash s.sh`,
    `./s.sh`). Known gaps: a written file renamed or copied before it runs
    (`mv s.sh t.sh; bash t.sh`), code read back through a substitution (`bash
    -c "$(cat s.sh)"`), and any script written in one Bash call and run in the
    next. Tracking `cp`/`mv` destinations would close the first, at the cost
    of refusing `cp a.sh b.sh && bash b.sh <foreign path>`.
    """
    heredoc = "<<" in cmd
    cmd = cmd.replace("\\\n", " ")  # join line continuations, as bash does
    files = [m.group(1).strip("\"'") for m in _WRITE_REDIRECT.finditer(cmd)]
    for forms in segments(cmd):
        for tokens in forms:
            if head_word(tokens) == "tee":
                files += [t for t in tokens[head_index(tokens) + 1 :] if t[:1] != "-"]
    written = {os.path.normpath(p) for f in files if (p := expand(f, cwd))}
    # Split with the redirects still in place, so each interpreter's own `<`
    # is in its piece. A piece cut short by `2>&1` only loses a trailing fd.
    for piece in SEGMENT_SPLIT.split(cmd):
        stdin = [m.group(1).strip("\"'") for m in _STDIN_FILE.finditer(piece)]
        stdin = [s for s in stdin if not _is_stdin(s)]
        for tokens in tokenize(REDIRECT.sub(" ", piece)):
            head = head_word(tokens)
            at = head_index(tokens)
            if head not in _INTERPRETERS:
                # A written file run by a shell, `source`, or by its own path
                # (`chmod +x s.sh && ./s.sh`) is code spelled out here too.
                ran = tokens[at : at + 1]
                if head in _SHELLS or head in {"source", "."}:
                    ran += stdin + [a for a in tokens[at + 1 :] if a[:1] != "-"]
                for path in ran:
                    resolved = expand(path, cwd)
                    if resolved and os.path.normpath(resolved) in written:
                        return True
                continue
            program, certain = _program(head, tokens[head_index(tokens) + 1 :])
            on_stdin = not certain or not program or _is_stdin(program)
            # A heredoc on the interpreter's own command is refused whatever it
            # runs: a `<` file does not shield it (bash applies fd 0's redirects
            # left to right, and the `<` match is blind to quotes and comments),
            # and a named script's stdin is not treated as data (#998).
            if "<<" in piece or (heredoc and on_stdin and not stdin):
                return True
            args = tokens[head_index(tokens) + 1 :]
            if program and not _is_stdin(program):
                sources = stdin + [program]
            elif not certain:
                # The program is somewhere among the operands (`python3 -W
                # ignore s.py`): any one of them this command wrote counts.
                sources = stdin + [a for a in args if not a.startswith("-")]
            else:
                sources = stdin
            for path in sources:
                resolved = expand(path, cwd)
                if resolved and os.path.normpath(resolved) in written:
                    return True
    return False


# In-place editors: the flag is what makes them writers. `sed <foreign>` reads.
_INPLACE = {"sed", "perl", "awk", "gawk", "ruby"}

# A redirect that writes. `<`, `<<` and `<<<` read, and an fd duplication
# (`2>&1`, `>&-`) names no file at all, so the negative lookahead is what keeps
# `cmd 2>&1` from reading as a write to a file called `1`.
_WRITE_REDIRECT = re.compile(
    r"""
    (?: & | [0-9]+ )?
    (?: >> | >\| | > )
    (?! & )
    [ \t]*
    ( "[^"]*" | '[^']*' | (?: \\. | [^\s|;&()`{}<>] )+ )
    """,
    re.VERBOSE,
)

PATH_KEYS = ("file_path", "notebook_path")


def _git(cwd: str, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _real(path: str) -> str:
    """Physically resolve a path, so two spellings of one directory compare equal.

    macOS puts the usual scratch roots behind a ``/tmp`` -> ``/private/tmp``
    symlink, and ``git worktree list`` and ``git rev-parse --show-toplevel`` do
    not always agree on which form they print. Comparing the raw strings
    reports the session's OWN worktree as foreign — a false denial on every
    command in the session, which is the fastest possible way to get this hook
    switched off.
    """
    return os.path.realpath(path)


def _worktrees(cwd: str) -> list[str] | None:
    """Physical roots of every usable worktree of this repo, or None.

    ``--porcelain -z`` rather than the line-oriented form: with ``-z`` each
    record is NUL-terminated, so a worktree path containing a tab *or* a
    newline is read back intact. The shell implementation of this check could
    only detect the tab and had to refuse to answer on it, because a tab split
    its intermediate records and fabricated a branch name that could collide
    with a real ref. Python reading NUL-delimited records has neither problem.

    A ``prunable`` worktree — one whose directory has been deleted but whose
    record git still lists — is dropped. Treating it as real would let this
    guard deny a command and name a path that no longer exists, so the fix it
    suggests could not be followed. That is the worst answer it can give.
    """
    out = _git(cwd, "worktree", "list", "--porcelain", "-z")
    if out is None:
        return None
    roots: list[str] = []
    path: str | None = None
    prunable = False
    for record in out.split("\0"):
        if record.startswith("worktree "):
            if path is not None and not prunable:
                roots.append(_real(path))
            path, prunable = record[len("worktree ") :], False
        elif record.startswith("prunable"):
            prunable = True
    if path is not None and not prunable:
        roots.append(_real(path))
    return roots


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root + os.sep)


def _owning_foreign(path: str, own: str, foreign: list[str]) -> str | None:
    """The foreign worktree holding ``path``, or None.

    The deepest root containing the path owns it, own root included. Worktrees
    do nest: Claude Code's default puts them under the main checkout's
    ``.claude/worktrees/``, so a session in the main checkout writing there
    is inside its own root and a foreign one at once, and the deeper one is
    where the write lands.
    """
    best = None
    for root in [own, *foreign]:
        if _inside(path, root) and (best is None or len(root) > len(best)):
            best = root
    return None if best == own else best


def _positionals(args: list[str], flags_with_value: set[str]) -> list[str]:
    out, i = [], 0
    while i < len(args):
        if args[i] in flags_with_value:
            i += 2
            continue
        if not args[i].startswith("-"):
            out.append(args[i])
        i += 1
    return out


def _git_writes(sub: str, args: list[str]) -> bool:
    """Whether this git subcommand changes anything, given its arguments."""
    if sub in _MUTATING_GIT:
        return True
    # Output files, graded as writes into the directory git runs in: they land
    # there when relative, and `--output` truncates even a tracked file.
    # `-o` writes only for `archive` (`grep -o` and `ls-files -o` read).
    if any(a == "--output" or a.startswith("--output=") for a in args):
        return True
    if sub == "archive" and any(a.startswith("-o") for a in args):
        return True
    if sub == "format-patch":
        return "--stdout" not in args
    if sub == "bundle":
        first = next((a for a in args if not a.startswith("-")), None)
        return first == "create"
    if sub in _DUAL_READ_POSITIONALS:
        first = next((a for a in args if not a.startswith("-")), None)
        if first is None:
            # A bare `git stash` (or `stash -u`) is `stash push`. `git remote`
            # and `git reflog` with no positional default to a listing, and
            # `git worktree` and `git submodule` print usage.
            return sub == "stash"
        return first not in _DUAL_READ_POSITIONALS[sub]
    if sub == "config":
        if any(a in _CONFIG_READ_FLAGS for a in args):
            return False
        # `config user.name` and `config get user.name` read; a second
        # positional or a write flag writes.
        if any(a in _CONFIG_WRITE_FLAGS for a in args):
            return True
        positionals = _positionals(args, _CONFIG_FLAGS_WITH_VALUE)
        if positionals[:1] in (["get"], ["list"]):
            return False
        return len(positionals) != 1
    if sub in {"branch", "tag"}:
        if any(a in _REF_EDIT_FLAGS for a in args):
            return True
        return bool(_positionals(args, _REF_FLAGS_WITH_VALUE))
    return False


def _bypassed(cmd: str) -> bool:
    """Whether the bypass is set as a real assignment anywhere in this Bash call.

    Scoped to the assignment rather than a substring test over the command
    text, which is the point: a substring test is disarmed by anything that
    merely NAMES the variable — in this repo that includes grepping the docs
    that document it.
    """
    for forms in segments(cmd):
        for tokens in forms:
            head = head_index(tokens)
            if f"{BYPASS}=1" in tokens[:head]:
                return True
    return False


# The two grades of evidence `_write_targets` yields.
#
# DEFINITE is a path something in the command is unambiguously writing: a
# mutating git call's directory, a write redirect's target, a file argument of
# `cp`/`rm`/`tee`/`sed -i`. REACH is a path the command only *reaches into* —
# the target of a `cd`, or anything named near an interpreter whose code this
# guard cannot read.
#
# Both deny a foreign worktree, because a reach into one is the failure. Only
# DEFINITE arms the main-checkout warning, so `python3 scripts/foo.py` in the
# main checkout — a read as far as anything here can tell — does not spend the
# session's one warning on itself.
DEFINITE = "definite"
REACH = "reach"
# A `git merge --ff-only --no-overwrite-ignore origin/<branch>`: a DEFINITE
# write, but one that moves a branch only forward to where upstream already
# is. `_main_local` lets it into a clean main checkout on its default branch.
FAST_FORWARD = "fast-forward"
# Any other mutating git call: a DEFINITE write whose target is the directory
# git runs in, not a file it writes. It acts on the whole checkout, so
# `_main_local` must never judge that directory as an ignored path.
GIT = "git"

# A path the command removes, or changes recursively (`_deleted`). git cannot
# restore an ignored file, so `_main_local` lets a session write one but not
# remove it.
DELETE = "delete"

# The options a fast-forward may carry. An allowlist, because git takes the
# last of `--ff-only`/`--ff`/`--no-ff` and any unambiguous abbreviation
# (`--no-f`), so a list of refused spellings always misses one.
_FAST_FORWARD_REQUIRED = {"--ff-only", "--no-overwrite-ignore"}
_FAST_FORWARD_FLAGS = _FAST_FORWARD_REQUIRED | {"-q", "--quiet", "-v", "--verbose"}


def _fast_forward(target: str, sub: str, args: list[str]) -> bool:
    """Whether a git call run in ``target`` only fast-forwards it from upstream.

    Only `merge --ff-only --no-overwrite-ignore origin/<branch>`, where
    <branch> is the one ``target`` has checked out. Any other option, or
    another branch, makes it an ordinary write.

    `--no-overwrite-ignore` is required because git otherwise replaces an
    ignored file, such as a `.env`, when an incoming commit adds that path,
    and `git status` shows nothing beforehand. `git pull` rejects the option,
    so no pull qualifies: fetch first, which this guard does not refuse.
    """
    flags = {a for a in args if a.startswith("-")}
    operands = [a for a in args if not a.startswith("-")]
    if sub != "merge" or not _FAST_FORWARD_REQUIRED <= flags <= _FAST_FORWARD_FLAGS:
        return False
    current = _git(target, "branch", "--show-current")
    return bool(current) and operands == [f"origin/{current}"]


def _plain_git(cmd: str, tokens: list[str], git_args: list[str]) -> bool:
    """Whether a git call in ``cmd`` is spelled `git [-C <dir>] <subcommand>`.

    Only then does it act on the repo `_fast_forward` judges. `--git-dir`,
    `-c`, a wrapper, or a `GIT_*` variable set anywhere in the command (an
    earlier `export` included) can point git at another repo, whose files
    would then land in this checkout. An allowlist, as for the flags.
    """
    before = tokens[: len(tokens) - len(git_args) - 1]
    plain = before == ["git"] or (len(before) == 3 and before[:2] == ["git", "-C"])
    return plain and not re.search(r"\bGIT_\w+=", cmd)


def _write_targets(cmd: str, cwd: str):
    """Yield ``(resolved path, grade)`` per path this command writes or reaches.

    The evidence, in the order it is looked for:

      - ``git -C <path> <mutating subcommand>``, and a mutating git call with
        no ``-C``, which lands in the current directory (GIT, or FAST_FORWARD
        for a call that only fast-forwards; `_fast_forward`).
      - a path a writer command writes, or an in-place editor's file
        (DEFINITE, or DELETE for one it removes; `_deleted`). A copier's
        sources are read, so only its destination counts (`_writer_targets`).
      - after a ``cd <path>``, the new directory, when the command run there
        is not known to only read (REACH; `_reads_only`). A `cd` that leaves
        the session's working directory does not persist to the next Bash
        call, so `cd <foreign> && make` exists only to reach in. `cd <foreign>
        && git log` only reads, and is not evidence.
      - a write redirect's target (DEFINITE).
      - every path mentioned anywhere in a command that feeds an interpreter
        code it spells out — an inline-code flag, a heredoc beside an
        interpreter reading stdin, or a file the command writes and then runs
        (REACH). The code is opaque there, and that is the shape a ghost edit
        usually takes.

    Read-only uses of a foreign path are not evidence: a source argument
    (except when an option follows a copier's first operand, where every
    operand counts; see `_writer_targets`), a `--config <path>` or any other argument of a program, the script a program
    runs, and text inside a heredoc body (`_strip_heredoc_bodies`).

    A `cd` (or `pushd`) is tracked through the command in segment order, so a
    relative path or a git call with no ``-C`` after it resolves where it
    lands. Subshells are not tracked, so a `cd` inside one is taken to last for
    the rest of the command, which can only over-refuse. A redirect target is
    found on the whole command rather than per segment (see ``segments``), so a
    relative one is resolved against the starting directory and every `cd`
    target in the command.
    """
    raw = cmd
    cmd = _strip_heredoc_bodies(cmd)
    # A heredoc is asked of the command rather than this loop's segments: the
    # operator is stripped along with the rest of the redirect before the
    # split. The bodies are gone, but each operator stays on its header line.
    inline_interpreter = _code_in_command(cmd, cwd)
    cur = cwd
    bases = [cwd]
    for forms in segments(cmd):
        moved_to = None
        for tokens in forms:
            head_at = head_index(tokens)
            head = head_word(tokens)
            args = tokens[head_at + 1 :]
            if head in _INTERPRETERS and _inline_code(head, args):
                inline_interpreter = True
            # Only a `cd` in command position: `rg cd <path>` is a read.
            if head in {"cd", "pushd"}:
                operands = [t for t in args if not t.startswith("-")]
                resolved = expand(operands[0], cur) if operands else None
                if resolved:
                    moved_to = _real(resolved)
                continue
            for dir_override, sub, git_args in git_calls(tokens):
                if not _git_writes(sub, git_args):
                    continue
                target = expand(dir_override, cur) if dir_override else cur
                if not target:
                    continue
                ff = _plain_git(cmd, tokens, git_args) and _fast_forward(
                    target, sub, git_args
                )
                yield _real(target), FAST_FORWARD if ff else GIT
            written = _writer_targets(head, tokens, head_at)
            deleted = _deleted(head, args, written)
            for token in written:
                resolved = expand(token, cur)
                if resolved:
                    yield _real(resolved), DELETE if token in deleted else DEFINITE
            # `tokenize` drops its `shlex` form when a quote is unbalanced.
            whole = len(forms) > 1
            if cur is not cwd and not _reads_only(head, tokens, head_at, whole=whole):
                yield cur, REACH
        if moved_to:
            cur = moved_to
            bases.append(cur)
    for match in _WRITE_REDIRECT.finditer(cmd):
        target = match.group(1).strip("\"'")
        for base in dict.fromkeys(bases):
            resolved = expand(target, base)
            if resolved:
                yield _real(resolved), DEFINITE
    if inline_interpreter:
        # The paths are inside the code, so there is nothing to tokenize. Every
        # path-looking run of text in the command — absolute, or relative with
        # a leading `./` or `../` — is offered instead, and the caller decides
        # which of them lands in a foreign worktree. Heredoc bodies included:
        # that is where the code usually is.
        for match in re.finditer(r"(?:\.\.?/|\$HOME|~|/)[^\s\"'`,;:)\]}]*", raw):
            resolved = expand(match.group(0), cwd)
            if resolved:
                yield _real(resolved), REACH


SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
RESOLVER = os.path.join(SCRIPT_DIR, "worktree-name-for.sh")
WORKTREE_REMOVE = os.path.join(SCRIPT_DIR, "worktree-remove.sh")

# The resolver only ever prints a name scripts/lib/worktree-name.sh accepts.
# This only keeps an unexpected stdout (a stray line, a stub) out of the reason.
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _name_for(holder: str, cwd: str) -> str | None:
    """The ``EnterWorktree`` ``name`` that hands back ``holder``, if any.

    ``worktree-name-for.sh`` owns the answer. A missing, failing, crashing or
    slow resolver yields None: the refusal still stands, and only the route it
    offers falls back to the ``path`` wording.
    """
    try:
        proc = subprocess.run(
            [RESOLVER, holder], cwd=cwd, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        # UnicodeError: text=True decodes strictly, and an escape from here
        # reaches main()'s fail-open handler, which would drop the denial.
        return None
    name = proc.stdout.strip()
    if proc.returncode != 0 or not _NAME_RE.match(name):
        return None
    return name


def _is_main_checkout(holder: str) -> bool:
    """Whether ``holder`` is the repo's main working tree, not a linked one."""
    out = _git(
        holder, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"
    )
    if not out:
        return False
    parts = out.splitlines()
    return len(parts) == 2 and bool(parts[0]) and parts[0] == parts[1]


def _main_local(target: str, grade: str, holder: str, roots: list[str]) -> bool:
    """Whether a write into a foreign ``holder`` touches only main's local state.

    Two writes into the MAIN checkout put no one's work at risk:

      - a definite write to a path git ignores and does not track, such as
        co-review's `.co-review.yml` or a `.env`, which changes no tracked
        file. `.claude/` and `.git/` are excluded at any depth, however they
        are ignored: they hold agent and repo config. So is a directory with
        another of the repo's worktrees (``roots``) inside it.
      - a fast-forward from upstream (`FAST_FORWARD`), when nothing tracked
        is modified and main is on its default branch. It updates tracked
        files, but only to commits upstream already has, and git refuses it
        rather than replace an ignored file (`_fast_forward`).

    A linked worktree gets neither: its ignored files are its own session's
    state. A REACH grade gets neither: its target is a guess. Nor does any
    other git call (GIT): it acts on the checkout, not on its directory. Nor
    does removing a file (DELETE). Overwriting one is allowed, so an ignored
    file's old content can still be lost.
    """
    if grade in (REACH, GIT, DELETE) or not _is_main_checkout(holder):
        return False
    if grade == FAST_FORWARD:
        # Untracked files are not checked: git refuses a merge that would
        # overwrite one.
        dirty = _git(holder, "status", "--porcelain", "--untracked-files=no")
        branch = _git(holder, "branch", "--show-current")
        return dirty == "" and bool(branch) and branch == _default_branch(holder)
    rel = os.path.relpath(target, holder)
    # Folded, because macOS opens `.CLAUDE/` as `.claude/`.
    parts = {part.lower() for part in rel.split(os.sep)}
    if rel == "." or parts & {".claude", ".git"}:
        return False
    if any(root != holder and _inside(root, target) for root in roots):
        return False
    ignored = _git(holder, "check-ignore", "-q", "--", rel) is not None
    tracked = _git(holder, "ls-files", "--error-unmatch", "--", rel) is not None
    return ignored and not tracked


def _route(holder: str, name: str | None, *, is_main: bool = False) -> str:
    # The ExitWorktree step is conditional in the prose, as in
    # guard-enter-by-path.py: outside a worktree it is a no-op that still
    # reports is_error (#1001), and no hook input says which case applies.
    if is_main:
        # EnterWorktree refuses the main working tree as "not a linked
        # worktree", so offering it sends the agent into a second refusal.
        route = (
            f"  - {holder} is the main checkout, which `EnterWorktree` cannot enter. "
            "If this session is in a worktree, call `ExitWorktree` with `action: keep`: "
            "that returns the session to the main checkout, and the command can then "
            "run from there. For a worktree teardown, run "
            f"`{shlex.quote(WORKTREE_REMOVE)} <path>` from the main checkout instead.\n"
        )
        # With no known default branch `_main_local` refuses every fast-forward.
        branch = _default_branch(holder)
        if branch:
            git = f"git -C {shlex.quote(holder)}"
            route += (
                "  - To only bring it up to date with `origin`, run "
                f"`{git} fetch origin`, then "
                f"`{git} merge --ff-only --no-overwrite-ignore origin/{branch}`. That "
                "is allowed from here while it has no modified tracked file and is on "
                f"`{branch}`. `git pull` is refused, because it can replace an ignored "
                "file.\n"
            )
        return route
    if name:
        return (
            f"  - Enter it instead: `EnterWorktree` with `name: {name}` hands it back "
            "with no approval prompt. If this session is already in a worktree, call "
            "`ExitWorktree` with `action: keep` first; otherwise skip that step, because "
            "outside a worktree it is a no-op that reports an error. "
            f"Then call `EnterWorktree` with `name: {name}`.\n"
        )
    return (
        f"  - Enter it instead: `EnterWorktree` with `path: {holder}`, or re-run from "
        "inside it. Entering by `path` raises an approval prompt that no allow rule "
        "lifts, so an unattended or Remote Control session cannot answer it.\n"
    )


def _reason(
    target: str, holder: str, name: str | None, *, is_main: bool = False
) -> str:
    return (
        f"{holder} is a worktree this session has not entered, and this command writes "
        f"into it ({target}).\n\n"
        f"{_route(holder, name, is_main=is_main)}"
        "  - Which `EnterWorktree` call reaches which worktree, and why: the "
        "`worktree-entry` skill.\n"
        "  - Do not reach in with `git -C <path>`, `cd <path> && …`, or an absolute path. "
        "That succeeds quietly, so the user's shell, editor, prompt and build stay "
        "pointed at this tree while the work lands in that one — their verification "
        "verifies nothing and their editor shows stale content.\n"
        "  - It also costs any sidebar or tab title its signal: this session keeps advertising "
        "the checkout it launched from while the work happens elsewhere.\n\n"
        'The rule is "stand in the tree you write" (agent-guidance, portable.md).'
    )


WARN = (
    "This is the MAIN checkout and it is on the default branch, and this is the "
    "session's first write to it. Write-work belongs in its own worktree: "
    "create the worktree first with EnterWorktree, and do the editing there. "
    "Not blocking — a deliberate one-line fix is fine, and this fires once per session."
)


def _warned_already(session: str | None) -> bool:
    """Whether this session has had the warning, stamping it if not.

    Keyed by session id, and hashed because the id arrives as untrusted hook
    stdin and is interpolated into a path. A session with no id is treated as
    already warned rather than warned on every call.
    """
    if not session:
        return True
    state_dir = os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "claude-foreign-worktree"
    )
    try:
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        os.chmod(state_dir, 0o700)
        stamp = os.path.join(state_dir, hashlib.sha256(session.encode()).hexdigest())
        # One atomic create, so parallel calls cannot both see no stamp.
        os.close(os.open(stamp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        return False
    except FileExistsError:
        return True
    except OSError:
        return True  # cannot remember: stay quiet rather than warn every call


def _emit(payload: dict) -> None:
    print(json.dumps(payload))


def _deny(target: str, holder: str, cwd: str) -> None:
    is_main = _is_main_checkout(holder)
    name = None if is_main else _name_for(holder, cwd)
    _emit(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": _reason(
                    target, holder, name, is_main=is_main
                ),
            }
        }
    )


def _warn() -> None:
    # No permissionDecision: this must not touch the permission flow. See the
    # module docstring for why the warning is not written to stderr.
    _emit(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": WARN,
            },
            "systemMessage": WARN,
        }
    )


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return  # malformed payload: don't interfere with normal flow

    try:
        tool = data.get("tool_name")
        tool_input = data.get("tool_input", {}) or {}
        cwd = data.get("cwd") or os.getcwd()

        if tool == "Bash":
            cmd = tool_input.get("command", "")
            if not cmd or _bypassed(cmd):
                return
            targets = list(_write_targets(cmd, cwd))
        elif tool in {"Edit", "Write", "NotebookEdit"}:
            raw = next(
                (
                    tool_input[k]
                    for k in PATH_KEYS
                    if isinstance(tool_input.get(k), str) and tool_input[k]
                ),
                None,
            )
            if raw is None:
                return
            resolved = expand(raw, cwd)
            if not resolved:
                return
            targets = [(_real(resolved), DEFINITE)]
        else:
            return

        if not targets:
            return

        own_top = _git(cwd, "rev-parse", "--show-toplevel")
        if not own_top:
            return  # not in a repo: nothing here is a worktree question
        own_top = _real(own_top)

        roots = _worktrees(cwd)
        if roots is None:
            return  # cannot enumerate: fail open rather than guess
        foreign = [r for r in roots if r != own_top]

        for target, grade in targets:
            holder = _owning_foreign(target, own_top, foreign)
            if holder and not _main_local(target, grade, holder, roots):
                _deny(target, holder, cwd)
                return

        # No foreign write. The remaining question is whether write-work is
        # happening in a main checkout that should be left alone.
        if not any(g != REACH and _inside(t, own_top) for t, g in targets):
            return
        git_dir = _git(cwd, "rev-parse", "--path-format=absolute", "--git-dir")
        common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if not git_dir or git_dir != common:
            return  # a linked worktree: this session is already isolated
        head = _git(cwd, "branch", "--show-current")
        if not head or head != _default_branch(cwd):
            return
        if not _warned_already(data.get("session_id")):
            _warn()
    except Exception:
        return  # a guard that breaks the session is worse than what it prevents


def _default_branch(cwd: str) -> str | None:
    """The repo's default branch, by the strongest evidence available.

    ``origin/HEAD`` is what the remote says, so it is asked first. A repo with
    no remote — every fixture, and plenty of local-only repos — falls back to
    a ``hooks.pinnedBranch`` pin where one is set, then to whichever of ``main``/``master`` exists.
    """
    ref = _git(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if ref and "/" in ref:
        return ref.split("/", 1)[1]
    pinned = _git(cwd, "config", "--get", "hooks.pinnedBranch")
    if pinned:
        return pinned
    for name in ("main", "master"):
        if _git(cwd, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
            return name
    return None


if __name__ == "__main__":
    main()
