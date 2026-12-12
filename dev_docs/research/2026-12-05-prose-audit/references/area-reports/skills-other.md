# Prose-to-enforcement audit — skills/ (everything except co-review and auto-pilot)

Scope: 18 skill directories, about 480 KB. I read every `SKILL.md` in full, plus
`task/references/validity.md` and `intent-confirmation.md` (first 50 lines of each),
`deliver-task/references/*` (all three in full), `task-dashboard/references/clean.md`
(full) and `prioritize.md` (first 40 lines), `local-review/references/threads.md`
(lines 1-40 plus its headings), `orchestrate-coders/backends/cli-coders.md` (lines
1-80), `research-spike/references/record-grammar.md` (lines 1-60 and 108-165),
`research-spike/references/adoption.md` (lines 150-290), and
`select-coder/matrix.md` (lines 95-130 plus headings). I saw only the headings of
`task/references/importance.md`, `select-coder/refresh-coder-comparison.md`,
`orchestrate-coders/backends/opus.md` and `research-spike-tutorial/references/{pacing,records}.md`,
so their rows below are rough guesses. `analysis-pipeline/example/*` is code and fixture data, not prose, so I did not classify it.

All percentages are rough estimates by bytes.

## Confirmed defects found during the audit (not hypothetical)

1. **`skills/task/SKILL.md:109` contradicts the capability matrix.** It says "`/sweep-for-complete` remains `linear`-only in v1". The table that `commands/task-config.md:17` calls the "single source of truth" (lines 19-35, row `sweep for complete`) shows `jira = yes` (and `n/a` for repo-pr and gh-issue). The same section also has two smaller drifts. The flag matrix at `task/SKILL.md:128-131` limits `--all`/`-n`/`--remote`/`--local` to "file path and linear", while the matrix shows `gh-issue` batch as `opt`. The per-handler table at `task/SKILL.md:140-145` covers only repo-pr and linear. This is a second copy of a table that has drifted, and it is the strongest R finding in this area.
2. **Latent: the hand-walked handler resolution misses untracked config when run from a linked worktree.** `deliver-task/SKILL.md:110-116` and `break-down-task/SKILL.md:26-32` read `$(git rev-parse --show-toplevel)/dev_docs/tasks/.task-config{,.local}.yml`. For gh-issue, jira and linear that file is untracked and lives only in the **main** checkout. `scripts/preflight.sh:478-482` documents the trap ("a linked worktree checks out tracked files only … The main checkout is where they live") and falls back to the main checkout for exactly this reason. The prose has no such fallback, so a `/deliver-task` run from a worktree resolves `repo-pr` silently. I inferred this from that code; I did not reproduce it.

## 1. Per-file table

