#!/usr/bin/env python3
"""Read an issue's split context, and link component issues to it as sub-issues.

The `gh-issue` half of `/break-down-task`. The skill files one issue per slice
through the ordinary create flow (`gh-issue.md`), draws the blocker edges with
`gh-issue-deps.py`, and uses this script for the two things neither of those
covers:

- `inspect` — everything the split needs to know about the source issue, in one
  JSON object: its state, its labels and milestone, the issues that block it
  (`blocked_by`), the issues it blocks (`blocking`), and how many sub-issues it
  already has. An issue that already has sub-issues is a parent rollup — the
  split already happened — so the skill refuses it, as it refuses an epic file.
- `link` — make each component a sub-issue of the source, so the source becomes
  the parent rollup `gh-issue-rollups.py` already recognises and
  `/promote-tasks` already skips.

Documented behaviour this relies on (GitHub REST docs, "REST API endpoints for
sub-issues", read 2026-12-10):

- **The POST body carries `sub_issue_id`, a database id — not an issue number.**
  `POST repos/{repo}/issues/{parent}/sub_issues` takes `{"sub_issue_id": <id>}`.
  Same trap as `gh-issue-deps.py`'s `issue_id`: a number there links a
  different issue, or none. Each child is resolved through
  `GET repos/{repo}/issues/{n}` first and its `.id` is what travels.
- **The sub-issue list is paginated** (30 by default), so the existing-link
  check reads it with `--paginate --slurp`; a bare read would miss a link past
  page one and try to add it twice.
- **An issue has at most one parent.** Adding a child that already has a
  different parent returns 422 unless `replace_parent` is sent (documented,
  not yet seen against a live repo). This script
  never sends it: moving an issue out from under another parent is a human's
  call, so a 422 is recorded in `refused` and the batch continues.

Linking is add-missing-only, so a re-run adds nothing twice. Without `--apply`
nothing is written; the reads still run, so the report is exact.

Note: the local `sandbox-network-guard` hook blocks non-GET `gh api`, so
`link --apply` needs the sandbox escape to run locally. Like `gh-issue-deps.py`,
this path is LOCAL ONLY: a cloud routine has no `gh`.

Usage:
  python3 gh-issue-split.py inspect --repo owner/name --issue 40
  python3 gh-issue-split.py link --repo owner/name --parent 40 --child 41 --child 42
  python3 gh-issue-split.py link --repo owner/name --parent 40 --child 41 --apply --json
"""

import argparse
import json
import re
import subprocess
import sys

# `#142`, `142`, or `owner/repo#142` — the same shapes gh-issue-deps.py accepts.
ISSUE_REF = re.compile(r"^(?:(?P<repo>[^\s#]+)#|#)?(?P<number>\d+)$")


class SplitError(Exception):
    """A caller mistake that must stop the run before anything is written."""


def run_gh(args, stdin=None):
    """Run `gh` and return (returncode, stdout, stderr). The seam the tests stub."""
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, input=stdin)
    return proc.returncode, proc.stdout, proc.stderr


def parse_ref(ref, repo):
    """An issue number in `repo`, or raise. Another repo's issue is refused."""
    match = ISSUE_REF.match(str(ref).strip())
    if not match:
        raise SplitError(f"{ref!r} is not an issue reference")
    named = match.group("repo")
    if named and named.lower() != repo.lower():
        raise SplitError(f"{ref!r} is not an issue in {repo}")
    return int(match.group("number"))


def gh_json(args, what):
    code, out, err = run_gh(args)
    if code != 0:
        raise SystemExit(f"{what} failed: {err.strip() or out.strip()}")
    return json.loads(out or "null")


def read_issue(repo, issue):
    payload = gh_json(
        ["api", f"repos/{repo}/issues/{issue}"], f"reading {repo}#{issue}"
    )
    if not isinstance(payload, dict) or "id" not in payload:
        raise SystemExit(f"reading {repo}#{issue}: response carried no `id`")
    if "pull_request" in payload:
        raise SystemExit(f"{repo}#{issue} is a pull request, not an issue")
    return payload


def read_list(repo, issue, tail):
    """A paginated issue list under `repos/{repo}/issues/{issue}/{tail}`."""
    pages = gh_json(
        ["api", "--paginate", "--slurp", f"repos/{repo}/issues/{issue}/{tail}"],
        f"reading {tail} for {repo}#{issue}",
    )
    return [entry for page in pages or [] for entry in page]


