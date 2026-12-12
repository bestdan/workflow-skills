# Prose-to-enforcement audit — auto-pilot

Scope: `skills/auto-pilot/**` (SKILL.md + 9 references) and `commands/auto-pilot.md`, 254,272 bytes total.

**What I read.** Read in full: `commands/auto-pilot.md`, `SKILL.md`, `launch-preflight.md`, `resume.md`, `adapters.md`, `adapters/gh-issue.md`, `adapters/plan.md`, `run-budget.md`, `run-state.md`, `launch-runtime.md` (1–734, the whole file). Sampled: `adapters/linear.md`, lines 1–40, which is the verb table and its divergences; past that it is MCP read-lag notes.

**Percentages are estimates.** They are my per-section byte estimates, not measurements.

**Cross-checks I ran:**

- `rg` of `scripts/validate.py` for anchor, heading and section resolution, and for `CLAUDE_PLUGIN_ROOT` and bare-path rules.
- `rg` of `scripts/`, `test/` and `commands/handlers/assets/` for: source normalization (`work_source`, `normaliz`), `now+`/`--reserve` parsing, the resume prelude and stale-orchestrator guard, and `.md:<line>` citations.
- `rg` of `test/*.bats` for `assert_doc_contains` pins on auto-pilot prose.
- A Python pass that resolves the 83 quoted `file.md "Section"` citations in my area. 0 real misses; 3 were false positives from line wraps or an ellipsis.
- A shell pass that resolves the 19 bold-section citations in the adapter tables. **2 misses.**

**Constraint on any deletion here.** `test/auto-pilot-less-claude.bats` and `test/auto-pilot-reserve.bats` pin about 10 literal strings in `run-state.md`, `run-budget.md`, `launch-preflight.md`, `resume.md` and `SKILL.md`, using `assert_doc_contains`. Each deletion below that touches a pinned string has to edit that test in the same PR.

**Routing note.** `commands/auto-pilot.md` is the twin that routes, so `SKILL.md`'s frontmatter `description` never reaches the listing (AGENTS.md). Its "NOTE - v1 is under construction…" text is dead.

## 1. Per-file table

| path                                         |  bytes | %R | %E | %J | %H | verdict                                                                                                                                                                                          |
| -------------------------------------------- | -----: | -: | -: | -: | -: | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| commands/auto-pilot.md                       |  3,631 | 60 |  0 | 40 |  0 | Argument list restates SKILL preamble (reserve range, source detection, hand-off rule); keep routing + argument-hint only                                                                        |
| skills/auto-pilot/SKILL.md                   | 29,257 | 28 | 22 | 46 |  4 | Run loop is real judgment; References list, pre-flight + resume summaries are R; "Script paths", source detection, review-queue mapping are E/code                                               |
| references/launch-preflight.md               | 17,863 | 30 |  8 | 57 |  5 | Step 2/6 re-describe `preflight.sh` output; one live bare-path defect (line 93)                                                                                                                  |
| references/resume.md                         | 13,028 | 16 | 50 | 30 |  4 | Half the file is ordering rationale for a fixed 4-step prelude that no code enforces — the file says so itself                                                                                   |
| references/adapters.md                       |  7,602 | 15 |  5 | 75 |  5 | Interface is good spec; WIP-escape para restates attendedness.md                                                                                                                                 |
| references/adapters/gh-issue.md              |  9,535 | 10 |  8 | 80 |  2 | Mostly needed; draft-PR paragraph J-verbose; lock-ref "0 commits ahead" predicate is scriptable                                                                                                  |
| references/adapters/linear.md (sampled 1–40) |  8,033 | 15 |  0 | 85 |  0 | `list_ready` cell (~0.9KB) re-walks linear-claim.md's procedure                                                                                                                                  |
| references/adapters/plan.md                  |  7,070 | 15 |  3 | 82 |  0 | Stale `repo-pr-execute.md:277,322` cite; two bold section cites that resolve to no heading; scaffolding para duplicates SKILL.md                                                                 |
| references/run-budget.md                     | 32,349 | 40 |  3 | 45 | 12 | Supervisor-halt + alarm sections describe un-jailed shell the agent never runs (R of spawn-orchestrator.sh) wrapped in run #2 / finding #22 narrative                                            |
| references/run-state.md                      | 57,397 | 45 |  2 | 43 | 10 | Format + write order + crash table are the core spec (keep); "Run doctor" (~14KB), "Run handoff", "Restack" mechanics re-describe script internals                                               |
| references/launch-runtime.md                 | 68,507 | 50 |  0 | 25 | 25 | Largely a design record (Decision / Rejected / Why / measured-on / not-yet-implemented) plus re-description of render-profile / nono / verify-broker / alarm internals; <10KB is agent-operative |

