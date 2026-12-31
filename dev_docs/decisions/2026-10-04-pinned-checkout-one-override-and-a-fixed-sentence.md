---
created: 2026-10-04
status: accepted
convention: ../../skills/pinned-checkout/SKILL.md
---

# One environment assignment overrides the pin, and the refusal does not rebuild the command

## Context

The owner sometimes needs to move a pinned checkout on purpose, past both the guard and the `post-checkout` hook. Early
versions of the refusal printed a copyable line that replayed the refused command with the bypass added. Most review
findings on [PR #951](https://github.com/bestdan/workflow-skills/pull/951) were about that line. It dropped start points,
`--track`, `--orphan` semantics and git's own options, and it was wrong behind `sudo`, `env -i` and `bash -c`.

## Decision

There is one override, `env WORKFLOW_SKILLS_ALLOW_HEAD_MOVE=1` immediately before the `git` or `gh` word, and every layer
honours it. The guard counts it only as an assignment on that one call. The hook reads it from its environment. The
refusal says so in a fixed sentence and does not print a rebuilt command, because the agent already holds the command it
ran.

An overridden move stands until someone switches back by hand. No layer promises an automatic return.

## Consequences

- Good, because one prefix gets a deliberate move past both layers.
- Good, because naming the variable elsewhere disarms nothing: `rg WORKFLOW_SKILLS_ALLOW_HEAD_MOVE; git checkout x` is
  still refused.
- Good, because the guard no longer needs the replay helpers or the parsing that fed them.
- Bad, because an overridden checkout stays off its pin silently until someone remembers it.

## Revisit when

- Agents use the override themselves to get past a refusal. It is there for the owner, and only wording says so.

## Confirmation

`test/guard-pinned-branch.bats` checks that the bypass covers its own call only, and that the refusal is the same text for
a new branch, an existing branch, a tag and `--detach`. `test/pin-checkout.bats` checks that the hook honours it.

## Alternatives

- **A rebuilt, copyable bypass command:** rejected; every version was wrong for some shape.
- **Claude Code's `ask` decision as the override:** rejected. The hook knows only the variable, so it would undo a move
  the person had just approved.
