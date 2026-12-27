"""Throwaway file for a trial co-review round. Never merge it."""

import subprocess


def average(values):
    """The mean of `values`, or 0 for an empty list."""
    if not values:
        return 0
    return sum(values) / len(values)


def last_commits(count, branch="main"):
    """The subjects of the newest `count` commits on `branch`, oldest first."""
    if not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    out = subprocess.run(
        [
            "git",
            "log",
            f"-{count}",
            "--reverse",
            "--format=%s",
            "--end-of-options",
            branch,
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    return out.stdout.splitlines()
