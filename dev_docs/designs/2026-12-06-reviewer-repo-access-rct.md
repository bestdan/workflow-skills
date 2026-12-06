---
created: 2026-12-06
status: proposed
---

# Reviewer repo access: a randomized trial

Only the codex CLI reviewer is randomized. In half of eligible runs, codex
can read a snapshot of the reviewed repository. The main agent and other
configured reviewers, including agy, use their usual inputs in both arms.
We expect codex to discard more mistaken findings and preserve or increase
its useful findings by checking callers and surrounding code. Those checks
may take time and consume tokens. Measure both costs alongside the grades.

The proposed reconciler panel follows this trial so it can reuse the snapshot
and `context` field with stable reviewer inputs.

## Why

The reviewer ledger (`~/.claude/co-review/findings.jsonl`, 797 runs and 5,338
graded findings through run timestamp 2026-12-06 15:05:26 UTC) gives the
following selected comparisons by `reconciler_model`. Each row has n ≥ 15.

| Reconciler                  | Reviewer        |    n | wrong | high |
| --------------------------- | --------------- | ---: | ----: | ---: |
| claude-opus-5-5             | `claude` (main) |  877 |    3% |  48% |
| claude-opus-5-5             | `codex`         |  732 |   23% |  28% |
| claude-opus-5-5             | `agy`           |  437 |   19% |  28% |
| claude-opus-5-5             | `copilot`       | 3373 |   34% |  13% |
| claude-opus-5-5             | `crush`         |  456 |   38% |  18% |
| claude-fable-5-2            | `claude` (main) |   46 |    2% |  15% |
| gpt-6-astra (Codex session) | `codex`         |   19 |    0% |  79% |

A finding raised by two reviewers counts once in each reviewer’s row.

Under the Opus grader the main agent has the lowest wrong share among the
reviewers shown. Two explanations fit the observation.

- **Grader self-preference.** The reconciler inherits the main session’s
  model and may favor findings from its model family.
- **Context advantage.** The main agent can check whether a caller reaches a
  flagged path. The CLI rubric forbids filesystem exploration, and grok and
  crush use dedicated working directories outside the repo.

Random assignment isolates the effect of offering repo access to codex on
these grades. The later panel can then compare graders on a stable input.

## Why the CLI reviewers are diff-only today

| Reason                                                                                | Recorded in                                   | How the trial keeps it                                                        |
| ------------------------------------------------------------------------------------- | --------------------------------------------- | ----------------------------------------------------------------------------- |
| Memory-backed agents wander, and with no diff agy reviewed a stale prior conversation | `skills/co-review/SKILL.md`, the pointer note | The prior-memory prohibition stays. Only codex is enrolled                    |
| Grok and crush discover project configuration from their working directories          | `reviewers/grok.md`, `reviewers/crush.md`     | Use a confined snapshot reader. Grok and crush keep their existing dispatches |
| Cloud reviewers send what they read to their provider                                 | `reviewers/grok.md`                           | Require operator opt-in per repo and exclude `--post`                         |
| Each dispatch is an exact-match allow rule                                            | `references/permissions.md`                   | Verify the rule for each trial dispatch                                       |

The codex playbook pins `gpt-5.6-terra` and runs `codex exec --sandbox
read-only` from the checkout. Both its exact-match pointer and the rubric on
stdin forbid filesystem exploration. The current run record cannot tell us
what project instructions the CLI loaded at startup.

## Machinery

### The snapshot

The proposed `co-review-snapshot.py` builds a private, disposable directory
of ordinary files. Export committed blobs from the exact reviewed head.
A linked checkout exposes a `.git` pointer into the live repository, and
checkout machinery can run hooks or filters before any paths are stripped.

Under `--local`, freeze the input once. Capture HEAD and the final working
bytes of tracked changes relative to **HEAD**, including staged and unstaged
changes, renames and deletions. Include the same nonignored untracked paths
collected for the local review. Derive the merge-base review diff and the
snapshot from this capture, with the usual generated-file filtering on the
reviewer diff. Applying that displayed diff to HEAD would replay committed
changes. If the capture changes underneath the builder, discard it before
dispatch. Read only regular files without traversing links or submodules.

Apply the exposure policy to the final tree, including local additions. Omit
Git metadata and agent configuration at every depth, including `.git`,
`.claude`, `.codex`, `.agents`, `.grok`, `.crush`, `.mcp.json`,
`crush.json`, `.crush.json`, `crushrc` and `.crushrc`. Launch from a neutral
directory with trusted configuration and project instruction discovery off.
Expose convention files such as `AGENTS.md` and `CLAUDE.md` only as data on
an explicit read. The only reviewer file tool lists and reads ordinary files
beneath this export. Enforce that boundary outside the model, with shell,
project hooks and unapproved tools, including configured MCP servers, disabled. A read-only sandbox alone
can still read unrelated files.

