# Reaching the PR's branch

Two questions the default disposition has to answer before it spends anything on
reviewers. `co-review-round.py prepare` acts on both; this file holds the reasoning.

## Why staleness checks `headRefName`

Step 12 pushes **the current branch** (`git push`, or `git push -u <remote> HEAD`).
So the ref a staleness check must protect is whichever branch the session is
standing on — a local copy behind its remote means a rejected push, or upstream
commits clobbered by a force.

Naming `headRefName` is correct only because the working-directory pre-flight makes
the two the same ref. On `foreign` and `absent`, a supported handoff moves
the session into the branch's tree and re-runs. Only an `ok` verdict authorizes
checkout checks and fixes. The branch checked for staleness is then the push
target.

## Reaching the branch's tree

`foreign` and `absent` are not questions for the user. The branch is somewhere
else, and going there is mechanical, so co-review takes the route itself.
`scripts/reach-pr-branch.sh` picks it. When the branch is not local, the helper
fetches it first with an explicit `refs/heads/` refspec. That writes no
tracking entry to `.git/config`.

On Claude Code, a session moves between trees with `EnterWorktree`, by `name`
(prompt-free, through the plugin's `WorktreeCreate` hook) or by `path` (an
approval prompt no allow rule lifts). How each behaves, and why, is the
[`worktree-entry`](../../worktree-entry/SKILL.md) skill. For co-review the
helper decides: it returns `enter-name` whenever the branch carries the
configured prefix, and `enter-path` in two cases: a `foreign` tree outside the
hook's layout, and an `absent` branch without the prefix, after the helper has
added a worktree for it under the configured root.

Neither of those routes touches `HEAD` in the tree the session is standing in,
the main checkout included. That is why co-review takes the route without asking the user first. Checking the
branch out in place would switch someone's main checkout out from under them.
Adding or entering a worktree leaves every existing tree as it was.

One case needs no new worktree: `switch-here`. With `--head-sha`, the helper
reports it when the session is already in a clean linked worktree on a detached
`HEAD` at the PR's head commit, and the local branch is at that same commit.
Running `git switch <branch>` there changes no file: same commit, clean tree.
The main checkout is excluded, so the rule above still holds. It needs no
approval, so it runs unattended too, and records `warn=switched-here`.

The helper prints one `ROUTE:` line, and `scripts/coreview-preflight.sh` turns it
into an action: `here` continues, `enter-name` is a route either way, and
`enter-path` is a route only when attended, because entering a path needs an
approval nobody is there to give unattended. Unattended, the helper runs with
`--no-add`, so an `absent` branch without the prefix reports
`none reason=needs-path` instead of creating a worktree the run could not
enter and nobody would remove. Every other `none` stops the run; the reasons
are listed in `scripts/reach-pr-branch.sh`'s header.

After a handoff, re-run `prepare` with `--after-route` to confirm `ok`.
The re-run catches a harness without the hook, where `EnterWorktree` with
`name` cuts a new branch rather than attaching this one. If the session
cannot reach the PR checkout, use the fallback from the session's actual root.

## Reviewing without a handoff

With `--no-handoff`, `prepare` still checks whether the PR
branch is checked out at the session root. If it is elsewhere, absent or
unverified, the round becomes `read-only`. It skips fetching branches for checkout,
worktree creation, branch switching, and the checkout's freshness and
conflict checks. Continue in the same session, even if a PR worktree exists.
Using a per-command `cd`, `workdir` or `git -C` does not move the session root.

The fallback is attended-only. Under `--non-interactive`, the same case is a
`stop`. A read-only review applies no fix and posts no stamp or
`co-review` status, so an unattended caller would read a finished run as a
review that never reached the PR. Ending the run lets `/deliver-task` park the
task as `co-review unavailable` instead.

`prepare` answers with `mode: read-only`. `files` holds the PR's files at the pinned head,
and `capture` the folder with `capture.json`, which lists links and other skipped paths.
The round ends with the report at step 9 of `SKILL.md`.

- Read the PR's files, project conventions included, only from `files`. The checkout is
  not at the PR's head.
- Skip any custom reviewer without explicit approval. Verify that any older comment still
  applies at the pinned head before endorsing it.
- Show the PR and reviewed head, every reconciled finding, suggested fixes
  and checks. Label high and medium fixes and checkout-dependent validation
  as deferred. If either list is empty, say so.
  End before the fix, verification, commit, push or landing steps.
  Posting a GitHub review requires the explicit `--post` disposition.
