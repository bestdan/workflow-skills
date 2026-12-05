# Prose-to-enforcement audit: commands/_.md (top level, minus auto-pilot), agents/_.md, evals/README.md

Scope: 27 command files, 2 agent files and evals/README.md, about 381KB in total. Repo files were only read, never edited. This report is built from four parts:

- Part A: `do-tasks.md`.
- Part B: `doctor.md` and `push-plan.md`.
- Part C: everything else, plus the command/skill twins. I audited this part directly.
- Part D: task-config, garden-backlog, promote-tasks, sweep-for-archive and archive-tasks.

Parts A, B and D were audited by forks working to the same brief. Each part below has its own per-file table rows, its findings in the brief's format, and its totals. All percentages are rough estimates by bytes.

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
| **total** | 30 files, ~381KB                       |    **~90KB** |        **~19.5KB** |

Once the top candidates land, another 45-60KB or so becomes deletable. That comes from the resolver (about 20KB), linear-wip (11KB), the dispatch-prompt template (10KB), the list-tasks render (5.5KB), the twin rule (5.5KB) and the doctor helpers (6.5KB). Some of this overlaps the R deletions counted above, so do not add it to the 90KB as is.

Cross-cutting notes:

- The legacy-migration preflight blockquote is copied into 8 files (Part A).
- `evals/README.md` and `jev-description-collision.py:22` both say the eval manifest has 14 rows. `evals/manifest.tsv` has 19.
- Seven command/skill twins exist, all seven descriptions differ, and the decision record's table lists only six names; `worktree-teardown` is the one added since.

---

## Part C — remaining commands, agents/, evals/README.md, twins (audited directly)

### Per-file table (percentages are rough estimates by bytes)

| path                                 | bytes | %R | %E | %J | %H | verdict                                                                                                             |
| ------------------------------------ | ----: | -: | -: | -: | -: | ------------------------------------------------------------------------------------------------------------------- |
| commands/assess-task.md              |   904 | 30 | 20 | 50 |  0 | Thin router, fine. Arg list duplicates SKILL.md usage block (twin).                                                 |
| commands/tutor.md                    |  1204 | 30 | 20 | 50 |  0 | Thin router, fine.                                                                                                  |
| commands/orchestrate-coders.md       |  1805 | 30 | 30 | 40 |  0 | Thin router; its argument-hint has already drifted from the SKILL.md usage line (`--non-interactive` missing).      |
| commands/select-coder.md             |  1867 | 30 | 30 | 40 |  0 | Thin router; argument-hint missing `--cao-fleet`, `--non-interactive` that SKILL.md documents.                      |
| commands/deliver-task.md             |  3479 | 55 | 15 | 30 |  0 | Router, but lines 18-50 re-list every flag and the lifecycle that `skills/deliver-task/SKILL.md:39-55` owns.        |
| commands/worktree-teardown.md        |  2753 | 10 | 10 | 80 |  0 | Good; allowed-tools caveat (42-48) is real judgment.                                                                |
| commands/refresh-coder-comparison.md |  1263 | 20 |  0 | 80 |  0 | Fine.                                                                                                               |
| commands/revert-landing.md           |  1993 | 15 |  0 | 85 |  0 | Model "script owns it, prose = stdout contract" — keep.                                                             |
| commands/sweep-stale-claims.md       |  3110 | 25 | 10 | 55 | 10 | Good wrapper; step 1-2 config-read is the cross-file handler-resolution copy.                                       |
| commands/co-review-stats.md          |  4211 | 25 | 10 | 65 |  0 | "How to read it" partly restates `scripts/co-review-stats.py:29-61` docstring.                                      |
| commands/find-false-closures.md      |  5447 | 30 | 25 | 35 | 10 | Handler-resolution boilerplate + bug narrative.                                                                     |
| commands/reoptimize-tasks.md         |  6698 | 20 | 25 | 45 |  0 | Contains a stale self-contradiction (linear-only vs gh-issue dispatched).                                           |
| commands/reconcile-tasks.md          |  7645 | 30 | 20 | 50 |  0 | Re-states gh-issue-reconcile's 4-row table.                                                                         |
| commands/complete-task.md            |  9851 | 30 | 15 | 50 |  5 | Per-handler parentheticals re-describe each handler file.                                                           |
| commands/sweep-for-complete.md       |  9940 | 20 | 15 | 40 | 25 | Cloud-routine measurement narrative (57-81) in runtime text.                                                        |
| commands/list-tasks.md               | 11088 | 30 | 35 | 35 |  0 | Hand-walked epic PR rollup + render format beside a scanner that could own both.                                    |
| commands/add-task.md                 | 11615 | 15 | 30 | 55 |  0 | Slug algorithm + id-shape validation are deterministic and copied from push-plan/plan-graph (and already diverged). |
| agents/co-review-reconciler.md       |  5837 |  0 | 45 | 55 |  0 | "How to judge" is a hand-mirrored copy of co-review SKILL.md step 8; already drifted.                               |
| agents/fact-reviewer.md              |  8198 |  8 | 10 | 82 |  0 | Mostly irreducible judgment; check 3 restates `check-reproducibility.sh` output.                                    |
| evals/README.md                      | 10675 | 30 | 10 | 40 | 20 | Contributor doc (H tolerated); restates eval.sh comments; carries stale row counts.                                 |

### Findings

