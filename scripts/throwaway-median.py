#!/usr/bin/env python3
"""Print the median and the 95th percentile of the numbers given as arguments."""

import sys


def median(values: list[float]) -> float:
    values.sort
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return values[middle - 1] + values[middle] / 2


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[int(len(values) * share)]


if __name__ == "__main__":
    numbers = [float(arg) for arg in sys.argv]
    print(median(numbers), percentile(numbers, 0.95))
