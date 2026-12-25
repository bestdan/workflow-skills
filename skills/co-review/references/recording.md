# Recording a run

The procedure behind SKILL.md step 8's recording paragraph. Every reconciled
run appends one run record and its graded findings to the reviewer ledger,
`~/.claude/co-review/findings.jsonl`, through
[`scripts/co-review-record.py`](../../../scripts/co-review-record.py). The
design, and why each rule below exists, is
[`dev_docs/designs/2026-07-14-reviewer-quality-score.md`](../../../dev_docs/designs/2026-07-14-reviewer-quality-score.md).

Three rules hold throughout:

- **Write-only.** Never read the ledger, not even to confirm a write: the
  script's one-line receipt is the confirmation. SKILL.md's Rules section
  states the firewall.
- **Never fatal.** A recording failure is a warning on section 1's reviewer
  line, and the review carries on.
- **Measured, never estimated.** A `duration_s` comes from two `date +%s`
  stamps. A missing stamp is recorded as `null`, never filled in from the
  transcript.

## Reviewer completion

Use the run initialized in step 3, or initialize one now per
[Save the run decisions](#save-the-run-decisions). Reuse its ID on retry.
Save the plan after reviewer selection and
before launching any child. Include `claude`, configured reviewers with decisions to record (including those
excluded by selection, availability, approval or a gate), and each bot whose
review you wait for or count on the reviewed head. Save the bot's final
disposition from step 3 after the plan is written. A bot that was never
requested is skipped; a requested bot that misses its deadline is timed out.
Keep human comments separate from the reviewer count.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" plan --run-id <id> --reviewer claude [--reviewer <name>]...
```

Keep each ordinary review task handle and join it through the launching harness.
This includes the book subagent and host-managed children. Use SKILL.md's
unattended deadlines and cancel unfinished ordinary dispatches at their
deadlines as supported. Enrolled trials follow
[their own wait and closing window](repo-access-trial.md#step-5-start-then-wait-diff)
and supply readiness from the terminal `wait-diff` JSON. The repo arm stays
off the live completion gate.

After an ordinary CLI or host-managed dispatch returns, run
`coreview-reviewer-gate.py classify <name> --output <out> --stamps <time>`
on its own output and stamps. Leave live tasks outstanding. Missing completion
evidence after the host confirms termination is a failure even when the
classifier reports `pending`. Only `ran` output goes to reconciliation.
Stale output is a failure. A silently denied or failed dispatch is a failure
unless the host explicitly reports a configured skip before launch.

Save skips, failures and timeouts with their reasons. Use `timed-out` for
a deadline expiry. A confirmed input-lock skip or a rejection before host child
creation covered by the route playbook is a skip. For a CLI classification
of `failed class=auth`, save `--disposition failed --failure-class auth` with
its reason. It remains a ledger failure and counts as a coverage skip.
Never substitute a skip for a required reviewer whose result is missing.
Save the main review as `claude` once its findings are complete.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" completion --run-id <id>
```

Exit 0 means all planned results are terminal. Use its JSON `ran`, `skipped`,
`failures`, `reasons`, `state` and `description` for the reviewer line and hand-off.
Include the run ID and pinned reviewed SHA in that hand-off. Coverage can
complete before reconciliation. Delivery uses the separate
[hand-off gate](../../deliver-task/references/final-head.md#require-a-completed-round).
A terminal `failure` still permits reconciliation of the reviews that ran.
On nonzero, resolve the outstanding task or invalid record and retry the
same run ID. If the run must stop, report the gap, post explicit failure if
pending was posted, and leave the hand-off pending. The gate makes no publication writes.
The publisher separately checks the same saved decisions before writing.

## Timing every reviewer

`duration_s` is wall-clock seconds from dispatching a reviewer to having its
result. `date +%s` gives whole seconds, the only resolution macOS `date` has,
and enough for reviews that take minutes. The stamps are taken while the run
happens, at step 5 and step 7, so read this section before step 5.

**A CLI reviewer** is stamped inside its own dispatch call: the line
`coreview-dispatch.py command` prints opens with a start stamp and closes with
an end stamp, around the reviewer's chain:

```bash
date +%s > "$HOME/.claude/co-review-input/<reviewer>.<run_id>.time"; <the reviewer's chain>; date +%s >> "$HOME/.claude/co-review-input/<reviewer>.<run_id>.time"
```

- `<run_id>` is the run's id from [Save the run decisions](#save-the-run-decisions).
  Mint it **before the first dispatch**, not at step 8, and reuse it there. The
  stamp file must be per-run, not only per-agent — see
  [Why the stamp file carries the run id](#why-the-stamp-file-carries-the-run-id).
- The start stamp comes before the input lock, so lock-wait time is inside the
  measured interval.
- The end stamp is joined with `;`, so it lands whether the dispatch succeeded,
  failed, or was skipped by an `&&` gate. A backgrounded dispatch stamps itself
  when the reviewer exits, however late you notice.
- Each `;`-separated segment is matched on its own and redirection is
  transparent to matching, so the reviewer's exact-match rule still matches.
  The stamps need `Bash(date:*)`. SKILL.md's `allowed-tools` grants it when
  `/co-review` opens the turn; otherwise it is a shared settings rule in
  [`permissions.md`](permissions.md). It is not optional: a call is approved
  only when every segment is, so a denied stamp takes the reviewer's dispatch
  down with it.
- The CLI closing stamp includes the dispatch status as `<epoch> exit=<code>`.
  Use `classify` for the disposition. The shell call itself returns the status
  of the closing `date` command.
- Read the stamp file after the dispatch finishes. Compute `duration_s` from
  the first and last timestamps. A killed reviewer can leave an extra line
  if both the dispatch and the coordinator stamp its end.

**For a host-managed child,** record the coordinator time immediately before
dispatch and at the terminal result or [actual reviewer deadline](routes.md#joining-host-managed-reviewers),
appending each as `date +%s >> "$HOME/.claude/co-review-input/<reviewer>.<run_id>.time"`
(the first with `>`) so step 5's `classify` can read it as `--stamps`. For `duration_s` use that interval, or the host's request-to-terminal
timestamps from one clock. If the interval is unavailable, record null. Save
the completed review text to the reviewer's own output file and run step 5's
`classify` on it. A launch rejected before child creation is a skip. A child
that fails records `failed`. At the unattended deadline, stop waiting, request
cancellation if supported and record `timed-out`. Both carry a null actual model.

**A timed-out CLI reviewer** (the `--non-interactive` 15-minute bound) never
reaches its end stamp. When you stop waiting and kill it, append the stamp
yourself, `date +%s >> "<its .time file>"`, so its duration is how long it was
waited on — a lower bound on how long it would have taken. Killing only the
reviewer process lets the dispatch's own end stamp run too; the extra line is
harmless, since the duration reads first to last.

**Your own review** (step 7) runs in this session, so stamp it with two bare
`date +%s` calls: one immediately before you start forming the review, one
immediately after the findings list is complete. Both numbers are in the
transcript; subtract.

**`null`, never a guess:**

- a reviewer that was never dispatched: `skipped`, whatever the reason;
- a GitHub bot: co-review never dispatches one, so there is no
  dispatch-to-result interval to measure;
- a stamp file with fewer than two lines, or a stamp call that was denied.
  Record `null` and add `duration unmeasured` to that reviewer on the reviewer
  line.

### Why the stamp file carries the run id

A path named only for the agent is the same file for **every** co-review run
on the machine, in any repo and any session. That is why the reviewer input carries the
run id, and why a fixed `<INPUT>` is held under a lock (SKILL.md, **Reviewer input and commands**). A stamp file
named only for the agent would be shared the same way: a second run's start
stamp truncates it and its end stamp appends to it, while the first run is
still waiting. The
first run then sees two lines that are not its own. If it waits on the line
count, or reads the file as "the dispatch has returned", it reads its output
file while its reviewer is still writing, and it records a live reviewer as
`failed`.

Two concurrent sessions dispatching the same agent are enough to cause this.
The symptom is a reviewer recorded as failed after a few seconds whose output
file goes on to hold a complete review ending `REVIEW_COMPLETE: FINDINGS`, with
its real end stamp matching the moment that file stopped changing. A solo
re-run of the same dispatch behaves correctly, so the fault is the shared stamp
file, not the agent or the shell.

Two rules follow, and the second holds whatever the file is named:

- Name the stamp file for the run (`<reviewer>.<run_id>.time`), so no other run
  can write to it.
- Judge a reviewer only after **its own** dispatch has finished: the Bash call
  returned, or for a backgrounded dispatch, its background task completed.
  Never infer that from a file another process can write. Output that is still
  missing its `REVIEW_COMPLETE` line while the dispatch is running is a
  reviewer still at work, not a failed one.

The output file needs the same care, and `coreview-reviewer-gate.py classify`
enforces it from the stamp file (`--stamps`). Capture to
`<reviewer>.<run_id>.out`, as the rendered line does, never a fixed path: a dispatch's redirect opens the
file only when the reviewer starts, after the input lock, so until then a
fixed path holds an earlier run's complete review. The symptom is a reviewer
whose findings name files the diff never touches, read while its dispatch was
still waiting, with its real review landing in the same file minutes later.
`classify` prints `pending` while the stamp file lacks its closing line, and
`stale` when the output was last written before the opening stamp. The stamps
are whole seconds, so `stale` catches only output written before the dispatch
began; output another run wrote to a reused path after that is invisible to
it. The per-run name is the guard, and the check is the backstop.

- Record `failed` with its reason. If the reason is `no output` and the
  dispatch's own stderr says `skip this reviewer`, record a lock skip instead.
- Send only `ran` output to reconciliation. For `verdict=missing`, keep its
  findings and note the missing verdict. A nonzero CLI exit or fatal
  diagnostic overrides a verdict. Codex's per-run `.err` capture keeps
  startup diagnostics available for classification beside its review text.
  For Codex `reason=pinned model unservable`, show **Codex failed — pinned model
  unservable** on the reviewer report line, including in non-interactive
  runs. Use the classifier's reason without quoting captured diagnostics.

A ledger row, once written, is never replaced: the ledger is append-only and
synced between machines as plain rows, and its dedup on `(host, run_id)` is
what makes a retried record safe. So classify before recording, and record
nothing for a reviewer still `pending`.

## Save the run decisions

Use `co-review-record-inputs.py` at the absolute plugin path that SKILL.md
renders. The commands below share the same `--run-id` from `mint` and use
`$HOME/.claude/co-review-input/record` by default. Each saved decision can be
replayed with the same values. Use `--replace` only to correct an actual
decision on commands that support it. The pinned identity and labels are fixed.
Capture the run ID and reviewed SHA for the caller as soon as the default PR
round starts, including when it later stops early.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" mint
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" init --run-id <id> --repo <owner/name> --head-sha <sha> --pr <n> --metadata <step-3-json> --invoked-at <epoch> --coordinator-model <model>
```

`--coordinator-model` is this session's model. Pass `--post` and `--non-interactive` as applicable. For local reviews use
`--local --base-sha <sha> --diff-lines <n>` instead of `--pr` and
`--metadata`. Use the base and size of the diff actually reviewed.

- `reviewer --run-id <id> --name <name> --disposition <state>` saves each
  reviewer's measured `--stamps <file>` or `--duration-s <seconds>`, plus its
  `--model`, `--command` and `--reason` when known. On a routed reviewer pass
  `--route` and `--requested-model`. Its actual `--model` is present only when
  it ran. Use `--ready-at` and `--ready-disposition` for measured readiness.
  The main review is `claude`, CLI reviewers use their config names, the
  book subagent is `book`, and GitHub bots use `bot:<login>`. Bot aliases are
  normalized by the recorder.
- `label --run-id <id> --label "Reviewer A" --reviewer <name>` saves each
  blind label as you assign it. For a human use `--human` instead of a name.
  Supply `--context diff|repo|null` when known, but omit it for codex: its
  dispatch saved what it could read, and `label` fills that in and refuses a
  `--context` that disagrees. Keep the mapping private from
  the reconciler. Save an agent label for every reviewer that ran, including
  bots and reviewers with zero findings. Each counted reviewer needs its own
  label before success can be published.
- `timing --run-id <id> --prereqs-ready-at <epoch>` saves the time when
  non-review inputs became ready. Take the stamp as soon as the last of them
  is ready, even while reviewers still run. Use `timing --run-id <id>
  --reconciled-at <epoch>` with the time the reconciler returned.

## The coordinator and the reconciler

The run records two models. `coordinator_model` is the session running the
review. `reconciler_model` is the model that produced the verdicts. They differ
when the coordinator hands reconciliation to a child on another model, such as
a Codex session that dispatches an Opus reconciler.

**Plan the reconciler before step 4.** Decide which model will reconcile, and
whether its path can run now. A `co-review-reconciler` subagent inherits this
session's model and is always available. A child on another model or harness
is available only when the host confirms it can dispatch that model now, such
as a provider listed by the host's capability check. When you cannot confirm
it, plan it as unavailable. If no run is initialized yet (the `--local`
flow), `mint` and `init` it first per
[Save the run decisions](#save-the-run-decisions). Save the plan:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" reconciler-plan --run-id <id> --model <planned model> --available|--unavailable
```

Its receipt prints the `--reconciler-model` and `--reconciler-available` flags
that step 4's `co-review-trial.py candidates` takes. Pass those: the planned
reconciler's model, even when it is also the coordinator's. An unavailable plan enrolls no reviewer.

**Record the reconciler that ran.** Once the reconciler returns, save the model
that produced the verdicts:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" reconciler --run-id <id> --model <model>
```

- For a dispatched child, take the model from the child's execution metadata,
  never from the model you requested. A subagent that inherits this session's
  model ran on this session's model.
- If the planned path failed and another reconciler ran, record the model that
  ran. The receipt notes that it differs from the plan.
- If the metadata names no model, pass `--unknown` instead of `--model`. The
  run then records `null`, never the planned or requested model.

`build` and `finish` refuse a run with no `reconciler` decision. Runs recorded
before `coordinator_model` existed have no such field, and the stats still read
them.

## Record on return

Save the original reconciler array with `findings --run-id <id> --findings
<reconciler.json>`, and the model that produced it with `reconciler`
([above](#the-coordinator-and-the-reconciler)). After the tree-state check, record before presenting or
applying any fixes, in all modes.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" finish --run-id <id> --pr <n> --head-sha <full-reviewed-sha> --record-only
```

Omit `--pr` under `--local`. The call checks the current PR head and rebuilds
all three recorder inputs from saved decisions before accessing the ledger.
Use the path as rendered in SKILL.md. Run unsandboxed when the sandbox
blocks the ledger write or the PR head read.

Report `ledger ✅` with the `RECORDED:` receipt (including a duplicate
receipt on retry). On failure, report `ledger ❌` and the error. Preserve
the saved decisions and retry the same command after fixing any missing or
invalid inputs. The recorder deduplicates by host and run ID. The generated
files can survive a failed invocation, so use a fresh successful receipt
before proceeding to the PR stamp. Exit 3 with `LEDGER: failed after input
preflight` means only the ledger step failed. At step 8, still run the early
stamp and coverage status after that outcome. Other nonzero exits mean the
inputs or PR head failed preflight. In the default disposition, replace an
outstanding pending status with failure on the reviewed SHA in that case.

Copying rows to other machines is a separate flush, never part of the review:
[`scripts/co-review-ledger-sync.py`](../../../scripts/co-review-ledger-sync.py),
run at session end by the plugin's `SessionEnd` hook, by `/co-review-stats`,
and by hand. Don't run it from a review.

When aggregate reviewer scores were already in this session's context before
the run started, add `scores were in context, discount this run` to the ledger
entry on the reviewer line.
