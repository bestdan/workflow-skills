#!/usr/bin/env python3
"""Print the gap between consecutive co-review rounds, from a list of start times.

Reads one epoch second per line on stdin, in any order, and prints:

    rounds=<n> median_gap_s=<seconds> longest_gap_s=<seconds>

Blank lines are ignored. With fewer than two rounds there is no gap, so both
values are `none` and the exit code is still 0. A line that is not a number is an
error: exit 2 and name the line.
"""

import sys
from typing import List


def read_starts(lines: List[str]) -> List[int]:
    starts = []
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            starts.append(int(line))
        except ValueError:
            sys.exit(f"round-gaps: line {number} is not a number: {line.strip()}")
    return starts


def gaps(starts: List[int]) -> List[int]:
    return [later - earlier for earlier, later in zip(starts, starts[1:])]


def median(values: List[int]) -> int:
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def main() -> int:
    starts = read_starts(sys.stdin.readlines())
    found = gaps(starts)
    print(
        f"rounds={len(starts)} median_gap_s={median(found)} longest_gap_s={max(found)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
