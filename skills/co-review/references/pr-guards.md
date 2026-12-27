# PR guard phases

Keep the PR number, repository, head SHA, head branch and base branch from
step 3 throughout the round. Every PR phase checks the base branch, including
retargets where both branches point to the same SHA. Prepare and dispatch
also require the pinned base SHA, though the driver checks it only in `prepare`
for a read-only round. Later phases allow the same branch's tip
to advance except in GitHub Actions mode.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-pr-guard.py" <phase> --mode <default|post|read-only> --pr <n> --repo <owner/name> --head <headRefOid> --base-branch '<baseRefName>' <phase arguments>
```

In a round `co-review-round.py prepare` started, the driver runs every phase, so
type these only on the [written steps](written-steps.md).

Only exit 0 advances. Report the `PRCHECK:` reason on a block. Default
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

| Phase       | Extra arguments                                        | Boundary                                                        |
| ----------- | ------------------------------------------------------ | --------------------------------------------------------------- |
| prepare     | `--base <baseRefOid>`                                  | Before worktree routing                                         |
| dispatch    | `--base <baseRefOid>`                                  | After reading the diff and before any reviewer starts           |
| fix         | `--with-edits` only after the round's first edit batch | Before edit batches and staging                                 |
| push        | `--fix-commit <fix-sha> --remote <pinned-remote>`      | Immediately before push                                         |
| base-target | `--fix-commit <fix-sha>`                               | Before verification and again before recovery                   |
| publish     |                                                        | Before default publication or each explicit `--post` submission |

In default mode, add `--branch '<headRefName>'` in every phase. After
routing, run from the actual session checkout. A switch, reset, pull,
rebase or stash needs the user's decision. To accept the chat-only
alternative after a block, run the `prepare --read-only` line that the block
printed. By hand, restart with the pinned input procedure in
[Reviewing without a handoff](reaching-the-prs-branch.md#reviewing-without-a-handoff).
The chat-only path ends at the report and skips status, stamp and review
publication.

## GitHub Actions

Use `/co-review --github-actions <PR>` explicitly. Workflows share the
GitHub Actions identity. It authorizes no edits, regardless of branch name.
Use `--mode github-actions` for **every** guard, including the guard chained
to each status write. Pass both `--branch '<headRefName>'` and
`--base <baseRefOid>` alongside the usual pins through publication.
Require an open PR at the exact GitHub URL, `app/github-actions` with
`is_bot: true`, the same head and base repository and its owner or the
`bestdan` operator pair above. Stop on any mismatch.

The driver does what follows, up to the decisions: every high and medium finding
is `deferred`, and publication still waits for the attended approval in step 12.
By hand:

- **Step 3.** After `prepare`, use the [pinned capture](reaching-the-prs-branch.md#pin-the-review-inputs-step-3)
  in place of checkout preflights and the moving PR diff. Run `dispatch`
  as usual. Initialize the PR run with `init --github-actions` before
  pending. Keep the normal bot wait, reviewer plan and dispatch checks.
- **Steps 4–9.** Use the capture and deferred checks as in chat-only review,
  with the normal independent reconciliation and default PR publication
  rules. Run `finish --record-only`, guard the initial stamp and publish
  terminal status with `--from-run`. Add `--github-actions '<headRefName>' <baseRefOid>`
  to both stamp calls. Use the reviewed head for both head arguments.
  Coverage needs two reviewers including the main review. Report failed
  coverage without final evidence. Defer every high and medium finding.
- **Finish.** Skip edits, staging, commit, push and recovery. Give the
  step 12 recommendation and wait for the same attended publication approval.
  On decline, stop. Recheck `publish` after approval, finish evidence
  without a fix head and guard the evidence stamp again. Never carry a
  pass, post a PR review or run shadow landing on this path.

## Review publication

In a round `prepare` started, `record` and `close` do all of this but shadow
landing. By hand, in default PR mode, run `publish` before the initial stamp and status
(including pending) and again after the attended approval wait, before final
evidence. Use the reviewed SHA for `--head`, or the exact fix SHA after the
intended push. This phase checks the live PR without requiring a checkout at
the reviewed commit. Stop publication if the guard blocks it. Run it again
immediately before each separate status write.

Stamp with `--expect-current-head` and `--expect-base-branch` from the run's
pinned metadata, using the fix SHA for the expected current head after a
push. Both forms of `finish` verify the saved branch and expected live head
before recording. After successful [final evidence](stamping.md#the-evidence-record),
re-stamp the reviewed SHA, then [carry](status.md#carrying-a-pass-to-the-fix-commit)
if eligible. Carry checks the pinned base branch and fix head before its
stamp and status. Follow [shadow landing](shadow-landing.md) in attended
default mode after successful publication.

In post mode the review goes up first, once the user has approved it, and the stamp
follows. Each needs its own `publish` check immediately before it. Local and read-only
runs skip publication.

## Push and recovery

In a round `prepare` started, `fix-check`, `push` and `close` run these checks. When
the PR merged without its fix, they hand back the recovery commands.

Run `fix` before the first edit. The guard uses the configured upstream
when it targets the same branch. Without an upstream, it requires a unique
eligible GitHub push remote or an explicit `--remote`. In PR mode the
remote must address the PR head repository, including for a fork. The guard
checks the push repository's live default branch. A detached HEAD, unknown
default, default-branch target or mismatched upstream blocks edits, staging
and push. On a default-branch block, ask the attended user to move the fixes
to a feature branch. Unattended runs log the block and stop.

Save the JSON on the successful `PRCHECK:` line. It contains
`remote`, `repo`, `ref` and the current `head`. Pass the saved remote to
later `fix` and `push` checks. In local mode, run the same script with
`--mode local`. On later calls pass the saved `--repo`, `--branch` (the
saved ref without `refs/heads/`), `--head` and `--remote`.

Commit the approved fixes as a single commit directly on the saved SHA.
The push guard checks the exact fix commit and its parent. In PR mode it
also requires a clean checkout and rechecks live PR identity.

A passing `push` check prints the push command on the line after `PRCHECK: ok`.
Run the command the check printed, exactly as printed, and keep the normal
approval for the push. Do not rebuild it with shell variables: zsh reads the
`:r` in `"$sha:refs/heads/x"` as a modifier and corrupts the refspec. In PR mode
its explicit lease refuses a concurrent remote edit, including a rewind or
deletion. In local mode it is a normal fast-forward push with no lease.

If the push guard reports `merged` for the verified local fix commit, go to
follow-up recovery. After a successful push, run `base-target` before checking
whether a merge raced it. Pass the base branch saved in step 3. This guard
checks the live PR's base branch and resolves the single fetch remote that
addresses the PR's repository. Use its `base-remote` output even when the
head push remote is different. While the PR is open there is nothing to
compare, so a missing or ambiguous base remote does not matter. Once the PR has
merged or closed, that block means stop and report the local fix commit. So does
any other block, whatever the PR's state.

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/pr-fix-guard.sh" verify --pr <n> --commit <fix-sha> --repo <owner/name> --base '<baseRefName>' --remote '<base-remote>'
```

`landed` or `open` completes verification. Before either recovery path,
re-read PR state and recover only if it is `MERGED` and `base-target` passes.
Fetch the same verified base branch from that guard's fetch remote and start
a new branch at the fetched commit. Cherry-pick the fix and open a follow-up
PR against the verified repository and base branch. Keep normal approvals
for the branch and push. Confirm the follow-up title
when attended. When unattended, open the follow-up and record its URL.
For other blocks, including a closed PR, an unreadable state or a moved
head, stop and report the remaining local edits or commit. The verifier's
content comparison accounts for squash merges.
