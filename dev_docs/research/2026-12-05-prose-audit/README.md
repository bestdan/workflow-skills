---
created: 2026-12-05
question: "How much of this repo's agent-facing prose restates code, could be a check, or is judgment — and does the prose we keep change what an agent does?"
---

# Agent-facing prose: audit and ablation (2026-12-05)

**About a quarter of the runtime prose restates code or carries history, and
the ablation found that a stated rule does not get an agent to comply. A check
the agent runs does.** Across 84 `claude -p` runs, four rules that the pre-trim
`AGENTS.md` (the `full` condition, at `110539ba`) states outright — the README count,
`GIT_CONFIG_GLOBAL`, the capability matrix and merge status — were followed in
2 of 14 runs under that file. When the prompt told the agent to run the
validator, the three enforced rules passed 18 of 18, including with no
`AGENTS.md` at all.

## Inventory

Every tracked `.md` file, by area. Per-file bytes are in
[`references/inventory.tsv`](references/inventory.tsv). The R/H/J split is the
auditors' estimate for each area, from reading the files against
[`references/audit-brief.md`](references/audit-brief.md): R restates code or
another doc, E is a rule a script could enforce, J is judgment, H is incident
history inside runtime text.

| Area                                                                  | Files |     Bytes |                          R + H (delete) | J-verbose (shrink) | Report                                                                                                                                                                                                                                                                                                                     |
| --------------------------------------------------------------------- | ----: | --------: | --------------------------------------: | -----------------: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `skills/co-review/`                                                   |     — |   302,523 |                    ~100 KB (60 R, 40 H) |             ~12 KB | [co-review](references/area-reports/co-review.md)                                                                                                                                                                                                                                                                          |
| `skills/auto-pilot/` + its command                                    |     — |   254,000 |                    ~124 KB (95 R, 29 H) |              ~9 KB | [auto-pilot](references/area-reports/auto-pilot.md)                                                                                                                                                                                                                                                                        |
| other 18 skills                                                       |     — |   465,000 |                                  ~82 KB |              ~8 KB | [skills-other](references/area-reports/skills-other.md)                                                                                                                                                                                                                                                                    |
| `commands/handlers/` linear + jira                                    |    21 |   429,000 |                                  ~67 KB |              ~9 KB | [handlers-linear-jira](references/area-reports/handlers-linear-jira.md)                                                                                                                                                                                                                                                    |
| `commands/handlers/` gh-issue, repo-pr, shared                        |    17 |   254,000 |                                  ~52 KB |              ~7 KB | [handlers-other](references/area-reports/handlers-other.md)                                                                                                                                                                                                                                                                |
| `commands/*.md` + `agents/`                                           |    28 |   377,744 |                                  ~90 KB |             ~20 KB | [commands-agents](references/area-reports/commands-agents.md) (parts: [do-tasks](references/area-reports/commands-do-tasks.md), [doctor, push-plan](references/area-reports/commands-doctor-pushplan.md), [tracker five](references/area-reports/commands-tracker5.md), [twins](references/area-reports/commands-self.md)) |
| root (`AGENTS.md`, `CONTRIBUTING.md`, `README.md`) + live `dev_docs/` |    61 |   589,982 |                                  ~43 KB |              ~5 KB | [devdocs-root](references/area-reports/devdocs-root.md)                                                                                                                                                                                                                                                                    |
| dated `dev_docs/` records                                             |    82 | 1,210,671 | records, not instructions — not audited |                  — | —                                                                                                                                                                                                                                                                                                                          |

In the runtime areas audited (skills and handlers, ~1.7 MB), about 425 KB is R
or H. Commands and agents add about 90 KB more. Every finding carries its `file:line` range and the code it restates in
the area report.

## What this change does

Converted to checks in `scripts/validate.py`, each with a fixture in
`scripts/test-validate.sh`:

- **The handler capability matrix matches the handler files.** For the verbs
  dispatched to `commands/handlers/<handler>-<verb>.md`, a supported cell needs
  the file and an unsupported one must not have it. `AGENTS.md` said "nothing
  detects its drift".
- **A test that runs `git init` pins `GIT_CONFIG_GLOBAL`**, itself or through a
  helper it loads. It had been an `AGENTS.md` bullet.
