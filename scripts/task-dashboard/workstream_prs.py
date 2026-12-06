"""Pull requests on a work's graph, for every tracker's adapter.

dev_docs/designs/2026-12-03-unified-workstreams-view.md ("Pull requests on
the graph") is the spec. A node is a tracker issue. An adapter says which
node each of a work's open PR members stands for, as a map from node key to
PRs: a GitHub issue the PR closes (workstream_github.py), or a Linear issue
whose key the PR names. mark() then marks each of those nodes: the
in-progress tint, and the PR's ref, readiness and link in its hover card. A
PR that stands for no node in its work is a node of its own (pr_task).

Nothing here knows the tracker the nodes come from; the PRs are always
GitHub's, read from the Pull requests tab's rows (fleet_tabs.pull_requests)
so a PR's readiness here is the one Now's brief gives it
(brief.pr_readiness).
"""

import sqlite3
from typing import Any

import brief
import fleet_tabs

# What a hover card says for each of brief.PR_READINESS.
READINESS = {
    "ready_to_merge": "ready to merge",
    "review_queue": "in the review queue",
    "ci_failing": "CI failing",
    "draft": "draft",
    "other": "open",
}
ISSUE_TYPE = "pull request"


def readiness(conn: sqlite3.Connection, cfg: dict[str, Any]) -> dict[str, str]:
    """What a hover card says of each open PR the Pull requests tab knows,
    by URL. A PR it does not know reads READINESS["other"]."""
    return {
        str(p["url"]): READINESS[brief.pr_readiness(p)]
        for p in fleet_tabs.pull_requests(conn, cfg)
        if p.get("url")
    }


def card(p: dict[str, Any], ready: str = READINESS["other"]) -> dict[str, Any]:
    """The PR fields a node carries: `url`, `ref` (`owner/repo#N`, else the
    URL), `title`, `readiness` and `updated`, from a workstream's mirror item
    (workstreams.mirror_items) and the readiness readiness() gives it."""
    url = str(p.get("url") or p.get("key"))
    repo, number = p.get("repo"), p.get("number")
    return {
        "url": url,
        "ref": f"{repo}#{number}" if repo and number is not None else url,
        "title": p.get("title") or "",
        "readiness": ready,
        "updated": p.get("updated"),
    }


def mark(tasks: list[dict[str, Any]], prs_of: dict[str, list[dict]]) -> set[str]:
    """Mark each task whose key `prs_of` names with those PRs, in place: its
    `prs`, sorted by ref, for the hover card, and an in-progress tint when
    it had not started. A done task keeps its status. Returns the keys
    marked, so an adapter can tell which PRs found no node."""
    marked = set()
    for t in tasks:
        prs = prs_of.get(t["key"])
        if not prs:
            continue
        t["prs"] = sorted({p["url"]: p for p in prs}.values(), key=lambda p: p["ref"])
        if t.get("status_category") == "new":
            t["status_category"] = "indeterminate"
        marked.add(t["key"])
    return marked


def pr_task(pr: dict[str, Any], ignored: bool = False) -> dict[str, Any]:
    """A PR that stands for no node, as a node of its own: an epic_graph
    task, in progress, whose status is its readiness."""
    return {
        "key": pr["url"],
        "summary": pr["title"],
        "status": pr["readiness"],
        "status_category": "indeterminate",
        "priority": None,
        "points": None,
        "ignored": ignored,
        "blocked_by_signals": False,
        "url": pr["url"],
        "ref": pr["ref"],
        "issue_type": ISSUE_TYPE,
        "assignee": None,
        "labels": [],
        "due_date": None,
        "created": None,
        "updated": pr.get("updated"),
        "description": None,
        "prs": None,
    }
