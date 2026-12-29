---
created: 2026-10-04
status: accepted
convention: ../../skills/pinned-checkout/SKILL.md
---

# The pin is refused before git runs and restored after it, by two separate layers

## Context

A machine can read its configuration from one working tree: a hooks path, tool pins, symlinks, agent config. Switching
that tree's branch reconfigures the machine, and nothing errors when it happens. `hooks.pinnedBranch` names the branch
the main checkout has to stay on.

git gives no single place to enforce that. `githooks(5)` documents no hook that runs before a checkout, and
`post-checkout` runs once the tree is already rewritten. A `PreToolUse` hook does run first, but it sees only Claude's
Bash commands, and only as text.

## Decision

Two layers enforce the pin, each covering what the other cannot.

- `scripts/guard-pinned-branch.py`, a `PreToolUse` hook on Bash, denies the common shapes before git runs, so nothing on
  disk changes ([PR #946](https://github.com/bestdan/workflow-skills/pull/946) wrote it,
  [PR #951](https://github.com/bestdan/workflow-skills/pull/951) registered it).
- `scripts/lib/pinned-checkout-hook.sh`, a git `post-checkout` hook, puts the main checkout back on the pin whoever moved
  it. `scripts/pin-checkout.sh` installs it, per repo and by choice
  ([PR #1007](https://github.com/bestdan/workflow-skills/pull/1007)).

The restore is a plain `git checkout <pin>`, never forced. When it fails, the hook says so loudly and leaves the tree as
it is.

## Consequences

- Good, because a denied command never touches the tree, and a human terminal or another agent is still covered where the
  hook is installed.
- Good, because the hook runs inside `git checkout`. In `git checkout other && ./setup.sh`, the pin is back before
  `setup.sh` starts (measured with git 2.53.0, 2026-12-28).
- Bad, because a restored `git checkout` still exits 0, so that `setup.sh` runs on the pin while its caller believes it
  is on `other`. The message on stderr is the only sign.
- Bad, because a restore writes the tree twice, and local changes can make it fail.
- Bad, because the hook is opt-in. With `core.hooksPath` set, `pin-checkout.sh` installs nothing.
- Bad, because a move that is not a checkout fires no hook: `git symbolic-ref HEAD refs/heads/other` passes both layers
  (measured, same run). The planned state check,
  [issue #967](https://github.com/bestdan/workflow-skills/issues/967), is meant to cover it.

## Revisit when

- git gains a hook that runs before a checkout.
- The state check ships. Ask then whether the guard still earns its place: it saves the common shapes a double tree
  write, but every line of it is review surface.
- The machine reads its config from a dedicated checkout nobody works in. The pin is then unnecessary.

## Confirmation

`test/guard-pinned-branch.bats` covers the denials and the hook registration. `test/pin-checkout.bats` covers the
restore, the failed restore and the installer.

## Alternatives

- **A `reference-transaction` veto:** built and reverted. git writes the index and working tree before it updates `HEAD`,
  so a veto leaves `HEAD` on the pin with the other branch's files staged.
- **Blocking writes to `.git/HEAD`** (sandbox or `chmod`): rejected on the same source order, by inference; not tried.
- **The guard alone:** rejected, because it sees Claude Code only and reads text (see
  [the scope record](2026-10-04-pinned-checkout-guard-judges-fixed-shapes.md)).
