#!/usr/bin/env python3
"""Resolve a Jira transition id out of a `getTransitionsForJiraIssue` response.

Five handlers (`jira-claim.md`, `jira-complete.md`, `jira-promote.md`,
`jira.md`, `jira-archive.md`) each pick a transition out of `transitions[]`,
and each pick goes through this script. Two policies exist:

- **Category mode** (claim's start and In-Review hops, complete) — filter to
  a target `statusCategory`, drop excluded names, then disambiguate by name or
  stop. `jira-complete.md` records why the order matters: filtering
  cancellation-style names before counting is what stops a board whose only
  terminal transition is `Canceled` from being completed with the wrong
  resolution.
- **Exact mode** (promote, create, archive, claim's bail) — match a
  configured status name exactly, falling back to the transition's own name,
  and skip when absent.

## Output contract

Steps that consume this run as separate tool calls with no shared shell
state, so **stdout is the contract**:

    <id>\\t<to.name>              # success

    AMBIGUOUS                     # or NONE
    <candidate name>              # zero or more, one per line
    ...

Exit 0 on success, 2 when no single transition resolves, 1 on malformed
input or arguments.

## `--from-search`: the acli path

`acli` has no transitions read -- it transitions by target **status name**.
With `--from-search`, stdin is instead an issue-search array (`acli jira
workitem search --fields status --json`), and each distinct `fields.status`
becomes a candidate whose id *is* its name. Category, exclude and prefer apply
unchanged, so the acli path still picks the target by `statusCategory`, never
by display name; it prints `<name>\\t<name>`. The candidates are the statuses
the search saw, not the transitions available from the issue's current status,
so the caller's transition can still be refused -- that refusal is the
caller's to report.

## `--twg`: the twg path

With `--twg`, stdin is `twg jira workitem transitions query --id <KEY> -o json
--output-summary none`. It wraps the list in `data`, names the target status
`toName`, and gives the category's *name* (`To Do` / `In Progress` / `Done`)
rather than its key, so those three names are mapped onto the keys `--category`
takes; any other name is malformed input. The printed id is a real transition
id, which `twg jira workitem transition --transition-id` takes.

Usage:
  python3 jira-resolve-transition.py --category indeterminate \\
      --exclude 'hold|block|review|validation|wait' --prefer 'in progress' < transitions.json
  python3 jira-resolve-transition.py --category indeterminate \\
      --prefer '^(in review|review)$' --require-prefer < transitions.json
  python3 jira-resolve-transition.py --exact 'Selected for Development' < transitions.json
"""

import argparse
import json
import os
import re
import sys
from typing import Dict, NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _shape import ShapeError, expect  # noqa: E402


class Transition(NamedTuple):
    """One entry of `transitions[]`, validated."""

    id: str
    own_name: object  # str, or None when the response omits it
    to_name: str
    category: str


def parse_transitions(payload):
    """Return the validated `Transition` list, or raise ShapeError."""
    raw = expect(payload, "transitions", list, "response")
    transitions = []
    for i, entry in enumerate(raw):
        where = f"transitions[{i}]"
        tid = expect(entry, "id", str, where)
        to = expect(entry, "to", dict, where)
        to_name = expect(to, "name", str, f"{where}.to")
        category_obj = expect(to, "statusCategory", dict, f"{where}.to")
        category = expect(category_obj, "key", str, f"{where}.to.statusCategory")
        own_name = entry.get("name")
        own_name = own_name if isinstance(own_name, str) else None
        transitions.append(Transition(tid, own_name, to_name, category))
    return transitions


# twg names the category where the MCP gives its key.
TWG_CATEGORY_KEYS = {"To Do": "new", "In Progress": "indeterminate", "Done": "done"}


def parse_twg_transitions(payload):
    """Return the `Transition` list from `twg jira workitem transitions query
    -o json`, or raise ShapeError."""
    data = expect(payload, "data", dict, "response")
    raw = expect(data, "transitions", list, "response.data")
    transitions = []
    for i, entry in enumerate(raw):
        where = f"data.transitions[{i}]"
        tid = expect(entry, "id", str, where)
        to_name = expect(entry, "toName", str, where)
        category_name = expect(entry, "category", str, where)
        category = TWG_CATEGORY_KEYS.get(category_name)
        if category is None:
            raise ShapeError(f"{where}.category: unknown category {category_name!r}")
        own_name = entry.get("name")
        own_name = own_name if isinstance(own_name, str) else None
        transitions.append(Transition(tid, own_name, to_name, category))
    return transitions


