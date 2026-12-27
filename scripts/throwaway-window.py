#!/usr/bin/env python3
"""Print the mean of each window of N numbers. Throwaway: a co-review test (#2241)."""

import sys


def windows(values, size):
    """Every full window of `size` consecutive values."""
    return [values[i : i + size] for i in range(len(values) - size)]


def means(values, size):
    return [sum(window) / len(values) for window in windows(values, size)]


if __name__ == "__main__":
    size = int(sys.argv[1])
    for mean in means([float(v) for v in sys.argv[2:]], size):
        print(f"{mean:.2f}")
