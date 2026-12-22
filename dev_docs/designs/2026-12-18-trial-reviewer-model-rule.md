---
created: 2026-12-18
status: proposed
---

# Trial reviewer models, CLI updates and an amendable protocol

An amendment to the [repo-access trial](2026-12-06-reviewer-repo-access-rct.md).
It does three things:

- replaces the exact reviewer model pin with the model co-review resolves,
  fixed once per pair, given to both arms and recorded; the reconciler's
  cohort is matched by vendor, and the grader and matcher become logged
  operational settings, so a new model release is adopted without a new
  cohort;
- keeps CLI updates closing the gate, but shortens the closure: the verifier
  runs on detection, and only a completed failure backs off;
- splits the protocol into a frozen scientific core and an amendable
  operations layer, so the next operational change does not need a new cohort.

It changes frozen inputs, so it ships as new trial versions, not as an edit to
`repo-access-v2` or `repo-access-astra-v1`.

## Why

The trial pins each reviewer's model as a string in the protocol
(`models.reviewers` and both `cli.<reviewer>.invocations`). For agy that string
is a display name, `Gemini 4 Hydrogen (High)`. agy 1.6.1 renamed its display
names. On lindev on 2026-12-18 `agy models` lists the same model as:

```text
gemini-4-hydrogen-high	Gemini Hydrogen (High)
```

The model ID did not change. agy rejects the old display name
(`model Gemini 4 Hydrogen (High) is not recognized`, exit 1) and accepts the
ID. So every agy call the verifier made exited at model selection, and the
`repo-access-astra-v1` verifier failed five checks without agy ever reviewing
anything (`"planted": false`, `"repo_launched": false`, both dispositions
`"failed"`). The gate closed for a model that had not changed.

