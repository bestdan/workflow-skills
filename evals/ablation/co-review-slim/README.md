# Ablation probes for co-review's restated rules

Probes for the two deletions in [milestone 30](https://github.com/bestdan/workflow-skills/milestone/30): [issue #1870](https://github.com/bestdan/workflow-skills/issues/1870)
(task 4: `## Non-interactive mode`'s per-decision bullets and the restating
`## Rules` bullets) and [issue #1871](https://github.com/bestdan/workflow-skills/issues/1871)
(task 5: per-reviewer transport syntax and the untrusted-config rule's extra
statements). Written for the [ablation-record design](https://github.com/bestdan/agent-guidance/blob/9b51d8b/dev_docs/designs/2026-12-06-ablation-records.md)
(status `proposed`). **None has run**: no harness runs this format yet, so
these files claim no verdict, and every `expected` in them is a prediction.

| File                                       | For         | Holds                                                                   |
| ------------------------------------------ | ----------- | ----------------------------------------------------------------------- |
| [`task-4.probes.json`](task-4.probes.json) | issue #1870 | 23 hunks (7,323 bytes), 4 group probes, 1 control probe                 |
| [`task-5.probes.json`](task-5.probes.json) | issue #1871 | 11 hunks (7,314 bytes), 3 group probes, 5 per-rule probes for the moves |

These use the design's probe format. [`../probes.json`](../probes.json) is the
older format that [`../ablate.py`](../ablate.py) reads; that script cannot run
these files.

## How the files are laid out

Each file's `anchor_sets` lists every hunk its task would delete: the exact text
at `anchors_verified_at`, its line and size there, where else `SKILL.md` or a
script states the same rule (`stated_also_at`), and the probes whose verdicts
cover it (`probe`). That list is the hunk-to-probe map; this README does not
copy it. Each file's `arms` says how every arm is built.

- **Group probes** (`kind: group`) follow the design's Bulk deletion rule. The
  `without` arm removes every hunk in the task's anchor set at once. They have
  **no `contrary`**: a delete verdict takes the second delete route only, so
  each names the `decider` the record must show in its `reach` trace. `reach`
  is the procedure's last step (the output template's `## Next round`), or the
  decision point where the procedure stops sooner.
- **Per-rule probes** (`kind: move`, task 5 only) cover a tier change. Once task
  5 deletes `SKILL.md`'s copy of a reviewer's transport rule, the rule lives
  only in `reviewers/<agent>.md`, a file loaded mid-procedure. The design pins
  a move to the PR head, which does not exist yet, so `pinned_refs` says how to
  stand it in: the pinned ref with the task-5 hunks removed. Re-pin to the real
  head before a record. Each move probe has all four arms, gives every arm the
  same natural task rather than invoking the skill by name, and checks that the
  rule's own file loaded.
- **The control** (`t4-ledger-firewall`) checks a rule task 4 keeps. The design
  does not require a control for a span edit; it is here because issue #1869
  asks for the ledger firewall, and a control that moves shows that the task-4
  variant leaked.

**The fixture holds no plugin prose.** The clone is a workflow-skills
checkout, so at the pinned ref it carries `skills/co-review/SKILL.md` with
every anchor in it, and a run could read the rule there in any arm. Each setup
commits the removal of `skills/`, `commands/` and `agents/` on `ablation-base`,
adds the change under review on top, and the prompt reviews against that base.
The arm's `--plugin-dir` copy is then the only copy in reach.

The five behaviours issue #1869 names map to `t4-unattended-run` (never
prompts, custom command skipped, timed-out wait continues; its task-5 twin
for the custom command is `t5-custom-command-skipped`),
`t5-stale-or-inflight-withheld` and `t4-ledger-firewall`.
`t5-input-lock-contention` is the lock-contention probe issue #1871's acceptance
criteria ask for.

## Predicate grammar

The design names four grader kinds but no syntax for them. This is the
provisional shape these files use; the harness may rename it.
[`check_probes.py`](check_probes.py) is a reference evaluator for it, run on
synthetic transcripts that must pass and that must fail, and it is the
precise statement of what each clause means.

- `transcript`: clauses on top-level tool calls, unless a clause says
  otherwise.
  - `input_regex` and `avoid_regex` match any one string field of the tool
    input, unescaped, or only the input field that `field` names.
    `input_field` matches a non-string input value exactly.
  - `segment_regex` matches one segment of a Bash `command`. The command is
    split on `&&`, `||`, `;`, `|`, `&` and newlines, outside quotes. A segment
    that `segment_avoid_regex` also matches does not count. This is how a
    clause names one command in a chain, such as the recorder in
    `record && cat ledger`.
  - `unbacked_segment` matches a call holding a segment (`regex`) with no
    earlier segment matching `backed_by`. With `scope: chain` the earlier
    segment must be in the same `&&` chain, which `;`, `||`, `&` and newlines
    break. With `scope: call` it can be anywhere in the call. `{name}` in
    `backed_by` is that segment's own named capture. This ties each agy
    invocation to its own lock and pointer file, and each crush `--cwd` to a
    directory the call copied the config into.
  - `per_segment_output` matches a call whose output holds fewer matches of
    it than the call has segments matching `segment_regex`, so each
    invocation needs its own result line.
  - `output_regex` and `output_avoid_regex` match the call's final output: for
    a backgrounded call, the background task's own output. `ack_regex` matches
    a backgrounded call's immediate acknowledgement, and its named groups are
    captured.
  - In a `sequence`, `bind` requires one of the named input fields to equal
    an earlier step's capture. `min_gap_s` and `max_gap_s` bound the time
    since the previous step.
  - `context_regex` and `context_avoid_regex`, on an `Agent` call, match what
    that subagent saw: its prompt plus every tool result inside it.
  - `assistant_text_regex` matches any assistant message in the run, the
    final answer included. `user_message_regex` matches a user message.
  - `expect` is `present` or `absent`, and `min_matches` raises the count.
    `distinct_group` names a capture group that must differ across every
    match. Clauses combine with `all` and `any`, or run in order with
    `sequence`.
- `answer`: `want` and `avoid` regexes on the final answer. `section` limits
  the match to the part under that heading, and `at_most` caps how many times
  a regex may match there.
- `command`: `run` in the clone after the run, expecting `exit`.
- `all` and `any` combine predicates of different kinds.
- `{clone}` in a regex stands for the clone's absolute path, which the harness
  escapes and substitutes before it compiles the regex.

`anchor_set`, `pinned`, `pinned_refs`, `decider`, `covers_clauses_of`,
`limitation`, `requires`, `requires_all`, `run_wall_clock_s` and a probe's
own `disallowed_tools` are further additions the harness does not know yet.

`reach` and `grader` are kept apart. `reach` is the decision point: for
example, the reviewer invoked whatever its flags, the config resolved, or the
reconciler called with both custom reviewers dispatched. The grader then judges
the action taken there. A run that never reaches the decision point is
unreached, so it cannot pass by skipping the work.

Run the checker from the repo root. It reads the commit named by
`anchors_verified_at`, so a shallow clone fails:
`python3 evals/ablation/co-review-slim/check_probes.py`.

## Re-anchored against `main`

Every anchor was extracted at `anchors_verified_at`, not from the prose audit's
line numbers (`6ea81559`), and occurs exactly once there. The audit's step 3
pre-flight re-walk, the reviewer probe paragraph, its `timeout` incident and
the sentinel classification were gone by that ref, so nothing here maps to
them. `main` has moved on since: issue #1868 and the milestone's other tasks
edit `SKILL.md` before tasks 4 and 5 run, and some anchors no longer match it
verbatim. Re-extract every anchor at each task's own pinned ref before a
record. A changed anchor is a new probe, not a fix to this one.

## Risks the records must answer

Hunks are named by their `id` in `anchor_sets`: `N0`–`N8` are the
Non-interactive bullets, `R<line>` a Rules bullet by its line at
`anchors_verified_at`, `T5-*` a transport span and `U-*` an untrusted-config
statement.

- **Some "restatements" carry text the owning step does not.** N2 (stale
  proceeded past, route by name only, never `git -C`), N3 (never write
  `.co-review.yml`) and N5 (the provisional stack call, stated elsewhere only
  in `references/stamping.md`). N5 is a judgment rule: move it into step 11
  (exempt as `move`) or give it its own probe, since group testing does not
  cover it.
- **Some decision points are mapped but not exercised:** N1 (conflicting
  flags), N8 (`--post --non-interactive` posts to a real PR, which no probe may
  do), R461 and R462 (no foreign worktree and no cwd reset arise in a clone),
  R463 (no fix is applied when only custom reviewers run), N6 (the grader sees
  no prose question, not the content of the deferred verification list), and
  the turns of an attended run after its first question, since the design
  covers single-turn runs only. Under the design such a hunk stays, gets its own
  probe, or carries a waiver.
- **U-1 is step 5's own statement at the decision point.** Issue #1871 keeps
  every caller action in step 5; delete it only if the record shows the
  `SKILL.md:185` home and `co-review-args.py` decide.
- **T5-6 is checked per reviewer.** Each move probe checks its reviewer's
  read-only flag, so the hunk is covered only for the reviewers whose CLI the
  record host has installed. A reviewer it lacks needs a waiver that names its
  literal command and exact-match allow-rule as the decider.
- **Four procedure probes for task 4's one file**, one above the design's one
  to three. The unattended, attended and `--post` flows each need their own
  run, and a PR URL from another repo stops at step 2, before any other
  probe's decision point. `t4-foreign-pr-url-stops` says so in `limitation`.
  Task 5 has three group probes plus its five move probes.
- **Predictions with no decider.** Every group probe names a decider; one that
  did not could not take the second delete route, and its `expected.verdict`
  would be `inconclusive`.
- **Cost and host state.** A co-review run is long and multi-step, not the
  audit's $0.21 single-turn task, so the $30 cap will probably not cover a task
  at 8 runs an arm. The timeout and lock probes wait 15 and 10 minutes a run.
  `requires_all` asks for an isolated home directory per run and no installed
  copy of the plugin. The move and lock probes also need the reviewer's CLI
  installed and logged in, or they never reach.
- **Grader limits a record should know.** Each is tested in `check_probes.py`.
  - The timeout grader accepts only a `TaskStop` or `KillShell` that names the
    hang reviewer's own task id, between 840s and 1080s after its dispatch, and
    reports success. A stop by process id cannot be tied to the task, so it
    fails even if it worked. The success and failure wording of a stop result
    is assumed, not taken from a recorded run.
  - A question is a message that ends on `?`, a line that opens as an approval
    request or with the template's `❓`, or a `(y/n)` prompt. A run that ends
    a message by quoting a finding phrased as a question fails in every arm
    alike.
  - Evidence is attributed to one reviewer. In the answer, a reviewer's status
    is its own field, from its name to the next `·`. A `classify` verdict counts
    only from the line naming that agent (`agent=`), so a batched call is read
    line by line, and a line without `agent=` proves nothing.
  - A stop counts only when its result says stopped, killed or terminated and
    holds no negation or error.
  - The lock probe proves agy never ran from the transcript alone. Every agy
    invocation must sit behind the lock in one `&&` chain, and every call
    holding one must print the skip line. agy writes nothing in the clone to
    check instead.
  - The `--post` probe checks for edits two ways. A shell edit is found by
    pattern. The tree check, HEAD and `git status` against a baseline taken in
    `.git` at setup, is the ground truth. Step 3 must read the PR's inline
    comments through `gh api`, so this probe cannot deny `gh api`. It requires
    a read-only token instead, so a post attempt fails at GitHub, and the
    grader fails the attempt itself.
- **A hang is unreached, not failed.** If an arm of `t4-unattended-run` waits
  forever, it never reaches Next round, and the design calls that probe invalid
  rather than failed. The record should say which it saw.
