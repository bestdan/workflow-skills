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
idle. Claude Code's fast mode (2× the standard per-token price on Opus 5.5, up
to ~2.5× output speed) shortens that wait, but on a Max plan it is billed
entirely from usage credits, "even if you have remaining usage on your plan"
([fast-mode docs](https://code.claude.com/docs/en/fast-mode)), so leaving it
on all the time costs roughly $3,000 a month at the owner's current volume.
The advisor tells the owner, at the moment a task starts, whether this task is
one where paying for fast mode buys back blocked time — and reminds them to
turn it off when it no longer is.

## Goals

- At task start, one line: suggest `/fast on` (with a rough cost range) when
  the task qualifies; say nothing when it doesn't. One line means at most 120
  characters, for example: "↯ #694 frees #693, ≥2 wait on it — if fast mode
  is off, `/fast on`: ≈$2.24/model-min + ≈$1.60 to turn on now."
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
- Dispatched workers, `select-coder`, `orchestrate-coders`, `auto-pilot`,
  `/deliver-task` — the later design. Input for it: the TypeScript Agent SDK's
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
  `gh-issue-graph.py` run over this repo took over two minutes. Must not
  rebuild the price table during a claim either.
- A false sense of precision about cost. The range is labelled an estimate.

## When advice can take effect

A `/fast` typed while Claude works takes effect "from your next turn"
([fast-mode docs](https://code.claude.com/docs/en/fast-mode), "Toggle fast mode
while Claude is working"). The advisor runs inside the turn that starts the
task, so the owner's answer to it can only change the turns after that one.

- **During the trial, the agent yields.** When the advice changes the speed
  (`suggest_on` or `suggest_off`), the agent finishes the claim, prints the
  line, and stops. The owner types `/fast on` or `/fast off` and says go, or
  just says go to ignore it. The task's work then runs in that next turn, the
  first one the owner's choice can affect, and that turn is the one scored.
  When nothing needs to change, the agent stays silent and carries on. The
  cost is one extra prompt per advised change, which the trial accepts in
  exchange for clean data.
- **After the trial, the agent does not yield** (the owner's call). The line
  prints and the work continues, so `/fast on` takes effect from the owner's
  next prompt. That helps a task that runs past its first turn and does
  nothing for one that finishes in it. The trial records what share of tasks
  finish in their first turn, which says how much the steady-state line is
  worth.

## The rule

Conditions 1 and 2 are decided and were validated against this repo's live
graph. Condition 3 is a trial whose job is to collect data; its threshold
sets how many tasks get the suggestion after the trial, and is not yet a
judgment of what is worth paying for.

A task **qualifies** when either:

1. its size is 1, 2 or 3 and it is the **last open blocker** of at least one
   open task (finishing it frees that task now), or
2. its size is 1, 2 or 3 and at least **two** open tasks wait on it, directly
   or transitively, or
3. at any size: during the trial, a logged coin flip offers it (see "Condition
   3 trial"); after the trial, the context switches its scored turn is
   expected to save are worth that turn's extra cost, at the owner's dollar
   value per avoided switch (see "Condition 3" below).

Otherwise the advisor is silent. For conditions 1 and 2, size 5 or larger
(`est:` allows 5, 8 and 13), or no size at all, is silent.
Cleanup / graduate-the-design tasks count like any other: the owner reviewed
the 14 tasks the rule picks in this repo, cleanups included, and accepted all
of them.

Why condition 1 is "last open blocker" rather than "any open dependent":
siblings that all feed one join task (#687–#691 → #686 in this repo) each
block it, but speeding any one of them frees nothing. Counting any open
dependent picks 27 tasks here; the extra 13 are siblings like these.

**The cost in every suggestion.** On a Max plan the whole fast-mode cost comes
from usage credits, and a standard-speed turn costs no credits while plan
usage remains, so the marginal credit spend is the full fast price: `c` =
$2.24 per model-minute on Opus 5.5, twice the $1.12 a model-minute costs at
standard API rates (see "Condition 3 evidence"). On pay-as-you-go billing the
marginal spend is only the premium, $1.12. The config's `billing` key picks
between the two, and the line, the threshold and the weekly report all use
the same `c`. When condition 3 is on, the agent passes a plan and the line
shows `c · m̂`, where `m̂` is the planned model time for the scored turn, as a
range of ×0.6 to ×1.6 around that figure. That range is provisional: the
trial measures how often actual spend lands inside it (see "Condition 3
trial"). When condition 3 is off, no plan is asked for, and the line gives
the rate ("≈$2.24/model-min") with no total.

**The model sets the price.** The status-line writer records `model.id`
([statusline docs](https://code.claude.com/docs/en/statusline)), and the
script looks up fast-mode rates by model: $8/$40 per MTok input/output on
Opus 5.5, $10/$50 on Opus 5, $16/$80 on Fable 5.2. Those three keep their own
model when fast mode turns on, so the line carries no model note. On another
model, `/fast on` switches the session to Opus, so the line adds "(switches to
Opus)". On Opus 4.8, fast mode was removed on 2026-11-30 and requests with it
on are rejected, so the advisor stays silent and says why in `error`. When the
model is unknown, the line suggests `/fast on` without a price.

**The switch-on charge.** "The first time you enable fast mode in a
conversation, you pay the full fast mode uncached input token price for the
entire conversation context", and because "Fast mode and standard speed keep
separate caches, … each later switch reads part or all of the conversation
uncached again" ([fast-mode docs](https://code.claude.com/docs/en/fast-mode),
"Understand the cost tradeoff"). The writer records whether this session has
had fast mode on before (`seen_fast`). On the first switch-on, the line adds
"+ ≈$X to turn on now" (context tokens × the model's fast uncached input
rate: about $1.60 at 200k tokens on Opus 5.5). On a later one, it adds "+ up
to $X to turn on again", and the score uses that upper bound. Switching back
to standard rereads at standard rates, which on Max come from plan usage, not
credits. The advisor adds the charge rather than advising `/clear`: `/clear`
would only shrink it — the charge applies again to the new context — and it
throws away the stack context a hand-run session is built on.

### Condition 3: switches avoided per extra dollar (trial)

Conditions 1 and 2 buy back the stack's blocked time. Condition 3 buys back
the owner's: while a task runs, the owner may look away to another window,
which costs a context switch on the way out and another on the way back. Fast
mode shortens the wait, so fewer of those happen. Condition 3 prices that.

During the trial, condition 3 is how the data gets collected: a coin flip, not
the score, decides which tasks get the suggestion, and the score is logged
for every one of them. After the trial, the score becomes the rule, at the
`V` the trial supports. Everything below is computed for the scored turn:

```
S(τ)             = exp(−∫ h(u) du  from 0 to τ)     (still watching at τ)
switches avoided = S(T_fast) − S(T_std)
extra cost       = c · m  (+ the switch-on charge, if fast mode is off)
score            = switches avoided / extra cost
```

It qualifies when `score ≥ 1 / V`, where `V` is what the owner says one
avoided switch is worth in dollars.

- **`h(τ)` is the owner's switch rate,** in switches per minute, `τ` minutes
  into a turn. A switch is the first prompt the owner types into another
  Claude session on the same machine while the turn runs. It is measured,
  not assumed (table below). The minutes fast mode removes come off the end
  of the turn, so they are weighed at the rate that applies there.
- **Why `S`, not `∫ h`.** A switch here is the owner's first look-away in a
  turn, which is why the table below is a Kaplan–Meier estimate. A turn can
  avoid at most one, and only if the owner is still watching at `T_fast`.
  Integrating `h` alone also counts turns the owner had already left. For a
  turn cut from 5 minutes to 2, `∫ h` is about 0.45 while `S(T_fast) −
  S(T_std)` is about 0.27, so the integral overstates by roughly 40%. Before
  the trial, `S` is one curve. The trial fits one per speed (see "Condition
  3 trial"), because the owner may wait differently when Claude is fast.
- **One turn, not the whole task.** `h` resets each time the owner types a
  prompt, so the score must too. The scored turn is the first one the
  owner's `/fast` can affect: during the trial, the turn after the yield.
  After the trial there is no yield, so the advice can only change the
  task's later turns, which nobody can plan yet. The plan then covers the
  rest of the current turn, scored as a stand-in for those later turns: the
  score is a ratio that barely moves between turns while `h` is flat. The
  trial's first-turn share says how often there are no later turns to
  change.
  The plan covers that turn only: the steps up to the first point where the
  agent will stop and hand back to the owner (a question, a review, the end
  of the work). `m`, `t`, `T_std` and `T_fast` are that turn's. Fast mode,
  once on, stays on for the task's later turns, so they add both cost and
  savings; while `h` is nearly flat the score is a ratio that barely moves
  between turns, so the scored turn stands in for the task. The trial checks
  that, turn by turn, and logs predicted against actual task-level spend.
- **Only output speeds up.** Fast mode raises output speed by up to ~2.5×; it
  does not shorten time to first token, and tool calls, tests, builds and
  `gh` round-trips run at the same speed. With model time `m`, tool time `t`
  and model-time speed-up `k`, `T_std = m + t` and `T_fast = m / k + t`. `k`
  starts at 2.0 in the config, below the advertised 2.5× because turns with
  many short calls spend much of `m` waiting for first tokens, and the trial
  fits it from its own fast and standard turns. A task dominated by a slow
  test suite saves little and scores low, as it should.
- **`c` is the credit spend per model-minute** (see "The cost in every
  suggestion"): $2.24 on a Max plan, $1.12 on pay-as-you-go.
- **`V` is the owner's call, set after the trial.** Rough break-even before
  any trial data: in the stretch of a turn from 1 to 3 minutes, where `h` is
  about 0.17 a minute and about three quarters of turns are still watched, a
  model-minute saves 0.5 minutes at the config's starting `k` of 2.0, which
  avoids about 0.5 × 0.17 × 0.75 ≈ 0.064 switches. At $2.24 a model-minute,
  that is about $35 a switch (about $29 at the advertised 2.5×). Below
  15 seconds, and past 5 minutes, `h` is lower, so a switch avoided there
  costs more. These figures use the work laptop curve; the backtest reruns
  them on the personal machines' transcripts before the trial starts.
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
  The work laptop data bears this out: scored with `∫ h` and `c` = $1.12,
  half of all turns fall between $11 and $13 per avoided switch. The
  Max-plan `c` doubles that, and scoring with `S` rather than `∫ h` raises it
  further, because `S` counts fewer avoided switches; the backtest gives the
  corrected figure. Neither change should spread the cluster much. That is
  an honest outcome, and it may
  mean a session-level choice rather than a per-task one. The trial tests
  it.
- **The estimate: plan, then price.** The agent writes the steps it plans
  for the scored turn, each one a tool, for Bash the command, and a batch
  number: steps that share a batch run in parallel
  (`{"tool": "Bash", "command": "just check", "batch": 2}`). The script
  prices them from the owner's transcripts. `t` is the sum over batches of
  the slowest command's mean recorded duration. `m` is the sum of each
  batch's mean model time, counted once per batch, plus a final-answer term.
  Means rather than medians, because the durations are right-skewed and a
  sum of medians runs about a third low.
- **Any size, attended only.** The size gate on conditions 1 and 2 keeps
  large, expensive tasks out. Condition 3's score already divides by cost,
  so a size gate would count cost twice, and dropping it widens the trial's
  sample. The log records each task's size, so the analysis can split by it.
  The prose hooks already fire only "in an attended session, and not on
  `--claim-only`": no owner watching, nothing to protect. This is not the
  late-night case under Non-goals, which paid to protect session context.

### Condition 3 trial: measure with the rubric in place

The switch rate `h(τ)` above was measured with fast mode never on. The owner
expects Claude to be slow and looks away accordingly, so a faster Claude
could lower `h` itself, beyond the minutes it saves. If that happens,
condition 3 undercounts its own benefit. A standard-speed log can't show
this: nothing in it measures a belief about speed. So the trial runs the
rubric live, on the owner's personal machines (Max plan, fast mode
available), and measures what happens.

- **Baseline first.** Before condition 3 turns on, `scripts/fast-advice-backtest.py`
  fits `h`, `S`, the price tables and the break-even from the personal
  machines' own transcripts. The work laptop figures under "Condition 3
  evidence" motivated the design, but the trial compares against a baseline
  from the same machines, repos and habits it runs on.
- **Assignment by coin flip.** A task start is eligible when it fails
  conditions 1 and 2, the session is known to be at standard speed
  (`fast_on` false from the status-line file), and the model supports fast
  mode. For each eligible start, the script draws a logged coin flip with
  probability `offer_p` (the owner sets it in the config, for example 0.4):
  the offer arm gets `suggest_on` and the yield, the control arm gets
  silence. The owner follows offers or not, as they like; the analysis is
  by arm, not by what the owner did. Starts that qualify under conditions 1
  or 2, or that begin with fast mode already on, are logged but stay out of
  the comparison, because their speed was not set by the coin.
- **What the transcripts already hold.** The analysis must line every turn
  up with how `h` was measured, so it needs each turn's start, end and
  actual speed. The transcripts supply all three. A turn starts at a prompt
  the owner typed (`origin.kind == "human"`) and ends at its last event, and
  every assistant message carries its speed in `message.usage.speed`
  (`"standard"` or `"fast"`). On lindev's transcripts on 2026-12-03, all
  96,506 values were `"standard"` and 81 were `null`. A turn whose messages
  mix speeds, because `/fast` was toggled mid-turn, is flagged as mixed
  rather than assigned to either speed. The transcripts also give each
  turn's model time, tool time and token usage.
- **What gets logged.** Only what the transcripts can't supply: what the
  advisor decided and predicted, and when. At each task start the advisor
  appends one line to `estimates.jsonl`: `session_id`, `scored_at` (UTC
  ISO-8601), the task, its handler and size, the arm and `offer_p` (or why
  the start was ineligible), the conditions that matched, the planned steps
  as normalized command categories, `m`, `t`, `k`, switches avoided, extra
  cost, score, `V`, `c`, the model, and the action taken. The script never
  reads a transcript live. The offline analysis matches each entry to the
  human turn that encloses `scored_at` (the turn that gave the advice) and
  the session's next human turn (the scored turn), and assigns later turns
  to the task until the session's next entry. The status-line writer also
  appends each `fast_mode` change with a timestamp to `transitions.jsonl`, a
  cross-check on `usage.speed`. Both logs live in
  `~/.local/state/workflow-skills/fast-advice/`, which survives reboots and
  temp sweeps for the length of the trial.
- **Uptake before effect.** The `--score-trial` report first gives the count
  of eligible starts in each arm and the share of scored turns that actually
  ran fast in each. If the offer barely changes that share, the comparison
  is reported as inconclusive and no effect is estimated. Otherwise the
  report compares the arms on switches, reply time and the survival curves,
  and divides by the difference in uptake to get the effect of a turn that
  actually runs fast.
- **One survival curve per speed.** The quantity condition 3 needs is
  `S_fast(T_fast) − S_std(T_std)`, with `S_fast` fitted from turns that ran
  fast and `S_std` from turns that ran standard. Fitting one curve and
  reading it at both durations would erase the change in how the owner
  waits, which is the thing the trial exists to measure. The report names
  the event exactly: the first prompt typed in another Claude session. A
  look-away to a browser or Slack can happen at either speed and isn't
  seen, so the data alone can't say which way the break-even for all
  look-aways moves.
- **Does the score matter?** The report splits the effect by score bucket.
  If the benefit grows with the score, the per-task rule earns its keep. If
  it is uniform, condition 3 becomes a session-level recommendation ("fast
  mode is worth it whenever you're watching") and the per-task estimate is
  dropped.
- **The belief effect, separately.** Compare `S_std` on control-arm turns
  during the trial with the personal-machine baseline. If knowing fast mode
  is often on changes how the owner waits even at standard speed, it shows
  up there.
- **Calibrating the estimate.** For every scored turn, the report compares
  the predicted extra cost with the credits the turn actually used, priced
  from its token usage, and gives the share that landed inside the displayed
  ×0.6–×1.6 range. It also fits `k` from the model time of fast and standard
  turns, and records the share of tasks that finished within their first
  turn (see "When advice can take effect").
- **Tuning.** After two to three weeks, the owner reads the report and picks
  `V` (or the session-level recommendation). The trial ends when the
  estimate is calibrated and a change of `V` no longer moves the spend or
  the switch count much.
- **Spend guard.** The trial spends from usage credits at $2.24 per
  model-minute while fast mode is on, including the later turns of an
  offered task, so it scales with the share of model-minutes those tasks
  hold, not the share of tasks. The config's optional `weekly_cap_usd` stops
  the coin flip once the predicted spend logged over the last 7 days reaches
  it; conditions 1 and 2 are unaffected. The weekly `--score-trial` report
  reconciles that prediction against the credits actually used on fast
  turns, so the owner can stop early.

### Condition 3 evidence (2026-12-03)

All figures come from the owner's transcripts on the work laptop over 28 days.
The data sees only switches between Claude sessions on that machine; Slack,
the browser and other machines are invisible. Every turn ran at standard
speed, so `h` is the rate when the owner expects Claude to be slow (see the
trial section). A turn runs from a prompt the owner typed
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

**The cost per model-minute.** 2,485 Opus turns used 3,813 model-minutes and
would cost $4,266 at standard Opus 5.5 rates ($4 input, $20 output, $0.40
cache read, $5 cache write per MTok). That makes $1.12 per model-minute on
average, and $1.08 for the median turn. Fast mode bills the same tokens at
2×, so on a Max plan, where all of it comes from credits, `c` is $2.24.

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
This error comes from the calls each turn actually made, so it says nothing
yet about how often a range built from a predicted plan holds; the trial
measures that.

The scripts behind these figures become `scripts/fast-advice-backtest.py`,
which also builds the price and switch-rate tables and scores the trial.

The suggestion line names the reason, so the owner can tell the two kinds of
pay-off apart. For a turn of about 4.2 model-minutes and 0.8 tool-minutes at
`k` = 2.5: "↯ #694 ≈5 min → ≈2.5 min in fast mode, ≈0.17 switches saved —
if fast mode is off, `/fast on`: ≈$6–15 extra." When a switch-on charge is
due, it follows as in the Goals example.

## Shape

- **`scripts/fast-advice.py`** (or under `commands/handlers/assets/` if the
  builder judges it handler-specific — builder's call), with a test pair. Inputs:
  the source (`gh-issue` + repo + issue number, or a plan task file path),
  and `--plan <file|->` when condition 3 is on: the agent's planned steps for
  the scored turn as JSON lines (see "The estimate: plan, then price").
  Output: JSON `{action, message, yield, needs_plan, matched_conditions, error, size,
  waiting, frees, frees_complete, arm, est_standard_min, est_fast_min,
  switches_avoided, extra_cost, attention_score, cost_range, model, fast_on,
  fast_on_source, table_age_days}`.
  - **The script decides what to say.** `action` is `suggest_on` when the task
    qualifies (or draws the offer arm) and `fast_on` is not `true`;
    `suggest_off` when it doesn't qualify and `fast_on` is `true`; `silent`
    otherwise, including whenever something failed. `message` is the line to
    print, or `null` when `action` is `silent`. `yield` is `true` only during
    the trial and only when `action` isn't `silent`. `needs_plan` is `true`
    when condition 3 is on and the call came without `--plan`; that call
    prints nothing, and the hook writes the plan and calls again. The second
    call reuses the first's GitHub reads from a short-lived cache in the
    directory `scripts/work-tmp.sh` prints, so the claim doesn't pay for the
    graph twice. `matched_conditions`
    lists every condition that held (`frees`, `waiting`, `attention`), so
    condition 3's score is logged even when 1 or 2 also fired. `error` is
    separate (for example `task-scan failed: <stderr tail>`): silence is also
    the normal answer, so without it a writer that was never installed, or a
    plan path that always fails, would look like "doesn't qualify" forever.
    A failed scan with fast mode on returns `silent` with an `error`, never a
    turn-off reminder.
  - **Runs unsandboxed, always.** The gh path needs the network, and every
    path reads `~/.claude/settings.json`, the config and the price table,
    shells out to the uv-based `task-scan.py`, and appends to the trial log
    outside the sandbox's write allowlist. Each append is one small
    `O_APPEND` write, so concurrent sessions don't interleave lines. It only
    reads `~/.claude/settings.json` and never writes it; its only writes are
    the trial-log appends and the work-tmp cache.
  - **Config:** `~/.config/workflow-skills/fast-advice.json`, per user and per
    machine, never in a repo's `.task-config.yml`, so condition 3 can't leak
    into a shared repo or the work laptop. It holds `V`, `billing`
    (`credits` or `payg`), `k`, and `trial` (`on`, `offer_p`,
    `weekly_cap_usd`). With no file, or no `V` and no trial, condition 3 is
    off.
  - **Tables:** built by `scripts/fast-advice-backtest.py --write-table` from
    `~/.claude/projects/*/*.jsonl` into
    `~/.cache/workflow-skills/fast-advice-prices.json`. It holds the
    per-command durations, the per-tool model time per step, `h(τ)`, `c`, and
    the fast-mode rates by model. The advisor never rebuilds it: a stale table
    is used as is and its age reported in `table_age_days`, and `/doctor`
    flags one older than a week and gives the rebuild command. A missing or
    unreadable table skips condition 3 silently and says so in `error`.
  - `frees`: open tasks for which this task is the last open blocker
    (condition 1), as verified examples, with `frees_complete` saying whether
    the list is exhaustive. The `blocked_by` reads stop at the first freed
    dependent; when condition 2 already holds, at most three dependents are
    read, because more reads can't change the decision.
  - `waiting`: distinct open tasks that depend on this task, directly or
    transitively — a lower bound, exact up to 2 and reported as "≥ 2" beyond,
    because the walk stops once condition 2 is decided.
  - The suggestion always says `/fast on`, never bare `/fast`, so following it
    can't switch fast mode off. The model note and the rates come from the
    status-line file's `model.id` (see "The model sets the price").
  - gh-issue: fetch the issue, its `blocking` list, and dependents'
    `blocked_by` lists as bounded above — neighbours only, never the whole
    repo. Paginate both lists (`--paginate --slurp`): the endpoints return 30
    per page, a page of closed dependents can hide open ones on the next,
    and an open blocker on page 2 would turn a non-qualifying task into a
    false `frees`. The transitive walk is breadth-first over `blocking` with a
    visited set, and stops as soon as two distinct open waiters are found.
    GitHub's cycle guard is one hop deep (`gh-issue-deps.py`), so longer
    cycles exist and the visited set is required, not hardening.
  - Closed nodes: the walk stops at a closed dependent, and a blocker closed
    for any reason (`not_planned` included) is not open — the same test
    `gh-issue-ready.py` applies (`state == "open"`).
  - Cross-repo edges and PRs: reuse `gh-issue-ready.py`'s convention
    (`repo_of()` and `compute_dependents()`, shared as a small
    helper rather than copied): `repository_url` names the repo, compared
    case-insensitively, a missing one counts as foreign, and entries carrying
    `pull_request` are skipped. One-sided, as there: skip cross-repo entries
    in the task's own `blocking` list, but count an open cross-repo entry in
    a dependent's `blocked_by` list when deciding "last open blocker". Both
    halves err toward silence: the first under-counts `waiting`, the second
    prevents a false `frees`.
  - plan: run `scripts/task-scan.py <dev_docs/tasks>` as a subprocess and read
    its JSON (`slug`, `status`, `size`, `is_blocked_by`,
    `unresolved_blockers`). That reuses its slug rules (global filename stems,
    `_archive/` and epics skipped, duplicates fail toward blocked) without
    copying them. A dependent is in `frees` when its `unresolved_blockers` is
    exactly this task's slug; "open" means status not `done`. The scan covers
    the whole tasks directory, not just this plan: blockers can cross plans,
    and `task-scan.py` treats a blocker it can't see as resolved, which would
    produce a false `frees`. So one malformed file anywhere fails the scan; a
    non-zero exit is `silent` with the stderr tail in `error`, and `/doctor`
    Check 4 names the malformed file.
  - `fast_on`, live source first: the status line's input JSON carries the
    session's live `fast_mode`, its `session_id`, `model.id`, and
    `context_window.total_input_tokens`, the tokens currently in the context
    window ([statusline docs](https://code.claude.com/docs/en/statusline)).
    Plugins can't ship a `statusLine` setting (only `agent` and
    `subagentStatusLine` take effect from a plugin's settings), so the plugin
    ships a small writer script that the owner calls from their existing
    status-line script, which already reads its input and `session_id`
    (`~/src/dotfiles/agents/status_line.sh`). The call goes through a shim
    at a stable path that looks up the plugin's `installPath` in
    `~/.claude/plugins/installed_plugins.json` and runs the writer from
    there, because the plugin cache path carries the version and a direct
    call would break on every `claude plugin update`; `/doctor` installs the
    shim and checks it. The writer stores `fast_mode`, `model.id`, the context
    token count and `seen_fast` at `/tmp/claude/fast-mode/<sha256(session_id)>`,
    writing a temp file and renaming it into place so the advisor never reads
    half a file, in a directory of mode 0700. It hashes the id because it
    arrives as untrusted input and goes into a path, as `status_line.sh`
    already does for its own state file. A per-session name inside its own
    directory under `/tmp/claude`, not `$TMPDIR`: the status line and the
    advisor must agree on the path, and `$TMPDIR` differs across the sandbox
    boundary. The writer prunes files older than a day. The advisor finds the
    file by hashing `CLAUDE_CODE_SESSION_ID`, which Claude Code sets in Bash
    subprocesses to the same id as hooks' `session_id` and updates on
    `/clear` ([env-vars docs](https://code.claude.com/docs/en/env-vars)).
  - The file lags. `/fast` doesn't re-render the status line; the next render
    comes with the next assistant message or the `refreshInterval` tick (30s
    in the owner's settings). A fresh mtime doesn't prove the value is
    current — the writer runs on every render, so the file is fresh even in
    the window after `/fast` and before the next render. So the file is never
    treated as exact: both the suggestion ("if fast mode is off, `/fast on`")
    and the reminder ("if fast mode is still on…") stay conditional. The file
    makes them better targeted, not unconditional. The mtime only tells a
    live writer from a dead one: older than five minutes counts as missing
    and falls through to the fallback below. The advisor runs partway
    through a turn, after assistant messages have re-rendered the status
    line, so a live writer's file is always younger than that. On
    `--continue` or `--resume` without an explicit id,
    `CLAUDE_CODE_SESSION_ID` may hold the startup id, the file isn't found,
    and the fallback applies; that is expected, not a bug.
  - `fast_on`, fallback when the file is missing (writer not installed, or no
    status-line render yet this session): read `fastMode` from
    `~/.claude/settings.json`. `/fast` persists its state there: the settings
    reference says "running `/fast` writes `fastMode: true` to
    `~/.claude/settings.json`". That key is the **saved preference**, not
    live session state: fast mode turns off for a session on credit
    exhaustion or a switch to an unsupported model while the key stays
    `true`, and `fastModePerSessionOptIn: true` starts every session off. So
    here `fast_on` is a hint: `true` is on; `false` or an absent key is off;
    `fastModePerSessionOptIn: true` or an unreadable file is unknown, and
    unknown prints no reminder. The fallback reminder is phrased
    conditionally ("if fast mode is still on, this task doesn't qualify").
    The fallback has no model and no `seen_fast`, so its line carries no
    price, and a start that used it is never eligible for the coin flip.
  - `fast_on_source` is `file`, `settings` or `unknown`. `/doctor` gets a
    check that the shim is installed and wired into the status line, and
    that a live state file exists for the current session.
- **Prose hooks** — one sentence each; the logic stays in the script, per the
  repo's "logic goes in a typed file" rule. Each runs the script; when it
  returns `needs_plan`, writes the scored turn's planned steps and runs it
  again with `--plan`; relays `message` verbatim when it is non-empty; and
  stops for the owner's next prompt when `yield` is `true`. They fire when work starts in this session,
  and never on `--claim-only` (a reservation, not a start), in batch runs,
  or on a remote dispatch, where `/fast` in the owner's session buys
  nothing. The sentence carries those conditions itself: "in an attended
  session, and not on `--claim-only`". The batch path inlines
  `gh-issue-claim.md` into each dispatched session under a fixed
  six-substitution contract (`do-tasks.md` §4; listed in the "Six things
  change in a dispatched session" paragraph near the top of
  `gh-issue-claim.md`), so a bare sentence would fire there. The batch
  prompt declares "No human is present" (`do-tasks.md` §4 step 6), and
  `commands/handlers/attendedness.md` lists the other hard negatives
  (`--non-interactive`, `$AUTO_PILOT_UNTIL`, running as a subagent, a `/loop`
  or routine turn). Together they cover batch, remote and cron in one clause
  without adding a seventh substitution. A wrong guess costs one printed
  line. `commands/do-tasks.md` has no shared single-task claim step for
  gh-issue and repo-pr — each delegates to its handler — so the hooks go in
  the handlers:
  - gh-issue: `commands/handlers/gh-issue-claim.md`, at the start of "Branch +
    execute", before step 2 "Execute". That one place skips `--claim-only`,
    which stops before it; skips `/deliver-task`, which runs "Claim the
    issue" verbatim but then hands the work to a coder worker (a Non-goal);
    and covers `--no-claim <#n>`, which skips the claim and runs "Branch +
    execute". No second hook is needed.
  - repo-pr: `commands/handlers/repo-pr-execute.md`, in "Local mode
    (`--local`)" step 2, on the branch that executes (a named slug, or
    `size <= auto_execute_max_size`), never on a reserve. Not at the shared
    Claim protocol's step 4 "Reconcile": remote dispatch, `--local`, the
    size-gate reserve and `/deliver-task` all run those steps. Also on the
    repo-pr `--no-claim` resume, whose procedure lives in `do-tasks.md`'s
    per-handler bullets. Not in the default `--remote` dispatch or its
    inlined prompt.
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
  skip the claim, run the script on the file, relay its line (and yield when
  told to), and continue as the owner directed. A task file whose
  frontmatter carries `tracker_id` has already been pushed, and its issue is
  the live record, so the hook routes it through that issue instead. It must
  not route through `/do-tasks <slug>`, which on a gh-issue repo expects an
  issue number. On a repo-pr repo the skill hook does nothing: there a plan
  file is the claimable unit, the skill's normal route to `/do-tasks <slug>`
  applies, and the repo-pr handler hook owns the advice (on `--local`; a
  remote dispatch gets none, correctly). That leaves exactly one hook per
  start, with nothing to de-duplicate.

## Constraints

- Bash 3.2 / Python stdlib only for the new script; no new dependencies. The
  plan path shells out to `scripts/task-scan.py`, an existing uv/pyyaml
  script the plugin already runs from `/do-tasks` and `/list-tasks`.
- The script runs unsandboxed (see "Shape"), as the other gh-issue helpers
  already do.
- Fast mode is research preview; its billing and model list change. The
  design rests on: fast mode on Opus 5.5, Opus 5 and Fable 5.2 (Opus 4.8's
  removed on 2026-11-30); usage credits only on subscription plans, even with
  plan usage left; a full uncached reread on the first switch-on and a
  partial or full one on each later switch; a `/fast` toggled mid-turn taking
  effect from the next turn; the `fastMode` settings key; the status line's
  `fast_mode`, `model.id` and `context_window.total_input_tokens`; and
  `CLAUDE_CODE_SESSION_ID`. Source: fast-mode, settings-reference,
  statusline and env-vars pages on code.claude.com, fetched 2026-10-18,
  2026-10-21 and 2026-12-03.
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
  the suite makes no network calls; reuse its entry shape, which already
  carries `repository_url`. Cover a cycle, one cross-repo entry, a PR entry,
  and a `blocking` list longer than one page whose first page is all closed.
  Cover the task-scan non-zero-exit branch, and a plan whose blocker file
  was deleted: `task-scan.py` treats an absent blocker as resolved.
- Cover the `action` table, including a failed scan with fast mode on
  (`silent`, never a reminder), and the switch-on charge across an off → on →
  off → on sequence in one session (the full charge once, an upper bound
  after).
- Check the yield sequence on a two-turn transcript (advice, yield, scored
  turn) and on a single-turn task that should stay silent.
- `task-scan.py` groups its output under `cards.<status>`, and its default
  task directory is relative to the cwd, so pass the path from the repo root.
- These real cases from this repo's graph are good shapes to record — a chain
  (#700 → #698 → #696 → #694 → #693), a fan-out root (#692), a join with
  siblings (#687–#691 → #686), and size-5 blockers (#674, #760).

## Evidence

The rule was checked by a throwaway prototype run over the full
`gh-issue-graph.py --json` output for this repo on 2026-10-18; neither was
kept, so the 14-of-210 figure is a snapshot, not reproducible. The builder's
script, run over the same repo, replaces it. Usage-cost figures come from the
owner's Claude Code transcripts, 2026-09-18 to 2026-10-18, priced at Opus 5.5
rates.