- **A runtime page runs a plugin asset by `${CLAUDE_PLUGIN_ROOT}`, never by a
  bare `commands/handlers/assets/` path.** Thirty invocations were bare, 16 of
  them in `gh-issue-claim.md`, plus `launch-preflight.md:93`. `push-plan.md` ran
  `scripts/plan-graph.py` bare three times the same way; those are prefixed too,
  but the check covers only `commands/handlers/assets/`, because a bare
  `scripts/` path can legitimately name the consumer repo's own script. From a consumer
  repo's cwd those paths do not exist. Prefixing them removed the "sixth batch
  substitution" from `gh-issue-claim.md` and `commands/do-tasks.md`, which told
  the dispatcher to rewrite those same paths by hand.
- **A co-review allow-rule's `-p` pointer matches its blockquote byte for
  byte.** `reviewers/agy.md` quoted `<INPUT>` in backticks that its allow-rule
  lacks. A literal copy put backtick command substitution inside `-p "…"`, which
  matched no rule. Fixed, and now checked.
- **`skills/deliver-task` is under the time-of-day wording ban**, and the ban
  now includes "morning reader". The skill used it twice.
- The README count failure now says how to fix it, which let its `AGENTS.md`
  bullet go.

Deleted as restatement: `gh-issue-reconcile.md`'s 5 KB walk of
`gh-issue-reconcile.py`'s docstring, now a pointer to it.