This is the third time a moving dependency has stalled enrollment. agy
1.5.31's self-update closed v1's gate a day after it opened, which led to v2's
[CLI version rule](2026-12-06-reviewer-repo-access-rct.md#cli-versions). Each
time the fix needed a new protocol version.

The exact pin also asks for more than the trial needs. The comparison is
within a pair. The design already requires both siblings to launch "with
equal model settings", and that is what keeps the model out of the
difference. A fixed model across pairs adds precision and a single-model
answer. It is not what makes the comparison valid. The design already accepts
variation across pairs for CLI versions and for the live reconciler
([live-reconciler substitution](2026-12-06-reviewer-repo-access-rct.md#codex-reconciled-cohort)).

Neither cohort has enrolled a pair (`cohorts.json`: `"enrolled": 0` for both
reviewers), so replacing the versions now loses no data.

## The rule

The trial constrains only what the comparison needs. It does not choose
reviewer models, and it does not repeat rules that co-review already
enforces for every review. If codex or agy ships a new model and co-review
starts using it, the trial uses it too, with no amendment.

### What the frozen core requires

1. **Both halves of a pair run the same model at the same effort.** This is
   what keeps the model out of the within-pair difference.
2. **The exact models are recorded:** the reviewer model and effort on each
   child, the reconciler on each pair, and the grader and matcher on each
   grading (#2098).
3. **Both halves of a pair are graded by the same grader model.**
4. **A reviewer model passes the isolation check before it enrolls**
   ([Verification per model family](#verification-per-model-family)).

Nothing else about the models is a trial rule. Which models a reviewer may
run, and which it must not, are co-review's rules (for example
`skills/co-review/reviewers/codex.md` on Sol), and apply to the trial because
the trial uses co-review's choice.

### One model per pair, taken from co-review before reserve

The reviewer's model is the one co-review resolves for that reviewer, through
the shared resolver in #2113. The trial keeps no model list, allowed set or
fallback order of its own. The model is resolved once per pair, before
`reserve` consumes a slot, and persisted with the reservation, so `launch`
passes the same model and effort to both children. (`reserve` runs before
`launch` today, in `scripts/co-review-trial/driver.py` `_start_one`, and a
reserved slot is consumed whatever happens next, so resolving inside
`launch` would be too late to skip.) If co-review resolves no model, the
pair is skipped before reserving a slot, with reason `model_unavailable`.
`candidates` reports the same reason, so the "Am I enrolling?" table in
`skills/co-review/references/repo-access-trial.md` gains a row for it.

Resolution matches the **model ID**, never the display name. Display names are
labels for people and change without the model changing. Where a CLI offers
only display names, the resolver stores the ID and a list of known labels,
and normalises by casefolding and collapsing whitespace before it compares.
`scripts/agy_roster.py` already reads both columns of `agy models`; its
`resolve()` needs an exact string today, and would gain this normalisation.
That resolver belongs to co-review (#2113), not to the trial.

Effort never blocks enrollment. Whatever effort co-review resolves is used on
both halves and recorded.

### Other model roles

| Role                    | What the trial fixes                                     | Recorded on          |
| ----------------------- | -------------------------------------------------------- | -------------------- |
| codex and agy reviewers | nothing beyond the core requirements; co-review's choice | each child           |
| reconciler              | its vendor decides the cohort (below)                    | each pair            |
| grader                  | named in the operations file, changed by a logged edit   | each grading (#2098) |
| matcher                 | named in the operations file, changed by a logged edit   | each grading         |

#### Reconciler

The two cohorts exist because the main review's reconciler is in the grading
packet, so the reconciler's vendor is part of what is graded. Eligibility
therefore matches the reconciler's **vendor**, not its exact version:
`eligibility.reconciler_model` (an exact string, compared at
`scripts/co-review-trial.py` `eligibility_reasons()` and
`protocol_for_reconciler()`) becomes `eligibility.reconciler_vendor`, a
pattern over model IDs. A review reconciled by any Claude model (`^claude-`)
enrolls in v3, and by any GPT model (`^gpt-`) in astra-v2. A review whose
reconciler matches neither enrolls in neither. Two registered versions whose
patterns overlap is a `TrialError`, as two claiming one model is today, so the
cohort a review enrolls in never depends on file order.

The substitution flag keeps its job. Today `reconciler_record()` in
`scripts/co-review-trial/driver.py` compares the reconciler that actually ran
against the protocol's exact model, so a same-vendor upgrade would mark every
pair substituted. Instead each pair records:

- `planned`: the exact model `candidates` enrolled under;
- `actual`: the exact model that produced the live verdicts, or null;
- `substituted`: true when `actual` is unknown or outside the cohort's
  vendor, the cross-cohort switch the flag exists to catch;
- `changed`: true when `actual` is the cohort's vendor but differs from
  `planned`. That pair stays in the analysis, as a substituted pair does
  today, and `audit` lists both kinds.

#### Grader and matcher

The grader and the matcher move out of the core's exact pin into the
operations layer, with no model bound. Opus is the current grader by
convenience, not as a scientific commitment, and any model may grade any
reviewer, including one from its own vendor. The grader and matcher change
only by a logged operations edit, never automatically: a grader whose model
is unavailable never falls back to another. Grading a pair's second half uses
the grader model recorded on its first, even if the operations layer has
changed since, and `audit` fails a pair whose halves differ as a backstop.
Each grading row records the grader and matcher models that ran (#2098). The
matcher gets the same treatment because it is the same kind of instrument: it
compares both arms' findings in one call, so one matcher per pair is
automatic, and only drift across pairs needs recording.

#### Other exact pins

- **Reviewer eligibility.** `eligibility_reasons()` reports `model-mismatch`
  when the live review's reviewer model is not the exact pin. The check is
  removed: the trial accepts whatever model co-review resolved.
- **CLI invocations.** Both arms' argv embed the model string
  (`cli.codex.invocations.*`, `cli.agy.invocations.*`). They take a `{model}`
  placeholder that `launch` fills with the pair's resolved model. codex's
  argv also takes an `{effort}` placeholder, passed as a config override,
  because codex effort is a setting rather than part of the model ID. `launch`
  passes it explicitly to both children, so neither inherits a different
  default from local config.
- **Sample size.** The pair targets were sized on specific models. That is a
  statement about power, not a pin, and stays as written below.

### What is recorded

Each child record gains three fields, written by `launch` and identical across
siblings:

- `model_id` — the ID passed to the CLI, such as `gemini-4-hydrogen-high`.
- `model_family` — the model with effort removed, such as `gemini-4-hydrogen`.
- `effort` — the effort level, such as `high`.

The record holds what was requested and accepted, because agy cannot confirm
it: `agy -p --output-format json` returns `conversation_id`, `status`,
`response`, `duration_seconds`, `num_turns` and `usage`, and no model field.
Where a CLI reports the model it ran, `launch` stores that too, and `audit`
flags a pair whose reported model differs from its requested one.

`audit` fails a pair whose siblings' model or effort differ, or whose model
fields are missing. Those are the conditions this rule cannot relax.

### Analysis

Written before the freeze, so the split is not chosen after seeing results:

- **Primary:** stratified by model and effort, the pair (`model_family`,
  `effort`), for both reviewers. (agy's `model_id` already carries the
  effort; codex's does not, so stratifying by `model_id` alone would pool
  codex efforts.) The current primary pools each arm's
  findings before taking the ratio (total wrong over total grades,
  `scripts/co-review-trial/analysis.py` `contrasts()`). With more than one
  model, that pooled figure can move with the model mix alone: if repo access
  changes how many findings one model produces, the pooled wrong share shifts
  even when the effect within every model is zero. So the primary computes
  the repo − diff difference within each stratum and averages those
  differences, weighting each stratum by its number of pairs. With one model
  at one effort, this equals the current primary. That holds at any size: a
  cohort whose pairs form exactly one stratum, counted before any merging and
  with pairs of unknown model or effort as a stratum of their own, is never
  merged into a residual or left out for its size (added 2026-12-22,
  [issue #2140](https://github.com/bestdan/workflow-skills/issues/2140)). In a
  cohort with several strata, those with fewer than 15 pairs are merged
  into one residual stratum before the analysis, so a mixed cohort of fewer
  than 15 pairs has no primary. The bootstrap resamples
  pairs within strata, so no draw can leave a stratum empty. Today any
  undefined draw makes the whole interval undefined
  (`analysis.py` `percentile_interval()`), which a sparse stratum
  would trigger. A non-empty stratum can still have zero grades in one arm.
  Any stratum, model or residual, with zero grades in an arm of the point
  estimate is left out of the primary and its raw counts are reported beside
  it; the residual is also left out when it has fewer than 15 pairs. If no
  stratum remains, the primary is reported as unavailable. A bootstrap draw
  in which any stratum has zero grades
  in an arm drops that stratum's term and renormalises the pair weights, and
  the report gives the number of such draws. A draw in which no stratum has
  grades in both arms is undefined; the report counts undefined draws, and
  when there are any, the interval is reported as unavailable, as
  `percentile_interval()` does today. In a cohort with several strata the
  primary therefore has its own draws, while yield and failure keep the
  unstratified ones; this overrides the original design's contrasts
  "[from the same draws](2026-12-06-reviewer-repo-access-rct.md#analysis-and-safety-look)".
  The residual stratum pools its
  models, so its own contrast carries the model-mix bias the stratification
  removes elsewhere. Within the residual that bias has no bound, because
  findings, not pairs, weight its pooled contrast. Its weight in the primary
  is the residual's share of pairs, so the report gives that share and the
  residual's finding counts per model beside the primary.
- **Secondary:** the same estimate by `model_family`, by `effort` within
  model family, by reconciler model, by grader model, by matcher model and
  by plugin version, reported only for cells
  with n ≥ 15 pairs, the threshold the design's
  [Why](2026-12-06-reviewer-repo-access-rct.md#why) table uses; smaller cells
  are given by count. Each cell is estimated with the primary's own
  stratification, formed from the cell's pairs alone. When every stratum in a
  cell is under 15 pairs they merge into one residual that is the whole cell,
  so that estimate carries the model-mix bias above, and the report gives its
  residual share as 100%. The grader and matcher are the models the grading
  asked for. The cells are descriptive and unadjusted for their number. The
  breakdown by plugin version is reporting only: it never blocks a pair or an
  amendment (the owner's decision, 2026-12-22,
  [issue #2141](https://github.com/bestdan/workflow-skills/issues/2141)).
- **Cost outcomes:** seconds and tokens are compared within `effort`, because
  effort moves both directly. The pooled cost figure is reported beside the
  per-effort figures, not alone.
- **Drift:** the report gives counts by `model_id`, by plugin version and by
  enrollment order, so a reader can see whether the mix shifted over the
  cohort.
- **Reviewer by grader:** the report gives pair counts for each reviewer model
  and grader model combination, so same-vendor grading is visible. It is
  descriptive only, not an exclusion.

The pair targets stay at 285 codex and 100 agy. They were sized on the
wrong-finding rates of `gpt-6.1-terra` and Gemini 4 Hydrogen High. If more
than a fifth of a cohort's pairs ran a different model or effort, the report
says so beside the primary result. For codex the comparison is on the model
only, because its target was sized with no effort named. Pairs of unknown
model or effort stay in the denominator but are not counted as off target;
a report that says so also gives their number.

## CLI updates

v2 closes a reviewer's gate on any CLI update and reopens it when the
verifier passes on the new version. That was the right response to v1's
version pin, but it still stalls enrollment on every release, and agy releases
most days.

Kept, with the stall cut at its source. Any CLI version change closes the
reviewer's gate until the verifier passes on the new version, as in v2. Semver
says nothing about whether isolation survived: codex is on `0.x`, so a
major-version rule would never close its gate, and agy's minor release broke
its invocation. An isolation breach also cannot be undone afterwards: the
diff-only child feeds the live reconciler before any grading, and excluding a
pair from the analysis does not take back what it read or sent.

What changes is how long the gate stays closed:

- **Verify on detection.** The verifier starts as soon as a new version is
  seen on an enrolling host, not at the next review that happens to call
  `gate`. Ordinary diff-only co-review keeps running while it is pending.
- **Back off only on a completed failure.** Today the 24-hour retry window
  (`REVERIFY_RETRY_SECONDS`) counts from when an attempt started, so a crashed
  or `not_run` attempt shuts the gate for a day. A `not_run` result retries as
  soon as its cause clears; only a run whose checks executed and failed waits
  out the window.
- **A `not_run` result never deletes the previous passing record.**

A CLI update is never a model change. The model rule above decides the model;
the CLI version is recorded beside it.

### The verifier should say when a check did not run

The astra failure reported five isolation checks as failed when agy had
exited before the model was called. A check whose subject never ran should
report `"not_run"` with the CLI's error, and the gate should report the
cause (`model_unavailable`) rather than `cli_verification` missing. That
change is to the verifier's code, which the frozen protocols pin, so it ships
with repo-access-v3 and repo-access-astra-v2, not before.

## A frozen core and an operations layer

The two rules above fix today's failures. This section changes how the
protocol is frozen, so that the next renamed model, moved store or changed
CLI flag does not need a new cohort.

### Why freezes keep breaking

The freeze is one sha256 over one JSON file and its `pinned_files`. That file
holds two kinds of input:

- **Scientific commitments:** what is compared, the outcomes, eligibility,
  allocation, the grading rubric and packets, the analysis, the thresholds and
  the pair targets. Changing one after enrollment can bias the result, so
  changing one needs a new cohort.
- **Operational bindings:** model strings, CLI argument lists, store remotes,
  version rules and timeouts. These track the outside world. Changing one
  that applies to both arms alike cannot favour either arm.

The hash does not tell these apart, so a store address and the primary
outcome are equally frozen. v2 was cut to drop a CLI version pin, and v3
would be cut for a model rename: both operational. astra-v1 was cut for a
scientific reason, a separate cohort by live reconciler, and would still need
its own version under this design.

### The split

The protocol becomes two files:

- **`<version>.core.json`** — the scientific commitments, plus the amendment
  rule below. It is frozen and keyed exactly as the whole protocol is today:
  its sha256 is committed, and changing it closes the cohort.
- **`<version>.ops.json`** — the operational bindings. It is versioned, not
  frozen. Each change is a new entry in an append-only amendment log, with a
  date, a reason and the new file's sha256.

Every child that launches records both hashes and the plugin version.
`audit` can then say exactly which operational bindings each pair ran under.
A pair abandoned before launch ran under none, so it carries no stamp.

### The amendment rule

The frozen core states which operational changes are allowed without a new
cohort. A change to the operations file is allowed when all of these hold:

1. **Equivalent in effect, not just applied to both arms.** It applies
   identically to both arms and cannot plausibly change one arm's behaviour
   more than the other's. Applying a change to both arms is not enough: a
   deadline applies to both, but the repo arm builds a snapshot and reads
   files, so it runs longer and a shorter deadline fails it more often. A
   change to one arm's prompt or tools fails this test outright.
2. **Recorded.** Each pair records the value it ran with, as the model and
   CLI version fields above do. The operations-file hash stamped on every
   child that launches covers the rest.
3. **Anticipated.** If the field can affect what is graded or how it is
   graded, the core's analysis already reports by it: the reviewer, grader
   and matcher models and the plugin version are each reported above.
   Fields with no route to outcomes, such as the store remote, the verifier
   schedule and CLI plumbing, need only be recorded.
4. **Not outcome-driven.** It is made without looking at graded outcomes.
   Outcomes are first read at the safety look, so `audit` flags any
   amendment dated after it, and the report lists each flagged amendment
   with its stated reason.

Any change that fails one of these is a core change: a new version and a new
cohort, as today.

What sits where:

**Core (frozen):**

- the arms and what differs between them, including each arm's prompt and
  isolation flags;
- eligibility and consent rules, including the reconciler vendor per cohort;
- the four model requirements in [the rule](#what-the-frozen-core-requires);
- allocation and the launch-slot key commitment;
- the rubric, grading packets, grade mapping and matcher prompt hash;
- deadlines and timeouts;
- the CLI version rule and the verifier's checks;
- agy's export exclusions, which apply to the repo arm only;
- code that builds what a reviewer sees, grades it or computes outcomes;
- outcomes, analysis, thresholds and pair targets;
- the amendment rule itself.

**Operations (amendable):**

- the exact grader and matcher models;
- the reservation store remote, where a migration keeps the global slot order;
- the verifier's schedule;
- CLI plumbing that is neither a prompt nor an isolation flag, such as output
  paths and JSON mode;
- orchestration code, with the plugin version stamped on each pair.

The reviewer models are in neither file: they are co-review's, so changing
them needs no trial amendment. The grader and matcher have no model bound;
an edit to either is a logged amendment, tested like any other.

`pinned_files` is split along the same line. Today it lists 36 paths, and the
frozen protocols have been re-pinned in place for code fixes:
`repo-access-v2.json` has 12 commits since it was first frozen, and
`repo-access-astra-v1.json` was edited by `876206e4` hours after its freeze
in `d82cb048`, under the same version name. Code that decides what a reviewer
sees, how it is graded or how outcomes are computed stays in the core.
Orchestration code moves to the operations side, so a bugfix to it becomes a
logged amendment instead of an unlogged re-pin.

#### Which pinned files are core

Code that decides what a reviewer sees, how it is graded or how outcomes are
computed is core. Orchestration is operations. The new versions' `pinned_files`
follow this table: 25 core, 11 operations.

| Path                                             | Side       | Why                                                                    |
| ------------------------------------------------ | ---------- | ---------------------------------------------------------------------- |
| `agents/co-review-reconciler.md`                 | core       | the graders' instructions                                              |
| `scripts/co-review-record.py`                    | core       | writes the live run's rows and timings, which the report reads         |
| `scripts/co_review_verdicts.py`                  | core       | decides which grader output is a valid verdict                         |
| `scripts/co-review-snapshot.py`                  | core       | builds the repo arm's export                                           |
| `scripts/co-review-snapshot-reader.py`           | core       | the repo arm's file access, and both arms' codex home                  |
| `scripts/co-review-trial-verify.py`              | core       | the isolation checks a CLI passes before it enrolls                    |
| `scripts/co-review-trial.py`                     | core       | the gate, eligibility, launch and abandonment: which pairs count       |
| `scripts/co-review-trial/accounting.py`          | core       | audit, recovery and purge of graded data                               |
| `scripts/co-review-trial/analysis.py`            | core       | the primary analysis                                                   |
| `scripts/co-review-trial/arms.py`                | core       | each arm's prompt, input and command                                   |
| `scripts/co-review-trial/costs.py`               | core       | the time and token outcomes                                            |
| `scripts/co-review-trial/descriptive.py`         | core       | the grader-noise and overlap analyses                                  |
| `scripts/co-review-trial/grade.py`               | core       | builds the grading packets and grades them                             |
| `scripts/co-review-trial/launcher.py`            | core       | the start barrier, the deadlines and each child's disposition          |
| `scripts/co-review-trial/matcher-prompt.md`      | core       | the matcher's prompt                                                   |
| `scripts/co-review-trial/records.py`             | core       | builds the records the analysis reads                                  |
| `scripts/co-review-trial/sensitivity.py`         | core       | the secondary outcomes and robustness checks                           |
| `scripts/co-review-trial/store.py`               | core       | allocation: the slot order and the enrollment order                    |
| `scripts/co-review-trial/waits.py`               | core       | computes the wait-replay outcome, as `costs.py` does its own           |
| `scripts/coreview-conventions.sh`                | core       | picks the conventions a reviewer sees                                  |
| `scripts/coreview-reviewer-diff.py`              | core       | makes the diff a reviewer sees                                         |
| `scripts/coreview_classify.py`                   | core       | decides whether a diff child ran; `VERDICT_RE` feeds grading           |
| `scripts/co-review-stats.py`                     | core       | runs the analysis and prints the trial's report                        |
| `skills/co-review/review_prompt.md`              | core       | the rubric both arms get                                               |
| `skills/co-review/references/generated-files.md` | core       | the rule for what is left out of a reviewer's diff                     |
| `scripts/co-review-trial/driver.py`              | operations | orders the trial's steps at co-review's hooks                          |
| `scripts/co-review-trial/operations.py`          | operations | outbox transport, store probe, verifier scheduling, the gate's reasons |
| `scripts/coreview-dispatch.py`                   | operations | holds `PINS`; a new reviewer model must never close a cohort           |
| `scripts/coreview-reviewer-gate.py`              | operations | version pins and auth probes only                                      |
| `scripts/agy_roster.py`                          | operations | looks up agy's model IDs                                               |
| `scripts/coreview-rule-drift.py`                 | operations | checks the operator's permission rules                                 |
| `skills/co-review/SKILL.md`                      | operations | co-review's procedure, which calls the trial's hooks                   |
| `skills/co-review/references/permissions.md`     | operations | one-time permission setup                                              |
| `skills/co-review/references/recording.md`       | operations | the procedure for recording a run                                      |
| `skills/co-review/reviewers/agy.md`              | operations | notes on the agy dispatch                                              |
| `skills/co-review/reviewers/codex.md`            | operations | notes on the codex dispatch                                            |

The split is by whole file, and some files hold both kinds of code. The known
limits:

- **A plumbing edit in `arms.py` closes a cohort.** Output paths and JSON mode
  are built there, beside the prompts and the isolation flags.
- **An edit to `coreview-dispatch.py` can change what both arms run without
  closing a cohort.** It builds the review input, and `codex_argv()` and
  `agy_argv()` build the shared command. Such an edit is a logged amendment. A
  changed command forces a fresh verifier run, because a keyed verification
  record is reused only while `isolation_binding_sha256()` is unchanged. A
  changed review input does not. The symmetry review of the diff must
  catch that one. The owner has confirmed this file list with
  `coreview-dispatch.py` in operations, so such an edit stays a logged amendment
  and the symmetry review of the diff is the check.
- **An edit to the gate's `classify` call does not close a cohort.** The trial
  runs the core `coreview_classify.py` through `coreview-reviewer-gate.py`, which
  stays the entry point, so an edit to that call is a logged amendment, and the
  symmetry review of the diff is the check.
- **Some bookkeeping fixes still close a cohort.** An edit to `accounting.py`,
  `records.py` or the bookkeeping still in `co-review-trial.py` does. That file
  keeps queueing a child's update, the verifier's attempt record and running
  lock, and claiming and starting a verifier run. `accounting.py` was not split
  because its purge and recovery delete or rebuild graded data, and `records.py`
  because it builds the records the analysis reads.

A verification record stores both hashes for provenance, but is keyed for
reuse on the isolation-relevant bindings only: the CLI invocation, exclusions
and verifier code. An amendment to scheduling or the grader does not close a
gate; one that touches how the CLI is invoked forces a fresh
verifier run. The verifier's own hash is pinned in the frozen protocols today
(`repo-access-v2.json:314`), so the verifier changes in this design land with
the new versions, not before.

### Verification per model family

A verification record is keyed by reviewer, CLI version and **model family**,
not by CLI version alone. Some checks depend on the model, not only the
harness: agy's export exclusions are derived from which planted instructions
the model actually follows (`derive_exclusions` in
`scripts/co-review-trial-verify.py`), and codex's positive control needs the
model to invoke the patch handler. One model ignoring a leaked instruction is
weak evidence about another.

- Structural checks (config flags, export bytes, hooks) run once per CLI
  version and are shared across model families.
- Model-dependent probes run per model family. Canary readability is one: it
  passes when a model never tries the path. Effort is not part of the key, so an
  effort change never re-closes the gate.
- On detection of a new CLI version, the verifier runs the model family
  co-review currently resolves for that reviewer. A pair whose resolved model
  family is unverified, such as a newly released model, is skipped as
  `verification_pending`, and that skip enqueues verification for that model
  family, under the same completed-failure backoff.
- For codex, each resolved model ID is also checked against the stripped model
  catalog at launch, which costs no model calls.

A model that follows fewer files than the protocol's exclusion list still
passes, because the repo arm's export hides the whole list; a file outside it
closes the gate. v2 and astra-v1 keep the exact match (the owner's decision,
2026-12-22, [issue #2166](https://github.com/bestdan/workflow-skills/issues/2166#issuecomment-7965978916)).

### Rehearsal before the freeze

The core is frozen only after a rehearsal: one full pair per reviewer per
enrolling host, run with the real CLIs against a test store named in the
operations file, graded and audited. The rehearsal runs under its own
`trial_version` and state root, not only a different store: the ledger
(`trial-repo-access.jsonl`) and `T/gradings/` are keyed by trial version, so
swapping the store alone would mix rehearsal rows into the cohort's. A rehearsal would have caught the model rename before the
astra-v1 freeze. It also replaces the end-to-end test-store runs that
[issue #2056](https://github.com/bestdan/workflow-skills/issues/2056) could not
do, because the store address is frozen today.

### Gate reasons

`gate` reports one named cause per closed reviewer, so a closed gate reads as
a diagnosis: `model_unavailable`, `verification_pending`,
`isolation_failed`, `key_mismatch`, `consent_missing`. `candidates` reports the
same names.

### What it costs

- The answer becomes an average over the models, CLI versions and operational
  settings that ran. The core's secondary analyses report the main ones
  separately.
- The amendment rule is a judgment someone applies. The four tests are
  mechanical enough for `audit` to check three of them; symmetry needs a
  reviewer reading the diff of the operations file.
- Two files, a log and two hashes are more machinery than one file. The
  machinery replaces a full re-freeze, keygen and verifier run for each
  operational change.

## Versions

The rule changes frozen inputs (`models.reviewers`, `models.grader`,
`models.matcher`, `eligibility.reconciler_model` and both invocations of each
reviewer), so it ships as:

- `repo-access-v3`, succeeding `repo-access-v2`;
- `repo-access-astra-v2`, succeeding `repo-access-astra-v1`.

Each gets its own launch-slot key and commitment, made in the owner-run
`keygen` step, as before. v2 and astra-v1 close with zero pairs and are
reported as closed, not analysed.

[Issue #2098](https://github.com/bestdan/workflow-skills/issues/2098), which
records the grader model that actually ran on each grading row, also changes
the frozen protocols. It applies the same principle to the grader that this
design applies to the reviewers: record what ran. Both should land before the
one freeze of the new versions, not as two re-freezes.

## Open questions

- **Effort as a flag or in the ID.** agy's IDs carry the effort level
  (`gemini-4-hydrogen-high`), and agy also has an `--effort` flag. Which one
  is authoritative when both are given is unmeasured. The protocol should
  pass exactly one.
- **codex availability.** `codex debug models` lists a catalog, not what the
  account can run: a refusal arrives server-side after `turn.started`, which
  is after `reserve`. Until #2113 finds an availability signal, a model
  co-review resolves but the account cannot run fails the pair after its
  slot is consumed. Both arms fail alike, so it costs slots, not validity.
  This is co-review's resolver question, not a trial rule.

### After the 2026-12-19 review

Three consultants reviewed this design blind: Claude Fable, `gpt-6.3-astra` at high
effort, and agy's Gemini Neon (High). Neon saw the key files pasted into its
prompt, because agy's print mode refused its read-only shell commands. They
agreed on the core/operations split, narrowed to the lists above, and on the
rehearsal. They disagreed with this design on three points. The owner decided
two of them on 2026-12-19:

- **Per-pair resolution: kept.** Fable and Neon chose it; Astra chose an exact
  ID pin with the gate closing when the model is missing, because pooling
  across models confounds the primary. The stratified primary above answers
  that objection, and the owner chose to keep enrolling on a fallback rather
  than wait.
- **Effort never blocks enrollment.** Astra and Neon would have allowed
  Hydrogen at high effort only, and Fable Hydrogen at any effort. The owner's
  call: effort is recorded on every child and analysed as a secondary split,
  but a different effort level is never a reason to skip a pair. The 100-pair
  target was sized on Hydrogen High alone, so the fallback share is reported
  beside the primary, as above.

The third, minor and patch CLI updates, went to a second consult the same
day, run as full agent sessions: `gpt-6.3-astra` at high effort and Gemini
Neon at high thought level. Both kept v2's rule (Astra 96%, Neon 85%), for
the reasons in [CLI updates](#cli-updates), and both proposed keying
verification below the CLI version: Astra by model family, Neon by CLI
version with a per-model catalog check for codex. This design takes Astra's
key, because agy's exclusions depend on model behaviour, and Neon's catalog
check. The same consult found that resolution sat after `reserve`, that the
24-hour backoff counted from an attempt's start, that a sparse stratum would
leave the interval undefined (the zero-grade case was fixed after
co-review), and that a rehearsal sharing the live trial
version would leak into its ledger. Each is fixed above.

### After the 2026-12-22 revision

The owner set a principle: the trial constrains nothing it does not
specifically need, and does not repeat rules that live elsewhere in
co-review. Three calls followed directly. The bans on Astra and Sol as
reviewers are gone: Sol is co-review's own rule, and Astra is not graded by
Astra, because the grader is Claude today; any later grader is recorded, and
the reviewer-by-grader counts show the combination. There is no rule that a reviewer is never
graded by its own vendor: Opus may grade Opus, and Opus is the grader for
convenience. The "never a Claude model through agy" restriction went with it.

Four proposals from the milestone orchestrator follow from the same
principle and are written in above, open for the owner's confirmation at
merge: the trial takes the reviewer model from co-review and keeps no list of
its own; the reconciler's cohort is matched by vendor (any Claude, any GPT);
the primary is stratified by model and effort for both reviewers; and the
grader and matcher have no model bound.

Removing the allowed sets removed three checks that depended on them: the
ops-file load check, `audit`'s check of ops models against a bound, and the
reviewer-eligibility `model-not-allowed` reason. Nothing else needed them.
The amendment rule's "anticipated" test still holds for a grader change,
because the secondary analysis reports by grader model. A new reviewer model
needs no amendment at all, and the isolation check still runs before it
enrolls.
