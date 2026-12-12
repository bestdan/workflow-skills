# Prose-to-enforcement audit: `commands/handlers/linear*.md`, `commands/handlers/jira*.md`

Scope: 21 handler files, 429,080 bytes. All were read in full, along with the
header docstrings of every asset in `commands/handlers/assets/`. Line numbers
are from the worktree at `6ea81559`. Byte counts for each finding were measured
with a script over the line range given. The per-file percentages are estimates.

## 1. Per-file table

| path                       | bytes  | %R | %E | %J | %H | verdict                                                                                                                                                                                 |
| -------------------------- | ------ | -- | -- | -- | -- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `linear-common.md`         | 52,885 | 35 | 5  | 55 | 5  | Largest file. It documents the config keys twice (YAML comments, then "Schema rules"). It also re-explains `_secret_resolve.py`/`auth_key_access.md` and the `linear-scan.py` contract. |
| `linear-claim.md`          | 49,722 | 20 | 15 | 60 | 5  | The election (step 8) is a hand-walked algorithm with a recorded deadlock defect. "Find candidates" restates `linear-common.md` and `linear-ready.py`.                                  |
| `linear-sweep-complete.md` | 33,992 | 35 | 15 | 40 | 10 | Steps 3–4 re-walk the `linear-pr-resolve.py` docstring. The claude-web path hand-applies that script's rules over MCP, with two measured silent-failure modes.                          |
| `linear-promote.md`        | 31,960 | 15 | 15 | 55 | 15 | Step 7 quota check is deterministic and wordy. It carries about 2 KB of "it used to…" history.                                                                                          |
| `linear-reconcile.md`      | 25,678 | 25 | 25 | 45 | 5  | Row 2 re-does by hand what `linear-pr-resolve.py` already does. The row 4 orphan verdict is deterministic and runs twice (scan and apply re-verify).                                    |
| `linear-false-closures.md` | 16,734 | 70 | 0  | 20 | 10 | Mostly a copy of `linear-false-closures.py`'s docstring and usage.                                                                                                                      |
| `linear-config.md`         | 15,875 | 35 | 5  | 60 | 0  | Wizard (do not re-propose). The "Archive key" section restates `auth_key_access.md` and the op-session paragraph.                                                                       |
| `linear-reoptimize.md`     | 15,397 | 10 | 10 | 80 | 0  | Mostly judgment. The MCP floor runs `_body_refs.py` "by hand".                                                                                                                          |
| `linear-archive.md`        | 14,007 | 55 | 0  | 35 | 10 | Lines 157–247 restate `linear-archive.py`'s docstring and flags.                                                                                                                        |
| `linear-list.md`           | 9,104  | 10 | 5  | 85 | 0  | Fine. Small restatement of the kanban-classify rank.                                                                                                                                    |
| `linear-complete.md`       | 8,582  | 25 | 0  | 65 | 10 | Fast-path section restates the `linear-complete.py` header. Stale "a future command" (line 13).                                                                                         |
| `linear-add.md`            | 7,613  | 5  | 5  | 90 | 0  | Fine.                                                                                                                                                                                   |
| `jira-claim.md`            | 33,863 | 10 | 20 | 65 | 5  | Two transition picks are still hand-walked, which `jira-resolve-transition.py` exists to prevent. The pre-flight title filter uses the bracket form a dated defect warns against.       |
| `jira.md`                  | 22,941 | 10 | 10 | 65 | 15 | A 3.2 KB "Server-side filtering (audit)" record sits in runtime text. The step-5 capture gate duplicates `task-scan.py`'s deterministic gate.                                           |
| `jira-promote.md`          | 20,559 | 15 | 10 | 70 | 5  | JQL clause shapes are shared with `jira-claim.md` ("spell them identically"). Contains a batch-writes incident copy.                                                                    |
| `jira-config.md`           | 18,864 | 5  | 0  | 90 | 5  | Wizard plus reference. Leave it.                                                                                                                                                        |
| `jira-garden.md`           | 16,513 | 15 | 0  | 85 | 0  | Well extracted already. Step 2.3's rule list restates `jira-garden.py rows`.                                                                                                            |
| `jira-complete.md`         | 12,058 | 15 | 5  | 75 | 5  | Fine. Temp-file blockquote copy, inline `python3 -c unlink` ×2.                                                                                                                         |
| `jira-sweep-complete.md`   | 10,208 | 10 | 0  | 90 | 0  | Fine (delegates to the scripts).                                                                                                                                                        |
| `jira-twg.md`              | 7,750  | 5  | 0  | 95 | 0  | Reference table. Fine.                                                                                                                                                                  |
| `jira-archive.md`          | 4,775  | 5  | 0  | 95 | 0  | Fine.                                                                                                                                                                                   |

