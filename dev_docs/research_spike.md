# research-spike — the obligation ledger, engineering record

The maintainer's doc for `scripts/research-spike.py` and
`skills/research-spike/`: the load-bearing decisions and the operational
traps. Read it before touching the script or the skill.

The product design — the problem, the evidence, the record formats — lives at
[`dev_docs/designs/2026-08-01-research-spike-skill.md`](designs/2026-08-01-research-spike-skill.md).
This doc covers what changed or hardened between that design and the shipped
code.

## Architecture

### The script/LLM boundary

One rule decides which side of the tool any given behavior belongs on:

> If two runs over the same tree could disagree, it belongs to the script.

`scripts/research-spike.py` is stdlib-only, deterministic, and owns: parsing,
every validation rule, decision-status computation (readiness), the `status`
report, ledger derivation and freshness, and the advisory lexical scan. It
never edits prose and never decides whether something _is_ a deferral.

`skills/research-spike/SKILL.md` is the judgment half: prose, proposed ids,
`none:` reasons, the interactive `file`/`answer`/`defer`/`backfill` walks, and
the call on whether a sentence is a deferral at all. It never computes a
status or a count — every procedure ends by running `validate`, and the
validator, not the procedure, is what guarantees the result held.

### The on-disk convention

Fixed by the skill, not configurable per repo:

```
dev_docs/research/<project>/
  PROJECT.md            # charter
  decisions.md          # organizer-owned
  LEDGER.md             # generated roll-up, organizer-owned, never hand-edited
  tracks/<track>/
    questions.md        # questions + answers + the track's own stored ledger
    contracts/          # optional; preconditions register here, same coverage rule
    obligations/        # stub and receipt cards
```

This is the convention `init` scaffolds and the skill relies on — it is not
what discovery _requires_. `discover()` walks every `*.md` file under each
project directory recursively (`pdir.rglob("*.md")`); it does not check that
`PROJECT.md`, `decisions.md`, or any of the `tracks/` subdirectories shown
above exist, and a record kind is decided per-block by the fence's own info
string (`` ```question ``, `` ```obligation ``, …), not by which file it sits in.
A record in an unexpected file — a stray `notes.md` at a project's root, say
— is still discovered and parsed like any other; only a file under some
track's `obligations/` directory is required to hold a `card` block (checked
by `validate_cards`, not by discovery itself).

Multiple research projects coexist under one root; each is self-contained.
Ids are declared **bare** in a record and qualified by the script:
`project/track/id` for questions and obligations, `project/id` for decisions
(a decision qualifies project-wide even while `proposed` inside a track, so
promoting it into `decisions.md` never changes its id). Cards carry no `id:`
at all — a card is addressed by its file path under
`tracks/<track>/obligations/`. In-record references (`blocks:`, `blocking:`)
name decisions by bare id, resolved within the enclosing project only —
cross-project destinations are forbidden by construction, so no reference
ever needs qualifying.

`init <project> [--track <name>]` is the one verb that legitimately creates
files (the design's "what the skill must not do" list otherwise forbids
creating a destination to make a record resolve). It scaffolds a tree that
passes its own `validate` immediately — ledger markers already fresh, an
inert worked example of the `### Q<n>.` convention inside an HTML comment.

### Where the record grammar lives

Two places, deliberately kept in sync by pointing at the same source:

- **The enforced grammar** is `scripts/research-spike.py` itself — the
  `KNOWN_FIELDS` table, the `*_STATUSES`/`*_STATES` enum constants near the
  top of the file, and the `validate_*` functions. This is what actually runs.
- **The human/agent reference** is
  [`skills/research-spike/references/record-grammar.md`](../skills/research-spike/references/record-grammar.md) —
  the full field table for all four record kinds plus the `none:` sentinel,
  written explicitly against the script as source of truth (its own header
  says so) rather than against this doc's or the design's memory of it.

If the two ever disagree, the script is right and the reference file has
drifted — fix the doc, not the code, unless the code itself needs to change.
Nothing tests that the two agree: the reference is kept in sync by hand, so
check it against the code whenever you change a field or enum.

## The script surface

Six subcommands, plus two global options that must precede the subcommand
(gotcha 6): `--root <dir>` (default: the current directory) and
`-v`/`--verbose`, which dumps every discovered record. Only `validate` reads
`-v`; elsewhere it is accepted and ignored.

