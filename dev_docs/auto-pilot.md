# Auto-pilot mode — design decisions

Auto-pilot advances a whole task graph unattended. This doc is the durable
**why** — the cross-cutting decisions made while building it, and a map to where
the mechanics live. It is deliberately not an "architecture" restatement: the
skills and their references below are authoritative for _how_ things work, and
this doc never duplicates their formats (which would only drift out of sync).

## The two skills

- **`/deliver-task`** — the per-task lifecycle primitive: claim → implement →
  open PR → co-review → iterate → hand off. Useful standalone, interactively; it
  is also the per-task unit `/auto-pilot` calls.
- **`/auto-pilot`** — interactive **launch** (a fail-closed pre-flight, then
  spawn a detached orchestrator) → unattended **run** loop (walk the graph,
  `/deliver-task` per task, within budget bounds) → **`--resume`** (reconcile a
  crashed or paused run against git + the tracker, then re-enter the loop).

## Where the mechanics live

| Concern                                                                      | Authoritative source                                                                                  |
| ---------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Per-task lifecycle                                                           | [`skills/deliver-task/SKILL.md`](../skills/deliver-task/SKILL.md)                                     |
| Launch / run / resume phases                                                 | [`skills/auto-pilot/SKILL.md`](../skills/auto-pilot/SKILL.md)                                         |
| Run-state formats, the seven phases, write order, crash-reconciliation table | [`skills/auto-pilot/references/run-state.md`](../skills/auto-pilot/references/run-state.md)           |
| Work-source adapter interface (the eight verbs)                              | [`skills/auto-pilot/references/adapters.md`](../skills/auto-pilot/references/adapters.md)             |
| Orchestrator spawn mechanics + sandbox profile                               | [`skills/auto-pilot/references/launch-runtime.md`](../skills/auto-pilot/references/launch-runtime.md) |
| Budget bounds (rate window, pause/relaunch, circuit breaker)                 | [`skills/auto-pilot/references/run-budget.md`](../skills/auto-pilot/references/run-budget.md)         |

## Decisions (locked)

The rationale a future dev can't reconstruct from any single file — including the
things deliberately _not_ built.

- **Compose, never duplicate.** `/deliver-task` and `/auto-pilot` are
  compositions over existing, battle-tested skills and handler protocols, not a
  fork of their logic: claim reuses each handler's own claim protocol, implement
  reuses `select-coder` + `orchestrate-coders`, review reuses `/co-review`. Where
  an existing skill almost fit, it was tweaked (e.g. co-review gained a
  `--non-interactive` mode) rather than re-implemented in auto-pilot prose. This
  is the load-bearing constraint on every future change: solve a new need by
  extending an existing skill, not by restating its behavior here.
- **Hand-off ≠ done.** `/deliver-task` and every adapter's `set_needs_review`
  stop at `needs_review`; nothing in-run merges a PR or completes a tracker item.
  Completion is merge-verified later, by `/sweep-for-complete`, with a human's PR
  approval in between. This keeps an unattended run from ever declaring victory
  on unreviewed code.
- **Stacked-PR freeze rule.** Once a task hands off, its PR is frozen: late
  findings are logged for the run report, never applied mid-run. This is what
  lets a chained child branch from a guaranteed-stable parent tip — the run loop
  compares the parent's live tip against the child's recorded frozen-tip SHA and
  parks the child if they've diverged.
- **Sandboxed yolo.** The orchestrator runs `bypassPermissions` — no per-action
  prompts — but only inside a two-layer sandbox (OS-level filesystem/process
  confinement, plus a host network egress allowlist narrowed at launch to the
  tools this run actually uses). The jail, not a human, is what bounds it.
- **Claim stays per-handler, not centralized.** Each adapter's `claim` verb
  delegates to its own handler's claim protocol (Linear's token-comment election,
  repo-pr's claim-PR markers) rather than a shared claim skill. Only two verbs
  reference claim logic today, so abstracting it now would guess at a shape a
  third caller might not fit — the rule of three: don't extract a shared
  abstraction until a third consumer shows up. A future shared claim skill, once
  a third claim-referencing verb exists, is tracked as PRE-467.
- **A gh-issue source is a milestone or a label query, and it only narrows.**
  A milestone is the gh-issue handler's grouping container, the one `/push-plan`
  pushes a plan into, so it is the natural run boundary. A label query covers
  work no milestone groups. Either one is ANDed into the handler's own candidate
  query, never replacing its `status:2_ready` + `auto:eligible` terms, so a human
  withholds an issue from a run exactly as from `/do-tasks`. A milestone is
  recorded by number, not title, so renaming it does not break a resume.
- **The gh-issue claim is the ref lock, not the comment election.** `/do-tasks`'s
  batch dispatch uses the comment election because a crashed unattended session
  has no release it can be relied on to reach. An auto-pilot run differs: one
  serialized orchestrator claims, so there is no race to elect over, and a crashed
  run that is resumed reconciles its own claim through `--resume`'s G1 row. A
  crashed run nobody resumes still strands the ref. `/sweep-stale-claims` releases
  it if no commits were pushed to it, and reports it for a human if there were.
- **Every handler keeps its PR draft until hand-off.** This prevents CI and
  ready-only review bots from running on review-fix pushes. At hand-off, the
  handler marks the PR ready first and then writes its review signal. On gh-issue,
  this prevents `gh-issue-pr-sync.yml` from setting `status:4_needs_review`
  before co-review completes. A readiness failure parks an auto-pilot task and
  leaves the tracker at `started`.
- **The less-Claude profile rides the existing loop (CAO, PRs #224–#228).** To
  spend less Claude quota, a run can send each task's implementation to a CAO
  worker (Codex or Antigravity through `scripts/cao-coder.sh`) and turn
  co-review down. That is a run profile, not a second delivery loop: the CAO
  wrapper is an ordinary `orchestrate-coders` custom coder, `/deliver-task`
  keeps its delivery flow and gains only an opt-in `--run-state` reserve gate
  and the less-claude coder routing, a flat task list is a plan directory with no `is_blocked_by` edges
  read by the existing plan adapter, and pause and resume are the existing
  rate-window machinery. A dedicated `cao-run` loop that bypassed
  `/deliver-task` was rejected: implementation is offloaded either way and
  co-review is already a knob, so that loop would save only the claim, PR and
  hand-off bookkeeping while duplicating the delivery and recovery logic.
  Revisit only if the per-task usage deltas show the profile missing its
  target. The orchestrator still judges every worker's diff, because nothing
  else tells a real success from a stalled or empty worker. Treat the diff as
  the result and `cao-run`'s own exit and stderr as advisory: in the live smoke
  test it reported `Timed out after 300s waiting for terminal` on a task that
  had succeeded, and a trivial task took over five minutes, so a per-task
  timeout has to be sized well above that.

## Out of scope (v1)

Merging or tracker-completing anything unattended; `--budget` dollar/token caps
(rate-window discipline + per-task bounds only); a jira adapter (linear, plan and
gh-issue only); reopening a frozen PR in-run; continuation across multiple
`--until` windows beyond `--resume`.
