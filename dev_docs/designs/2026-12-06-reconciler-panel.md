---
created: 2026-12-06
status: proposed
---

# Reconciler panel: measuring grader bias in co-review

co-review's reconciler is whichever model runs the session, almost always
Claude Opus, and it grades findings that include the main agent's own. This
design measures whether that choice moves the grades: on every run, judges
from other model families grade the same blinded findings the primary
reconciler graded, and their verdicts go to a separate ledger that nothing in
the review reads.

The primary reconciler, its verdicts, and everything a review applies or posts
stay exactly as they are. Nothing here rotates the reconciler per run.

The panel starts collecting only after the reviewer repo-access trial has
finished, so it measures stable reviewer inputs. That trial gives codex
read-only access to the repository on a random half of runs; while it runs,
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
already changed the live tree. So step 8 builds a disposable, read-only copy of
the reviewed tree: `git worktree add --detach` at `head_sha` under
`$HOME/src/worktrees/<repo>/.co-review-snapshots/<run_id>`, with any
uncommitted diff applied under `--local`, and agent-config paths (`.claude/`,
`.codex/`, `.agents/`, `.mcp.json`) deleted so no judge's CLI loads project
hooks or MCP servers. The runner removes it with `git worktree remove --force`
and a prune.

The repo-access trial needs the same snapshot. Whichever lands first builds
`scripts/co-review-snapshot.py`, and the other reuses it.

## Finding IDs: the one change to the primary contract

Each judge merges duplicate findings its own way, so judges' output objects do
not line up. Step 8 already relabels each source as `Reviewer A`, `B`, …; it
now also numbers that source's findings `A1`, `A2`, `B1`, … in the input it
writes. Every reconciler, the primary included, returns
`inputs: ["A1", "B3"]` on each object, naming the input findings it covers.

- The field goes into `agents/co-review-reconciler.md` and step 8's mirrored
  list in the same change, and `scripts/test_reconciler_mirror.py` is extended
  to require it in both.
- `co-review-record.py` records `inputs` on each finding row, and warns, never
  fails, on an object without it.
- Per-input verdicts make every judge comparable finding by finding, and how
  often judges merge differently becomes a measurement of its own.

## The frozen bundle

After the primary's grades are recorded, and before step 9, step 8 writes one
bundle under `$HOME/.claude/co-review-input/panel/<run_id>/`:

- `judge.md`: the "How to judge" rules and the JSON shape, taken from
  `agents/co-review-reconciler.md` at the plugin version that ran;
- `diff.patch`: the diff the primary saw;
- `findings.md`: every source's findings under the same labels and IDs;
- `meta.json`: run id, repo, head, mode, and the label → identity mapping.

The runner builds each judge's input from the first three files alone; the
mapping is for the recording step. The bundle never includes the primary's
verdicts, so judges are independent of the primary and of each other.

Step 8 hands the snapshot to the runner along with the bundle.

## The runner: `scripts/co-review-panel.py`

Step 8 starts it detached (`nohup … &`) with the bundle and snapshot paths,
and moves on. It:

1. dispatches each configured judge in parallel, working directory the
   snapshot, each with its own timeout (default 15 minutes);
2. extracts the JSON array from each judge's stdout, validates every `inputs`
   ID against the bundle, and keeps a judge's array only if it covers every
   input finding exactly once;
3. appends one row per (judge, input finding) to
   `~/.claude/co-review/panel.jsonl`, under the same lock and
   `(host, run_id, judge)` idempotency key as the main ledger;
4. removes the snapshot and the bundle.

It never blocks or fails a review: a failed judge is a row with `disposition:
failed` and a reason. The logic lives in the script with a test pair; the skill
prose only starts it.

**The firewall extends to this ledger.** Nothing in the review path reads
`panel.jsonl`; the existing Rules line and the optional deny rule already cover
`~/.claude/co-review/**`.

## The judges

One judge per family, on that family's strongest judging model, chosen
separately from its reviewer pin. A strong Opus against a cheap judge would
measure capability, not bias.

| Judge              | Model                             | Role                                                                                       |
| ------------------ | --------------------------------- | ------------------------------------------------------------------------------------------ |
| Opus (primary)     | the session's model               | Control. Unchanged; its grades still drive the review                                      |
| Opus re-test       | same model, fresh sub-agent       | On a 25% sample of runs. The noise floor: without it, ordinary disagreement reads as bias  |
| codex              | `gpt-6-astra`                     | OpenAI. Sol stays excluded under the `reviewers/codex.md` carve-out                        |
| agy                | Gemini 4, strongest servable tier | Google. Tier verified against `agy models` before the first run; fresh session, memory off |
| copilot (optional) | pinned to Claude Sonnet           | Same family, different model: separates "Opus favours Opus" from "Claude favours Claude"   |

Not judges: devin, grok, crush, and any kimi or DeepSeek model.

Each judge's invocation gets its own exact-match allow rule in
`references/permissions.md`, and the runner is the only thing that issues it.

## Where it runs

Every co-review run in a repo whose `.co-review.yml` carries
`reconciler_panel:`, interactive and unattended alike, including auto-pilot's
`/deliver-task` reviews. `--reviewer-set cheap-single` runs are skipped, since
they are budget-bounded by design.

```yaml
reconciler_panel:
  judges: [codex, agy] # add copilot to enable the Sonnet judge
  sample: 1.0 # share of runs the panel sees
  opus_retest: 0.25 # share of panel runs that also get an Opus re-test
```

Absent means off, so the plugin's other users see no change.

## Analysis: `co-review-stats.py --reconcilers`

Run by the owner, never from a review. All arithmetic is in the script.

- **Noise floor.** Opus vs Opus re-test agreement on the sampled runs.
- **Agreement.** Cohen's kappa for each judge pair, on the five verdicts and on
  accept (`high`, `medium`) vs reject.
- **Reviewer × judge matrix.** Wrong % and high % for each reviewer under each
  judge, over the same input findings.
- **Self-preference (the headline).** For judge family J: how much more
  favourably J grades findings from its own family than the other judges grade
  those same findings, minus the same gap on other families' findings. A
  difference in differences, with a 95% interval from a bootstrap clustered by
  run. Every judge grades identical findings, so which PRs ran cannot bias it.
- **Context vs grader.** If every judge, not only the main agent's family,
  rates the main agent's findings best, the gap is context, not the grader.
  Split by whether each reviewer had repository access, from the
  `context: diff | repo` field the repo-access trial adds to reviewer rows.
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
  record choosing between a panel-majority grade and a non-Anthropic primary.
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
