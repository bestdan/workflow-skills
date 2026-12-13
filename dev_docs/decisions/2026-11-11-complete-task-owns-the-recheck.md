---
created: 2026-11-11
status: accepted
convention: ../../commands/complete-task.md
---

# `/complete-task` owns the dependents re-check, so a completion is re-checked once

## Context

Three paths complete an item: `/complete-task`, `/sweep-for-complete` (which follows the handler files, not the
command) and `/deliver-task`. A re-check in each handler file would run once per issue inside a sweep, on top of the
sweep's batch call. [PR #1472](https://github.com/bestdan/workflow-skills/pull/1472) added the command's re-check.

## Decision

The re-check is step 2 of `/complete-task`, in the command, and runs `/promote-tasks after=<id>` after an applied,
already-complete or dry-run outcome. Already complete counts, because a merge usually closed the item a moment earlier.
The sweep keeps its own batch call in its handler file, so no completion gets two re-checks. A refusal from
`/promote-tasks` (today, `jira`) is reported under the completion and does not change its result.

Under `--dry-run` the item is not complete, so the hold check still counts it as a blocker. The dry run lists each
dependent with its hold reason and calls out those whose only open blocker is the item.

The capability matrix gets no separate re-promotes-dependents row. Its values would be those of the `after=` row, so
the matrix's `↳ dependents only (`after=`)` row covers it.

## Consequences

- Good, because there is one place per path that re-checks, and a repeat writes nothing.
- Bad, because the command's `allowed-tools` has to carry the union of what `/promote-tasks` needs.

## Revisit when

- A new completing verb follows handler files directly and needs its own tail.

## Confirmation

None automated: this is prose in a command file.

## Alternatives

- **A re-check in each handler's complete file:** rejected for the double run under the sweep.
- **A separate matrix row:** rejected as a duplicate of the `after=` row.