## 2. Findings

### commands/auto-pilot.md

- **[R]** `commands/auto-pilot.md:19-44` (~2,000 bytes). The argument list restates SKILL.md's "Preamble — parse + resolve" at `SKILL.md:141-184`: source detection order, the `--reserve` 0–100 default of 15, the `less-claude` persistence, and resume dispatch. The file's own line 13 says "do not re-derive or restate the launch steps here."
  - Evidence: `SKILL.md:146-151` and `SKILL.md:157-172`.
  - Existing coverage: the frontmatter `argument-hint` already carries the syntax.
  - Action: cut to one line per flag, saying only that SKILL.md owns it. Confidence: high.
- **[R]** `commands/auto-pilot.md:53-57` (~550 bytes). The "ends at hand-off / auto tier only" rule.
  - Evidence: restates `SKILL.md:276-280`.
  - Action: delete; the description already says it. Confidence: high.

### SKILL.md

- **[H]** `SKILL.md:3` (description NOTE) and `:37-42` (the Status block, ~1,000 bytes). "v1 is being built…" is stale construction-status narrative. The description is also shadowed by the command twin.
  - Action: delete both. Confidence: high.
- **[R]** `SKILL.md:44-84` (~3,300 bytes). The References list paraphrases each reference's own opening paragraph: `run-state.md:3-6`, `adapters.md:3-13`, `launch-runtime.md:3-7`, `launch-preflight.md:3-13`, `run-budget.md:3-11` and `resume.md:3-8`. Line 79 also carries H ("silence, not the failure, was the expensive half of finding #22").
  - Action: replace with a 6-row table of file and the one phase that loads it (~800 bytes). Confidence: high.
- **[E]** `SKILL.md:86-127` (~2,600 bytes). The "Script paths" taxonomy: an agent-executed script must be `${CLAUDE_PLUGIN_ROOT}`-pinned, a target-repo script stays bare, and a wrapper-quoted one stays bare.
  - Predicate: in `skills/*/references/*.md` and handler files, a backticked span that starts with `bash`, `sh`, `python3` or `"$` and names `scripts/<x>.(sh|py)` or `commands/handlers/assets/<x>.py` without a `${CLAUDE_PLUGIN_ROOT}/` prefix fails. A same-line marker (`<!-- path-context: target-repo -->` or `wrapper`) exempts contexts 2 and 3.
  - Existing coverage checked: `validate.py:395-419`, the `BARE_HANDLER_RE` rule, covers only `commands/*.md` and `skills/*/SKILL.md`, and only `commands/handlers/`. Its comment explicitly puts references out of scope. No `scripts/` bare-path rule exists. Verified with `rg -n 'BARE_|CLAUDE_PLUGIN_ROOT' scripts/validate.py`.
  - Live violation: `launch-preflight.md:93`.
  - Action: new check named `lint-plugin-script-paths` (a `validate.py` rule), then shrink the section to 3 lines. Confidence: high.
- **[E]** `SKILL.md:141-184` (~3,500 bytes). Source detection and normalization: plan dir wins; under gh-issue the argument is a `label:` query, then an integer milestone number, then the normalized form, then an exact title; a foreign repo blocks; otherwise linear. The step also sorts labels, maps a title to its number, and derives the effective handler.
  - Deterministic, apart from the linear project lookup.
  - `resume.md:120-127` requires "the same rules as launch" so that both forms find the same run. That is two call sites that must agree.
  - Existing coverage checked: `rg -n 'work_source|normaliz' scripts/ commands/handlers/assets/`. `spawn-orchestrator.sh` only reads `work_source` back (`:3363`, `:4233`); nothing computes it.
  - Action: a new `auto-pilot-source.py normalize <arg> --handler <h> --repo <r>` that prints `source_kind=… work_source=… handler=…`, then replace this block with the call. Confidence: med, because the milestone title lookup needs `gh`. That is a CLI path, not MCP.
