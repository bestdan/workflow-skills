"""Find the writes a tool call makes into a repo's MAIN checkout.

Used by ``guard-foreign-worktree.py``, which refuses them, and by
``main-checkout-notice.py``, which tells the user about the ones that got past.

WHY ANY REPO. Several agents share each main checkout, and the user pulls into
it. In December 2026 three Codex threads left 20 uncommitted files in one, and
most arrived by ``cp -R`` from a session standing in a different repo. So every
target is asked which checkout owns it, whatever repo the session is in.

WHAT IS REFUSED. Changing a tracked file, or creating one git does not ignore.
Nothing else is: reads, ignored files, a linked worktree, ``git pull``, ``git
worktree add`` and git's own branch and undo commands all pass, and so does a
program run by name, whose writes no parser can see. An unknown shape passes: a
guard that refuses ordinary work gets switched off.

Not guarded at all: a repo with no commit yet (it cannot have a worktree), one
under a scratch directory, a hosted or CI checkout (the clone is the sandbox),
and a checkout whose owner opted out (`allowed`, `CONFIG`).
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile

from inline_code import python_targets, script_targets
from shell_scan import CLOSE, KEYWORDS, OPEN, Command, Function, plain, scan

BYPASS = "WORKFLOW_SKILLS_ALLOW_MAIN_WRITE"
CONFIG = "workflow-skills.allowMainWrites"
SCRATCH = "WORKFLOW_SKILLS_SCRATCH_ROOTS"

# How a target is written, which decides what makes it a violation.
WRITE = "write"  # creates or changes the file, through a symlink if it is one
REPLACE = "replace"  # the same, but takes a symlink's place
REMOVE = "remove"  # only matters when git tracks it
TREE = "tree"  # writes unnamed files somewhere under this directory

MAX_TARGETS = 1000


def _git(cwd: str, *args: str, stdin: str | None = None) -> tuple[int, str]:
    try:
        out = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
            input=stdin,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        return -1, ""
    return out.returncode, out.stdout


# --- Which checkout owns a path ---------------------------------------------


def _scratch_roots() -> list[str]:
    named = os.environ.get(SCRATCH)
    if named is not None:
        roots = named.split(":")
    else:
        roots = ["/tmp", "/var/tmp", "/var/folders", tempfile.gettempdir()]
    return [os.path.realpath(r) for r in roots if r]


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


_owners: dict[str, str | None] = {}


def main_checkout_of(path: str) -> str | None:
    """The guarded main checkout that holds ``path``, or None."""
    folder = path
    while not os.path.isdir(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent
    if folder not in _owners:
        _owners[folder] = _main_checkout(folder)
    return _owners[folder]


def _main_checkout(folder: str) -> str | None:
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true" or os.environ.get("CI"):
        return None
    if any(_inside(folder, root) for root in _scratch_roots()):
        return None
    code, out = _git(
        folder,
        "rev-parse",
        "--path-format=absolute",
        "--show-toplevel",
        "--git-dir",
        "--git-common-dir",
        "--show-superproject-working-tree",
    )
    lines = out.splitlines()
    if code != 0 or len(lines) < 3:
        return None  # not in a repo, or inside `.git`
    top, git_dir, common = lines[:3]
    if git_dir != common:
        return None
    # A submodule's git dir always looks like a main one. What matters is which
    # checkout of the superproject it sits in.
    if len(lines) > 3 and lines[3] and not main_checkout_of(lines[3]):
        return None
    if _git(top, "rev-parse", "--verify", "--quiet", "HEAD")[0] != 0:
        return None
    if _git(top, "config", "--type=bool", "--get", CONFIG)[1].strip() == "true":
        return None
    return os.path.realpath(top)


def _bad(top: str, targets: list[tuple[str, str]]) -> str | None:
    """The first target that changes something git tracks or would show.

    All of them are asked about at once, because a wildcard can name hundreds.
    """
    rels = {path: os.path.relpath(path, top) for path, _ in targets}
    names = sorted(set(rels.values()) - {"."})
    tracked: set[str] = set()
    for i in range(0, len(names), 200):
        specs = [f":(literal){n}" for n in names[i : i + 200]]
        for name in _git(top, "ls-files", "-z", "--", *specs)[1].split("\0"):
            while name and name not in tracked:
                tracked.add(name)
                name = os.path.dirname(name)
    # A pattern such as `dist/` matches only a directory, so a name that does
    # not exist yet is asked about as one too.
    asked = names + [n + "/" for n in names if not os.path.lexists(f"{top}/{n}")]
    code, out = _git(top, "check-ignore", "-z", "--stdin", stdin="\0".join(asked))
    ignored = {n.rstrip("/") for n in out.split("\0")}
    for path, kind in targets:
        rel = rels[path]
        if rel == ".":
            if kind == TREE:
                return path
        elif rel in tracked:
            return path
        elif kind != REMOVE and code in (0, 1) and rel not in ignored:
            return path
    return None


def violation(targets, session: str | None = None) -> tuple[str, str] | None:
    """The first ``(path, main checkout)`` among ``targets`` that is refused."""
    groups: dict[str, list[tuple[str, str]]] = {}
    for path, kind in list(dict.fromkeys(targets))[:MAX_TARGETS]:
        if kind in {REMOVE, REPLACE}:
            # These touch a symlink itself, not what it names.
            folder, name = os.path.split(path)
            path = os.path.join(os.path.realpath(folder), name)
            top = main_checkout_of(os.path.dirname(path))
        else:
            path = os.path.realpath(path)
            top = main_checkout_of(path)
        if top:
            groups.setdefault(top, []).append((path, kind))
    for top, group in groups.items():
        found = None if allowed(session, top) else _bad(top, group)
        if found:
            return found, top
    return None


# --- Reading a command's arguments ------------------------------------------


def _operands(args: list[str], valued: str = "", long_valued=()) -> list[str]:
    """``args`` without options, or the values of the options named."""
    out: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return out + args[i + 1 :]
        if arg.startswith("--"):
            i += 2 if arg in long_valued else 1
        elif arg.startswith("-") and len(arg) > 1:
            i += 2 if arg[-1] in valued else 1
        else:
            out.append(arg)
            i += 1
    return out


def _option(args: list[str], short: str, long: str = "") -> str | None:
    """The value of ``-s V``, ``-xs V``, ``-sV``, ``--long V`` or ``--long=V``."""
    for i, arg in enumerate(args):
        if arg == "--":
            return None
        if (short and re.fullmatch(rf"-\w*{short}", arg)) or (
            long and arg == f"--{long}"
        ):
            return args[i + 1] if i + 1 < len(args) else None
        if long and arg.startswith(f"--{long}="):
            return arg.split("=", 1)[1]
        if short and arg.startswith(f"-{short}"):
            return arg[2:]
    return None


def _has(args: list[str], letters: str, *longs: str) -> bool:
    for arg in args:
        if arg == "--":
            return False
        if arg.startswith("--"):
            if arg.split("=", 1)[0] in longs:
                return True
        elif arg.startswith("-") and set(letters) & set(arg[1:]):
            return True
    return False


# The option letters that may share a cluster with an in-place editor's flag.
# Only BSD sed spells it `-I`: to perl and ruby that is an include path.
_INPLACE = {
    "sed": re.compile(r"-[nErsuz]*[iI]|--in-place"),
    "gsed": re.compile(r"-[nErsuz]*i|--in-place"),
    "perl": re.compile(r"-[pnlwa0-9]*i"),
    "ruby": re.compile(r"-[pnlwa]*i"),
    "yq": re.compile(r"-[PerM]*i|--inplace"),
}
_PROGRAM = {
    "sed": re.compile(r"-[nErsuz]*[ef]|--expression|--file"),
    "gsed": re.compile(r"-[nErsuz]*[ef]|--expression|--file"),
    "perl": re.compile(r"-[pnlwa0-9]*[eE]"),
    "ruby": re.compile(r"-[pnlwa]*e"),
}


def _edits(words: list[str]) -> bool:
    """Whether ``words`` run an in-place editor."""
    flag = _INPLACE.get(os.path.basename(words[0])) if words else None
    if not flag:
        return False
    for word in words[1:]:
        if word in {";", "+"}:
            return False  # the end of a `find -exec`
        if flag.match(word):
            return True
    return False


_PATCH_FILE = re.compile(
    r"^\*\*\* (Add File|Update File|Delete File|Move to): (.+)$", re.M
)


def patch_targets(patch: str, cwd: str | None):
    """The files an ``apply_patch`` envelope changes."""
    for action, name in _PATCH_FILE.findall(patch):
        path = _resolve(name.strip(), cwd, literal=True)
        if path:
            yield path, REMOVE if action == "Delete File" else WRITE


def _resolve(word: str, cwd: str | None, *, literal: bool = False) -> str | None:
    """A word as an absolute path, or None when it cannot be known."""
    if not literal:
        for name, value in (("HOME", os.path.expanduser("~")), ("PWD", cwd)):
            match = re.match(rf"\$(?:{name}\b|\{{{name}\}})", word)
            if match and value:
                word = value + word[match.end() :]
        if "$" in word:
            return None
        word = plain(os.path.expanduser(word))
    if not word or "\0" in word:
        return None
    if os.path.isabs(word):
        return os.path.normpath(word)
    return os.path.normpath(os.path.join(cwd, word)) if cwd else None


_ASSIGN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
_VARIABLE = re.compile(r"\$(?:\{(\w+)(?:\[[@*]\])?\}|(\w+))")
# Stands in code for a value only the shell knows. No real path holds it.
_UNKNOWN = "\uf8ff"
_WILD = re.compile(r"[*?\[]")
# Commands that run the one after them, with the option letters that take a value.
_WRAPPERS = {
    "sudo": "ugpCDhrRtT",
    "env": "uC",
    "nice": "n",
    "timeout": "ks",
    "command": "",
    "nohup": "",
    "exec": "a",
    "builtin": "",
    "rtk": "",
}
_DECLARE = {"export", "local", "readonly", "declare", "typeset"}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
_PYTHON = re.compile(r"python[0-9.]*$")
_SCRIPT_FLAGS = {"node": "ep", "bun": "e", "ruby": "e"}
_COPIES = {"cp": "tS", "mv": "tS", "ln": "tS", "install": "tSmog"}


class _Shell:
    """Walks scanned commands, tracking the directory and plain variables."""

    def __init__(self, cwd: str | None) -> None:
        self.cwd = cwd
        self.previous = cwd
        self.pushed: list[str | None] = []
        self.vars: dict[str, list[str]] = {}
        self.functions: dict[str, list] = {}
        self.targets: list[tuple[str, str]] = []
        self.grants: list[str] = []
        self.named: list[str] = []
        self.made: list[str] = []  # worktrees and clones this command creates
        self.pipe: list[Command] = []  # what feeds the current command
        self.depth = 0

    def run(self, items: list) -> None:
        if self.depth > 5:
            return
        self.depth += 1
        scopes: list[str | None] = []
        for item in items:
            if item == OPEN:
                scopes.append(self.cwd)
            elif item == CLOSE:
                self.cwd = scopes.pop() if scopes else self.cwd
            elif isinstance(item, Function):
                self.functions[item.name] = item.body
            elif isinstance(item, Command):
                self._command(item)
                self.pipe = [*self.pipe, item] if item.piped else []
        self.depth -= 1

    def _code(self, code: str) -> None:
        """Run shell text given to another shell, which keeps its own directory."""
        here, pipe, self.pipe = self.cwd, self.pipe, []
        self.run(scan(code))
        self.cwd, self.pipe = here, pipe

    # --- words

    def _values(self, word: str, depth: int = 0) -> list[str]:
        """``word`` with each variable this command set replaced by its values."""
        match = _VARIABLE.search(word)
        name = match and (match[1] or match[2])
        if not match or name not in self.vars or depth > 4:
            return [word]
        out: list[str] = []
        for value in self.vars[name][:50]:
            if "$" not in value:
                joined = word[: match.start()] + value + word[match.end() :]
                out += self._values(joined, depth + 1)
        return out[:50] or [word]

    def _paths(self, word: str) -> list[str]:
        out: list[str] = []
        for value in self._values(word):
            out += self._matches(value)
        return out

    def _matches(self, value: str) -> list[str]:
        """The files an unquoted word names, its wildcards expanded."""
        path = _resolve(value, self.cwd)
        if not path:
            return []
        wild = _WILD.search(value)
        if not wild:
            return [path]
        fixed = _WILD.split(path)[0]
        # A wildcard near the root can walk the whole disk.
        if len(_WILD.findall(value)) > 4 or fixed.count("/") < 3:
            return []
        found = [hit for _, hit in zip(range(MAX_TARGETS), glob.iglob(path))]
        return found or [path]

    def _add(self, word: str, kind: str = WRITE) -> None:
        self.targets += [(path, kind) for path in self._paths(word)]

    # --- commands

    def _command(self, cmd: Command) -> None:
        for word in cmd.writes:
            self._add(word)
        words, assigned = self._unwrap(list(cmd.words))
        if not words:
            for name, value in assigned:
                self.vars[name] = self._values(value)
            return
        head, args = os.path.basename(words[0]), words[1:]
        for arg in args[:20]:
            if "/" in arg or arg == "..":
                static = _WILD.split(arg)[0]
                path = _resolve(self._values(static)[0], self.cwd)
                self.named += [path] if path else []
        if words[0] in self.functions:
            self.run(self.functions[words[0]])
        elif head in _DECLARE:
            for arg in args:
                match = _ASSIGN.fullmatch(arg)
                if match:
                    self.vars[match[1]] = self._values(match[2])
        elif head == "for" and args[1:2] == ["in"]:
            self.vars[args[0]] = [v for a in args[2:] for v in self._elements(a)]
        elif head == "read":
            names = _operands(args, "adinNptu")
            for name in names:
                self.vars[name] = []
            if names:
                self.vars[names[0]] = self._listed() if self.pipe else []
        elif head in {"cd", "pushd", "popd"}:
            self._move(head, args)
        elif head in _SHELLS:
            self._shell(args, cmd)
        elif head == "eval":
            self._code(plain(" ".join(args)))
        elif head == "xargs":
            self._xargs(args)
        elif head == "git":
            self._git(args)
        elif head in {"apply_patch", "applypatch"}:
            for patch in map(plain, [*args, *cmd.stdin]):
                self.targets += patch_targets(patch, self.cwd)
        elif _edits(words):
            self._inplace(head, args)
        elif _PYTHON.match(head) or head in _SCRIPT_FLAGS or head == "uv":
            self._interpreter(head, args, cmd)
        elif not {"--help", "--version"} & set(args):
            self._writer(head, args)

    def _unwrap(self, words: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
        """``words`` past any keyword, wrapper and assignment, and the latter."""
        assigned = []
        while words:
            match = _ASSIGN.fullmatch(words[0])
            if match:
                if match[1] == BYPASS:
                    self.grants.append(match[2])
                assigned.append((match[1], match[2]))
                words.pop(0)
            elif words[0] in KEYWORDS:
                words.pop(0)
            elif words[0] in _WRAPPERS:
                wrapper = words.pop(0)
                while words and words[0][:1] == "-":
                    flag = words.pop(0)
                    if wrapper == "command" and flag in {"-v", "-V"}:
                        return [], []  # asks where a program is
                    if flag[:2] != "--" and flag[-1] in _WRAPPERS[wrapper]:
                        words[:1] = []
                if wrapper == "timeout":
                    words[:1] = []
            else:
                break
        return words, assigned

    def _elements(self, word: str) -> list[str]:
        """What one word of a `for … in` list visits."""
        out: list[str] = []
        for value in self._values(word):
            out += self._matches(value) if _WILD.search(value) else [value]
        return out

    def _move(self, head: str, args: list[str]) -> None:
        operands = [a for a in args if a == "-" or not a.startswith("-")]
        if head == "popd":
            target = self.pushed.pop() if self.pushed else None
        elif not operands:
            target = os.path.expanduser("~") if head == "cd" else None
        elif operands[0] == "-":
            target = self.previous
        else:
            found = self._paths(operands[0])
            # A loop over directories visits each. One that matters is enough.
            guarded = [p for p in found if main_checkout_of(os.path.realpath(p))]
            target = next(iter(guarded or found), None)
        if head == "pushd":
            self.pushed.append(self.cwd)
        self.previous, self.cwd = self.cwd, target

    def _shell(self, args: list[str], cmd: Command) -> None:
        flags = [i for i, a in enumerate(args) if re.fullmatch(r"-\w*c", a)]
        if flags:
            for code in args[flags[0] + 1 : flags[0] + 2]:
                self._code(plain(code))
        elif not _operands(args) or _has(args, "s"):
            for body in self._stdin(cmd):
                self._code(plain(body))

    def _stdin(self, cmd: Command) -> list[str]:
        """The text a command reads, its own heredoc or one `cat` pipes to it."""
        if cmd.stdin or not self.pipe or self.pipe[-1].words != ["cat"]:
            return cmd.stdin
        return self.pipe[-1].stdin

    def _listed(self) -> list[str]:
        """Where the file names coming down this pipe are, as far as is known.

        `rg -l old docs | …` lists files under `docs`, and with no path named
        the files are under the current directory. Nothing is returned when a
        path in the pipe is unknown, or when `find` is given one that is absent.
        """
        out: list[str] = []
        for cmd in self.pipe:
            finds = cmd.words[:1] == ["find"]
            for word in cmd.words[1:]:
                if word.startswith("-"):
                    if finds and word not in {"-L", "-H", "-P"}:
                        break  # its starting points come first
                    continue
                if "$" in self._values(word)[0]:
                    return []
                paths = [p for p in self._paths(word) if os.path.exists(p)]
                if finds and not paths:
                    return []
                out += paths
        return out or ([self.cwd] if self.cwd else [])

    def _edit_listed(self, paths: list[str]) -> None:
        for path in paths:
            self.targets.append((path, TREE if os.path.isdir(path) else WRITE))

    def _xargs(self, args: list[str]) -> None:
        """`rg -l x | xargs sed -i …`: the files come down the pipe."""
        if any(_edits(args[i:]) for i, a in enumerate(args) if a[:1] != "-"):
            self._edit_listed(self._listed())

    def _find(self, head: str, args: list[str]) -> None:
        """`find … -exec sed -i …`, which edits files it does not name."""
        flags = {"-exec", "-execdir"} if head == "find" else {"-x", "-X", "--exec"}
        at = [i for i, a in enumerate(args) if a in flags and _edits(args[i + 1 :])]
        if not at:
            return
        starts = []
        for word in args[: at[0]]:
            if head == "find" and word in {"-L", "-H", "-P"}:
                continue
            if word[:1] in {"-", "!", "("}:
                break
            starts.append(word)
        for word in (starts if head == "find" else starts[1:]) or ["."]:
            self._edit_listed(self._paths(word))

    def _inplace(self, head: str, args: list[str]) -> None:
        valued = {"perl": "eEIMm", "ruby": "eIr"}.get(head, "ef")
        operands = _operands(args, valued, ("--expression", "--file"))
        program = _PROGRAM.get(head)
        if not program or not any(program.match(a) for a in args):
            operands = operands[1:]  # the first operand is the program
        for operand in operands:
            # It edits files that exist, which also drops BSD's `-i ''` suffix
            # and the program that follows it. A directory here stands for the
            # files a loop reads from it (`_listed`).
            self._edit_listed([p for p in self._paths(operand) if os.path.exists(p)])

    # --- commands that write

    def _into(self, sources: list[str], dest: str, kind: str, *, file=False) -> None:
        """A copy or move: into ``dest`` when it is a directory, else onto it."""
        for path in self._paths(dest):
            if file or not (os.path.isdir(path) or dest.endswith("/")):
                self.targets.append((path, kind))
                continue
            for source in sources:
                contents = source.endswith(("/", "/.")) or source == "."
                found = self._paths(source)
                if not found:
                    self.targets.append((path, TREE))
                for src in found:
                    names = [os.path.basename(src)]
                    if contents and os.path.isdir(src):
                        names = sorted(os.listdir(src))[:MAX_TARGETS]
                    self.targets += [(os.path.join(path, n), kind) for n in names]

    def _copy(self, head: str, args: list[str]) -> None:
        if head == "install" and _has(args, "d", "--directory"):
            return
        operands = _operands(args, _COPIES[head], ("--target-directory", "--suffix"))
        dest = _option(args, "t", "target-directory")
        if dest is None and len(operands) > 1:
            dest = operands.pop()
        elif dest is None and head == "ln" and operands:
            dest = "."
        if dest is None:
            return
        # `ln -n` and `-T` treat a link to a directory as the link itself.
        found = self._paths(dest)
        as_file = _has(args, "T", "--no-target-directory") or (
            head == "ln"
            and _has(args, "nh", "--no-dereference")
            and any(os.path.islink(p) for p in found)
        )
        self._into(operands, dest, WRITE if head == "cp" else REPLACE, file=as_file)
        if head == "mv":
            for word in operands:
                self._add(word, REMOVE)

    def _writer(self, head: str, args: list[str]) -> None:
        if head in {"tee", "sponge"}:
            for word in _operands(args):
                self._add(word)
        elif head in _COPIES:
            self._copy(head, args)
        elif head in {"rsync", "scp"}:
            if head == "rsync" and _has(args, "n", "--dry-run", "--list-only"):
                return
            longs = ("--exclude", "--include", "--filter", "--rsh", "--files-from")
            operands = _operands(args, "ef" if head == "rsync" else "FiJloPS", longs)
            if len(operands) > 1 and not re.match(r"[\w.@-]+:", operands[-1]):
                self._into(operands[:-1], operands[-1], WRITE)
        elif head in {"rm", "unlink", "shred"}:
            for word in _operands(args):
                self._add(word, REMOVE)
        elif head == "chmod":
            self._chmod(args)
        elif head == "touch":
            for word in _operands(args, "dtr"):
                # On a file that exists it changes no content.
                self.targets += [
                    (p, WRITE) for p in self._paths(word) if not os.path.exists(p)
                ]
        elif head == "truncate":
            for word in _operands(args, "sr", ("--size", "--reference")):
                self._add(word)
        elif head == "dd":
            for arg in args:
                if arg.startswith("of="):
                    self._add(arg[3:])
        elif head == "sort":
            out = _option(args, "o", "output")
            if out:
                self._add(out)
        elif head == "patch":
            self._patch(args)
        elif head in {"tar", "unzip"}:
            self._unpack(head, args)
        elif head in {"curl", "wget"}:
            self._download(head, args)
        elif head in {"find", "fd"}:
            self._find(head, args)

    def _chmod(self, args: list[str]) -> None:
        """git tracks one mode bit, so only a change to that one is a change."""
        operands = [a for a in args if not re.match(r"-[RvcfH]|--", a)]
        mode = operands[0] if operands else ""
        for word in operands[1:]:
            for path in self._paths(word):
                try:
                    runs = bool(os.stat(path).st_mode & stat.S_IXUSR)
                except OSError:
                    continue
                if re.fullmatch(r"[0-7]{3,4}", mode):
                    wanted = bool(int(mode, 8) & stat.S_IXUSR)
                elif re.fullmatch(r"[ua]*[+-][rw]*x[rw]*", mode):
                    wanted = "+" in mode
                else:
                    continue
                if runs != wanted and not os.path.isdir(path):
                    self.targets.append((path, REMOVE))

    def _patch(self, args: list[str]) -> None:
        if _has(args, "Cv", "--dry-run", "--check"):
            return
        out = _option(args, "o", "output")
        operands = _operands(args, "pdioBDFrVYz")
        if out:
            self._add(out) if out != "-" else None
        elif operands:
            self._add(operands[0])
        else:
            self._add(_option(args, "d", "directory") or ".", TREE)

    def _unpack(self, head: str, args: list[str]) -> None:
        if head == "unzip":
            if _operands(args, "dxP") and not _has(args, "lptcvzZ"):
                self._add(_option(args, "d") or ".", TREE)
            return
        # Old-style `tar xzf` has no dash on its first argument.
        mode = args[0].lstrip("-") if args and args[0][:2] != "--" else ""
        if _has(args, "O", "--to-stdout") or "O" in mode:
            return
        if "x" in mode or _has(args, "x", "--extract", "--get"):
            self._add(_option(args, "C", "directory") or ".", TREE)
        elif "c" in mode or _has(args, "c", "--create"):
            archive = _option(args, "f", "file")
            if not archive and mode.endswith("f") and len(args) > 1:
                archive = args[1]
            if archive and archive != "-":
                self._add(archive)

    def _download(self, head: str, args: list[str]) -> None:
        curl = head == "curl"
        if not curl and any(re.fullmatch(r"-\w*O-", a) for a in args):
            return  # `wget -qO- …` prints
        out = _option(
            args, "o" if curl else "O", "output" if curl else "output-document"
        )
        folder = (
            _option(args, "", "output-dir")
            if curl
            else _option(args, "P", "directory-prefix")
        )
        if not out and (
            _has(args, "O", "--remote-name") if curl else not _has(args, "", "--spider")
        ):
            urls = [a for a in args if "://" in a and "$" not in a]
            out = os.path.basename(urls[0].split("?")[0].rstrip("/")) if urls else None
        if out and out != "-":
            self._add(os.path.join(folder, out) if folder else out)

    def _git(self, args: list[str]) -> None:
        """The git commands that put new content in the working tree.

        Not the ones that move to a commit or undo an edit (`checkout`,
        `restore`, `stash`, `reset`, `merge`, `pull`): they are how a main
        checkout is brought up to date or cleaned.
        """
        here, previous = self.cwd, self.previous
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] == "-C" and i + 1 < len(args):
                self._move("cd", [args[i + 1]])
            i += 2 if args[i] in {"-C", "-c", "--git-dir", "--work-tree"} else 1
        sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("", [])
        if self.cwd:
            self.named.append(self.cwd)
        if not {"-h", "--help"} & set(rest):
            self._git_writes(sub, rest)
        self.cwd, self.previous = here, previous

    def _git_writes(self, sub: str, rest: list[str]) -> None:
        operands = _operands(rest, "bB" if sub == "worktree" else "")
        if sub in {"am", "cherry-pick", "revert"}:
            ends = {"--abort", "--quit", "--skip", "--show-current-patch"}
            if not ends & set(rest):
                self._add(".", TREE)
        elif sub == "apply":
            reads = {"--check", "--stat", "--numstat", "--summary", "--cached"}
            if not reads & set(rest) or "--apply" in rest:
                self._add(_option(rest, "", "directory") or ".", TREE)
        elif sub == "mv" and not _has(rest, "n", "--dry-run"):
            if len(operands) > 1:
                self._into(operands[:-1], operands[-1], REPLACE)
                for word in operands[:-1]:
                    self._add(word, REMOVE)
        elif sub == "rm" and not _has(rest, "n", "--dry-run", "--cached"):
            for word in operands:
                self._add(word, REMOVE)
        elif sub == "worktree" and operands[:1] == ["add"]:
            self.made += [p for w in operands[1:2] for p in self._paths(w)]
        elif sub in {"clone", "init"}:
            at = 1 if sub == "clone" else 0
            name = operands[at] if len(operands) > at else None
            if name is None and sub == "clone" and operands:
                name = re.sub(r"\.git$", "", os.path.basename(operands[0].rstrip("/")))
            self.made += self._paths(name) if name else []
        else:
            short = "o" if sub == "archive" else ""
            out = _option(rest, short, "output")
            if out:
                self._add(out)

    def _interpreter(self, head: str, args: list[str], cmd: Command) -> None:
        if head == "uv":
            if args[:1] != ["run"]:
                return
            at = next((i for i, a in enumerate(args) if _PYTHON.match(a)), None)
            head = "python3"
            args = args[at + 1 :] if at is not None else ["-"] if "-" in args else ["x"]
        is_python = bool(_PYTHON.match(head))
        letters = "c" if is_python else _SCRIPT_FLAGS[head]
        code, i = self._stdin(cmd), 0
        while i < len(args):
            arg = args[i]
            if re.fullmatch(rf"-\w*[{letters}]|--eval|--print", arg):
                code = args[i + 1 : i + 2]
                break
            if arg == "-":
                break
            if not arg.startswith("-") or arg == "-m":
                return  # a script, whose stdin is its data
            i += 2 if is_python and arg in {"-W", "-X"} else 1
        find = python_targets if is_python else script_targets
        for body in code:
            found = find(plain(_VARIABLE.sub(self._expand, body)), self.cwd)
            self.targets += [t for t in found if _UNKNOWN not in t[0]]

    def _expand(self, match: re.Match) -> str:
        """What the shell puts in place of a variable inside unquoted code."""
        name = match[1] or match[2]
        values = self.vars.get(name) or [_resolve(match[0], None) or "$"]
        return values[0] if "$" not in values[0] else _UNKNOWN


# --- The bypass -------------------------------------------------------------


def state_dir(session: str) -> str:
    """This session's directory. The id is untrusted input, so it is hashed."""
    root = os.path.join(os.environ.get("TMPDIR", "/tmp"), "claude-main-checkout")
    path = os.path.join(root, hashlib.sha256(session.encode()).hexdigest())
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _stamp(session: str, kind: str, top: str) -> str:
    digest = hashlib.sha256(top.encode()).hexdigest()
    return os.path.join(state_dir(session), f"{kind}-{digest}")


