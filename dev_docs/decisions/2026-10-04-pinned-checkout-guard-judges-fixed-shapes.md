---
created: 2026-10-04
status: accepted
convention: ../../skills/pinned-checkout/SKILL.md
---

# The pinned-branch guard judges a fixed set of shapes and lets the rest through

## Context

The guard answers a question about state, where `HEAD` will be, by predicting it from command text. The set of commands
that move `HEAD` has no end. Four review rounds on [PR #951](https://github.com/bestdan/workflow-skills/pull/951) and a
step back after them kept finding new ones: a failed `cd`, clustered `-qd`, `gh pr checkout`, git aliases,
`git symbolic-ref`, `git stash branch`, scripts that call git. The splitter in `scripts/bash_command.py` is quote-blind
by design, which also caps how precisely the text can be read.

## Decision

The guard judges plain `git checkout`/`git switch` and `gh pr checkout` calls, with an optional leading `cd` and `env`
assignment, and lets everything else through by design. The `SCOPE` paragraph of the guard's docstring is the one list of
what is in and out. A review finding on the guard is a defect only when it is a false positive or a missed refusal on an
in-scope shape, or a crash, since a crashing hook lets the command through.

`gh pr checkout` was added in [PR #1029](https://github.com/bestdan/workflow-skills/pull/1029), because it is a plain
shape that agents use.

## Consequences

- Good, because review of the guard can finish: a finding is in scope or closed as by design.
- Good, because false positives count as defects. The pin pushes people toward
  `cd <worktree> && git checkout -b x`, so refusing that would break the workflow it exists to protect.
- Bad, because an out-of-scope checkout, such as one inside a script, really happens. Only the `post-checkout` hook
  undoes it, only where that hook is installed, and never when it leaves `HEAD` detached (see
  [the detached `HEAD` record](2026-10-04-pinned-checkout-detach-is-refused-not-restored.md)).

## Revisit when

- One out-of-scope shape turns up repeatedly in real sessions. Widen the scope by that shape, as #1029 did, rather than
  dropping the rule.

## Confirmation

`test/guard-pinned-branch.bats` pins the in-scope shapes, the worktree false positives and the crash cases. Nothing
enforces the rule for judging findings; it rests on reviewers reading the docstring.

## Alternatives

- **Keep adding shapes until reviews come back clean:** rejected; each round sampled an open-ended set.
- **Claude Code's `ask` decision for a shape the guard cannot resolve** that names `checkout` or `switch`: not adopted. How
  `ask` behaves with nobody there to answer was never verified.