- **[E]** `SKILL.md:141-153` (~600 bytes, part of the block above). `--reserve` must be numeric 0–100, default 15; `--until` takes ISO-8601 or `now+<duration>` and resolves to absolute.
  - Existing coverage checked: `rg -n 'now\+|--reserve' scripts/`. No parser exists; only the default constant `RESERVE_FLOOR_DEFAULT=15` (`spawn-orchestrator.sh:5196`).
  - Action: fold into the same normalize script as `--until`/`--reserve` validation. Confidence: high.
- **[R]** `SKILL.md:196-231` (~2,500 bytes). The seven-step pre-flight summary restates the `launch-preflight.md` step headings and first paragraphs.
  - Action: cut to the step names plus "BLOCKS LAUNCH" markers (~700 bytes). Confidence: med; a short summary has some orienting value.
- **[R]** `SKILL.md:233-267` (~2,600 bytes). The Resume phase summary restates `resume.md:13-205`.
  - Action: after the prelude script below exists, cut to 3 lines. Confidence: high.
- **[R]** `SKILL.md:299-313` (~1,200 bytes). The exit contract enum and the doctor exit-30 paragraph.
  - Evidence: restates `run-state.md:193-199`, `run-state.md:619-625` and the `spawn-orchestrator.sh:655` enum.
  - Action: keep the one call line; point to `run-state.md`. Confidence: high.
- **[E]** `SKILL.md:324-337` (~1,100 bytes). The review-queue gate maps exit codes to `--detail` strings: 1 → `review queue full: N waiting, limit L`, 3 → `unreadable: <GATE: error>`, 2 → `usage error`. Every case declares `deadline`. This is a decision table on the hot path, every iteration.
  - Existing coverage checked: `scripts/review-queue.py` header lines 28-39 define exits 0/1/3 but no auto-pilot detail strings. `commands/do-tasks.md:212-217` defines the do-tasks wording.
  - Action: add a `spawn-orchestrator.sh review-gate --dir … --repo … --limit …` subcommand that runs the gate and on non-zero writes `exit-reason deadline --detail …` itself. Prose shrinks to one line. Confidence: high.
- **[R]** `SKILL.md:388-393`, `:409-421` and `:466-469` (~2,100 bytes). The follow-up filing rules restate `run-state.md:368-383`, the stacked-PR `base_sha` guard restates `run-state.md:95-107`, and the plan scaffolding note restates `adapters/plan.md:74-84`.
  - Action: pointers only. Confidence: med.
- **[J-verbose]** `SKILL.md:356-379`, `:423-449`. Per-task step and state update, about 2,000 bytes of redundancy: the handler mapping appears at `:179-184` and again at `:368-370`.
  - Action: dedupe. Confidence: med.

### launch-preflight.md

- **[E]** `launch-preflight.md:93` (~120 bytes). `python3 commands/handlers/assets/_secret_resolve.py --probe LINEAR_API_KEY` is an agent-executed command with a bare path. This is exactly the context-1 bug that `SKILL.md:95-98` says "went undiagnosed".
  - Existing coverage: none, because `validate.py:400-401` excludes references.
  - Action: fix now; the lint above prevents a recurrence. Confidence: high.
- **[R]** `launch-preflight.md:48-64`, `:69-81` and `:123-127` (~2,800 bytes). The list of everything `preflight.sh`'s `PREFLIGHT …` output covers: fingerprint, launcher, nono checksum and Landlock ABI, `Linger`, `RUN_CLONE`, the consent probe, the `--run-root` no-default rationale, and its exit-2 usage.
  - Evidence: restates the `scripts/preflight.sh` header and usage. The file itself says "treat its output as the source of truth rather than re-deriving."
  - Action: keep the call, the go/no-go rule and "pass `--run-root`"; delete the rest. Confidence: high.
- **[R]** `launch-preflight.md:240-252` (~1,000 bytes). What `--scout-run-md` checks: backend on PATH, CAO binaries, the daemon on `:9889`, the fleet mapping.
  - Evidence: restates `preflight.sh --scout-run-md`, which `test/auto-pilot-less-claude.bats` pins by call string only. Also duplicated at `resume.md:142-149`.
  - Action: delete both copies and keep the verdict rule. Confidence: high.