## 2. Findings

Coverage greps I ran before making absence claims (each returned nothing
relevant unless noted):

- `rg -l "do-tasks-claim" --glob '!*.md'`: only `gh-issue-claim.py` and its test, so there is no Linear election helper.
- `rg -ln "orphan_claim_hours|active_issue_quota" scripts commands/handlers/assets`: nothing.
- `rg -n "getTransitionsForJiraIssue|jira-resolve-transition|transition" scripts/validate.py scripts/lint-*.sh`: nothing.
- `rg -n "title-prs|identifier_in_title" commands/handlers/assets/*.py`: `identifier_in_title` exists only as a Python function inside `linear-pr-resolve.py`. It has no CLI entry; that script's argparse has only `--config`/`--repo`. `gh-issue-claim.py title-prs` exists, but only for the `[#n]` gh-issue token.
- `rg -n "In Review" commands/handlers/assets/jira*.py`: nothing.
- `rg -n "has_acceptance|open_question|tbd" scripts commands/handlers/assets`: `scripts/task-scan.py:158-222` implements the deterministic HIGH gate over task files. Nothing takes a drafted task.
- `rg -n add_argument linear-relations.py linear-graph-analyze.py` and `rg "__main__" _body_refs.py`: there is no stdin mode for body refs, and no stale-link or concurrency field.
- `rg -c "never fire them all in parallel"`: gh-issue-promote, jira-promote, linear-promote.
- `rg "30 minutes|cache daemon|op signin"`: five handler copies.
- `rg -c "unlink(missing_ok=True)"`: jira-complete ×2, jira-sweep-complete ×1.

### Restates (R)

