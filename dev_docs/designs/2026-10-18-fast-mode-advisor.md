---
created: 2026-10-18
status: proposed
---

# Fast-mode advisor for hand-run task stacks

This design covers suggestions in sessions the owner runs by hand. A later
design covers dispatched work — `select-coder` launching `claude -p` workers
in fast mode — and reuses this design's rule script.

## Intent

The owner hand-runs stacks of small PRs that must ship together. While a task
that others wait on is in flight, the rest of the stack — and the owner — sit
idle. Claude Code's fast mode (Opus at 2× price, up to ~2.5× output speed)
shortens that wait, but on a Max plan it is billed entirely from usage credits,
never from plan limits ([fast-mode docs](https://code.claude.com/docs/en/fast-mode)),
so leaving it on all the time costs roughly $3,000 a month at the owner's
current volume. The advisor tells the owner, at the moment a task starts,
whether this task is one where paying 2× buys back blocked time — and reminds
them to turn it off when it no longer is.

## Goals

- At task start, one line: suggest `/fast` (with a rough extra-cost range) when
  the task qualifies; say nothing when it doesn't. One line means at most 120
  characters, for example: "↯ #694 frees #693, ≥2 wait on it — if fast mode
  is off, `/fast on` (Opus): ≈$3–9 extra + ≈$1.60 to turn on now."
- When fast mode is on and the work moves to a task that doesn't qualify, one
  line suggesting the owner turn it off.
- Work for the two places the owner keeps stack order: the **gh-issue** handler
  (native `blocked_by` edges, `est:<n>` labels) and **plan-with-docs** task files
  (`is_blocked_by`, `size` frontmatter).

## Non-goals

- Turning fast mode on or off. Claude never does this; the owner types `/fast`.
  The documented switches are `/fast`, the `fastMode` key in the user
  `settings.json`, and `--settings '{"fastMode": true}'` at launch. None of
  them is reachable from inside a running interactive session. The sandbox
  denies writes to `settings.json`, and an agent enabling a 2× spend on itself
  is the thing that deny exists to prevent.
- Linear and Jira. Their dependency data exists; the owner doesn't keep stacks
  there. Easy to add later behind the same rule.
- Dispatched workers, `select-coder`, `orchestrate-coders`, `auto-pilot` — the
  later design. Input for it: the TypeScript Agent SDK's
  `applyFlagSettings({ fastMode: true })` switches a running session on its
  next turn and reports `fast_mode_state` (streaming-input mode only; the
  Python SDK has no equivalent), so one long-lived worker could be switched
  per task instead of launching a fresh `claude -p` for each
  ([SDK docs](https://code.claude.com/docs/en/agent-sdk/typescript)).
- The late-night "don't lose context before shipping" case. Fast mode is paid
  from usage credits, and late night is when the owner's spending self-control
  is lowest, so the owner chose to spend on blocking stack tasks instead.

## Anti-goals

- Nagging, from conditions 1 and 2 and from whatever rule the trial
  produces. Silence is the default there; a suggestion must be rare enough to
  mean something. Against a snapshot of this repo's graph on 2026-10-18,
  conditions 1 and 2 suggest 14 of 210 open issues. This anti-goal does not
  apply to condition 3 during its trial. There, the advisor is an instrument
  for collecting data, not a finished rule: every suggestion, followed or
  ignored, labels a turn with the speed it ran at, so a false positive costs
  some credit and returns information. It runs only on the owner's personal
  machines.
- Slowing the claim. Must not fetch the whole issue graph: a full
  `gh-issue-graph.py` run over this repo took over two minutes.
- A false sense of precision about cost. The range is labelled an estimate.

## The rule

Conditions 1 and 2 are decided and were validated against this repo's live
graph. Condition 3 is a trial whose job is to collect data; its threshold
sets how many tasks get the suggestion and is not yet a judgment of what is
worth paying for.

A task **qualifies** when either:

1. its size is 1, 2 or 3 and it is the **last open blocker** of at least one
   open task (finishing it frees that task now), or
2. its size is 1, 2 or 3 and at least **two** open tasks wait on it, directly
   or transitively, or
3. the context switches its current turn is expected to save are worth that
   turn's extra cost, at the owner's dollar value per avoided switch, at any
   size (see "Condition 3" below; runs live on the owner's personal machines
   and tuned from its own log).

Otherwise the advisor is silent. For conditions 1 and 2, size 5 or larger
(`est:` allows 5, 8 and 13), or no size at all, is silent.
Cleanup / graduate-the-design tasks count like any other: the owner reviewed
the 14 tasks the rule picks in this repo, cleanups included, and accepted all
of them.

Why condition 1 is "last open blocker" rather than "any open dependent":
siblings that all feed one join task (#687–#691 → #686 in this repo) each
block it, but speeding any one of them frees nothing. Counting any open
dependent picks 27 tasks here; the extra 13 are siblings like these.

The extra cost in every suggestion comes from the plan, not from the size:
`c · m̂`, where `c` is the measured $1.12 per model-minute (see "Condition 3
evidence") and `m̂` is the planned model time for the turn. It is shown as a
range of ×0.6 to ×1.6 around that figure, from the backtest's 44% median
error. The agent passes its plan at every task start, so conditions 1 and 2
show the same figure. With no plan, the line says "≈$1.12 per model-minute"
and gives no total.

The estimate leaves out a one-time charge: "The first time you enable fast mode
in a conversation, you pay the full fast mode uncached input token price for
the entire conversation context"
([fast-mode docs](https://code.claude.com/docs/en/fast-mode)). It doesn't
repeat when fast mode is toggled off and on again in the same conversation.
The advisor adds it to the estimate rather than advising `/clear`: when fast
mode is not already on and the status-line file gives the context size, the
line carries "+ ≈$X one-time to turn on now" (context tokens × $8/MTok on
Opus 5.5). That is about $1.60 at 200k tokens. `/clear` would only shrink the
charge — it rebuilds the cache, so the charge applies again to the new
context — and it throws away the stack context a hand-run session is built
on.

### Condition 3: switches avoided per extra dollar (trial)

Conditions 1 and 2 buy back the stack's blocked time. Condition 3 buys back
the owner's: while a task runs, the owner may look away to another window,
which costs a context switch on the way out and another on the way back. Fast
mode shortens the wait, so fewer of those happen. Condition 3 prices that.

During the trial, condition 3 is how the data gets collected. Its job is to
put fast mode on for enough turns, near enough the threshold, that the
analysis can measure `h(τ)` with fast mode actually on. Its threshold
decides how many tasks get the suggestion; it is not yet a judgment of what
fast mode is worth. Everything below is computed for one turn:

```
S(τ)             = exp(−∫ h(u) du  from 0 to τ)     (still watching at τ)
switches avoided = S(T_fast) − S(T_std)
extra cost       = c · m  (+ the one-time switch-on charge, if fast mode is off)
score            = switches avoided / extra cost
```

It qualifies when `score ≥ 1 / V`, where `V` is what the owner says one
avoided switch is worth in dollars.

- **`h(τ)` is the owner's switch rate,** in switches per minute, `τ` minutes
  into a turn. It is measured, not assumed (table below). The minutes fast
  mode removes come off the end of the turn, so they are weighed at the rate
  that applies there.
- **Why `S`, not `∫ h`.** A switch here is the owner's first look-away in a
  turn, which is why the table below is a Kaplan–Meier estimate. A turn can
  avoid at most one, and only if the owner is still watching at `T_fast`.
  Integrating `h` alone also counts turns the owner had already left. For a
  turn cut from 5 minutes to 2, `∫ h` is about 0.45 while `S(T_fast) −
  S(T_std)` is about 0.27, so the integral overstates by roughly 40%.
- **One turn, not the whole task.** `h` resets each time the owner types a
  prompt, so the score must too. The plan covers the current turn only: the
  steps up to the first point where the agent will stop and hand back to the
  owner (a question, a review, the end of the work). `m`, `t`, `T_std` and
  `T_fast` are that turn's. The task's later turns aren't scored at task
  start. Fast mode, once on, stays on for them, so they add both cost and
  savings; while `h` is nearly flat the score is a ratio that barely moves
  between turns, so the first turn's score stands in for the task's. The
  trial checks that, turn by turn.
- **Only model time speeds up.** Fast mode raises output speed by up to ~2.5×;
  tool calls, tests, builds and `gh` round-trips run at the same speed. With
  model time `m` and tool time `t`, `T_std = m + t` and `T_fast = m / 2.5 + t`.
  A task dominated by a slow test suite saves little and scores low, as it
  should.
- **`c` is fast mode's extra spend per model-minute:** $1.12, measured
  (below). Fast mode bills every token at 2×, so the extra spend on a turn
  equals what the turn costs at standard price.
- **`V` is the owner's call.** The trial starts where the score fires on
  about a third of turns and tunes it from there (see "Condition 3 trial"
  below). The break-even is roughly $15 a switch: in the stretch of a turn
  from 1 to 3 minutes, where `h` is about 0.17 a minute and about three
  quarters of turns are still watched, a model-minute costs $1.12 and saves
  0.6 minutes, which avoids about 0.6 × 0.17 × 0.75 ≈ 0.077 switches. Below
  15 seconds, and past 5 minutes, `h` is lower, so a switch avoided there
  costs more. Those figures, and the firing shares in the next bullets, were
  first computed with `∫ h`, which gave $12; the backtest must rerun them
  with `S` before the trial starts.
- **Why not a time threshold.** The first version of this condition used a
  3-minute band: qualify when the task takes over 3 minutes at standard speed
  and under 3 minutes in fast mode. The owner chose 3 minutes as a guess, and
  the data shows no cliff there or anywhere else (below). A band also gives
  estimation error its worst case, because a task near either edge flips with
  a small error. The score is smooth, and `h` is nearly flat in the range
  that matters, so a 44% error in `m` moves the score far less than it moves
  a band decision.
- **What the flat rate implies.** When `h` is constant, the score hardly
  depends on the task: both switches avoided and extra cost grow with `m`.
  What separates tasks is where the turn's end falls on `h(τ)` (late in a
  turn the rate drops), how much of the turn is tool time, and whether the
  switch-on charge still has to be paid. So condition 3 will mostly say
  either "worth it whenever you're watching" or "never", depending on `V`.
  The work laptop data bears this out: scored with `∫ h`, half of all turns
  fall between $11 and $13 per avoided switch, so `V = $10` fires on no
  turns, $12 on 31%, and $15 on 58%. Scoring with `S` scales each turn by
  the share still watching at `T_fast`, which shifts the cluster up but
  should not spread it much. That is an honest outcome, and it may mean a session-level
  choice rather than a per-task one. The trial tests it.
- **The estimate: plan, then price.** The agent writes the steps it plans
  for the current turn (each one a tool and, for Bash, the command) and the
  script prices them
  from the owner's transcripts. `t` is the sum of each command's mean recorded
  duration (the slowest call in a parallel batch). `m` is the sum of each
  step's mean model time, by the tool the step calls, plus a final-answer
  term. Means rather than medians, because the durations are right-skewed and
  a sum of medians runs about a third low.
- **Any size, attended only.** The size gate on conditions 1 and 2 keeps
  large, expensive tasks out. Condition 3's score already divides by cost,
  so a size gate would count cost twice, and dropping it widens the trial's
  sample. The log records each task's size, so the analysis can split by it.
  The prose hooks already fire only "in an attended session, and not on
  `--claim-only`": no owner watching, nothing to protect. This is not the
  late-night case under Non-goals, which paid to protect session context.
- **Measured with the rubric in place, then tuned.** Condition 3 suggests
  `/fast on` for real during the trial, on the owner's personal machines, and
  logs every decision. See the next section.

### Condition 3 trial: measure with the rubric in place

The switch rate `h(τ)` above was measured with fast mode never on. The owner
expects Claude to be slow and looks away accordingly, so a faster Claude
could lower `h` itself, beyond the minutes it saves. If that happens,
condition 3 undercounts its own benefit. The work laptop data can't show this:
fast mode is disabled there, and nothing in a standard-speed log measures a
belief about speed. So the trial runs the rubric live, on the owner's personal
machines (Max plan, fast mode available), and measures what happens.

- **Starting point:** the `V` at which the score, rerun with `S`, fires on
  about 31% of turns in the work laptop data (`V = $12` under `∫ h`). The
  owner follows the suggestion: `/fast on` when a task qualifies, and off at
  the reminder. A suggestion the owner ignores is still data.
- **What the transcripts already hold.** The analysis must line every turn
  up with how `h` was measured, so it needs each turn's start, end and
  actual speed. The transcripts supply all three. A turn starts at a prompt
  the owner typed (`origin.kind == "human"`) and ends at its last event, and
  every assistant message carries its speed in `message.usage.speed`
  (`"standard"` or `"fast"`). On lindev's transcripts on 2026-12-03, all
  96,506 values were `"standard"` and 81 were `null`. A turn whose messages
  mix speeds, because `/fast` was toggled mid-turn, is flagged as mixed
  rather than assigned to either speed. The transcripts also give each
  turn's model time and tool time.
- **What gets logged.** Only what the transcripts can't supply: which turn
  was scored, and what the advisor predicted for it. At each task start,
  the advisor appends to `/tmp/claude/fast-mode/estimates.jsonl` the session
  id, the uuid and timestamp of the prompt that began the scored turn, the
  task and its size, the planned steps, the estimates `m` and `t`, switches
  avoided, extra cost, score, `V`, and whether the task qualified. The
  analysis assigns the session's later turns to that task until the next
  entry. The status-line writer also appends each `fast_mode` change with a
  timestamp to `/tmp/claude/fast-mode/transitions.jsonl`. That log is a
  cross-check on `usage.speed`, not the main source.
- **Without randomizing, compare across the threshold.** Fast-mode tasks are
  the ones the rubric picked, so comparing them with the rest mixes the effect
  of speed with the kind of task. Because scores bunch tightly, tasks just
  above `1/V` and just below it are nearly the same kind of task, yet one
  group runs fast and the other doesn't: a regression discontinuity. The
  analysis compares `h(τ)`, reply time and switches per task for scores
  within ±15% of the threshold. Qualifying tasks where the owner stayed at
  standard speed give a second comparison.
- **The belief effect, separately.** Compare `h(τ)` on standard-speed turns
  before the trial and during it. If knowing fast mode is often on changes
  how the owner waits even at standard speed, it shows up there. Compare
  `h(τ)` on fast-mode turns against the pre-trial curve as well: that is the
  quantity condition 3 needs.
- **Tuning.** After two to three weeks, `scripts/fast-advice-backtest.py
  --score-trial` re-fits `h` from the fast-mode turns, recomputes switches
  avoided per extra dollar, and reports what each value of `V` would have
  cost and saved. The owner picks the new `V`. The trial ends when a change
  of `V` no longer moves the spend or the switch count much. If the scores
  stay bunched and the measured gain is uniform, condition 3 becomes a
  session-level recommendation ("fast mode is worth it whenever you're
  watching") and the per-task estimate is dropped.
- **Spend guard.** The trial spends from usage credits. The extra spend is $1.12 per model-minute on the tasks that qualify, so it scales with the share of model-minutes they hold, not the share of tasks. The weekly `--score-trial` report
  shows the spend to date so the owner can stop early.

### Condition 3 evidence (2026-12-03)

All figures come from the owner's transcripts on the work laptop over 28 days.
The data sees only switches between Claude sessions on that machine; Slack,
the browser and other machines are invisible, so the true `h` is higher and
the break-even lower. Every turn ran at standard speed, so `h` is the rate
when the owner expects Claude to be slow (see the trial section). A turn runs from a prompt the owner typed
(`origin.kind == "human"`) to its last event. Subagent work is excluded, and
so are turns with a silent gap over 10 minutes (permission prompts, hangs).

**The switch rate, `h(τ)`.** A switch is the first prompt the owner types into
a different session while a turn runs. These are Kaplan–Meier estimates,
censored at the end of each turn. The rows are the 706 turns where the owner
had not typed elsewhere in the previous 5 minutes; all 1,582 turns show the
same shape.

| Minutes into the turn | Switches per minute | Still watching |
| --------------------- | ------------------: | -------------: |
| 0–0.25                |                0.05 |            99% |
| 0.25–1                |           0.11–0.21 |            88% |
| 1–3                   |           0.09–0.21 |            67% |
| 3–5                   |           0.10–0.12 |            55% |
| 5–10                  |                0.07 |            41% |

The rate is flat at 0.1–0.2 a minute from 15 seconds to about 5 minutes and
drops after that, probably because long turns are the ones the owner meant
to leave running. Nothing happens at 3 minutes. Reply time shows one break:
after turns under 45 seconds the owner replies within a minute 25–38% of the
time, and after longer turns 10–15% of the time. Each band holds 60–120
turns, so the 45-second figure is approximate.

Within one turn, the owner's look-aways react to how long they have waited,
not to how long the turn will take. Among turns still running at 60 seconds,
the share the owner had already left was 15.6% for turns that ended at 1–2
minutes, 15.6% at 2–5 minutes, 15.1% at 5–15 minutes, and 11.9% at 15–30
minutes. So the owner can't tell a long turn from a short one at the start
either. The belief that Claude is slow is a background setting, applied to
every turn, and only the trial can measure what changes when it no longer
holds.

**The extra cost, `c`.** 2,485 Opus turns used 3,813 model-minutes and would
cost $4,266 at standard Opus 5.5 rates ($4 input, $20 output, $0.40 cache
read, $5 cache write per MTok). That makes $1.12 per model-minute on
average, and $1.08 for the median turn.

**Why the estimate can't feed a band.** A backtest learned the price tables
from the first 21 days and tested on the last 7 (845 turns). Each test turn
was priced from the tool calls it actually made, a perfect plan no real plan
will match, so these are upper bounds. The band here is the original 3-minute
one, which held 7.5% of turns.

| Policy                                    | Fires | Precision | Recall | Fast min per avoided switch |
| ----------------------------------------- | ----: | --------: | -----: | --------------------------: |
| Always on                                 |  100% |      7.5% |   100% |                        16.6 |
| Priced, literal 3-minute test             |   12% |       19% |    32% |                         9.4 |
| Priced, window calibrated on train data   |  8.5% |       24% |    27% |                         8.5 |
| Priced from step count only (no commands) |   13% |       15% |    27% |                        11.9 |
| Perfect estimator                         |  7.5% |      100% |   100% |                         2.3 |

The median error on a turn's total time is 44%, split evenly between model
time and tool time: the same command varies run to run, and so does how much
the model writes. Naming the commands helps (precision 19% against 15% from
the step count alone). The rest is variance a better table can't remove.

The scripts behind these figures become `scripts/fast-advice-backtest.py`,
which also builds the price and switch-rate tables and scores the trial.

The suggestion line names the reason, so
the owner can tell the two kinds of pay-off apart: "↯ #694 ≈5 min → ≈2.5 min
in fast mode, ≈0.3 switches saved — if fast mode is off, `/fast on` (Opus):
≈$5 extra."

## Shape

- **`scripts/fast-advice.py`** (or under `commands/handlers/assets/` if the
  builder judges it handler-specific — builder's call), with a test pair. Inputs:
  the source (`gh-issue` + repo + issue number, or a plan task file path),
  and optionally `--plan <file|->`: the agent's planned steps for the current
  turn as JSON lines `{"tool": "Bash", "command": "just check"}`, for the
  extra-cost figure and condition 3.
  Output: JSON `{qualifies, reason, size, waiting, frees, est_standard_min,
  est_fast_min, switches_avoided, extra_cost, attention_score, cost_range,
  fast_on}` plus a one-line human message. `reason` names the condition that
  fired (`frees`, `waiting`, `attention`). Reads only, apart from appending to
  the trial log.
  - Tables: built by `scripts/fast-advice-backtest.py --write-table` from
    `~/.claude/projects/*/*.jsonl` into
    `~/.cache/workflow-skills/fast-advice-prices.json`, and rebuilt when older
    than a week. It holds the per-command durations, the per-tool model time
    per step, `h(τ)` and `c`. `V` comes from the plugin's config, and while it
    is unset, condition 3 is off. A missing or unreadable table skips condition 3 silently and
    says so in the JSON.
  - `frees`: the open tasks for which this task is the last open blocker
    (condition 1).
  - `waiting`: distinct open tasks that depend on this task, directly or
    transitively — a lower bound, exact up to 2 and reported as "≥ 2" beyond,
    because the walk stops once condition 2 is decided.
  - The suggestion always says `/fast on`, never bare `/fast`, so following it
    can't switch fast mode off, and always carries a fixed "(Opus)" because
    turning fast mode on switches a non-Opus session to Opus. The script
    cannot read the live session model
    (the `model` settings key is a default, not live state), so it does not try
    to condition on it.
  - gh-issue: fetch the issue, its `blocking` list, and for each dependent its
    `blocked_by` list — neighbours only, never the whole repo. The transitive
    walk is breadth-first over `blocking` with a visited set, and stops as soon
    as two distinct open waiters are found. GitHub's cycle guard is one hop
    deep (`gh-issue-deps.py`), so longer cycles exist and the visited set is
    required, not hardening.
  - Closed nodes: the walk stops at a closed dependent, and a blocker closed
    for any reason (`not_planned` included) is not open — the same test
    `gh-issue-ready.py` applies (`state == "open"`).
  - Cross-repo edges, one-sided: skip cross-repo entries (identified by
    `repository_url`) in the task's own `blocking` list, but count an open
    cross-repo entry in a dependent's `blocked_by` list when deciding "last
    open blocker". Both halves err toward silence: the first under-counts
    `waiting`, the second prevents a false `frees`. The existing helpers are
    no precedent here — none of them reads `repository_url`.
  - plan: run `scripts/task-scan.py <dev_docs/tasks>` as a subprocess and read
    its JSON (`slug`, `status`, `size`, `is_blocked_by`,
    `unresolved_blockers`). That reuses its slug rules (global filename stems,
    `_archive/` and epics skipped, duplicates fail toward blocked) without
    copying them. A dependent is in `frees` when its `unresolved_blockers` is
    exactly this task's slug; "open" means status not `done`. A non-zero exit
    is unknown, and unknown is silent.
  - `fast_on`, live source first: the status line's input JSON carries the
    session's live `fast_mode`, its `session_id`, and
    `context_window.total_input_tokens`
    ([statusline docs](https://code.claude.com/docs/en/statusline)). Plugins
    can't ship a `statusLine` setting (only `agent` and `subagentStatusLine`
    take effect from a plugin's settings), so the plugin ships a small writer
    script that the owner calls from their existing status-line script, which
    already reads its input and `session_id`
    (`~/src/dotfiles/agents/status_line.sh`). The writer stores `fast_mode`
    and the context token count at
    `/tmp/claude/fast-mode/<sha256(session_id)>`, hashing the id because it
    arrives as untrusted input and goes into a path, as `status_line.sh`
    already does for its own state file. It uses the fixed `/tmp/claude` path,
    not `$TMPDIR`: the status line runs unsandboxed and the advisor sandboxed,
    and `$TMPDIR` differs across that boundary. The writer prunes files older
    than a day. The advisor finds the file by hashing
    `CLAUDE_CODE_SESSION_ID`, which Claude Code sets in Bash subprocesses to
    the same id as hooks' `session_id` and updates on `/clear`
    ([env-vars docs](https://code.claude.com/docs/en/env-vars)).
  - The file lags. `/fast` doesn't re-render the status line; the next render
    comes with the next assistant message or the `refreshInterval` tick (30s
    in the owner's settings). A fresh mtime doesn't prove the value is
    current — the writer runs on every render, so the file is fresh even in
    the window after `/fast` and before the next render. So the file is never
    treated as exact: both the suggestion ("if fast mode is off, `/fast on`")
    and the reminder ("if fast mode is still on…") stay conditional. The file
    makes them better targeted, not unconditional. The mtime only tells a
    live writer from a dead one: older than five minutes counts as missing
    and falls through to the fallback below. On
    `--continue` or `--resume` without an explicit id,
    `CLAUDE_CODE_SESSION_ID` may hold the startup id, the file isn't found,
    and the fallback applies; that is expected, not a bug.
  - `fast_on`, fallback when the file is missing (writer not installed, or no
    status-line render yet this session): read `fastMode` from
    `~/.claude/settings.json` (read is allowed). `/fast` persists its state
    there: the settings reference says "running `/fast` writes
    `fastMode: true` to `~/.claude/settings.json`". That key is the **saved
    preference**, not live session state: fast mode turns off for a session on
    credit exhaustion or a switch to a non-Opus model while the key stays
    `true`, and `fastModePerSessionOptIn: true` starts every session off. So
    here `fast_on` is a hint: `true` is on; `false` or an absent key is off;
    `fastModePerSessionOptIn: true` or an unreadable file is unknown, and
    unknown prints no reminder. The fallback reminder is phrased conditionally
    ("if fast mode is still on, this task doesn't qualify").
  - The JSON output carries `fast_on_source: file | settings | unknown` and,
    when the advisor stays silent because something failed, a `reason` (for
    example `task-scan failed: <stderr tail>`). Silence is also the normal
    answer, so without these a writer that was never installed, or a plan
    path that always fails, would look like "doesn't qualify" forever.
    `/doctor` gets a check that the writer is wired into the status line.
- **Prose hooks** — one sentence each; the logic stays in the script, per the
  repo's "logic goes in a typed file" rule. Each runs the script and relays its
  line verbatim when `qualifies`, or when `fast_on` and not `qualifies`. They
  fire when work starts in this session, and never on `--claim-only` (a
  reservation, not a start), in batch runs, or on a remote dispatch, where
  `/fast` in the owner's session buys nothing. The sentence carries those
  conditions itself: "in an attended session, and not on `--claim-only`".
  `--claim-only` still runs through "Claim the issue", and the batch path
  inlines `gh-issue-claim.md` into each dispatched session under a fixed
  five-substitution contract (`do-tasks.md` §4), so a bare sentence would fire
  in both. The batch prompt declares "No human is present" (`do-tasks.md` §4
  step 6), and `commands/handlers/attendedness.md` lists the other hard
  negatives (`--non-interactive`, `$AUTO_PILOT_UNTIL`, running as a subagent,
  a `/loop` or routine turn). Together they cover batch, remote and cron in
  one clause without adding a sixth substitution.
  A wrong guess costs one printed line. `commands/do-tasks.md` has no
  shared single-task claim step for gh-issue and repo-pr — each delegates to
  its handler — so the hooks go in the handlers:
  - gh-issue: `commands/handlers/gh-issue-claim.md`, at the end of "Claim the
    issue" (after step 4, before "Branch + execute"), and on the
    `--no-claim <#n>` entry.
  - repo-pr: `commands/handlers/repo-pr-execute.md`, in "Local mode
    (`--local`)" step 2, on the branch that executes (a named slug, or
    `size <= auto_execute_max_size`), never on a reserve. Not at the shared
    Claim protocol's step 4 "Reconcile": remote dispatch, `--local` and the
    size-gate reserve all run those steps. Also on the repo-pr
    `--no-claim` resume, whose procedure lives in `do-tasks.md`'s per-handler
    bullets. Not in the default `--remote` dispatch or its inlined prompt.
- **Plan-file hook**: the owner works plan stacks from the local task files
  first, before (or without) `/push-plan`, even in gh-issue repos. Nothing
  claims a local plan file there, so the trigger is the owner starting a plan
  task by its slug or path ("start `<name>_task_3`"). `plan-with-docs` does not
  load on that phrase — its description covers authoring plans only — so the
  hook goes in `skills/task/SKILL.md`: extend its description's "starts work on
  an existing tracker issue by naming its key" trigger to cover a
  `<name>_task_N` slug or a `dev_docs/tasks/…` path. That section's rule is
  "claim before the first edit" via `/do-tasks <KEY>`, so the new bullet is a
  carve-out: a plan task file is not a tracker issue on a tracker handler, so
  skip the claim, run the script on the file, relay its line, and continue as
  the owner directed. It must not route through `/do-tasks <slug>`, which on a
  gh-issue repo expects an issue number. On a repo-pr repo the skill hook does
  nothing: there a plan file is the claimable unit, the skill's normal route
  to `/do-tasks <slug>` applies, and the repo-pr handler hook owns the advice
  (on `--local`; a remote dispatch gets none, correctly). That leaves exactly
  one hook per start, with nothing to de-duplicate. Once a plan is pushed, its
  tasks are issues and the gh-issue path covers them.

## Constraints

- Bash 3.2 / Python stdlib only for the new script; no new dependencies. The
  plan path shells out to `scripts/task-scan.py`, an existing uv/pyyaml
  script the plugin already runs from `/do-tasks` and `/list-tasks`.
- gh calls are network: callers run them unsandboxed, as the other gh-issue
  helpers already are.
- Fast mode is research preview; its billing and model list may change. The
  design rests on: Opus-only (5.5, 5, 4.8; not Fable), credits-only on
  subscription plans, `fastMode` settings key, the status line's `fast_mode`
  field, and `CLAUDE_CODE_SESSION_ID`. Source: fast-mode, settings-reference,
  statusline and env-vars pages on code.claude.com, fetched 2026-10-18 and
  2026-10-21.
- No hook or tool lets Claude turn fast mode on in an interactive session.
  Prior requests for one ([#31579](https://github.com/anthropics/claude-code/issues/31579),
  [#29234](https://github.com/anthropics/claude-code/issues/29234)) were
  closed without it, and the nearest community router
  ([claude-model-router-hook](https://github.com/tzachbon/claude-model-router-hook))
  also defaults to warning rather than switching.

## Left to the builder

- Exact file location and CLI flags.
- Test fixtures: recorded `blocking` / `blocked_by` payloads injected through
  a `run_gh` seam the test stubs, as `scripts/test_gh_issue_ready.py` does, so
  the suite makes no network calls; add a cycle case. Entries carry
  `repository_url` (the existing fixtures don't), with one cross-repo entry.
  Cover the task-scan non-zero-exit branch too, and a plan whose blocker file
  was deleted: `task-scan.py` treats an absent blocker as resolved.
- `task-scan.py` groups its output under `cards.<status>`, and its default
  task directory is relative to the cwd, so pass the path from the repo root.
- Paginate each dependent's `blocked_by` read (`--paginate --slurp`) as
  `gh-issue-ready.py` does. The endpoint returns 30 per page, and an open
  blocker on page 2 would turn a non-qualifying task into a false `frees`. These real cases from
  this repo's graph are good shapes to record — a chain
  (#700 → #698 → #696 → #694 → #693), a fan-out root (#692), a join with
  siblings (#687–#691 → #686), and size-5 blockers (#674, #760).

## Evidence

The rule was checked by a throwaway prototype run over the full
`gh-issue-graph.py --json` output for this repo on 2026-10-18; neither was
kept, so the 14-of-210 figure is a snapshot, not reproducible. The builder's
script, run over the same repo, replaces it. Usage-cost figures come from the
owner's Claude Code transcripts,
2026-09-18 to 2026-10-18, priced at Opus 5.5 rates.