- **[H]** `launch-preflight.md:254-258` (~600 bytes). The "v1 … planned follow-up softens this to required-vs-preferred" roadmap.
  - Action: move to an issue or dev_docs. Confidence: high.
- **[E]** `launch-preflight.md:41-44`. A label must exist, matched exactly against `gh label list --limit 1000`, plus the pagination caveat.
  - Action: belongs in the source-normalize script above, which should fail closed on a missing label. Confidence: med.
- **[J-verbose]** `launch-preflight.md:66-134`. Step 2 credential prose (~1,500 bytes compressible). The consent-probe rationale repeats `launch-runtime.md:476-529`.

### resume.md

- **[E]** `resume.md:13-74` plus `:151-159` (~6,500 bytes). The resume prelude is a fixed sequence:
  1. Locate exactly one `auto-pilot/*` branch whose `RUN.md` `work_source` matches and whose status is active, paused or systemic; zero or several fail closed.
  2. The stale-orchestrator guard: read `orchestrator_pid` and `orchestrator_started_at` via `git show`, and stop if they are live.
  3. `alarm-clear`.
  4. `clear-exit-state`.
  5. Only then the jailed doctor.

  About 4,000 of those bytes are prose arguing why the order is load-bearing. The prose flags itself: "a destructive prune must not depend for its safety on a step ordering that no code enforces" (`:35-38`, repeated at `run-state.md:747-749`).
  - Existing coverage checked: `rg -n 'resum|stale.orchestrator|provably dead' scripts/spawn-orchestrator.sh`. The liveness helper exists (`:7175`, used by doctor I5). No subcommand composes the prelude; the dispatch table (`:8480-8510`) has none.
  - Action: new `spawn-orchestrator.sh resume-prelude --repo <main> --source <normalized>`. It runs steps 1–4 in order and prints `RUN_ID`, `RUN_WORKTREE` and the exact `jail-run … doctor` line, with exit codes for a live run, an ambiguous match and none found. Then delete the ordering essays.
  - Confidence: high.
- **[R]** `resume.md:103-114`, `:177-182` and `:189-192` (~1,600 bytes). These describe what doctor invariants 1–5 do.
  - Evidence: restates `run-state.md:645-755`.
  - Action: delete. Confidence: high.
- **[R]** `resume.md:84-103` (~1,200 bytes). `jail-run` flags, the missing-record fallback, and why it runs unjailed versus jailed.
  - Evidence: restates the `jail-run` usage header and `launch-runtime.md:623-648`.
  - Action: keep the command and "run outside Claude Code's sandbox"; delete the rest. Confidence: med.
- **[H]** `resume.md:106-108`. "the two belts a crashed resume used to hand-roll … (finding #23)".
  - Action: delete. Confidence: high.

### adapters.md and adapters/*

- **[E]** `adapters/plan.md:31` (~90 bytes). The `repo-pr-execute.md:277,322` line citation is **stale**: today line 277 is `git add dev_docs/tasks/<slug>.md` and line 322 is blank.
  - Predicate: any `` `<file>.md:<n>[,<n>]` `` citation in runtime text fails. Line-number cites are banned in favor of a section name.
  - Existing coverage checked: `rg -n '\.md:[0-9]+' skills commands agents`. This is the only such cite in runtime prose (the others are tutorial sample output). No check exists.
  - Action: replace with a section name and add the ban to `validate.py`. Confidence: high.
- **[E]** `adapters/plan.md:19,26` (~200 bytes). The bold citations `repo-pr-execute.md` **multi-blocker readiness** and **WIP cap** resolve to no heading in `commands/handlers/repo-pr-execute.md`; the phrases appear only in prose at lines 14-15. The other 17 bold citations in the three adapter tables resolve, checked by script.
  - Predicate: for each `` `<handler>.md` **<Section>** `` in runtime text, `<Section>` must match a `#{2,4}` heading in that file (case-insensitive, leading words).
  - Existing coverage checked: `rg -n 'anchor|heading|section' scripts/validate.py`. There is no heading-resolution rule; only path existence (`:375-393`).
  - Action: new `validate.py` rule "handler section citation resolves". Confidence: high.
