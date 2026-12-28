# PR guard phases

`co-review-round.py` runs `scripts/coreview-pr-guard.py` at every boundary below, with the
identity that `prepare` pinned: the PR number, repository, head SHA, head branch and base
branch. Every phase checks the base branch, including
retargets where both branches point to the same SHA. `prepare` and `dispatch`
also require the pinned base SHA, though the driver checks it only in `prepare`
for a read-only round. Later phases allow the same branch's tip
to advance except in GitHub Actions mode. This file says what a block means and how to
go on after one.

A block ends or pauses the phase that ran the guard. Report its reason. Default
mode requires an open PR by the authenticated GitHub user. For a fork PR,
the head repository must belong to that author. The repository owner can
also review a Dependabot PR when GitHub identifies the author as the
Dependabot bot and the head repository matches the base repository.
On `bestdan` repositories, the owner and the `bestdan-bot` machine user
are the same operator. Checkout-based checks
require the exact branch and head and a push remote addressing the PR head
repository. The separate shell preflight uses its `--remote` for the base
repository. For post mode, require an open PR and
the pinned head without checking the invoking checkout. A chat-only review
can use a merged or closed PR's pinned capture. Local mode can review
dirty files and uses the guard only for `fix` and `push`.

| Guard phase | Boundary                                                                            |
| ----------- | ----------------------------------------------------------------------------------- |
| prepare     | Before worktree routing                                                             |
| dispatch    | After reading the diff and before any reviewer starts, and again after the bot wait |
| fix         | Before edit batches and staging                                                     |
| push        | Immediately before push                                                             |
| base-target | Before verifying that the fix landed, and again before recovery                     |
| publish     | Before default publication, and before a `--post` review or its stamp               |

Run every phase from the actual session checkout. A switch, reset, pull,
rebase or stash needs the user's decision. To accept the chat-only
alternative after a block, run the `prepare --read-only` line that the block
printed. The chat-only path ends at the report and skips status, stamp and review
publication.

## GitHub Actions

Use `/co-review --github-actions <PR>` explicitly. Workflows share the
GitHub Actions identity. It authorizes no edits, regardless of branch name.
The guard requires an open PR at the exact GitHub URL, `app/github-actions` with
`is_bot: true`, the same head and base repository and its owner or the
`bestdan` operator pair above, and it pins the base tip through publication. Stop on any
mismatch.

The review reads the PR's files from the capture `prepare` made, never from the checkout.
Defer every high and medium finding. Skip edits, staging, commit, push and recovery. Give
the step 12 recommendation and wait for the same attended publication approval: on a
decline, `close --declined`. Coverage needs two reviewers including your own review, and a
round whose coverage failed closes without final evidence. This path never carries a pass,
posts a PR review or runs shadow landing.

## Review publication

`record` and `close` do all of this but shadow landing. In default PR mode the stamp and
the statuses go up only after a `publish` check of the live PR, which needs no checkout at
the reviewed commit, and the final evidence waits for the attended approval in step 12.
After it, `close` [carries](status.md#carrying-a-pass-to-the-fix-commit) an eligible pass.
Follow [shadow landing](shadow-landing.md) in attended default mode after successful
publication.

In post mode the review goes up first, once the user has approved it, and the stamp
follows. Local and read-only rounds publish nothing.

## Push and recovery

`fix-check`, `push` and `close` run these checks.

**Where the fixes go.** The first `fix-check` saves the push target. The guard uses the
configured upstream when it targets the same branch. Without an upstream, it requires a
unique eligible GitHub push remote. In PR mode the
remote must address the PR head repository, including for a fork. The guard
checks the push repository's live default branch. A detached HEAD, unknown
default, default-branch target or mismatched upstream blocks edits, staging
and push. On a default-branch block, ask the attended user to move the fixes
to a feature branch. Unattended runs log the block and stop.

**The push.** Commit the approved fixes as a single commit directly on the reviewed SHA:
the guard checks the exact fix commit and its parent. In PR mode it
also requires a clean checkout and rechecks live PR identity.
Run the command `push` returns, exactly as printed, and keep the normal
approval for it. Do not rebuild it with shell variables: zsh reads the
`:r` in `"$sha:refs/heads/x"` as a modifier and corrupts the refspec. In PR mode
its explicit lease refuses a concurrent remote edit, including a rewind or
deletion. In local mode it is a normal fast-forward push with no lease.

**When the PR merged without its fix,** `push` or `close` says so and hands back the
recovery commands: fetch the verified base branch, start a new branch at that commit and
cherry-pick the fix. Then open a follow-up PR against the same repository and base branch.
Keep normal approvals for the branch and push. Confirm the follow-up title
when attended. When unattended, open the follow-up and record its URL.
For other blocks, including a closed PR, an unreadable state or a moved
head, stop and report the remaining local edits or commit. The landed check
compares content, so it accounts for squash merges.
