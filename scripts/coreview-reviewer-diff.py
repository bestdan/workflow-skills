#!/usr/bin/env python3
"""Write the diff co-review's reviewers read, with generated files left out.

Reads a unified diff (`gh pr diff`, `git diff`) on stdin and writes it to
`--out` with every generated file's section replaced by one stub line:

    [co-review] generated file omitted: uv.lock (+812 / -790; sha256 of its diff 3f…; head blob 9c1d2e4)

What counts as generated is pr-complexity.py's rule, loaded from that file so
the complexity score and the reviewer input cannot disagree: the default path
exclusions (lockfiles, codegen, vendored and minified files), the `exclude`
list in a `.co-review.yml`'s `complexity:` block, `linguist-generated` under
`--root`, and the `@generated` / `DO NOT EDIT` header markers.
`--no-default-excludes` turns off the defaults and the markers, as there.

A reviewer still sees that each omitted file changed and by how much, so a
lockfile moving in a change that claims to touch nothing still stands out.
The sha256 is of the omitted section's exact bytes, which ties the review to
what was withheld; the head blob is the post-image id from the section's
`index` line, `deleted` for a deletion, and `-` when the line is absent.

`--untracked <path>` (repeatable) appends a file `git diff` does not show as a
wholly added file, so `/co-review --local` sends its untracked files through
the same rule. A symlink is rendered as git renders one, its target as the
content, and is never followed; any other non-regular file gets a one-line
note in place of its bytes. So a link to a file outside the repository never
puts that file's bytes in the review.

Output on stdout, exit 0: one `omitted` line per left-out file, then

    REVIEWER-DIFF: kept=<files> omitted=<files> out=<path>

With `--json`, one object instead: `{"kept": n, "omitted": [{"path",
"additions", "deletions", "sha256", "blob"}], "out": path}`. Its `omitted`
array is what goes in the evidence record's `generated_omitted`.

`--out` is written whole or not at all. Exit 3 means stdin held no diff, which
is what a failed `gh pr diff` piped in looks like; `--out` is then removed, so
a reviewer chain that reads it fails rather than reading an older diff. Exit 2
is a usage error (bad flag, bad regex, unreadable config or untracked file).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "pr_complexity", Path(__file__).resolve().parent / "pr-complexity.py"
)
assert _SPEC is not None and _SPEC.loader is not None
pc = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("pr_complexity", pc)
_SPEC.loader.exec_module(pc)

NO_DIFF = 3
INDEX_RE = re.compile(r"^index [0-9a-f]+\.\.([0-9a-f]+)")


def split_sections(text: str) -> tuple[str, list[str]]:
    """The text before the first file, and one string per `diff --git` section.

    Every line inside a hunk starts with `+`, `-`, a space or `\\`, so a line
    that starts `diff --git ` always opens a new file.
    """
    preamble: list[str] = []
    sections: list[list[str]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
        else:
            preamble.append(line)
    return "".join(preamble), ["".join(s) for s in sections]


def untracked_section(path: str, top: str = "") -> str:
    """A file `git diff` does not show, as a section adding all of it. `path` is
    from `top`, or from the working directory.

    Read without following a symlink: a link is rendered as its target, the
    way git shows one, and a FIFO or device is noted, never opened."""
    where = os.path.join(top, path)
    try:
        st = os.lstat(where)
        if stat.S_ISLNK(st.st_mode):
            return symlink_text(path, os.readlink(where))
        if not stat.S_ISREG(st.st_mode):
            return (
                f"diff --git a/{path} b/{path}\n"
                f"[co-review] untracked {path} is not a regular file; not read\n"
            )
        fd = os.open(where, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            now = os.fstat(fd)
            if not stat.S_ISREG(now.st_mode) or (now.st_dev, now.st_ino) != (
                st.st_dev,
                st.st_ino,
            ):
                raise OSError(f"{path} changed while being read")
            data = fh.read()
    except OSError as exc:
        raise SystemExit(_usage(f"cannot read untracked file {path}: {exc}"))
    return untracked_text(path, data)


def symlink_text(path: str, target: str) -> str:
    """An untracked symlink as `git diff` shows an added one."""
    return (
        f"diff --git a/{path} b/{path}\nnew file mode 120000\n"
        f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+{target}\n"
        "\\ No newline at end of file\n"
    )


def untracked_text(path: str, data: bytes) -> str:
    """`untracked_section` for bytes already read: co-review-snapshot.py
    renders a frozen capture's untracked files through this same function."""
    head = f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
    if b"\0" in data:
        return head + f"Binary files /dev/null and b/{path} differ\n"
    lines = data.decode("utf-8", "replace").splitlines()
    if not lines:
        return head
    body = "".join(f"+{line}\n" for line in lines)
    return head + f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n" + body