- **[E]** `adapters.md:31-43` versus each `adapters/*.md` verb table. Every adapter table must list exactly the eight interface verbs, in order. The no-ops table (`adapters.md:99-102`) must agree with `plan.md:25-26`.
  - Predicate: the set of first-column verbs in each adapter table equals the set in `adapters.md`'s interface table.
  - Existing coverage: none, per `rg -n 'list_ready' scripts/ test/`.
  - Action: a small `validate.py` rule or bats test. Confidence: med, because no drift exists today; the value is preventive.
- **[R]** `adapters.md:65-71` (~550 bytes). The `$AUTO_PILOT_UNTIL` hard negative that blocks the WIP override.
  - Evidence: restates `commands/handlers/attendedness.md`'s pre-check list.
  - Action: one line. Confidence: med.
- **[J-verbose]** `adapters.md:55-61` (~600 bytes). Why `link_pr` and `set_needs_review` are separate.
  - Evidence: this is design rationale, and the write-order table (`run-state.md:564-573`, G5) already implies it.
  - Action: one line. Confidence: med.
- **[R]** `adapters/plan.md:74-84` (~900 bytes). Scaffolding cleanup is a run-level teardown.
  - Evidence: duplicated at `SKILL.md:466-469`.
  - Action: keep one home. Confidence: high.
- **[J-verbose]** `adapters/plan.md:28-54` (~2,000 bytes, could be ~900).
- **[J-verbose]** `adapters/gh-issue.md:59-82` (~2,400 bytes, could be ~1,100). The draft-until-hand-off and Action-race reasoning.
- **[E]** `adapters/gh-issue.md:40-50` (~1,100 bytes). A lock ref with `git rev-list --count origin/<base>..origin/<branch>` = 0 reads as "no branch" for G1/G2, never G4. This is a deterministic predicate the resume reconciler applies by hand.
  - Existing coverage checked: `gh-issue-claim.py stale-claims` already computes commits-ahead for the sweep (`adapters/gh-issue.md:52-57`).
  - Action: expose it as `gh-issue-claim.py ref-state --issue <n>` returning `empty|pushed|absent`. Confidence: med.
- **[R]** `adapters/linear.md:15` (~900 bytes in one table cell). It re-walks the `linear-claim.md` Find-candidates procedure and the MCP-floor reads.
  - Action: cut to the section name plus `--stack-in-set`. Confidence: med.

### run-state.md

- **[R]** `run-state.md:602-812` (~14,000 bytes). "Run doctor": the flag list, the exit-code table, the alarm-request seam, the seven invariants with each one's implementation detail (dirt confinement, `_pr_number` parser forms, the D2 undetermined posture, the I5 safe-prune conjunction, I7's resume reset), the ownership split, the composition notes, and the reporting counters. The orchestrator only invokes `doctor` and gates on exit 30.
  - Evidence: restates `spawn-orchestrator.sh` doctor (`:7771-8437`). The script header at `:341-360` currently points the other way, at this doc as "the full table". `scripts/test-spawn-orchestrator-doctor.sh` covers the behavior.
  - Action: move the invariant detail into the script's doctor header block, the code's own home. Keep about 1,200 bytes here: what doctor is for, exit codes 0/30/2, and "HALT means do not dispatch". Confidence: high.
- **[H]** `run-state.md:604-608`, `:177-186`, `:212`, `:259`, `:285`, `:448-450`, `:497` and `:667`, plus the "task 13/14/18/20/23" tags (~3,000 bytes total). Incident narrative: findings #22, #23 and #25, run #1 finding #14, the "52 relaunches", "#912". The rule each one motivates is already stated beside it.
  - Action: delete the narrative and keep the rules. Confidence: high.
- **[R]** `run-state.md:389-428` (~3,000 bytes). "Run handoff": where, when, what and one-per-run. The file itself says the orchestrator writes nothing for it, because `spawn-orchestrator.sh handoff` and the supervisor own it.
  - Evidence: restates `write_handoff`; `scripts/test-spawn-orchestrator-handoff.sh` covers it.
  - Action: one line saying where the handoff appears. Confidence: high.
- **[R]** `run-state.md:253-331` (~6,000 bytes). "Restack": the git incantation, orphan classes, cascade, the HEAD invariant and the worktree throwaway.
  - Evidence: restates the `restack` header at `spawn-orchestrator.sh:~320-335`; `test-spawn-orchestrator-restack.sh` covers it.
  - Keep (J): the three re-verification obligations at `:306-314`, since nothing enforces them yet, and the `delete_branch_on_merge` warning at `:329-331`.
  - Action: cut the remainder to the call. Confidence: high.
