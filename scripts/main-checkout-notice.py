#!/usr/bin/env python3
"""Stop hook: tell the user when a main checkout changed during the turn.

The backstop for ``guard-foreign-worktree.py``, which reads commands and so
cannot see what a script, a formatter or an already running shell writes.
While a turn runs, that guard snapshots each main checkout a command goes near;
this compares them once the turn ends.

It reports to the user only, as a ``systemMessage``, and never blocks. Main
checkouts are shared, so the change may be another session's or the user's own,
and an agent told "you left these" might revert them. Output that reached the
agent would also cost a turn after the reply is already on screen.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

SHOWN = 5


def main() -> None:
    try:
        session = json.load(sys.stdin).get("session_id")
        if not session:
            return
        from main_checkout import turn_changes

        notes = []
        for top, files in turn_changes(session):
            more = len(files) - SHOWN
            listed = ", ".join(files[:SHOWN]) + (
                f" and {more} more" if more > 0 else ""
            )
            notes.append(
                f"Uncommitted changes appeared in the main checkout {top} during this "
                f"turn: {listed}. This session may have made them, or another one "
                "working there."
            )
        if notes:
            print(json.dumps({"systemMessage": "\n".join(notes)}))
    except Exception as error:  # a notice must never break the end of a turn
        print(f"main-checkout notice: {error!r}", file=sys.stderr)


if __name__ == "__main__":
    main()
