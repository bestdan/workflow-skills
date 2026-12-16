---
created: 2026-12-15
status: proposed
---

# Recommended reviewers from co-review stats

`/co-review-stats` prints a table that says which reviewers earn their place,
and then stops: the owner reads it and edits `.co-review.yml` by hand. This
design adds a `--recommend` mode to `scripts/co-review-stats.py` that turns the
same numbers into a proposed `local_reviewers:` block for one repo, with a
diff below it giving the reason for each entry. The owner still applies it. Nothing
here edits config, and nothing here lets an agent in the review path see a
score.

## What is true today

- **The roster is local config.** `dev_docs/co-review/.co-review.yml` lists
  `local_reviewers`; the co-review skill git-ignores the folder, and
  `scripts/co-review-args.py` resolves it from the main checkout
  ([`skills/co-review/SKILL.md`](../../skills/co-review/SKILL.md) → Local
  reviewers). A recommendation therefore lands in a per-machine, per-repo file
  the owner already edits.
- **The stats script holds the arithmetic.** `scripts/co-review-stats.py`
  computes every column, including `score`, and is the script that reports
  per-reviewer stats from the ledger. It
  already filters by `--repo` and `--since`, splits rows by `name@model`, and
  folds known aliases through `scripts/co-review-names.py`.
- **Acting on the table is a human decision**, and the command says so: it
  "never edits config" ([`commands/co-review-stats.md`](../../commands/co-review-stats.md)).
- **The firewall.** No agent in the review path may read the ledger, or it
  starts grading reviewers instead of findings. The control is policy: the
  stats command tells the session not to run `/co-review` afterwards.
- **Only `copilot` reads a `model:` key.** `codex`, `agy`, `crush` and `grok`
  pin their model in the shipped invocation, which an exact-match allow rule
  approves byte for byte; the dispatch renderer holds those pins in `PINS` in
  `scripts/coreview-dispatch.py`. A `model:` on any of them is accepted and
  silently ignored
  ([`reviewers/codex.md`](../../skills/co-review/reviewers/codex.md)). So the
  roster file can choose _which_ reviewers run, but for most of them not _which
  model_.
- **Only built-ins run silently.** A name outside `codex`, `agy`, `copilot`,
  `crush`, `grok` and `book` is untrusted and confirmed on every run. GitHub
  bots and the main agent (`claude`) appear in the ledger but are not roster
  entries at all.
- **The table has a long tail of one-off names**, each under the scoring
  threshold. Several look like one reviewer recorded under a per-run label; that
  is inferred from the names, not checked against the rows that wrote them.

## Proposal

### Output

`co-review-stats.py --recommend [--repo <owner/name>] [--since <date>]` prints
three parts to stdout:

1. **A paste-ready block** holding only names, any existing `model:` keys, and
   a provenance line:

   ```yaml
   # proposed by co-review-stats --recommend on <date>; applied by hand
   local_reviewers:
     - agy
     - codex
     - { name: copilot, model: <m> }
   ```

   An entry that carries a `model:` key in the current roster keeps it, in the
   object form, so pasting the block never changes which model a reviewer
   runs; a model change is suggested only in the pin advice (part 3), never
   made by the block. A model name is
   config, not a score. Reasons and figures stay out of the block. The file is read by
   `co-review-args.py`, and an agent in a review session can open it; a block
   that carried scores in comments would put the ledger in the review path,
   which the firewall forbids.

   Each class has a fixed place in the block. A `keep` entry is in it; one
   not already on the roster is the diff's _add_. A `drop` entry is left out. A `trial` entry stays in when it is already on
   the roster; otherwise it is listed in the diff as a candidate and not
   added. An `absent` entry already on the roster, such as a custom reviewer,
   is carried through unchanged and shown in the diff as _keep_ with the
   reason "not scored", so pasting the block never removes a reviewer the
   recommender cannot judge.

2. **A diff against the current roster**, read through
   `coreview-config-dir.sh` the same way co-review resolves it: each reviewer
   is _add_, _keep_, _drop_ or _trial_, with a one-line reason (which rule
   fired, on how many runs, pooled or per-repo). A _trial_ entry's
   reason also says where it stands: "on roster, kept" when it is already on
   the roster, "candidate, not added" when it is not.

3. **Pin advice**, separate from the roster: when another model of a reviewer
   beats the one it runs today, say so, and say where the change goes. For
   `copilot` that is a `model:` key; for `codex`, `agy`, `crush` and `grok` it
   is the plugin's invocation and the matching allow rule, which is a plugin
   change and not a config edit.

   "Beats" is a rule: the other `name@model` classes `keep` on its own rows,
   and its `score` is above the current model's at every grid point. The
   current model needs a defined `score`, not a `keep` class, so a current
   model classed `trial` because its score changes sign can still be beaten,
   which is the case pin advice exists for. When the current model has no
   `score`, there is nothing to beat, and the advice says the comparison lacks
   runs rather than recommending a switch. The two models' rows come from
   different runs, so the comparison is unpaired; each still has to clear its
   own `Δ claude` cohort to class `keep`.