- `[R] linear-false-closures.md:18-66, 89-189, 253-317 (~11.6 KB)`. Detection rule, `--prs-file`, `--from-mcp-json` join rules, coverage guard, security, exit codes and usage. Evidence: the `linear-false-closures.py` module docstring (detection rule, exit codes, security, usage), `load_prs_file()`, `build_prs_from_mcp_json()`, `_require_complete_since()`, and the coverage guard at `:624-663`. Existing coverage checked: read the docstring and ran `rg complete_since`. Action: keep "Invoked from /find-false-closures" (scope and repo resolution, about 2.5 KB) and point to the script for everything else. Delete about 8.5 KB. The "archived issues out of scope / #460" paragraph (56-87) is not in the script. Move it into the script docstring. Confidence: high.
- `[R] linear-archive.md:157-247 (~5.3 KB)`. Usage examples, `--project` looping, `--issues` semantics (250 cap, team scoping, terminal-state rule) and env vars. Evidence: the `linear-archive.py:1-48` docstring and usage. The `--issues` details belong in `--help`. Action: replace with a pointer and keep the "Run the script" mapping (128-148). Delete about 4.5 KB. Confidence: high.
- `[R] linear-sweep-complete.md:233-306, 414-437 (~5.6 KB)`. "What the script decides, and why each rule is there", the output shape, and the state→meaning table. Evidence: the `linear-pr-resolve.py` docstring (states, `no_pr` vs `closed_unmerged`, input keys) and `identifier_in_title()` at `:90-102`. The prose admits it ("Read `linear-pr-resolve.py`'s docstrings for the full statement"). Action: keep the input-key table (222-228, which says where the agent gets each field) and the state→outcome column. Delete the rest, about 4 KB. Confidence: high.
- `[R] linear-reconcile.md:121-158, 175-198 (~3.7 KB)`. Row 2 MCP floor and "Both paths" re-walk PR resolution, `gh pr view <url>` per PR, and "any OPEN" by hand. Row 3 restates the precedence. Evidence: `linear-pr-resolve.py` already returns `state: open|merged|closed_unmerged|unresolved|no_pr` per issue, given the same scan rows. The row 2 fast path also _deliberately_ narrows to attachments only (98-104, "an accepted edge case"), which differs from the floor. Piping both paths through the script removes that difference. Action: feed the row 2 scan into `linear-pr-resolve.py`, act on `open`, and report `merged` as the anomaly. Delete about 2.5 KB. Confidence: high.
- `[R] linear-common.md:181-217 (~7.8 KB)`. Key resolution: the two ladders, the op session cache, the reason categories, and the redaction. Evidence: the `_secret_resolve.py` docstring (ladders, categories, `unconfigured` vs `not-found`) and `dev_docs/auth_key_access.md` (categories table at `:402`). What only the agent does is bridge the plaintext `api_key` from `.local.yml` and run single-quoted env assignments on the same Bash call (step 2 and step 5). Action: keep steps 2 and 5 plus the one "configured but unresolvable" message. Point to the others. Delete about 3.5 KB. Confidence: med.
- `[R] op-session paragraph ×5 (~5 KB total)`: `linear-common.md:205`, `linear-config.md:86-94`, `linear-archive.md:30-56`, `linear-false-closures.md:250-264`, `linear-claim.md:44` (part). Claim: `op signin` in your own terminal, the per-user cache daemon, a ~30 min lapse, opx invalidating the session. Evidence: five copies of one fact, and the house style says "one fact, one home". Action: keep one copy, either the `auth_key_access.md` `no-session` row or `linear-config.md` → "Archive key", and link to it from the rest. Confidence: high.
- `[R] linear-common.md:24-109 (~10.5 KB)`. Every config key is documented twice in the same file, first as YAML comments (24-97) and then as "Schema rules" (99-109). `active_issue_quota` appears a third and fourth time (67-78, 108, `linear-promote.md:116,124`). Action: keep the YAML bare (key: example) and the rules once. Delete about 4 KB. Confidence: high.
- `[R] linear-common.md:242-262 (~4.4 KB)`. In-flight scan skinny fields, the `project` vs `scope` distinction, the output shape, and the "single source of truth … implement exactly this" lockstep note. Evidence: the `linear-scan.py` header ("single source of truth for this read; change it there first"). The two files each claim to be the source. Action: make the script header the source and shrink this section to the MCP-floor half. Delete about 2 KB. Confidence: med.
- `[R] linear-claim.md:44-48, 54, 66-70, 99-106 (~10 KB)`. The same-user note restates `linear-common.md:173`. Fast path step 1 restates `linear-ready.py`'s Unassigned pass and the reasons for fallback. Steps 3–5 restate the `meta` contract and the gates. Floor step 5 restates `linear-rank.py`. Action: point to `linear-common.md` and the script headers. Keep only the merge step (66: re-attaching `wip_limit`, which the agent must do). Delete about 6 KB. Confidence: med.
- `[R] Unassigned-bucket restatement (~2.5 KB)`: `linear-claim.md:95,114`, `linear-sweep-complete.md:58-76,169-175`, `linear-reconcile.md:52-58,113-119`. Each restates the sweep and claim variants that `linear-common.md:125-136` defines, then says "don't restate them here". Action: replace each with a one-line pointer. Confidence: high.
- `[R] Atlassian/Linear MCP-namespace note ×7 (~2.4 KB)`: `linear-common.md:15-20` and `linear-config.md:13-18` are verbatim copies. `jira-config.md:11`, `jira.md:11`, `jira-claim.md:13`, `jira-promote.md:13` and `jira-complete.md:36-38` are the Atlassian variants. Action: keep one per tracker (`linear-common.md`, `jira-config.md`) and link to it from the others. Confidence: high.
- `[R] jira-garden.md:140-163 (~1.7 KB)`. Says "The rules behind the symbolic fields, all in the script", then lists them. Evidence: the `jira-garden.py rows` docstring. Action: delete and keep the pointer. Confidence: high.
- `[R] Temp-files blockquote ×3 (~1.3 KB)`: `jira-complete.md:30-34`, `jira-sweep-complete.md:23-27`, `jira-garden.md:30-36`. Evidence: the `scripts/work-tmp.sh` header. Action: one line, "paths under `<work-tmp>` = what `work-tmp.sh` prints; write it out literally". Confidence: med.
- `[R] linear-list.md:49, jira.md:147,167 (~0.9 KB)`. Restate the kanban-classify rank and precedence, then say "link there rather than restating it". Action: delete the restated rule. Confidence: high.
- `[R] linear-complete.md:72-94 (~1.6 KB)`. Exit-code contract and the lost-response re-read. Evidence: the `linear-complete.py` docstring ("Exit status is the fallback contract…"). Keep the `comment: failed|unknown` handling, because the agent acts on it. Delete about 0.6 KB. Confidence: med.
- `[R] jira-claim.md:134 + jira.md:130 + jira-promote.md:63 (~3.4 KB)`. Three explanations of the same JQL clauses (`labels IS EMPTY` arm, `Flagged`, `blocked_statuses`). Action: keep one explanation, in `jira-config.md` → "Blocked statuses", or in the script if the E-runner-up below lands. Confidence: med.

