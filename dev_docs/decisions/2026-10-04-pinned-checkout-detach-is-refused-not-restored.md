---
created: 2026-10-04
status: accepted
convention: ../../skills/pinned-checkout/SKILL.md
---

# An explicit detach is refused, and a detached `HEAD` is never put back

## Context

A detached `HEAD` is off the pin, so by the pin's own rule it is a violation. But `git rebase` and `git bisect` detach
`HEAD` as part of their work and fire `post-checkout` while they do it. Switching back in the middle of a rebase does more
harm than the detach.

## Decision

The two layers treat a detach differently. The guard refuses an explicit one in the main checkout: `--detach` in any
spelling, even at the pinned branch, or a commit or tag as the target. The `post-checkout` hook leaves any detached `HEAD`
alone.

## Consequences

- Good, because rebase and bisect work in a pinned checkout. The guard sees only the command a caller typed, and nothing
  inside a rebase reaches it.
- Bad, because a detach the guard does not see, such as one inside a script, is never caught.

## Revisit when

- The state check in [issue #967](https://github.com/bestdan/workflow-skills/issues/967) is built. It compares `HEAD`
  before and after a call, so it could treat pin-to-detached as a move unless a rebase or bisect is in progress. That
  question is still open.

## Confirmation

`test/guard-pinned-branch.bats` ("a detach in a pinned main worktree is denied, even at the pin", "a clustered detach
flag is a detach") and `test/pin-checkout.bats` ("a detached HEAD is left alone").

## Alternatives

- **Have the hook restore from a detached `HEAD` too:** rejected; it would break a rebase or bisect in progress.
- **Allow `--detach <pin>`, since the files match:** rejected; `HEAD` is then on no branch, so the pin does not hold.