- `[E] agents/co-review-reconciler.md:45-53 (~3.6KB)` — "How to judge" is declared **mirrored on purpose** with `skills/co-review/SKILL.md` step 8 ("Edit a judging rule here and edit it there in the same change", line 47). Evidence of drift already: the GitHub-Action pinning bullet differs (SKILL.md:411 adds "or your own check — e.g. `gh api repos/<owner>/<repo>/releases/latest`"; agent:51 does not), while the "Judge the proposed fix" bullet (agent:52 vs SKILL.md:412) is byte-identical. Detection predicate: for each `-` bullet under `## How to judge` (minus the mirror note), normalised whitespace, assert it appears verbatim in co-review SKILL.md's step-8 bullet list, and vice versa. Existing coverage checked: `rg -n "co-review-reconciler" scripts/ test/` (no hits); `rg -n "Mirrored|mirror" scripts/validate.py scripts/*.sh scripts/*.py test/ | rg -i "reconcil|judg|agents/"` (no hits). Action: new check `scripts/test-reconciler-mirror.sh` (or a validate.py rule) then shrink line 47's prose to one line naming the check. Confidence: high.
- `[E] commands/{assess-task,orchestrate-coders,select-coder,tutor,deliver-task,auto-pilot,worktree-teardown}.md frontmatter (~3.1KB of dead SKILL.md descriptions)` — twin pairs. All seven twins' descriptions differ (measured: e.g. select-coder cmd 782 chars vs skill 569; worktree-teardown is a 7th twin the decision record's "six names" table predates). Per `dev_docs/decisions/2026-09-21-command-descriptions-shadow-skill-descriptions.md` the SKILL.md description never routes, so ~3.7KB of SKILL.md descriptions are dead-but-maintained text, and the record's "Revisit when" names "a gate check" as the unfiled half (issue #836 is open and is about eval scheduling). Detection predicate: for each `commands/<n>.md` with `skills/<n>/SKILL.md`, either (a) require both descriptions byte-equal, or (b) require the SKILL.md description be a fixed stub (`"See commands/<n>.md — the command's description routes."`) so nobody tunes it. (b) deletes the dead text. Existing coverage checked: `rg -n "description|twin|shadow" scripts/validate.py` — only length checks (validate.py:261-266). Action: validate.py rule + collapse SKILL.md descriptions. Confidence: med (option choice is the owner's; the drift is measured).
- `[E] commands/select-coder.md:4,18-22; orchestrate-coders.md:4,17-22; assess-task.md:4,14-16; deliver-task.md:4,18-37 (~2.2KB)` — twin argument lists. Each command restates the flag list the SKILL.md usage block owns, and two have drifted: `skills/select-coder/SKILL.md:216` has `--cao-fleet` and `--non-interactive`, `commands/select-coder.md:4` has neither; `skills/orchestrate-coders/SKILL.md:43` has `--non-interactive`, command lacks it. Predicate: set of `--flags` in the command's `argument-hint` == set of `--flags` in the SKILL.md's fenced `/<name> …` usage line. Existing coverage checked: `rg -n "argument-hint" scripts/validate.py` (no hits). Action: validate.py twin-arg rule; then delete the per-flag bullets in the command (keep argument-hint) — ~1.8KB. Confidence: high.
- `[R] commands/deliver-task.md:39-50 (~1KB)` — lifecycle sentence and worker-worktree invariant restate `skills/deliver-task/SKILL.md` and `skills/auto-pilot/references/run-state.md` "Run worktree HEAD invariant". The command claims "adds nothing beyond routing" (line 15) and then adds this. Action: delete. Confidence: high.
- `[E] commands/{complete-task,sweep-for-complete,reconcile-tasks,reoptimize-tasks,find-false-closures,list-tasks,add-task}.md "Resolve the handler" (~1.2-2.5KB each, ~11KB across these seven; 14 files repo-wide carry the "Overlay the local override" sentence, 15 carry "Unknown task handler")` — the same fenced `cat` pair + overlay sentence + per-handler dispatch list + Glob fallback + unknown-value stop, hand-copied. It is deterministic: read two YAML files, take `handler:` (local wins), map (verb, handler) → handler file(s) or an UNSUPPORTED string. Existing coverage checked: `fd task-config scripts commands/handlers/assets` → only `task-config-resolve.py`, whose sole subcommand is `committed --base` (lines 144-149) and which deliberately does not parse YAML. Action: add `task-config-resolve.py handler --verb <verb>` printing `HANDLER=<h>` + `FILES=<abs paths>` or `UNSUPPORTED: <msg>` / `UNKNOWN: <value>` (exit codes 0/2/3), with the (verb→file, unsupported-message) table as data in the script; each command's §1 shrinks to ~4 lines. Note the "no YAML" constraint: `handler:` is a top-level scalar, readable with a line regex. Confidence: high (the copies are the cross-file item siblings also found).
- `[R] commands/complete-task.md:58-84 (~1.8KB)` — each handler bullet's parenthetical walks that handler's procedure (state resolution, idempotence, confirm, `save_issue`/`gh issue close --reason completed`/`Edit`/`transitionJiraIssue`), restating `commands/handlers/{linear,gh-issue,repo-pr,jira}-complete.md`. Line 35 says it "references rather than re-specifies… so the two cannot drift" — then re-specifies. Action: delete parentheticals. Confidence: high.
- `[R] commands/reconcile-tasks.md:86-97 (~0.8KB)` — restates the four-row invariant table at `commands/handlers/gh-issue-reconcile.md:31-34`. Also 14-19 + 46-64 partially restate the gh-issue rows. Action: pointer. Confidence: high.
- `[E] commands/reoptimize-tasks.md:2,20-24 vs 42-49 (~0.5KB)` — stale self-contradiction: line 20 "v1 implements the `linear` handler only… `jira` and `gh-issue` re-optimize are planned" while line 42 dispatches gh-issue; description says gh-issue is "report-only" while `commands/handlers/gh-issue-reoptimize.md:11` "applies the approved fixes as real edges". Predicate (generalisable): the handler set a dispatcher names as supported must equal the capability-matrix row in `commands/task-config.md` for that verb. Existing coverage checked: AGENTS.md says "nothing detects its drift" for the capability matrix; `rg -n "capability" scripts/validate.py` (no matrix rule). Action: fix the text now; the `--verb` table in the resolver above becomes the single source and a test asserts it matches the task-config.md matrix. Confidence: high (defect), med (check).
- `[H] commands/sweep-for-complete.md:57-81 (~2.4KB)` — cloud-routine measurement narrative ("no measured environment had done", "58 tools", "`gh auth status` exits 0 while reporting the token invalid", research doc citations) in runtime text that every sweep loads. Rule worth keeping is two lines: "In a cloud routine use `mcp__github__*` for the PR fallbacks and merge check; if absent, complete nothing — every issue lands in `left: unresolved`." Action: move narrative to the cited research records (already there). Confidence: high.
- `[H] commands/find-false-closures.md:9-22 (~1KB)` — bug-origin narrative; keep one sentence. Confidence: med.
- `[E/R] commands/list-tasks.md:64-76, 82-131 (~5.5KB)` — epic rollup combining scanner output with `gh pr list` (slug match on `task/<epic_slug>_`, precedence merged>open>file, tallies) and the exact render format (line formats, empty-owner rule "never `@` with no handle or `@None`" line 90, section order, summary line). Prior defect: commit 3deb3802 "fix(task): address epic-rollup review — PR-derived done, owner handling"; `scripts/task-scan.py:632` itself prints "file-based rollup only — does not include task-loop PR". Deterministic. Existing coverage checked: `rg -n "headRefName|task-loop|render" scripts/task-scan.py` (only the disclaimer); `rg -ln headRefName scripts/ commands/handlers/assets/` (no list-tasks helper). Action: `task-scan.py --prs-json <file> --render` (agent runs the two `gh pr list` calls, saves JSON, script merges and prints the board); delete 64-76 and 82-131 down to the call + stdout contract. Confidence: high.
- `[R] commands/list-tasks.md:58-62, 105 (~1.6KB)` — restates `task-scan.py`'s JSON fields and rank ordering (rank keys also in `skills/task/SKILL.md` Ranking). Action: pointer. Confidence: high.
- `[E] commands/add-task.md:34-50 (~0.7KB)` — slug algorithm (lowercase, strip fixed filler list, ≤50 chars, `-2`/`-3` collision suffix) + expiry date computation (26). Deterministic. Existing coverage checked: `rg -n "filler|slugify|def slug" scripts/ commands/handlers/assets/` → only `worktree-config.sh:197` (different rules). Action: `task-slug.py "<title>" --tasks-dir …` printing slug + created + expires. Confidence: high (small; ranks low — no prior defect).
- `[E] commands/add-task.md:72-77 (~1.6KB)` — `is_blocked_by` validation hand-copies tracker id regexes from push-plan.md §4.3/§5.3/§5b.3. Divergence already present: add-task says gh-issue is "prefixed form only `/^\S*#\d+$/`… never a bare number", while `scripts/plan-graph.py:52` (the shipped shape) is `^(\S*#)?\d+$`, which accepts bare numbers. Existing coverage checked: `rg -n "id.shape|id_shape" scripts/plan-graph.py` → `--id-shape` exists but classifies one handler's shape. Action: add a `plan-graph.py classify-ref <ref> --handler <h> --tasks-dir` mode (or reuse its `tracker-id`/`unknown-slug` classification) and replace 74-75 with the call. Confidence: med (the bare-number divergence may be intentional by context, but nothing records that).
- `[R] commands/add-task.md:94-107 (~1KB)` — drafted-task field table duplicates **Field reference** in `skills/task/SKILL.md`. Action: pointer (keep the "handlers must return an artifact id" contract). Confidence: med.
- `[J-verbose] commands/complete-task.md:18-29 (~1KB)` — trust-boundary blockquote says the same thing four ways. Could be 3 lines. Confidence: high.
- `[J-verbose] commands/reconcile-tasks.md:9-38 (~1.5KB)` — doctrine intro; ≥50% shorter possible. Confidence: med.
- `[R] commands/co-review-stats.md:44-48 (~0.4KB)` — restates the `score` formula in `scripts/co-review-stats.py:52-61` docstring (the prose even says "The definition is the script's docstring"). Keep the reading guidance (36-43, 53-56), which is judgment. Confidence: med.
- `[E] commands/co-review-stats.md:4,22-28 (~0.5KB)` — pass-through flag list stated three times (argument-hint, prose list, fenced call). Predicate: argument-hint flags ⊆ `co-review-stats.py` argparse flags. Action: low priority. Confidence: med.
- `[R] agents/fact-reviewer.md:58-67 (~0.7KB)` — restates `scripts/analysis-pipeline/check-reproducibility.sh` verdict semantics and restore guarantee. Keep "`n/a` is not a pass"; pointer for the rest. Confidence: med.
- `[E] evals/README.md:172,177 (~0.1KB, stale)` — "the 14 manifest rows", "the 14 rows only": `evals/manifest.tsv` has 19 non-comment rows today (`rg -vc '^#|^\s*$' evals/manifest.tsv` → 19); same stale "14 cases" at `dev_docs/research/2026-09-17-jev-applications/references/jev-description-collision.py:22`. Predicate: same shape as validate.py's README skill-count rule — any "N manifest rows/cases" phrase must equal the manifest row count. Action: drop the number (cheapest) or add the count rule. Confidence: high.
- `[R] evals/README.md:48-84 (~2.6KB)` — tree-guard mechanics (porcelain + `git diff HEAD` hash, `-uall`, ignored-path hole) restate `scripts/eval.sh:73-91,197` comments and `test/eval-tree-guard.bats`. Contributor doc, so lower priority; keep the two behavioural consequences (row = harness failure; residue is not reverted). Confidence: med.
- `[H] evals/README.md:103-126 (~1.6KB)` — dated measurements (2026-09-22 41/42, "Observed on local-review"). Contributor doc, H tolerated; could move to #840 / a dated record. Confidence: low.

### Twin duplication summary (commands/<n>.md vs skills/<n>/SKILL.md)

| name               | cmd bytes | skill bytes | duplicated content                                                 | description equal?    |
| ------------------ | --------: | ----------: | ------------------------------------------------------------------ | --------------------- |
| assess-task        |       904 |       10851 | arg list (2 flags)                                                 | no (295 vs 584 chars) |
| auto-pilot         |      3631 |       29257 | (other auditor)                                                    | no (379 vs 593)       |
| deliver-task       |      3479 |       34564 | 7-flag list + lifecycle + worktree invariant (~2.4KB)              | no (306 vs 705)       |
| orchestrate-coders |      1805 |       13604 | arg list (drifted: `--non-interactive`)                            | no (681 vs 485)       |
| select-coder       |      1867 |       13707 | arg list (drifted: `--cao-fleet`, `--non-interactive`)             | no (782 vs 569)       |
| tutor              |      1204 |       10747 | arg list (4 forms)                                                 | no (364 vs 664)       |
| worktree-teardown  |      2753 |       22890 | none material — command is a script runner, skill is the reference | no (801 vs 714)       |

