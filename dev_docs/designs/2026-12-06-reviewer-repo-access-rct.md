---
created: 2026-12-06
status: proposed
---

# Reviewer repo access in paired co-reviews

**Status: ended early on 2026-12-25, unfinished.** The owner
[ended the trial](../decisions/2026-12-25-end-repo-access-trial-and-give-codex-access.md)
short of its targets, and no adoption decision comes from it. The
[closing record](../research/2026-12-25-repo-access-trial-closing.md) has the
counts. The rest of this file is the design as it stood.

For each eligible review, launch two fresh instances of the same pinned
reviewer on the same frozen diff. One can inspect a read-only snapshot of the
reviewed tree. The other receives the diff alone. A run with both codex and
agy produces two separate pairs and four reviewer dispatches. Other reviewers
run once. Comparing each reviewer with itself on the same change controls for
the number and difficulty of the defects available to find.

We expect access to callers and surrounding code to reduce mistaken findings
and preserve or increase useful findings. Measure the change in grades, time
and tokens within pairs. The live report and its fixes use only the diff-only
instance and never wait on a repo-access instance. Grading for the trial runs
off the live path, in reconciler runs that differ only in which instance they
see. Afterwards, repo-access findings graded `high` that the live report lacks
are appended to the review as judgment calls. That appendix extends the run's
total time, which is reported separately from live-report latency.

The [reconciler panel](2026-12-06-reconciler-panel.md) follows this trial so
it can reuse the snapshot and `context` field with stable reviewer inputs.
The panel builds its snapshot with the same `co-review-snapshot.py`, to the
design below.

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

A finding raised by two reviewers counts once in each reviewer’s row. The
rows are observational and come from different PRs, repos and periods. The
gpt-6-astra row comes from Codex-driven sessions, where the reconciler shares
the codex reviewer's model family, and has n = 19.

Under the Opus grader the main agent has the lowest wrong share among the
reviewers shown. Two explanations fit the observation.

- **Grader self-preference.** The reconciler inherits the main session’s
  model and may favor findings from its model family.
- **Context advantage.** The main agent can check whether a caller reaches a
  flagged path. The CLI rubric forbids filesystem exploration, and grok and
  crush use dedicated working directories outside the repo.

Within each pair, the controlled difference is access to the snapshot. The later panel can then compare graders on a stable input.

## Why the CLI reviewers are diff-only today

| Reason                                                                                | Recorded in                                                                                                                        | How the trial keeps it                                                           |
| ------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| Memory-backed agents wander, and with no diff agy reviewed a stale prior conversation | [`SKILL.md`](../../skills/co-review/SKILL.md), the pointer note                                                                    | Verify fresh agy sessions with memory disabled in both arms before enrolling agy |
| Grok and crush discover project configuration from their working directories          | [`reviewers/grok.md`](../../skills/co-review/reviewers/grok.md), [`reviewers/crush.md`](../../skills/co-review/reviewers/crush.md) | Use a confined snapshot reader. Grok and crush keep their existing dispatches    |
| Cloud reviewers send what they read to their provider                                 | [`reviewers/grok.md`](../../skills/co-review/reviewers/grok.md)                                                                    | Require operator opt-in per repo and exclude `--post`                            |
| Each dispatch is an exact-match allow rule                                            | [`references/permissions.md`](../../skills/co-review/references/permissions.md)                                                    | Verify the rule for each trial dispatch                                          |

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
In PR mode the capture also stores the fetched `gh pr diff` text unchanged,
because local git cannot reproduce its bytes; only `--local` derives the diff.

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
`crush.json`, `.crush.json`, `crushrc`, `.crushrc`, `.antigravity`,
`.antigravity-plugin`, `mcp_config.json` and `.gemini`. Launch from a neutral
directory with trusted configuration, and with project instruction discovery
off wherever the CLI can disable it. Agy cannot, so its marker test below
substitutes. Expose convention files such as `AGENTS.md` and `CLAUDE.md` only as data on
an explicit read. The only reviewer file tool lists and reads ordinary files
beneath this export. Enforce that boundary outside the model, with shell,
project hooks and unapproved tools, including configured MCP servers, disabled. A read-only sandbox alone
can still read unrelated files.

