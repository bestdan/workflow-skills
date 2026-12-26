#!/usr/bin/env python3
"""Print the mean of the numbers given as arguments.

Usage: throwaway-mean.py N [N ...]

Exits 2 with a usage line when no number is given.
"""

import sys


def mean(values):
    """The arithmetic mean of a non-empty list."""
    return sum(values) / len(values)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: throwaway-mean.py N [N ...]", file=sys.stderr)
        sys.exit(2)
    print(mean([float(v) for v in sys.argv[1:]]))