| Subcommand                                      | Behavior                                                                                                  |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `init <project> [--track <name>]`               | Scaffold a project, or add a track to an existing one. The only verb that creates files.                  |
| `validate [<project>] [--track <t>] [--strict]` | The gate. Whole tree, one project, or one track. `--strict` fails a stale `LEDGER.md` instead of warning. |
| `ledger [<project>] [--track <t>]`              | Print the derived ledgers. Writes nothing, ever.                                                          |
| `write-ledger [<project>] [--track <t>]`        | Rewrite the stored ledger blocks in place. Explicit act, never auto-repair.                               |
| `status [<project>]`                            | The convergence report — what still blocks each decision, per track and total.                            |
| `suggest`                                       | Advisory lexical scan for unregistered deferral prose. Always exits `0`.                                  |

`--track <name>`, on `validate`/`ledger`/`write-ledger`, never guesses. With a
`<project>` given, the track must exist in that project. Without one, the bare
name must match exactly one track tree-wide; zero or several matches exit `2`,
and the ambiguous case lists every candidate as `project/track`. One
implementation (`resolve_scope`) backs all three verbs.

Exit codes differ by verb on purpose; each verb's docstring in
`scripts/research-spike.py` is the source of truth:

- **`2`** — argument and `--root` errors from the dispatcher (including
  `suggest --bogus-flag`, rejected before the scan runs, and a malformed or
  already-existing project name passed to `init`).
- **`validate`** is the only gate: `1` on a tree-content violation, `0` when
  clean.
- **`status`, `ledger`, `suggest`** exit `0` even when the tree has problems.
  `status` counts them into a "this report may be incomplete" footer; `ledger`
  and `suggest` do not surface them at all.
- **`write-ledger`** exits `1` only when the requested write itself fails (a
  missing file or missing ledger markers) — see gotcha 7.

The reason: a check whose failure stops people from running it is worse than
no check at all, so only `validate`, the verb invoked as the gate, may fail a
run over ordinary tree content.

## Load-bearing decisions and rationale

| Decision                                                                                | Rationale                                                                                                                                                                                                                                               |
| --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Directory convention is skill-owned, not configurable                                   | A mechanical rule can be applied structurally once the skill owns the layout, instead of trusting per-repo config to be right.                                                                                                                          |
| `destination:` must resolve to an **existing regular file**, not a directory            | This is the entire mechanism: a deferral stays visible exactly when its destination is a file that already exists. A bare directory can exist while saying nothing about the work.                                                                      |
| Coverage rule: every question section declares an `obligation` or a bare `none:` reason | "Did you use a deferral word?" is a heuristic and unanswerable over English prose. "Is the field present?" is mechanical — forgetting stops being available, only deliberate silence remains, and a reviewer can see and challenge silence.             |
| No `sweep` verb in v1                                                                   | Bridged work (obligations handed to a tracker via a receipt card) is not reconciled — completing the tracker task does not discharge the local obligation. Receipt cards are what would make a later `sweep` possible; building it now is out of scope. |
| Cross-project destinations are forbidden                                                | A destination pointing into a foreign project's tree would hide that project's inbound dependency from its own ledger. The fix is to file the work in the receiving project and point the local obligation at a receipt card recording the handoff.     |
| No trend computation                                                                    | The ledgers store no history. "Questions converging while obligations climb" is read by a human across commits (`git log` on the ledger lines); the script must not pretend to compute or print a delta.                                                |
| No auto-repair, anywhere                                                                | `validate` never rewrites a stale ledger and never creates a missing destination. Either would let the tool quietly satisfy its own gate, which is how a check becomes theatre.                                                                         |
| `blocking:` obligations are warned scarce (>1/3 of open obligations, fixed threshold)   | If everything blocks, nothing converges and the flag has become emphasis rather than signal. Not configurable, deliberately — a repo tuning the threshold is a repo negotiating with the warning instead of fixing the cause.                           |
| Retired questions never fold into "answered"                                            | Folding them together would let a project converge by giving up. Retirement is legitimate scope reduction, counted separately everywhere, including in the header totals.                                                                               |

## Gotchas

Seven traps a maintainer will hit.

### 1. Why the ledger is stored, not computed on demand

