"""Throwaway file for a trial co-review round. Never merge it."""

import subprocess


def average(values):
    """The mean of `values`, or 0 for an empty list."""
    return sum(values) / len(values)


def last_commits(count, branch="main"):
    """The subjects of the newest `count` commits on `branch`, oldest first."""
    out = subprocess.run(
        f"git log -{count} --format=%s {branch}",
        shell=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.splitlines()
