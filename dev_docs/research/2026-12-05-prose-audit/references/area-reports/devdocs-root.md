# Prose-to-enforcement audit: contributor docs and live dev_docs

Scope: `CONTRIBUTING.md`, `README.md`, `.github/copilot-instructions.md` +
`.github/instructions/*.md` (generated), the 21 undated `dev_docs/*.md`,
`dev_docs/.handoffs/README.md`, and the 37 tracked files under `dev_docs/tasks/`.
Dated records skipped: **158 tracked paths under `dev_docs/` carry a
`YYYY-MM-DD` in their name** (`git ls-files dev_docs | rg '\d{4}-\d{2}-\d{2}' | wc -l`).

Percentages are byte estimates from reading each file, not a measurement.
"Existing coverage checked" names the `rg` I ran against `scripts/`, `test/`,
`commands/handlers/assets/`, `.github/workflows/` and `scripts/validate.py`.

## Bottom line

- **The biggest single item is not prose: 36 plan and card files under
  `dev_docs/tasks/` are tracked against the stated rule** (174 KB). They were
  force-added on purpose in July 2026 (commit bodies of #179 and #224 say so)
  to survive worktree cleanup. A later "2026-09-19 plan-scaffolding sweep"
  migrated the live ones to GitHub issues and said "The plan folder is being
  deleted" (quoted in `dev_docs/research/2026-09-20-predictive-scope/references/measurement/corpus.json:574`).
  It never was. Today they produce **32 of the 35 warnings `validate.py`
  prints**, which hides real ones. They include 14 `status: new` cards that no
  handler reads, because this repo's handler is `gh-issue`. A
  `test-handoffs-untracked.sh` twin closes this.
- **Four places have already drifted from the code they restate**:
  - `CONTRIBUTING.md` says "Four tiers"; `scripts/typecheck.sh:13` says FIVE.
  - `dev_docs/auth_key_access.md` §Provenance says enforcement lives in the
    bridging agent and a committed resolver is a "loud error". The helper now
    reads both config rungs itself, and it warns on stderr and ignores a
    committed resolver (`_secret_resolve.py:241-250`, #1426).
  - `README.md` tags `/sweep-for-complete` "linear-only (v1)"; the matrix says
    `jira: yes`.
  - `dev_docs/linear-read-fastpaths.md` step 5 says to wire a live test "into
    `scripts/check.sh`"; `check.sh:319-329` excludes `test-*-live.sh` by design.
- CONTRIBUTING states 29 rules. **17 are enforced by a named check, 3 are
  partly enforced, and 9 are not.** Of those 9, 5 could be checked
  mechanically (table below).

## 1. Per-file table

| Path                                                     | Bytes   | %R | %E  | %J  | %H  | Verdict                                                                                                                                                        |
| -------------------------------------------------------- | ------- | -- | --- | --- | --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CONTRIBUTING.md`                                        | 19,999  | 25 | 15  | 55  | 5   | The gate section restates `check.sh`/`validate.py`/`typecheck.sh`, and is stale. The checklists are E. The Python-idiom section is good J but verbose.         |
| `README.md`                                              | 29,014  | 40 | 5   | 55  | 0   | Hook prose (6 KB) restates script headers. The Trigger and handler-tag columns restate `argument-hint` and the capability matrix, and have drifted.            |
| `.github/copilot-instructions.md`                        | 7,024   | —  | —   | —   | —   | Generated from AGENTS.md spans. Drift is enforced by `test-copilot-instructions.sh`. It inherits AGENTS.md's false `dev_docs/tasks/` claim (§2 R-1).           |
| `.github/instructions/runtime-prompts.instructions.md`   | 4,953   | —  | —   | —   | —   | Generated from CONTRIBUTING spans. Inherits the "add its row" and "trigger eval" steps, which nothing enforces (E-5).                                          |
| `.github/instructions/shell.instructions.md`             | 1,282   | —  | —   | —   | —   | Generated. Every rule in it maps to `lint-shell.sh`/`lint-bash4.sh`/`test-shell.sh`. Fine.                                                                     |
| `dev_docs/README.md`                                     | 3,045   | 5  | 10  | 85  | 0   | Good. Its "`tasks/` is ignored except `.task-config.yml`" claim is false in the tree (E-1).                                                                    |
| `dev_docs/.handoffs/README.md`                           | 5,588   | 45 | 15  | 30  | 10  | Restates the `agent-guidance:handoff` skill's naming/front-matter/delete rules, and **conflicts with it on location** (the skill writes outside the checkout). |
| `dev_docs/auth_key_access.md`                            | 26,497  | 30 | 5   | 60  | 5   | The allow-list, grammar, timeout and category tables restate `_secret_resolve.py`. §Provenance is stale.                                                       |
| `dev_docs/auto-pilot-hardening.md`                       | 22,366  | 10 | 0   | 70  | 20  | "Status of the work" (task→PR list) is state GitHub owns.                                                                                                      |
| `dev_docs/auto-pilot.md`                                 | 6,638   | 10 | 0   | 90  | 0   | Fine.                                                                                                                                                          |
| `dev_docs/claude-auto-resume.md`                         | 1,936   | 90 | 0   | 10  | 0   | Whole file restates `scripts/claude-auto-resume.sh:1-40`, env-var table included.                                                                              |
| `dev_docs/external-agents.md`                            | 8,010   | 30 | 15  | 45  | 10  | The sandbox note repeats the checklist's last bullet. "Where this is already applied" is stale. The open question's revisit trigger has already fired.         |
| `dev_docs/finding-prose-that-should-be-code.md`          | 13,878  | 0  | 0   | 100 | 0   | The rubric. Out of scope to cut.                                                                                                                               |
| `dev_docs/garden-backlog.md`                             | 9,844   | 10 | 0   | 90  | 0   | Design doc, fine.                                                                                                                                              |
| `dev_docs/gate-performance.md`                           | 21,879  | 10 | 0   | 60  | 30  | 14 dated measurements in a live doc. `dev_docs/README.md` says raw figures belong in a dated `research/` record.                                               |
| `dev_docs/gh_issue_task_loop.md`                         | 16,712  | 10 | 5   | 85  | 0   | The §1 label table restates `labels.yml`, which the doc itself calls the single source.                                                                        |
| `dev_docs/linear-read-fastpaths.md`                      | 20,368  | 15 | 15  | 70  | 0   | "Add a fifth fast-path" prescribes copy-pasting `gql()`/`get_key()` (7 copies, one unhardened). Step 5 is stale.                                               |
| `dev_docs/linear-shared-scan.md`                         | 6,678   | 15 | 0   | 80  | 5   | "Follow-ups noted, not done" belongs in the tracker.                                                                                                           |
| `dev_docs/local-review.md`                               | 21,589  | 30 | 0   | 60  | 10  | The "agent contract / Modes" section restates `server.py` argparse and SKILL.md steps 2-4.                                                                     |
| `dev_docs/nightly-gh-issue-routine.md`                   | 16,805  | 5  | 30  | 55  | 10  | Executed as a prompt, not read as a doc. Step 0's preflight is four scriptable assertions. It carries its own prior defect and a silent-rename hazard.         |
| `dev_docs/releasing.md`                                  | 9,235   | 15 | 10  | 75  | 0   | The bump table restates the `bump-version.py` docstring. The "PR title is the release lever" rule has no check.                                                |
| `dev_docs/research_spike.md`                             | 31,577  | 20 | 0   | 60  | 20  | "The script surface" restates `--help` and the verb docstrings (and says so itself). "First adoption" (6.2 KB) is a dated story in a live doc.                 |
| `dev_docs/reviewer-quality-score-design.md`              | 24,885  | 0  | 10  | 90  | 0   | **Misfiled**: front matter `type: design, status: draft, created: 2026-07-14` is a dated design record sitting undated at top level.                           |
| `dev_docs/reviewer-quality-score-design-review-codex.md` | 5,021   | 0  | 10  | 0   | 90  | **Misfiled**: a review record of a 2026-07-14 draft, undated at top level. Belongs in `research/2026-07-14-…`.                                                 |
| `dev_docs/task-dashboard.md`                             | 46,849  | 25 | 0   | 70  | 5   | "Agent-facing commands" (4.4 KB) restates the argparse and module docstrings of `scripts/task-dashboard/*.py`.                                                 |
| `dev_docs/testing.md`                                    | 18,891  | 20 | 5   | 75  | 0   | Hard-coded assertion counts (744/726/14/33/13) go stale. The CI job table restates `ci.yml`.                                                                   |
| `dev_docs/typed-model-calls.md`                          | 15,486  | 0  | 0   | 75  | 25  | "The twelve that cost us something" is incident history, acceptable in a design doc. Not assessed further.                                                     |
| `dev_docs/tasks/**` (36 tracked `.md`)                   | 173,814 | —  | 100 | —   | 100 | Should not be tracked (E-1). 18 are `done`, 14 `new` (orphaned under gh-issue), 2 `active`, 1 `blocked`, 1 `DECISIONS.md`.                                     |

## 2. Findings

### Restates (R)

- **[R] `CONTRIBUTING.md:87-132` (~3.0 KB): "Five deterministic, blocking
  checks" plus a sub-list of what `validate.py` checks and a walk of the
  typecheck tiers.** Evidence:
  - `scripts/check.sh:296-311` runs eight top-level checks. The prose omits
    `dev-docs-layout.sh` and `lint-temp-paths.sh`.
  - The `validate.py` sub-list omits FORBIDDEN_WORDING, the dev_docs refs,
    `workflow-skills:` pointers, task cards and crush drift.
  - It says "Four tiers"; `scripts/typecheck.sh:13-32` says "FIVE TIERS"
    (`uv-runtime` was added). Already stale.

  Existing coverage checked: `rg -n '^run ' scripts/check.sh`,
  `rg -n 'TIERS' scripts/typecheck.sh`. Action: pointer. "`scripts/check.sh`'s
  `run` lines are the gate; each script's header says what it checks and why."
  Keep the two-sentence handler-stub note (gate item 2). Confidence: high.

- **[R] `CONTRIBUTING.md:45-85` (~1.2 KB of ~2.6 KB): flag-by-flag description
  of `--fast`/`--changed`/`--base`/`--no-cache`, plus "~127s against ~217s on
  an 18-core Mac".** Evidence: this restates `scripts/check.sh:8-25` (usage
  header) and `dev_docs/gate-performance.md`, and the timings rot. Action: keep
  the `just` recipe block, plus one line each on "`check-fast`/`check-changed`
  are not the gate". Confidence: high.

- **[R] `CONTRIBUTING.md:368-389` (~0.8 KB): how the copilot generator parses
  markers, and its two limits.** Evidence: this restates
  `scripts/build-copilot-instructions.py:38-52,144-146,182-193` (MAX_LINES,
  BARE_URL, unused-id failure), which already enforces both limits. Action:
  keep the two commands and "edit the source span, not the output". Delete the
  rest. Confidence: high.

- **[R] `README.md:135-229` (~6.0 KB): prose walk of the nine hooks.**
  Evidence: each paragraph restates its script's header:
  - `guard-foreign-worktree.py`
  - `guard-pinned-branch.py`: the accepted shapes, bypass env var and
    executor gaps.
  - `guard-enter-by-path.py`
  - `session-state-hook.py`: the 64 MiB/64 KiB limits, the TOML opt-in
    parsing rule, and the retention days.
  - `co-review-ledger-sync.py`

  The ordinal prose has no "seventh". It is `exit-worktree-guard.sh`, buried
  in the first paragraph. The count holds today (9 distinct scripts in
  `hooks/hooks.json`). Action: one 9-row table (event, matcher, script link,
  one clause), plus the opt-in and bypass names. The privacy sentence about
  what the collector sends is user-facing and worth keeping in two lines.
  Confidence: high.

- **[R] `README.md:29-51` (~1.1 KB): hand-run local-review usage and flag
  semantics.** Evidence: this restates `scripts/local-review/server.py`
  argparse (`--git`, `--diff-file`, `--title`) and SKILL.md step 2. Action:
  keep the shell function, and point at `server.py --help` for flags.
  Confidence: med (this is user-facing README, not agent context).

- **[R/E] `README.md:79-98` Task-loop table, "Trigger" column and the bold
  handler tags.** These restate each command's `argument-hint` and
  `commands/task-config.md:19-35` (the capability matrix), and have drifted:
  - `/sweep-for-complete` "**linear-only (v1)**" (README:91) vs matrix
    `jira: yes` (task-config.md:34).
  - `/promote-tasks [dry-run | apply]` (README:84) vs `argument-hint: "[dry-run]
    [all] [backfill-only] [after=…] (default: apply…)"`.
  - `/co-review-stats` shows 2 of its 7 flags.

  Existing coverage checked: `rg -n 'argument-hint|capability matrix'
  scripts/validate.py` found nothing. Action: E-2. Confidence: high.

- **[R] `README.md:248-249`: the `/task-dashboard` subcommand list (7).**
  `skills/task-dashboard/SKILL.md` lists 18. Action: drop the list and link
  the skill. Confidence: high.

- **[R] `dev_docs/claude-auto-resume.md:1-32` (~1.9 KB, the whole file).**
  Evidence: this restates `scripts/claude-auto-resume.sh:1-40` (purpose, usage
  decision, tmux self-wrap, env vars). Action: delete the file, and point
  `README.md:254` at the script. Confidence: high.

- **[R, stale] `dev_docs/auth_key_access.md:108-127` §Provenance (~1.2 KB).**
  It says "Enforcement lives in the bridging agent… the helper… cannot see
  where they came from" and calls a committed resolver a "loud error". The
  code now does it itself: `_secret_resolve.py:20-27,241-250` reads both
  config rungs and **warns and ignores** a committed resolver. Action: rewrite
  to two lines that match the code and name the asset. Confidence: high.

- **[R] `dev_docs/auth_key_access.md:78-106,366-411` (~3.5 KB): the resolver
  allow-list table, `REF_RE` grammar, 120 s timeout, and failure-category
  table.** Evidence: these restate `_secret_resolve.py:30-54,76-120` (RESOLVERS,
  REF_RE, TIMEOUT, the category literals) and its docstring. Action: keep the
  "Usual fix" column, since it is user help. Either generate the category list
  or test it: `scripts/test_secret_resolve.py` can assert that the doc's
  category set equals the set of `SecretUnavailable(<literal>)` categories in
  the asset. Confidence: med.

- **[R] `dev_docs/gh_issue_task_loop.md:14-19` (~0.6 KB): the label vocabulary
  table.** Evidence: the doc itself says `commands/handlers/assets/labels.yml`
  is "the single source of the vocabulary". Action: pointer. Confidence: high.

- **[R] `dev_docs/research_spike.md:112-176` (~4.9 KB): "The script surface".**
  It is a subcommand table plus a per-verb exit-code walk. Evidence: this
  restates `python3 scripts/research-spike.py --help` and the verb docstrings.
  The doc itself says "each verb's own docstring… is the source of truth".
  Action: keep the one paragraph on _why_ only `validate` may fail. Delete the
  rest (~4.3 KB). Confidence: high.

- **[R] `dev_docs/task-dashboard.md:193-257` (~4.4 KB): "Agent-facing
  commands".** Evidence: this restates the argparse and docstrings of
  `scripts/task-dashboard/agent_query.py`, `brief.py` and `overlay`. The prose
  itself defers to "the module docstring" for the budget. Action: a 7-line list
  (verb, module link). Confidence: med-high.

- **[R] `dev_docs/local-review.md:115-200` (~6 KB): "The agent contract /
  Modes".** Evidence: the mode table restates `scripts/local-review/server.py`
  argparse (`--out`/`--once`). The startup and round protocol restate
  `skills/local-review/SKILL.md` §2-4, the runtime copy. Action: keep the
  rationale, and delete the mode and flag mechanics (~3 KB). Confidence: med.

- **[R] `dev_docs/testing.md:1-95`: hard-coded counts ("744 passed",
  "726 passed, 14 skipped", "33 skip sites", "13 host-fixture blocks") and
  the CI-job table.** Evidence: the counts restate a run's output, and the
  table restates `.github/workflows/ci.yml`. The doc itself says "Sizes change
  with most PRs, so this table gives none", but then gives counts. Action:
  replace the counts with the command that produces them. Confidence: med.

- **[R] `dev_docs/releasing.md:16-21` (~0.5 KB): the bump table.** Evidence:
  this restates the `scripts/bump-version.py:2-15` docstring. Action: pointer.
  Low value, low cost. Confidence: high.

- **[R, stale] `dev_docs/external-agents.md:107-130` (~1.5 KB).**
  - The "Sandbox note" repeats the checklist bullet at `:98-105`.
  - "Where this is already applied" says co-review "does not yet… background
    a long review". `skills/co-review/SKILL.md:185,278` now backgrounds every
    CLI reviewer.
  - It names co-review as "the only in-repo consumer". In fact
    `skills/orchestrate-coders/backends/cli-coders.md` and
    `skills/select-coder/*` also call `codex exec`. So the open question's
    revisit condition (`:131-138`) has fired.

  Action: delete the sandbox note, and replace "already applied" with a list
  of callers. File the `run-codex` wrapper question as an issue. Confidence:
  high.

- **[R] `dev_docs/.handoffs/README.md` (~2.5 KB of 5.6 KB): naming,
  front-matter shape, quote-`#`, and "ends by deleting itself".** Evidence: this
  restates the `agent-guidance:handoff` skill (`skills/handoff/SKILL.md:15-40`).
  That skill writes handoffs to `$HOME/src/worktrees/<repo>/.handoffs/`,
  _outside the checkout_, while this README and AGENTS.md's map ("Pick up work
  a previous session left for you") point at `dev_docs/.handoffs/`. Two homes
  for one fact, and they disagree. Action: decide which location wins (the
  skill is the newer, cross-repo one). Then shrink this README to a pointer, or
  delete it along with `test-handoffs-untracked.sh` if the in-repo directory
  is retired. Confidence: med. The decision is the owner's.

- **[R, stale] `dev_docs/linear-read-fastpaths.md:249-253`: "Wire it into
  `scripts/check.sh` alongside the others".** Evidence: `scripts/check.sh:319-329`
  says `test-*-live.sh` is "never part of the gate", and skips it. Action: fix
  the line to name `scripts/test-shell-live.sh`. Confidence: high.

### Mechanically enforceable (E)

- **[E] `AGENTS.md` ("`dev_docs/tasks/` is ignored except `.task-config.yml`"),
  `dev_docs/README.md:40-42`, `.gitignore:33-46`.** In the tree, 36 `.md`
  files under `dev_docs/tasks/` are tracked.
  - `git log --diff-filter=A`:
    - Two loose cards date from 2026-06-07, before the ignore rule (#139,
      2026-07-09).
    - 34 plan files were force-added 2026-07-11..17 (#179, #192, #194, #185,
      #224, #227), and the commit bodies say "force-added past the
      dev_docs/tasks/* gitignore".
    - That was deliberate then. The 2026-09-19 sweep that migrated them to
      issues declared the folder "being deleted", and it was not.
  - Cost today:
    - 32 of 35 `validate.py` warnings (`uv run scripts/validate.py`), one of
      them an expired `new` card.
    - 14 `status: new` cards no handler reads (`.task-config.yml` says
      `handler: gh-issue`).
    - 174 KB of tracked stale plan.
  - Detection predicate: `git ls-files -- dev_docs/tasks | grep -vxF
    dev_docs/tasks/.task-config.yml` is non-empty.
  - Existing coverage checked: `rg -n 'dev_docs/tasks' scripts/check.sh
    scripts/test-*.sh scripts/dev-docs-layout.sh`. The agent-guidance layout
    checker's `check_tasks()` checks shape only, and walks the filesystem
    rather than asking git (its own comment says why). Nothing checks whether a
    file is tracked.

  Action: E-1, plus `git rm` the 36 files. Confidence: high.

- **[E] `CONTRIBUTING.md:141-145,331-333` "add its row to the matching
  workflow table".** Nothing checks that a skill or command has a README row.
  Holds today: all 20 skills and 26 commands are linked. Existing coverage
  checked: the `rg` on `validate.py`'s README block (counts only). Action: E-5.
  Confidence: high.

- **[E] `CONTRIBUTING.md:143-145` "Add a trigger eval… a prompt that doesn't
  name the skill… skip only for `user-invocable: false`".** Not enforced:
  `rg manifest scripts test` hits only `eval.sh` and its fixture.
  - Today `auto-pilot` (user-invocable) has no manifest row. It has a
    `commands/auto-pilot.md` twin, so the stated rule is imprecise rather than
    violated.
  - `evals/manifest.tsv:3-4` says only analysis-conventions is omitted. Five
    are.
  - No prompt names its skill (checked).

  Action: E-5. Confidence: high.

- **[E] `CONTRIBUTING.md:343-344`: a new handler "needs the same stub
  frontmatter" (`disable-model-invocation: true`, `user-invocable: false`).**
  `validate.py:341-346` skips handlers, and `claude plugin validate --strict`
  does not require these two keys. All 38 handlers comply today. Action: E-5.
  Confidence: med (I did not test whether `--strict` would flag a missing
  `user-invocable`).

- **[E] `CONTRIBUTING.md:210-213`: the test pair `scripts/test_<name>.py` +
  `scripts/test-<name>.sh`.** Not enforced. Today:
  - `_labels`, `_linear_pr` and `linear-relations` have no `test_<name>.py`.
    They may be covered by `test_linear_gql_shape.py` or a live test.
  - `scripts/test_task_dashboard_jira_now.py` has no `test-*.sh` wrapper.
    Check whether another wrapper runs it, or it is dead.

  Detection: for each `commands/handlers/assets/*.py` with no leading `_`,
  require `scripts/test_<snake>.py`. For each `test_*.py`, require that some
  `scripts/test-*.sh` names it. Confidence: med.

- **[E] `CONTRIBUTING.md:223-224`: "document the `$CLAUDE_PLUGIN_ROOT`-unset
  fallback (Glob `**/handlers/assets/<name>.py`)".** Not enforced. Predicate: a
  runtime `.md` that invokes `${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/X`
  also contains `handlers/assets/X` after a `**/`. Confidence: low that it
  holds today. Not verified.

- **[E] `CONTRIBUTING.md:337-341` + `AGENTS.md` "nothing detects its drift":
  the capability matrix.** Partial predicate:
  - a cell other than `no`/`n/a` for verb V on handler H implies a
    `commands/handlers/H-<V>.md` exists (archive, reoptimize, reconcile,
    complete, sweep-complete, garden).
  - a `no` cell implies the file does not exist.

  Also, `commands/task-config.md:254-257` restates the matrix in prose.
  That is a second copy inside the "single source of truth". Confidence: med.
  The verb-to-file map is not uniform (`do` → `-claim`, `list` → base file).

- **[E] `dev_docs/releasing.md:28-30` / AGENTS.md "The PR title is the release
  lever".** No CI check on the PR title. `rg -i 'pr.title|commitlint|amannn'
  .github scripts` found nothing. The last 500 subjects all conform, so there
  is no observed defect. Predicate: the title matches `bump-version.py`'s
  type regex. Confidence: high that it is unenforced, low priority.

- **[E] `dev_docs/nightly-gh-issue-routine.md:280-286`: "moving or renaming
  this file breaks the routine silently".** Prior defect cited in-line:
  dotfiles' `nightly-review.md` "fired weekly against a deleted path for over a
  month". Action: E-3. Confidence: high.

- **[E] `dev_docs/nightly-gh-issue-routine.md:150-192`: Step 0 preflight,
  four assertions each with a fixed failure action.** Prior defect cited
  in-line (`:22-27`): "three consecutive runs of a prose-shaped predecessor
  executed three materially different algorithms". Assertions 1, 2 and 4 (and
  the receipt-file check) are shell. Assertion 3 (`mcp__github__get_me`) must
  stay prose under the MCP constraint. Detection: a
  `scripts/nightly-preflight.sh` printing `PREFLIGHT: ok | STOPPED at
  assertion <n> — <error>`. Low hotness while the routine is blocked
  (`:9-20`). Confidence: med.

- **[E] Misfiled live docs.** `dev_docs/reviewer-quality-score-design.md` has
  `type: design` / `status: draft` / `created:` front matter, and
  `…-review-codex.md` is a review of a dated draft. The layout checker's check
  3 covers only subdirectories, so a top-level undated file is never inspected.
  Predicate for the agent-guidance checker: an undated top-level
  `dev_docs/*.md` whose front matter carries `created:` or `type:` is a record
  and must move. Action: move both files into `designs/` and `research/`.
  Raise the check upstream in agent-guidance, not here. Confidence: high on
  the misfile, med on the check.

- **[E] `README.md:137` "The plugin registers nine hooks."** Holds: 9 distinct
  `command` scripts in `hooks/hooks.json` (12 entries). Predicate: the number
  word equals the count of distinct scripts in `hooks.json`, alongside the
  existing README count check. Low priority. Confidence: high.

### History (H)

Brief: H is acceptable in design docs. I list only what belongs elsewhere.

- **[H] `dev_docs/research_spike.md:340-450` (~6.2 KB): "First adoption —
  `bestdan/aiutopilot`, August 2026".** A dated story in a live engineering
  doc. Action: move it to `research/2026-08-…-research-spike-first-adoption.md`
  and link it. Confidence: med.
- **[H] `dev_docs/auto-pilot-hardening.md:320-338` (~0.9 KB): "Status of the
  work", the task→PR list.** That is state GitHub owns (AGENTS.md "Don't
  commit state another system owns"). Action: delete. Confidence: high.
- **[H] `dev_docs/linear-shared-scan.md:103-109` (~0.4 KB): "Follow-ups noted,
  not done".** Action: file an issue and link it. Confidence: high.
- **[H] `dev_docs/gate-performance.md`: 14 dated measurements in a live
  doc.** `dev_docs/README.md:32-35` says measurements go in a dated research
  record. Action: move the raw tables out. Confidence: low; I did not
  separate rule from measurement line by line.
- **[H] `CONTRIBUTING.md:193-203` (~0.8 KB): the seven-defects story.** It is
  the justification for a blocking check, and it is cited as the prior defect
  by the rubric. **Keep it.**

### Verbose judgment (J-verbose)

- **[J-verbose] `CONTRIBUTING.md:266-327` (~3.1 KB): "Writing Python the
  checker can follow".** Sound guidance. The `TypeGuard` paragraph
  (`:310-317`, ~0.6 KB) is a decision record in disguise. Could be ~50%
  shorter, and the importlib assertion is already forced by the mypy tests
  tier. Confidence: med.
- **[J-verbose] `dev_docs/.handoffs/README.md:100-128` (~1.8 KB): "Why this
  directory is ignored twice" / "Why this one file is tracked".** Dated
  measurements belong in a record. The `git add` exit-1 wrinkle is worth one
  line. Confidence: med.
- **[J-verbose] `dev_docs/linear-read-fastpaths.md:209-260` (~3 KB): the
  "fifth fast-path" checklist.** It shrinks by ~2 KB once E-4 lands, because
  steps 1 and 4's "copy verbatim" instructions are what the extraction
  removes. Confidence: med.

## CONTRIBUTING.md rules: enforced or not

| #  | Rule (line)                                                                   | Enforced by                                                                         |
| -- | ----------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 1  | Gate tools come from `mise.toml` only (9-19)                                  | **No.** Predicate: `dprint --version` etc. equals the `mise.toml` pin in `check.sh` |
| 2  | Bats submodules initialised (21-30)                                           | `scripts/ensure-bats.sh` (`check.sh:235`)                                           |
| 3  | `just check` passes before push (19, 62, 73)                                  | CI `ci.yml` runs `scripts/check.sh`                                                 |
| 4  | `check-fast`/`check-changed` are not the gate (62, 72)                        | Structural: CI never runs them                                                      |
| 5  | Handlers carry stub frontmatter, both keys (92-96, 343)                       | **No.** `validate.py:341` skips handlers (E-5)                                      |
| 6  | Skill frontmatter, name == dir, slug, desc ≤1024, body ≤500 (98-100, 138-140) | `validate.py`                                                                       |
| 7  | plugin/marketplace versions equal, plain X.Y.Z (101)                          | `validate.py`                                                                       |
| 8  | README N/M/K count (102, 141, 332)                                            | `validate.py`                                                                       |
| 9  | No fenced shell logic in runtime `.md` (103-105, 182-189, 238-251)            | `validate.py` `shell_logic_blocks`                                                  |
| 10 | Python file in the right typecheck tier (115-117)                             | `scripts/tier-coverage.py` via `typecheck.sh:197`                                   |
| 11 | ruff default rules clean (124-129)                                            | `scripts/lint-python.sh`                                                            |
| 12 | `validate.py` dependency hash-locked (131-132)                                | `uv run` against `validate.py.lock`                                                 |
| 13 | README workflow-table row per skill/command (141-142, 331-332)                | **No** (E-5). Holds today                                                           |
| 14 | Trigger eval + manifest row unless `user-invocable: false` (143-145)          | **No** (E-5). auto-pilot lacks one (has a command twin)                             |
| 15 | Eval prompt must not name the skill (143-144)                                 | **No** (E-5). Holds today                                                           |
| 16 | Unconditional runtime rules live in SKILL.md, not `references/` (166-174)     | No, and this is judgment                                                            |
| 17 | Helper goes in `commands/handlers/assets/<name>.py` (207-209)                 | Partly: `tier-coverage.py` forces a tier, not a location                            |
| 18 | Test pair `test_<name>.py` + `test-<name>.sh` (210-213)                       | **No** (E-5 or a sibling). 3 assets, 1 orphan `test_*.py`                           |
| 19 | Invoke handler files via `${CLAUDE_PLUGIN_ROOT}`, never bare (224-230)        | `validate.py` `BARE_HANDLER_RE`                                                     |
| 20 | Document the unset-root Glob fallback (223-224)                               | **No**                                                                              |
| 21 | Prose says what the helper prints, and stays in sync (231-234)                | No, and this is judgment                                                            |
| 22 | Allowlist never raised; stale headroom fails (253-257)                        | `validate.py` (headroom check); "never raised" is review-only                       |
| 23 | NamedTuple built with keywords; inline `isinstance` narrowing (273-317)       | Partly: mypy catches the narrowing, not keyword construction                        |
| 24 | importlib spec asserted in tests (319-327)                                    | mypy `tests` tier (Optional loader)                                                 |
| 25 | Capability matrix updated with handler verbs (337-341)                        | **No** (partial predicate under E)                                                  |
| 26 | Conventional-Commit PR title (348-351)                                        | **No**                                                                              |
| 27 | Evals opt-in, never block (355-358)                                           | Structural: `evals.yml` is `workflow_dispatch`                                      |
| 28 | Copilot outputs regenerated, not hand-edited (368-383)                        | `scripts/test-copilot-instructions.sh`                                              |
| 29 | Copilot ≤~1000 lines, no URL in spans (385-389)                               | `build-copilot-instructions.py` MAX_LINES / BARE_URL                                |

Totals: 17 enforced, 3 partly (17, 22, 23), and 9 not enforced (1, 5, 13, 14,
15, 18, 20, 25, 26), of which 5, 13, 14, 15 and 18 are cheap and deterministic.
Rules 16 and 21 are judgment.

## 3. Top 5 check (E) candidates

Ranked by the rubric: prior defect > determinism > call sites > hot path > size.

1. **E-1: `scripts/test-tasks-untracked.sh`, a twin of
   `test-handoffs-untracked.sh`.**
   - Prior defect: the 2026-09-19 sweep declared the plan folder deleted and
     it was not. The stale cards now produce 32 of 35 `validate.py` warnings,
     including an expired `new` card.
   - Deterministic. S size: about 25 lines copied from
     `scripts/test-handoffs-untracked.sh`. Predicate: `git ls-files --
     dev_docs/tasks | grep -vxF dev_docs/tasks/.task-config.yml` is empty.
     `check.sh` discovers it by glob.
   - It must run under `--base` like the handoffs test (`check.sh:334`),
     because it reads real `dev_docs/`.
   - Lets us delete:
     - the 36 tracked files (174 KB);
     - the AGENTS.md bullet, which shrinks to "`test-tasks-untracked.sh`
       enforces it";
     - the `dev_docs/README.md:40-42` exception, which becomes one line.

   Before the `git rm`, fix two citations, both backtick paths, not links:
   `scripts/test-spawn-orchestrator-exit-contract.sh:977` and
   `dev_docs/research/2026-07-13-auto-pilot-problem-statement.md:313`. The
   research records cite task files by SHA-pinned URL and are unaffected.

2. **E-2: README Task-loop table vs the matrix and `argument-hint`.**
   - Prior defect: two live drifts (sweep-for-complete handler tag;
     promote-tasks trigger).
   - Deterministic. 9 rows carry a handler tag, and 26 commands have a
     trigger cell.
   - Implementation, about 40 lines in `validate.py`:
     - For each README row linking `commands/<n>.md`, every `--flag` token in
       the Trigger cell must appear in that command's `argument-hint`.
     - A `**<h>-only**` tag must match the set of matrix cells for that
       command that are neither `no` nor `n/a`.
   - Cheaper alternative: delete the tags and the argument lists from the
     README (pointer to `commands/task-config.md` and to each command's own
     page). That is about 1.5 KB of prose and no check.
   - Lets us delete the hand-maintained handler annotations, and
     `CONTRIBUTING.md`'s "update the matrix… drifts silently" warning shrinks
     to a pointer.

3. **E-3: pin externally-consumed paths.**
   - Prior defect: the dotfiles routine fired against a deleted path for over
     a month.
   - Deterministic. S size: about 10 lines in `validate.py`.
     - `EXTERNAL_CONSUMER_PATHS = {"dev_docs/nightly-gh-issue-routine.md":
       "the claude.ai routine prompt — update it at the routines page"}`.
     - `err(path, "is read by <consumer>; moving it breaks that silently")`
       when the file is missing.
     - Same pattern as FORBIDDEN_WORDING's "a rename must not silently
       retire" guard.
   - Lets us shrink "Changing the schedule" (`nightly-gh-issue-routine.md:280-286`)
     to one line.
   - Follow-on, same file: `scripts/nightly-preflight.sh` for Step 0's three
     shell assertions (in-line prior defect: "three runs, three algorithms").
     That deletes about 1.8 KB of Step 0 prose. It is cold while the routine
     is blocked.

4. **E-4: one Linear GraphQL seam instead of seven copies.**
   - Prior defect: the doc itself warns that `linear-archive.py` carries an
     older, unhardened `gql()`. `rg -c '^def gql|^def get_key'` finds both
     defined in 7 `linear-*.py` assets.
   - Deterministic. 7 call sites. M size.
   - Implementation: extract `commands/handlers/assets/_linear_gql.py`
     (`get_key`, hardened `gql`), mirroring `_secret_resolve.py`, and have the
     7 assets import it.
   - Cheapest interim check: a test in `scripts/test_linear_gql_shape.py`
     asserting `ast.dump` of `gql`/`get_key` is identical across
     `linear-*.py`. It fails today on `linear-archive.py`, if the doc is right.
   - Lets us delete `linear-read-fastpaths.md` step 1's copy-paste
     instructions and step 4's "copy the security note verbatim" (~1.2 KB),
     and fix step 5's stale `check.sh` wiring.
   - This is an extraction more than a lint. It ranks here on defect and call
     count.

5. **E-5: component-registration checks in `validate.py`.**
   - No prior defect, but deterministic, 46 components plus 38 handlers, and
     run on every PR. S size: about 40 lines.
     - (a) Each `skills/<n>/` and `commands/<n>.md` is linked from README.
     - (b) Each skill without `user-invocable: false` and without a
       `commands/<n>.md` twin has an `evals/manifest.tsv` row. Its prompt file
       exists and does not contain the skill name, case-insensitively.
     - (c) Each `commands/handlers/*.md` frontmatter has
       `disable-model-invocation: true` and `user-invocable: false`.
     - (d) Optional: each non-underscore `commands/handlers/assets/*.py` has
       `scripts/test_<snake>.py`.
   - All hold today, except (d), and (b) needs the twin rule stated.
   - Lets us shrink:
     - CONTRIBUTING "Adding a skill" steps 2-3, "Adding a command", and
       "Adding a handler" ¶2 to "`validate.py` checks registration; its error
       says what is missing";
     - the same text in the generated `runtime-prompts.instructions.md`;
     - the stale comment at `evals/manifest.tsv:3-4`.

Honourable mentions:

- The PR-title type lint (unenforced, no defect).
- The hook-count sentence.
- Undated top-level records with front matter, which belongs upstream in the
  agent-guidance layout checker.
- The secret-category test for `auth_key_access.md`.

## 4. Totals for this area

| Bucket                                                       | Bytes      |
| ------------------------------------------------------------ | ---------- |
| R + H prose to delete, CONTRIBUTING.md                       | ~5.1 KB    |
| R + H prose to delete, README.md                             | ~8.5 KB    |
| R + H prose to delete or move, live dev_docs                 | ~29 KB     |
| **R + H prose subtotal**                                     | **~43 KB** |
| J-verbose shrink (CONTRIBUTING Python, .handoffs, fastpaths) | ~5 KB      |
| Tracked `dev_docs/tasks/**` to `git rm` (E-1)                | ~174 KB    |

The ~29 KB of live dev_docs breaks down as:

- `research_spike.md`: 4.3 KB surface + 6.2 KB adoption
- `task-dashboard.md`: 3.5 KB
- `local-review.md`: 3 KB
- `auth_key_access.md`: 2.7 KB
- `.handoffs/README.md`: 2.5 KB
- `claude-auto-resume.md`: 1.6 KB
- `external-agents.md`: 1.5 KB
- `testing.md`: 1.5 KB
- `auto-pilot-hardening.md`: 0.9 KB
- `gh_issue_task_loop.md`: 0.6 KB
- `releasing.md`: 0.5 KB
- `linear-shared-scan.md`: 0.4 KB

Not counted: `gate-performance.md` measurements, and the two misfiled
reviewer-quality docs, which move rather than shrink.
