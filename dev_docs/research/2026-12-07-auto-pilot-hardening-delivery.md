---
created: 2026-12-07
question: "Which detached-run finding did each rule in auto-pilot-hardening.md answer, and which hardening task and PR shipped it?"
---

# Auto-pilot hardening: findings, tasks and PRs (July 2026)

**Every rule in [`auto-pilot-hardening.md`](../auto-pilot-hardening.md) but
one came from the first fully detached auto-pilot run (the exception came from
the earlier attended dry run), and eight hardening tasks shipped most of them as
PRs #169–#170 and #172–#177, all merged into `main`.** That run succeeded only after
three fatal spawn bugs were hand-patched at launch and five judgment calls were
made live; its ranked findings are
[`2026-07-10-autopilot-detached-run-1-findings.md`](2026-07-10-autopilot-detached-run-1-findings.md),
and a `#N` below is a finding number in that record, not a GitHub number.

Until 2026-12-07 this mapping lived inline in the convention doc, as `(#N)` and
`(task_N / PR #NNN)` annotations and a "Status of the work" section. It moved
here so the convention doc carries only the rules.

## Method

Read from the convention doc as of `d89aff76`, before the move. The task and PR
pairings are the doc's own; they were not re-derived from GitHub.

## Rule → finding → delivery

| Rule in the convention doc                                        | Finding(s) | Task / PR               |
| ----------------------------------------------------------------- | ---------- | ----------------------- |
| `--verbose` is mandatory with `--output-format stream-json`       | #1         | task_1 / #169           |
| PATH must be injected into the `launchd` job                      | #2         | task_1 / #169           |
| Exec breadth is coarse on purpose (`--exec-dir`, `--toolchain`)   | #3         | task_2 / #170           |
| The run's definition of done cannot pass inside the jail (broker) | #4, #6     | task_4 / #172           |
| Credential stores cannot be read-only (`--cred-ro`)               | #5         | task_3 / #177           |
| Pre-flight: one read-only, fail-closed call                       | #7, #10    | task_5 / #173           |
| The ordering inside `launch` is the safety property               | #8         | task_1 / #169           |
| No reservation `task-claim` PR for a single-orchestrator plan run | #12        | task_6 / #174           |
| Scaffolding deletion is run-level teardown, not a graph task      | #13        | task_6 / #174           |
| Merge bottom-up, in dependency order                              | #14        | task_6 / #174           |
| Cross-cutting findings get a tracked task (`--add-task-host`)     | #15, #16   | task_7 / #175           |
| The done-sentinel is written before bootout; `status --label`     | #17        | task_8 / #176           |
| Neutralize incompatible Stop hooks in the detached launch         | #18        | (no task named)         |
| HEAD discipline: the run worktree never changes branches          | #23        | (no task named)         |
| The code PR carries only code                                     | —          | task_6 / #174 (dry run) |

The last row came from the earlier attended dry run,
[`2026-07-09-autopilot-dry-run.md`](2026-07-09-autopilot-dry-run.md), not from
the detached run's findings.

## How the tasks landed

- task_1: `write-launch` `--verbose` + PATH propagation and the atomic `launch`
  (PR #169)
- task_2: `render-profile` `--exec-dir` / `--toolchain` (PR #170)
- task_3: `render-profile --cred-ro` write-scopes (PR #177)
- task_4: the verify broker (PR #172)
- task_5: `scripts/preflight.sh` (PR #173)
- task_6: the adapter and SKILL corrections (PR #174)
- task_7: the cross-cutting follow-up routing and `--add-task-host` (PR #175)
- task_8: `status --label` plus the done-sentinel (PR #176)
- task_9: graduating the design into `dev_docs/auto-pilot-hardening.md`

Every hardening task shipped under the degradation protocol the convention doc
describes, because the broker did not exist yet: in-jail content gates, with
each PR body flagging that `scripts/check.sh` must be re-run outside the jail
before merge.

The tasks landed independently. The one chain among them, task_4 on task_1,
dissolved when task_1 merged and GitHub retargeted #172 onto `main`, so the
bottom-up merge rule had no live chain left to constrain.
