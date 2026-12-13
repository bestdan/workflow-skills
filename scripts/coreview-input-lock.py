#!/usr/bin/env python3
"""coreview-input-lock.py — hold one co-review reviewer's fixed <INPUT> for a dispatch.

`agy` and `grok` read their assembled review input from a FIXED path,
because that path is part of the exact-match allow-rule that approves their
command (skills/co-review/references/permissions.md). A fixed path is shared by
every co-review run on the machine, so two runs dispatching the same reviewer at
once truncate and append to one file, and a reviewer can review the other run's
diff, or a mix of both (#1071). This script serializes those dispatches, one
reviewer at a time, without changing the reviewer's command string.

It goes ahead of the input assembly in the reviewer's `&&` chain, in the same
shell call:

  python3 ".../coreview-input-lock.py" agy && cat ... > "<INPUT>" && ... && agy ...

and returns as soon as it holds the lock. The lock is held by a forked child
that watches the shell running that line (this script's parent) and exits when
the shell does, so the lock is released when the dispatch line ends, including
when the session dies part way through. There is no release call to forget.

WHY flock AND A WATCHER RATHER THAN A LOCK DIRECTORY: a `mkdir` lock outlives a
killed session and then blocks the reviewer on every later run, and breaking a
stale one safely needs a compare-and-swap the filesystem does not have. An
flock is released by the kernel when its last holder exits, so the only thing
to get right is which process holds it.

--input names that fixed <INPUT>. Once the lock is held, and so after anything
that could have changed the path since the command was rendered, the script
makes sure the line's `cat ... > "<INPUT>"` writes a plain file where it
says. Missing directories above it are created private (0700). A symlink at
the input, dangling or not, is removed: the shell's `>` follows one, so a
link would send the review input, the reviewed diff included, to wherever it
points. The link is removed and never followed. Anything else that is not a
regular file, a file with more than one hard link (a write through it lands
in another name too), or a directory above it inside a git checkout once
symlinks are resolved, is refused (exit 2), which skips the reviewer. A
regular file of the caller's left by an earlier run stays, is made 0600
through the checked descriptor, and is truncated by the `>`. The
path is opened without following links, created private if it is missing,
and checked by its descriptor.

TRUSTED DIRECTORY. The check holds only until this script exits: the
shell's `>` reopens the path by name afterwards. Between the two, nothing
but the operator writes the input's directory, which is why it must be a
dedicated directory of the operator's own (reviewers/agy.md, grok.md). The
flock serializes co-review runs only; it does not stop another writer.

--max-hold bounds the hold in case the parent is not the dispatch line's shell
(a shell can exec its final command, which makes the parent something
long-lived). The default is the --non-interactive reviewer bound plus margin.

Usage:
  scripts/coreview-input-lock.py <agent> [--input PATH] [--wait S] [--max-hold S] [--dir DIR]

  <agent>      reviewer name: lowercase letters, digits and '-'
  --input      the reviewer's fixed <INPUT>, made safe to write once the lock
               is held (above)
  --wait       seconds to wait for another run to finish (default 600, under
               co-review's 15-minute reviewer bound so a busy lock is reported
               as a skip rather than a timeout)
  --max-hold   seconds after which the lock is released regardless (default 1200)
  --dir        lock directory (default $HOME/.claude/co-review-input)

Exit status:
  0  lock held until this script's parent shell exits
  2  usage error, the lock file could not be opened, or --input is not safe
     to write (not a regular file, or inside a git checkout)
  3  another co-review run held the lock for the whole --wait; skip the reviewer
"""

import argparse
import fcntl
import os
import re
import stat
import sys
import time

POLL_S = 0.2


def parent_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def hold(fd: int, shell_pid: int, max_hold: float) -> None:
    """In the forked child: keep fd (and so the flock) until the shell exits."""
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    for stream in (0, 1, 2):
        os.dup2(devnull, stream)
    deadline = time.monotonic() + max_hold
    while parent_alive(shell_pid) and time.monotonic() < deadline:
        time.sleep(POLL_S)
    os.close(fd)
    os._exit(0)


