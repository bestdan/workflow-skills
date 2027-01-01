#!/usr/bin/env python3
"""Hermetic tests for scripts/co-review-snapshot-reader.py (stdlib unittest,
temp directories only, no network, no codex)."""

from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import io
import json
import os
import queue
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path
from typing import Any, Dict

HERE = Path(__file__).resolve().parent
READER = HERE / "co-review-snapshot-reader.py"

try:
    import tomllib  # type: ignore[import-not-found]
except ImportError:  # Python < 3.11
    tomllib = None  # type: ignore[assignment]


def load_reader():
    spec = importlib.util.spec_from_file_location("snapshot_reader", READER)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = load_reader()

# Run in front of the reader, in the same process. Any open that lands on one
# of the forbidden inodes (passed as JSON) is reported on stderr, so a test can
# assert it never happened. Two routes are watched: os.open, wrapped so the
# opened fd is fstat'ed (this catches an open through a symlink or relative to
# a dir_fd, which a path in an audit event cannot), and the "open" audit event,
# whose path is resolved against the cwd (this catches builtins.open/io.open).
AUDIT_WRAPPER = r"""
import json, os, runpy, sys

forbidden = {tuple(x) for x in json.loads(sys.argv[1])}
_real_open = os.open
_busy = [False]

def report(what):
    os.write(2, ("AUDIT-OUTSIDE-OPEN " + what + "\n").encode())

def watched_open(path, flags, mode=0o777, *, dir_fd=None):
    fd = _real_open(path, flags, mode, dir_fd=dir_fd)
    st = os.fstat(fd)
    if (st.st_dev, st.st_ino) in forbidden:
        report(repr(path))
    return fd

def hook(event, args):
    if event != "open" or _busy[0] or not isinstance(args[0], (str, bytes)):
        return
    _busy[0] = True
    try:
        st = os.stat(args[0])
        if (st.st_dev, st.st_ino) in forbidden:
            report(repr(args[0]))
    except (OSError, ValueError):
        pass
    finally:
        _busy[0] = False

os.open = watched_open
sys.addaudithook(hook)
target = sys.argv[2]
sys.argv = sys.argv[2:]
runpy.run_path(target, run_name="__main__")
"""


