#!/usr/bin/env python3
"""Print the mean of each window of N numbers. Throwaway: a co-review test (#2241)."""

import sys


def windows(values, size):
    """Every full window of `size` consecutive values."""
    if size < 1:
        raise ValueError("size must be at least 1")
    return [values[i : i + size] for i in range(len(values) - size + 1)]


def means(values, size):
    return [sum(window) / len(window) for window in windows(values, size)]


if __name__ == "__main__":
    size = int(sys.argv[1])
    for mean in means([float(v) for v in sys.argv[2:]], size):
        print(f"{mean:.2f}")