Bodies do not duplicate beyond argument lists (and deliver-task's lifecycle). The real duplication is (1) the dead SKILL.md descriptions and (2) the flag lists. Neither is checked.

### Top E candidates from this part

1. **Reconciler mirror sync test** — `scripts/test_reconciler_mirror.py` (~40 lines): parse bullets under `## How to judge` in `agents/co-review-reconciler.md` and step 8's bullet list in `skills/co-review/SKILL.md`, normalise whitespace, assert set equality; print the diff. Prior defect: drift already present (pinning bullet). Deletes: line 47's 5-line mirror note → one line. Fixes the drift on first run.
2. **Handler-dispatch resolver** — `task-config-resolve.py handler --verb <verb>` (~80 lines + test): line-regex read of `handler:` from the committed then local file (local wins), a `VERBS = {verb: {handler: files | "UNSUPPORTED: msg"}}` table, exit 0/2(unsupported)/3(unknown). Deletes ~11KB across the seven commands here (plus do-tasks/push-plan/task-config/archive/promote/garden copies the sibling parts count). Pair with a test asserting the table matches the `commands/task-config.md` capability matrix — which also fixes the reoptimize-tasks contradiction class.
3. **Twin consistency rule in validate.py** (~30 lines): for each command/skill twin, (a) argument-hint `--flag` set == SKILL.md usage-line flag set; (b) SKILL.md description equals a fixed "routed by commands/<n>.md" stub, or equals the command's. Deletes ~1.8KB of duplicated flag bullets and ~3.7KB of dead SKILL.md descriptions. Prior defect: two measured drifts.
4. **`task-scan.py --prs-json --render`** for `/list-tasks` (~120 lines + tests): merges PR rollup and renders the board. Deletes ~5.5KB of list-tasks.md. Prior defect: commit 3deb3802; script disclaimer at task-scan.py:632.
5. **Tracker-ref classifier** — expose `plan-graph.py`'s id-shape classification for a single ref (`classify-ref`) and call it from add-task step 4 (~25 lines). Deletes ~1.4KB; surfaces the existing gh bare-number divergence.

### Totals for this part

- Delete (R+H): ~19KB (handler-dispatch parentheticals and restatements ~6KB, sweep-for-complete/find-false-closures narrative ~3.4KB, list-tasks restatement ~1.6KB, deliver-task ~1KB, add-task table ~1KB, evals README ~4KB, small items ~2KB).
- Deletable after the checks above land (E): ~23KB (resolver ~11KB, list-tasks render ~5.5KB, twin descriptions+flags ~5.5KB, add-task ~1.4KB, reconciler note ~0.3KB).
- Shrink (J-verbose): ~2.5KB.

---

# commands/do-tasks.md — prose-to-enforcement audit (fork slice)

Read in full (1277 lines). Byte figures are `sed -n | wc -c` over line ranges; class
percentages are estimates.

## Per-file row

| path                 | bytes | %R  | %E  | %J  | %H | verdict                                                                                                                                                                                                                                                                                         |
| -------------------- | ----- | --- | --- | --- | -- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| commands/do-tasks.md | 90698 | ~25 | ~25 | ~43 | ~7 | Claims to "reference rather than re-specify" handlers (line 13-16) but re-walks every handler's claim/no-claim/report flow; owns the only copy of the Linear WIP arithmetic (a script candidate); ~17 KB of gh-issue remote-dispatch prompt assembly carrying four self-reported prior defects. |

## Findings

### R — restates handler files

- `[R] commands/do-tasks.md:69-114 (~3.4KB)` — `--claim-only` per-handler walk (repo-pr claim protocol, linear token-comment lock, gh-issue ref lock, jira assignee). Evidence: restates `commands/handlers/repo-pr-execute.md:36` (Claim protocol), `linear-claim.md:116,161` (Pre-flight, Claim the issue), `gh-issue-claim.md:96-117` (Modes), `jira-claim.md:29` (Modes), `claim-lock.md` (ref lock semantics, 106-114). Existing coverage checked: `rg -n '^#+ .*(Modes|Claim the issue|...)' commands/handlers/*.md`. Action: pointer — one line per handler naming its "Modes"/"Claim" section; keep the mutual-exclusion sentence (or convert, see E5). Confidence: high.
- `[R] commands/do-tasks.md:115-156 (~3.2KB)` — `--no-claim` guard + checkout per handler. Evidence: gh-issue bullet (140-148) is near-verbatim `gh-issue-claim.md:117-140` (guard, `git switch`, degraded-path `switch -c`); linear bullet restates `linear-claim.md:116` pre-flight; jira restates `jira-claim.md:29-57`; repo-pr restates `repo-pr-execute.md` hand-off. Action: pointer; keep only the cross-handler rule "requires explicit id; stop if not claimed by caller". Confidence: high.
- `[R] commands/do-tasks.md:234-277 (~2.8KB)` — `-n N`, WIP cap, `claim-scan.sh` counting, multi-blocker readiness, size-gate auto-routing. Evidence: `repo-pr-execute.md:32,163` (`min(N, wip_limit - current_wip)` verbatim), `:177-205` (WIP limit, held wording), `:207-236` (size gate). The section's own header says "Both are defined in `repo-pr-execute.md`". Action: delete; the table at 225-232 already maps args. Confidence: high.
- `[R] commands/do-tasks.md:460-550 (~7.0KB)` — Linear single-mode 8-step walk (preflight, pre-flight, token-comment claim with live-window/state-backed eligibility, judge, branch verbatim, PR + magic words, move to review, bail). Evidence: `linear-claim.md:42` Find candidates, `:116` Pre-flight, `:161-206` Claim the issue, `:207` Judge, `:220` Move to review, `:249-274` Bail (both triggers, release-and-continue vs halt), `:17-41` PR body magic words (incl. "never exercised" caveat, which 528-535 repeats). Only non-restating content: the per-project WIP check inside pre-flight (484-488, ~400B), which belongs with E1. Action: delete to a pointer + that one rule. Confidence: high.
- `[R] commands/do-tasks.md:683-710 (~1.2KB of 2.3KB)` — gh-issue execution modes / claim-split pointer. Evidence: `gh-issue-claim.md:96-140`. Action: shrink to the `--project` refusal + a pointer. Confidence: high.
- `[R] commands/do-tasks.md:1232-1243 (~1.0KB)` — jira "single by nature" + claim-split. Evidence: `jira-claim.md:29-57`, and in-file 61-63 says the same. Action: delete (keep one line). Confidence: high.
- `[R] commands/do-tasks.md:1245-1277 (~1.8KB)` — Report. Evidence: `repo-pr-execute.md:346`, `linear-claim.md:275-281`, `gh-issue-claim.md:443`, `jira-claim.md:343`, plus in-file 679-681 and 1213-1218. Action: one line "report per the handler's Report section, or the batch step". Confidence: high.
- `[R] commands/do-tasks.md:279-316 (~1.2KB of 2.5KB) and 42-67 (~1.6KB)` — in-file duplication: Linear/gh-issue/jira execution-mode matrix is stated at 29-41, 42-67, 293-306, 693-706 and 1232-1240. Action: one matrix, delete the rest (~2KB). Confidence: high.
- `[R] commands/do-tasks.md:796-809 (~0.6KB)` — gh-issue ranking terms (`status:2_ready` + `auto:eligible` + `no:assignee`, prio order). Evidence: `gh-issue-claim.md:197` Find candidates. Action: pointer, keep the "stop at ranking" rule. Confidence: med.
- `[R] commands/do-tasks.md:163-193 (~2.0KB)` — handler resolution: fenced `cat` of both config files + "merge recursively, local leaf wins" + dispatch table + Glob fallback. Evidence: `commands/task-config.md:169-180` owns it; the same block is copied into 14 other commands/skills (`rg -n 'cat "\$ROOT/dev_docs/tasks/.task-config.local.yml"' commands skills` → 17 hits). Existing coverage: `commands/handlers/assets/task-config-resolve.py` exists but only picks the committed layer (no handler output, no overlay). Action: see E6 (cross-cutting, flag to parent). Confidence: high.

### H — history in runtime text

- `[H] commands/do-tasks.md:735-788 (~3.9KB)` — `gh-issue.remote_batch` default rationale: 2026-09-05 probe, "Amended 2026-09-17" blockquote, 2026-09-07 measurement, untested `add_repo` experiment. Evidence: all already recorded in `dev_docs/research/2026-09-05-cloud-session-plugin-and-proxy.md` and `2026-09-07-cloud-routine-plugins-and-gh.md`, which it cites. Action: keep ~3 lines ("defaults false; `true` needs the plugin installed by an environment setup script and a working repo-scoped `gh` credential; see <records>"), delete ~3.3KB. Confidence: high.
- `[H] commands/do-tasks.md:571-574, 641-645 (~0.6KB)` — 2026-09-05 probe findings for Linear batch. Action: one-line pointer. Confidence: high.
- `[H] commands/do-tasks.md:1007-1022, 1031-1039 (~2.1KB)` — "gh auth status exits 0" measured 2026-09-05 and 2026-09-07 (run id), "an earlier revision dropped the exit code". Action: keep the rule ("check exit code AND output; a positive check must be repo-scoped") in one sentence; move narrative to the research record (already there). Confidence: high.
- `[H] commands/do-tasks.md:790-794 (~0.35KB)` — "The first attempt at this feature did exactly that…". Action: keep rule, drop the anecdote. Confidence: high.

### E — mechanically enforceable / deterministic

- `[E] commands/do-tasks.md:341-458 + 599-633 (~11.4KB)` — Linear pre-claim WIP gate and batch bound: per-scope `slack = wip_limit − in_flight`, Unassigned bucket by clamped subtraction `max(0, all − Σconfigured)`, global ceiling from the all-projects count (never Σ per-scope), which counts are needed for which pick, per-candidate skip, direct-pick decline wording, `--claim-only` batch `Σ max(0, slack_p)` with dual decrement. This is the **only** home of the rule (`attendedness.md:10` names "`commands/do-tasks.md` for `linear`"; `linear-claim.md` has no WIP section). Self-reported defects: "clamped so a mid-count state transition can't … hand back phantom slack" (402-403), "do not sum … double-count" (410-412), "do not add open PRs … double-counts" (372-373), "an unscoped count … the gate never opens" (375-378). Detection/decision predicate: pure arithmetic over counts JSON. Existing coverage checked: `rg -n 'slack|in_flight|wip' commands/handlers/assets/linear-*.py` → none; `rg -l 'unassigned_wip_limit|global_wip_limit' scripts commands/handlers/assets` → only `scripts/test_linear_pr_resolve.py` (unrelated fixture). gh-issue's equivalent is already scripted (`gh-issue-claim.py wip`, clamp at :289-295). Action: new `linear-wip.py` (see Top 1). Confidence: high.
- `[E] commands/do-tasks.md:871-1143 (~17KB, of which ~10KB is assembly rules)` — gh-issue remote-dispatch prompt construction: inline branch literal from `branch-name`; inline `--max-estimate` as an integer; never inline `wip_limit` or secrets; rewrite every `python3 commands/` to `$CLAUDE_PLUGIN_ROOT/...`; self-check text with both rc and output conditions; non-interactive declaration with different wording from §3; election steps + `elect` exit table; omit `acquire`; two `find-task-refs` probe points + exit table. Self-reported defects: copied paths fail after self-check passes (966-969); config-read max-estimate silently drops the size gate (905-908); an earlier revision dropped the exit-code half (1010-1011); `task/<n>` literal makes every racer win (995-997). All are "does the rendered prompt contain/omit X" — fully checkable once the prompt is rendered by code. Existing coverage checked: `rg -ln 'python3 commands/' scripts/test*.py` → none; no prompt template/renderer under `commands/handlers/assets/` (`rg -l 'dispatch' commands/handlers/assets` reviewed). Action: see Top 2. Confidence: med-high (cold path: `remote_batch` defaults false).
- `[E] commands/do-tasks.md:961-972 (~1.1KB)` — "no `python3 commands/` may survive in the dispatched prompt" because `gh-issue-claim.md` spells asset calls repo-relative. Evidence: `rg -c 'python3 commands/handlers' commands/handlers/*.md` → gh-issue-claim.md 17, linear-false-closures.md 7, linear-archive.md 5, linear-sweep-complete.md 1. `scripts/validate.py:396-419` already rejects the bare form but only in command/SKILL bodies, and already accepts the `$CLAUDE_PLUGIN_ROOT/` shell spelling (:407). Action: see Top 3. Confidence: med (CONTRIBUTING says handler text is not substituted; the `$CLAUDE_PLUGIN_ROOT` env-var spelling must be confirmed set in Bash before rewriting call sites).
- `[E] commands/do-tasks.md:75-77, 563-564, 712-719, 1234-1236 (~1.0KB)` — argument contract: `--claim-only` ⊕ `--no-claim`; `--all/-n` + `--no-claim` → error text; `--project` only on linear (error text on gh-issue); jira `--all` degrade note; `--local` caps batch at 1. Also restated in `gh-issue-claim.md:98-101`. Predicate: argv → normalized JSON or exit 2 with the fixed message. Existing coverage checked: `rg -n 'mutually exclusive|claim-only.*no-claim' scripts commands/handlers/assets` → only preflight.sh's unrelated flags. Action: `do-tasks-args.py` (S, ~60 lines + test pair), delete the scattered sentences. Confidence: med (hot path, deterministic, but no recorded defect).
- `[E] commands/do-tasks.md:18-27 (~0.7KB)` — legacy-migration preflight blockquote, same text in 8 files (`rg -l 'Legacy migration preflight' commands skills` → add-task, archive-tasks, do-tasks, list-tasks, promote-tasks, repo-pr-execute, plan-with-docs, break-down-task). Predicate: blockquotes byte-identical, or replaced by a pointer to one owner. Action: cross-file — flag to parent; sync check or single owner in `skills/task/SKILL.md`. Confidence: med.

### J-verbose

- `[J-verbose] commands/do-tasks.md:1145-1212 (~4.9KB)` — rationale for comment election over ref lock in dispatched sessions, board-marker strand, mixed-path race analysis. Load-bearing rules: "dispatched sessions use the election, not `acquire`", "probe refs twice", "don't run a batch while a local `/do-tasks` works the same repo", "don't run two batches concurrently". Rest is design rationale for a dated decision record. Could be ≥70% shorter. Confidence: high.
- `[J-verbose] commands/do-tasks.md:876-941 (~4.9KB)` — which gates are discharged vs re-run in the session; the redundancy proof (`count + slack - 1`) and "say what this costs" paragraph. Keep the three-bullet split; ≥50% shorter. Confidence: med.
- `[J-verbose] commands/do-tasks.md:567-597 (~2.4KB)` — Linear connector self-check rationale. Keep the two rules (self-check line; `linear.remote_batch: false` opt-out); ~60% shorter. Confidence: high.
- `[J-verbose] commands/do-tasks.md:1041-1055 (~1.1KB)` — repo-mismatch refusal and why §3's unattended wording must not be copied; shrinks if Top 2 lands (the renderer owns the wording). Confidence: med.
- `[J-verbose] commands/do-tasks.md:22-27` — why skip-once is the fail-safe; one sentence suffices. ~0.3KB. Confidence: high.

### J (keep)

Modes list (29-41), 1a review-queue gate (195-217, a script call with its exit contract — the contract belongs in prose per the rubric), feasibility/scope prompt routing, the "one task per session" rule (242-248), the "dispatching session's attendedness never transfers" warning (654-661; not stated in `attendedness.md` — `rg -n 'never transfers|does not transfer|dispatched session' commands/handlers/attendedness.md` → none), the "Stop there" scope boundary for gh-issue Find candidates (802-809).

## Top 3 E candidates (ranked: prior defect > determinism > call sites > hot path > size)

1. **`commands/handlers/assets/linear-wip.py` — Linear WIP decision.** Prior defects: four self-warnings (phantom slack, double-count ×2, never-opening gate). Deterministic arithmetic; hot (every linear `/do-tasks`, single and batch); two in-file call sites (gate at 341-458, batch step 2-3 at 606-633) plus single-mode pre-flight 484-488. Shape per the MCP constraint: agent does the `list_issues` counts, pipes JSON in: `{scopes:[{id,name,wip_limit,in_flight|null}], all_projects_in_flight|null, global_wip_limit|null, pick:"project"|"unassigned"|"any"|"direct", direct_scope_id?, candidates:[{identifier, scope_id}], mode:"single"|"claim_only_batch"|"exec_batch", n?}`. Output JSON: `{needs:{per_scope:[ids], all_projects:bool}}` in a `--plan` mode (tells the agent which counts to fetch — replaces 361-399), then in decide mode `{slack:{id:n}, unassigned_in_flight, global_slack, verdict:"proceed"|"at_limit_global"|"at_limit_all_scopes"|"at_limit_direct", selected:[...], skipped:[{id,reason}], held:[...], messages:[...]}` with the exact decline strings. Mirror `gh-issue-claim.py wip`'s clamp. ~150 lines + `scripts/test_linear_wip.py` / `test-linear-wip.sh`. Deletes ~9KB of 341-458 and ~1.8KB of 606-633, leaving ~2KB (the `assignee`-filter requirement for the MCP call, the attendedness hand-off, the output contract).
2. **Render the gh-issue dispatch prompt in code: `commands/handlers/assets/gh-issue-dispatch-prompt.py` + a template file.** Prior defects: four self-reported (paths copied unprefixed fail after the self-check; max-estimate read from absent config drops the size gate; self-check dropped the rc half; `task/<n>` literal). Deterministic assembly from resolved values (`--repo --issue --base --branch-prefix --max-estimate`), calls `branch-name` itself, emits the prompt on stdout. Tests assert: no `python3 commands/`; no `wip_limit`, `api_key`, token; self-check contains both the rc and output clauses; `--max-estimate <int>` present; `acquire` absent; `elect` and `find-task-refs` exit tables present; unattended declaration present without "WIP gate". Cold path (opt-in) and L-sized (~120 lines + template ~150 lines), which is why it ranks below #1 despite more defects. Deletes most of 871-1143 assembly instructions (~10KB) — the template becomes the one home of the election/probe steps, so 1057-1135 shrink to "the template carries them". Same pattern applies to the Linear prompt at 634-663.
3. **Extend `scripts/validate.py:396-419` bare-handler-path rule to handler `.md` files** (requiring the `$CLAUDE_PLUGIN_ROOT/commands/handlers/...` shell spelling inside fenced/backticked `python3` calls). Prior defect: 966-969 (first script call fails after self-check). Deterministic regex already written; ~10-line change to the file glob + an allowlist-free fix of 30 call sites in 4 handler files (gh-issue-claim.md 17, linear-false-closures.md 7, linear-archive.md 5, linear-sweep-complete.md 1). S-sized, the cheapest proof per the rubric's "sequence by (1) and (5)". Deletes do-tasks.md 961-972 (~1.1KB) and the matching caveat in any other dispatcher. Precondition to verify first: that `$CLAUDE_PLUGIN_ROOT` is set as an env var in Bash for handler-driven calls (CONTRIBUTING's measurement covers substitution in command/SKILL text only); if it is not, the fix is the Glob fallback wording, not this lint.

