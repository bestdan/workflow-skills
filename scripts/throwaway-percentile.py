#!/usr/bin/env python3
"""Print a percentile of the numbers on stdin, one per line.

Usage: throwaway-percentile.py <0-100>

100 is the largest value. No numbers prints `none`.
"""

from __future__ import annotations

import argparse
import math
import sys
from decimal import Decimal, InvalidOperation, localcontext


def percentile(values: list[float], percent: Decimal) -> float:
    """The nearest-rank percentile: the value at rank ceil(percent / 100 * n)."""
    ordered = sorted(values)
    with localcontext() as context:
        # Keep every input digit when multiplying by the sample count.
        context.prec = len(percent.as_tuple().digits) + len(str(len(ordered)))
        rank = math.ceil(percent * len(ordered) / 100)
    return ordered[max(0, rank - 1)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("percent", metavar="0-100")
    args = parser.parse_args()
    try:
        percent = Decimal(args.percent)
    except InvalidOperation:
        parser.error("percent must be a number from 0 to 100")
    if not percent.is_finite() or not 0 <= percent <= 100:
        parser.error("percent must be a number from 0 to 100")
    values = [float(line) for line in sys.stdin if line.strip()]
    print(percentile(values, percent) if values else "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