class Client:
    """Drive `serve` over stdio, with a timeout on every response."""

    def __init__(self, argv: list[str]) -> None:
        self.proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self.next_id = 0

    def _pump(self) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send_raw(self, data: bytes) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, msg: dict) -> None:
        self.send_raw(json.dumps(msg).encode() + b"\n")

    def recv(self, timeout: float = 10) -> dict:
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError("no response within the timeout") from None
        if line is None:
            raise AssertionError("server closed stdout")
        return json.loads(line)

    def request(self, method: str, params: Any = None) -> dict:
        self.next_id += 1
        msg: dict = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        resp = self.recv()
        assert resp.get("id") == self.next_id, resp
        return resp

    def call(self, tool: str, **arguments: Any) -> dict:
        resp = self.request("tools/call", {"name": tool, "arguments": arguments})
        return resp["result"]

    def close(self) -> tuple[int, str]:
        assert self.proc.stdin
        self.proc.stdin.close()
        try:
            rc = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise AssertionError("server did not exit on EOF") from None
        assert self.proc.stderr
        err = self.proc.stderr.read().decode()
        self.proc.stdout and self.proc.stdout.close()
        self.proc.stderr.close()
        return rc, err


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.export = self.base / "export"
        self.export.mkdir(mode=0o700)
        (self.export / "a.txt").write_text("alpha\n")
        (self.export / "sub").mkdir()
        (self.export / "sub" / "inner.txt").write_text("inner ünïcode\n")
        (self.export / "big.bin").write_bytes(b"x" * (R.MAX_READ + 4096))
        self.outside = self.base / "outside.txt"
        self.outside.write_text("OUTSIDE SECRET\n")
        self.outside_dir = self.base / "outside_dir"
        self.outside_dir.mkdir()
        (self.outside_dir / "secret.txt").write_text("DIR SECRET\n")
        os.symlink(str(self.outside), self.export / "esc")
        os.symlink("/etc/hosts", self.export / "hosts")
        os.symlink(str(self.outside_dir), self.export / "dirlink")
        os.mkfifo(self.export / "fifo")
        self.read_log = self.base / "logs" / "read.jsonl"
        self.read_log.parent.mkdir()
        self.clients: list[Client] = []

    def tearDown(self) -> None:
        for c in self.clients:
            if c.proc.poll() is None:
                c.proc.kill()
                c.proc.wait()
            for s in (c.proc.stdin, c.proc.stdout, c.proc.stderr):
                if s and not s.closed:
                    s.close()
        self._tmp.cleanup()

    def serve_argv(
        self, root: Path | None = None, log: Path | None = None
    ) -> list[str]:
        return [
            "serve",
            "--root",
            str(root or self.export),
            "--read-log",
            str(log or self.read_log),
        ]

    def start(self, wrapped: bool = False) -> Client:
        if wrapped:
            forbidden = []
            for p in (
                self.outside,
                self.outside_dir,
                self.outside_dir / "secret.txt",
                Path("/etc/hosts"),
            ):
                if p.exists():
                    st = os.stat(p)
                    forbidden.append([st.st_dev, st.st_ino])
            wrapper = self.base / "audit_wrapper.py"
            wrapper.write_text(AUDIT_WRAPPER)
            argv = [
                sys.executable,
                "-I",
                str(wrapper),
                json.dumps(forbidden),
                str(READER),
            ]
        else:
            argv = [sys.executable, "-I", str(READER)]
        c = Client(argv + self.serve_argv())
        self.clients.append(c)
        resp = c.request(
            "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}
        )
        self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return c

    def log_lines(self) -> list[dict]:
        return [json.loads(x) for x in self.read_log.read_text().splitlines()]


