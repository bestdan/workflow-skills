# Reaching the PR's branch

Two questions the default disposition has to answer before it spends anything on
reviewers. `co-review-round.py prepare` acts on both, and so do
the [written steps](written-steps.md#the-pre-flights); this file holds the reasoning.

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

After a handoff, re-run the pre-flights with `--after-route` to confirm `ok`.
The re-run catches a harness without the hook, where `EnterWorktree` with
`name` cuts a new branch rather than attaching this one. If the session
cannot reach the PR checkout, use the fallback from the session's actual root.

## Reviewing without a handoff

With `--no-handoff`, `coreview-preflight.sh` still checks whether the PR
branch is checked out at the session root. If it is elsewhere, absent or
unverified, `action=review-read-only` skips fetching branches for checkout,
worktree creation, branch switching, and the checkout's freshness and
conflict checks. Continue in the same session, even if a PR worktree exists.
Using a per-command `cd`, `workdir` or `git -C` does not move the session root.

The fallback is attended-only. Under `--non-interactive`, the same case is a
`hard-error` with `reason=no-handoff`, as a missing route was before the
fallback existed. A read-only review applies no fix and posts no stamp or
`co-review` status, so an unattended caller would read a finished run as a
review that never reached the PR. Ending the run lets `/deliver-task` park the
task as `co-review unavailable` instead.

`co-review-round.py prepare` runs this fallback itself, and answers with
`mode: read-only`. Then `files` holds the PR's files, `capture` the folder with
`capture.json`, and the round ends after `record`. The two parts below are the same
work by hand, except that the last item says how every such review is reported.

### Pin the review inputs (step 3)

Use the full `baseRefOid` and `headRefOid` from the PR metadata. Fetch the
GitHub compare diff by those two IDs. Use the run's `<RAW>` path from
[generated files](generated-files.md) and a private scratch directory.

```bash
gh api -H 'Accept: application/vnd.github.diff' 'repos/<owner>/<name>/compare/<baseRefOid>...<headRefOid>' > "<RAW>"
```

If that call fails, report the error without reviewing unpinned bytes. A
successful empty diff has no changes to review. For file context, check that
the pinned commit exists with `git --no-replace-objects cat-file -e '<headRefOid>^{commit}'`.
If absent, fetch the exact head into the object store without updating a
branch or checking anything out. Use the fetch URL of an existing remote
for the PR repository if one matches `<owner>/<name>`. Otherwise use
`https://github.com/<owner>/<name>.git`.

```bash
git fetch --no-tags --no-write-fetch-head '<PR-repo-fetch-url>' '<headRefOid>'
```

Capture the diff and tracked files at that commit using the existing snapshot
helper. The `path` in its JSON receipt contains `raw.diff`, `capture.json`
and `files/`. If capture fails, report the error and stop the review.

```bash
GIT_NO_REPLACE_OBJECTS=1 python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-snapshot.py" --store "<scratch>" capture --mode pr --head '<headRefOid>' --raw-diff "<RAW>"
```

### Reconcile and report in chat (steps 4–9)

- Feed the capture's `raw.diff` to scope scoring, generated-file filtering
  and both review passes. Omit `--root` for scoring and filtering, as in
  `--post`. Use the capture's `files/` for the main review's and reconciler's
  file context, including project conventions, and `capture.json` for links
  and other skipped paths. Step 8 still fingerprints the invoking checkout
  to detect accidental edits. Keep that data out of the review itself.
- Reuse the configured built-in reviewers. If configuration is absent, use
  the unattended default in step 4 without prompting or writing config.
  Skip any custom reviewer without explicit approval.
  Reconcile the normal sources and verify any older comment still applies at
  the pinned head before endorsing it.
- Show the PR and reviewed head, every reconciled finding, suggested fixes
  and checks. Label high and medium fixes and checkout-dependent validation
  as deferred. If either list is empty, say so. Record locally as usual.
  End before the fix, verification, commit, push or landing steps and skip
  GitHub status and stamp writes. Posting a GitHub review requires the
  explicit `--post` disposition.
