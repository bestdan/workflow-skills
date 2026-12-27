"""Throwaway file for the co-review trial of issue 2213. Never merge."""

from typing import List


def average(values: List[float]) -> float:
    """The mean of `values`, or 0.0 when there are none."""
    return sum(values) / len(values) if values else 0.0


def last(values: List[float], count: int) -> List[float]:
    """The last `count` values, or an empty list when `count` is 0."""
    return values[-count:] if count else []