- **[R]** `run-state.md:108-131` (~2,200 bytes). Pause-exempt corroboration and forgery, and the ledger.
  - Evidence: restates `run-budget.md:240-288` and `supervisor-scan`.
  - Action: keep the field semantics (which are written atomically); point to run-budget. Confidence: high.
- **[R]** `run-state.md:31-41` (~900 bytes). STATUS.md rationale.
  - Evidence: restates the `status-report` header.
  - Action: one line. Confidence: med.
- **[R]** `run-state.md:458-471` (~1,100 bytes). The HEAD guard's assert, restore, QUESTIONS entry and dirty fail-closed behavior.
  - Evidence: restates `assert-run-head`.
  - Action: keep the call and the invariant. Confidence: high.
- **[J-verbose / H]** `run-state.md:510-519` (~1,000 bytes). "Decision: a blocker that reopened mid-run skips…" plus the rejected alternative.
  - Action: move to a dated decision record and keep one line. Confidence: med.
- **[E]** `run-state.md:193-199`, `:67`, `SKILL.md:301` and `launch-runtime.md:92`. The exit-reason enum appears in 4 copies, against `spawn-orchestrator.sh:655`.
  - Predicate: the `case` alternatives in `_valid_exit_reason` equal the set of backticked reasons in `run-state.md`'s exit table. A test parses both.
  - Existing coverage checked: `test-spawn-orchestrator-exit-contract.sh` exercises the script only, never the docs.
  - Action: add the test, delete the 3 non-table copies. Confidence: med.

### run-budget.md

- **[R]** `run-budget.md:24-40` (~1,800 bytes). The usage endpoint URL, headers, Keychain and Linux credential paths, the JSON shape, and "percent is consumed".
  - Evidence: restates the `scripts/claude-usage.sh` header and implementation. The agent only calls `--session-status`.
  - Action: keep "call `claude-usage.sh --session-status`; non-zero means fall back to the proxy". Confidence: high.
- **[R+H]** `run-budget.md:205-330` (~9,000 bytes). The supervisor halt: run #2's 401 loop over 4.3 hours, the fatal-auth phrase list, the no-progress guard, the pause-exempt ledger, the state path and cksum key, the Landlock rationale, and both "classification can lie" mechanisms. All of it runs in the un-jailed supervisor shell, which the agent cannot run or influence.
  - Evidence: restates `classify-exit`, `supervisor-check` and `supervisor-scan`, plus `PAUSE_EXEMPT_MAX_SECONDS_DEFAULT` at `spawn-orchestrator.sh:3116`. `test-spawn-orchestrator-supervisor.sh` covers it.
  - Action: move to `dev_docs/auto-pilot-hardening.md` and keep 3 lines ("a dead credential or a stall halts the run as `systemic`; recover by fixing it and running `--resume`"). Confidence: high.
- **[R+H]** `run-budget.md:332-391` (~4,500 bytes). The alarm, with its run #2 opener and the gate-ordering rationale.
  - Evidence: overlaps `launch-runtime.md:664-733`, which covers the same mechanism and gate ordering a second time.
  - Action: keep the condition table (the useful index) and delete the rest; one home. Confidence: high.
- **[H]** `run-budget.md:77-79` ("It was specified twice here…") and `:172-181` ("used to be the only check…") (~900 bytes).
  - Action: delete. Confidence: high.
- **[J-verbose]** `run-budget.md:113-130`, `:166-170`, `:482-486` and `:499-506`. The "why" paragraphs (~2,200 bytes) are design rationale.
  - Action: move to `dev_docs/auto-pilot.md`. Confidence: med.
- **[E]** Default numbers appear in prose across 4 files:
  - 45m / 2700s: `DEFAULT_TASK_CEILING`, `:508`
  - no-progress 3
  - park-limit 3: `PARK_STORM_LIMIT_DEFAULT`, `:3214`
  - 6h: `:3116`
  - reserve 15: `:5196`
  - grace 120 in the range 60–180
  - 12 GitHub retries: `ALARM_GH_RETRY_MAX`, `:3293`
  - 24m / 63m: `test-min-task-budget.sh`

  Predicate: a test reads each constant and asserts the docs' stated default matches, or the docs drop the numbers in favor of `--help`. Existing coverage: the bats `assert_doc_contains` checks pin prose strings, not constants. Action: delete numbers from prose where the script prints them, or add the sync test. Confidence: med; there is no observed drift.