def statuses_from_search(payload):
    """One candidate per distinct status in an issue-search array.

    Returns the `Transition` list, or raises ShapeError. Entries acli prints
    as `null` (it does, for fields it was not asked for) are skipped.
    """
    if not isinstance(payload, list):
        raise ShapeError("response: expected an issue-search array")
    seen: Dict[str, Transition] = {}
    for i, issue in enumerate(payload):
        if issue is None:
            continue
        where = f"[{i}]"
        fields = expect(issue, "fields", dict, where)
        status = expect(fields, "status", dict, f"{where}.fields")
        name = expect(status, "name", str, f"{where}.fields.status")
        category_obj = expect(status, "statusCategory", dict, f"{where}.fields.status")
        category = expect(
            category_obj, "key", str, f"{where}.fields.status.statusCategory"
        )
        seen.setdefault(name, Transition(name, name, name, category))
    return list(seen.values())


def resolve_category(transitions, category, exclude, prefer, require_prefer=False):
    """Category-mode resolution. Returns (Transition, None) or (None, report).

    `report` is `(status, [candidate names])` with `status` one of
    `AMBIGUOUS`/`NONE`, used only when no single transition resolves.

    `require_prefer` applies `prefer` even when one transition is left, so a
    lone non-matching one is `NONE` rather than the pick. The In-Review hop
    needs it: the only `indeterminate` transition is often back to In
    Progress itself, and that is not a review status.
    """
    filtered = [t for t in transitions if t.category == category]
    if exclude:
        pattern = re.compile(exclude, re.IGNORECASE)
        excluded_names = filtered
        filtered = [t for t in filtered if not pattern.search(t.to_name)]
    else:
        excluded_names = filtered

    if len(filtered) == 1 and not (prefer and require_prefer):
        return filtered[0], None
    if len(filtered) == 0:
        return None, ("NONE", [t.to_name for t in excluded_names])

    # Several left after category + exclude, or one left under --require-prefer.
    if prefer:
        pattern = re.compile(prefer, re.IGNORECASE)
        preferred = [t for t in filtered if pattern.search(t.to_name)]
        if len(preferred) == 1:
            return preferred[0], None
        if len(preferred) == 0:
            return None, ("NONE", [t.to_name for t in filtered])
        return None, ("AMBIGUOUS", [t.to_name for t in preferred])

    return None, ("AMBIGUOUS", [t.to_name for t in filtered])


def resolve_exact(transitions, status):
    """Exact-mode resolution: `to.name`, falling back to the transition's own
    `name`. Returns (Transition, None) or (None, ("NONE"/"AMBIGUOUS", names))."""
    lowered = status.lower()
    matches = [t for t in transitions if t.to_name.lower() == lowered]
    if not matches:
        matches = [
            t for t in transitions if t.own_name and t.own_name.lower() == lowered
        ]
    if not matches:
        return None, ("NONE", [])
    if len(matches) > 1:
        return None, ("AMBIGUOUS", [t.to_name for t in matches])
    return matches[0], None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--category", help="target statusCategory.key to filter to")
    parser.add_argument(
        "--exclude",
        help="regex (case-insensitive) of to.name values to drop before counting",
    )
    parser.add_argument(
        "--prefer",
        help="regex (case-insensitive) of to.name values to prefer when several remain",
    )
    parser.add_argument(
        "--require-prefer",
        action="store_true",
        help="with --prefer: a lone remaining transition must match it too",
    )
    parser.add_argument(
        "--exact", help="status name to match exactly (to.name, then name)"
    )
    parser.add_argument(
        "--from-search",
        action="store_true",
        help="stdin is an issue-search array; candidates are its distinct statuses",
    )
    parser.add_argument(
        "--twg",
        action="store_true",
        help="stdin is `twg jira workitem transitions query -o json` output",
    )
    args = parser.parse_args(argv)

    if args.twg and args.from_search:
        parser.error("--twg and --from-search are different inputs; pass one")
    if bool(args.category) == bool(args.exact):
        parser.error("exactly one of --category or --exact is required")
    if args.exact and (args.exclude or args.prefer):
        parser.error("--exclude/--prefer only apply to --category mode")
    if args.require_prefer and not args.prefer:
        parser.error("--require-prefer needs --prefer")

    try:
        payload = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        print(f"invalid JSON on stdin: {exc}", file=sys.stderr)
        return 1

    try:
        if args.from_search:
            transitions = statuses_from_search(payload)
        elif args.twg:
            transitions = parse_twg_transitions(payload)
        else:
            transitions = parse_transitions(payload)
    except ShapeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.category:
        found, report = resolve_category(
            transitions, args.category, args.exclude, args.prefer, args.require_prefer
        )
    else:
        found, report = resolve_exact(transitions, args.exact)

    if found is not None:
        print(f"{found.id}\t{found.to_name}")
        return 0

    status, names = report
    print(status)
    for name in names:
        print(name)
    return 2


if __name__ == "__main__":
    sys.exit(main())