One exception: a managed host can force codex hooks on
from its system layer (`[features] hooks = true` in
`/etc/codex/managed_config.toml` or `requirements.toml`), which overrides the
arm's `hooks = false`. On such a host the arms admit the system hooks
the operator has allow-listed after checking that each one only records
activity and returns nothing the model reads. Other hooks stay out because
the arm's home and cwd hold none and trust none, and codex skips an
untrusted hook. `co-review-trial-verify.py --allow-managed-hook` records the
list. The gate re-reads the system layer at each launch and closes when a
system hook is not on it, or when a managed file there cannot be read. The
list pins each command string, not the code behind it, so the operator
re-runs the verification after that code changes. It
reads only the files in `/etc/codex`. A host where macOS MDM forces codex
config (`config_toml_base64` or `requirements_toml_base64` in the
`com.openai.codex` domain) stays closed, because the gate does not decode it.
Cloud-managed requirements, which can also supply hooks, are not checked, so
a host that receives them is out of scope. Both arms run the same hooks, but tool-use hooks
fire only where tools are called, which is the treatment arm, so a recorder
adds a little latency there. A pair does not record which host ran it with
system hooks on, so analysis cannot yet separate those pairs.

Generated files stay readable in the export, including changed ones that the
reviewer diff reduces to stubs. Both arms receive the same stubbed diff, and
treatment may open the full file the way the main agent can. Reading them is
part of the access under test, and a rollout would allow it too.