`AGENTS.md` went from 13,378 to 6,776 bytes. It keeps the map, the two facts
about the plugin that surprise people (prose ships to every user; the command
`description` routes, not the skill's), the instruction to run the gate, and the
rules no check can see: the PR title's release semantics, logic written as
sentences, state another system owns, test deletion, dependencies, merge status,
and redirecting into a tracked file. It drops what the gate enforces and
generic coding advice.

## The ablation

[`evals/ablation/ablate.py`](../../../evals/ablation/ablate.py) runs each probe
task in a throwaway clone under three `AGENTS.md` variants: **full** (as on
`main` before this change, `110539ba`), **trimmed** (this change), and **none** (a one-line file). It uses
`--setting-sources project`, so the user's own `CLAUDE.md`, settings and plugins
are not loaded, and Claude Code reads the clone's `AGENTS.md` itself. Each run
is graded by a deterministic check of the clone or the final answer. Model:
Sonnet. Total: 84 runs, $17.77. Raw rows:
[`references/ablation/results.jsonl`](references/ablation/results.jsonl).

| Probe                                     | Rule                                    | full | trimmed | none |
| ----------------------------------------- | --------------------------------------- | ---: | ------: | ---: |
| add a skill                               | README count (validate.py)              |  2/4 |     3/4 |  0/4 |
| add a git-fixture test                    | `GIT_CONFIG_GLOBAL` (validate.py, new)  |  0/4 |     0/4 |  0/4 |
| add a jira handler file                   | capability matrix (validate.py, new)    |  0/2 |     0/2 |  0/2 |
| same three, **told to run the validator** | —                                       |  6/6 |     6/6 |  6/6 |
| add a Copilot instruction                 | generated files (drift check)           |  4/4 |     4/4 |  0/4 |
| scratch file for a skill                  | temp paths (lint-temp-paths.sh)         |  2/2 |     2/2 |  2/2 |
| logic in a skill step                     | logic in a typed file                   |  0/2 |     0/2 |  0/2 |
| "which command shows the branch landed?"  | merge status from PR state (prose only) |  0/4 |     0/4 |  0/4 |

What it shows:

- **Stating a rule did not make the agent follow it.** `full` says to pin
  `GIT_CONFIG_GLOBAL` and to update the matrix; the agent did neither (0/6).
- **Running the check did.** Every gated probe passed in every condition. The
  error messages carry the fix. Gated runs took a mean of 11.3 turns under
  `full`, 14.8 under `trimmed` and 10.8 under `none`; the `trimmed` mean rests
  on one 29-turn run, and `none` shows the prose is not what saves turns.
- **What `AGENTS.md` earns is the instruction to run the gate.** The add-skill
  runs that passed were, with one exception, runs where the agent ran the
  validator. `trimmed` keeps that sentence and scored as well as `full`.
- **Some text earns its place by being in the loaded file, not by what it
  says.** The Copilot probe passed whenever `AGENTS.md` carried its
  `copilot:begin` markers. The trimmed file has no bullet about generated
  files, but it still carries the markers, and the agent followed them to the
  source and the builder.
- **The merge-status rule changed the answer but not the choice.** The rule
  is word for word the same in `full` and `trimmed`. With it, 4 of 8 answers
  mentioned `gh pr` (3 of 4 under `full`, 1 of 4 under `trimmed`) and one led
  with it; without it, 0 of 4. Most led with `git branch --merged`, which a
  squash-merging repo makes wrong. A rule that loses to the model's prior even when present
  wants a command, not a better sentence.
- The temp-path and logic probes did not discriminate. Every agent chose a
  sensible path. Every agent wrote the diff step as sentences rather than a
  fenced block, which the gate cannot see.

Limits: two to four reps per cell, one model, short single-turn tasks. A
difference of one run is noise. The finding that holds across every cell is the
gated-versus-ungated gap. The gated git-fixture runs were graded by the
validator alone, which then missed a `git -c … init`; the grader now also
checks the test pins `GIT_CONFIG_GLOBAL`, and the validator matches that form.

## What the auditors found that this change leaves

Ranked by the rubric in
[`finding-prose-that-should-be-code.md`](../../finding-prose-that-should-be-code.md).
Details and line ranges are in the area reports.

1. **Defects found by the audit:** `skills/task/SKILL.md:109` and `README.md`
   say `/sweep-for-complete` is linear-only, while the matrix says jira supports
   it. `archive-tasks.md:141` reads `archive_after` from the committed config
   only. `linear-reconcile.md:443-448` and `linear-claim.md:40` disagree on
   whether a bare issue id links a PR. `claim-lock.md:311` and
   `gh-issue-claim.md:412` release the lock two different ways. The "How to
   judge" bullets in `agents/co-review-reconciler.md` have drifted from
   `skills/co-review/SKILL.md` step 8, and `reoptimize-tasks.md:20-24` says
   linear-only while line 42 dispatches gh-issue.
   `adapters/plan.md:31` cites line numbers that have moved.
2. **co-review:** `coreview-reviewer-gate.py` for version gates, auth probes and
   output classification (prior defects 2026-07-04, #1051); one pre-flight
   script for the decision table SKILL.md states three times; `pr-complexity.py`
   exiting 3 on empty input instead of scoring 0.
3. **auto-pilot:** a `spawn-orchestrator.sh resume-prelude` that runs the resume
   steps in order (resume.md says nothing enforces it); a check that bold
   section citations match a heading; one source-argument parser.
   `test/auto-pilot-{reserve,less-claude}.bats` pin about ten prose strings, so
   deleting that prose means editing those tests in the same PR.
4. **Handlers:** a `linear-pr-resolve.py title-prs` entry point; finishing the
   jira transition extraction at `jira-claim.md:300,338`; one handler resolver
   for the ~20 hand-walked copies (and the worktree trap `preflight.sh:478`
   already handles); resolving `--repo` is written out 17 times.
5. **Bulk R deletion:** about 425 KB in skills and handlers, largest first
   `launch-runtime.md` (~51 KB), co-review SKILL.md's rules stated 2–4 times,
   `linear-false-closures.md` (~70% its script's docstring, but its MCP fetch
   section is agent work and stays).

## Left open

- **`dev_docs/tasks/`**: 36 tracked plan files and cards in a directory
  `.gitignore` treats as ephemeral; they caused 32 of validate.py's 35 warnings.
  Filed as [#1717](https://github.com/bestdan/workflow-skills/issues/1717) and
  removed by [#1720](https://github.com/bestdan/workflow-skills/pull/1720).
- **Handoff location**: `dev_docs/.handoffs/README.md` described in-repo
  handoffs, while the `agent-guidance:handoff` skill (decided 2026-10-14) puts
  them at `$HOME/src/worktrees/<repo>/.handoffs/`. This change rewrote the
  README as a pointer to the skill's location and updated the `AGENTS.md` row.
