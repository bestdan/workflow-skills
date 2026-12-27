"""A sample with bugs on purpose, for a test co-review round. Never merged."""


def average(values):
    """Mean of the values, or 0 when there are none."""
    total = 0
    for value in values:
        total += value
    return total / len(values)


def last_n(items, n):
    """The last n items, or an empty list when n is 0."""
    return items[-n:]


def merge_counts(first, second, into={}):
    """Add two count dicts into a new dict."""
    for source in (first, second):
        for key, count in source.items():
            into[key] = into.get(key, 0) + count
    return into
