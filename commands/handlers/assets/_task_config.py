#!/usr/bin/env python3
"""Find and read the task config: `dev_docs/tasks/.task-config.yml` overlaid
with `.task-config.local.yml`, local leaf values winning.

Stdlib only, so the handler assets stay runnable as plain `python3 ...` with no
dependency. That rules out a YAML parser, so this reads only the two shapes the
dispatch reads need: a top-level `key: value`, and `key: value` one level under
a top-level `section:`. A value in a form it does not read (a flow mapping, a
block scalar, an anchor) raises `ConfigError` rather than being misread.

Where the files are. `/task-config` puts `dev_docs/tasks/` in the repo's local
exclude for every handler except `repo-pr`, and the local override is
gitignored for all of them. A linked worktree checks out tracked files only, so
it usually holds neither file. Each is therefore looked up in this checkout
first and then in the main checkout, the same rule `scripts/preflight.sh`
applies to an auto-pilot run. This checkout's own copy wins when present,
because a config committed on the branch is the one that applies there.
"""

import re
import subprocess
from pathlib import Path

CONFIG_DIR = Path("dev_docs") / "tasks"
COMMITTED_CONFIG = ".task-config.yml"
LOCAL_CONFIG = ".task-config.local.yml"


class ConfigError(Exception):
    """A config file exists but cannot be read, or holds a value this reader
    does not parse. Never reported as an unset key."""


def _git(cwd, *args):
    """`git -C <cwd> <args>` stdout, stripped, or None on any failure."""
    try:
        out = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = out.stdout.strip()
    return value if out.returncode == 0 and value else None


def checkout_roots(cwd=None):
    """[this checkout's top level, the main checkout's] with duplicates
    dropped, or [] outside a git checkout."""
    cwd = Path.cwd() if cwd is None else Path(cwd)
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if top is None:
        return []
    roots = [Path(top)]
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is not None and Path(common).name == ".git":
        main = Path(common).parent
        if main.resolve() != roots[0].resolve():
            roots.append(main)
    return roots


def config_paths(cwd=None):
    """(committed, local): each the first existing file across
    `checkout_roots`, or None when no root holds it."""
    roots = checkout_roots(cwd)

    def first(name):
        for root in roots:
            path = root / CONFIG_DIR / name
            if path.is_file():
                return path
        return None

    return first(COMMITTED_CONFIG), first(LOCAL_CONFIG)


# A double-quoted value without escapes, or a single-quoted one without doubled
# quotes, then an optional comment. Any other quoting is refused, not misread.
_QUOTED = re.compile(r"\"([^\"\\]*)\"\s*(#.*)?$|'([^']*)'\s*(#.*)?$")


def _scalar(raw):
    """A plain or quoted YAML scalar, minus any trailing comment. None for an
    empty or null value."""
    raw = raw.strip()
    if raw.startswith("#"):
        return None  # `key: # comment` is YAML null
    quoted = _QUOTED.match(raw)
    if quoted:
        return quoted.group(1) if quoted.group(1) is not None else quoted.group(3)
    value = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
    return None if value in ("", "~", "null") else value


# A value that opens one of these is YAML this reader does not parse.
_UNREAD = ("{", "[", "|", ">", "&", "*", "!")


def _checked_scalar(raw, where):
    stripped = raw.strip()
    if stripped.startswith(_UNREAD) or (
        # escapes, doubled quotes, an unclosed quote, or text after the close
        stripped.startswith(("'", '"')) and not _QUOTED.match(stripped)
    ):
        raise ConfigError(f"{where}: `{stripped}` is YAML this reader does not parse")
    return _scalar(raw)


def _value(lines, i, raw, where):
    """The scalar on line `i`, refusing an empty value that opens a nested
    block (a mapping or a list on the following lines): that is a value this
    reader does not parse, not an unset key."""
    value = _checked_scalar(raw, where)
    if value is not None:
        return value
    if re.split(r"\s+#", raw, maxsplit=1)[0].strip():
        return None  # an explicit `~` or `null`
    width = len(lines[i]) - len(lines[i].lstrip())
    for line in lines[i + 1 :]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        nested = len(line) - len(line.lstrip())
        if nested > width or line.lstrip().startswith("- "):
            raise ConfigError(
                f"{where}: a nested block is YAML this reader does not parse"
            )
        break
    return None


def read_top(text, key):
    """The scalar at top-level `key`, or None."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(rf"{re.escape(key)}:(\s.*)?$", line)
        if m:
            return _value(lines, i, m.group(1) or "", key)
    return None


def read_leaf(text, section, key):
    """The scalar at `section.key`, or None. Reads a top-level `section:` line,
    then `key: value` at the block's own indent."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        m = re.match(rf"{re.escape(section)}:(\s.*)?$", line)
        if m:
            rest = re.split(r"\s+#", (m.group(1) or ""), maxsplit=1)[0].strip()
            if rest in ("~", "null"):
                return None  # a null section sets nothing under it
            if rest and not rest.startswith("#"):
                raise ConfigError(
                    f"{section}: `{rest}` is YAML this reader does not parse"
                )
            start = i
            break
    if start is None:
        return None
    indent = None
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        width = len(line) - len(line.lstrip())
        if width == 0:
            if line.startswith("-"):
                raise ConfigError(
                    f"{section}: a block sequence is YAML this reader does not parse"
                )
            return None
        indent = width if indent is None else indent
        if width == indent and re.match(r"-(\s|$)", line.lstrip()):
            raise ConfigError(
                f"{section}: a block sequence is YAML this reader does not parse"
            )
        m = re.match(rf"\s+{re.escape(key)}:(\s.*)?$", line)
        if width == indent and m:
            return _value(lines, i, m.group(1) or "", f"{section}.{key}")
    return None


def read_key(text, dotted):
    """`read_top` for `key`, `read_leaf` for `section.key`."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)?", dotted or ""):
        raise ValueError(f"key must be `key` or `section.key`, got {dotted!r}")
    section, sep, key = dotted.partition(".")
    if not sep:
        return read_top(text, dotted)
    return read_leaf(text, section, key)


def _read(path):
    try:
        return path.read_text()
    except OSError as exc:
        raise ConfigError(f"{path}: {exc.strerror or exc}") from exc


def merged(dotted, cwd=None):
    """(value, source path) for `dotted` from the merged view, local winning;
    (None, None) when neither file sets it."""
    committed, local = config_paths(cwd)
    for path in (local, committed):
        if path is None:
            continue
        value = read_key(_read(path), dotted)
        if value is not None:
            return value, path
    return None, None