def repo_of(entry):
    """`owner/name` from an API entry's `repository_url`, or None when absent."""
    url = entry.get("repository_url") or ""
    marker = "/repos/"
    return url.split(marker, 1)[1] if marker in url else None


def inspect(repo, issue):
    payload = read_issue(repo, issue)
    foreign = []

    def summarise(entries, relation):
        # A dependency can cross repositories. Passed on as a bare number it
        # would name a different issue in `repo`, so it is set aside instead:
        # gh-issue-deps.py draws no cross-repo edge.
        local = []
        for e in entries:
            owner = repo_of(e)
            if owner and owner.lower() != repo.lower():
                foreign.append({"relation": relation, "ref": f"{owner}#{e['number']}"})
                continue
            local.append({"number": e["number"], "state": e.get("state", "open")})
        return local

    milestone = payload.get("milestone") or {}
    return {
        "repo": repo,
        "number": issue,
        "title": payload.get("title", ""),
        "state": payload.get("state", "open"),
        "labels": [label["name"] for label in payload.get("labels", [])],
        "milestone": milestone.get("title"),
        "blocked_by": summarise(
            read_list(repo, issue, "dependencies/blocked_by"), "blocked_by"
        ),
        "blocking": summarise(
            read_list(repo, issue, "dependencies/blocking"), "blocking"
        ),
        "foreign": foreign,
        "sub_issues": len(read_list(repo, issue, "sub_issues")),
    }


def link(repo, parent, children, apply=False):
    if parent in children:
        raise SplitError(f"#{parent} cannot be its own sub-issue")
    existing = {e["number"] for e in read_list(repo, parent, "sub_issues")}
    linked, already, refused = [], [], []
    for child in children:
        if child in existing:
            already.append(child)
            continue
        child_id = read_issue(repo, child)["id"]
        if apply:
            code, out, err = run_gh(
                [
                    "api",
                    "--method",
                    "POST",
                    f"repos/{repo}/issues/{parent}/sub_issues",
                    "--input",
                    "-",
                ],
                stdin=json.dumps({"sub_issue_id": child_id}),
            )
            if code != 0:
                detail = err.strip() or out.strip()
                if "HTTP 422" in detail:
                    # Most often: the child already has another parent. Leave
                    # it there and say so — moving it is a human's call.
                    refused.append({"child": child, "reason": detail})
                    print(
                        f"warning: GitHub refused #{child} as a sub-issue of "
                        f"#{parent}: {detail}",
                        file=sys.stderr,
                    )
                    continue
                raise SystemExit(
                    f"POST sub_issues {repo}#{parent} <- #{child} failed: {detail}"
                )
        existing.add(child)
        linked.append({"child": child, "child_id": child_id})
    return {
        "repo": repo,
        "parent": parent,
        "applied": apply,
        "linked": linked,
        "existing": already,
        "refused": refused,
    }


def report_link(result):
    verb = "linked" if result["applied"] else "would link"
    parent = result["parent"]
    print(f"{result['repo']}#{parent}: {verb} {len(result['linked'])} sub-issue(s)")
    for entry in result["linked"]:
        print(f"  #{entry['child']}")
    if result["existing"]:
        print(f"\nAlready a sub-issue ({len(result['existing'])}):")
        for child in result["existing"]:
            print(f"  #{child}")
    if result["refused"]:
        print(f"\nRefused by GitHub ({len(result['refused'])}):")
        for entry in result["refused"]:
            print(f"  #{entry['child']} — {entry['reason']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_inspect = sub.add_parser("inspect", help="the source issue's split context")
    p_inspect.add_argument("--repo", required=True, help="owner/name")
    p_inspect.add_argument("--issue", required=True)

    p_link = sub.add_parser("link", help="add components as sub-issues")
    p_link.add_argument("--repo", required=True, help="owner/name")
    p_link.add_argument("--parent", required=True)
    p_link.add_argument(
        "--child", action="append", default=[], dest="children", required=True
    )
    p_link.add_argument("--apply", action="store_true", help="send the POSTs")
    p_link.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "inspect":
            print(
                json.dumps(
                    inspect(args.repo, parse_ref(args.issue, args.repo)), indent=2
                )
            )
            return 0
        parent = parse_ref(args.parent, args.repo)
        children = [parse_ref(c, args.repo) for c in args.children]
        result = link(args.repo, parent, children, apply=args.apply)
    except SplitError as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        report_link(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