The builder owns cleanup. Release the per-run export when its reader exits,
including setup failure, timeout and cancellation. On restart, reclaim only
expired exports owned by the builder after confirming no reader is active.
Before enrollment, exercise both arms with the pinned CLI. Confirm a known
file can be read only in treatment, an outside canary is inaccessible in
both, local changes match the capture and interruption releases the export.

### Recording and dispatch

Use a durable trial enrollment record keyed by `(host, run_id)`. The ordinary
recorder appends a run and its findings **after** reconciliation, skips a
duplicate key and can drop individual findings with unmapped labels. Writing
a placeholder run through it would suppress the final grades. Join the two
records after completion and retain the assignment even if recording fails.
See [the recording contract](../../skills/co-review/references/recording.md)
and [the recorder](../../scripts/co-review-record.py).

Add validated `arm` (assigned `diff` or `repo`, otherwise null) and `context`
(access actually offered, `diff` or `repo`, null if never dispatched or
unknown) to reviewer metadata. Historical rows have no measured context or
assignment. A successful treatment dispatch counts as offered even when codex
chooses to make zero reads.

Use the same neutral launch configuration, model pin, conventions, review
criteria, diff bytes and deadline in both arms. Control receives the current
diff-only instructions and no file reader. In treatment, change the access
clause in **both** the pointer and the stdin rubric to permit the confined
reader for premise checks. Keep the prohibitions on commands, writes and
prior memory. Ship and verify the matching dispatch permission rules.

## Protocol

Enroll interactive and unattended own-repo reviews where codex was selected
and the primary reconciler uses `claude-opus-5-5`, the grader used for sizing.
Require operator-controlled opt-in for sending the permitted source tree to
the provider. Resolve `repo_access_trial: [codex]` outside the candidate
checkout and reject repo-supplied consent. Exclude `--post`, runs without
codex and pre-dispatch skips known before assignment. Freeze eligibility
before revealing an arm.

Allocate each eligible run independently with probability ½. The allocator
atomically claims one of **570 slots total** across participating
hosts and persists the run identity, order, reviewed input identity and arm
before setup or dispatch. Use the low bit of the last digest byte of HMAC-SHA-256, keyed with a
trial-specific random key, over the UTF-8 trial version, host and run ID
separated by NUL bytes (1 assigns `repo`). Publish the key’s SHA-256 digest
before enrollment and reveal the key for audit after closure.
Mint the ID once per review and reuse its assignment on retry. An abandoned
or failed assignment consumes its slot. Arm sizes can differ at closure.

Keep the arm, command, snapshot path and read logs out of the reconciler's
input. Preserve relative source citations and use the same neutral labels,
access to the reviewed state and premise checks in both arms. A citation to
an unchanged caller may reveal treatment or persuade the grader. The outcome
therefore measures a change in reconciler grades, including the value it
places on verifiable evidence. Independent factual accuracy would require a
separate reference judgment.

### Outcomes

Analyze by **assigned arm**, including setup failures, crossovers, timeouts
and successful runs with zero findings. Count each deduplicated graded
finding whose `sources` contains codex once, including shared findings.

- **Primary** — total codex `wrong` grades divided by all codex grades in the
  arm. A run producing no findings adds zero to both counts. Report the
  denominator so a change in the mix of findings is visible.
- **Useful yield** — total codex `high` grades divided by all assignments in
  the arm. A verified empty run contributes zero highs. Report the change in
  either direction. A reviewer can lower its wrong share by reporting fewer
  findings overall, so the share alone cannot show how many useful findings
  reach the user.
- **Operational failure** — assignments that fail setup, time out, are abandoned or
  return no usable reviewer result divided by all assignments. Use one 15-minute
  deadline in both modes, from assignment through setup to reviewer result.
  Count each failed assignment once and record its reason separately.
- **Elapsed time** — compare median and 90th-percentile seconds for codex
  from assignment through result or failure, including snapshot preparation.
  Record preparation and CLI dispatch time separately. Also time co-review
  from invocation to the first reconciled report, before user decisions or
  fixes. Reviewers run in parallel, so extra codex time may add little to
  the user's wait. Report timeouts, missing timings and runs that produced
  no report separately.
- **Token consumption** — compare mean input and output tokens per codex
  assignment using CLI-reported usage summed over its model calls, including
  any retries. Record cached input separately when available. Record a
  verified pre-model failure as zero and missing usage as unknown. Give the
  measured count per arm and label means based on partial coverage.
- **Other secondary outcomes** — `not-applicable` and `out-of-scope` shares,
  findings and `unique-high` per assignment.