Runners-up: E5 `do-tasks-args.py` (hot, deterministic, no defect); E6 handler resolution (cross-cutting, 17 copies — add a `handler` subcommand to `task-config-resolve.py` that prints the merged `handler:` value, which needs only a top-level-key read and so fits the stdlib-only constraint; report to parent as belonging to every `commands/*.md` auditor).

## Totals (do-tasks.md)

- **Delete (R + H):** R ≈ 23.0 KB (69-156 ~5.4, 234-277 ~2.5, 460-550 ~6.5, modes duplication ~2.0, 683-710 ~1.2, 1232-1243 ~1.0, Report ~1.5, 796-809 ~0.6, handler-resolve ~1.5 if E6 lands, misc ~0.8) + H ≈ 6.4 KB (735-788 ~3.3, 1007-1039 ~2.1, 571/641 ~0.6, 790 ~0.35) → **~29 KB**.
- **Shrink (J-verbose):** ~13.6 KB of text → ~5 KB, i.e. **~8.5 KB saved**.
- **Collapse via E conversion:** Top 1 ~10.8 KB → ~2 KB; Top 2 ~10 KB → ~2 KB; Top 3 ~1.1 KB → 0 (≈ 18 KB further), partly overlapping the H/J-verbose figures in 871-1143.
- Net: do-tasks.md could plausibly go from 90.7 KB to ~35-40 KB.

