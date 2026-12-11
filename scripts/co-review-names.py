#!/usr/bin/env python3
"""Canonical reviewer names for the co-review ledger.

The GitHub Copilot PR bot has been recorded as `bot:copilot-pull-request-reviewer`,
`bot:copilot`, `bot:Copilot` and `copilot-bot`, so the stats table showed one
reviewer as several rows. co-review-record.py applies canonical_reviewer() when
it writes a row, and co-review-stats.py applies it when it reads one, so rows
written before the fix fold together. The ledger itself is never rewritten.

Loaded by path from both scripts: the filename has a hyphen.
"""

from __future__ import annotations

from typing import Any

COPILOT_BOT = "bot:copilot-pull-request-reviewer"
# Names that stand for the GitHub Copilot bot. The local `copilot` CLI is a
# different reviewer and is deliberately not here.
ALIASES = {"bot:copilot": COPILOT_BOT, "copilot-bot": COPILOT_BOT}


def canonical_reviewer(name: Any) -> Any:
    """One spelling per reviewer; anything but a bot or known alias is unchanged."""
    if not isinstance(name, str):
        return name
    lowered = name.lower()
    if lowered in ALIASES:
        return ALIASES[lowered]
    if not lowered.startswith("bot:"):
        return name
    if lowered.endswith("[bot]"):
        lowered = lowered[: -len("[bot]")]
    return ALIASES.get(lowered, lowered)
