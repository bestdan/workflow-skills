#!/usr/bin/env python3
"""The trial's confined reader with a small limit per read: small_reader.py
<export> <read log>. Same confinement and tools as
scripts/co-review-snapshot-reader.py, except that read_file takes start_line and
returns at most 200 lines or 16 KiB. For the cost measurement only.

A read cut at 16 KiB can end mid-line but counts that line as read, so continuing
from the next line skips its tail. Kept as is, because this is the code the
measurement ran."""

import argparse
import importlib.util
import os
import sys

LINES, BYTES = 200, 16 * 1024
SRC = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "../../../../scripts/co-review-snapshot-reader.py",
)
spec = importlib.util.spec_from_file_location("reader", SRC)
assert spec is not None and spec.loader is not None
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)

tool = next(t for t in reader.TOOLS if t["name"] == "read_file")
tool["description"] = (
    f"Read part of one regular file of the review snapshot as UTF-8 text: at most "
    f"{LINES} lines or {BYTES // 1024} KiB from start_line (default 1). Says when "
    "more follows."
)
tool["inputSchema"]["properties"]["start_line"] = {"type": "integer", "minimum": 1}
reader.TOOL_ARGS["read_file"].add("start_line")
for t in reader.TOOLS:
    t["annotations"] = {"readOnlyHint": True, "destructiveHint": False}

whole = reader.read_file
start = 1


def read_part(root_fd, rel):
    texts, _ = whole(root_fd, rel)
    lines = texts[0].splitlines(keepends=True)
    part = "".join(lines[start - 1 : start - 1 + LINES])
    cut = part.encode()[:BYTES].decode("utf-8", "ignore")
    last = start - 1 + len(cut.splitlines())
    note = f"[lines {start}-{last} of {len(lines)}]"
    return [cut, note], len(cut.encode())


class Server(reader.Server):
    def call_tool(self, name, args):
        global start
        n = args.get("start_line", 1) if name == "read_file" else 1
        start = n if type(n) is int and n > 0 else 1
        return super().call_tool(name, args)


reader.read_file = read_part
reader.Server = Server
sys.exit(reader.cmd_serve(argparse.Namespace(root=sys.argv[1], read_log=sys.argv[2])))
