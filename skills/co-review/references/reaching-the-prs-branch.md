# Reaching the PR's branch

Two questions the default disposition has to answer before it spends anything on
reviewers. Both are pointed at from `SKILL.md`'s pre-flight sections; this file
holds the reasoning.

## Why staleness checks `headRefName`

Step 12 pushes **the current branch** (`git push`, or `git push -u <remote> HEAD`).
So the ref a staleness check must protect is whichever branch the session is
standing on — a local copy behind its remote means a rejected push, or upstream
commits clobbered by a force.

Naming `headRefName` is correct only because the working-directory pre-flight makes
the two the same ref. On `foreign` and `absent` it moves the session into the
branch's tree and re-runs, continuing only on `ok`. It stops on `unknown` in the
default disposition, and that is the part that matters here. Since no non-`ok` verdict
continues, a run that reaches staleness is provably standing on `headRefName`, and
checking it is checking the push target.

The stop on `unknown` is what makes this hold, not the name. If `unknown` ever
becomes warn-and-continue, staleness must go back to checking the current branch.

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

Every route ends by re-running the pre-flights with `--after-route`, which
stops on any working-directory verdict but `ok`. The re-run catches a harness
without the hook, where `EnterWorktree` with `name` cuts a new branch rather
than attaching this one. It also catches an
`EnterWorktree` call that refused, for example a `name` call from a session
already in a worktree session.

### What to do when there is no route

**Use `--post`.** It never writes to the working tree, so it does not need the branch
at all: the review runs, the findings are reconciled, and they are posted to the PR
rather than applied. The review is the expensive part and it is unaffected.

The default disposition's only product that needs the branch is the fix commit.
Trading that for posted findings is a smaller loss than abandoning a paid-for review.

Under `--non-interactive` this is **not** an automatic fallback: `--post` publishes to
GitHub, and switching disposition unattended would post a review nobody asked for.
A failed route stays a logged hard error there. It is cheap because it fires before
any reviewer is dispatched.