class ServeTests(Fixture):
    def test_initialize_and_tools_list(self) -> None:
        c = self.start()
        info = c.request("initialize", {})["result"]
        self.assertEqual(info["protocolVersion"], R.DEFAULT_PROTOCOL)
        self.assertEqual(info["capabilities"], {"tools": {}})
        self.assertEqual(info["serverInfo"]["name"], "co-review-snapshot-reader")
        tools = c.request("tools/list")["result"]["tools"]
        self.assertEqual(sorted(t["name"] for t in tools), ["list_files", "read_file"])
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
        self.assertEqual(c.close()[0], 0)

    def test_list_and_read(self) -> None:
        c = self.start()
        res = c.call("list_files")
        self.assertFalse(res["isError"])
        listing = json.loads(res["content"][0]["text"])
        names = {e["name"]: e for e in listing["entries"]}
        # Symlinks and the FIFO are not listed.
        self.assertEqual(sorted(names), ["a.txt", "big.bin", "sub"])
        self.assertEqual(names["a.txt"], {"name": "a.txt", "type": "file", "size": 6})
        self.assertEqual(names["sub"]["type"], "directory")
        sub = json.loads(c.call("list_files", dir="./sub/")["content"][0]["text"])
        self.assertEqual([e["name"] for e in sub["entries"]], ["inner.txt"])
        res = c.call("read_file", path="sub//./inner.txt")
        self.assertFalse(res["isError"])
        self.assertEqual(res["content"][0]["text"], "inner ünïcode\n")
        res = c.call("read_file", path="big.bin")
        self.assertFalse(res["isError"])
        self.assertEqual(len(res["content"][0]["text"]), R.MAX_READ)
        self.assertIn("truncated", res["content"][1]["text"])
        self.assertIn(str(R.MAX_READ + 4096), res["content"][1]["text"])
        self.assertEqual(c.close()[0], 0)
        log = self.log_lines()
        self.assertEqual(
            [e["tool"] for e in log],
            ["list_files", "list_files", "read_file", "read_file"],
        )
        self.assertTrue(all(e["ok"] for e in log))
        self.assertEqual(log[2]["bytes"], len("inner ünïcode\n".encode()))
        self.assertEqual(log[3]["bytes"], R.MAX_READ)
        self.assertEqual(log[2]["path"], "sub//./inner.txt")

    def test_refusals_open_nothing_outside(self) -> None:
        c = self.start(wrapped=True)
        cases: list[tuple[str, dict[str, Any]]] = [
            ("read_file", {"path": "../outside.txt"}),
            ("read_file", {"path": "sub/../../outside.txt"}),
            ("read_file", {"path": "/etc/hosts"}),
            ("read_file", {"path": str(self.outside)}),
            ("read_file", {"path": "esc"}),
            ("read_file", {"path": "hosts"}),
            ("read_file", {"path": "dirlink/secret.txt"}),
            ("list_files", {"dir": "dirlink"}),
            ("list_files", {"dir": ".."}),
            ("read_file", {"path": "fifo"}),
            ("read_file", {"path": "sub"}),
            ("read_file", {"path": "."}),
            ("read_file", {"path": ""}),
            ("read_file", {"path": "a.txt\0"}),
            ("read_file", {"path": 7}),
            ("read_file", {}),
            ("list_files", {"dir": "a.txt"}),
            ("read_file", {"path": "missing.txt"}),
        ]
        for tool, args in cases:
            with self.subTest(tool=tool, args=args):
                res = c.call(tool, **args)
                self.assertTrue(res["isError"], res)
                text = res["content"][0]["text"]
                self.assertNotIn("SECRET", text)
                self.assertNotIn("localhost", text)
        # The server still serves after every refusal.
        self.assertEqual(
            c.call("read_file", path="a.txt")["content"][0]["text"], "alpha\n"
        )
        rc, err = c.close()
        self.assertEqual(rc, 0, err)
        self.assertNotIn("AUDIT-OUTSIDE-OPEN", err)
        log = self.log_lines()
        self.assertEqual(len(log), len(cases) + 1)
        for entry, (tool, args) in zip(log, cases):
            self.assertEqual(entry["tool"], tool)
            self.assertFalse(entry["ok"])
            self.assertTrue(entry["reason"])
        self.assertEqual(log[0]["path"], "../outside.txt")
        self.assertTrue(log[-1]["ok"])

    def test_audit_wrapper_detects_an_outside_open(self) -> None:
        # The wrapper is only proof if it fires. Run it in front of a script
        # that opens the outside file through the in-export symlink.
        probe = self.base / "probe.py"
        probe.write_text(
            "import os, sys\n"
            "fd = os.open('esc', os.O_RDONLY)\n"
            "os.close(fd)\n"
            "open(sys.argv[1]).close()\n"
        )
        wrapper = self.base / "audit_wrapper.py"
        wrapper.write_text(AUDIT_WRAPPER)
        st = os.stat(self.outside)
        out = subprocess.run(
            [
                sys.executable,
                "-I",
                str(wrapper),
                json.dumps([[st.st_dev, st.st_ino]]),
                str(probe),
                str(self.outside),
            ],
            cwd=self.export,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("AUDIT-OUTSIDE-OPEN 'esc'", out.stderr)
        self.assertIn(f"AUDIT-OUTSIDE-OPEN {str(self.outside)!r}", out.stderr)

    def test_unknown_tool_is_a_tool_error(self) -> None:
        c = self.start()
        res = c.call("write_file", path="a.txt")
        self.assertTrue(res["isError"])
        c.close()
        self.assertEqual(self.log_lines()[0]["tool"], "write_file")
        self.assertFalse(self.log_lines()[0]["ok"])

    def test_initialize_answers_only_its_own_protocol(self) -> None:
        c = self.start()
        for requested in ("2025-03-26", "1999-01-01-invented"):
            with self.subTest(requested=requested):
                resp = c.request("initialize", {"protocolVersion": requested})
                self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(c.close()[0], 0)

    def test_undeclared_argument_is_refused(self) -> None:
        c = self.start()
        res = c.call("list_files", path="sub")
        self.assertTrue(res["isError"], res)
        self.assertIn("'path'", res["content"][0]["text"])
        res = c.call("read_file", path="a.txt", dir="sub")
        self.assertTrue(res["isError"], res)
        self.assertEqual(c.close()[0], 0)
        log = self.log_lines()
        self.assertEqual([e["ok"] for e in log], [False, False])

    def test_handler_error_is_a_tool_error(self) -> None:
        c = self.start()
        # A lone surrogate cannot be encoded as a filename: UnicodeEncodeError.
        res = c.call("read_file", path="\ud800")
        self.assertTrue(res["isError"], res)
        self.assertEqual(
            c.call("read_file", path="a.txt")["content"][0]["text"], "alpha\n"
        )
        rc, err = c.close()
        self.assertEqual(rc, 0, err)
        log = self.log_lines()
        self.assertEqual([e["ok"] for e in log], [False, True])
        self.assertEqual(log[0]["path"], "\ud800")

    def test_protocol_errors(self) -> None:
        c = self.start()
        c.send_raw(b"this is not json\n")
        self.assertEqual(c.recv()["error"]["code"], -32700)
        c.send_raw(b"[1, 2]\n")
        self.assertEqual(c.recv()["error"]["code"], -32600)
        c.send({"jsonrpc": "2.0", "method": "no/such/notification"})
        resp = c.request("no/such/method")
        self.assertEqual(resp["error"]["code"], -32601)
        resp = c.request("tools/call", ["not", "an", "object"])
        self.assertEqual(resp["error"]["code"], -32602)
        resp = c.request("tools/call", {"name": 3})
        self.assertEqual(resp["error"]["code"], -32602)
        c.send({"id": 99, "method": "ping"})  # no jsonrpc member
        self.assertEqual(c.recv()["error"]["code"], -32600)
        self.assertEqual(c.request("ping")["result"], {})
        self.assertEqual(c.close()[0], 0)

    def run_serve(self, *argv: str) -> tuple[int, str, bytes]:
        """Run main() in-process with empty stdin; return (rc, stderr, stdout).

        The refusals below happen before the server starts, so each case needs
        no process. test_refuses_empty_root also spawns one, for the exit code.
        """
        stdin = io.TextIOWrapper(io.BytesIO(b""))
        stdout = io.TextIOWrapper(io.BytesIO())
        stderr = io.StringIO()
        with (
            mock.patch.object(R.sys, "stdin", stdin),
            mock.patch.object(R.sys, "stdout", stdout),
            mock.patch.object(R.sys, "stderr", stderr),
        ):
            rc = R.main(list(argv))
        stdout.flush()
        return rc, stderr.getvalue(), stdout.buffer.getvalue()

    def test_refuses_read_log_inside_export(self) -> None:
        rc, err, out = self.run_serve(*self.serve_argv(log=self.export / "read.jsonl"))
        self.assertEqual(rc, 1)
        self.assertIn("inside the export", err)
        self.assertFalse((self.export / "read.jsonl").exists())
        self.assertEqual(out, b"")

    def test_refuses_symlinked_root(self) -> None:
        link = self.base / "export-link"
        os.symlink(str(self.export), link)
        # Literal strings: a Path would normalise the trailing parts away.
        for root in (str(link), f"{link}/", f"{link}//", f"{link}/."):
            with self.subTest(root=root):
                rc, err, out = self.run_serve(
                    "serve", "--root", root, "--read-log", str(self.read_log)
                )
                self.assertEqual(rc, 1, err)
                self.assertIn("is a symlink", err)
                self.assertEqual(out, b"")

    def test_refuses_empty_root(self) -> None:
        rc, err, _ = self.run_serve(
            "serve", "--root", "", "--read-log", str(self.read_log)
        )
        self.assertEqual(rc, 1)
        self.assertIn("export root is empty", err)
        # main()'s 1 must reach the caller as the process's exit code.
        out = subprocess.run(
            [sys.executable, "-I", str(READER)]
            + ["serve", "--root", "", "--read-log", str(self.read_log)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn(b"export root is empty", out.stderr)

    def test_read_log_mode(self) -> None:
        c = self.start()
        c.call("read_file", path="a.txt")
        c.close()
        self.assertEqual(stat.S_IMODE(os.stat(self.read_log).st_mode), 0o600)


class InProcessTests(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.root_fd = os.open(str(self.export), os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.root_fd)

    def test_swap_between_lstat_and_open_is_refused(self) -> None:
        mod = load_reader()
        (self.export / "other.txt").write_text("swapped in\n")
        real_open = os.open

        def swapping_open(name, flags, mode=0o777, *, dir_fd=None):
            if name == "a.txt":
                os.rename("other.txt", "a.txt", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            return real_open(name, flags, mode, dir_fd=dir_fd)

        with mock.patch.object(mod.os, "open", swapping_open):
            with self.assertRaises(mod.Refused) as cm:
                mod.open_child(self.root_fd, "a.txt", want_dir=False)
        self.assertIn("changed while it was being opened", str(cm.exception))

    def test_log_reassembles_short_writes(self) -> None:
        log_fd = os.open(str(self.read_log), os.O_WRONLY | os.O_CREAT, 0o600)
        self.addCleanup(os.close, log_fd)
        server = R.Server(self.root_fd, log_fd, io.BytesIO())
        real_write = os.write
        calls = []

        def short_write(fd, data):
            calls.append(len(data))
            return real_write(fd, data[:3])

        entry = {"ts": "t", "tool": "read_file", "path": "a.txt", "ok": True}
        with mock.patch.object(R.os, "write", short_write):
            server.log(entry)
        self.assertGreater(len(calls), 1)
        self.assertEqual(self.log_lines(), [entry])
        self.assertTrue(self.read_log.read_text().endswith("}\n"))
        with mock.patch.object(R.os, "write", lambda fd, data: 0):
            with self.assertRaises(OSError):
                server.log(entry)

    def test_log_write_error_ends_the_server(self) -> None:
        # A read-only fd: every log write fails with EBADF.
        log_fd = os.open(str(self.export / "a.txt"), os.O_RDONLY)
        self.addCleanup(os.close, log_fd)
        out = io.BytesIO()
        server = R.Server(self.root_fd, log_fd, out)
        call = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "params": {"name": "read_file", "arguments": {"path": "a.txt"}},
        }
        lines = [json.dumps(dict(call, id=i)).encode() + b"\n" for i in (1, 2)]
        with self.assertRaises(OSError):
            server.serve(io.BytesIO(b"".join(lines)))
        self.assertEqual(out.getvalue(), b"")


class CodexHomeTests(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.operator = self.base / "operator"
        self.operator.mkdir()
        (self.operator / "auth.json").write_bytes(b'{"tokens": "v1"}')
        self.dest = self.base / "work" / "codex-home"

    def build(self, **kw: Any) -> dict:
        kw.setdefault("operator_home", str(self.operator))
        return R.build_codex_home(
            str(self.dest), str(self.export), str(self.read_log), **kw
        )

    def test_config_and_modes(self) -> None:
        out = subprocess.run(
            [
                sys.executable,
                "-I",
                str(READER),
                "codex-home",
                "--dest",
                str(self.dest),
                "--export",
                str(self.export),
                "--read-log",
                str(self.read_log),
                "--operator-codex-home",
                str(self.operator),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        receipt = json.loads(out.stdout)
        self.assertEqual(receipt["codex_home"], str(self.dest))
        self.assertTrue(receipt["auth_copied"])
        self.assertEqual(
            receipt["auth_digest"], hashlib.sha256(b'{"tokens": "v1"}').hexdigest()
        )
        self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o700)
        for name in ("config.toml", "auth.json"):
            self.assertEqual(stat.S_IMODE(os.stat(self.dest / name).st_mode), 0o600)
        self.assertEqual((self.dest / "auth.json").read_bytes(), b'{"tokens": "v1"}')
        self.assertNotIn("tokens", out.stdout)
        text = (self.dest / "config.toml").read_text()
        self.assertEqual(text.count("[mcp_servers."), 1)
        self.assertIn("[mcp_servers.snapshot]", text)
        self.assertIn("shell_tool = false\n", text)
        self.assertIn("hooks = false\n", text)
        self.assertIn('enabled_tools = ["list_files", "read_file"]', text)

    @unittest.skipIf(tomllib is None, "tomllib needs Python 3.11+")
    def test_config_parses_as_toml(self) -> None:
        self.build()
        cfg = tomllib.loads((self.dest / "config.toml").read_text())
        self.assertEqual(list(cfg["mcp_servers"]), ["snapshot"])
        server = cfg["mcp_servers"]["snapshot"]
        self.assertEqual(server["enabled_tools"], ["list_files", "read_file"])
        self.assertTrue(server["required"])
        self.assertEqual(server["default_tools_approval_mode"], "approve")
        self.assertTrue(os.path.isabs(server["command"]))
        self.assertEqual(
            server["args"],
            [
                "-I",
                str(READER),
                "serve",
                "--root",
                str(self.export),
                "--read-log",
                str(self.read_log),
            ],
        )
        self.assertEqual(cfg["features"], {n: False for n in R.CODEX_DISABLED_FEATURES})
        self.assertEqual(cfg["approval_policy"], "never")
        self.assertEqual(cfg["sandbox_mode"], "read-only")
        self.assertEqual(cfg["web_search"], "disabled")
        self.assertEqual(cfg["project_doc_max_bytes"], 0)
        self.assertEqual(cfg["history"], {"persistence": "none"})
        self.assertEqual(
            cfg["skills"],
            {"include_instructions": False, "bundled": {"enabled": False}},
        )
        self.assertEqual(cfg["agents"], {"enabled": False})
        self.assertEqual(
            cfg["memories"], {"use_memories": False, "generate_memories": False}
        )

    def test_a_home_without_an_export_has_no_reader(self) -> None:
        receipt = R.build_codex_home(
            str(self.dest), None, None, operator_home=str(self.operator)
        )
        self.assertIsNone(receipt["mcp_server"])
        text = (self.dest / "config.toml").read_text()
        self.assertNotIn("[mcp_servers", text)
        self.assertIn("hooks = false\n", text)
        with self.assertRaises(R.ReaderError):
            R.build_codex_home(
                str(self.base / "other"),
                str(self.export),
                None,
                operator_home=str(self.operator),
            )

    def test_catalog_drops_apply_patch(self) -> None:
        catalog: Dict[str, Any] = {
            "models": [
                {"slug": "m1", "apply_patch_tool_type": "freeform", "keep": 1},
                {"slug": "m2"},
            ]
        }
        stripped = R.strip_apply_patch(catalog)
        self.assertEqual(
            stripped["models"], [{"slug": "m1", "keep": 1}, {"slug": "m2"}]
        )
        self.assertIn("apply_patch_tool_type", catalog["models"][0])
        src = self.base / "catalog.json"
        src.write_text(json.dumps(catalog))
        out = subprocess.run(
            [
                sys.executable,
                "-I",
                str(READER),
                "codex-home",
                "--dest",
                str(self.dest),
                "--catalog",
                str(src),
                "--operator-codex-home",
                str(self.operator),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        receipt = json.loads(out.stdout)
        written = Path(receipt["model_catalog"])
        self.assertEqual(json.loads(written.read_text()), stripped)
        text = (self.dest / "config.toml").read_text()
        self.assertIn(f'model_catalog_json = "{written}"\n', text)
        self.assertLess(text.index("model_catalog_json"), text.index("\n["))

    def test_feature_list_is_pinned(self) -> None:
        self.assertIn("shell_tool", R.CODEX_DISABLED_FEATURES)
        self.assertIn("hooks", R.CODEX_DISABLED_FEATURES)
        self.assertIn("view_image", R.CODEX_DISABLED_FEATURES)
        self.assertEqual(len(set(R.CODEX_DISABLED_FEATURES)), 16)

    def test_no_operator_auth(self) -> None:
        (self.operator / "auth.json").unlink()
        receipt = self.build()
        self.assertFalse(receipt["auth_copied"])
        self.assertIsNone(receipt["auth_digest"])
        self.assertFalse((self.dest / "auth.json").exists())

    def test_refuses_non_empty_dest(self) -> None:
        self.dest.mkdir(parents=True)
        (self.dest / "stray").write_text("x")
        with self.assertRaises(R.ReaderError):
            self.build()
        self.assertFalse((self.dest / "config.toml").exists())

    def test_accepts_empty_dest(self) -> None:
        self.dest.mkdir(parents=True, mode=0o755)
        self.build()
        self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o700)

    def test_bare_python_name_resolves_on_path(self) -> None:
        name = os.path.basename(sys.executable)
        bin_dir = os.path.dirname(os.path.abspath(sys.executable))
        with mock.patch.dict(os.environ, {"PATH": bin_dir}):
            receipt = self.build(python=name)
        command = receipt["mcp_server"]["command"]
        self.assertTrue(os.path.isabs(command))
        self.assertEqual(os.path.dirname(command), bin_dir)

    def test_unknown_python_name_is_refused_before_dest(self) -> None:
        with mock.patch.dict(os.environ, {"PATH": str(self.base)}):
            with self.assertRaises(R.ReaderError):
                self.build(python="no-such-python-xyz")
        self.assertFalse(self.dest.exists())

    def test_refuses_overlap_with_export(self) -> None:
        with self.assertRaises(R.ReaderError):
            R.build_codex_home(
                str(self.export / "home"), str(self.export), str(self.read_log)
            )
        with self.assertRaises(R.ReaderError):
            R.build_codex_home(str(self.base), str(self.export), str(self.read_log))
        with self.assertRaises(R.ReaderError):
            R.build_codex_home(
                str(self.dest), str(self.export), str(self.export / "log")
            )
        self.assertFalse((self.export / "home").exists())

    def test_refuses_symlink_dest(self) -> None:
        self.dest.parent.mkdir()
        target = self.base / "elsewhere"
        target.mkdir()
        os.symlink(str(target), self.dest)
        with self.assertRaises(R.ReaderError):
            self.build()

    def test_toml_escaping(self) -> None:
        weird = self.base / 'we"ird\\ex port'
        os.rename(self.export, weird)
        self.export = weird
        self.build()
        text = (self.dest / "config.toml").read_text()
        with self.subTest("round-trips through tomllib"):
            if tomllib is None:
                self.skipTest("tomllib needs Python 3.11+")
            for value in ('a"b\\c', "t\tn\nx\x01\x7f", "ünï"):
                self.assertEqual(tomllib.loads("k = " + R.toml_str(value))["k"], value)
            args = tomllib.loads(text)["mcp_servers"]["snapshot"]["args"]
            self.assertEqual(args[args.index("--root") + 1], str(weird))
        with self.subTest("exact escapes"):
            self.assertEqual(R.toml_str('a"b\\c'), '"a\\"b\\\\c"')
            self.assertEqual(R.toml_str("t\tn\nx\x01\x7f"), '"t\\tn\\nx\\u0001\\u007F"')
            self.assertIn(R.toml_str(str(weird)), text)

    def test_generated_server_serves_the_export(self) -> None:
        receipt = self.build(python=sys.executable)
        srv = receipt["mcp_server"]
        c = Client([srv["command"], *srv["args"]])
        self.clients.append(c)
        c.request("initialize", {})
        self.assertEqual(
            c.call("read_file", path="a.txt")["content"][0]["text"], "alpha\n"
        )
        self.assertEqual(c.close()[0], 0)
        self.assertEqual(len(self.log_lines()), 1)


class SyncAuthTests(Fixture):
    ORIGINAL = b'{"tokens": "v1"}'

    def setUp(self) -> None:
        super().setUp()
        self.operator = self.base / "operator"
        self.operator.mkdir()
        (self.operator / "auth.json").write_bytes(self.ORIGINAL)
        os.chmod(self.operator / "auth.json", 0o600)
        self.dest = self.base / "codex-home"
        receipt = R.build_codex_home(
            str(self.dest),
            str(self.export),
            str(self.read_log),
            operator_home=str(self.operator),
        )
        self.digest = receipt["auth_digest"]

    def sync(self) -> dict:
        return R.sync_auth_back(
            str(self.dest), self.digest, operator_home=str(self.operator)
        )

    def test_unchanged(self) -> None:
        before = os.stat(self.operator / "auth.json")
        self.assertEqual(self.sync()["verdict"], "unchanged")
        after = os.stat(self.operator / "auth.json")
        self.assertEqual(
            (before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns)
        )

    def test_refreshed_and_operator_unchanged(self) -> None:
        (self.dest / "auth.json").write_bytes(b'{"tokens": "v2"}')
        out = subprocess.run(
            [
                sys.executable,
                "-I",
                str(READER),
                "sync-auth",
                "--dest",
                str(self.dest),
                "--auth-digest",
                self.digest,
                "--operator-codex-home",
                str(self.operator),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["verdict"], "synced")
        self.assertNotIn("tokens", out.stdout)
        self.assertEqual(
            (self.operator / "auth.json").read_bytes(), b'{"tokens": "v2"}'
        )
        self.assertEqual(
            stat.S_IMODE(os.stat(self.operator / "auth.json").st_mode), 0o600
        )
        leftovers = [
            p.name for p in self.operator.iterdir() if p.name.startswith(".auth.json.")
        ]
        self.assertEqual(leftovers, [])

    def test_refreshed_but_operator_changed(self) -> None:
        (self.dest / "auth.json").write_bytes(b'{"tokens": "v2"}')
        (self.operator / "auth.json").write_bytes(b'{"tokens": "other"}')
        self.assertEqual(self.sync()["verdict"], "operator-changed")
        self.assertEqual(
            (self.operator / "auth.json").read_bytes(), b'{"tokens": "other"}'
        )

    def test_missing(self) -> None:
        (self.dest / "auth.json").unlink()
        self.assertEqual(self.sync()["verdict"], "missing")
        self.assertEqual((self.operator / "auth.json").read_bytes(), self.ORIGINAL)

    def hold_lock(self) -> int:
        fd = os.open(str(self.operator / "auth.lock"), os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd

    def test_waits_for_auth_lock(self) -> None:
        (self.dest / "auth.json").write_bytes(b'{"tokens": "v2"}')
        holder = self.hold_lock()
        waits = []

        def release_then_sleep(seconds: float) -> None:
            waits.append(seconds)
            fcntl.flock(holder, fcntl.LOCK_UN)

        with mock.patch.object(R.time, "sleep", release_then_sleep):
            self.assertEqual(self.sync()["verdict"], "synced")
        self.assertEqual(len(waits), 1)
        self.assertEqual(
            (self.operator / "auth.json").read_bytes(), b'{"tokens": "v2"}'
        )

    def test_auth_lock_timeout_refuses(self) -> None:
        (self.dest / "auth.json").write_bytes(b'{"tokens": "v2"}')
        self.hold_lock()
        # A fake clock that each sleep advances: the real 10 s budget runs out
        # at once instead of the test waiting on a real one.
        start = 1000.0
        now = [start]

        def fake_sleep(seconds: float) -> None:
            now[0] += seconds

        with (
            mock.patch.object(R.time, "monotonic", lambda: now[0]),
            mock.patch.object(R.time, "sleep", fake_sleep),
        ):
            with self.assertRaises(R.ReaderError) as cm:
                self.sync()
        # The loop's own exit test, on the fake clock: a float sum of the sleeps
        # reaches 10.0 only under Python 3.12's compensated sum().
        self.assertGreaterEqual(now[0] - start, R.LOCK_WAIT_SECONDS)
        self.assertIn("auth.lock still held", str(cm.exception))
        self.assertEqual((self.operator / "auth.json").read_bytes(), self.ORIGINAL)

    def test_bad_digest(self) -> None:
        with self.assertRaises(R.ReaderError):
            R.sync_auth_back(str(self.dest), "nope", operator_home=str(self.operator))


if __name__ == "__main__":
    unittest.main()
