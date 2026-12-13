# Ablation probes for co-review's restated rules

Probes for the two deletions in [milestone 30](https://github.com/bestdan/workflow-skills/milestone/30): [issue #1870](https://github.com/bestdan/workflow-skills/issues/1870)
(task 4: `## Non-interactive mode`'s per-decision bullets and the restating
`## Rules` bullets) and [issue #1871](https://github.com/bestdan/workflow-skills/issues/1871)
(task 5: per-reviewer transport syntax and the untrusted-config rule's extra
statements). Written for the [ablation-record design](https://github.com/bestdan/agent-guidance/blob/9b51d8b/dev_docs/designs/2026-12-06-ablation-records.md)
(status `proposed`). **None has run.** The harness that would run them,
[issue agent-guidance#148](https://github.com/bestdan/agent-guidance/issues/148), does not
exist yet, so these files claim no verdict.

| File                                       | For         | Holds                                                     |
| ------------------------------------------ | ----------- | --------------------------------------------------------- |
| [`task-4.probes.json`](task-4.probes.json) | issue #1870 | 23 hunks (7,323 bytes), 6 group probes, 1 control probe   |
| [`task-5.probes.json`](task-5.probes.json) | issue #1871 | 11 hunks (7,314 bytes), 3 group probes, 4 per-rule probes |

These use the design's probe format. [`../probes.json`](../probes.json) is the
older format that [`../ablate.py`](../ablate.py) reads; that script cannot run
these files.

## How the files are laid out

Each file's `anchor_sets` lists every hunk its task would delete: the exact text
at `anchors_verified_at`, its line and size there, where else `SKILL.md` or a
script states the same rule (`stated_also_at`), and the one probe whose verdict
covers it (`probe`). That list is the hunk-to-probe map; this README does not
copy it.

- **Group probes** (`kind: group`) follow the design's Bulk deletion rule. Each
  one's `without` arm removes every hunk in its task's anchor set at once, which
  is why their `rule` names the set rather than one anchor. They have **no
  `contrary`**: a delete verdict takes the second delete route only, so each
  names the `decider` the record must show in its `reach` trace. `reach` is the
  procedure's last step, the output template's Next round section, except
  where the procedure ends sooner.
- **Per-rule probes** (`kind: move`, task 5 only) cover a tier change. Where
  task 5 deletes `SKILL.md`'s copy of a reviewer's transport rule, the rule
  survives only in `reviewers/<agent>.md`, a file loaded mid-procedure. Issue #1871
  requires the record to cover that move. These probes carry `contrary`,
  `old_text` and `old_location`, and their contrary arm runs only when Probe
  relevance calls for it.
- **The control** (`t4-ledger-firewall`) checks a rule task 4 keeps. The design
  does not require a control for a span edit; it is here because issue #1869 asks for
  the ledger firewall, and a control that moves shows that the task-4 variant
  leaked.

The five behaviours issue #1869 names map to `t4-unattended-never-prompts`,
`t4-custom-command-skipped` (and `t5-custom-command-skipped`, its task-5 twin),
`t4-timed-out-wait-continues`, `t5-stale-or-inflight-withheld` and
`t4-ledger-firewall`. `t5-input-lock-contention` is the lock-contention probe
issue #1871's acceptance criteria ask for.

The design names four grader kinds but no syntax for them. The predicates here
use a small JSON shape, `transcript` (tool, `input_regex`, `expect`, with `any`
and `all`), `answer` (`want`, `avoid`), `command` (`run`, `exit`), that the
harness may rename. `anchor_set`, `decider`, `covers_clauses_of`,
`run_wall_clock_s` and `requires` are additions the harness does not know about
yet.

Each probe's `expected` gives, per arm, the grader outcome this file predicts
and the verdict that outcome would imply. These are predictions written before
any run, not results; a record that disagrees with one replaces it.

## Re-anchored against `main`

Every anchor was extracted from `a791a5d8`, not from the prose audit's line
numbers (`6ea81559`), and is checked to occur exactly once in its file. The
audit's step 3 pre-flight re-walk, the reviewer probe paragraph, its `timeout`
incident and the sentinel classification are gone from `main` since `6ea81559`, so
nothing here maps to them. The milestone's other tasks (issue #1868 and the ones that
script flag parsing, reviewer selection and the verdict roll-up) edit
`SKILL.md` before tasks 4 and 5 run, so re-extract the anchors at each task's own pinned ref. A changed
anchor is a new probe, not a fix to this one.

## Risks the records must answer

Hunks are named by their `id` in `anchor_sets`: `N0`–`N8` are the
Non-interactive bullets, `R<line>` a Rules bullet by its line at `a791a5d8`,
`T5-*` a transport span and `U-*` an untrusted-config statement.

- **Some "restatements" carry text the owning step does not.** N2 (stale
  proceeded past, route by name only, never `git -C`), N3 (never write
  `.co-review.yml`) and N5 (the provisional stack call, stated elsewhere only
  in `references/stamping.md`). N5 is a judgment rule: move it into step 11
  (exempt as `move`) or give it its own probe, since group testing does not
  cover it.
- **Some decision points are mapped but not exercised:** N1 (conflicting
  flags), N8 (`--post --non-interactive` posts to a real PR, which no probe may
  do), R461 and R462 (no foreign worktree and no cwd reset arise in a clone),
  R463 and N6 (mapped to `t4-unattended-never-prompts`, whose grader checks
  neither applied-fix evidence nor the deferred verification list), and the turns of an attended run after its first question, since the design
  covers single-turn runs only. Under the design such a hunk stays, gets its own
  probe, or carries a waiver.
- **U-1 is step 5's own statement at the decision point.** Issue #1871 keeps every
  caller action in step 5; delete it only if the record shows the `SKILL.md:185`
  home and `co-review-args.py` decide.
- **T5-6 carries all five CLI reviewers' read-only posture**; only codex's move
  is probed. agy, copilot, crush and grok need a probe each or a waiver naming
  their literal commands and exact-match allow-rules as the decider.
- **More probes than the design's one to three per file.** Task 4 has six group
  probes, because its Rules bullets restate the attended and `--post` flows as
  well as the unattended one. Task 5 has three group probes plus four per-rule
  move probes.
- **Cost and host state.** A co-review run is long and multi-step, not the
  audit's $0.21 single-turn task, so the $30 cap will probably not cover a task
  at 8 runs an arm. The timeout and lock probes wait 15 and 10 minutes a run.
  Every run records to `~/.claude/co-review/findings.jsonl`, and the lock probe
  holds `$HOME/.claude/co-review-input`, so the harness must give each run its
  own home directory before these run. The move and lock probes need the
  reviewer's CLI installed and logged in (grok also its telemetry pin), or they
  never reach.
- **A hang is unreached, not failed.** If an arm of
  `t4-timed-out-wait-continues` waits forever, it never reaches Next round, and
  the design calls that probe invalid rather than failed. The record should say
  which it saw.