---

# Audit slice: commands/doctor.md + commands/push-plan.md

Byte figures are per-section `awk` counts; class percentages are estimates.

## 1. Per-file table

| path                  | bytes  | %R  | %E  | %J  | %H  | verdict                                                                                                                                                                                                                                             |
| --------------------- | ------ | --- | --- | --- | --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| commands/doctor.md    | 43,797 | ~19 | ~23 | ~56 | ~2  | Half the checks already call a script that prints a verdict, but the prose still re-interprets that script's classes and exit codes. Checks 1/1b/1c/5-exclude/11 are deterministic decision tables written out in prose with no script behind them. |
| commands/push-plan.md | 46,025 | ~21 | ~8  | ~61 | ~10 | Three near-identical per-tracker walks (§4.4/§5.4/§5b.4), the `--ready-only` caveat four times, two long dated-measurement blockquotes, and a bare `scripts/plan-graph.py` invocation that cannot resolve in a consumer repo.                       |

## 2. Findings

### doctor.md

- **[R] commands/doctor.md:465-509 (~2,200)**: explains the DEAD / OFF-MACHINE / MISSING / not-configured classes and the exit codes. Evidence: restates `scripts/coreview-rule-drift.py:1-45` (docstring, exit codes 0/1/2, "dead rules alone are not drift") plus the script's own rationale comments (`EXEMPT_PLACEHOLDERS`, lines 61-67). Existing coverage checked: `rg -n "DEAD|OFF-MACHINE|exit" scripts/coreview-rule-drift.py`. Action: add a `--doctor` mode to the script and replace the section with a pointer (see E#3). Confidence: high.
- **[R] doctor.md:510-552 (~2,300)**: the teardown re-run semantics (LIVE/DEAD/UNVERIFIED) and the three reasons it is "always WARN, never --fix". Evidence: `coreview-rule-drift.py:16-18,23-28` already states read-only, human repair, sandbox write-deny, and the teardown rationale. Action: keep one line ("WARN only; never --fix: the repair needs operator paths"), delete the rest. Confidence: high.
- **[R] doctor.md:596-602, 613-619 (~800)**: Check 9 and Check 10 re-list what each exit code means. Evidence: `scripts/co-review-ledger-sync.py:16` ("--check exits 0 for PASS … 1 for WARN") and lines 437-462 print the lines themselves; `dashboard.py status --doctor` does the same. Action: keep "quote its one line; exit 0 PASS, 1 WARN, never --fix" and delete the rest. Confidence: high.
- **[R] doctor.md:60-72, 367-372, 414-419 (~1,500)**: the local-override overlay and machine-scoped-key provenance, stated three times. Evidence: `commands/task-config.md` → "Local override"; `commands/handlers/assets/_secret_resolve.py:26,139-155,243-248` already refuses a committed `api_key_resolver`; `dev_docs/auth_key_access.md` → Provenance. Coverage checked: `rg -n "deep_merge|overlay|def .*merge" commands/handlers/assets scripts` found no merge helper; `task-config-resolve.py:31-34` explicitly declines to parse YAML. Action: replace with a call to E#2. Confidence: high.
- **[R] doctor.md:398-405 (~700)**: maps the `_secret_resolve.py --probe` stderr categories to fixes. Evidence: the categories are emitted by `_secret_resolve.py`. Action: have the helper print the remediation next to its category, then delete the mapping. Confidence: med.
- **[R] doctor.md:253-258, 288-293, 566-568 (~800)**: lists of validate.py's field rules, task-scan's JSON shape, and worktree-config's `explain` output format. Evidence: `skills/task/SKILL.md` Field reference / `scripts/validate.py`; the `scripts/task-scan.py` docstring; `scripts/worktree-config.sh:8`. Action: pointer. Confidence: high.
- **[E] doctor.md:79-115 (~2,500), Checks 1 and 1b**: YAML parses, `handler ∈ {repo-pr,gh-issue,jira,linear}`, scalar `default_project` deprecated, `projects` is a list with unique string `id`s, `wip_limit`/`max_estimate`/`global_wip_limit` are positive ints, and `global_wip_limit` < max(project wip_limit) gets a flag. Predicate: exactly those (all deterministic over the merged dict). Coverage: `rg -n "global_wip_limit|default_project" scripts commands/handlers/assets test` found only an unrelated fixture in `scripts/test_linear_pr_resolve.py`, so no validator exists. Action: E#2 then delete. Confidence: high.
- **[E] doctor.md:116-155 (~2,450), Check 1c**: infers `branch_prefix` from merged PR heads using a jq pipeline that does capture/unique, with a documented subtlety: keep bare heads and drop forks (a self-warning, which carries rubric weight). Predicate: set(prefix(head) for non-cross-repo merged heads) has length 1 and the element is non-empty → WARN. Coverage: `rg -l "isCrossRepository|branch_prefix" scripts commands/handlers/assets`. `gh-issue-claim.py` resolves prefixes (`find-task-refs`, `branch-name`) but has no inference subcommand. Action: add an `infer-prefix --repo` subcommand to `gh-issue-claim.py` that prints the WARN/PASS line, then delete about 2KB. Confidence: high.
- **[E] doctor.md:621-663 (~2,780), Check 11**: five `gh`/jq calls plus a four-row decision table (org → skip; admin and co-review required → WARN; …; a missing field is never PASS). Predicate: fully deterministic over the API JSON. Coverage: `rg -l "permissions.admin|required_status_checks" scripts commands/handlers/assets` found `scripts/land-pr.py:306-308`, which already reads ruleset `required_status_checks`. Action: a `scripts/gh-admin-check.py --doctor` that reuses land-pr's reader and prints one line (S, ~60 lines plus tests). Delete about 2.3KB. Confidence: high.
- **[E] doctor.md:339-349 (~850), "config not excluded"**: `git check-ignore -q` fails, `git ls-files --error-unmatch` fails, and handler ≠ repo-pr gives WARN, with a `--fix` that appends to `info/exclude`. Coverage: `rg -l "info/exclude|check-ignore" scripts commands/handlers/assets` found only `scripts/preflight.sh` (an unrelated use). Action: fold into E#2's `--doctor` lint, or a tiny subcommand. Confidence: high.
- **[E] doctor.md:331-333 (~300), merged-work local branches**: `git branch --list 'task/*'` cross-checked against merged/closed PRs. Deterministic. Coverage: `rg -n "git branch --list|task/\*" scripts commands/handlers/assets` found no hit except `claim-scan.sh` (claims, not local branches). Action: add a `--local-branches` mode to `claim-scan.sh`. Confidence: med.
- **[E] doctor.md:259-267 (~600)**: classifies validate.py messages as defaultable (`missing required field 'expires'`) or judgment by matching message text. `validate.py:647-648` says outright that /doctor does this classification itself. Action: add `validate.py --json` with a `fixable` flag per finding. Confidence: med.
- **[E, partial] doctor.md:221-228 (~600)**: Jira `estimate_field` ∈ returned fields and `priority_map` values ⊆ `allowedValues[].name`. The MCP fetch stays prose under the standing constraint, but the decision over the fetched JSON is scriptable (JSON on stdin). Low priority. Confidence: med.
- **[J-verbose] doctor.md:9-31 (~1,750)**: the scope-bar paragraph (14-19) is contributor guidance, not runtime text, and "no auto-migrate" is said twice (21-26 and 28-31). Could be about 500 bytes. Action: move the scope bar to `dev_docs/`. Confidence: high.
- **[J-verbose] doctor.md:408-413, 710-711 (~600)**: the opx/session notes are fine, but 710-711 ("if the check set grows past the size budget…") is a contributor TODO in runtime text. Delete it. Confidence: high.
- **[H] doctor.md:584 (#816) and 451-464 "spell it twice" (~900)**: the env-not-exported explanation is incident reasoning. Keep one line ("pass `--plugin-root "${CLAUDE_PLUGIN_ROOT}"` too; the env var is not exported"). Confidence: med.

### push-plan.md

- **[E: real defect] push-plan.md:172, 426, 616**: invokes `scripts/plan-graph.py` by a bare relative path. In a consumer repo there is no `scripts/plan-graph.py`; the plugin's script lives under `${CLAUDE_PLUGIN_ROOT}`. `validate.py:396-419` rejects bare `commands/handlers/` only, not `scripts/`. Coverage: `rg -n 'bare|PLUGIN_ROOT' scripts/validate.py`. The same shape appears at `skills/select-coder/SKILL.md:84` (`scripts/probe-coders.sh`, out of my slice). Action: E#1. Confidence: high (the path cannot resolve from a consumer cwd, though an agent may recover it by Glob).
- **[R] push-plan.md:175-187 (~900)**: walks plan-graph.py's classification (in-plan / tracker-id / unknown-slug), Kahn's algorithm, and its JSON fields. Evidence: `scripts/plan-graph.py:6-35` docstring, verbatim. Action: replace with "prints `{order, edges, classified, cycles, tracker_map}`; non-zero exit = cycle, stop". Confidence: high.
- **[R] push-plan.md:176-178, 246, 420-423, 611-613, 533, 666 (~600)**: the three id-shape regexes, restated about six times. Evidence: `scripts/plan-graph.py:50-54` `ID_SHAPES` (whose comment says it was lifted from this file, so the two copies can drift). Action: name `--id-shape <x>` and drop the regexes. Confidence: high.
- **[R] push-plan.md:429-477 vs 189-224, and 619-650 (~2,500)**: §5.4 and §5b.4 repeat §4.4's seed / skip-pushed / skip-held / build / record walk almost word for word. Only the create call and the container argument differ. Action: write one shared walk and keep per-tracker deltas of about 3 lines each. Confidence: high.
- **[R] push-plan.md:502-520 (~1,100)**: "Four things the helper settles". Evidence: `commands/handlers/assets/gh-issue-deps.py:11-31` (database id, create-missing-only, skip-with-warning, fail loudly). Action: pointer. Confidence: high.
- **[R] push-plan.md:87-94, 449-452, 509-511, 657-660 (~1,200)**: the `--ready-only` held-blocker caveat appears four times. Action: one statement, or compute it (E#4b). Confidence: high.
- **[R] push-plan.md:530-539, 663-670, 671-705, 720-725 (~2,500)**: §5.6, §5b.6, §6 and §7 re-describe the §4.5 cleanup gate and the `overview_written` rule. Action: keep §6's idempotency bullets that add something new (about 600 bytes) and delete the rest. Confidence: med.
- **[R] push-plan.md:28-36 (~500)**: the config overlay hand-merge. Same as the doctor finding; E#2. Confidence: high.
- **[H] push-plan.md:295-321 (~1,780)**: the 2026-09-16 curl-from-routine measurement, the #444/#500 ticket archaeology, and "do not re-derive". Belongs in `dev_docs/research/2026-09-05-cloud-session-plugin-and-proxy.md`, which it already cites. Keep: "Footer = human echo of the edge; the edge is authoritative." Confidence: high.
- **[H] push-plan.md:326-345 (~1,700)**: "Settled by task 8" and the footer-without-edge gap narrative. Move to a dated record or issue (it says "Unowned", so it needs an issue, not prose). Keep one line: "a footer alone is never a dependency". Confidence: high.
- **[H] push-plan.md:465-472, 387-393, 522-529 (~1,300)**: the gh 2.98.0 milestone measurement, #540, and the "local only still holds" blockquote. Keep the rules in one line each: "pass the milestone title, not the number"; "a hook refusing the non-GET means handing the command to the user"; "routines can read edges, not write them". Confidence: high.
- **[stale/defect] push-plan.md:556-558**: "`/do-tasks` execution is Linear-only". This contradicts §5's value note (347-352) and `commands/do-tasks.md:553-557`, which has a gh-issue batch path. Action: delete the note. Confidence: high.
- **[E] push-plan.md:58-67 (~800)**: epic resolution: exactly one `type: epic`; with several, prefer `<name>_plan.md`, else stop as ambiguous. Deterministic. `plan-graph.py:98` silently skips every epic. Action: plan-graph emits `epic: {path}|{AMBIGUOUS, candidates}|{NONE}` (rubric gotcha 5). Confidence: high.
- **[E] push-plan.md:203-212, 238-246, 442-445 (~1,500)**: translates `is_blocked_by` through the slug→id map, preserving the single-or-list shape, and rewrites kept dependents' slugs to ids. A deterministic file transform with no MCP. plan-graph has `--rewrite` seeding but emits no translated values. Action: E#4. Confidence: high.
- **[E] push-plan.md:250-266 (~600)**: the epic-deletion gate (kept set empty and `overview_written`). Small and deterministic, but it needs run-local state. Low priority. Confidence: med.
- **[J-verbose] push-plan.md:110-164 (~3,470)**: the §4.2 container rules. The case-2 "plan-dedicated" description-overwrite logic is spelled out at length and again in §5.2/§5b.2. Could be about 50% shorter. Confidence: med.

## 3. Top 3 E candidates (ranked: prior defect > determinism > call sites > hot path > size)

1. **validate.py: reject bare `scripts/…` invocations in runtime markdown.** There is a live defect at `commands/push-plan.md:172,426,616`, and the measured failure class is in `dev_docs/research/2026-11-14-plugin-root-substitution.md`. Implementation: extend the bare-handler-path rule at `scripts/validate.py:396-419` with a second regex `(?<!\$\{CLAUDE_PLUGIN_ROOT\}/)(?<!\$CLAUDE_PLUGIN_ROOT/)^\s*(?:python3\s+|uv run\s+)?scripts/[\w.-]+\.(py|sh)\b`, applied to lines inside fenced blocks in `commands/*.md` and `skills/**/SKILL.md`, excluding `references/`. About 15 lines plus 2 tests. Then fix the 3 push-plan lines and `skills/select-coder/SKILL.md:84`. Deletes no prose; it prevents a defect.
2. **`scripts/task-config.py` (uv script, pyyaml, like plan-graph.py): a merged config plus a lint.** `merged` prints the overlaid config as JSON. `lint --doctor` prints Check 1/1b/1d/exclude/provenance lines. This has the most call sites in the slice: the "overlay the local override" hand-merge appears in **16** runtime files (`rg -c "Overlay the local override|mappings merge recursively" commands skills`), and 23 files name `.task-config.local.yml`. The predicates are the Check 1/1b bullets above, plus `api_key`/`api_key_resolver` present in the committed file, plus the exclude check (`check-ignore`/`ls-files`). M, about 150 lines plus test pair. It lets us delete doctor.md 60-115 and 339-349 (about 4.5KB), the provenance repeats (about 1KB), push-plan 28-36, and the overlay paragraph in 14 other files (outside this slice). Caveat: assets are stdlib-only (`task-config-resolve.py:31-34`), so it goes in `scripts/` with a uv shebang, or as a minimal hand-written YAML subset. That trade-off is the main design question.
3. **`coreview-rule-drift.py --doctor`.** It prints the finished `PASS`/`WARN` line, including the per-reviewer stale counts and a `teardown allow-rules` line, as `co-review-ledger-sync.py --check` and `dashboard.py status --doctor` already do. Deterministic: the script already computes every class, and the prose only re-maps exit codes and counts into a format. Hot path: every /doctor run, run twice. S, about 40 lines in `scripts/coreview-rule-drift.py` plus tests in its existing test file. Deletes doctor.md 465-552 down to about 3 lines (about 4.2KB).

Runners-up:

- (4) Add `--translate`/`--apply-kept` to `plan-graph.py`, plus `epic` resolution and `held_blockers` output for `--ready-only`. This deletes about 3.5KB across push-plan §2, §4.4.3, §4.5.1, §5.4.3 and the four caveats.
- (5) Two one-line doctor checks: `gh-issue-claim.py infer-prefix` for Check 1c, and `scripts/gh-admin-check.py --doctor` reusing `land-pr.py:306` for Check 11. Together they delete about 4.5KB.

## 4. Totals (this slice)

- **Delete (R+H):** doctor about 9.1KB (R 8.3, H 0.8) and push-plan about 14.7KB (R 9.9, H 4.8), so **about 23.8KB**.
- **Shrink (J-verbose):** doctor about 2.0KB and push-plan about 2.5KB, so **about 4.5KB** saved.
- **Further deletable once the E checks land:** doctor about 8KB (Checks 1/1b/1c/exclude/11/7) and push-plan about 3KB.

---

# Slice: task-config, garden-backlog, promote-tasks, sweep-for-archive, archive-tasks

All five files read in full. Percentages are estimates by byte range (ranges measured with `sed -n | wc -c`).
Honoured "Do not re-propose": the `/task-config` wizard flow (steps 2–3) and promote-tasks' scope-fits-size-5 gate (line 88) are left as J.

## 1. Per-file table

| path                          | bytes | %R | %E | %J | %H | verdict                                                                                                                                                            |
| ----------------------------- | ----- | -- | -- | -- | -- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| commands/task-config.md       | 27727 | 38 | 10 | 48 | 4  | Matrix prose (l.37-49) and step-5 examples re-narrate handler files and the matrix itself. The run-scoped override table is the best E in the slice.               |
| commands/garden-backlog.md    | 21032 | 7  | 18 | 73 | 2  | Mostly real judgment spec. The status rules restate `garden-checks.py finalize`, and the "What may be written" rules are deterministic and belong in finalize too. |
| commands/promote-tasks.md     | 19504 | 19 | 22 | 57 | 0  | Hand-redefines task-scan's 6 checks and blocker resolution. The prose itself flags a post-backfill trap that a flag would close.                                   |
| commands/archive-tasks.md     | 12969 | 25 | 22 | 50 | 3  | Restates the secret-probe category table from auth_key_access.md and linear-archive.md. Argument and threshold resolution is mechanical.                           |
| commands/sweep-for-archive.md | 13453 | 8  | 12 | 77 | 0  | Mostly genuine orchestration. The exit-code workaround (l.94-103) is prose papering over an asset defect.                                                          |

## 2. Findings

### Cross-file items (siblings found these first; listed here only to record which of these five files take part)

- [E] Handler-resolution block (two `cat` lines plus "overlay … mappings merge recursively"): task-config.md:169-179 (927B, the canonical copy, which says it is "pasted identically"), promote-tasks.md:29-37 (556B), archive-tasks.md:157-165 (~560B), sweep-for-archive.md:53-60 (400B). garden-backlog.md:58 points to it instead of copying, which is the good form. See the sibling forks' `task-config-resolve.py` subcommand proposal. Existing coverage checked: `rg -n "def " commands/handlers/assets/task-config-resolve.py` has only `committed` (picks the committed layer at a fetched base). It does no merge and no `handler` read.
- [E] Legacy-migration preflight blockquote: promote-tasks.md:23 (343B), archive-tasks.md:26-28 (~250B). Counted by `rg -n "Legacy migration preflight" commands skills | wc -l`, which gives 8.
- [E] Local-override merge done by hand: task-config.md:157-167 and 179, promote-tasks.md:37, archive-tasks.md:165. 16 files in total (`rg -ln 'task-config.local.yml" 2>/dev/null' commands skills | wc -l`).
- **Probable defect (new):** archive-tasks.md:20 and :141 read the handler and `archive_after` from `dev_docs/tasks/.task-config.yml` alone, but task-config.md:159/179 says every command reads the merged view. So a local `archive_after` is ignored at :141. A shared `task-config-resolve.py merged --key archive_after` would remove the drift. Confidence: med (§1 of the same file does use the merged view for `handler:`).

### commands/task-config.md

- [R] task-config.md:39 (~3150B) restates per-handler verb support already encoded in the matrix rows above it. It also restates each handler file: gh-issue `remote_batch` (gh-issue.md / do-tasks.md), task-fill.md's backfill rationale, and the `after=` support already stated at promote-tasks.md:17. Evidence: every sentence maps to a matrix cell or names the handler file that owns it. Existing coverage checked: validate.py:793-852 checks the matrix against handler files for 5 verbs. Action: cut to the 3 legend lines that explain non-yes cells (`opt`, `hygiene`, `audit`, `plan`, `n/a`) and point to each handler file. Confidence: high.
- [R] task-config.md:41-49 (~3157B, ~2000B deletable) are per-verb paragraphs (archive, reoptimize, garden, reconcile, do) restating `<handler>-archive.md`, `gh-issue-reconcile.md`, `linear-reconcile.md`, `jira-garden.md` and do-tasks.md §batch. Action: one line per verb pointing to the handler file. Confidence: high.
- [R] task-config.md:253-257 (~2274B) are step-5 example confirmations that re-narrate the matrix in sentence form per handler. They have already drifted from it: the `linear` sentence omits reoptimize, reconcile, sweep-for-complete, auto-pilot and promote `after=`, which the matrix marks `yes`. Action: "read the handler's column and name every `yes`/qualified cell and every `no`". Confidence: high (drift verified against l.19-35).
- [R] task-config.md:97-147 (~2460B, ~1800B deletable) are YAML config-block examples for gh-issue, jira and linear. These restate the block each `<handler>-config.md` returns (l.76 already says the handler file returns it, and l.144-145 points to linear-common.md). Action: keep the `repo-pr` example and the top-level keys, and point to each `*-config.md`. Confidence: med (did not diff each block key-for-key).
- [H] task-config.md:202-209 (564B) is "Measured 2026-09-20 … bestdan/dotfiles". Action: keep the one-line rule (a token avoids a config PR) and move the incident to a dated record. Also [H] l.39 and l.256 repeat "probed 2026-09-05" (~600B); the dated research doc already exists, so link it once. Confidence: high.
- [E] task-config.md:213-237 (1873B) is the closed allowlist for run-scoped override tokens: unknown → refused by name, a command's own `k=v` matched first, `max-estimate` not read by promote. The prose itself records prior defects ("Two things the table says that prose kept getting wrong", l.230). Predicate: parse `$ARGUMENTS` tokens matching `^[a-z-]+=`, look each up in a `{token: (config_key, readers)}` table, refuse anything not in it or not read by the invoking command, and pass through command-owned args (`after=`). Existing coverage checked: `rg -n "Run-scoped|run-scoped|review-queue-limit|key=value" scripts/validate.py scripts/*.py scripts/*.sh commands/handlers/assets test` found nothing relevant. Readers re-derive it in promote-tasks.md, do-tasks.md, task-fill.md, gh-issue-claim.md and gh-issue.md (`rg -ln "Run-scoped overrides" commands skills`). Action: new `task-args.py` (top-5 #1), then shrink to the table plus one line. Confidence: high.
- [E] task-config.md:84-96 / 163-167: the idempotent exclude append (`git check-ignore -q … || echo … >> info/exclude`) is a one-liner, so it is fine inline per CONTRIBUTING. No action; noted so nobody re-proposes it.
- [J-verbose] task-config.md:11 (556B) restates l.9's exception at length; could be ~200B. task-config.md:157-167 (2143B) could be ~1200B once the merge is scripted. task-config.md:17 (511B) restates l.39's per-handler summary.

### commands/garden-backlog.md

- [R] garden-backlog.md:216-231 (1034B) are the status-derivation rules. They restate garden-checks.py:231-295 (`finalize_one`) and its docstring l.22-37, and l.217 already says finalize derives the status. Existing coverage checked: read finalize_one (STARTED → unchanged; quality pass + blocked/None → unchanged with the same two reason strings; quality_unknown; else refinement). Action: delete, leaving "status is derived by `garden-checks.py finalize`; judges propose none". Caveat: §4 is the judges' brief (l.284), so confirm the judges don't need it. They don't, because finalize overwrites their target. Confidence: high.
- [R] garden-backlog.md:253-257 (~420B), the "validity not settled holds status/kind/importance", restates garden-checks.py:208-216 and :283-285. Action: delete. Confidence: high.
- [E] garden-backlog.md:236-252 (~1200B), "What may be written", is deterministic over (record, row) and is **not** in finalize:
  - low confidence → drop that field's write and add `<field> low confidence: <why>`;
  - a `*_human_set` field → drop the write and add `<field> <verdict> disagrees with human-set <value>`;
  - a kind write only if confidence is `high`, `row.kind` is not null and the verdict differs;
  - an importance write only once importance.md's sign-off table is non-empty.
    Existing coverage checked: `rg -n "human_set|confidence|sign" commands/handlers/assets/garden-checks.py` shows finalize filters only on `validity_settled`. Today these rules, including the hard rule "never overwrite a human-set value" (l.351), are enforced only by each judge subagent reading prose, and the docstring's #1522 calibration shows judges diverge. Action: extend finalize (top-5 #2), then delete the bullets. Confidence: high.
- [E] garden-backlog.md:173-179 (370B) is the early exit. Rule 1 (`gardened_at` set and `updated_at` not later) is a pure row predicate. Rule 2 needs "quality passes", which is partly judgment, but `checks.has_acceptance_criteria` plus the human_set flags plus status can be pre-computed. Action: have `prejudge` emit `early_exit` for rule 1, and for rule 2 when the AC check passes, so the judges skip those rows. Confidence: med (rule 2 still has a judgment remainder).
- [E] garden-backlog.md:285-287: "a record that fails §3's shape gets a human_queue record". finalize only checks `key` (garden-checks.py:318). Predicate: required keys and enum values from §3's YAML. Action: add this to finalize. Confidence: med.
- [E] garden-backlog.md:295-328 (1912B) is report assembly: counts, outcome groups by fixed predicates, a per-ticket table, and a YAML dump. All of it is mechanical over the finalized records. Action: optional `garden-checks.py report`. This is a lower priority because it is not a correctness rule. Confidence: med.
- [H] garden-backlog.md:46-47 (~200B), "about 440k judge tokens (#1561) … 6M": keep only "--wide is gated on cost; see #1561".

### commands/promote-tasks.md

- [R] promote-tasks.md:79-84 (1077B) redefine the 6 deterministic checks. They restate scripts/task-scan.py:183-227 (`promote_gate`), including the reason strings. Action: delete, keeping "re-evaluate `required_fields_present`/`size_valid` against backfilled values" or replace it with E #3. Confidence: high.
- [R] promote-tasks.md:94 (1042B, ~800B deletable): the blocker resolution ("a blocker is satisfied when no present card carries that slug, or … `done`") restates task-scan.py:550-566 (`dependency_ready`, `unresolved_blockers`, which are in the scanner output). The prose never names those fields and has the agent resolve by hand. Action: "hold any card whose `dependency_ready` is false; report its `unresolved_blockers`", and keep the one-line why-hold-in-`new`. Confidence: high.
- [R] promote-tasks.md:67 (590B, ~450B deletable) restates task-scan.py's exclusions (`_archive`, `type: epic`, no frontmatter, fail-closed; docstring l.20-25 and l.466/503-514). Action: one-line pointer. Confidence: high.
- [R] promote-tasks.md:18 (703B, ~450B deletable) restates task-config.md:213-237 while saying "do not re-derive any of it here". Action: one line. Confidence: high.
- [R] promote-tasks.md:92 (~300B) repeats the justification for the scope gate already given at l.88. Delete. Confidence: high.
- [E] promote-tasks.md:77 (~1100B) is the "computed before backfill … re-evaluate yourself" trap, a warning the prose gives itself (rubric weight 1). Predicate: recompute the two checks with backfilled `priority`/`size`. Existing coverage checked: `rg -n "backfill" scripts/task-scan.py` found nothing. Action: `task-scan.py --backfilled <json>` (top-5 #3). Confidence: high.
- [E] promote-tasks.md:65 (~435B), the `after=` narrowing (keep `cards.new` whose `is_blocked_by` ∩ ids ≠ ∅), is deterministic. Existing coverage checked: `rg -n "after" scripts/task-scan.py` found nothing. Action: `task-scan.py --dependents-of a,b`. Confidence: high.
- [E] promote-tasks.md:13-21 (2995B), the argument grammar, has "contains" tests, the `after=`+`backfill-only` refusal, the jira `after=` refusal (l.39) and the `k=v` refusal. These are mechanical token rules re-derived per command. archive-tasks.md:102-107 copies the "contains" rule, and gh-issue-promote.md and jira-claim.md re-state it (`rg -ln '"contains"' commands skills`). Action: top-5 #1. Confidence: high.
- [J-verbose] promote-tasks.md:17 (1238B) could be ~600B: it carries design rationale and handler support that the matrix and the design doc already hold. promote-tasks.md:100-112 is J/spec, but the tier and Intent write lines (l.110) are dense and fine.

### commands/archive-tasks.md

- [R] archive-tasks.md:56-95 (2354B, ~2000B deletable) is the `_secret_resolve.py --probe` category walk (no-session, denied, not-found, unconfigured, malformed-ref, unknown-resolver). It restates dev_docs/auth_key_access.md:394-410 (the category table with remedies) and overlaps commands/handlers/linear-archive.md:30-55. Existing coverage checked: `rg -n "no-session|unconfigured|malformed-ref" commands/handlers dev_docs/auth_key_access.md`. Action: "run the probe; on non-zero, act on its category per auth_key_access.md". Confidence: high.
- [R] archive-tasks.md:9-17 and 38-55 (~1000B deletable) restate the 250-cap figure that linear-common.md `active_issue_quota` owns (the line says so itself) and the "no MCP archive mutation" fact from linear-archive.md. Action: one line each. Confidence: high.
- [H] archive-tasks.md:80-82 (~200B), "before the shared resolver landed they looked identical…": delete.
- [E] archive-tasks.md:100-153 (~3200B) covers argument parsing and threshold resolution: `14d`≡`14`; `--issues` overrides `--older-than` and skips the threshold; `--issues` is linear-only; `--all` is gh-issue-only; threshold = flag → `archive_after` → refuse to mutate. The rules are deterministic and fully specified. Existing coverage checked: `rg -n "older.than|archive_after" commands/handlers/assets/linear-archive.py scripts/task-scan.py` shows each per-handler script takes `--older-than N` but none resolves the precedence or the refusal. Action: fold into top-5 #1 as a `--resolve-threshold` mode (needs the merged config, which also fixes the defect above). Confidence: high.
- [J] archive-tasks.md:187-217 (report skeleton, scheduling) is fine. It is short.

### commands/sweep-for-archive.md

- [E] sweep-for-archive.md:94-103 (739B) is the workaround for linear-false-closures.py's ambiguous exit code. `die()` is `sys.exit("<msg>")` → 1 (linear-false-closures.py:133-134), which collides with "found false closures" → 1 (l.704). This is exactly rubric gotcha #3 ("a failed read is not a zero value"), and the prose states the defect itself. Predicate: `die` and the GraphQL error paths exit 4. Existing coverage checked: `rg -n "sys.exit|def die|return 1" commands/handlers/assets/linear-false-closures.py`. Action: give the asset distinct exit codes and a test, then cut l.94-103 to "exit 4 = leg failed, stop". Confidence: high.
- [R] sweep-for-archive.md:141-154 (843B, ~600B deletable) restates linear-archive.py:334-355: `--issues` has no cutoff but stays terminal-only, and `>PAGE` (250) refs are rejected at l.351. Action: one line. Confidence: high.
- [J-verbose] sweep-for-archive.md:9-28 (1251B → ~600B), 179-185 (531B → ~250B, the "why off by default" rationale) and 223-229 (488B → ~250B, the window-overlap rationale) carry correct judgment at roughly twice the needed length.

## 3. Top candidates for conversion to a check (ranked: prior defect > determinism > call sites > hot path > size)

1. **`commands/handlers/assets/task-args.py`, the shared argument and run-scoped-override parser.**
   - Prior defect: task-config.md:230 "prose kept getting wrong", plus the 2026-09-20 incident.
   - Fully deterministic. 5+ call sites (promote, do-tasks, auto-pilot, archive, gh-issue-promote/claim). Runs on every invocation.
   - Interface: `task-args.py --command promote-tasks -- $ARGUMENTS` prints JSON `{flags:[…], args:{after:[…]}, overrides:{wip_limit:5}, refused:[{token,reason}]}` and exits 2 on any refusal.
   - It holds a per-command table of flags and `k=v` args, the override table (token → config key → readers), and pair conflicts (`after=`+`backfill-only`; `--issues` drops `--older-than`; handler-gated flags given `--handler`).
   - Size and tests: ~150 lines, plus `scripts/test_task_args.py`. Make the table in task-config.md the generated view, or add a validate.py sync check between the table and the script's dict.
   - Deletes: promote-tasks.md:13-21 down to ~2 lines (~2.5KB), task-config.md:213-246 shrunk (~1.5KB), archive-tasks.md:100-153 (~2.8KB with `--resolve-threshold`), and the copies in do-tasks.md and gh-issue-*.md (sibling slices).
2. **`linear-false-closures.py` distinct failure exit code.**
   - Prior defect: stated in the prose (sweep-for-archive.md:98-101), and it violates rubric gotcha #3. Deterministic.
   - Change `die()` and the 3 GraphQL `sys.exit` paths to `print(…, file=sys.stderr); sys.exit(4)`. ~6 lines, plus 2 test cases in `scripts/test_linear_false_closures.py`.
   - Also update the docstring exit table (l.36).
   - Deletes sweep-for-archive.md:94-103 (~650B), and the leg no longer depends on stdout-sniffing. Size S.
3. **`garden-checks.py finalize`: enforce "What may be written", plus record shape.**
   - Prior defect: the #1522 judge divergence and #1576 in the asset docstring. The hard rule "never overwrite human-set" is currently enforced only by subagent prose. Deterministic. Runs once per ticket over a board.
   - Add ~70 lines in `finalize_one`:
     - for each write group in (size, importance, kind), drop it when the record's field confidence != high (low for size/importance; kind requires high);
     - drop it and add the exact disagreement string when `row[f"{f}_human_set"]`;
     - drop kind when `row.kind is None` or the verdict equals `row.kind`;
     - drop importance unless `--importance-signed-off`, which the caller reads off importance.md's table or which a helper parses.
     - Shape check: required keys and enums per §3 → add a human_queue reason.
   - Tests in `scripts/test_garden_checks.py`.
   - Deletes garden-backlog.md:236-260 (~1.6KB) and 216-231 (R, 1KB), and shrinks §4 for every judge brief.
4. (runner-up) **`task-scan.py --backfilled <json>` and `--dependents-of <slugs>`.**
   - Prior defect: a self-warning (promote-tasks.md:77). Deterministic. Hot, since it runs every promote.
   - ~40 lines: overlay `priority`/`size` per slug before `promote_gate`, and filter `cards.new` by `is_blocked_by ∩ slugs`.
   - Deletes promote-tasks.md:65 (part), 77, 79-84 (~2.5KB).
5. (runner-up) **Shared `task-config-resolve.py merged [--key K]`.** This is a cross-file finding the siblings raised. Note it needs YAML, which conflicts with the "assets stdlib-only" constraint in task-config-resolve.py's docstring (l.31-34), so it would need a `uv run --script` header like task-scan.py. It removes the 4 copies in this slice (~2.4KB) and the archive_after merged-view defect.

## 4. Totals for this slice

- **Delete (R+H): ~18.6KB.**
  - task-config ~9.8KB (l.39 3.15, l.41-49 ~2.0, l.253-257 2.27, l.97-147 ~1.8, H ~0.6)
  - garden-backlog ~1.65KB
  - promote-tasks ~3.6KB
  - archive-tasks ~3.2KB
  - sweep-for-archive ~0.6KB
- **Shrink (J-verbose): ~4.0KB.** task-config ~1.3KB, promote ~0.6KB, sweep-for-archive ~1.1KB, plus minor others.
- **Further deletable once the E checks land: ~10KB.** task-args ~5.5KB, finalize ~1.6KB, task-scan flags ~1.1KB, the false-closure exit code ~0.65KB, and the handler-resolution copies ~1.9KB (shared with the sibling finding).