def allowed(session: str | None, top: str) -> bool:
    """Whether the user let this session write in ``top``."""
    return session is not None and os.path.exists(_stamp(session, "allow", top))


def _grant(session: str | None, value: str, cwd: str) -> None:
    """Record ``env WORKFLOW_SKILLS_ALLOW_MAIN_WRITE=<checkout> true``."""
    path = _resolve(value, cwd)
    top = main_checkout_of(os.path.realpath(path)) if path else None
    if session and path and top == os.path.realpath(path):
        open(_stamp(session, "allow", top), "w").close()


# --- What the guard and the notice call -------------------------------------


def refusal(data: dict) -> tuple[str, str] | None:
    """``(path, main checkout)`` when this PreToolUse call must be refused."""
    tool = data.get("tool_name")
    tool_input = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    session = data.get("session_id")
    command = tool_input.get("command") or ""
    once = False
    if tool == "Bash":
        shell = _Shell(cwd)
        shell.run(scan(command))
        targets = [
            t for t in shell.targets if not any(_inside(t[0], m) for m in shell.made)
        ]
        for grant in shell.grants:
            if grant == "1":
                once = True
            else:
                _grant(session, grant, cwd)
        named = [cwd, *shell.named]
    elif tool == "apply_patch":
        targets = list(patch_targets(command, cwd))
        named = [cwd]
    else:
        raw = tool_input.get("file_path") or tool_input.get("notebook_path")
        path = _resolve(raw, cwd, literal=True) if isinstance(raw, str) else None
        targets = [(path, WRITE)] if path else []
        named = []
    found = None if once else violation(targets, session)
    if found is None:
        remember(session, named + [p for p, _ in targets])
    return found


