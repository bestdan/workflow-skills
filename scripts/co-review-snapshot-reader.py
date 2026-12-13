#!/usr/bin/env python3
"""Confine a reviewer's file reads to one snapshot export, over MCP stdio.

The repo-access trial gives codex exactly one way to read files: this
server, rooted at an export that co-review-snapshot.py built. Its two tools,
`list_files` and `read_file`, reach ordinary files and directories beneath
that root and nothing else. The boundary is enforced here, in code, not by
the model and not by string checks on paths alone.

  serve --root <export dir> --read-log <path>
  codex-home --dest <dir> [--export <export dir> --read-log <path>]
             [--catalog <bundled catalog json>]
             [--operator-codex-home <dir>] [--python <exe>]
  sync-auth --dest <dir> --auth-digest <sha256> [--operator-codex-home <dir>]

Exit 0 ok; 1 refused or failed (message on stderr); 2 usage.

SERVE speaks JSON-RPC 2.0, one JSON message per line on stdin and stdout (the
MCP stdio transport). Only protocol messages go to stdout; diagnostics go to
stderr. A path argument is refused, as an `isError` tool result, when it is
not a string, contains NUL, is absolute, or has a `..` component; `.` and
repeated slashes are normalised away. The root is opened once at startup with
O_NOFOLLOW | O_DIRECTORY and held. Every lookup then walks one component at a
time relative to a directory fd: lstat the name first and refuse anything but
a directory (on the way) or a regular file (at the end), so a symlink, FIFO,
socket or device is refused before it is ever opened; then open it with
O_NOFOLLOW and fstat the fd to confirm it is the same inode the lstat saw.
`read_file` returns at most 1 MiB of a file as UTF-8 (invalid bytes
replaced) and says when it truncated.

Every tool call appends one JSON line to the read log, refusals included:
ts, tool, path, ok, and bytes (read_file) or reason (refused). The log is
opened once at startup and must lie outside the export. It is the trial's
record of what the child read; the launcher keeps it away from graders.

CODEX-HOME builds the trial-owned CODEX_HOME: a 0700 directory holding a
config.toml that turns codex's shell, hooks, plugins, memories, web search
and other file routes off, plus a 0600 copy of the operator's auth.json when
one exists. With --export (and --read-log) it registers this server as the
only MCP server: the repo-access trial's treatment home. Without, the home
has no MCP server at all: the control home, identical otherwise, so both of a
pair's codex arms share one launch configuration. It prints a JSON receipt:
codex_home, config, mcp_server (null without --export), auth_copied,
auth_digest, model_catalog (null without --catalog). `auth_copied: false`
means the operator had no auth.json: the home has none either, auth_digest is
null, and codex launched in it is unauthenticated.

`apply_patch` is removed through the model catalog. codex-cli 0.174.0 adds
that tool whenever the model's catalog entry names an apply_patch tool type
(codex-rs/core/src/tools/spec_plan.rs), and no feature or tools key removes
it (`include_apply_patch_tool` and `tools.apply_patch` are rejected as
unknown fields). Its verification step reads the target file to find the
patch's context lines, outside the export too, which makes it an existence
check on guessed lines. --catalog takes codex's own bundled catalog
(`codex debug models --bundled`, which bundled_catalog() runs) and the home
gets `model_catalog.json`, that catalog with `apply_patch_tool_type` removed
from every model, and `model_catalog_json` pointing at it. Verified on
0.174.0 under --strict-config on 2026-12-07: the pinned gpt-5.6-terra, asked
to list its tools, named `tools.apply_patch` without the override and did
not name it with the override (the model's own report; the co-review trial's
verification harness, #1767, checks it on every pinned CLI).

Why a copy of auth.json rather than a link: codex-cli 0.174.0 saves auth.json
by writing a temp file and renaming it over $CODEX_HOME/auth.json
(openai/codex codex-rs/login/src/auth/storage.rs at rust-v0.174.0,
FileAuthStorage::save), and ChatGPT refresh tokens rotate. A symlink would be
replaced by a file, and the operator's copy would keep a dead refresh token.

SYNC-AUTH writes a refreshed auth.json back. When the trial copy's digest no
longer matches the one copied, it replaces the operator's auth.json
atomically, but only while the operator's file still has the original digest,
checked and replaced under the operator's auth.lock (codex locks that file the
same way). It prints {"verdict": unchanged | synced | operator-changed |
missing}. It never prints token contents.
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import PurePosixPath
from typing import Any, BinaryIO

SERVER_NAME = "co-review-snapshot-reader"
SERVER_VERSION = "1"
DEFAULT_PROTOCOL = "2025-06-18"
MAX_READ = 1 << 20  # 1 MiB
MCP_SERVER_KEY = "snapshot"
TOOL_NAMES = ("list_files", "read_file")
AUTH_FILE = "auth.json"
AUTH_LOCK = "auth.lock"
LOCK_WAIT_SECONDS = 10.0

# Every name below appears in `codex features list` on codex-cli 0.174.0 and
# in the config reference, https://learn.chatgpt.com/docs/config-file/config-reference
# Each is set to false. Add a name only after seeing it in that list.
# multi_agent is left out on purpose: 0.174.0 reports it deprecated on every
# run, and `[agents] enabled = false` below turns subagent tools off.
CODEX_DISABLED_FEATURES = (
    "shell_tool",  # "Enable command execution tools": the shell-off setting
    "unified_exec",  # docs say a user opt-out is ignored; set anyway
    "hooks",
    "apps",
    "plugins",
    "remote_plugin",
    "view_image",  # reads local image files: a second file-read route
    "image_generation",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "in_app_browser",
    "memories",
    "goals",
    "tool_suggest",
    "skill_mcp_dependency_install",
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_files",
        "description": (
            "List the regular files and directories directly inside one "
            "directory of the review snapshot. Paths are relative to the "
            "snapshot root."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dir": {
                    "type": "string",
                    "description": "Directory relative to the snapshot root.",
                    "default": ".",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": (
            "Read one regular file of the review snapshot as UTF-8 text "
            "(at most 1 MiB; longer files are truncated and say so)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path relative to the snapshot root.",
                }
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
]
TOOL_ARGS = {t["name"]: set(t["inputSchema"]["properties"]) for t in TOOLS}


class ReaderError(Exception):
    """A refusal or failure of a subcommand: exit 1."""


class Refused(Exception):
    """A tool call refused; becomes an isError tool result."""


# ---------------------------------------------------------------------------
# Confined traversal


def split_rel(path: Any, allow_root: bool) -> list[str]:
    if not isinstance(path, str):
        raise Refused("path must be a string")
    if "\0" in path:
        raise Refused("path contains NUL")
    if path.startswith("/"):
        raise Refused("absolute paths are refused")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise Refused("paths with a '..' component are refused")
    if not parts and not allow_root:
        raise Refused("path names no file")
    return parts


def kind_of(mode: int) -> str:
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISFIFO(mode):
        return "fifo"
    if stat.S_ISSOCK(mode):
        return "socket"
    if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        return "device"
    return "special file"


def open_child(parent_fd: int, name: str, want_dir: bool) -> int:
    """Open `name` inside `parent_fd` only if it is a directory (`want_dir`)
    or a regular file, judged by lstat before the open and fstat after."""
    try:
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        raise Refused(f"{name!r}: no such file or directory") from None
    except OSError as e:
        raise Refused(f"{name!r}: {e.strerror}") from None
    want = stat.S_ISDIR if want_dir else stat.S_ISREG
    if not want(before.st_mode):
        raise Refused(
            f"{name!r} is a {kind_of(before.st_mode)}, not a "
            f"{'directory' if want_dir else 'regular file'}"
        )
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    flags |= os.O_DIRECTORY if want_dir else os.O_NONBLOCK
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as e:
        raise Refused(f"{name!r}: {e.strerror}") from None
    try:
        after = os.fstat(fd)
        if not want(after.st_mode) or (after.st_dev, after.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise Refused(f"{name!r} changed while it was being opened")
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_dir(root_fd: int, parts: list[str]) -> int:
    """A new fd for the directory `parts` below root_fd (a dup for the root)."""
    fd = os.dup(root_fd)
    for name in parts:
        try:
            child = open_child(fd, name, want_dir=True)
        finally:
            os.close(fd)
        fd = child
    return fd


def list_files(root_fd: int, rel: Any) -> tuple[str, int]:
    parts = split_rel(rel, allow_root=True)
    fd = open_dir(root_fd, parts)
    try:
        entries = []
        for name in sorted(os.listdir(fd)):
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                entries.append({"name": name, "type": "file", "size": st.st_size})
            elif stat.S_ISDIR(st.st_mode):
                entries.append({"name": name, "type": "directory"})
    finally:
        os.close(fd)
    text = json.dumps({"dir": "/".join(parts) or ".", "entries": entries}, indent=1)
    return text, 0


def read_file(root_fd: int, rel: Any) -> tuple[list[str], int]:
    parts = split_rel(rel, allow_root=False)
    dfd = open_dir(root_fd, parts[:-1])
    try:
        fd = open_child(dfd, parts[-1], want_dir=False)
    finally:
        os.close(dfd)
    try:
        size = os.fstat(fd).st_size
        chunks = []
        got = 0
        while got <= MAX_READ:
            chunk = os.read(fd, MAX_READ + 1 - got)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    texts = []
    if len(data) > MAX_READ:
        data = data[:MAX_READ]
        texts.append(data.decode("utf-8", errors="replace"))
        whole = f"{size} bytes" if size > MAX_READ else f"more than {MAX_READ} bytes"
        texts.append(
            f"[truncated: returned the first {MAX_READ} bytes; the file is {whole}]"
        )
    else:
        texts.append(data.decode("utf-8", errors="replace"))
    return texts, len(data)


# ---------------------------------------------------------------------------
# MCP stdio server


def utc_now() -> str:
    now = dt.datetime.now(dt.timezone.utc)
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def inside(child: str, parent: str) -> bool:
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return os.path.commonpath([child, parent]) == parent


def open_root(root: str) -> int:
    if not root:
        raise ReaderError("export root is empty")
    # O_NOFOLLOW covers only the last component, so `link/` or `link/.` would
    # open a symlink's target. PurePosixPath drops those trailing parts without
    # folding `..` lexically, as os.path.abspath would.
    root = str(PurePosixPath(root))
    try:
        return os.open(
            root,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        )
    except OSError as e:
        if os.path.islink(root):
            raise ReaderError(f"export root {root} is a symlink") from None
        raise ReaderError(f"cannot open export root {root}: {e.strerror}") from None


def open_read_log(path: str, root: str) -> int:
    if inside(path, root):
        raise ReaderError(f"read log {path} is inside the export {root}")
    try:
        return os.open(
            path,
            os.O_WRONLY
            | os.O_APPEND
            | os.O_CREAT
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
    except OSError as e:
        raise ReaderError(f"cannot open read log {path}: {e.strerror}") from None


class Server:
    def __init__(self, root_fd: int, log_fd: int, out: BinaryIO) -> None:
        self.root_fd = root_fd
        self.log_fd = log_fd
        self.out = out

    def send(self, msg: dict) -> None:
        self.out.write(json.dumps(msg).encode() + b"\n")
        self.out.flush()

    def log(self, entry: dict) -> None:
        # Write errors propagate and end the server: an unlogged read is
        # worse than a dead server.
        data = json.dumps(entry).encode() + b"\n"
        while data:
            n = os.write(self.log_fd, data)
            if n <= 0:
                raise OSError(errno.EIO, "read log write made no progress")
            data = data[n:]

    def error(self, mid: Any, code: int, message: str) -> None:
        self.send(
            {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
        )

    def handle_line(self, line: bytes) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            self.error(None, -32700, "parse error")
            return
        if not isinstance(msg, dict):
            self.error(None, -32600, "invalid request: expected one JSON object")
            return
        has_id = "id" in msg
        mid = msg.get("id")
        if has_id and (
            isinstance(mid, bool) or not isinstance(mid, (str, int, float, type(None)))
        ):
            self.error(None, -32600, "invalid request: bad id")
            return
        method = msg.get("method")
        if method is None and ("result" in msg or "error" in msg):
            return  # a response from the client; this server sends no requests
        if msg.get("jsonrpc") != "2.0" or not isinstance(method, str):
            if has_id:
                self.error(mid, -32600, "invalid request")
            return
        if not has_id:
            return  # notifications, notifications/initialized included
        params = msg.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            self.error(mid, -32602, "invalid params: expected an object")
            return
        if method == "initialize":
            # Always 2025-06-18, whatever the client asks for: it is the only
            # revision whose rules this server follows (2025-03-26 requires
            # accepting JSON-RPC batches, which it rejects), and codex sends it.
            result: dict = {
                "protocolVersion": DEFAULT_PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments", {})
            if args is None:
                args = {}
            if not isinstance(name, str) or not isinstance(args, dict):
                self.error(mid, -32602, "invalid params: name and arguments")
                return
            result = self.call_tool(name, args)
        else:
            self.error(mid, -32601, f"method not found: {method}")
            return
        self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    def call_tool(self, name: str, args: dict) -> dict:
        entry: dict = {"ts": utc_now(), "tool": name, "path": None}
        try:
            if name not in TOOL_ARGS:
                raise Refused(f"unknown tool {name!r}")
            undeclared = sorted(set(args) - TOOL_ARGS[name])
            if undeclared:
                names = ", ".join(repr(k) for k in undeclared)
                raise Refused(f"{name} does not take {names}")
            if name == "list_files":
                entry["path"] = args.get("dir", ".")
                text, _ = list_files(self.root_fd, entry["path"])
                texts = [text]
            elif name == "read_file":
                entry["path"] = args.get("path")
                texts, n = read_file(self.root_fd, entry["path"])
                entry["bytes"] = n
            else:
                raise Refused(f"unknown tool {name!r}")
        # The log write stays outside the try: its failure must end the server.
        # UnicodeEncodeError (a lone surrogate in a path) is a ValueError.
        except (Refused, OSError, ValueError) as e:
            entry.update(ok=False, reason=str(e))
            self.log(entry)
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        entry["ok"] = True
        self.log(entry)
        return {
            "content": [{"type": "text", "text": t} for t in texts],
            "isError": False,
        }

    def serve(self, inp: BinaryIO) -> None:
        for line in inp:
            if line.strip():
                self.handle_line(line)


def cmd_serve(args: argparse.Namespace) -> int:
    root_fd = open_root(args.root)
    try:
        log_fd = open_read_log(args.read_log, args.root)
    except BaseException:
        os.close(root_fd)
        raise
    try:
        Server(root_fd, log_fd, sys.stdout.buffer).serve(sys.stdin.buffer)
    finally:
        os.close(log_fd)
        os.close(root_fd)
    return 0


# ---------------------------------------------------------------------------
# CODEX_HOME


def toml_str(value: str) -> str:
    """A TOML basic string for `value`."""
    out = ['"']
    for ch in value:
        o = ord(ch)
        if 0xD800 <= o <= 0xDFFF:
            raise ReaderError(f"{value!r} is not valid UTF-8; cannot write it as TOML")
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20 or o == 0x7F:
            out.append(f"\\u{o:04X}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def toml_list(values: list[str]) -> str:
    return "[" + ", ".join(toml_str(v) for v in values) + "]"


def config_toml(
    command: str | None, args: list[str] | None, catalog_path: str | None = None
) -> str:
    """The trial config.toml. `command`/`args` None leaves the MCP server
    out (the control home); `catalog_path` sets model_catalog_json."""
    lines = [
        "# Written by co-review-snapshot-reader.py codex-home. Keys verified",
        "# against codex-cli 0.174.0:",
        "# https://learn.chatgpt.com/docs/config-file/config-reference",
        'approval_policy = "never"',
        'sandbox_mode = "read-only"',
        'web_search = "disabled"',
        "project_doc_max_bytes = 0",
        'cli_auth_credentials_store = "file"',
    ]
    if catalog_path is not None:
        # A top-level key, so it must come before the first table.
        lines.append(f"model_catalog_json = {toml_str(catalog_path)}")
    lines += [
        "",
        "[history]",
        'persistence = "none"',
        "",
        "[features]",
        *(f"{name} = false" for name in CODEX_DISABLED_FEATURES),
        "",
        "[memories]",
        "use_memories = false",
        "generate_memories = false",
        "",
        "[skills]",
        "include_instructions = false",
        "",
        "[skills.bundled]",
        "enabled = false",
        "",
        "[agents]",
        "enabled = false",
    ]
    if command is not None and args is not None:
        lines += [
            "",
            f"[mcp_servers.{MCP_SERVER_KEY}]",
            f"command = {toml_str(command)}",
            f"args = {toml_list(args)}",
            f"enabled_tools = {toml_list(list(TOOL_NAMES))}",
            # With approval_policy "never", codex 0.174.0 rejects every MCP
            # call that is not pre-approved ("MCP tool call requires approval,
            # but approval policy is never"), so the reader is approved here.
            'default_tools_approval_mode = "approve"',
            "required = true",
        ]
    return "\n".join(lines) + "\n"


CATALOG_FILE = "model_catalog.json"
APPLY_PATCH_KEY = "apply_patch_tool_type"
CATALOG_TIMEOUT_SECONDS = 30


def strip_apply_patch(catalog: Any) -> dict:
    """`catalog` (codex's `{"models": [...]}`) with apply_patch_tool_type
    removed from every model entry. ReaderError when it is not a catalog."""
    models = catalog.get("models") if isinstance(catalog, dict) else None
    if not isinstance(models, list) or not models:
        raise ReaderError("the model catalog has no models list")
    out = []
    for entry in models:
        if not isinstance(entry, dict) or not isinstance(entry.get("slug"), str):
            raise ReaderError("a model catalog entry has no slug")
        out.append({k: v for k, v in entry.items() if k != APPLY_PATCH_KEY})
    return dict(catalog, models=out)


def bundled_catalog(codex_home: str, codex: str = "codex") -> dict:
    """codex's bundled model catalog, from `codex debug models --bundled`
    run with CODEX_HOME=`codex_home` so no operator config is read."""
    env = dict(os.environ, CODEX_HOME=codex_home)
    try:
        p = subprocess.run(
            [codex, "debug", "models", "--bundled"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env,
            cwd=codex_home,
            timeout=CATALOG_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise ReaderError(f"codex debug models: {e}") from None
    if p.returncode != 0:
        raise ReaderError(f"codex debug models exited {p.returncode}")
    try:
        return json.loads(p.stdout.decode("utf-8"))
    except ValueError as e:
        raise ReaderError(f"codex debug models: unreadable catalog: {e}") from None


def operator_codex_home(arg: str | None) -> str:
    if arg:
        return arg
    env = os.environ.get("CODEX_HOME")
    return env if env else os.path.join(os.path.expanduser("~"), ".codex")


def write_new_private(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        os.fchmod(fd, 0o600)
        fh.write(data)


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_if_file(path: str) -> bytes | None:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def resolve_python(python: str | None) -> str:
    """Return an absolute interpreter path for the MCP server's `command`.

    Codex launches the server from its own cwd, so a bare name such as
    `python3` is looked up on PATH here rather than joined to this process's
    cwd.
    """
    name = python or sys.executable
    if not name:
        raise ReaderError("no Python interpreter to name in the MCP config")
    if os.sep in name:
        return os.path.abspath(name)
    found = shutil.which(name)
    if found is None:
        raise ReaderError(f"Python interpreter {name!r} not found on PATH")
    return os.path.abspath(found)


def build_codex_home(
    dest: str,
    export_root: str | None,
    read_log: str | None,
    operator_home: str | None = None,
    python: str | None = None,
    catalog: dict | None = None,
) -> dict:
    """Build the trial-owned CODEX_HOME at `dest`; return the receipt.
    `export_root` None builds the control home, with no MCP server; then
    `read_log` must be None too. `catalog` is codex's bundled catalog
    (bundled_catalog()); the home gets it without apply_patch."""
    dest = os.path.abspath(dest)
    if (export_root is None) != (read_log is None):
        raise ReaderError("--export and --read-log go together")
    exe: str | None = None
    if export_root is not None and read_log is not None:
        export_root = os.path.abspath(export_root)
        read_log = os.path.abspath(read_log)
        if os.path.islink(export_root) or not os.path.isdir(export_root):
            raise ReaderError(f"export {export_root} is not a directory")
        if inside(dest, export_root) or inside(export_root, dest):
            raise ReaderError(f"{dest} and the export {export_root} overlap")
        if inside(read_log, export_root):
            raise ReaderError(f"read log {read_log} is inside the export")
        exe = resolve_python(python)
    stripped = strip_apply_patch(catalog) if catalog is not None else None
    if os.path.islink(dest):
        raise ReaderError(f"{dest} is a symlink")
    if os.path.exists(dest):
        if not os.path.isdir(dest) or os.listdir(dest):
            raise ReaderError(f"{dest} exists and is not an empty directory")
    else:
        parent = os.path.dirname(dest)
        os.makedirs(parent, exist_ok=True)
        os.mkdir(dest, 0o700)
    os.chmod(dest, 0o700)
    args: list[str] | None = None
    if exe is not None and export_root is not None and read_log is not None:
        args = [
            "-I",
            os.path.abspath(__file__),
            "serve",
            "--root",
            export_root,
            "--read-log",
            read_log,
        ]
    catalog_path: str | None = None
    if stripped is not None:
        catalog_path = os.path.join(dest, CATALOG_FILE)
        write_new_private(catalog_path, json.dumps(stripped).encode("utf-8"))
    config = os.path.join(dest, "config.toml")
    write_new_private(config, config_toml(exe, args, catalog_path).encode("utf-8"))
    auth = read_if_file(os.path.join(operator_codex_home(operator_home), AUTH_FILE))
    if auth is not None:
        write_new_private(os.path.join(dest, AUTH_FILE), auth)
    return {
        "codex_home": dest,
        "config": config,
        "mcp_server": (
            {"name": MCP_SERVER_KEY, "command": exe, "args": args}
            if args is not None
            else None
        ),
        "model_catalog": catalog_path,
        "auth_copied": auth is not None,
        "auth_digest": sha256_of(auth) if auth is not None else None,
    }


def lock_exclusive(fd: int, wait: float) -> None:
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as e:
            if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise
            if time.monotonic() >= deadline:
                raise ReaderError(
                    f"auth.lock still held after {wait:.0f}s; not syncing"
                ) from None
            time.sleep(0.1)


def sync_auth_back(
    dest: str, auth_digest: str, operator_home: str | None = None
) -> dict:
    """Write a refreshed trial auth.json back to the operator's CODEX_HOME,
    compare-and-swap on the digest that was copied. Returns the verdict."""
    if len(auth_digest) != 64 or any(c not in "0123456789abcdef" for c in auth_digest):
        raise ReaderError("--auth-digest must be a lowercase sha256 hex digest")
    new = read_if_file(os.path.join(dest, AUTH_FILE))
    if new is None:
        return {"verdict": "missing", "reason": "the trial CODEX_HOME has no auth.json"}
    if sha256_of(new) == auth_digest:
        return {"verdict": "unchanged", "reason": "codex did not rewrite auth.json"}
    home = operator_codex_home(operator_home)
    target = os.path.join(home, AUTH_FILE)
    lock_fd = os.open(
        os.path.join(home, AUTH_LOCK),
        os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0),
        0o600,
    )
    try:
        lock_exclusive(lock_fd, LOCK_WAIT_SECONDS)
        current = read_if_file(target)
        if current is None or sha256_of(current) != auth_digest:
            return {
                "verdict": "operator-changed",
                "reason": "the operator's auth.json changed since it was copied",
            }
        fd, tmp = tempfile.mkstemp(prefix=".auth.json.", dir=home)
        try:
            with os.fdopen(fd, "wb") as fh:
                os.fchmod(fd, 0o600)
                fh.write(new)
                fh.flush()
                os.fsync(fd)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise
    finally:
        os.close(lock_fd)  # releases the flock
    return {
        "verdict": "synced",
        "reason": "codex refreshed auth.json; the operator's copy was replaced",
        "auth_digest": sha256_of(new),
    }


def cmd_codex_home(args: argparse.Namespace) -> int:
    catalog = None
    if args.catalog is not None:
        try:
            with open(args.catalog, "rb") as fh:
                catalog = json.loads(fh.read().decode("utf-8"))
        except ValueError as e:
            raise ReaderError(f"{args.catalog}: unreadable catalog: {e}") from None
    receipt = build_codex_home(
        args.dest,
        args.export,
        args.read_log,
        args.operator_codex_home,
        args.python,
        catalog,
    )
    print(json.dumps(receipt))
    return 0


def cmd_sync_auth(args: argparse.Namespace) -> int:
    print(
        json.dumps(
            sync_auth_back(args.dest, args.auth_digest, args.operator_codex_home)
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--root", required=True)
    s.add_argument("--read-log", required=True)
    c = sub.add_parser("codex-home")
    c.add_argument("--dest", required=True)
    c.add_argument("--export")
    c.add_argument("--read-log")
    c.add_argument("--catalog")
    c.add_argument("--operator-codex-home")
    c.add_argument("--python")
    a = sub.add_parser("sync-auth")
    a.add_argument("--dest", required=True)
    a.add_argument("--auth-digest", required=True)
    a.add_argument("--operator-codex-home")
    args = ap.parse_args(argv)
    handler = {
        "serve": cmd_serve,
        "codex-home": cmd_codex_home,
        "sync-auth": cmd_sync_auth,
    }[args.cmd]
    try:
        return handler(args)
    except ReaderError as e:
        print(f"co-review-snapshot-reader: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"co-review-snapshot-reader: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
