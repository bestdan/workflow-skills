"""Throwaway for a co-review round. Never merge this file."""

from typing import List


def pages(total: int, size: int) -> int:
    """How many pages hold `total` items, `size` to a page. No items is no pages."""
    return (total + size - 1) // size


def last(items: List[str], count: int) -> List[str]:
    """The last `count` items, in order. An empty list when `count` is 0."""
    return items[-count:] if count else []