def snapshot(top: str) -> dict[str, str]:
    """Each changed file in ``top``, with what tells one edit from the next."""
    _, out = _git(top, "status", "--porcelain", "-z", "--untracked-files=all")
    found: dict[str, str] = {}
    records = iter(out.split("\0"))
    for record in records:
        if len(record) < 4:
            continue
        if record[0] in "RC":
            next(records, None)  # the old name
        name = record[3:]
        try:
            info = os.lstat(os.path.join(top, name))
            mark = f"{info.st_size}:{info.st_mtime_ns}"
            # Claude Code's sandbox leaves empty placeholder files untracked.
            if record.startswith("??") and info.st_size == 0:
                continue
        except OSError:
            mark = "gone"
        found[name] = f"{record[:2]}:{mark}"
    return found


def remember(session: str | None, paths: list[str]) -> None:
    """Snapshot each main checkout a command goes near, once per turn."""
    if not session:
        return
    tops = {main_checkout_of(os.path.realpath(p)) for p in dict.fromkeys(paths[:20])}
    for top in filter(None, tops):
        stamp = _stamp(session, "turn", top)
        if os.path.exists(stamp) or allowed(session, top):
            continue
        state = json.dumps({"top": top, "files": snapshot(top)})
        with open(stamp, "w") as out:
            out.write(state)


def turn_changes(session: str) -> list[tuple[str, list[str]]]:
    """Files that changed in each remembered checkout. Ends the turn."""
    out = []
    for stamp in sorted(glob.glob(os.path.join(state_dir(session), "turn-*"))):
        try:
            with open(stamp) as src:
                state = json.load(src)
            os.unlink(stamp)
        except (OSError, ValueError):
            continue
        before = state["files"]
        after = snapshot(state["top"])
        changed = sorted(n for n, mark in after.items() if before.get(n) != mark)
        if changed and not allowed(session, state["top"]):
            out.append((state["top"], changed))
    return out