Verify that every assignment has a terminal disposition and every returned
finding has a grade or a documented duplicate. Recover missing grades from
the frozen inputs under the same blinded contract. Unresolved recording or
grading loss is missing data. Report it by arm and withhold adoption if a
decision metric cannot be reconstructed.

### Sample size

In the dated ledger cut above, 171 of 732 codex findings under Opus were
`wrong` (23.4%). For planning, restrict further to the specified codex model
and count all dispatched attempts, including failures. From October 18 to the
cutoff, 693 attempts produced 720 graded findings, 171 wrong. That is 1.04
findings per attempt and 1.61 per nonempty run (448 runs).

Of the 678 attempts recorded as `ran`, 665 have a measured CLI duration.
Their median was 39 seconds and their 90th percentile was 113 seconds. These
historical values cover codex dispatch through return. The concurrent control
arm supplies the comparison for both latency and token use.

For 23% versus 13%, two-sided α = 0.05 and 80% power, the usual two-sample
normal approximation needs 230.52 independent findings per arm. With
`m` findings in a run, the finding-weighted cluster size is
`Σm² / Σm = 1514 / 720 = 2.103`. The design effect for the pooled proportion
is approximately `1 + ICC × (2.103 − 1)`. At ICC 0.22 this is 1.243, or 276
assignments per arm. The one-way unequal-size ANOVA estimate on the nonempty
runs is 0.251, giving 1.277 and 284 assignments per arm. Round to **570 total**
for approximately 285 per arm. This calculation assumes similar yields and
clustering across arms. [Unequal cluster sizes and design effects](https://pubmed.ncbi.nlm.nih.gov/16943232/)

This powers the primary comparison alone. In the planning cohort, the
per-attempt high count had SD 0.614. With equal true yields and 285 per arm,
the standard error of their difference is about 0.051. A two-sided 95%
lower bound would clear −0.1 only about half the time. In the 30 days before
the cutoff the ledger contained 499 matching attempts across all repos.
Calendar time depends on eligible, opted-in traffic.

### Analysis and safety look

At closure, the proposed `co-review-stats.py --trial repo-access` reports
each arm and the difference `repo − diff` for each metric. For the
primary and yield intervals, bootstrap whole assignments within each arm,
including zero-output runs, and recompute the pooled ratios each time. Use
the same run resamples for secondary intervals. Use
10,000 draws, seed 20261206, and the 2.5th and 97.5th percentiles. An arm
with no graded findings has an undefined primary result and cannot pass.
Report a 95% Newcombe score interval for the difference in failure proportions
even when one arm has zero failures. Report repo-specific counts and repeat
the primary comparison standardized to the overall enrolled repo mix where
both arms have findings. Check sensitivity to repeat reviews of a PR by
retaining the first enrolled review of each identifiable PR.

Take one safety look at the first 50 **assignments in enrollment order** in
each arm. Wait for their operational outcomes, including slow runs, and
inspect only the observed failure proportions. If treatment exceeds control
by more than 10 percentage points, pause enrollment, finish accounting for
in-flight assignments and investigate. Resume the same cohort only after an
external incident resolves with the frozen protocol intact. A protocol
change closes the cohort. There is no interim efficacy decision.

### Decision and freeze

Adopt repo access for codex in opted-in repos only when all three hold:

1. The upper end of the primary 95% interval is below zero.
2. The lower end of the 95% interval for high findings per assignment exceeds
   −0.1. One fewer high finding per ten reviews is the proposed maximum
   tolerable loss. The expected effect is flat or positive.
3. The **observed** increase in operational failures is at most 5 percentage
   points. This operational threshold can pass while its interval includes a
   larger increase.

Otherwise retain the diff-only default. Report inconclusive results separately
from evidence of harm. Publish the run accounting, arm estimates, intervals
and decision as a dated record under `dev_docs/research/`. Report the
additional seconds and tokens alongside the quality changes. The proposed
rule sets no separate adoption threshold for either cost.

Before the first slot, version the eligibility, allocation and stopping rules,
both CLI invocations and versions, reviewer and grader models, rubrics and
conventions, diff and snapshot policy, tool permissions, shared deadline,
grade mapping, analysis and thresholds. If a material change is required,
close and report the interrupted cohort. Start any revised trial under a new
version and sample target. Only a complete cohort under one frozen protocol
can authorize adoption.

## After the trial

Report which repos, modes and grader the result covers. If codex earns repo
access, retain per-repo consent. The next candidate is agy, after verifying a
fresh session with memory off. Its baseline and failure modes warrant a
separate trial. Copilot, grok, crush, devin, the main agent and `--post` are
outside this experiment. The reconciler panel can reuse the snapshot once
the trial closes.
