---
created: 2026-12-18
status: proposed
---

# Trial reviewer models, CLI updates and an amendable protocol

An amendment to the [repo-access trial](2026-12-06-reviewer-repo-access-rct.md).
It does three things:

- replaces the exact reviewer model pin with a model resolved once per pair,
  given to both arms and recorded;
- stops minor and patch CLI updates from closing the gate;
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

### One model per pair, resolved before launch

`launch` resolves the reviewer's model once per pair, before either child
starts, and passes the same value to both. The protocol names a **preferred
model** and an **allowed set**. Resolution reads the CLI's roster
(`agy models`, `codex debug models`):

1. If the preferred model is on the roster, use it.
2. Otherwise use the first model on the protocol's ordered fallback list that
   is on the roster and in the allowed set.
3. Otherwise skip the pair before reserving a slot, with reason
   `model_unavailable`, as for any skip known before enrollment. `candidates`
   reports the same reason, so the "Am I enrolling?" table in
   `skills/co-review/references/repo-access-trial.md` gains a row for it.

Resolution matches the **model ID**, never the display name. Display names are
labels for people and change without the model changing. Where a CLI offers
only display names, the protocol stores the ID and a list of known labels, and
the resolver normalises by casefolding and collapsing whitespace before it
compares. `scripts/agy_roster.py` already reads both columns of `agy models`;
its `resolve()` needs an exact string today, and would gain this
normalisation.

### What may be resolved

The allowed set is per reviewer and lives in the protocol:

- **agy:** the Gemini models, at any effort level. Effort is recorded but
  never blocks: when the preferred model is missing only at its preferred
  effort, the fallback list tries the same model at other efforts first.
  Never a Claude model
  through agy: the trial's grader and live reconciler are Claude, and a Claude
  reviewer would grade its own family, which the design avoids.
- **codex:** the `gpt-*-terra` line at any effort level. Not `*-astra`, which
  is the Codex-reconciled cohort's reconciler family.

A model outside the allowed set never enrolls, whatever the roster offers.
Changing the allowed set is a protocol change.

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

`audit` fails a pair whose siblings' model fields differ. That is the one
condition this rule cannot relax.

### Analysis

Written before the freeze, so the split is not chosen after seeing results:

- **Primary:** stratified by `model_id`. The current primary pools each arm's
  findings before taking the ratio (total wrong over total grades,
  `scripts/co-review-trial/analysis.py` `contrasts()`). With more than one
  model, that pooled figure can move with the model mix alone: if repo access
  changes how many findings one model produces, the pooled wrong share shifts
  even when the effect within every model is zero. So the primary computes
  the repo − diff difference within each model and averages those
  differences, weighting each model by its number of pairs. With one model,
  this equals the current primary.
- **Secondary:** the same estimate by `model_family`, and by `effort` within
  family, reported only for cells with n ≥ 15 pairs, the threshold the
  design's [Why](2026-12-06-reviewer-repo-access-rct.md#why) table uses.
- **Cost outcomes:** seconds and tokens are compared within `effort`, because
  effort moves both directly. The pooled cost figure is reported beside the
  per-effort figures, not alone.
- **Drift:** the report gives counts by `model_id` and by enrollment order, so
  a reader can see whether the mix shifted over the cohort.

The pair targets stay at 285 codex and 100 agy. They were sized on the
preferred models' wrong-finding rates. If more than a fifth of a cohort's
pairs resolve to a fallback, the report says so beside the primary result.

## CLI updates

v2 closes a reviewer's gate on any CLI update and reopens it when the
verifier passes on the new version. That was the right response to v1's
version pin, but it still stalls enrollment on every release, and agy releases
most days.

Proposed:

- **Major version change** (`1.x` to `2.0`): the gate closes until the
  verifier passes, as today.
- **Minor or patch change** (`1.6.0` to `1.6.1`, or `1.5.32` to `1.6.1`): the
  gate stays open. `gate` starts the verifier in the background as today, and
  `launch` stamps each child with its CLI version as today.
- **If the verifier fails on a version**, the gate closes from then on, and
  every pair launched on that version is flagged. Those pairs stay in the
  record but leave the primary analysis, which then reports how many were
  removed. This rule is fixed before the freeze, so the decision to exclude
  does not depend on outcomes.

