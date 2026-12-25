---
created: 2026-12-06
status: proposed
---

# Reconciler panel: measuring grader bias in co-review

**Status: rejected on 2026-12-25, not built.** A
[small replay](../research/2026-12-25-reconciler-bias-check/README.md) found no
sign that Opus accepts its own findings when they are wrong, so the owner kept it
as the reconciler. The replay's record also shows that the self-preference
measure below can report bias when the other judges are only less consistent. The
rest of this file is the design as it stood.

co-review's reconciler is whichever model runs the session, almost always
Claude Opus, and it grades findings that include the main agent's own. This
design measures whether that choice moves the grades: on every run, judges
from other model families grade the same blinded findings the primary
reconciler graded, and their verdicts go to a separate ledger that nothing in
the review reads.

The primary reconciler, its verdicts, and everything a review applies or posts
stay exactly as they are. Nothing here rotates the reconciler per run.

The panel starts collecting only after the reviewer repo-access trial has
finished, so it measures stable reviewer inputs. That
[trial](2026-12-06-reviewer-repo-access-rct.md) runs each enrolled reviewer
(codex, agy or both) twice per review, with and without read-only repository
access; while it runs,
the reviewers' inputs are themselves the variable under test.

## Why

The reviewer ledger (`~/.claude/co-review/findings.jsonl`, 797 runs and 5,338
graded findings on 2026-12-06), cut by the run's `reconciler_model`, rows with
n ≥ 15:

| Reconciler                  | Reviewer        |    n | wrong | high |
| --------------------------- | --------------- | ---: | ----: | ---: |
| claude-opus-5-5             | `claude` (main) |  877 |    3% |  48% |
| claude-opus-5-5             | `codex`         |  732 |   23% |  28% |
| claude-opus-5-5             | `agy`           |  437 |   19% |  28% |
| claude-opus-5-5             | `copilot`       | 3373 |   34% |  13% |
| claude-opus-5-5             | `crush`         |  456 |   38% |  18% |
| claude-fable-5-2            | `claude` (main) |   46 |    2% |  15% |
| gpt-6-astra (Codex session) | `codex`         |   19 |    0% |  79% |

Counts are per source: a finding two reviewers raised counts once for each.

Whoever is both main agent and reconciler grades its own findings best. In the
Codex-driven `arena-game` runs, where `codex-main` was the main agent and
`gpt-6-astra` reconciled, codex's findings went from 23% `wrong` to 0%. The
rows are observational, from different PRs, repos and periods.

Two explanations fit. One is context: the main agent checks its premises
against the repository, while the CLI reviewers see only the diff; the
repo-access trial measures that. The other is grader self-preference: a judge
favouring findings written in its own family's voice, which neutral labels do
not hide. The panel measures that by holding the findings fixed and varying the
judge.

## The snapshot

Judges check premises against the repository, but they run after step 10 has
already changed the live tree. So step 8 builds a disposable snapshot of the
reviewed tree with `scripts/co-review-snapshot.py`, as the
[repo-access trial specifies it](2026-12-06-reviewer-repo-access-rct.md#the-snapshot):
an export of ordinary files from a frozen capture, under that design's
exposure policy, read through its confined reader by judges launched from a
neutral directory. Read-only is also each judge's own dispatch posture, the
same as the reviewers' (`codex --sandbox read-only`, `agy --sandbox`, copilot
with no write tool pre-approved).

The exposure policy omits paths, so a judge cannot check a finding about a
file under them, while the primary, reading the live tree, can. The runner
tags each input finding that cites an omitted path, and the analysis drops
those findings for the primary and every judge alike.

The builder owns the export's cleanup, as in the trial design. The runner
asks it to release the export once every judge has finished, failed or timed
out. A runner killed mid-run still leaks its files, so step 8 first sweeps
every run's bundle, meta file and agy input directory whose runner is no
longer alive, by the runner's pid in its meta file, and has the builder
reclaim that run's export.

## Finding IDs: the one change to the primary contract

Each judge merges duplicate findings its own way, so judges' output objects do
not line up. Step 8 already relabels each source as `Reviewer A`, `B`, …; it
now also numbers that source's findings `A1`, `A2`, `B1`, … in the input it
writes. Every reconciler, the primary included, returns
`inputs: ["A1", "B3"]` on each object, naming the input findings it covers.
Every input ID appears in exactly one object's `inputs`, and each input finding
takes the verdict of the object that lists it.

