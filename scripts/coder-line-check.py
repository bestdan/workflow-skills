#!/usr/bin/env python3
"""Check the PR body's coder before /deliver-task or /do-tasks hands off.

Usage:
  python3 scripts/coder-line-check.py --body-file <path> --points <n|unknown> [--less-claude]

Require exactly one visible Coder: line naming backend:model and its route,
(t3), (cli) or (agent), or "in place (routed)" or "in place (unreachable)".
"in place (small)" requires a known estimate of at most two points and no
--less-claude.

Exit 0 prints CODER_LINE: ok <value>. Exit 1 prints CODER_LINE: fail <reason>.
Exit 2 reports invalid arguments or an unreadable body on stderr.
"""

import argparse
import re
from pathlib import Path


def coder_values(body: str) -> list[str]:
    values = []
    fence = ""
    comment = False
    for line in body.splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t]*", line):
                fence = ""
            continue
        if not comment:
            opening = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", line)
            if opening and (opening[1][0] == "~" or "`" not in opening[2]):
                fence = opening[1]
                continue
            if line.startswith("Coder:"):
                values.append(line.partition("<!--")[0].removeprefix("Coder:").strip())

        # Ignore fence markers inside comments and comment markers inside fences.
        for marker in re.findall(r"<!--|-->", line):
            comment = marker == "<!--"
    return values


def problem(values: list[str], points: str, less_claude: bool) -> str:
    if len(values) != 1:
        return f"record exactly one Coder: line (found {len(values)})"
    value = values[0]
    if value == "in place (small)":
        if less_claude or not re.fullmatch(r"0*[0-2]", points):
            return "route the task (small requires known points <= 2 without --less-claude)"
    elif value in ("in place (routed)", "in place (unreachable)"):
        return ""
    elif value.startswith("in place ") or value == "in place":
        return "use an in-place reason of small, routed or unreachable"
    elif not re.fullmatch(r"[^:\s]+:\S.* \((?:t3|cli|agent)\)", value):
        return "record Coder: <backend>:<model> (t3|cli|agent) or Coder: in place (<reason>)"
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--body-file", required=True, type=Path)
    parser.add_argument("--points", required=True)
    parser.add_argument("--less-claude", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]+|unknown", args.points):
        parser.error("--points must be a non-negative integer or unknown")
    try:
        body = args.body_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        parser.error(str(error))

    values = coder_values(body)
    reason = problem(values, args.points, args.less_claude)
    if reason:
        print("CODER_LINE: fail", reason)
        return 1
    print("CODER_LINE: ok", values[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
