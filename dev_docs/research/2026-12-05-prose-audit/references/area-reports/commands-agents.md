# Prose-to-enforcement audit: `commands/*.md` (top level, minus auto-pilot), `agents/*.md`, `evals/README.md`

Scope: 25 command files, 2 agent files and evals/README.md, about 381KB in total. Repo files were only read, never edited. This report is built from four parts:

- Part A: `do-tasks.md`.
- Part B: `doctor.md` and `push-plan.md`.
- Part C: everything else, plus the command/skill twins. I audited this part directly.
- Part D: task-config, garden-backlog, promote-tasks, sweep-for-archive and archive-tasks.

Parts A, B and D were audited by forks working to the same brief. Each part file has its own per-file table rows, its findings in the brief's format, and its totals. All percentages are rough estimates by bytes.

## Overall top 5 E candidates

Ranked by the rubric: prior defect, then determinism, call sites, hot path and size.

1. **Reconciler mirror sync test** (Part C). The prior defect is drift that already exists: the GitHub-Action pinning bullet in `agents/co-review-reconciler.md:51` and in `skills/co-review/SKILL.md:411` already differ. Nothing checks the mirror; `rg co-review-reconciler scripts/ test/` returns nothing.
   - Build: `scripts/test_reconciler_mirror.py` plus a `.sh` wrapper, about 40 lines. It takes the bullets under "How to judge", normalises whitespace, and asserts set equality with the co-review step-8 bullets.
   - Size: S.
   - Deletes: the 5-line mirror warning at `agent:47`, reduced to one line. It also forces the existing drift to be fixed.
2. **`validate.py` rule for bare-path script calls** (Parts A and B). There is a live defect: `push-plan.md:172,426,616` and `skills/select-coder/SKILL.md:84` call `scripts/plan-graph.py`, which does not exist in a consumer repo. Part A found 30 bare `python3 commands/handlers/assets/…` calls across 4 handler .md files. `do-tasks.md:966-969` records the failure.
   - Build: extend the regex at `validate.py:396-419` to cover `scripts/…` and the handler `.md` glob. About 15 lines plus 2 tests.
   - Size: S.
   - Deletes: `do-tasks.md:961-972` (about 1.1KB) and the similar caveats elsewhere. Its main job is to prevent the defect.
   - Precondition: first confirm that `$CLAUDE_PLUGIN_ROOT` is set in the Bash environment for calls driven from handler files.
3. **One task-config resolver for the merged view and the handler dispatch** (all four parts). The overlay sentence, the `cat` pair, the per-handler dispatch list, the Glob fallback and the "Unknown task handler" stop are hand-copied into about 16 runtime files.
   - Defects already in these copies: Part D records an `archive_after` read that ignores the merged view. `reoptimize-tasks.md:20-24` contradicts its own dispatch at line 42, and its description calls gh-issue "report-only" while the handler applies edges.
   - Build: `task-config-resolve.py handler --verb <v>`, printing `HANDLER=` and `FILES=`, or `UNSUPPORTED:`, or `UNKNOWN:`, with exit codes 0, 2 and 3. Add a `merged [--key K]` subcommand alongside it. Put the verb-to-file table in the script as data, with a test that asserts it matches the capability matrix in `commands/task-config.md`.
   - Design choice: assets are stdlib-only (`task-config-resolve.py:31-34`). The options are a line-regex read of the scalar `handler:` key, or a uv/pyyaml script in `scripts/`.
   - Size: M, about 150 lines.
   - Deletes: roughly 20KB repo-wide, including about 11KB in Part C's seven dispatchers.
4. **`commands/handlers/assets/linear-wip.py`** (Part A). The Linear WIP gate math (per-scope slack, the clamped unassigned subtraction, the global ceiling) exists only in prose, and that prose warns about four of its own mistakes. It runs on every Linear `/do-tasks`.
   - Build: JSON in, verdict out, mirroring the clamp in `gh-issue-claim.py wip`. About 150 lines plus a test pair.
   - Size: M.
   - Deletes: about 11KB of `do-tasks.md` (lines 341-458 and 606-633).
5. **`task-scan.py --prs-json <f> --render` for `/list-tasks`** (Part C). The prior defect is commit 3deb3802 ("address epic-rollup review — PR-derived done, owner handling"), and `task-scan.py:632` itself says the rollup "does not include task-loop PR" data. The PR merge (slug prefix, merged > open > file precedence, tallies) and the board format are deterministic.
   - Build: about 120 lines plus tests.
   - Size: M.
   - Deletes: about 5.5KB of `list-tasks.md` (lines 64-76 and 82-131).

Runners-up, all detailed in their parts:

- A twin-consistency rule in `validate.py` (C). Command `argument-hint` flags must equal the flags in the SKILL.md usage line, which has already drifted for select-coder and orchestrate-coders. The SKILL.md description becomes a fixed stub, since the command's description is the one that routes. Deletes about 5.5KB.
- Render the gh-issue dispatch prompt from a template (A). It has four self-reported defects. Deletes about 10KB.
- `coreview-rule-drift.py --doctor` prints the finished status line (B). Deletes about 4.2KB.
- `gh-admin-check.py` (B). Deletes about 2.3KB.
- A shared `task-args.py` argument and override parser (D). Deletes about 7KB.
- A distinct failure exit code for `linear-false-closures.py` (D).
- `garden-checks.py finalize` (D).

## Totals (all estimates)

| part      | files                                  | delete (R+H) | shrink (J-verbose) |
| --------- | -------------------------------------- | -----------: | -----------------: |
| A         | do-tasks.md                            |        ~29KB |             ~8.5KB |
| B         | doctor.md, push-plan.md                |      ~23.8KB |             ~4.5KB |
| C         | 17 commands, 2 agents, evals/README.md |        ~19KB |             ~2.5KB |
| D         | 5 tracker commands                     |      ~18.6KB |             ~4.0KB |
| **total** | 28 files, ~381KB                       |    **~90KB** |        **~19.5KB** |

Once the top candidates land, another 45-60KB or so becomes deletable. That comes from the resolver (about 20KB), linear-wip (11KB), the dispatch-prompt template (10KB), the list-tasks render (5.5KB), the twin rule (5.5KB) and the doctor helpers (6.5KB). Some of this overlaps the R deletions counted above, so do not add it to the 90KB as is.

Cross-cutting notes:

- The legacy-migration preflight blockquote is copied into 8 files (Part A).
- `evals/README.md` and `jev-description-collision.py:22` both say the eval manifest has 14 rows. `evals/manifest.tsv` has 19.
- Seven command/skill twins exist, all seven descriptions differ, and the decision record's table lists only six names; `worktree-teardown` is the one added since.

## Parts

- Part A: [`commands-do-tasks.md`](commands-do-tasks.md)
- Part B: [`commands-doctor-pushplan.md`](commands-doctor-pushplan.md)
- Part C: [`commands-self.md`](commands-self.md)
- Part D: [`commands-tracker5.md`](commands-tracker5.md)