A number you must remember to run reproduces the exact failure this whole
instrument exists to prevent: invisible unless someone thinks to look. The
ledger — questions answered/open/retired, obligations discharged/open (with
blocking/stub/external subtotals) — is stored as a bullet list at the top of
each track's `questions.md`, and rolled up into `LEDGER.md` per project.
`validate` checks the stored numbers against a fresh derivation and fails if
they disagree; `write-ledger` is the only thing that ever rewrites them, and
it is always an explicit, human-triggered act (see gotcha 7).

### 2. Why `suggest` can never fail a run

The lexical scan (`deferred to`, `gated on`, `belongs to`, …) is the tempting
half — grep for deferral vocabulary and flag anything unregistered. It
survives only as an advisory mode with a structural exit-0 guarantee, because
most hits are prose _describing_ behaviour rather than deferring work ("the
stop is never gated on the lock"), and with no baseline, allowlist or skip
flag those false positives have nowhere to go. **A check whose false
positives have nowhere to go must not be able to fail the build.** This is a
statement about `suggest` only, never about `validate`. In a repo that _does_
have an advisory tier, `suggest` may run there as a non-failing report — see
`skills/research-spike/references/adoption.md` step 5.

### 3. Why decision readiness is derived, never stored

A decision (`decisions.md`) stores only `state: pending | decided` (plus
`decided_in:` / `reopened_because:` where required). There is no `ready` or
`blocked` key — the `KNOWN_FIELDS` table for `decision` does not include
them, so a hand-typed `ready: true` is an unknown-key error, not a silently
accepted lie. Readiness (every blocking question answered/retired, every
blocking obligation discharged) is computed fresh on every `status`/`validate`
run. A stored copy could go stale and disagree with the derived one; leaving
the field out of the record format makes that bug impossible rather than a
rule to remember.

### 4. Why both bridges route through receipt cards

`defer` → task loop and `decided` → plan-with-docs cannot point at their
targets directly: tracker handlers return **URLs, not paths** (`/add-task`'s contract hands back `issue.url`, never a
tracker id or a filesystem location), and `/push-plan` **deletes** plan
directories once every task in them has migrated. An obligation's
`destination:` or a decision's `decided_in:` pointing directly at either
would violate the one invariant the whole instrument rests on
(path-must-exist) or rot on the very next push.

Both bridges therefore write a `kind: receipt` card under
`tracks/<track>/obligations/` — a file, which is a path that exists — and put
the external reference (`url:`, optional `handler:`/`tracker_id:`) inside the
card's _content_, which the validator never path-checks and (being offline by
contract) could not verify anyway. The obligation's `destination:` or the
decision's `decided_in:` then points at the card, not at the tracker. A
receipt card survives `/push-plan` because it lives in the spike's own
`tracks/<track>/obligations/` directory, not in the plan directory that
command deletes — but `/push-plan` has no receipt-discovery step, so updating
a card's `url:` to a pushed tracker URL is a manual part of the handoff, not
something the push performs.

### 5. The dprint/generated-block stability trap, and how it is verified

If the repo's formatter rewrites a generated block, the freshness check and
the formatter fight forever — every `write-ledger` produces a diff `dprint`
then un-produces, or vice versa. The fix is to use markdown constructs the
formatter leaves alone: `render_counts()` emits a **bullet list**, not an
aligned table, specifically because `dprint` reflows table columns but leaves
bullets untouched.