### The decision rule

The rule is code in `co-review-stats.py` with a test per branch, not judgement
in a prompt. It judges every built-in reviewer (`codex`, `agy`, `copilot`,
`crush`, `grok`, `book`), on the roster or off it, whether or not the window
has rows for it, on the model it runs today. That model is read from config, not
the ledger, so a pin change takes effect at once: `copilot`'s `model:` key, or
the shipped pin in `PINS` for `codex`, `agy`, `crush` and `grok`. Only a
reviewer with neither (`copilot` without a `model:` key, which runs `auto`
routing, and `book`) falls back to the model of its most recent row in the
window. A built-in with no rows in the window classes `trial`:

| Class    | When                                                                                                                                              |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `keep`   | enough dispatches, a paired `Δ claude` cohort of at least the minimum size, and `score` above zero at **every** point of the grid below           |
| `drop`   | enough dispatches, a paired `Δ claude` cohort of at least the minimum size, and `score` below zero at every grid point                            |
| `trial`  | every other built-in: no rows in the window, too few dispatches, too small a paired cohort, a `score` that is zero or changes sign, or no `score` |
| `absent` | not a built-in reviewer (bots, `claude`, custom commands), or a name the alias table cannot place; listed, never recommended                      |

`absent` is checked first, then `keep` and `drop`, which are mutually
exclusive; `trial` is the catch-all. "Enough dispatches" is a `--recommend`
threshold of its own, never below `--min-runs` (default 10), since
`co-review-stats.py` leaves `score` undefined under that count.

**The grid** is `--wrong-weight` and `--wait-cost` each at half, one and twice
their defaults. A point score is fragile on close rows, and both rates are
judgement; requiring the sign to hold across the grid makes `keep` and `drop`
claims about the reviewer rather than about the exchange rates. A row that
flips is `trial`, which is the honest answer.

**Per-repo, then pooled.** With `--repo`, a reviewer with enough dispatches in
that repo is judged there; one without is judged on every repo's rows, and the
reason says so. Per-repo samples are usually thin, and a pooled verdict is
better than none, as long as it is labelled.

**A default window.** Pins change every few weeks, so `--recommend` defaults
`--since` to a recent window rather than the whole ledger; the `name@model`
split already keeps old pins apart, and the window keeps a retired reviewer's
history from deciding a live one.

### Names first

Before any recommendation, the long tail is folded or set aside. Step one reads
which rows wrote those names and whether they are one reviewer under per-run
labels. Names that are, fold through `co-review-names.py`, which both the
recorder and the stats reader already apply. Names that are not stay their own
rows and are classed `absent`. This is a prerequisite PR, not part of the
recommender: it changes the existing table too.

## Not in this design: exploration

A reviewer marked `drop` stops getting runs. Once its rows age out of the
default window it has too few dispatches and is classed `trial`, so the
recommender lists it in the diff again as a trial candidate. But a `trial` reviewer, like a new model,
gets no runs unless someone puts it on the roster, so it never gathers the
runs that would settle it. The fix is for co-review to run a `trial` reviewer
on a sample of reviews, or to rotate one probation slot. That changes how
co-review picks reviewers, not what the stats report, so it gets its own
design.

## Decisions

- **Propose, never apply.** A `--write` flag was rejected. The command's
  contract is that it never edits config, and a roster change is the owner's
  call.
- **co-review does not read the stats to choose its own reviewers.** Picking
  the roster at dispatch time from the ledger would keep the scores out of the
  reconciler's context, but it would change the roster under the owner without
  a visible edit, and it would put a ledger reader in the review path, which is
  the firewall's line.
- **No committed per-repo file.** The roster is local by design (untrusted
  config, per-machine reviewer availability), and the recommendation follows
  it.
- **No figures in this doc.** The current table would make a vivid example,
  but this doc is co-reviewed, so it would carry the ledger to the reviewers.

## Open questions

- How the stats script loads the shipped pins. `PINS` in
  `scripts/coreview-dispatch.py` already holds them for the dispatch renderer,
  so the stats can load that module the way `co-review-stats.py` already loads
  `co-review-names.py`, or both can import a small shared module. Either way
  the stats never parse the reviewer playbooks' prose.
- The thresholds: minimum dispatches, minimum paired cohort, and the default
  window. Proposed starting values are 30 dispatches, 20 paired runs and 60
  days, to be checked against the ledger before the PR that builds this.
- Whether `trial` should name the model to trial, when two models of a reviewer
  are both under the threshold.
- Whether `grok` and `book`, which few repos list, need their own handling, or
  only fall to `trial` on their run count.

## Rollout

1. Fold the long-tail names (prerequisite; changes the existing table).
2. `--recommend` with the rule, the grid, the diff and the pin advice, with
   fixture-ledger tests for each class.
3. A line in `commands/co-review-stats.md` routing `--recommend` through, under
   the same firewall note.
4. Exploration, in its own design.
