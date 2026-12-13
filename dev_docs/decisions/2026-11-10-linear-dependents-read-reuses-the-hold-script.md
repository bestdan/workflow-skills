---
created: 2026-11-10
status: accepted
convention: ../../commands/handlers/linear-promote.md
---

# The `linear` dependents read is a mode of the hold script

## Context

`after=` on `linear` needs each completed issue's dependents. `linear-promote-blockers.py` already reads native
relations to make the blocker hold, and a second reader of the same graph could disagree with it about what is blocked.
[PR #1468](https://github.com/bestdan/workflow-skills/pull/1468) added `after=` on `linear`.

## Decision

The dependents read is a `--dependents` mode of `linear-promote-blockers.py`, not a separate script. The same file
decides what holds a dependent and finds the dependents, so the two cannot drift.

The re-check after `/sweep-for-complete` is a "Re-check dependents" tail in
[`linear-sweep-complete.md`](../../commands/handlers/linear-sweep-complete.md), not in the command, because
`/reconcile-tasks` and `/sweep-for-archive` follow that file directly and get it for free. It is one call for the whole
batch, passing only the issues this run completed.

## Consequences

- Good, because the hold and the dependents read share one parser and one test pair.
- Good, because the sweep's callers inherit the tail without each declaring it.
- Bad, because a session with no Linear MCP skips the tail and reports the identifiers it did not re-check.

## Revisit when

- Another handler needs the same hold-and-dependents pairing, which would argue for lifting the mode out of the Linear
  script.

## Confirmation

`scripts/test_linear_promote_blockers.py` covers `--dependents`.

## Alternatives

- **A new dependents script for `linear`:** rejected as a second reader of the graph `linear-promote-blockers.py` already
  reads, which could disagree with the hold about what is blocked.
- **The tail in the `/sweep-for-complete` command:** rejected, because the callers that follow the handler file would
  miss it.