The risk this accepts: a minor release that breaks isolation can enroll pairs
before its verifier finishes. The verifier takes about two minutes, so the
exposure is a few pairs at most, and the exclusion rule removes them.

A CLI update is never a model change. The model rule above decides the model;
the CLI version is recorded beside it.

### The verifier should say when a check did not run

The astra failure reported five isolation checks as failed when agy had
exited before the model was called. A check whose subject never ran should
report `"not_run"` with the CLI's error, and the gate should report the
cause (`model_unavailable`) rather than `cli_verification` missing. That
change is to the verifier, not to the protocol, and can land before the new
versions.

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

Every child record stamps both hashes. `audit` can then say exactly which
operational bindings each pair ran under.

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
   CLI version fields above do.
3. **Anticipated.** The core's analysis already says how the field is
   reported (pooled primary, a secondary split where cells are large enough).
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
- eligibility and consent rules;
- the allowed model set per reviewer;
- allocation and the launch-slot key commitment;
- the rubric, grading packets, grade mapping, grader model line and matcher
  prompt hash;
- deadlines and timeouts;
- the CLI version rule and the verifier's checks;
- agy's export exclusions, which apply to the repo arm only;
- code that builds what a reviewer sees, grades it or computes outcomes;
- outcomes, analysis, thresholds and pair targets;
- the amendment rule itself.

**Operations (amendable):**

- the preferred model and fallback list;
- model ID and label aliases;
- the reservation store remote, where a migration keeps the global slot order;
- the verifier's schedule;
- CLI plumbing that is neither a prompt nor an isolation flag, such as output
  paths and JSON mode;
- orchestration code, with the plugin version stamped on each pair.

The allowed model set stays in the core. It bounds what the operations layer
may choose, so a fallback can never become a model outside the scientific
commitment.

`pinned_files` is split along the same line. Today it lists 36 paths, and the
frozen protocols have been re-pinned in place for code fixes:
`repo-access-v2.json` has 12 commits since it was first frozen, and
`repo-access-astra-v1.json` was edited by `876206e4` hours after its freeze
in `d82cb048`, under the same version name. Code that decides what a reviewer
sees, how it is graded or how outcomes are computed stays in the core.
Orchestration code moves to the operations side, so a bugfix to it becomes a
logged amendment instead of an unlogged re-pin.

A verification record binds to both hashes. `gate` treats a record made under
a different operations hash as missing, so an amendment that touches how the
CLI is invoked forces a fresh verifier run.

### Rehearsal before the freeze

The core is frozen only after a rehearsal: one full pair per reviewer per
enrolling host, run with the real CLIs against a test store named in the
operations file, graded and audited. The test store keeps rehearsal pairs out
of the cohort. A rehearsal would have caught the model rename before the
astra-v1 freeze. It also replaces the end-to-end test-store runs that
[issue #2056](https://github.com/bestdan/workflow-skills/issues/2056) could not
do, because the store address is frozen today.

### Gate reasons

`gate` reports one named cause per closed reviewer, so a closed gate reads as
a diagnosis: `model_unavailable`, `cli_major_update`, `verification_pending`,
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

The rule changes frozen inputs (`models.reviewers` and both invocations of each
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
- **codex's fallback list.** codex's roster has not been read for this
  design. Its preferred model stays `gpt-6.1-terra`.

### After the 2026-12-19 review

Three consultants reviewed this design blind: Fable, `gpt-6.3-astra` at high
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

One point stays open:

- **Minor and patch CLI updates.** All three would keep v2's rule: the gate
  closes until the verifier passes. Their reasons:
  - the verifier can fail without the CLI ever running, as it did here;
  - dropping pairs afterwards contradicts the design's "include every
    enrolled pair";
  - an isolation breach cannot be undone by excluding a pair;
  - codex is on `0.x`, so a major-version rule would never close its gate.

  They proposed cutting the cost instead, by running the verifier as soon as
  an update is detected rather than at the next review. The `not_run` status
  fixes the false failures under either rule. A second consult, run as full
  agent sessions rather than through the CLIs, is taking this question.
