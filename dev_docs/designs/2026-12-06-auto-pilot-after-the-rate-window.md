---
created: 2026-12-06
status: proposed
tracks: https://github.com/bestdan/workflow-skills/milestone/24
---

# Auto-pilot after the rate window: one confirmed launch, one Linux runner

Claude plans no longer have a 5-hour usage window, and auto-pilot is built
around one. This design removes that machinery. It also changes what a launch
does: pre-flight shows the owner the run's scope and an estimate, the owner
confirms once, and the run honors that confirmation instead of re-applying
policy gates on its own. Auto-pilot narrows to one source, GitHub milestones and
label queries, and one host, lindev under nono and systemd. Everything else is
deleted: the plan-directory source, the Linear source, the `less-claude`
profile and the macOS launcher. About 2,800 lines go with the rate window and
several thousand more with the cut features. Auto-pilot stays in this repo;
`aiutopilot` is no longer its successor.

The decisions below are the owner's, from 2026-12-06, except where a section is
marked as a recommendation.

## Why now

- **The window is gone.** The run budget pauses a run when the 5-hour window is
  nearly used and relaunches it after the reset
  ([`run-budget.md`](../../skills/auto-pilot/references/run-budget.md),
  "Rate-window check" and "Near-cap → pause + relaunch past reset"). That
  machinery now guards nothing. It is also a breakage risk:
  `scripts/claude-usage.sh` exits 1 when the usage response has no `session`
  limit, which would make every reserve-gate call fail as unreadable.
