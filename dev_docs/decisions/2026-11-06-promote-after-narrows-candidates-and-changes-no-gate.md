---
created: 2026-11-06
status: accepted
convention: ../../commands/promote-tasks.md
---

# `/promote-tasks after=` narrows the candidate set and changes no gate

## Context

The promoter holds a card in `new` while a blocker is unresolved, so completing a task leaves its dependents un-scored
until someone runs `/promote-tasks` again. A full run is the wrong tool to chain onto a completion: it asks a scope
question when several milestones, projects or epics are open, and it scores the whole backlog.
[PR #1440](https://github.com/bestdan/workflow-skills/pull/1440) added the narrow mode.

## Decision

`after=<id>[,<id>…]` replaces the candidate set with the un-scored items that list one of the ids as a blocker, and
nothing else. Every gate still runs: the author trust gate, the parent-rollup skip, the hold check (a dependent with
another open blocker stays held), backfill, scoring and the tier forecast. The id set is the scope, so the mode asks no
scope question, and the legacy-migration preflight stops and reports instead of prompting. That makes it safe inside an
unattended caller. It only touches un-scored items, so a repeat run writes nothing.

`gh-issue` reads dependents through a `--dependents-of` mode on `gh-issue-ready.py`, not a new graph reader, and keeps
only dependents in the configured repo, because that script keys on bare issue numbers and a cross-repo dependent would
read as a local issue. `jira` is refused by name: its promoter holds only on `Flagged` and `jira.blocked_statuses`,
which a completion does not clear, so the mode would release nothing.

## Consequences

- Good, because a caller that has the ids pays for one graph read per id, not a backlog scoring pass.
- Good, because no gate is bypassed: a mistaken completion promotes only what already passes the confidence check.
- Bad, because `jira` gets no re-check, and a foreign-repo `gh-issue` dependent is reported as skipped and left for the
  next full run.
- Bad, because a completion that was wrong now also promotes its dependents, where the nightly run can pick them up.

## Revisit when

- `jira`'s promoter reads `is blocked by` links, so a completion changes what it holds on.

## Confirmation

`scripts/test_gh_issue_ready.py` covers `--dependents-of`.

## Alternatives

- **Chain a full `/promote-tasks` onto each completion:** rejected for the scope prompt and the backlog-wide scoring.
- **Report-only tail:** rejected, because it leaves the manual step the mode removes.