This is not asserted by eye. `scripts/test-research-spike.sh` runs
`dprint check --config "$ROOT/dprint.json" --incremental=false` — the repo's
own `dprint.json`, not a copy or an assumption about its rules — against a
fixture tree carrying `init`-scaffolded and `write-ledger`-written generated
markdown, and asserts a clean exit (dprint's exit `20` means "would rewrite,"
which is treated as a hard failure). The check skips cleanly (not silently),
printing which case it hit, in two situations: when `dprint` is not on `PATH`
at all, and when `dprint` _is_ installed but exits `12` ("could not resolve a
plugin," e.g. a bare machine with no network) — CI installs `dprint` from
`mise` and resolves the pinned plugins, so `12` is never how the assertion
passes in the gate, only how the harness stays runnable offline. Every other
non-zero, non-`20` exit (a bad invocation, no matching files, a crash) is a
hard failure, not a skip — a formatter assertion that "passes" without
actually reading a generated file would be worse than no assertion.

### 6. `--root` is a global option and must precede the subcommand

`--root` is registered on the top-level `argparse.ArgumentParser`, before
`add_subparsers()` — not on each subcommand's parser. That means
`research-spike.py validate --root <dir>` is a usage error (`unrecognized
arguments: --root`, exit `2`); the working form is
`research-spike.py --root <dir> validate`.

Every example command in `SKILL.md` and
`references/{record-grammar,adoption}.md` carries `--root` in the correct
position. If you add one anywhere in this skill, put `--root` first and
actually run it once — a check on the flag's presence does not catch its
position.

### 7. `validate` never auto-repairs; `write-ledger` is a writer, not a gate

Two related but distinct rules. First: `validate` finding a stale ledger is
purely diagnostic — it reports and exits `1`, and never touches the file.
Rewriting requires the separate, explicit `write-ledger` invocation, for the
same reason described in gotcha 1: fold rewriting into validation and the
number stops being _checked_ and starts being _generated_, silently, on
every run.

Second, and easy to get backwards: `write-ledger`'s exit code answers
**only** "did the write happen," not "is the tree otherwise clean." It
deliberately discards findings from `discover()` and `validate_cards()`
(needed only to populate stub/receipt tallies), so a card violation in a
sibling track cannot fail a scoped write that did what it was asked, and a
non-zero exit always means the write itself failed. Follow `write-ledger`
with a separate `validate` when you need to know the tree is clean.

## Testing

`scripts/test-research-spike.sh` is a hermetic bash fixture harness, modeled
on `scripts/test-validate.sh`: every fixture builds its own tree under
`mktemp -d` and passes it via `--root`, so no test reads the real repository
— the central assertion is "this path exists," which would otherwise depend on
what happens to be checked in. It is wired into `scripts/check.sh`.

This repo does not gate on its own `dev_docs/research/` tree (there isn't
one yet); `scripts/check.sh`'s header comment says what to add once a real
project is initialized here. See
[`skills/research-spike/references/adoption.md`](../skills/research-spike/references/adoption.md)
for the full setup sequence.

## First adoption — `bestdan/aiutopilot`, August 2026

The first repo to run this on live work, migrating the bespoke predecessor
the skill was built from. The gaps it found are fixed in
[`adoption.md`](../skills/research-spike/references/adoption.md) (step 1a,
the pinned-fetch subsection of step 4, the limit on step 5, and verifying the
job is a required check). What is still worth knowing here:

- **`backfill` (SKILL.md procedure 4) was not exercised.** The adoption
  converted 13 existing structured records rather than walking prose, so the
  backfill path is untested on a real adopter.
- **Exercised and held:** `init`, the record grammar, `validate`/`--strict`,
  `write-ledger`, `status`, stub cards with `superseded_when:`, a two-track
  split, and the gate wiring. Generated ledgers were `dprint fmt`-stable and
  `write-ledger` idempotent.
- **`status`' `blocking:` density warning caught a real modelling error** (5
  of 10 open obligations flagged, three double-counting a `blocks:` gate).
  Keep warnings that push back on the operator.
- **`validate`'s error messages state the failure, the remedy, and why the
  rule exists**, which made a CI failure need no interpretation. Protect that
  in future edits.
- **`validate --strict` belongs in the blocking gate, not an advisory lane.**
  Coverage is the check that carries the instrument's purpose, and it fails
  only the author who caused it.

## File map

| Path                                                  | What it is                                                                                                                                           |
| ----------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/research-spike.py`                           | The script half — stdlib-only, deterministic — the only research-spike thing CI runs (via `scripts/check.sh`, which runs many other checks besides). |
| `scripts/test-research-spike.sh`                      | The hermetic fixture harness, wired into `scripts/check.sh`.                                                                                         |
| `skills/research-spike/SKILL.md`                      | The judgment half — the five procedures and the script/LLM boundary.                                                                                 |
| `skills/research-spike/references/record-grammar.md`  | The full field reference, written by hand against the script's own constants — see "Where the record grammar lives" for why that sync is not tested. |
| `skills/research-spike/references/adoption.md`        | The setup playbook for turning this on in a repo with real deferred work.                                                                            |
| `dev_docs/designs/2026-08-01-research-spike-skill.md` | The product design — problem, evidence, and the settled architecture.                                                                                |
| `dev_docs/research_spike.md` (this file)              | The engineering record — decisions, rationale, gotchas.                                                                                              |