### launch-runtime.md

- **[H]** About 17,000 bytes, spread through the file: design-record content loaded at runtime.
  - Decision and rejected alternatives: `:11-19`, `:139-155`.
  - Measurements: `:218-221`, `:395`, `:627`.
  - Incidents: finding #20 / task 12 at `:235`, #1396 at `:244`, #19 at `:122`, #22 at `:68`.
  - The "2.1.207" dialog hypothesis: `:494-502`.
  - The unverified `Stop`-hook settings-merge speculation inside a 2,500-byte table cell: `:161`.
  - Not-yet-implemented status: `:554-559`, `:619-621`, `:660-662`.
  - Action: move to a dated design record next to `dev_docs/designs/2026-11-03-orchestrator-jail.md`, or into `dev_docs/auto-pilot.md`. Confidence: high.
- **[R]** About 34,000 bytes. Re-description of script internals the agent invokes but never re-implements:
  - `render-profile` and `emit_harness_runtime` grants (`:233-346`)
  - `render-nono-profile`, whose header comment the doc itself calls "the one home" (`:348-409`)
  - `--cred-ro` Seatbelt last-match semantics (`:447-465`)
  - the verify-broker handshake and Linux timer (`:571-608`)
  - the `alarm` subcommand behavior (`:686-733`)
  - the generated-wrapper order (`:122-137`, `:697-715`)

  Action: delete and point to each subcommand's header. Keep for agents (J, about 8,000 bytes): the egress table (`:418-429`) and credential table (`:440-445`) as launch inputs; the "codex sandbox off in jail" one-line policy (`:561-569`); the "run root is untrusted, never run writing git there unjailed" rule (`:623-648`); and "laptop sleep blocks launch". Confidence: med-high. A security reader may want the rationale kept _somewhere_, which is why the action is move, not delete.

## 3. Top 5 E candidates, ranked

Each is ranked on the rubric's weights: prior defect, then determinism, then call-site count, then hot path, then size.

**1. `spawn-orchestrator.sh resume-prelude` — enforce the resume ordering in code.**

- Prior defect: a self-warning, at `resume.md:35-38` and `run-state.md:747-749` ("must not depend … on a step ordering that no code enforces"). Fully deterministic. 2 call sites (`SKILL.md:240-257` and `resume.md`).
- Implementation, about 100–130 lines of bash plus a `test-spawn-orchestrator-resume-prelude.sh`. In order:
  1. Enumerate `auto-pilot/*` refs in `--repo` and read each `RUN.md` with `git show`.
  2. Filter on `work_source == --source` and status active, paused or systemic. Zero matches exits 4; several exits 5, listing the run_ids.
  3. Run the stale guard through the existing liveness helper (`:7175`); a live orchestrator exits 3.
  4. Run `alarm_clear`, then `clear_exit_state`.
  5. Print `RUN_ID`, `RUN_WORKTREE` and the exact `jail-run … -- doctor --context resume …` line.
- Deletes `resume.md:13-74` and `:151-159` (~6,500 bytes) and `SKILL.md:246-257` (~1,000 bytes).

**2. Bare plugin-script path lint over references and handlers.**

- Prior defect: `SKILL.md:95-98` ("fails as 'not found' … how it went undiagnosed"), plus a live violation at `launch-preflight.md:93`. Deterministic. Call sites: every reference file.
- Implementation: extend `validate.py:395-419` (about 25 lines). Scan `skills/*/references/**/*.md` and `commands/handlers/*.md` too. Match `(bash|sh|python3)\s+(scripts|commands/handlers/assets)/\S+\.(sh|py)` and an opening `"scripts/` without the `${CLAUDE_PLUGIN_ROOT}/` or `$CLAUDE_PLUGIN_ROOT/` prefix. Exempt a line carrying `<!-- path-context: target-repo|wrapper -->`, which covers `SKILL.md:109`, `launch-runtime.md:573` and `:703-706`. Leave markdown links alone.
- Deletes most of `SKILL.md:86-127` (~2,300 of 2,600 bytes), down to "agent-run plugin scripts are pinned; `validate.py` enforces it; mark target-repo and wrapper lines."