| path                                                 | bytes  | %R | %E | %J  | %H | verdict                                                                                                                                       |
| ---------------------------------------------------- | ------ | -- | -- | --- | -- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| skills/task/SKILL.md                                 | 49,781 | 38 | 6  | 51  | 5  | Biggest target. It restates do-tasks, repo-pr-execute, doctor, task-config and task-scan, and one restatement has already drifted (defect 1). |
| skills/task/references/importance.md                 | 10,667 | 0  | 0  | 100 | 0  | Garden-backlog judgment rubric; keep. Headings only seen.                                                                                     |
| skills/task/references/validity.md                   | 8,619  | 5  | 0  | 95  | 0  | Evidence ladder; mostly pointers already. Keep.                                                                                               |
| skills/task/references/intent-confirmation.md        | 6,779  | 10 | 0  | 90  | 0  | Fine; already defers field meanings to tier-forecast.py's docstring.                                                                          |
| skills/deliver-task/SKILL.md                         | 34,564 | 12 | 5  | 70  | 13 | #748/#818 narrative and restated broker/permission detail; hand-walked config overlay; "morning reader" wording.                              |
| skills/deliver-task/references/landing.md            | 5,111  | 10 | 0  | 90  | 0  | Good; already points at land-pr.py's header.                                                                                                  |
| skills/deliver-task/references/task-worktree.md      | 3,387  | 5  | 0  | 95  | 0  | Good.                                                                                                                                         |
| skills/deliver-task/references/decision-brief.md     | 2,020  | 0  | 0  | 100 | 0  | Not read in depth; small.                                                                                                                     |
| skills/research-spike/SKILL.md                       | 25,320 | 20 | 3  | 65  | 12 | Subcommand table, PRE-611 story, task-config and push-plan restatements; the "theatre" list is verbose.                                       |
| skills/research-spike/references/record-grammar.md   | 17,787 | 65 | 5  | 30  | 0  | Says itself (L5-9) that research-spike.py is the source of truth. Shrink to the field tables.                                                 |
| skills/research-spike/references/adoption.md         | 15,351 | 5  | 0  | 70  | 25 | "First adoption went wrong" and "this repo's status" are history.                                                                             |
| skills/research-spike-tutorial/SKILL.md              | 22,326 | 10 | 8  | 78  | 4  | Quoted script output is pedagogical but untested against the real script (see E).                                                             |
| skills/research-spike-tutorial/references/pacing.md  | 5,740  | 0  | 0  | 100 | 0  | Pacing judgment. Headings only seen.                                                                                                          |
| skills/research-spike-tutorial/references/records.md | 4,476  | 0  | 0  | 100 | 0  | Literal fixture records (data). Headings only seen.                                                                                           |
| skills/select-coder/SKILL.md                         | 13,707 | 32 | 5  | 63  | 0  | Gates and operational modifiers duplicate matrix.md. The routing itself is on the do-not-re-propose list.                                     |
| skills/select-coder/matrix.md                        | 24,130 | 0  | 3  | 92  | 5  | Curated data; keep.                                                                                                                           |
| skills/select-coder/refresh-coder-comparison.md      | 10,439 | 0  | 0  | 100 | 0  | Research procedure. Headings only seen.                                                                                                       |
| skills/assess-task/SKILL.md                          | 10,851 | 8  | 5  | 87  | 0  | Label set must match matrix.md rows, and nothing checks that. "Why this order" restates matrix rows.                                          |
| skills/break-down-task/SKILL.md                      | 14,651 | 9  | 10 | 81  | 0  | Hand-walked handler overlay; DAG, slug-uniqueness and blocker-inheritance rules that plan-graph.py could check.                               |
| skills/plan-with-docs/SKILL.md                       | 14,383 | 6  | 12 | 75  | 0  | Naming, numbering, parent and DAG rules are deterministic and could be checked by plan-graph.py. Push-plan behaviour is restated three times. |
| skills/orchestrate-coders/SKILL.md                   | 13,604 | 5  | 10 | 74  | 11 | Containment-recovery git choreography (scriptable); CAO live-verification history plus a line reference into a file outside the repo.         |
| skills/orchestrate-coders/backends/cli-coders.md     | 12,828 | 0  | 25 | 75  | 0  | The harvest/commit/teardown contract is API choreography and could be a script.                                                               |
| skills/orchestrate-coders/backends/opus.md           | 3,275  | 0  | 0  | 100 | 0  | Not read in depth.                                                                                                                            |
| skills/local-review/SKILL.md                         | 18,684 | 7  | 15 | 76  | 2  | Two allowlisted shell blocks (#465). The "agent never resolves" rule could be enforced in server.py. The echo format is deterministic.        |
| skills/local-review/references/threads.md            | 9,770  | 60 | 3  | 25  | 12 | Endpoint table and schemas restate server.py routes, in design-doc voice ("today's", "three new routes").                                     |
| skills/worktree-teardown/SKILL.md                    | 22,890 | 50 | 0  | 35  | 15 | Exit table and gate logic restate the script headers; dated "Verified"/version notes.                                                         |
| skills/worktree-entry/SKILL.md                       | 8,703  | 18 | 0  | 79  | 3  | Mostly lean. The hook table and name-for exit codes restate scripts.                                                                          |
| skills/pinned-checkout/SKILL.md                      | 8,203  | 13 | 0  | 71  | 16 | Exit table restates pin-checkout.sh; the reference-transaction story belongs in the design doc it already links.                              |
| skills/task-dashboard/SKILL.md                       | 25,399 | 42 | 4  | 54  | 0  | The view/items/item/brief/plan/refresh sections largely restate dashboard.py's argparse and output fields.                                    |
| skills/task-dashboard/references/clean.md            | 3,495  | 0  | 40 | 60  | 0  | The five live checks before an unattended removal are deterministic and could be a subcommand.                                                |
| skills/task-dashboard/references/prioritize.md       | 5,013  | 0  | 0  | 100 | 0  | Judgment; keep.                                                                                                                               |
| skills/analysis-pipeline/SKILL.md                    | 10,765 | 0  | 5  | 85  | 0  | About 10% J-verbose (later sections repeat earlier ones). One small E (unfilled placeholders).                                                |
| skills/analysis-conventions/SKILL.md                 | 2,800  | 0  | 0  | 100 | 0  | Keep.                                                                                                                                         |
| skills/review-facts/SKILL.md                         | 3,224  | 0  | 0  | 100 | 0  | Keep; already points at agents/fact-reviewer.md.                                                                                              |
| skills/tutor/SKILL.md                                | 10,747 | 0  | 0  | 100 | 0  | All J. The anti-patterns section repeats the loop (about 1 KB of J-verbose).                                                                  |

## 2. Findings

### skills/task/SKILL.md

- `[R] skills/task/SKILL.md:42-53 (~1,400 B)` — Claim primitive per handler (create-ref 422, comment-token election, jira assignee). Evidence: restates `commands/handlers/claim-lock.md` and `jira-claim.md` → "Claim the issue", which L37-38 already link. Existing coverage checked: `rg "422" commands/handlers/claim-lock.md`. Action: delete; the L37-38 pointer stays. Confidence: high.
- `[R] skills/task/SKILL.md:55-62 (~700 B)` — Merged-view handler resolution. Evidence: restates `commands/task-config.md` → "Resolving the handler". Action: pointer (or a call to the helper in E-1). Confidence: high.
- `[R] skills/task/SKILL.md:88-96 (~3,600 B)` — wip_limit semantics, the attended override, the per-account count, auto_execute_max_size. Evidence: L90 names its own sources (`repo-pr-execute.md`, `gh-issue-claim.md`, `jira-claim.md`, `do-tasks.md` §4 step 5), and L92 says `attendedness.md` "owns the rule and the reasoning". Action: keep the YAML example and one line per key with a pointer; delete the prose. Confidence: high.
- `[R + defect] skills/task/SKILL.md:109 (~900 B)` — Which handler supports which verb. Evidence: duplicates `commands/task-config.md:19-35`, and is already wrong for `/sweep-for-complete` on jira (see the defects section). Existing coverage checked: AGENTS.md says "nothing detects its drift"; `rg "sweep-for-complete" scripts/validate.py` finds nothing. Action: replace with "see the capability matrix in `commands/task-config.md`". Confidence: high.
- `[R] skills/task/SKILL.md:118-161 (~5,200 B)` — Execute: flag matrix, claim/execute split, per-handler table, file-path and tracker-path walks. Evidence: L120 and L136 defer to `commands/do-tasks.md`, `repo-pr-execute.md` and `linear-claim.md`; the per-handler table covers only repo-pr and linear, which is stale. Action: keep one paragraph and a pointer to `commands/do-tasks.md`. Confidence: high.
- `[R] skills/task/SKILL.md:167-173 (~1,300 B)` — /doctor description. Evidence: restates `commands/doctor.md` (Check 3 "Legacy dirs" at :233, Check 7). Action: one line. Confidence: high.
- `[R] skills/task/SKILL.md:296-307 (~1,600 B)` — Epic slug, membership and rollup. Evidence: computed by `scripts/task-scan.py:286-300` (`epic_slug`, `is_epic_member`) and described in its docstring at :23-24 and :63-66. Action: keep the epic frontmatter example and a pointer to task-scan.py. Confidence: med (the PR-branch half of the rollup may live in `commands/list-tasks.md`; I did not open it).
- `[H] skills/task/SKILL.md:329-341 (~1,300 B)` — "Decision: urgent is auto-promotable", with a rejected alternative. Evidence: a decision record inside runtime text. Action: move to `dev_docs/decisions/<date>-urgent-auto-promotable.md`; keep the single rule "urgent is scored like any other priority". Confidence: high.
- `[R] skills/task/SKILL.md:364 (~500 B)` — promote_gate is computed before backfill. Evidence: the line itself says it restates `commands/promote-tasks.md` step 2. Action: delete. Confidence: high.
- `[E] skills/task/SKILL.md:358 (~250 B)` — "The first six are `scripts/task-scan.py`'s `promote_gate` checks, by name." Detection predicate: the set of `checks["…"]` keys in `task-scan.py` (:196-213) equals the first six backticked names in the Confidence-check table. Existing coverage checked: `rg required_fields_present scripts/` finds only task-scan.py and a string in test_promote_reason.py, so nothing ties the two together. Action: add an assertion to `scripts/test_promote_reason.py`, which already parses this table, then shrink the sentence to name the test. Confidence: high.
- `[E] skills/task/SKILL.md:389-398 (~1,700 B)` — Legacy migration procedure (git mv each child, keep both on collision, rename the config). Prior defect: the prose warns about itself ("do **not** `git mv` the legacy directory onto it — that nests the source inside the target"). Four call sites: here, `commands/doctor.md` Check 3, `break-down-task/SKILL.md:116-118`, `plan-with-docs/SKILL.md:16`. Existing coverage checked: `rg -l "dev_docs/todos" scripts commands/handlers/assets` finds only validate.py, which does no migration. Action: see Top-5 #2. Confidence: high.
- `[R] skills/task/SKILL.md:400-411 (~2,100 B)` — Race conditions and the four claim steps. Evidence: restates `commands/handlers/repo-pr-execute.md:36` "Claim protocol", which L402 already links. Action: keep L402's pointer and delete the steps. Confidence: high.
- `[R-low] skills/task/SKILL.md:241-262` — Field reference. Evidence: overlaps the `validate.py` enums (`TASK_STATUSES`, `FIBONACCI`, `TASK_PRIORITIES`, around :180) and task-card checks. It is the author-facing schema and promote-reason depends on the shape of this file, so **keep it**; note only that the enums have two homes. Confidence: med.

### skills/deliver-task/SKILL.md

- `[R] :78-87 (~700 B)` — Explains what reserve-gate owns. Evidence: L80-82 already defer to the header of `scripts/spawn-orchestrator.sh` (:109-130, :5121-5135). Keep the exit table (L90-95): CONTRIBUTING requires the prose to state what the helper prints and what its exit codes mean. Action: delete L78-87 apart from one sentence. Confidence: high.
- `[E/R] :105-125 (~1,000 B)` — Hand-walked overlay of `.task-config.yml` and `.task-config.local.yml` ("mappings merge recursively, local leaf values win"). This is defect 2 (no main-checkout fallback). Action: Top-5 #1. Confidence: high.
- `[H] :155-224 (~4,300 B; ~3,000 deletable)` — Why the config is re-read after the fetch: the #748 race story, "This is a script rather than three lines of shell because…", the known gap #818. Evidence: `commands/handlers/assets/task-config-resolve.py:1-47` already carries the same three-case reasoning and #748 almost word for word. Action: keep the helper call, "exit 4 means stop", and "the handler is not re-resolved, only its keys". Delete the rest; the docstring holds it. Confidence: high.
- `[R] :313-327 (~1,300 B)` — Jailed verify broker mechanics. Evidence: restates `skills/auto-pilot/references/launch-runtime.md` §5 (linked at L318) and the `spawn-orchestrator.sh write-verify-broker` subcommands. Action: two lines and a pointer. Confidence: med.
- `[H/R] :396-399 (~500 B)` — Plugin-script permission behaviour "(measured)". Evidence: restates `skills/co-review/references/permissions.md#plugin-scripts`, already linked. Action: pointer only. Confidence: high.
- `[E] :377, :423, :476-477` — "morning reader" (twice) and "`/auto-pilot` morning report" (the last split across a line break). Evidence: `scripts/validate.py:97-115` bans exactly this framing for auto-pilot paths, and its comment records that "time-of-day framing produced real design errors". deliver-task is the per-task unit auto-pilot calls but is not on that list. Existing coverage checked: `rg -i "morning (report|reader)" skills --glob '!skills/auto-pilot/**'` returns these lines. Action: Top-5 #3. Confidence: high.
- `[J-verbose] :290-304, :416-450 (~3,700 B → ~1,800 B)` — The diff-judgment paragraph packs the sonnet hook, the check detection and evidence capture into one block. Step 6's "Next round" and "cross-cutting deferral" paragraphs repeat the --questions branching three times. Confidence: med.

### skills/research-spike/SKILL.md and its references

- `[R] SKILL.md:62-71 (~1,800 B)` — Six-subcommand table. Evidence: `scripts/research-spike.py:3972-4070` (`add_parser` for init, validate, ledger, write-ledger, status, suggest, each with help). The "boundary first" framing (L17-33) is the J worth keeping. Action: replace the table with `research-spike.py --help` plus the one-line boundary rule. Confidence: med (the table also teaches; the brief's rubric says delete).
- `[H] SKILL.md:86-98 (~900 B)` — The PRE-611 `__file__`-default story. Evidence: lives in the script's docstring and `finding-prose-that-should-be-code.md` gotcha 1. Action: keep "always pass `--root` before the subcommand"; see E below. Confidence: high.
- `[E] SKILL.md:107-112, :155-163, research-spike-tutorial/SKILL.md:35-42` — `--root` must come before the subcommand, and every invocation carries it. Detection predicate: in runtime markdown, every line holding `research-spike.py` that also names a subcommand (`init|validate|ledger|write-ledger|status|suggest`) must contain `--root` before that subcommand token. The abbreviated `--root "$(git …)" write-ledger` lines (no script name) are matched too. Existing coverage checked: `rg -n -- "--root" scripts/validate.py scripts/test-research-spike.sh` finds the tests exercising the flag but no prose lint. 33 invocations across 4 files. Action: a validate.py rule; the three explanatory paragraphs shrink to a one-line pointer to that rule. Confidence: high (deterministic; prior defect PRE-611).
- `[H] SKILL.md:19-22, :256-266 (~850 B)` — "was reviewed as the most likely way…", "both had their first drafts rejected in review". Action: delete the history and keep the rules. Confidence: high.
- `[R] SKILL.md:268-280 (~1,100 B)` — Merged-config resolution rule for the defer bridge. Evidence: restates `commands/task-config.md` "Resolving the handler" and `task/SKILL.md` "Handlers and config". Action: one line ("when the resolved handler is gh-issue, jira or linear") plus the helper from Top-5 #1. Confidence: high.
- `[R] SKILL.md:314-337 (~1,800 B)` — When /push-plan deletes a plan directory and what it does with receipts. Evidence: restates `commands/push-plan.md` §6 and §4.5/§5b.6 (cited inline); the validator rule is `check_decided_in`. Action: keep "decided_in may not point into a `_plan/` dir (error) — use a receipt card" and delete the rest. Confidence: med.
- `[J-verbose] SKILL.md:388-436 (~4,300 B → ~2,000 B)` — Five "or this becomes theatre" bullets plus "Known limits". Same point, repeated. Confidence: med.
- `[R] references/record-grammar.md:11-107 (~6,000 B)` — Parser rules (fence matching, colon split, duplicate keys, HTML-comment inertness). Evidence: L5-9 of the file says research-spike.py's `KNOWN_FIELDS`, enum constants and `validate_*` functions are the source of truth. Each rule surfaces as a validator message, e.g. `research-spike.py:605` "is not a 'key: value' line". Action: keep the field tables (L108-216) and one worked example; delete the parser prose. Confidence: med.
- `[E] references/record-grammar.md:108-216` — Field tables per kind. Detection predicate: for each kind, the set of first-column backticked field names equals `KNOWN_FIELDS[kind]` in research-spike.py. Existing coverage checked: `rg "record-grammar" scripts/` finds nothing. Action: a test in `scripts/test-research-spike.sh`. Confidence: high.
- `[H] references/adoption.md:224-256, :276-290 (~3,500 B)` — "this is where the first adoption went wrong", two consults, "`bestdan/aiutopilot` adopted it in August 2026". Evidence: L288-290 already points to `dev_docs/research_spike.md` "First adoption". Action: keep the rule (`validate --strict` blocks, `suggest` reports, `continue-on-error` on the step) and delete the story. Confidence: high.

### skills/research-spike-tutorial/SKILL.md

- `[E] :176-182, :257-260, :297-300, :312, :367-374` — Literal expected output of `validate` and `status`. Prior defect signal: L39-42 warns about itself ("If a command in this file ever produces something other than what its section says…trust the terminal"). Existing coverage checked: fixture (aa) at `scripts/test-research-spike.sh:4130-4215` re-runs the walk, but with its **own copies** of the records and `assert_contains` substrings. `rg "records.md|research-spike-tutorial/SKILL" scripts/test-research-spike.sh` finds only a comment, so neither the SKILL's quoted output nor `references/records.md` is read. The comment's claim that "a paraphrase creeping into the skill file would be caught" is therefore not true. Action: Top-5 #5. Confidence: high.
- `[H] :49-55 (~500 B)` — "It has already happened once, during this skill's own development." Action: delete; `tutorial-root-guard.sh` enforces the rule. Confidence: high.
- `[R] :35-37 (~300 B)` — Restates `dev_docs/research_spike.md` gotcha 6. Action: covered by the `--root` lint above. Confidence: high.
- `[J-verbose] :117-141 (~1,500 B → ~500 B)` — Editor-window offer. Confidence: med.

### skills/select-coder, skills/assess-task (routing is on the do-not-re-propose list; findings are R or sync only)

- `[R] select-coder/SKILL.md:156-202 (~3,500 B)` — Gate 1 and Gate 2 details, the Sol carve-out with METR numbers, the operational modifiers. Evidence: duplicates `select-coder/matrix.md:27-94` ("Gates — run before ranking", "Carve-out — codex:gpt-5.6-sol") and `:276-290` ("Operational modifiers"). L182 even says "(also in `matrix.md`)". Two copies of benchmark numbers drift by construction. Action: keep step names and "run the gates in matrix.md first; name the gate that removed each backend" and delete the copies. Confidence: high.
- `[R] select-coder/SKILL.md:87-98 (~900 B)` — What probe-coders.sh probes. Evidence: `scripts/probe-coders.sh` header and output. Action: keep the `opus.models` fill-in instruction and delete the rest. Confidence: med.
- `[E-low] select-coder/SKILL.md:75-77, :233-238` — Staleness thresholds (`probed_at` older than 30 days; matrix older than about 2 months). Detection predicate: compare dates to today. Existing coverage checked: `rg "probed_at|days" scripts/probe-coders.sh` shows it only writes the date. Action: a `probe-coders.sh --cache-age <file>` mode that prints `fresh|stale`. Low priority: no prior defect. Confidence: med.
- `[E] select-coder/SKILL.md:93` — "it's the same probe co-review's pre-flight uses — keep the two in sync". The probes are two copies: `scripts/probe-coders.sh` and `skills/co-review/reviewers/agy.md`. Action: have co-review call probe-coders.sh (co-review's audit owns that half). Confidence: med.
- `[E] assess-task/SKILL.md:66-75 vs select-coder/matrix.md:101-110` — The label set must be equal: assess-task's 8 labels against matrix rows minus `cross-vendor`. `select-coder/SKILL.md:146-150` states this. Detection predicate: the set of backticked labels in the "Deriving `label`" table equals the set of first-column labels in matrix.md's routing table minus `cross-vendor`. Existing coverage checked: `rg -l "verification-sensitive|mechanical-bulk" scripts test commands/handlers/assets` finds nothing. Action: a validate.py cross-file rule (~20 lines). This is a sync check, not a routing extraction, so the do-not-re-propose list does not cover it. Confidence: high.
- `[R/H] assess-task/SKILL.md:77-88 (~900 B)` — "Why this order" names specific matrix cells (`gpt-5.6-sol`, `swe-1.6-fast`, 200K windows) and goes stale whenever the matrix is refreshed. Action: move to matrix.md beside the table, or delete. Confidence: med.

### skills/break-down-task, skills/plan-with-docs

- `[E/R] break-down-task/SKILL.md:24-32 (~1,300 B)` — Same hand-walked overlay as deliver-task, with the same worktree defect. Action: Top-5 #1. Confidence: high.
- `[E] break-down-task/SKILL.md:66-68, :78, :90, :94` — No cycle, globally unique slugs, every DAG root inherits the original's `is_blocked_by`. Detection predicate: `scripts/plan-graph.py <dir>` exits non-zero on a cycle or a duplicate slug (`plan-graph.py:179` "duplicate task slug(s)"). Root inheritance: for the original's blocker set U, every component whose in-split blockers are empty has U ⊆ its `is_blocked_by`. Existing coverage checked: `rg "plan-graph" skills/` finds no skill caller (only push-plan). Action: Top-5 #4. Confidence: high.
- `[E] plan-with-docs/SKILL.md:14, :32, :56, :78, :87` — Files named `<name>_task_N` with N unique across phases, `parent: <name>`, ordering in `is_blocked_by`. Detection predicate: every non-epic `*.md` under `<name>_plan/` has stem `^<name>_task_\d+$`, the integers are unique, `parent == <name>`, the epic file has `type: epic`, and plan-graph.py reports no cycle and no `unknown-slug`. Existing coverage checked: `rg "_task_|_plan" scripts/validate.py` finds nothing for plans; validate.py checks consumer cards only when given an explicit argument. Action: Top-5 #4. Confidence: high.
- `[R] plan-with-docs/SKILL.md:12, :89, :98 (~900 B deletable)` — /push-plan migrates and deletes, stated three times in one file. Evidence: `commands/push-plan.md` §6. Action: say it once. Confidence: high.

### skills/orchestrate-coders

- `[E] SKILL.md:191-204 (~1,300 B)` — Containment check and packet-scoped recovery (`git status --porcelain` → `git diff HEAD -- <files>` → `git apply --3way` → move untracked → `git restore --staged --worktree --source=HEAD`). Deterministic choreography with a destructive step, and the prose warns about itself ("Never diff or restore paths outside the packet's scope"). cli-coders.md:41-44 sends readers here too. Existing coverage checked: `rg -l "apply --3way|restore --staged" scripts` finds nothing. Action: `scripts/coder-containment.sh <main> <worktree> <file…>`, which exits 0 clean, 1 recovered, 2 refused; delete the walk. Confidence: high.
- `[E] backends/cli-coders.md:37-71 (~3,000 B)` — Harvest: `git diff` plus untracked files excluding `.packet-spec.md`, the `PACKET_COMPLETE: DONE|PARTIAL|missing` verdict, `add -A -- ':!.packet-spec.md'`, then `worktree remove --force`. Deterministic. Action: `scripts/coder-harvest.sh <dir>` printing `HARVEST: files=… untracked=… complete=done|partial|missing`. Confidence: med.
- `[H] SKILL.md:107-124 (~1,500 B)` — CAO prerequisites "(confirmed live)", plus `~/.local/bin/cao-run:46-50` — a line reference into a file outside the repo that will rot. Action: move into the header of `scripts/cao-coder.sh` and keep one prerequisite line. Confidence: high.
- `[J-verbose] SKILL.md:126-146 (~1,500 B → ~800 B)` — Coder resolution flow. Confidence: med.

### skills/local-review

- `[E] SKILL.md:79-95, :217-237` — The two blocks allowlisted in `SHELL_LOGIC_ALLOWLIST` (`scripts/validate.py:180`, #465). Prior defect signal: L76-77 "An immediate one-shot grep can race startup". Action: `server.py` subcommands `wait-ready --log <f>` (prints `REVIEW_URL=` / `BASE=` or the error) and `next-round --out <f> --timeout 7200` (prints the payload; exit 0 round, 3 finished, 4 idle). Then drop the allowlist entry. Tracked by #465, so this is a reminder, not new. Confidence: high.
- `[E] SKILL.md:266-268 + references/threads.md:29-32` — "The agent never resolves a thread"; the threads doc admits the agent "technically could reach it". Detection predicate: in `server.py`'s POST handler (:2797), accept `/resolve` only with the session cookie, not on the bare token path the agent uses. Existing coverage checked: `rg '"/resolve"' scripts/local-review/server.py` shows `/reply` and `/resolve` sharing one gate at :2797. Action: a server change plus a test in `test-local-review.sh`; the prose shrinks to "resolve is the user's". Confidence: med (the browser may also use the token path on first load; check).
- `[E-low] SKILL.md:348-364 (~900 B)` — The echo format is a pure function of the round JSON. Action: `server.py format-round`. Confidence: med.
- `[R] SKILL.md:58-62, :74-76, :162-170 (~1,200 B)` — `--once` semantics, port 8765, `_origin_ok()` behaviour. Evidence: `server.py:3287-3296` argparse help and `_origin_ok`. Action: trim to the operational rule (same local port when tunnelling). Confidence: med.
- `[H] SKILL.md:337-339 (~300 B)` — "The server used to post these itself". Action: delete. Confidence: high.
- `[R/H] references/threads.md:10-215 (~6,000 B)` — Route table, payload schemas, `threads_rev` polling, written as a design doc ("exactly as `/submit` does today", "The three new routes"). Evidence: routes at `server.py:2725-2821`. The agent needs only `POST /reply` and the thread schema. Action: cut to the reply contract and the schema of `threads[]`. Confidence: med.

### skills/worktree-teardown, worktree-entry, pinned-checkout

- `[R] worktree-teardown/SKILL.md:17-20 (~900 B)` — Exit-code table. Evidence: `scripts/worktree-remove.sh:8-12` and `scripts/branch-remove.sh:7-9`. Action: delete; point at the headers. Confidence: high.
- `[R] worktree-teardown/SKILL.md:51-86 (~6,500 B)` — Submodule force gates, the PR-evidence delete, the `-d` critique, the default-branch gate, exit-0 from teardown, ref-gone judgement. Evidence: the `branch-remove.sh` header (:11-30+, "unmerged, since the squash builds a new commit…") and the `worktree-remove.sh` header (:21-24). Action: reduce to a symptom → action index (the error string → what to type) plus pointers to the script headers. Confidence: med.
- `[H] worktree-teardown/SKILL.md:94, :98, :100, :117, :125-127 (~2,500 B)` — "Claude Code 2.1.260/2.1.299/2.1.300", "Verified 2026-10-14", "Verified 2026-09-04", dotfiles#666/#677/#679, #980. Action: move to a dated dev_docs record and keep the rules. Confidence: high.
- `[R] worktree-entry/SKILL.md:26-31, :36-43 (~1,500 B)` — The hook's four outcomes and worktree-name-for.sh's exit codes. Evidence: `scripts/worktree-create-hook.sh` and `scripts/worktree-name-for.sh` headers. Keep 36-43, since CONTRIBUTING wants exit codes stated. Delete the table. Confidence: med.
- `[already E] worktree-entry/SKILL.md:104-119` — The path-vs-name rule is enforced by `scripts/guard-enter-by-path.py`, so the prose could shrink to a pointer plus "the deny names the route". Confidence: med.
- `[R] pinned-checkout/SKILL.md:31-42 (~1,000 B)` — Exit table and sandbox note. Evidence: `scripts/pin-checkout.sh:7-19`, nearly word for word. Action: pointer. Confidence: high.
- `[H] pinned-checkout/SKILL.md:64-79 (~1,300 B)` — The reference-transaction veto was built and reverted, and survived its test suite. Evidence: `dev_docs/designs/2026-10-04-pinned-checkout-guard-v2.md`, linked at :107. Action: keep "don't use reference-transaction; pin-layer tests need branches whose contents differ" and move the story. Confidence: med (this skill is maintainer-facing, so some history earns its place).

### skills/task-dashboard

- `[R] SKILL.md:229-360 (~10,000 B)` — `view`/`scopes`/`items`/`item`/`brief`/`refresh`/`overlay`/`plan`: flags, output field lists, exit codes, mode names. Evidence: `scripts/task-dashboard/dashboard.py:183-392` (add_parser for view, scopes, items, item, brief, plan set/show/clear/outcomes, refresh, overlay), plus `agent_query.py` and `agent_view.py` output. Action: keep the judgment rules — the link rule (:30-37), "never treat an unsized item as small", "show `related`, never add it yourself", "`mine:false` → say so", "`gone` is not done", refresh-not-sync-now. Replace the field and flag catalogue with "`DASH <cmd> --help`; output keys are documented in agent_query.py". Confidence: med (some field semantics, like `gone` versus `done`, are judgment-critical).
- `[E] SKILL.md:4 (argument-hint) and :3 (description)` — The subcommand list must match dashboard.py. Detection predicate: set(argument-hint verbs) − {clean, prioritize} − {open} ⊆ set(`sub.add_parser` names in dashboard.py), and set(add_parser names) − {init-db, serve, ingest-token, agent-token, collect, now, sync} ⊆ hint. `health` is documented in prose (:54) but missing from the hint, so the check would flag it today. Existing coverage checked: `rg "argument-hint" scripts/validate.py` finds nothing. Action: a validate.py rule scoped to this skill. Confidence: med.
- `[E] references/clean.md:24-41 (~1,500 B)` — Five ordered live checks before an agent removes a worktree on its own (path exists, `branch-remove.sh --check`, clean tree, nothing unpushed, `lsof +D` empty). Deterministic, and the safety gate for a destructive unattended action. `snapshot.py:246-256` already computes `dirty` and `unpushed`. Existing coverage checked: `rg -l "lsof" scripts` finds no such gate. Action: `DASH clean-check <path> <branch>` printing `CLEAN_CHECK: ok|stop reason=<n:why>`; clean.md §2 becomes one call. Confidence: high.

### skills/analysis-pipeline, analysis-conventions, review-facts, tutor

- `[E-low] analysis-pipeline/SKILL.md:83, :91-96, :158-162` — No `{{key}}` left in `memo.filled.md`; every `inputs.<section>` has a `source`. Detection predicate: regex `\{\{(?!narrative:)[^}]+\}\}` in `*.filled.md`, and JSON walk of `inputs.*` for a `source` key. Existing coverage checked: `scripts/analysis-pipeline/check-reproducibility.sh` only diffs regeneration. Action: add to that script (or a sibling) and call it from `agents/fact-reviewer.md`. Confidence: med.
- `[J-verbose] analysis-pipeline/SKILL.md:154-182 (~1,500 B)` — "Template-Driven Reports" and "Structured Data Lives in Code" repeat Pipeline Stages and Input Provenance. Confidence: med.
- `[J-verbose] tutor/SKILL.md:181-195 (~1,000 B)` — Anti-patterns restate the loop. Confidence: low (style).

## 3. Top 5 conversion candidates (ranked: prior defect > determinism > call sites > hot path > size)

1. **`task-config-resolve.py handler` — one resolver for the merged handler view.**
   - Prior defect: `scripts/preflight.sh:472-476` records that a `$ROOT` lookup reported the plugin's own handler to every user, and :478-482 records the linked-worktree trap that the prose hand-walks still fall into (defect 2).
   - Determinism: total.
   - Call sites: deliver-task §0 and §1, break-down-task, research-spike bridges, task SKILL, plus about 16 `commands/*.md` (`rg -c "merged view|Resolving the handler"`).
   - Hot path: every task command.
   - Sketch: add a `handler` subcommand to `commands/handlers/assets/task-config-resolve.py` (~50 lines). Look up each file in the run root and then the main checkout (`git rev-parse --git-common-dir`). Read the top-level `handler:` with the same line regex `preflight.sh:508` uses, so it stays stdlib-only. Print `HANDLER: <h>` and `SOURCE: <path|default>`; exit 2 on an unknown value. Then have preflight.sh call it, so there is one implementation. Add the test pair.
   - Deletes: deliver-task :105-125, break-down-task :24-32, research-spike :268-280, task :55-62, and the overlay paragraph in each command (about 4 KB in skills, more in commands).
2. **`scripts/legacy-migrate.sh` — the `dev_docs/todos|todo → dev_docs/tasks` move.**
   - Prior defect: the prose warns about itself (`task/SKILL.md:397`, nesting the source inside the target).
   - Determinism: total.
   - Call sites: 4 (task, doctor Check 3, break-down-task, plan-with-docs).
   - Size: S, about 40 lines.
   - Sketch: `--dry-run` lists the moves. Otherwise `git mv` each child into `dev_docs/tasks/`, suffix a name on collision, rename `.todo-config.yml`, rmdir the source. Print `MIGRATED: <src> -> <dst>` per entry; exit 0, 1 on a git failure, 3 when there is nothing to migrate. `/doctor --fix` calls it.
   - Test: a fixture with a pre-existing `dev_docs/tasks/` holding plan output, asserting no `dev_docs/tasks/todos/` and both colliding files kept.
   - Deletes: task :389-398 (~1.7 KB), leaving one prompt line; the three pointers keep working.
3. **Extend the auto-pilot time-of-day pin to `skills/deliver-task`.**
   - Prior defect: `validate.py:102-104`, "Time-of-day framing produced real design errors". deliver-task is auto-pilot's per-task unit, and it carries the framing three times (:377, :423, :476-477).
   - Sketch: add `"skills/deliver-task"` to the path tuple at `validate.py:107-111`, and add `morning reader` to `_TIME_OF_DAY` (:97-100). Because the regex is line-based, "morning\nreport" also needs rewording so the line break does not hide it. About 2 changed lines, plus a `test-validate.sh` case.
   - Deletes no bytes; it stops the framing from regrowing, and the three phrases get rewritten ("the reader of the hand-off/REPORT.md").
4. **Run `scripts/plan-graph.py` after plan-with-docs and break-down-task write files, with a `--check-plan <name>` mode.**
   - Prior defect: the prose warns twice about global slug collisions (plan-with-docs :14, break-down-task :90).
   - Determinism: total.
   - Call sites: 2 skills, plus orchestrate-coders `--plan` and select-coder/assess-task `--plan`, which consume the same directory.
   - Sketch: plan-graph.py already fails on cycles and duplicate slugs (:179) and warns on `unknown-slug`. Add about 30 lines for `--check-plan <name>`: stems match `^<name>_task_\d+$`, the integers are unique across phases, `parent == <name>`, the overview has `type: epic`. Add `--split-of <slug> --upstream a,b` for break-down-task's root-inheritance predicate. Extend `test-plan-graph.sh`.
   - Deletes: plan-with-docs :14 and :56's numbering prose, break-down-task :66-68 and :94's mechanics (about 2 KB). The confidence gate's "acyclic DAG" bullet becomes "plan-graph exits 0".
5. **Make the research-spike-tutorial transcript test read the real files.**
   - Prior defect: the self-warning at tutorial :39-42. Fixture (aa)'s comment claims drift would be caught, but nothing reads the SKILL.
   - Determinism: total (the script output is fixed apart from line numbers).
   - Sketch, in `scripts/test-research-spike.sh` fixture (aa), about 60 lines: parse R1-R5 out of `skills/research-spike-tutorial/references/records.md` (fenced blocks under `## R<n>`) instead of inline copies; replay steps 2-7. For each fenced output block in `SKILL.md` that follows a "prints:" line, normalise `:\d+:` line numbers and assert the real output contains each line.
   - Deletes: nothing directly; it turns ~2 KB of quoted output into tested contract and lets the "trust the terminal" hedge go.

Honourable mentions, roughly in order:

- assess-task ↔ matrix.md label-set sync rule.
- The research-spike `--root` placement lint (33 call sites, PRE-611).
- `DASH clean-check`.
- The orchestrate-coders containment-recovery script.
- Asserting task-scan promote_gate names against the task table.
- local-review `wait-ready`/`next-round` (#465).
- The server-side `/resolve` restriction.
- The task-dashboard argument-hint sync.
- The record-grammar field-table sync.

## 4. Totals for this area (estimates)

- **R + H deletable: about 82 KB.**
  - task 18.1, deliver-task 6.5, research-spike 7.0, record-grammar 6.0, adoption 3.5, tutorial 0.8
  - select-coder 4.4, assess-task 0.9, break-down-task 1.3, plan-with-docs 0.9
  - orchestrate-coders 1.5, local-review 1.5, threads.md 6.0
  - worktree-teardown 9.9, worktree-entry 1.5, pinned-checkout 2.3, task-dashboard 10.0, landing.md 0.5
- **Deletable once an E check or script lands: about 9 KB more.**
  - legacy migration 1.7, handler-resolution prose ~2, plan/split mechanics ~2, containment 1.3, cli-coder harvest ~3 (partly), clean.md checks 1.5
- **J-verbose: about 15 KB that could shrink by about 8 KB.**
  - deliver-task 3.7→1.8, research-spike 4.3→2.0, tutorial 1.5→0.5, orchestrate-coders 1.5→0.8, analysis-pipeline 1.5→0.5, tutor 1.0→0.5, plan-with-docs :12 1.0→0.4
- Net: about 99 KB of about 480 KB, roughly 20% of the area. task/SKILL.md alone is about 20 KB of that, and it also carries the one confirmed drift.