def is_checkout(d: str) -> bool:
    """Git's own test: a .git directory with HEAD, or a gitdir: file."""
    dot = os.path.join(d, ".git")
    try:
        if os.path.isdir(dot):
            return os.path.exists(os.path.join(dot, "HEAD"))
        if os.path.isfile(dot):
            with open(dot, "rb") as fh:
                return fh.read(8) == b"gitdir: "
    except OSError:
        return True
    return False


def prepare_input(path: str) -> str:
    """Make `path` a regular file the dispatch line's `>` can write. Returns
    an error message, or "" when it is ready."""
    want = os.path.dirname(os.path.abspath(path))
    # Judge the deepest existing directory before creating anything below it.
    existing = want
    while not os.path.isdir(existing):
        existing = os.path.dirname(existing)
    d = os.path.realpath(existing)
    while True:
        if is_checkout(d):
            return f"{path} is inside a git checkout ({d})"
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    missing = []
    p = want
    while p != existing:
        missing.append(p)
        p = os.path.dirname(p)
    try:
        for m in reversed(missing):  # each new directory 0700, not just the last
            try:
                os.mkdir(m, 0o700)
            except FileExistsError:
                pass
    except OSError as err:
        return f"cannot create {want}: {err}"
    parent = os.path.realpath(want)
    if os.path.commonpath([parent, os.path.realpath(existing)]) != os.path.realpath(
        existing
    ):
        return f"{want} moved outside {existing} while it was created"
    leaf = os.path.join(parent, os.path.basename(path))
    try:
        st = os.lstat(leaf)
    except FileNotFoundError:
        st = None
    except OSError as err:
        return f"cannot inspect {path}: {err}"
    if st is not None and stat.S_ISLNK(st.st_mode):
        try:
            os.unlink(leaf)
        except OSError as err:
            return f"cannot remove the symlink at {path}: {err}"
        st = None
    if st is not None and not stat.S_ISREG(st.st_mode):
        return f"{path} is not a regular file"
    try:
        fd = os.open(
            leaf, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
        )
    except OSError as err:
        return f"cannot open {path}: {err}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return f"{path} is not a regular file"
        if st.st_nlink > 1:
            return f"{path} has {st.st_nlink} hard links; remove the others"
        if st.st_uid != os.geteuid():
            return f"{path} is not yours; remove it"
        # An input left by an earlier run keeps its old mode through the
        # `>`, so it is made private here, through the checked descriptor.
        if stat.S_IMODE(st.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
    except OSError as err:
        return f"cannot make {path} private: {err}"
    finally:
        os.close(fd)
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("agent")
    parser.add_argument("--input")
    parser.add_argument("--wait", type=float, default=600.0)
    parser.add_argument("--max-hold", type=float, default=1200.0)
    parser.add_argument(
        "--dir",
        default=os.path.join(os.path.expanduser("~"), ".claude", "co-review-input"),
    )
    args = parser.parse_args()

    if not re.fullmatch(r"[a-z0-9-]+", args.agent):
        print(
            f"coreview-input-lock: invalid agent name {args.agent!r}", file=sys.stderr
        )
        return 2

    path = os.path.join(args.dir, f"co-review-input.{args.agent}.lock")
    try:
        os.makedirs(args.dir, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as err:
        print(f"coreview-input-lock: cannot open {path}: {err}", file=sys.stderr)
        return 2

    shell_pid = os.getppid()
    deadline = time.monotonic() + args.wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                print(
                    f"coreview-input-lock: {args.agent}'s input is in use by another "
                    f"co-review run (waited {args.wait:.0f}s); skip this reviewer",
                    file=sys.stderr,
                )
                return 3
            time.sleep(POLL_S)

    if args.input:
        problem = prepare_input(args.input)
        if problem:
            print(
                f"coreview-input-lock: refusing {args.agent}'s input: {problem}",
                file=sys.stderr,
            )
            os.close(fd)
            return 2

    # Who holds it, for a person inspecting the file. Nothing reads it back.
    os.ftruncate(fd, 0)
    os.write(fd, f"shell_pid={shell_pid} since={int(time.time())}\n".encode())

    if os.fork() == 0:
        hold(fd, shell_pid, args.max_hold)
    os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
