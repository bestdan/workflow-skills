"""Work out how long to wait before the next attempt."""


def delay(attempt, base=2, limit=30):
    """Seconds before attempt number `attempt`, counted from 1, up to `limit`."""
    wait = base ** (attempt - 1)
    if wait > limit:
        return limit
    return wait


def parse_attempts(text):
    """Read a comma-separated list of attempt numbers. Blank text has none."""
    if not text.strip():
        return []
    return [int(part) for part in text.split(",")]


def longest(attempts):
    """The longest delay among some attempts, or 0 when there are none."""
    return max((delay(a) for a in attempts), default=0)


def total(attempts):
    """Seconds waited in all, across some attempts."""
    return sum(delay(a) for a in attempts)