### Mechanically enforceable (E)

- `[E] linear-claim.md:132-138 + jira-claim.md:148-154 (~1.2 KB)`. Open-PR-by-identifier post-filter. Linear tells the agent to apply `identifier_in_title()`, a Python function that has no CLI, so the agent re-derives it. Jira requires the literal `[<KEY>]` token. That is the narrowing `linear-pr-resolve.py:101` and `linear-sweep-complete.md:251-259` forbid because of the 2026-09-02 defect, so the two claim paths disagree. Predicate: `title-prs --identifier X [--repo R]` runs `gh pr list --search "X in:title"` and filters with `identifier_in_title`. Existing coverage checked: `rg identifier_in_title|title-prs` found the function only. Action: new subcommand, then delete both prose filters. Confidence: high.
- `[E] jira-claim.md:300, 338 (~1.2 KB)`. Two transition picks are still hand-walked: In-Review by `to.name` in the indeterminate category, and bail-to-`ready_status` "matching `to.name ==`". Evidence: the `jira-resolve-transition.py` docstring exists because five hand-walked copies diverged. These two were missed. Predicate (lint): in `commands/handlers/jira*.md`, any `##`/`###` section that names `getTransitionsForJiraIssue` must also name `jira-resolve-transition.py`. Coverage checked: no validate or lint rule mentions transitions. Action: call `--exact "<ready_status>"` and `--category indeterminate --prefer 'in review|review'` (exit 2 means skip), and add the lint. Confidence: high.
- `[E] linear-claim.md:171-199 (~5.8 KB)`. Token-comment election. It filters `do-tasks-claim:` comments by `createdAt >= T_unclaimed`, requires state backing (started, `auto-claimed`, assignee), takes the earliest `createdAt` with the lowest id as tie-break, and treats "only mine" as inconclusive. Evidence: deterministic. Line 195 records the deadlock defect the `T_unclaimed` bound fixed. Line 203 is a self-warning ("confirm both during implementation"). `gh-issue-claim.py:434-518 elect()` already implements this election, with the 0/3/5/4 exit contract, but only over `gh`. Action: factor `elect()`'s decision into a JSON-in mode (comments JSON, issue JSON, `--since`, `--own-id`) and call it from step 8. Confidence: high.
- `[E] linear-reconcile.md:220-280, 391-398 (~4.5 KB)`. Row 4 orphan verdict. The inputs are `auto-claimed`, a non-null assignee, a non-empty `branchName`, the project repo vs origin, the `ls-remote` exit and stdout, `orphan_claim_hours` validity (finite, greater than 0), and last activity (the max of `updatedAt` and the claim comment's `createdAt`). The same guards run again at apply time. Evidence: self-warnings at 245-254 (empty stdout from `ls-remote` on a non-zero exit "would demote live work during an outage") and 258-265 (a `0` threshold "mass-demot[es] the whole pool"). Coverage: `rg orphan_claim_hours` found nothing in code. Action: `linear-orphan-claim.py` (JSON in, verdict plus skip reason out) used at both call sites. Confidence: high.
- `[E] linear-sweep-complete.md:388-392, 439-463 (~3.5 KB)`. The claude-web path hand-applies `linear-pr-resolve.py`'s rules over `mcp__github__*`: the whole-token post-filter, `merged==true` (not `state=="MERGED"`), a missing `merged_at` counting as a read, the precedence, and a `head` built as `<owner>:<branch>`. Evidence: two measured silent failures are recorded in the prose. A head without a colon "completes the wrong issues" (368-383). The `gh` rule applied to an MCP response "silently completes zero issues" (452-457). Action: add a `--prs-json` mode to `linear-pr-resolve.py` that takes MCP-fetched PRs per issue, normalises REST and gh shapes, and classifies. Optionally add `--plan`, which prints the exact MCP call args with the colon-form `head`. Delete the hand-applied rules. Confidence: med-high.
- `[E] linear-promote.md:124-138 (~3 KB)`. `active_issue_quota` validation (an integer from 0 to 250, 0 disables, otherwise warn and disable) and the choice of report line (`≥N/N` when `hasNextPage`, and a different sentence when quota < 250). Deterministic. Action: a `linear-quota.py --quota <v> --count <n> --has-next-page` that prints the line or the warning. Confidence: med.
- `[E] jira.md:87 (~0.7 KB)`. The capture gate is described as "the deterministic half of the confidence check… keep the two lists identical" (a self-warning of cross-file drift). Evidence: `scripts/task-scan.py:158-222` already computes these checks for task files. Action: add a gate mode to task-scan that takes the drafted task and call it. Confidence: med.
- `[E] jira-claim.md:84,95-103 + jira-promote.md:57,63 (JQL)`. The WIP-gate, claim and promote JQL share `Flagged IS EMPTY` and `status NOT IN (<blocked_statuses>)` clauses. The prose says "spell them identically". Action: add `jira-garden.py jql --for wip|claim|promote` or a small `jira-jql.py`. Confidence: med.
- `[E] linear-reoptimize.md:121-127 (~0.5 KB)`. The MCP floor runs the `_body_refs.py` table "by hand, issue by issue, exhaustively". The `_body_refs.py` docstring records the risk: "a mistake here writes a real dependency backwards and nothing catches it". Action: a stdin entry point that takes MCP-built nodes and emits `proposed`. Stale-link (101-104) and concurrency (189-191) checks could become `linear-graph-analyze.py` fields. Confidence: med (cold path).
- `[E] jira-claim.md:156-170 (~2 KB)`. The stale-branch probe: three commands, a local/origin/both × PR-state classification, and a choice of remedy. Deterministic. Action: a script that prints a verdict plus the remedy text. Confidence: med.

### History (H)

- `[H] linear-promote.md:120-122, 127, 151 (~2.1 KB)`. "It used to hold them, on a premise that was wrong", the 2026-09-16 PreThink probe, and "the earlier text instructed…". Action: move to a dated `dev_docs/decisions` record and keep the rule ("a promotion spends no quota"). Confidence: high.
- `[H] linear-promote.md:145, jira-promote.md:120 (~1.3 KB)`. The batch-writes incident (~36 calls), also copied in gh-issue-promote. Action: keep a one-line rule ("≤5 concurrent writes, wait per group") and put the incident in one dated record. Confidence: high.
- `[H] jira.md:126-131 (~3.2 KB)`. The "Server-side filtering (audit)" record, including "Promote / claim (added after this audit was scoped)" and a "live-config finding" about blocked encodings. Action: move to a dated design record and keep nothing in runtime text. The one load-bearing fact, the `labels IS EMPTY` arm, already lives at `jira-claim.md:134`. Confidence: high.
- `[H] linear-sweep-complete.md:318-344 (~1.5 KB)`. Cloud-routine measurements, the "Confirmed in production" connector list, and run details. The research record `2026-09-07-cloud-routine-plugins-and-gh.md` already holds them. Action: keep the rule ("use `mcp__github__*`; never gate on `gh`") and the link. Confidence: med.
- `[H] over-close origin story ×4 (~2.5 KB)`: `linear-common.md:304`, `linear-claim.md:25`, `linear-sweep-complete.md:20-32`, `linear-false-closures.md:18-26`. It also appears in the `linear-false-closures.py` docstring. Action: keep it once, in the research record. Confidence: med.
- `[H] linear-archive.md:170-181 (~0.7 KB)`. "validated against a real workspace (archived 75 issues)" and the `op account list` snag. Confidence: med.
- `[H] linear-complete.md:13, 22-30 (~0.7 KB)`. Stale: "`/sweep-for-complete` (a future command)". "merge (via Linear's GitHub integration) was meant to be the only completion signal" contradicts `linear-claim.md:21-25`. Action: delete or rewrite. Confidence: high.
- `[H] linear-reconcile.md:443-448 (~0.4 KB)`. Wrong as well as historical. It says "a bare id auto-closes on merge", but `linear-claim.md:40` says the documentation shows a bare id in a body forms no link. Action: delete. Confidence: high.
- `[H] jira-claim.md:277, jira-config.md:187-189 (~0.6 KB)`. Doc read-dates and "verified against a live board". Keep the rule and drop the provenance. Confidence: low.

### Judgment that could be at least 50% shorter (J-verbose)

- `[J-verbose] linear-claim.md:17-40 (~4.2 KB)`. The PR-body magic-word section. By its own admission (line 19) it is "inert for completion". Keep the rule (40) and about 0.8 KB around it. Confidence: med.
- `[J-verbose] linear-common.md:223-229 (~1.9 KB)`. Per-consumer fallback granularity, which every consumer also restates in its own file. Keep it in the consumers only. Confidence: med.
- `[J-verbose] linear-promote.md:161-206 (~4.6 KB)`. Report shape with the scope note shown twice (184 and 197), and a sample block that duplicates the prose rules. Confidence: med.
- `[J-verbose] linear-reconcile.md:282-310, 421-450 (~3 KB)`. The dry-run and report sections re-list buckets already named above them. Confidence: low.
- `[J-verbose] jira-promote.md:15, 81-83 (~2.5 KB)`. Status-target prose that repeats `jira-config.md` → "Promote keys". Confidence: low.

## 3. Top 5 conversion candidates

Ranked by: prior defect, then determinism, then call sites, then hot path, then size.

1. **Whole-token title match as a CLI (`linear-pr-resolve.py title-prs`).** Prior defect: the 2026-09-02 nightly run (PRE-73 reported with "no PR" while PR #1003 existed). jira-claim's pre-flight still uses the bracket-only form. Deterministic. Two call sites. Hot path: every claim's pre-flight.
   - Sketch: add a `title-prs --identifier <ID> [--repo R]` subparser, mirroring `gh-issue-claim.py title-prs`, about 30 lines. It runs `gh pr list --state open --search "<ID> in:title" --json number,url,title` and filters with the existing `identifier_in_title`. Exit 0 means hit(s) (prints `[{number,url}]`), 1 means none, 4 means the probe failed. Add a test case in `scripts/test_linear_pr_resolve.py` for each exit code.
   - Deletes: `linear-claim.md:132-138` (~1.2 KB, rewritten as a 3-line call) and `jira-claim.md:148-154` (~0.7 KB). It also removes the bracket-form inconsistency.
2. **Finish the Jira transition extraction and add a lint.** Prior defect: the `jira-resolve-transition.py` docstring records five drifting copies, one with filtering in the wrong order. Deterministic. Two remaining hand-walks; the lint guards all 7 Jira files.
   - Sketch: in `jira-claim.md:300`, call `--category indeterminate --prefer 'in review|review'`. This needs a small `--require-prefer` flag, about 10 lines, so a no-name match prints `NONE` instead of picking the first. In `:338`, call `--exact "<ready_status>"`.
   - Lint: a `validate.py` rule (~25 lines). For each `##`/`###` section of `commands/handlers/jira*.md`, if the section matches `getTransitionsForJiraIssue` and does not match `jira-resolve-transition\.py`, fail. Allow `jira-twg.md`, which maps tool names, as an exception.
   - Deletes: about 1 KB of hand-walk. More importantly, it stops the next copy from appearing.
3. **claude-web classification in `linear-pr-resolve.py --prs-json`.** Prior defect: two measured silent failures are written into the prose. A `head` without a colon returns 30 unrelated PRs and completes the wrong issues. `state=="MERGED"` on a REST/MCP response completes zero. Deterministic. Call sites: linear-sweep, jira-sweep (which delegates to it), and reconcile rows 1 and 3. Scheduled nightly.
   - Sketch: about 80 lines plus tests. Input rows carry `prs_by_source: {attachment, title, branch}`, filled from MCP results. The script normalises `merged`/`merged_at` and `state`/`mergedAt`, applies `identifier_in_title` to the title-source hits, and runs the existing `classify()`. An optional `--plan` mode prints each issue's MCP call args with `head="<owner>:<branch>"`.
   - Deletes: `linear-sweep-complete.md:385-392, 439-463` (~3.5 KB) down to "run `--prs-json` over what the MCP returned".
4. **Linear claim election as JSON-in.** Prior defect: the permanent-deadlock bug that `T_unclaimed` fixed (line 195), and the line-203 self-warning. Deterministic. One call site, but it runs on every Linear claim, including `/auto-pilot`.
   - Sketch: add an `elect --comments-json F --issue-json F --since T --own-id ID` mode, about 60 lines. Put it in a shared `_claim_elect.py` imported by `gh-issue-claim.py`'s `elect()`, so the two trackers use one implementation. It keeps the exit contract 0 won, 3 lost, 5 inconclusive (re-poll), 4 no verdict. The MCP reads and the `delete_comment` write stay in prose.
   - Deletes: `linear-claim.md:194-199` (~3.5 KB) down to about 0.6 KB.
5. **Reconcile row 4 orphan verdict (`linear-orphan-claim.py`).** Prior-defect signals: self-warnings about mass demotion on a 0 threshold, and about an `ls-remote` failure read as "no branch". Deterministic. Two call sites in the file (scan, then apply-time re-verify). Scheduled.
   - Sketch: about 90 lines plus tests. Input: the `get_issue` JSON, the claim comments JSON, `--threshold`, `--now`, `--origin-repo`, the project repo, and the `ls-remote` exit code and stdout. Output: `{verdict: demote|skip, reason, idle_hours}`. It fails closed on any missing field.
   - Deletes: `linear-reconcile.md:220-280` and `391-398` (~4.5 KB) down to about 1 KB.

Runners-up:

- `linear-quota.py` (promote step 7, ~3 KB).
- A task-scan gate mode for the `jira.md` step 5 capture gate. It carries a "keep the lists identical" self-warning.
- A shared Jira JQL builder ("spell them identically").
- A `_body_refs.py` stdin mode for the reoptimize floor.
- A stale-branch probe script for jira-claim.

## 4. Totals for this area (estimates)

| Class                                      | Bytes  |
| ------------------------------------------ | ------ |
| **R**, delete or replace with a pointer    | ~56 KB |
| **H**, move to a dated record or delete    | ~11 KB |
| **R + H to delete**                        | ~67 KB |
| **J-verbose to shrink**                    | ~9 KB  |
| **E**, prose removable once checks land    | ~20 KB |
| **Total reduction, including the E prose** | ~96 KB |

The E prose shrinks to one-line calls once the checks above exist. The total is about 22% of the 429 KB in scope.

The biggest single wins are:

- `linear-false-closures.md` (~8.5 KB)
- `linear-common.md`'s double config documentation and key-resolution re-explanation (~7.5 KB)
- the op-session paragraph's five copies (~5 KB)
- `linear-archive.md`'s usage copy (~4.5 KB)
