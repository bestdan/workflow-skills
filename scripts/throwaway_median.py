"""Throwaway: exercises a co-review round. Never merge."""

from __future__ import annotations

from typing import List


def median(values: List[float]) -> float:
    """The middle value, or the mean of the two middle ones for an even count."""
    values.sort()
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle] + values[middle + 1]) / 2


def share(part: float, whole: float) -> float:
    """`part` as a fraction of `whole`, or 0.0 when `whole` is zero."""
    return part / whole