- The field and both rules go into `agents/co-review-reconciler.md` and step
  8's mirrored list in the same change, and `scripts/test_reconciler_mirror.py`
  is extended to require them in both.
- `co-review-record.py` records `inputs` on each finding row, and warns, never
  fails, on an object without it. The primary's `inputs` are valid when they
  pass the runner's step-2 check: every ID exists in the bundle and every
  input finding appears exactly once. A run whose primary fails it is left out
  of primary-vs-panel comparisons and still counts for judge-vs-judge ones.
- Per-input verdicts make every judge comparable finding by finding, and how
  often judges merge differently becomes a measurement of its own.

## The frozen bundle

After the primary's grades are recorded, and before step 9, step 8 writes one
bundle under `$HOME/.claude/co-review-panel/<run_id>/`:

- `judge.md`: the "How to judge" rules and the JSON shape, taken from
  `agents/co-review-reconciler.md` at the plugin version that ran;
- `diff.patch`: the diff the primary saw;
- `findings.md`: every source's findings under the same labels and IDs.

The label → identity mapping, with run id, repo, head, mode, the primary's
model (`reconciler_model`) and, once started, the runner's pid, goes to a
separate `$HOME/.claude/co-review-panel/<run_id>.meta.json`. The runner's
dispatch step reads only the primary's model from it, to gate and pin the
re-test; the mapping is read only by its recording step. Neither path is under
`$HOME/.claude/co-review-input/`, which agy's reviewer dispatch trusts whole
with `--add-dir`; an agy judge gets
`$HOME/.claude/co-review-panel/<run_id>.agy/`, holding only its own assembled
input. The bundle never
includes the primary's verdicts, so judges are independent of the primary and
of each other.

Step 8 hands the snapshot to the runner along with the bundle.

## The runner: `scripts/co-review-panel.py`

Step 8 starts it with the bundle, meta and snapshot paths; the script detaches
itself, and step 8 moves on. It:

1. dispatches each configured judge in parallel from a neutral working
   directory, with the snapshot readable through the confined reader, each
   with its own timeout (default 15 minutes);
2. extracts the JSON array from each judge's stdout, validates every `inputs`
   ID against the bundle, and keeps a judge's array only if it covers every
   input finding exactly once;
3. appends one row per (judge, input finding) to
   `~/.claude/co-review/panel.jsonl`, each carrying the source's identity and
   input ID resolved from the meta file, and the judge's resolved model, so a
   model upgrade shows in the data. The `(host, run_id, judge)`
   idempotency key is checked once per judge, and that judge's rows are
   appended together under the same lock as the main ledger;
4. removes the bundle, the meta file and the agy input directory, and asks
   the snapshot builder to release the export.

It never blocks or fails a review. A judge that times out, errors, or returns
an array that fails validation writes one row per input finding with
`disposition: failed` and the shared reason, so a failure is never mistaken
for a missing observation. The logic lives in the script with a test pair; the
skill prose only starts it.

**Permissions.** Step 8 launches the runner, so `co-review-panel.py` and
`co-review-snapshot.py` each need a grant in `skills/co-review/SKILL.md`'s
`allowed-tools` and in `references/permissions.md`, spelled to match the
actual launch line: the script detaches itself rather than being prefixed with
`nohup`, which would not match a `python3 …` grant. The launch runs
unsandboxed, because the judges need network. The judges are subprocesses of
the runner, so Claude Code's Bash allow rules do not gate them; each judge's
read-only posture lives in the runner's command for it.

**The firewall extends to this ledger.** Nothing in the review path reads
`panel.jsonl`; the existing Rules line and the optional deny rule already cover
`~/.claude/co-review/**`.

## The judges

One judge per family, on that family's strongest judging model, chosen
separately from its reviewer pin. A strong Opus against a cheap judge would
measure capability, not bias.

| Judge              | Model                                 | Role                                                                                                                                                          |
| ------------------ | ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Primary            | the session's model                   | Control. Unchanged; its grades still drive the review                                                                                                         |
| Primary re-test    | headless `claude -p`, primary's model | On a 25% sample of runs where the primary is a Claude model. The noise floor: without it, ordinary disagreement reads as bias                                 |
| codex              | strongest servable Astra              | OpenAI. Verified at implementation (`gpt-6.2-astra` and `gpt-6-astra` both listed on 2026-12-06); Sol stays excluded under the `reviewers/codex.md` carve-out |
| agy                | Gemini 4, strongest servable tier     | Google. Tier verified against `agy models` before the first run; fresh session, memory off                                                                    |
| copilot (optional) | pinned to Claude Sonnet               | Same family, different model: separates "the primary's model favours itself" from "Claude favours Claude"                                                     |

