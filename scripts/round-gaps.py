#!/usr/bin/env python3
"""Print the gap between consecutive co-review rounds, from a list of start times.

Reads one epoch second per line on stdin, in any order, and prints:

    rounds=<n> median_gap_s=<seconds> longest_gap_s=<seconds>

Blank lines are ignored. With fewer than two rounds there is no gap, so both
values are `none` and the exit code is still 0. A line that is not a number is an
error: exit 2 and name the line.
"""

import sys
from statistics import median
from typing import List


def read_starts(lines: List[str]) -> List[int]:
    starts = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            starts.append(int(line))
        except ValueError:
            print(
                f"round-gaps: line {number} is not a number: {line.strip()}",
                file=sys.stderr,
            )
            sys.exit(2)
    return starts


def gaps(starts: List[int]) -> List[int]:
    return [later - earlier for earlier, later in zip(starts, starts[1:])]


def longest_index(values: List[int]) -> int:
    """Return the 1-based position of the first longest gap, or 0 for no gaps.

    >>> longest_index([7])
    1
    >>> longest_index([5, 2, 5])
    1
    >>> longest_index([])
    0
    """
    if not values:
        return 0
    return values.index(max(values)) + 1


def main() -> int:
    starts = read_starts(sys.stdin.readlines())
    found = gaps(sorted(starts))
    if not found:
        print(f"rounds={len(starts)} median_gap_s=none longest_gap_s=none")
        return 0
    print(
        f"rounds={len(starts)} median_gap_s={median(found)} longest_gap_s={max(found)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