**3. Section-citation and line-cite resolver for runtime text.**

- Prior defect: live drift found by this audit (2 dead bold cites and a stale `:277,322`). Deterministic. Call sites: 19 in the auto-pilot adapters alone, and the pattern is repo-wide in handlers.
- Implementation: a `validate.py` rule of about 35 lines. (a) For `` `X.md` **Section** ``, resolve `X.md` under `commands/handlers/` or `commands/`, and require a heading whose text starts with `Section` (case-folded, backticks stripped). (b) Fail any `` `X.md:<digits>` `` in skills, commands or agents bodies, outside fenced sample output.
- Deletes the stale cite at `plan.md:31` and lets the "Compose, never duplicate" admonition at `adapters.md:24-27` (~450 bytes) shrink to one line, since the check now enforces "cites resolve".

**4. `auto-pilot-source.py normalize` — one source normalizer for launch and resume.**

- No dated defect, but `resume.md:120-127` warns the two must match, and gh-issue alone has 5 branches. Deterministic given `gh`. 3 call sites (SKILL preamble, resume, and the command's argument docs).
- Implementation: about 120 lines of Python in `commands/handlers/assets/` plus `test_auto_pilot_source.py` with `gh` stubbed. Input: the argument, the handler from `.task-config.yml`, and `gh-issue.repo`. Output: `kind=plan|gh-issue|linear`, `work_source=…` (labels sorted, title mapped to number), `handler=repo-pr|gh-issue|linear`, `until=<abs ISO>`, `reserve=<n>`. It exits non-zero with `BLOCKS LAUNCH: …` naming what it tried, and also does `launch-preflight.md:41-44`'s exact label-existence check. The Linear project lookup stays prose; the script returns `kind=linear arg=<raw>` for the agent to resolve.
- Deletes `SKILL.md:141-184` (~3,000 of 3,500 bytes), `commands/auto-pilot.md:19-35` (~1,200 bytes) and `launch-preflight.md:38-44` (~700 bytes).

**5. `spawn-orchestrator.sh review-gate`, plus an exit-reason enum sync test.**

- No dated defect. Fully deterministic. Hot path: every loop iteration.
- Implementation: about 30 lines of bash. Run `review-queue.py --repo --limit`, map 1/2/3 to the three `--detail` strings, call `exit_reason deadline --detail …`, and write `status: paused`. Exit with the gate's code.
- Companion test, about 15 lines: assert that the `_valid_exit_reason` case list at `:655` equals the reasons in `run-state.md`'s exit table.
- Deletes `SKILL.md:324-337` (~1,000 bytes) and the 3 non-table enum copies (~400 bytes).

Runner-up: a constants-to-docs default sync test (45m, 3, 3, 6h, 15, 120, 12). It has many call sites but no observed drift.

## 4. Totals for this area (estimates)

| Bucket                                       | Bytes                       | Share of 254KB | Notes                                                                                                                            |
| -------------------------------------------- | --------------------------- | -------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| R, delete or replace with a pointer          | ≈ 95,000                    |                | launch-runtime ~34K, run-state ~26K, run-budget ~13K, SKILL ~8.5K, launch-preflight ~5K, command ~2.2K, resume ~2K, adapters ~4K |
| H, delete or move to a dated dev_docs record | ≈ 29,000                    |                | launch-runtime ~17K (design record: move, not delete), run-state ~5.5K, run-budget ~4K, the rest ~2K                             |
| **R + H combined**                           | **≈ 124,000**               | **~49%**       |                                                                                                                                  |
| E-gated prose deletable once the top 5 land  | ≈ 15,000                    |                | resume prelude 7.5K, script-paths 2.3K, source normalize 4.9K, review-gate and enum 1.4K                                         |
| J-verbose shrink                             | ≈ 9,000 saved, from ~18,000 |                | SKILL 2K, plan 1.1K, gh-issue 1.3K, resume 1K, launch-preflight 1.5K, run-budget ~2.2K                                           |

Net: runtime prose in this area could drop from about 254KB to roughly 105–110KB. The largest single lever is `launch-runtime.md`: about 51KB of R and H there is design record and script-internals description, not instructions.
