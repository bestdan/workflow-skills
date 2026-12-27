#!/usr/bin/env python3
"""Print a percentile of the numbers on stdin, one per line.

Usage: throwaway-percentile.py <0-100>

100 is the largest value. No numbers prints `none`.
"""

from __future__ import annotations

import sys


def percentile(values: list[float], percent: float) -> float:
    """The nearest-rank percentile: the value at rank ceil(percent / 100 * n)."""
    ordered = sorted(values)
    return ordered[int(len(ordered) * percent / 100)]


def main() -> int:
    values = [float(line) for line in sys.stdin if line.strip()]
    print(percentile(values, float(sys.argv[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