def head_blob(section: str) -> str:
    for line in section.splitlines():
        if line.startswith("@@"):
            break
        m = INDEX_RE.match(line)
        if m:
            return "deleted" if set(m.group(1)) == {"0"} else m.group(1)
    return "-"


def stub(entry: dict) -> str:
    return (
        f"[co-review] generated file omitted: {entry['path']} "
        f"(+{entry['additions']} / -{entry['deletions']}; "
        f"sha256 of its diff {entry['sha256']}; head blob {entry['blob']})\n"
    )


def build(
    text: str,
    excludes: list[re.Pattern[str]],
    root: str | None,
    headers: bool,
) -> tuple[str, int, list[dict]]:
    """The reviewer diff, the number of files kept, and the omitted entries."""
    preamble, sections = split_sections(text)
    parsed = [(s, pc.parse_diff(s)[0]) for s in sections]
    marked = pc.generated_attr([f.path for _, f in parsed], root) if root else set()
    out = [preamble]
    omitted: list[dict] = []
    for section, f in parsed:
        if not pc.is_generated(f, excludes, marked, headers):
            out.append(section)
            continue
        entry = {
            "path": f.path,
            "additions": f.additions,
            "deletions": f.deletions,
            "sha256": hashlib.sha256(
                section.encode("utf-8", "surrogateescape")
            ).hexdigest(),
            "blob": head_blob(section),
        }
        omitted.append(entry)
        out.append(stub(entry))
    return "".join(out), len(parsed) - len(omitted), omitted


def write_whole(path: str, content: str) -> None:
    """Write `path` whole, private to its owner (0600 whatever the umask: a
    reviewer diff holds the reviewed code)."""
    tmp = f"{path}.tmp.{os.getpid()}"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(content)
    os.replace(tmp, path)


def _usage(msg: str) -> int:
    print(f"coreview-reviewer-diff: {msg}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None, text: str | None = None) -> int:
    """`text`, when given, stands in for stdin (co-review-snapshot.py's replay)."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", required=True, help="where to write the reviewer diff")
    ap.add_argument("--untracked", action="append", default=[], metavar="PATH")
    ap.add_argument("--config", help="a .co-review.yml whose complexity: block to read")
    ap.add_argument("--exclude", action="append", default=[], metavar="REGEX")
    ap.add_argument("--no-default-excludes", action="store_true")
    ap.add_argument(
        "--root",
        help="git checkout whose .gitattributes marks linguist-generated paths",
    )
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    _, cfg_excludes = pc.load_config(args.config) if args.config else ({}, [])
    sources = [] if args.no_default_excludes else list(pc.DEFAULT_EXCLUDES)
    sources += cfg_excludes + args.exclude
    try:
        excludes = [re.compile(s) for s in sources]
    except re.error as exc:
        return _usage(f"bad exclude regex: {exc}")

    if text is None:
        buf = getattr(sys.stdin, "buffer", None)
        text = (
            buf.read().decode("utf-8", "surrogateescape")
            if buf is not None
            else sys.stdin.read()
        )
    text += "".join(untracked_section(p) for p in args.untracked)
    if not text.strip():
        Path(args.out).unlink(missing_ok=True)
        print("coreview-reviewer-diff: no diff on stdin", file=sys.stderr)
        return NO_DIFF

    diff, kept, omitted = build(
        text, excludes, args.root, headers=not args.no_default_excludes
    )
    write_whole(args.out, diff)

    if args.json:
        print(json.dumps({"kept": kept, "omitted": omitted, "out": args.out}))
        return 0
    for e in omitted:
        print(
            f"omitted {e['path']} +{e['additions']}/-{e['deletions']} "
            f"sha256={e['sha256']} blob={e['blob']}"
        )
    print(f"REVIEWER-DIFF: kept={kept} omitted={len(omitted)} out={args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