- **The Nov 30 run claimed nothing.** `/auto-pilot 23 --until now+12h` passed
  pre-flight, then exited on its first iteration because 10 unrelated PRs were
  waiting for review against a limit of 8. Other policy gates narrowed its scope
  without saying so. Launch took about 45 minutes of hand assembly.
  [#1595](https://github.com/bestdan/workflow-skills/issues/1595) has the
  gate-by-gate account.
- **A plan directory lost the plan for this work.** This milestone was created
  from `dev_docs/tasks/update_autopilot_plan/`, which no machine still has.
  Plan files are untracked since #1720, so a plan directory is state that one
  checkout holds and a cleanup or a restart can lose.
- **`aiutopilot` stalled.** `spawn-orchestrator.sh`'s header calls the script
  retired in favor of `aiutopilot`. That repo has not been pushed since
  2026-09-03, while the Linux jail, the systemd launcher and the run clone all
  landed here in November.

## The workflow

This is the loop the owner wants, from a T3 or Rex session on lindev:

1. **Launch** with `/auto-pilot <milestone | label:…>`. The owner is attached
   for the whole launch.
2. **Read the pre-flight report.** It lists every issue in the source as taken,
   stacked, blocked, oversized or unscored, each with the command that fixes
   it. It shows every soft gate that would trip. It gives an estimate of the
   run's duration and usage.
3. **Confirm once,** choosing `--until` from the estimate. The confirmation
   overrides the soft gates for the rest of the run, and `RUN.md` records it.
4. **The run works the milestone** while the owner does other things. It takes
   each issue through `/deliver-task`, and a chain of blocked issues is stacked
   within the same run.
5. **Each task stops at hand-off.** The PR is open, co-reviewed and marked
   ready. A PR the merge-tier script rates `auto` lands while the repo's
   `AGENT_LAND` is on; the owner merges the rest. This is today's rule
   ([graduated merge autonomy](2026-10-03-graduated-merge-autonomy.md)), kept
   unchanged.
6. **If something goes wrong, the run stops and says so.** A crash, a reboot or
   a rate-limit response ends the run with an alarm. The owner runs
   `/auto-pilot --resume` when ready. Nothing relaunches on its own after a
   failure.

## Launch

### One scripted call

Launch steps 1–7 in
[`launch-preflight.md`](../../skills/auto-pilot/references/launch-preflight.md)
become one script call that takes the source and `--until`. It renders the
profile, the settings, the orchestrator prompt and the verify broker, then loads
them. Today the launcher writes the prompt from scratch and runs `detach` by
hand. This fixes the friction items in #1595 along the way:

- the hanging sandboxed `git fetch` in `run-clone`;
- the `--tmpdir` mismatch between `launch` and `render-profile`;
- `--agy-host` being required when agy is only a reviewer.

The same script normalizes the source, as the
[Dec 5 audit](../research/2026-12-05-prose-audit/references/area-reports/auto-pilot.md)
proposed for `auto-pilot-source.py`. With one source kind left, that is a
milestone number or title, or a label query, resolved on `gh-issue.repo`.

### The scope report

Pre-flight runs every soft gate at launch and prints the result before
spawning. Nothing narrows the scope silently. For each issue in the source:

| State     | Meaning                                 | Fix printed            |
| --------- | --------------------------------------- | ---------------------- |
| taken     | ready, and the run will claim it        | —                      |
| stacked   | blocked only by issues this run takes   | —                      |
| blocked   | blocked by an issue outside the run     | the blocker's link     |
| oversized | `est:` at or above the ceiling          | `/break-down-task <n>` |
| unscored  | not yet promoted (`status:0_untriaged`) | `/promote-tasks`       |

The gates split into two kinds, written down in one place under
`skills/auto-pilot/`:

- **Hard gates** block the launch and cannot be overridden: auth, the jail, the
  deadline, and the circuit breaker.
- **Soft gates** are reported, and the owner's one confirmation overrides them
  for the whole run: the review-queue limit, the WIP limit, the estimate
  ceiling, and unscored or blocked candidates. `RUN.md` records the override,
  and the run loop reads it instead of re-applying the gate.

### The estimate

With no window to budget against, the run's limits are set in the pre-flight
conversation instead of enforced from a usage percentage. The launcher prints:

- the number of taken and stacked issues, and their summed `est:` points;
- a projected duration, from those points and the co-review latency that
  `min-task-budget.sh` already reads;
- the account's current weekly usage, when it can be read.

The owner picks `--until` from that. The estimate informs the decision; nothing
at run time enforces it.

## The run

### Limits

| Limit                            | Fate                                                    |
| -------------------------------- | ------------------------------------------------------- |
| `--until` and the outer watchdog | keep                                                    |
| per-task 45-minute ceiling       | keep                                                    |
| one retry, then park             | keep                                                    |
| circuit breaker                  | keep                                                    |
| paid-agent dispatch cap          | keep                                                    |
| pre-invoke reserve (`--reserve`) | **remove**                                              |
| near-cap pause and relaunch      | **remove**                                              |
| spend hard-stop                  | **remove**: described in prose, never built             |
| rate-limit (429) response        | **stop the run** with its own alarm wording (see below) |

A rate-limit response is classified as retryable today. After three wakes with
no progress, the run halts with the no-progress alarm, which tells the owner to
re-authenticate. That advice is wrong for a usage cap. The run should instead
stop on the first rate-limit exit, with an alarm that names the cap. A weekly
cap is not modelled, and no weekly pause is built: a wait of days should end the
run.

### Stacking a chain

When issue B is blocked only by issue A and the run takes both, the run hands
off A and then starts B on A's branch with a stacked PR. The linear adapter's
`--stack-in-set` already does this, and the restack machinery exists. The
gh-issue adapter gains it. A blocker outside the run still makes B `blocked` in
the scope report.

### After a crash or reboot

The run waits for the owner. The supervisor's systemd timer relaunches the
orchestrator only after a clean `continuing` exit, which means work remains and
the context is exhausted. After a crash, a kill or a reboot there is no clean
exit reason. The supervisor gate then halts the run as `systemic` and raises the
alarm instead of relaunching. `/auto-pilot --resume` reconciles the run state on
the `auto-pilot/*` branch against GitHub and continues.

The resume order (locate the run, the stale-orchestrator guard, clear the alarm,
clear the exit state, then the doctor) moves into one `resume-prelude`
subcommand, as the audit proposed. Today only prose enforces that order.

## What gets removed

### The rate window

About 2,800 lines, counted on 2026-12-06 with `rg` for the window's
identifiers and their callers.

- **`spawn-orchestrator.sh`, about 680 lines:**
  - the reserve gate (`reserve_gate` and its helpers);
  - the `paused` exit reason;
  - the pause-exempt ledger and `_pause_exempt`;
  - the `paused_until` half of `supervisor_gate`;
  - the status report's "rate window" section;
  - `--pause-exempt-max` and `--report-usage-bin`.

  `_parse_iso8601_utc`, the `--until` guard and the terminal-status teardown
  stay.
- **Scripts:**
  - `claude-auto-resume.sh`, the `car` wrapper, with its doc and README section;
  - the `--session-*` modes of `claude-usage.sh`. Its default JSON read stays
    only if the estimate uses weekly usage (see the open questions).
- **Tests, about 1,250 lines:**
  - whole files: `test-spawn-orchestrator-reserve.sh`,
    `test/auto-pilot-reserve.bats`, `test/claude-auto-resume.bats`, and most of
    `test/claude-usage.bats`;
  - the window cases inside the exit-contract, supervisor, profile,
    status-report, alarm and doctor suites.
- **Prose, about 490 lines:**
  - the rate-window, reserve and pause sections of `run-budget.md`;
  - the `paused_until`, `reserve` and `usage_*` fields in `run-state.md`;
  - `deliver-task`'s reserve-gate section and its three call sites;
  - `--reserve` in the command and in `SKILL.md`.

`status: paused` survives only as the stopped-needs-resume marker for deadline
stops.

### The cut features

| Feature               | Why it goes                                                                                    | What it takes with it                                                                                                                                                                                                                              |
| --------------------- | ---------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Plan-directory source | Plan files are untracked, so a restart or a cleanup loses the run's source                     | `references/adapters/plan.md`, the plan branch of source detection, the scaffolding teardown                                                                                                                                                       |
| Linear source         | gh-issue replaced Linear in August                                                             | `references/adapters/linear.md` and the Linear branches in launch and resume. `/do-tasks`' Linear handler stays                                                                                                                                    |
| `less-claude` profile | Never used                                                                                     | the profile, its `RUN.md` settings, `preflight.sh --scout-run-md`, `test/auto-pilot-less-claude.bats`. The CAO coder backend stays: `select-coder`, `orchestrate-coders` and `deliver-task` still offer it, and removing it is a separate decision |
| macOS launcher        | nono on Linux replaced it; its own header says it is retired and that its egress is unfiltered | `render-profile`, `check-profile`, `orchestrator.sb.tmpl`, `orchestrator.plist.tmpl`, the launchd verify broker, and the Seatbelt sections of `launch-runtime.md`                                                                                  |
| Crash relaunch        | The owner resumes by hand                                                                      | the supervisor's retry path for unclean exits. The fatal-auth and no-progress halts stay, since they now produce the same stop and alarm                                                                                                           |
| The `RETIRED` header  | auto-pilot stays here                                                                          | the header of `spawn-orchestrator.sh`. It is rewritten to say what the script is                                                                                                                                                                   |

The plan will measure each of these when it is written.

### Prose that only restates code

Separately from the features, the Dec 5 audit found about half of auto-pilot's
254 KB of runtime prose restating script internals or telling incident history.
Most of it is in `launch-runtime.md`, `run-state.md`'s doctor section and
`run-budget.md`'s supervisor and alarm sections. Removing the features above
deletes much of it. What survives gets the audit's treatment: move the rationale
to `dev_docs/auto-pilot-hardening.md`, and replace re-descriptions with a
pointer to the subcommand.

## What stays

- The nono jail and the systemd timer on lindev.
- The run clone, the verify broker on its systemd timer, and the jailed
  `claude -p` orchestrator.
- Run state on the `auto-pilot/*` branch: `RUN.md`, `STATUS.md` and the
  heartbeat.
- The exit contract, minus `paused`.
- The doctor, the restack, and the alarms, including the GitHub-comment alarm on
  a headless host.
- `/deliver-task` as the per-task unit, and the hand-off and merge-tier rules.

## Open questions

### Where the orchestrator runs (recommendation)

The owner was unsure. There are two candidates:

- **Its own systemd service (recommended).** This is today's model: a jailed
  `claude -p` on lindev, separate from the T3 and Rex servers.
  - It is built and tested, and restarting T3 or Rex leaves it running.
  - The jail is the only confinement an unattended `claude -p` has, and the
    owner is not watching it.
  - The owner reads `STATUS.md` and the alarms to follow it.
- **A T3 thread.** The orchestrator would be a T3 thread that hands each issue
  to a worker through `delegate_task`.
  - The owner could watch and steer it in T3.
  - It would run without the nono jail, under whatever sandbox T3 gives the
    thread.
  - A restart of the T3 server stops it.
  - It would rebuild what the systemd service already does, on a harness this
    repo does not control.

The recommendation is to keep the systemd service for this milestone. The
attended half of the loop (launch, the scope report, confirmation, resume)
already runs in whatever session the owner launches from, T3 included. A T3
orchestrator can be designed later, if watching a run live turns out to matter.

### Other questions

- **Does the estimate read weekly usage?** If it does, `claude-usage.sh` keeps
  its default JSON read, and its `--session-*` modes go. If it does not, the
  script goes entirely.
- **Does a rate-limit stop need to tell a weekly cap from transient
  throttling?** The proposal stops on either. That is cheap to change if
  transient 429s turn out to end runs that would have recovered.

## Delivery order

The plan should follow this order, so that each PR stays reviewable:

1. **Deletions with no behavior change for a gh-issue run:** the macOS
   launcher, the plan and Linear sources, `less-claude`, and the
   `RETIRED` header.
2. **The rate window:** the reserve, the pause, `car`, and the claude-usage
   session modes, plus the rate-limit alarm wording.
3. **Crash stops instead of relaunching,** and the `resume-prelude`
   subcommand.
4. **The one-call launch** and source normalization.
5. **The scope report,** the hard/soft gate split and the recorded override
   (#1595 items 1–3), with the estimate.
6. **Stacking a chain** in a gh-issue run (#1595 item 4).
7. **The acceptance run:** `/auto-pilot <milestone> --until <t>` from
   pre-flight to hand-off on a real milestone with a chain, with no
   hand-written profile, settings, prompt or broker.

Steps 1 and 2 are mostly deletion and can go first in either order. Steps 4–6
depend on step 1, because the narrower source set is what makes the launch
script small.
