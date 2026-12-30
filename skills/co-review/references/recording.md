# Recording a run

What the driver records, and how to report it. Every reconciled run appends one run
record and its graded findings to the reviewer ledger, `~/.claude/co-review/findings.jsonl`.
`co-review-round.py` makes every write, through
[`scripts/co-review-record-inputs.py`](../../../scripts/co-review-record-inputs.py) and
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

`launch` saves the plan: your own review (`claude`), every configured reviewer, the
skipped ones included, and the bot. `collect` settles each one:

- **ran**: only this output goes to reconciliation.
- **skipped**: excluded before it started, by selection, availability, approval, a gate,
  the input lock, or a host that refused the launch. A bot nobody requested is skipped too.
- **failed**: it ended without a complete review, or its output is stale. An auth failure
  is a ledger failure and counts as a coverage skip.
- **timed-out**: its deadline passed. So is a requested bot that misses its own.

For codex it also saves `model_reason` and, when the change was profiled, `task_label`:
[why that model ran](codex-model.md). Older rows have neither.

Join each review through its harness before you report its outcome, the book subagent and
host-managed children included. Never report a skip for a reviewer whose result is missing.
A `failure` in coverage still permits reconciliation of the reviews that ran. Delivery uses
the separate [hand-off gate](../../deliver-task/references/final-head.md#require-a-completed-round),
so include the run ID and the reviewed SHA in your hand-off.

## Timing every reviewer

`duration_s` is wall-clock seconds from dispatching a reviewer to having its result, from
two `date +%s` stamps.

- **A CLI reviewer** is stamped inside its own command line, before the input lock and
  after the review. The stamps need `Bash(date:*)`. `SKILL.md`'s `allowed-tools` grants it
  when `/co-review` opens the turn; otherwise it is a shared settings rule in
  [`permissions.md`](permissions.md). It is not optional: a call is approved only when
  every segment is, so a denied stamp takes the reviewer's dispatch down with it.
- **A hosted child** is stamped by its `stamp_first` line, which you run before the launch.
- **Your own review** is the two times you give `collect`.
- **`null`, never a guess:** a reviewer that was never dispatched, a GitHub bot, or a
  missing stamp. For a missing one, add `duration unmeasured` to that reviewer on the
  reviewer line.

### Why the stamp file carries the run id

A path named only for the agent is the same file for **every** co-review run
on the machine, in any repo and any session. That is why the reviewer input carries the
run id, and why a fixed `<INPUT>` is held under a lock. A stamp file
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

`collect` acts on what `classify` says. For `verdict=missing` it keeps the findings: note
the missing verdict. A nonzero CLI exit or fatal diagnostic overrides a verdict. For Codex
`reason=pinned model unservable`, show **Codex failed — pinned model unservable** on the
reviewer line, including in non-interactive runs.

A ledger row, once written, is never replaced: the ledger is append-only and
synced between machines as plain rows, and its dedup on `(host, run_id)` is
what makes a retried record safe. So `collect` settles no reviewer still `pending`.

## The coordinator and the reconciler

The run records two models. `coordinator_model` is the session running the
review, which you name to `prepare`. `reconciler_model` is the model that produced the
verdicts. `record` reads it from the child's transcript. When that names none, as on T3,
pass `--model` with the model the host says ran, never the one you requested.

## Report the ledger

`record` writes the ledger before you present or apply any fix, in every mode. Report
`ledger ✅` with its receipt (a duplicate receipt on a rerun is fine). On a failure, report
`ledger ❌` and the error, and run what `next` says: the saved decisions are kept.

Copying rows to other machines is a separate flush, never part of the review:
[`scripts/co-review-ledger-sync.py`](../../../scripts/co-review-ledger-sync.py),
run at session end by the plugin's `SessionEnd` hook, by `/co-review-stats`,
and by hand. Don't run it from a review.

When aggregate reviewer scores were already in this session's context before
the run started, add `scores were in context, discount this run` to the ledger
entry on the reviewer line.
