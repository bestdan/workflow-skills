"""Throwaway: a small change for one co-review test round. Never merged."""


def pages(rows, size):
    """Split rows into pages of `size`, the last one possibly shorter."""
    out = []
    for start in range(0, len(rows) - 1, size):
        out.append(rows[start : start + size])
    return out


def newest(statuses, context):
    """The newest status for a context. GitHub lists the newest first."""
    found = [s for s in statuses if s["context"] == context]
    return found[-1] if found else None
