---
created: 2026-12-12
status: accepted
convention: ../../skills/deliver-task/references/recheck-dependents.md
---

# `/deliver-task` re-checks dependents where its completion lands

## Context

A `repo-pr` completion is the deletion of the task file, which merges with the PR, and a promotion is an edit to another
task file. On the tracker handlers the completion is a tracker write after the lander merges.
[PR #1500](https://github.com/bestdan/workflow-skills/pull/1500) added the re-check to `/deliver-task`.

## Decision

On `repo-pr` the re-check runs on the task branch, before co-review. It removes the task file if still present, runs
`after=<slug>`, commits only the files it touched as `chore(tasks): promote dependents of <slug>`, and pushes. The
promotions then land if and only if the task does, and co-review reads them on the head that is handed off. Run after
the merge, the edits would sit uncommitted in a worktree whose branch has merged. A later bail restores the task file
first.

On the tracker handlers it runs only when the lander merged, as step 2 of `/complete-task` after the completion write,
and is skipped when that write fails. That order closes a race: a tracker's own close can lag the merge, and a read that
loses it holds every dependent. A hold, a skipped lander or `AGENT_LAND` off means no merge and no re-check.

Neither is fatal. A failed re-check is noted in the hand-off summary and the next full promote run scores the
dependents. The path that writes a completion owns its re-check: a task `/deliver-task` completed has left the started
state, so `/sweep-for-complete` never selects it.

## Consequences

- Good, because a `repo-pr` promotion cannot be lost or land without its task.
- Bad, because the task PR's diff carries frontmatter edits to other task files, and another promoter editing the same
  dependent surfaces as an ordinary merge conflict, resolved by rebasing.
- Bad, because an owner merging by hand has no plugin step after it; the nightly run and the next full promote catch
  those.

## Revisit when

- The task PR's merge tier changes for `dev_docs/tasks/`, since the promotions ride in that PR.

## Confirmation

None automated: this is prose in a skill reference.

## Alternatives

- **Re-check after the merge on `repo-pr`:** rejected, because the edits cannot land.
- **Re-check just before marking the PR ready:** rejected, because co-review would then review a head that is not the
  handed-off one.
