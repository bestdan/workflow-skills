#!/usr/bin/env python3
"""Resolve the task handler, and read the task config, the same way everywhere.

`handler` -- which handler the merged config names, and which handler files a
command reads for it. Every command that dispatches on `handler:` calls this
instead of reading the two config files and overlaying them by hand:

  python3 task-config-resolve.py handler [--verb <verb>] [--handler <h>]

stdout is `handler: <name>`, then `source: <path or "default">`, then one
`read: <absolute path>` per handler file the verb reads for that handler, in
order. No `read:` line means the verb has no handler file for that handler:
the command handles it inline, or does not support it, and says which. The
handler comes from `.task-config.local.yml`, else `.task-config.yml`, else
`repo-pr`. `--handler <h>` skips the config and maps `<h>` directly (for
`/deliver-task --handler`). Exit 0 resolved, 3 an unknown handler value (stderr
carries the message to relay), 4 a config file that could not be read.

`get` -- one key from the merged view, local winning:

  python3 task-config-resolve.py get --key archive_after
  python3 task-config-resolve.py get --key garden.importance_overlay

stdout is the value. Exit 0 set, 1 unset, 4 unreadable, 2 a malformed `--key`.
Only a top-level key or a `section.key` scalar is read (see `_task_config.py`).

`repo` -- the `<repo>` (owner/name) every gh-issue handler file passes as
`--repo`: `gh-issue.repo` from the merged view, else the current checkout's
GitHub repo from `gh repo view`. stdout is the repo, stderr names the source.
Exit 0, or 4 when the config is unreadable or `gh` cannot answer.

  python3 task-config-resolve.py repo

All three look for each config file in this checkout, then in the main checkout:
the files are usually untracked, so a linked worktree does not hold them.

`committed` -- the committed layer as of a fetched base, below.

`/deliver-task` step 1 fetches the base before the claim acquires the work
branch, and `dev_docs/tasks/.task-config.yml` can move in that fetch — so a
`gh-issue.branch_prefix` read before it and used after it makes the claim lock
`task-<n>` where the fetched config says `<prefix>task-<n>`. Two sessions then
each create a ref the other cannot see and both conclude they won (#748).

Reading the fetched base is only correct when the file is **tracked**, and on
three of the four handlers it is not: `/task-config` puts `dev_docs/tasks/` in
the repo's local exclude for every handler except `repo-pr`. That makes three
cases, not two, and collapsing any pair of them reintroduces the bug:

- **Untracked** — a fetch cannot move a file git does not track, so there is no
  staleness to chase and the working tree is the only and correct source.
- **Tracked and present in `<base>`** — only the fetched revision sees the new
  value. A re-read of the working tree returns byte-identical content, because
  a fetch updates a ref and leaves the index and working tree alone.
- **Tracked but absent from `<base>`** — the config was deleted upstream, so the
  committed layer is **empty**. Falling back to the working tree here is the
  subtle one: the old file is still checked out, so that read succeeds and hands
  back a stale `branch_prefix`, which is #748 again.

Tracked-ness is therefore decided by the index (`git ls-files`), never by
presence in `<base>` — those are different questions and only the first one
distinguishes case 1 from case 3.

This lives in a script because it kept breaking as shell in runtime markdown,
where nothing in the gate can lint it: the probe it sits beside shipped four
defects that way, and this read shipped one more. Assets here are stdlib-only,
so it prints the chosen layer verbatim and leaves reading it to the caller.

The optional `.task-config.local.yml` override is not this subcommand's
business: it is untracked by construction, so a fetch can never move it and the
caller reads it from the working tree unconditionally.

Usage:
  python3 task-config-resolve.py committed --base main
  python3 task-config-resolve.py committed --base main --root /path/to/repo

stdout is the committed layer, verbatim and possibly empty. stderr names the
source that was chosen, so a surprising resolution is diagnosable. Exit 0 on a
decision, 4 when git could not answer — never a guess.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _task_config import ConfigError, merged, read_key  # noqa: E402

CONFIG_PATH = "dev_docs/tasks/.task-config.yml"

HANDLERS = ("repo-pr", "gh-issue", "jira", "linear")
DEFAULT_HANDLER = "repo-pr"
HANDLERS_DIR = Path(__file__).resolve().parent.parent

# verb -> handler -> the handler files a command reads, in order, relative to
# commands/handlers/. A handler a verb omits has no file for it: the command
# handles it inline or reports it unsupported. scripts/test_task_config_resolve.py
# checks that every file named here exists.
VERBS = {
    "add": {
        "repo-pr": ["repo-pr.md"],
        "gh-issue": ["gh-issue.md"],
        "jira": ["jira.md"],
        "linear": ["linear-common.md", "linear-add.md"],
    },
    "archive": {
        "repo-pr": ["repo-pr-archive.md"],
        "gh-issue": ["gh-issue-archive.md"],
        "jira": ["jira-archive.md"],
        "linear": ["linear-archive.md"],
    },
    "complete": {
        "repo-pr": ["repo-pr-complete.md"],
        "gh-issue": ["gh-issue-complete.md"],
        "jira": ["jira-complete.md"],
        "linear": ["linear-complete.md"],
    },
    "execute": {
        "repo-pr": ["repo-pr-execute.md"],
        "gh-issue": ["gh-issue-claim.md"],
        "jira": ["jira-claim.md"],
        "linear": ["linear-common.md", "linear-claim.md"],
    },
    "false-closures": {"linear": ["linear-false-closures.md"]},
    "garden": {"jira": ["jira-garden.md"]},
    "list": {
        "gh-issue": ["gh-issue.md"],
        "jira": ["jira.md"],
        "linear": ["linear-common.md", "linear-list.md"],
    },
    "promote": {
        "gh-issue": ["gh-issue-promote.md"],
        "jira": ["jira-promote.md"],
        "linear": ["linear-common.md", "linear-promote.md"],
    },
    "reconcile": {
        "gh-issue": ["gh-issue-reconcile.md"],
        "linear": ["linear-reconcile.md"],
    },
    "reoptimize": {
        "gh-issue": ["gh-issue-reoptimize.md"],
        "linear": ["linear-reoptimize.md"],
    },
    "sweep-complete": {
        "jira": ["jira-sweep-complete.md"],
        "linear": ["linear-sweep-complete.md"],
    },
}


class UnknownHandler(Exception):
    """`handler:` names no handler this plugin has."""


def resolve_handler(override=None, cwd=None):
    """(handler, source) where source is a config path or "default"/"--handler".

    Raises UnknownHandler for a value outside HANDLERS and ConfigError for a
    config file that cannot be read.
    """
    if override is not None:
        value, source = override, "--handler"
    else:
        value, path = merged("handler", cwd=cwd)
        source = str(path) if path is not None else "default"
        if not value:  # unset, or an empty `handler: ""`
            value = DEFAULT_HANDLER
    if value not in HANDLERS:
        where = source if source != "default" else CONFIG_PATH
        raise UnknownHandler(
            f"Unknown task handler `{value}` in {where}. "
            f"Valid values: {', '.join(HANDLERS)}. Run /task-config to fix it."
        )
    return value, source


def handler_files(verb, handler):
    """Absolute paths of the files `verb` reads for `handler`; [] for none."""
    return [str(HANDLERS_DIR / name) for name in VERBS[verb].get(handler, [])]


def cmd_handler(args):
    try:
        handler, source = resolve_handler(args.handler, cwd=args.root)
    except UnknownHandler as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except ConfigError as exc:
        print(f"cannot read the task config: {exc}", file=sys.stderr)
        return 4
    print(f"handler: {handler}")
    print(f"source: {source}")
    if args.verb:
        for path in handler_files(args.verb, handler):
            print(f"read: {path}")
    return 0


def cmd_get(args):
    try:
        read_key("", args.key)  # validates the key's shape before any read
        value, _path = merged(args.key, cwd=args.root)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except ConfigError as exc:
        print(f"cannot read the task config: {exc}", file=sys.stderr)
        return 4
    if value is None:
        return 1
    print(value)
    return 0


def run_gh(args, root=None):
    """Run `gh` and return (returncode, stdout, stderr). The seam the tests stub."""
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, cwd=root)
    except OSError as exc:
        return 127, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def resolve_repo(cwd=None):
    """(owner/name, source): `gh-issue.repo` from the merged view, else the
    current checkout's GitHub repo. Raises ConfigError when neither answers."""
    value, path = merged("gh-issue.repo", cwd=cwd)
    if value is not None:
        return value, str(path)
    code, out, err = run_gh(
        ["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
        root=cwd,
    )
    repo = out.strip()
    if code != 0 or not repo:
        raise ConfigError(
            "gh-issue.repo is unset and gh could not name the current repo: "
            + (err.strip() or f"gh exited {code}")
        )
    return repo, "gh repo view"


def cmd_repo(args):
    try:
        repo, source = resolve_repo(cwd=args.root)
    except ConfigError as exc:
        print(f"cannot resolve the repo: {exc}", file=sys.stderr)
        return 4
    print(f"repo source: {source}", file=sys.stderr)
    print(repo)
    return 0


def run_git(args, root=None):
    """Run `git` and return (returncode, stdout, stderr). The seam the tests stub."""
    cmd = ["git"]
    if root is not None:
        cmd += ["-C", str(root)]
    proc = subprocess.run(cmd + args, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


class GitUnavailable(Exception):
    """git could not answer, so tracked-ness is unknown and must not be guessed."""


def is_tracked(path=CONFIG_PATH, root=None):
    """Whether `path` is in the index — the question `<base>` presence cannot answer.

    `git ls-files --error-unmatch` exits 0 for a tracked path and 1 for an
    untracked one. Anything else means git itself failed (not a repository, no
    git on PATH), which is not the same as "untracked" and must not be read as
    one: guessing untracked there sends a tracked config's read to the working
    tree, which is the stale-prefix case.
    """
    code, _out, err = run_git(["ls-files", "--error-unmatch", path], root=root)
    if code == 0:
        return True
    if code == 1:
        return False
    raise GitUnavailable(err.strip() or f"git ls-files exited {code}")


def committed_layer(base, path=CONFIG_PATH, root=None):
    """The committed layer's text and the source it came from.

    Returns (text, source) where source is one of `base`, `worktree`, or
    `absent`, for the caller to report. See the module docstring for why the
    three cases cannot be collapsed into two.
    """
    if not is_tracked(path, root=root):
        # Untracked: the file itself is the only source. No revision holds it.
        try:
            with open(path if root is None else f"{root}/{path}") as handle:
                return handle.read(), "worktree"
        except FileNotFoundError:
            return "", "absent"
        except OSError as exc:
            # Only a missing file is `absent`. An unreadable one, or a directory
            # in its place, is git-could-not-answer territory: reporting it as a
            # decided empty layer silently drops `branch_prefix`.
            raise GitUnavailable(str(exc)) from exc

    # `<base>` must be shown to resolve FIRST. `cat-file -e` exits 128 both for a
    # path missing from a valid revision and for a revision that does not exist,
    # so reading that one code as "deleted upstream" turns a typo'd or unfetched
    # base into an empty layer and an empty `branch_prefix` — #748, arriving
    # through the one door this module's contract says is never a guess.
    code, _out, err = run_git(
        ["rev-parse", "--verify", f"{base}^{{commit}}"], root=root
    )
    if code != 0:
        raise GitUnavailable(err.strip() or f"cannot resolve base {base}")

    code, _out, _err = run_git(["cat-file", "-e", f"{base}:{path}"], root=root)
    if code != 0:
        # Tracked here, gone in the fetched base: the committed layer is empty.
        # Reading the still-checked-out file would resurrect a stale prefix.
        return "", "absent"

    code, out, err = run_git(["show", f"{base}:{path}"], root=root)
    if code != 0:
        raise GitUnavailable(err.strip() or f"git show {base}:{path} exited {code}")
    return out, "base"


def cmd_committed(args):
    try:
        text, source = committed_layer(args.base, root=args.root)
    except GitUnavailable as exc:
        print(f"cannot resolve the committed config layer: {exc}", file=sys.stderr)
        return 4
    print(f"committed layer source: {source}", file=sys.stderr)
    sys.stdout.write(text)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    subparsers = parser.add_subparsers(dest="command", required=True)

    p = subparsers.add_parser(
        "committed",
        help="print the committed config layer from the right source (0 ok / 4 unknown)",
    )
    p.add_argument("--base", required=True, help="the fetched base ref")
    p.add_argument("--root", default=None, help="repository root (default: cwd)")
    p.set_defaults(func=cmd_committed)

    p = subparsers.add_parser(
        "handler",
        help="the resolved handler and its files (0 ok / 3 unknown handler / 4 unreadable)",
    )
    p.add_argument(
        "--verb", choices=sorted(VERBS), help="list this verb's handler files"
    )
    p.add_argument("--handler", help="map this handler directly; skip the config")
    p.add_argument("--root", default=None, help="repository root (default: cwd)")
    p.set_defaults(func=cmd_handler)

    p = subparsers.add_parser(
        "get", help="one merged-view value (0 set / 1 unset / 4 unreadable)"
    )
    p.add_argument("--key", required=True, help="`key` or `section.key`")
    p.add_argument("--root", default=None, help="repository root (default: cwd)")
    p.set_defaults(func=cmd_get)

    p = subparsers.add_parser(
        "repo", help="the gh-issue repo, owner/name (0 ok / 4 unresolved)"
    )
    p.add_argument("--root", default=None, help="repository root (default: cwd)")
    p.set_defaults(func=cmd_repo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