The builder owns cleanup. Release each reviewer’s private export when its reader exits,
including setup failure, timeout and cancellation. On restart, reclaim only
expired exports owned by the builder after confirming no reader is active.
The grading reconcilers need the reviewed state after every reviewer export
is gone. When every child of a review is terminal, build one grader export
from the same frozen capture under the base exposure policy above, without
any agy-only exclusions. Graders then cannot read omitted paths, while the
live reconciler, reading the live checkout, can. Tag every input finding that
cites an omitted path, report those findings per arm, and leave them out of
the live-versus-base agreement measure. Release the grader export when
grading finishes or the grading deadline passes. For missing-grade recovery,
persist the capture itself (HEAD, the captured local bytes and their digest)
so the export can be rebuilt on demand. A `--local` capture holds uncommitted
and untracked bytes, so delete it when the recovery window closes, at the
latest when the cohort's results are published.
Before enrollment, exercise both arms separately on each CLI version (see
[CLI versions](#cli-versions)). Confirm a known
file can be read only in treatment, an outside canary is inaccessible in
both, local changes match the capture and interruption releases the export.

Agy’s print mode reads the rubric and diff from a file using `--add-dir`.
Give the siblings separate input directories, locks and output files. Only treatment can
also read its private export. Preserve the file-input guard and the auth
probe. Before enrolling agy, verify on its CLI version that neither arm can
retrieve a marker from a preceding session or read a sibling reviewer’s input.
`--add-dir` makes the export part of agy's workspace, and agy has no known
flag that turns project discovery off. Its configuration and plugin paths
are omitted by the exposure policy above. For instruction files that stay
readable as data (`GEMINI.md`, `AGENTS.md` and `CLAUDE.md`, at any depth),
plant a marker instruction in each inside an `--add-dir` export and confirm
it never reaches the output. Omit any file whose marker does reach the output
from agy's reviewer export only. Codex's export and the grader export keep
it.
Use a fresh session with memory disabled on every dispatch. Codex enrollment
can start as soon as its own checks pass. [Agy dispatch contract](../../skills/co-review/reviewers/agy.md)

### Recording and dispatch

Reserve a durable pair keyed by `(trial_version, host, run_id, reviewer)`
before dispatch, with two child records keyed by `diff` and `repo`. Store the
input digest, intended condition, timing and terminal disposition for each
child. The `diff` child always serves the live review. Record the access actually offered in `context`, using null
for unknown or never dispatched. A reviewer offered the snapshot may make zero
reads. Historical rows have no measured context.

The ordinary recorder writes one live review per `(host, run_id)`, deduplicates
sources by reviewer name and can reject findings with unmapped labels. The
live review contains only diff-only instances, so it records exactly as it
does today. Keep both children's trial grades in the trial records. Writing
the repo-access sibling as an ordinary reviewer would distort the historical
scores and erase the distinction between the two.
See [the recording contract](../../skills/co-review/references/recording.md)
and [the recorder](../../scripts/co-review-record.py).

Use the same neutral launch configuration, model pin, conventions, review
criteria, diff bytes and deadline across each reviewer’s arms. Control can
access only its assembled review input. In treatment, change the access
clause in both the pointer and the rubric (stdin for codex, input file for
agy) to permit the confined reader for premise checks. Keep the prohibitions
on commands, writes and prior memory. Ship and verify the matching dispatch permission rules.

## Protocol

### Before enrollment

Each gate is specified where linked. A reviewer's cohort starts only when all
of its gates pass:

- consent and opted-in repos, under [Protocol](#protocol);
- the reservation store, or enrollment from a single host, under
  [Protocol](#protocol);
- the HMAC key commitment, under [Protocol](#protocol);
- per-CLI arm, canary, capture and cleanup checks, under
  [The snapshot](#the-snapshot);
- concurrent dispatch and input isolation, under [Protocol](#protocol);
- for agy, the session-memory, sibling-input and instruction-marker tests,
  under [The snapshot](#the-snapshot);
- the treatment dispatch permission rules, under
  [Recording and dispatch](#recording-and-dispatch);
- the versioned protocol, under [Decision and freeze](#decision-and-freeze).

### Eligibility and assignment

Enroll interactive and unattended own-repo reviews using the
`claude-opus-5-5` reconciler. Determine eligibility separately for each
selected reviewer with its pinned model (codex `gpt-5.6-terra`, agy
`Gemini 4 Hydrogen (High)`). Require operator-controlled consent per provider,
for example `repo_access_trial: [codex, agy]`, resolved outside the candidate
checkout. Exclude `--post`, unselected reviewers and skips known before
enrollment. A run with only one eligible reviewer contributes one pair.

Reserve **285 codex pairs** and **100 agy pairs** in enrollment order across
hosts. The ledger is per host and syncs only at session end, so it cannot fix
that order. Reserve each pair in one store every enrolling host writes
atomically, which assigns the global enrollment position and refuses
reservations past the target. Until such a store exists, enroll from a single
host. Reserve both children atomically with the frozen input identity. Mint
the run ID once. Retries reuse the same child record and deadline. An aborted
pair consumes its slot. For each pair, randomly assign the repo condition to
one of two launch slots, so neither condition always starts first. Persist
the choice before either result is visible. Draw it with an HMAC keyed by a
trial secret over the pair key. Commit to the key before enrollment and
release it after both cohorts close.

Launch siblings concurrently from the same start barrier, with equal model
settings, priority, deadlines and retry policy. Give each an isolated
session, workspace and tool state. Neither can read the other's inputs,
findings or logs. Attribute queueing, throttling and startup time to each
child. Record failures even when only one child starts. Test concurrent same-model dispatch,
input isolation and snapshot cleanup on each supported CLI before enrollment.

### The live review and blinded grading

The live review runs as it does today. Its reconciler receives the main
review, every other reviewer's findings and the **diff-only** instance of each
enrolled reviewer. It proceeds as soon as those inputs are ready, including a
terminal failure of a diff-only instance, and never waits for a repo-access
instance. Only the live report drives automatic fixes and ordinary ledger
entries.

After the grading runs below finish, append a separately labelled section to
the user's review: each repo-access finding its swap run graded `high` that
matches no finding in the live report by location and defect claim. When
codex and agy are both enrolled, match the survivors across their swap runs
the same way and list each issue once, naming every reviewer that raised it.
Present these as judgment calls the user can accept, never as automatic fixes. Under
`--non-interactive`, record them as deferred judgment calls. Grading has
already finished, so a fix the user accepts cannot reach any grade. The live
report still appears as soon as it is ready. The appendix extends the run
until the last grading reconciler finishes. Bound that with a separate
grading deadline that starts when every child of the review is terminal.
When it expires, skip the appendix and leave the missing grades to the
recovery step under Outcomes. Report the extra time separately from the
live-report latency. Appendix
findings stay in the trial records, not the ordinary ledger.

The live reconciler grades nothing for the trial. It runs on the user's
path, before fixes, and can fall back to a different agent type, so its
grades are not comparable with a run made off that path. Instead, once every
child of the review is terminal, run separate **grading reconcilers** off the
user's path, all with identical setup:

- **Base packet** — the live packet unchanged: the other reviewers' findings
  plus each enrolled reviewer's diff-only instance. It supplies the diff-only
  grades for every enrolled reviewer.
- **One swap packet per enrolled reviewer** — the base packet with just that
  reviewer's diff-only findings replaced by its repo-access sibling's. It
  supplies that reviewer's repo-access grades.

A reviewer whose diff-only instance failed has no section in the live packet,
so none in the base packet either. Its swap packet adds its repo-access
findings as the last section, under the next neutral label. No packet marks a
review as missing, so a grader cannot tell that one failed. When every enrolled
diff-only instance failed, there is no base packet and the swaps are still
graded ([issue #2177](https://github.com/bestdan/workflow-skills/issues/2177)).

A review with codex and agy both enrolled therefore takes one live
reconciliation and three grading reconciliations. Every grading run uses the
same model, rubric, neutral source labels and source positions, and judges
against the frozen reviewed tree even if the live review has since applied
fixes. Dispatch them concurrently in random order. Within each comparison the
two packets differ only in the target reviewer's findings. Each packet
contains one instance of a given reviewer, so a repo citation cannot rescue a
diff-only sibling's claim through deduplication or appear as independent
corroboration.

The base packet repeats the live reconciler's input. Report how often the two
assign the same grade to the same finding as a measure of reconciler noise.
For a descriptive comparison after grading, match equivalent issues by
location and defect claim, reporting which high findings both instances found
and which only one found. This matching never changes any grade.

Keep the arm, command, snapshot path and read logs out of the reconciler's
input. Preserve relative source citations and use the same neutral labels,
access to the reviewed state and premise checks in both arms. A citation to
an unchanged caller may reveal treatment or persuade the grader. The outcome
therefore measures a change in reconciler grades, including the value it
places on verifiable evidence. Independent factual accuracy would require a
separate reference judgment.

### Outcomes

Analyze codex and agy separately by intended condition. Include every
enrolled pair, even when a child fails setup, crosses over, times out or
returns no findings. Take every grade from the grading reconcilers, never the
live one. Count a deduplicated finding once for a child if its source label
appears in that child’s grading packet. A known failure with
no output contributes zero findings and one operational failure. Preserve
the other child’s observed result.

Whether a child failed is judged once, by one rule for both arms, when it
finishes: a child that exits 0 with no usable review (a sign-in message, a
crash trace, unfinished prose, nothing) failed. Grading never makes a child a
failure. One that ran and was not graded is missing data, with the reason.
Pairs recorded before this rule
([PR #2181](https://github.com/bestdan/workflow-skills/pull/2181)) keep their
stored `ran`, so a child of theirs with no usable output counts as missing data,
not as a failure.

- **Primary** — the reviewer’s `wrong` grades divided by all its grades in the
  arm. A run producing no findings adds zero to both counts. Report the
  denominator so a change in the mix of findings is visible.
- **Useful yield** — the reviewer’s total `high` grades divided by its assignments in
  the arm. A verified empty run contributes zero highs. Report the change in
  either direction. A reviewer can lower its wrong share by reporting fewer
  findings overall, so the share alone cannot show how many useful findings
  reach the user.
- **Operational failure** — assignments that fail setup, time out, are abandoned or
  return no usable reviewer result divided by all assignments. Use one 15-minute
  deadline in both modes, from assignment through setup to reviewer result.
  Count each failed assignment once and record its reason separately.
- **Elapsed time** — compare median and 90th-percentile seconds for each reviewer
  from assignment through result or failure, including snapshot preparation.
  Compare within-pair elapsed seconds. Record preparation and CLI dispatch
  time separately. Also time the live co-review
  from invocation to the first reconciled report, before user decisions or
  fixes; the replay below estimates how repo access would change it. Reviewers run in parallel, so extra time on one reviewer may add little to
  the user's wait. Report timeouts, missing timings and runs that produced
  no report separately.
- **Token consumption** — compare mean input and output tokens per reviewer
  assignment using CLI-reported usage summed over its model calls, including
  any retries. Record cached input separately when available. Record a
  verified pre-model failure as zero and missing usage as unknown. Give the
  measured count per arm and label means based on partial coverage. Report
  the per-pair reviewer total and extra grading usage separately so the cost
  of running the experiment is visible.
- **Other secondary outcomes** — `not-applicable` and `out-of-scope` shares,
  findings and `unique-high` per assignment, and findings on generated paths
  stubbed in the reviewer diff, so changes from reading those files can be
  told apart.

**Which reviewer held up reconciliation?** On the coordinator’s clock, stamp
when each awaited review input becomes available (including the main review)
or its wait ends in failure or timeout. Record reviewer name, model if known,
and disposition. Rank these terminal timestamps. The gap between the last
and second-to-last is the number of seconds the final reviewer trailed the
rest. Dispatch durations alone cannot recover that gap when starts differ.
Also record when non-review prerequisites were ready. The time spent waiting
solely for the last reviewer is the interval from the later of that timestamp
and the runner-up’s finish to the last finish, floored at zero.

Compute the actual last finisher and exclusive wait from the live inputs,
where every enrolled reviewer is its diff-only instance. To estimate the wait
under repo access, replace the target’s diff-only finish time with its
repo-access sibling’s observed finish time, holding the other inputs and
readiness times fixed. Report the resulting change in time until
reconciliation could start. Label this a replay under the trial’s concurrent
load: no live report waits on a repo-access instance during the trial.

Record ties at clock resolution as joint last with zero exclusive seconds.
Exclude skipped reviewers. Label single-input runs and incomplete timestamps
separately. By reviewer, observed and replayed, report how often it was last,
median and 90th-percentile gap when uniquely last, and mean exclusive wait
counting zero when another reviewer was last. Report timeout waits separately.
Keep timing, identity and condition metadata out of the graders’ packets.

Verify that every enrolled child has a terminal disposition and every returned
finding has a grade or a documented duplicate. Recover missing grades from
the frozen inputs under the same blinded contract. Unresolved recording or
grading loss is missing data. Report it by arm and withhold adoption if a
decision metric cannot be reconstructed.

### Sample size

Plan for the same observations per condition as in an unpaired calculation.
The historical ledger has no linked diff-only and repo-access results for
the same reviewer on the same input, so their covariance is unknown. The figures below assume
zero covariance between their contributions to each estimate. Positive
covariance improves precision and negative covariance reduces it. A pair
contributes one observation to each condition.

**Codex.** In the dated ledger cut above, 171 of 732 codex findings under Opus were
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
is approximately `1 + ICC × (2.103 − 1)`. At ICC 0.22 this is 1.243:
`230.52 × 1.243 = 286.5` findings, divided by 1.039 findings per attempt,
gives 276 assignments per arm. The one-way unequal-size ANOVA estimate on the
nonempty runs is 0.251, giving 1.277: `230.52 × 1.277 = 294.4` findings, or
284 assignments per arm. Round to **285 pairs**, giving 285 dispatches per
condition and 570 total. This calculation assumes similar yields and
clustering across arms. [Unequal cluster sizes and design effects](https://pubmed.ncbi.nlm.nih.gov/16943232/)

This powers the primary comparison alone. In the planning cohort, the
per-attempt high count had SD 0.614. With equal true yields, zero covariance and 285 pairs,
the standard error of their difference is about 0.051. A two-sided 95%
lower bound would clear −0.1 only about half the time. In the 30 days before
the cutoff the ledger contained 499 matching attempts across all repos.
Calendar time depends on eligible, opted-in traffic.

**Agy.** In the same ledger cut, 135 dispatches of the pinned Hydrogen
model produced 434 graded findings, 81 wrong (18.7%). For a ten-point fall
from 19% to 9%, the same two-sided calculation needs 187.82 independent
findings per arm. Among 118 nonempty runs, `Σm² / Σm = 2100 / 434 = 4.839` and the
estimated ICC is 0.152. The design effect is 1.584. At 434/135 findings per
dispatch, that gives 93 per condition, rounded to **100 agy pairs**
(200 total dispatches). Its smaller historical cohort makes this estimate less certain.
With unchanged high yield and its historical SD of 1.19, the chance of
clearing the same yield guardrail at 100 pairs is about 9% under zero covariance. An
informative primary result can therefore leave adoption undecided.

### Analysis and safety look

At each reviewer’s fixed target, the proposed `co-review-stats.py --trial
repo-access` reports that reviewer’s arms and `repo − diff` for each metric.
Use two prespecified reviewer-specific comparisons at nominal 5% each.
Neither interval supports a combined claim about co-reviewers.

Resample enrolled **pairs** with replacement within each reviewer. Each draw
carries both children, their whole sets of findings and any operational
failures. In each resample recompute the two pooled wrong fractions and take
their difference. This retains zero-output reviews without dividing by their
finding count. Compute paired high yield, elapsed time, token and wait
contrasts from the same draws. Report the number of pairs contributing to
each cost metric when measurements are missing. Use 10,000 draws, seed
20261206 and percentile 95% intervals. If a primary denominator vanishes,
flag the undefined estimate or interval and withhold adoption.

For operational failures show pairs with neither, diff-only, repo-only and
both children failing. Use a 95% score interval for the **paired** difference
in proportions. [Newcombe’s paired interval, method 10](https://pubmed.ncbi.nlm.nih.gov/9839354/)

Report repo-specific counts and repeat
the primary comparison standardized to the overall enrolled repo mix where
both arms have findings. Check sensitivity to repeat reviews of a PR by
retaining the first enrolled review of each identifiable PR.

For each reviewer, take one safety look at its **first 50 enrolled pairs**.
Wait for both terminal dispositions in all 50 pairs, including timeouts, and
inspect only the observed failure proportions. If treatment exceeds control
by more than 10 percentage points, pause that reviewer’s enrollment, finish accounting for
in-flight assignments and investigate. Resume the same cohort only after an
external incident resolves with the frozen protocol intact. A protocol
change closes the cohort. There is no interim efficacy decision.

### Decision and freeze

Apply these three conditions separately to each reviewer in opted-in repos:

1. The upper end of the primary 95% interval is below zero.
2. The lower end of the 95% interval for high findings per assignment exceeds
   −0.1. One fewer high finding per ten reviews is the proposed maximum
   tolerable loss. The expected effect is flat or positive.
3. The **observed** increase in operational failures is at most 5 percentage
   points. This operational threshold can pass while its interval includes a
   larger increase.

A reviewer that passes all three qualifies for repo access. Otherwise retain
its diff-only default. Report inconclusive results separately from evidence
of harm. Publish the run accounting, arm estimates, intervals
and decision as a dated record under `dev_docs/research/`. Report the
additional seconds and tokens alongside the quality changes. The proposed
rule sets no separate adoption threshold for either cost.

Before the first slot, version the eligibility, allocation and stopping rules,
each CLI's version policy and both of its invocations, reviewer and grader models, rubrics and
conventions, diff and snapshot policy, tool permissions, shared deadline,
grading deadline, reservation store,
launch-slot assignment, grading packets, grade mapping, analysis and thresholds.
If a material change is required,
close and report the interrupted cohort. Start any revised trial under a new
version and sample target. Only a complete reviewer cohort under one frozen protocol
can authorize its adoption. Report each result when ready. After its last
pair, return that reviewer to its usual diff-only dispatch until both
cohorts close, so an early rollout cannot change the other comparison.

### CLI versions

The protocol pins models, not CLI versions. codex, agy and `claude` update
themselves, often daily. A pin would stall enrollment, or hold the reviewers
on releases nobody else runs. `repo-access-v1` pinned agy 1.5.30 and codex
0.177.4. agy's 1.5.31 self-update closed agy's gate within a day of
enrollment opening, with two pairs collected. `repo-access-v2` replaces the
pins with a rule:

- A reviewer CLI may enroll at any version that has passed the checks under
  [The snapshot](#the-snapshot) on this host. An update closes the gate.
  `gate` then starts the verifier for the new version in the background, at
  most once a day per version, and the gate reopens when it passes. Until
  then the reviewer runs diff-only, as it does outside the trial.
- The verifier must derive the protocol's agy exclusion list. A version that
  needs a different list is a protocol change.
- `launch` reads the verified version once and stamps it on both children's
  records. Both children run with agy's self-update off, so neither can
  replace the binary its sibling starts. Another agy process on the host
  can still update it mid-pair; the children start a minute or so apart, so
  that is rare, and it is accepted rather than detected. codex updates
  itself too, and the trial does not switch that off: codex 0.178.0 lists
  `daemon_updates` and `in_app_updates` among its feature flags (`codex
  features list`), the trial disables neither, and OpenAI's docs do not
  say whether disabling them stops the binary being replaced. So either
  codex child, not only another process on the host, can update the
  binary its sibling starts. That risk is larger than agy's and
  unmeasured, and it too is accepted rather than detected. The verifier
  fails a run whose version moved part way through.
- The grader and matcher run on whichever `claude` is installed. Each
  grading records the version installed when it began.

Version drift adds variance across pairs but cannot favor either arm,
because both arms of a pair share a version. The report gives counts by
reviewer CLI version beside the counts by repo. A release that breaks
isolation fails the verifier rather than showing up in the outcomes.

Models, invocations, rubrics and every other frozen input are unchanged from
v1. v1's cohorts are closed and not analysed. v2 counts its own pairs toward
the same targets, and keeps v1's launch-slot key, which is released after
v2's cohorts close.

## Codex-reconciled cohort

v2 enrolls only reviews whose planned live reconciler is `claude-opus-5-5`.
A review whose planned live reconciler is `gpt-6.3-astra` (a Codex-driven
session that reconciles itself) cannot enroll in v2. These reviews form a
separate cohort under a sibling protocol built on v2
([issue #2055](https://github.com/bestdan/workflow-skills/issues/2055)).

**Why it is separate.** The ledger table under [Why](#why) motivated the
split. Codex findings graded by a gpt-6-astra reconciler (the Why table's
row; this cohort pins the later `gpt-6.3-astra`) were 0% wrong (n = 19),
against 23% under Opus (n = 732). Zero of 19 is a small sample:
its 95% upper bound is about 17.6%, which is still below 23%. That figure
measures a gpt-astra reconciler grading its own model family, which the trial
never does, because Opus grading reconcilers grade both cohorts. What differs
between the cohorts is the packet the grader sees. In a Codex-driven review
the main review comes from codex's model family, and the main review sits in
every grading packet. The ledger shows that model family can move grades.
Whether this packet difference moves Opus grades is unmeasured, so the two
cohorts are kept apart rather than pooled.

**Protocol.** The cohort runs under `repo-access-astra-v1`, which is v2 with
`eligibility.reconciler_model` set to `gpt-6.3-astra`. It has its own
`trial_version`, its own pair targets, its own launch-slot key and key
commitment, and its own reservation store. `candidates` selects the protocol
by the planned live reconciler model
([issue #2076](https://github.com/bestdan/workflow-skills/issues/2076)). Every
other frozen input is v2's, including the grader: trial grades in both cohorts
come from `claude-opus-5-5` grading reconcilers (`models.grader`), never from
the live reconciler. The protocol was frozen and keyed in a separate,
owner-run step on 2026-12-18, and the cohort enrolled nothing before then.

**Analysis and decision.** Each cohort is analysed separately, with its own
safety look, intervals and adoption decision under
[Decision and freeze](#decision-and-freeze). Results are never pooled across
the two versions. A decision in one cohort says nothing about the other:
repo access adopted for codex under v2 does not carry to Codex-reconciled
reviews, and the reverse holds too.

**Live-reconciler substitution.** The live reconciler can fall back to
another agent type, or change model, after a pair is reserved
([issue #2054](https://github.com/bestdan/workflow-skills/issues/2054)). Such a
pair still consumes its slot, as an aborted pair does. It **stays in the
primary analysis**: trial grades come only from the pinned grading
reconcilers, so the swap changes no graded outcome. The pair's record keeps
the actual reconciler and the reason, and `audit` flags it. There is no
exclusion rule. The same rule applies in v2 and in this cohort (owner
decision, 2026-12-16).

## After the trial

Report which repos, modes, model pins, CLI versions and grader each result covers. Retain
per-provider consent for any rollout. Copilot, grok, crush, devin, the main
agent and `--post` are outside this experiment. The
[reconciler panel](2026-12-06-reconciler-panel.md) can reuse
the snapshot once both comparisons close.
