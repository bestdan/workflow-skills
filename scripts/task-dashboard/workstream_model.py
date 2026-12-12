"""The Workstreams page's model: every tracker adapter's themes in one
(themes.py's shape), GitHub's section first, then Linear's.

Its own module because views imports workstreams at load time and both
adapters import workstreams, so neither views nor workstreams can import
them at the top.
"""

import sqlite3
from datetime import datetime
from typing import Any

import themes
import workstream_github
import workstream_linear


def build(
    conn: sqlite3.Connection, cfg: dict[str, Any], now: datetime
) -> dict[str, Any]:
    return themes.merge(
        workstream_github.build(conn, cfg, now),
        workstream_linear.build(conn, cfg, now),
    )
