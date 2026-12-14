# PR guard phases

Keep the PR number, repository, head SHA, head branch and base branch from
step 3 throughout the round. Every PR phase checks the base branch, including
retargets where both branches point to the same SHA. Prepare and dispatch
also require the pinned base SHA. Later phases allow the same branch's tip
to advance.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-pr-guard.py" <phase> --mode <default|post|read-only> --pr <n> --repo <owner/name> --head <headRefOid> --base-branch '<baseRefName>' <phase arguments>
```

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
alternative after a block, restart with the pinned input procedure in
[Reviewing without a handoff](reaching-the-prs-branch.md#reviewing-without-a-handoff).
The chat-only path ends at the report and skips status, stamp and review
publication.

## Review publication

In default PR mode, run `publish` before the initial stamp and status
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

Explicit post mode keeps its step-8 stamp and guarded step-12 review. Local
and read-only runs skip publication.

## Push and recovery

Run `fix` before the first edit. The guard uses the configured upstream
when it targets the same branch. Without an upstream, it requires a unique
eligible GitHub push remote or an explicit `--remote`. In PR mode the
remote must address the PR head repository, including for a fork. The guard
checks the push repository's live default branch. A detached HEAD, unknown
default, default-branch target or mismatched upstream blocks edits, staging
and push. On a default-branch block, ask the attended user to move the fixes
to a feature branch. Unattended runs log the block and stop.

Save the JSON following the successful `PRCHECK:` prefix. It contains
`remote`, `repo`, `ref` and the current `head`. Pass the saved remote to
later `fix` and `push` checks. In local mode, run the same script with
`--mode local`. On later calls pass the saved `--repo`, `--branch` (the
saved ref without `refs/heads/`), `--head` and `--remote`.

Commit the approved fixes as a single commit directly on the saved SHA.
The push guard checks the exact fix commit and its parent. In PR mode it
also requires a clean checkout and rechecks live PR identity. Use the checked target
and keep the normal approval for the push. In PR mode the explicit lease
refuses a concurrent remote edit, including a rewind or deletion.

```bash
git push --no-follow-tags --force-with-lease='<ref>:<reviewed-sha>' -- '<remote>' '<fix-sha>:<ref>'
```

In local mode use a normal fast-forward push with the explicit target.

```bash
git push --no-follow-tags -- '<remote>' '<fix-sha>:<ref>'
```

If the push guard reports `merged` for the verified local fix commit, go to
follow-up recovery. After a successful push, run `base-target` before checking
whether a merge raced it. Pass the base branch saved in step 3. This guard
checks the live PR's base branch and resolves the single fetch remote that
addresses the PR's repository. Use its `base-remote` output even when the
head push remote is different. If no unique base remote exists, or the guard
otherwise blocks, stop and report the local fix commit.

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