Not judges: devin, grok, crush, and any kimi or DeepSeek model.

The runner issues every judge's invocation, including the re-test: a
detached script has no sub-agent tool, so the re-test is a headless
`claude -p` pinned to the primary's model with read-only tools.

## Where it runs

Every co-review run in a repo whose `.co-review.yml` carries
`reconciler_panel:`, interactive and unattended alike, including auto-pilot's
`/deliver-task` reviews. `--reviewer-set cheap-single` runs are skipped, since
they are budget-bounded by design.

```yaml
reconciler_panel:
  judges: [codex, agy] # add copilot to enable the Sonnet judge
  sample: 1.0 # share of runs the panel sees
  primary_retest: 0.25 # share of panel runs that also get a primary re-test
```

Absent means off, so the plugin's other users see no change.

## Analysis: `co-review-stats.py --reconcilers`

Run by the owner, never from a review. All arithmetic is in the script.

Input findings tagged as citing a deleted agent-config path are dropped from
every comparison, for the primary and every judge alike, and their count is
reported.

Every comparison is restricted to runs where all the judges it compares
produced a valid array, and per-judge failure rates are reported beside it: a
judge that fails more on large diffs would otherwise bring back the PR
selection the panel exists to remove.

The script holds the source → family map. Findings from a source whose family
has no judge (crush, on DeepSeek) count only in other families' baselines.
Findings from a source with no stable family (copilot on auto routing, GitHub
bots, humans) are left out of the self-preference figure.

- **Noise floor.** Primary vs primary re-test agreement on the sampled runs.
- **Agreement.** Cohen's kappa for each judge pair, on the five verdicts and on
  accept (`high`, `medium`) vs reject.
- **Reviewer × judge matrix.** Wrong % and high % for each reviewer under each
  judge, over the same input findings.
- **Self-preference (the headline).** For judge family J: how much more
  favourably J grades findings from its own family than judges from other
  families grade those same findings, minus the same gap on other families'
  findings. The Claude baseline excludes every Claude-family judge present:
  the primary when it is a Claude model, and the Sonnet judge. The primary vs
  the Sonnet judge on Claude findings is reported separately, as the
  model-versus-family comparison the copilot judge exists for, and only on
  runs whose primary is a Claude model other than that Sonnet pin. A
  difference in differences, with a 95% interval from a bootstrap clustered by
  run.
- **Position vs grader.** If every judge, not only the main agent's family,
  rates the main agent's findings best, the gap belongs to the main agent's
  position, not the grader: its repository context, a stronger model than the
  CLI reviewers' pins, or both. The panel cannot separate those two; the
  repo-access trial's randomized comparison is the evidence on context.
- **Decision impact.** How often the auto-fix set (`high`) would differ under
  each judge, and Spearman rank correlation of the per-reviewer table under
  each judge.
- **Leave-own-family-out consensus.** A majority verdict over the judges from
  outside a finding's source family, ties to `medium`. Reported as an
  alternative reviewer table: the grade to adopt if bias turns out real.

## The stop rule, set now

After 100 panel runs with at least two non-Anthropic judges reporting:

- If any family's self-preference exceeds **10 percentage points** on accept
  rate, with its run-clustered 95% interval excluding zero, open a decision
  record. When that family is the primary's, it weighs a panel-majority grade
  against a primary from a family that did not exceed the threshold. When it
  is another family, the record marks that family ineligible as a primary or
  as a sole judge.
- If it does not, cut `sample` to 0.1 and keep the panel as a drift monitor
  across model upgrades.

Either way the result is written up as a dated record under
`dev_docs/research/`.

## What is deliberately not being built

- **No per-run reconciler rotation.** A rotated primary changes what gets
  applied, and the question is only whether it would.
- **No panel output in the review.** A shadow verdict that reached the user or
  the auto-fix list would be a second reconciler, not a measurement.
- **No automatic switch on the stop rule.** Acting on the result is a human
  decision, as with the reviewer table.
