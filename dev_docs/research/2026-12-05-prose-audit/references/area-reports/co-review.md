# Prose-to-enforcement audit — `skills/co-review/`

Scope: every file under `skills/co-review/` (303,290 bytes, 20 files).

**What I read.** I read in full: `SKILL.md`, `review_prompt.md`, every file
under `references/`, and `reviewers/codex.md` and `reviewers/grok.md`. I
**sampled** `reviewers/agy.md`, `reviewers/devin.md`, `reviewers/copilot.md`
and `reviewers/crush.md`: every line, but with long lines cut at 260–420
characters. I classified their tails from the opening of each paragraph, so
treat the per-file percentages for those four as rough. I did not read
`reviewers/assets/crush-readonly.json`: it is data, and `validate.py:792-900`
already checks it against `crush.md`.

All percentages are estimates by byte span, with SKILL.md spans measured
(`sed -n a,bp | wc -c`). Line numbers are against HEAD `6ea81559`.

## 1. Per-file table

| path                                  |   bytes | %R | %E |  %J |               %H | verdict                                                                                                                                                                                |
| ------------------------------------- | ------: | -: | -: | --: | ---------------: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| SKILL.md                              | 114,810 | 30 | 15 |  52 |                3 | Each rule is stated 2–4 times: in its section, its step, Non-interactive mode and Rules. Three decision tables (flags, pre-flights, reviewer resolution) are hand-walked on every run. |
| references/output-template.md         |   2,792 |  0 |  0 | 100 |                0 | Keep. A template.                                                                                                                                                                      |
| references/coverage.md                |   1,380 |  0 |  0 | 100 |                0 | Keep.                                                                                                                                                                                  |
| references/generated-files.md         |   4,793 | 20 |  0 |  72 |                8 | Trim the restatement of pr-complexity's exclusion rule and the #1714 narrative.                                                                                                        |
| references/judging-fixes.md           |   3,590 |  0 |  0 | 100 |                0 | Keep. The worked examples are for teaching, not history.                                                                                                                               |
| references/shadow-landing.md          |   2,804 | 30 | 10 |  60 |                0 | The flag rationale restates `land-pr-shadow.sh`, and the LAND→line mapping could be printed by that script.                                                                            |
| references/reaching-the-prs-branch.md |   4,870 | 25 |  0 |  50 | 0 (J-verbose 25) | The reasoning (lines 7-22, 41-44) is for contributors, not runtime. The route table partly restates the `reach-pr-branch.sh` header.                                                   |
| references/stamping.md                |   7,970 | 20 | 10 |  70 |                0 | Script behaviour and the plugin-root warning are restated. The outcome→line mapping is mechanical.                                                                                     |
| references/status.md                  |   8,252 | 30 | 25 |  45 |                0 | The carry conditions and owner list restate scripts that already decide them. The success/failure rule can be computed.                                                                |
| references/recording.md               |  13,780 | 15 | 15 |  55 |               15 | The #1050 incident narrative is H, and minting the run id and mapping the outcome are E.                                                                                               |
| references/complexity.md              |  11,120 | 20 |  7 |  73 |                0 | The output, config and flag text restate the script's header. The empty-diff heuristic is a defect the script should own.                                                              |
| references/permissions.md             |  13,161 | 25 |  0 |  45 |               30 | A human setup doc that ships in the skill. It carries measurement tables (H) and the "why narrow" list, which restates every reviewer file.                                            |
| review_prompt.md                      |   3,262 |  0 |  0 | 100 |                0 | Keep. It is the product.                                                                                                                                                               |
| reviewers/codex.md                    |  10,948 | 10 |  5 |  40 |               45 | Lines 13-40 are the history of the model pin (METR numbers, gpt-5.5's 404, a wrong `codex config get` claim).                                                                          |
| reviewers/agy.md (sampled)            |  17,158 | 15 |  5 |  55 |               25 | The rationale for its auth split and stdin is H-heavy. Its pointer has a real drift (finding E-3).                                                                                     |
| reviewers/devin.md (sampled)          |  19,904 | 15 |  5 |  50 |               30 | The `--sandbox` bisect, the model-marketplace notes and the upgrade history are H.                                                                                                     |
| reviewers/copilot.md (sampled)        |   8,387 | 15 |  5 |  70 |               10 | Mostly earned.                                                                                                                                                                         |
| reviewers/crush.md (sampled)          |  25,580 | 10 |  5 |  55 |               30 | The NO-INPUT diagnosis and its `prompt_len` table (lines 59-91, ~5 KB) are a runbook that every dispatch loads.                                                                        |
| reviewers/grok.md                     |  27,962 | 10 |  5 |  55 |               30 | The incident narrative (lines 9, 13-39) and the measurement asides are H. Gate 2, the version gate, is hand-walked.                                                                    |
| reviewers/assets/crush-readonly.json  |     767 |  — |  — |   — |                — | Data. Already sync-checked by `validate.py`.                                                                                                                                           |

Runtime-cost note: SKILL.md and output-template.md load on every run.
`generated-files.md`, `complexity.md`, `recording.md`, `stamping.md` and
`status.md` load on every PR-mode run. A reviewer file loads only when that
reviewer is dispatched.

## 2. Findings

### SKILL.md

- `[R] SKILL.md:269-296 (~7.9 KB)`: Non-interactive mode's per-decision defaults. **Claim:** each unattended default. **Evidence:** every bullet repeats a rule its owning step already states inline: lines 283 (≈348), 284-285 (≈214-217, 360), 286 (≈360), 287 (≈267, 360), 288 (≈374), 289 (≈384), 290 (≈456), 292 (≈477), 293 (≈483). **Coverage checked:** none needed for an R finding. **Action:** keep the two guarantees and the timeout classes (lines 271-279). Replace the per-decision list with "each step states its `--non-interactive` branch". If finding E-2 lands, lines 284-287 disappear entirely. **Confidence:** high.
- `[R] SKILL.md:499-525 (~6.9 KB)`: the Rules section. **Evidence:** lines 503 (≈step 2, 355-357), 504-506 (≈214, 219, 454), 509 (≈401-403), 511 (≈429), 512 (≈431-435), 513 (≈470-477), 514-519 (≈92, 107, 189, 271, 481-483) all restate steps. **Action:** keep only the rules no step states: 501, 502, 507, 508 (the ledger firewall), 510, and 520-524. Delete about 4.5 KB. **Confidence:** high.
- `[R] SKILL.md:360 (~3.6 KB)`: step 3's single paragraph re-walks all three pre-flights' mode→args and verdict→action. **Evidence:** it restates 205-217, 229-239 and 255-265. **Action:** pointer, or delete outright via E-2. **Confidence:** high.
- `[R] SKILL.md:384 (~5.3 KB)`: step 5 re-walks each reviewer's probe, transport (stdin, pointer, `--prompt-file`, `--cwd`), stderr capture and the sentinel rule. **Evidence:** it restates 109, 160-165 and 185, and each `reviewers/*.md` "Invocation" and "Reading the result" section. **Action:** cut to "read each surviving reviewer's file; write `<REVIEWER-DIFF>` once; dispatch in parallel with per-agent `<INPUT>`; stamp per recording.md", about 600 B. The sentinel classification moves to E-1. **Confidence:** high.
- `[R] SKILL.md:160-171 (~8.4 KB)`: per-reviewer transport shapes, guard placement, `&&`/`;` placement and segment-by-segment permission matching. **Evidence:** every reviewer file carries its own literal command (codex.md:44-46, agy.md:62, devin.md:42-44, copilot.md:26-28, crush.md:40-42, grok.md:122-124), and `permissions.md:7` carries the matching argument. **Coverage checked:** the "Do not re-propose" item is about collapsing the reviewer files' _commands_. This finding keeps those and removes only SKILL.md's re-description of them. **Action:** keep the shared contract: one call, `>` truncate, `$HOME` paths, a per-agent and per-run `<INPUT>`, and the input lock's exit 3. Delete the per-agent enumeration, about 5 KB. **Confidence:** med-high.
- `[R] SKILL.md:183, 187, 189 (~4.7 KB)`. **Evidence:** "Why a single shell call" (183) restates 162. The read-only posture paragraph (187) restates each reviewer file's posture section. The untrusted-config callout (189) restates 92 and is restated again at 382, 384 and 516. **Action:** delete 183 and 187. Make 189 the single home of the untrusted-config rule. **Confidence:** high.
- `[R] SKILL.md:109 (~2.5 of 3.6 KB)`: the probe paragraph. **Evidence:** it restates each reviewer's gate, including the grok telemetry rationale that is in `grok.md:13-27` and the devin entitlement note that is in `devin.md:11-13`. **Action:** keep one sentence ("probe-gated reviewers: run the gate in the reviewer file, skip on failure"). The table at 98-105 already names each probe. **Confidence:** high.
- `[H] SKILL.md:111-113 (~1.1 KB)`: the "Observed 2026-07-04" `timeout`/127 incident. **Action:** move it to a dated record. If E-1 lands, delete it, because a script runs the probe and no hand-wrapping happens. **Confidence:** high.
- `[H] SKILL.md:109` (grok sentence, ~400 B), `177` (~450 B) and `179` (the "62KB diff" anecdote). **Action:** delete. The reviewer files hold the history. **Confidence:** med.
- `[R] SKILL.md:126-144 (~2.1 KB)`: the rule-drift pre-flight. **Evidence:** the exit codes restate `scripts/coreview-rule-drift.py:42-45`, and the classification restates `commands/doctor.md` Check 7, which the prose itself says "owns" it. The `--plugin-root` explanation (126-133, ~700 B) exists only because the script reads the env var. **Action:** make `--plugin-root` default to `Path(__file__).resolve().parents[1]`. Here `__file__` _is_ the installed copy, because the script is invoked through `${CLAUDE_PLUGIN_ROOT}`, so this is not gotcha #1's case. Then delete 126-133 and shrink 135-144 to two lines. **Coverage checked:** `rg -n 'plugin-root' scripts/coreview-rule-drift.py` shows a default of `$CLAUDE_PLUGIN_ROOT` only. **Confidence:** med. Gotcha #1 deliberately defaults some scripts to cwd, but this script's subject is the plugin itself, not a consumer tree.
- `[R] SKILL.md:156-158 (~1.2 KB)`: the exit codes of `coreview-conventions.sh`. **Evidence:** they restate `scripts/coreview-conventions.sh:22-` ("Exit status:"). **Action:** keep the three reviewer-line strings and drop the explanations. **Confidence:** med.
- `[E] SKILL.md:44-54, 86, 88-94, 348, 374-382 (~7 KB)`: flag parsing and reviewer resolution. **Rules:** mutual exclusions (`--local`+`--remote`, `--local`+`--post`), cheap-single requires `--non-interactive`, any other reviewer-set value is an error, the built-in list (stated 7 times: 39, 92, 94, 189, 382, 516, and the table), gemini retired, a custom command is untrusted, `--allow-command` byte match, the absent/empty/entries config states, and the cheap-single order codex→agy. **Detection predicate:** fully deterministic over argv, the YAML and `command -v`. **Coverage checked:** `rg -l 'reviewer-set|cheap-single|local_reviewers' scripts commands/handlers/assets` matches only `test_pr_complexity.py` and `min-task-budget.sh`, neither of which resolves reviewers. **Latent defect:** the fenced blocks at 64-66 and 377-380 use `$(...)`, which step 2 (353) says the permission matcher rejects, and 379 has `||` control flow. Neither trips validate.py's fence rule. **Action:** add `scripts/coreview-resolve.py` (see section 3, #6). **Confidence:** high.
- `[E] SKILL.md:323-327, 425, 483, 293, 518`: the verdict roll-up. Any blocking decoration gives `blocking`, any findings give `pass with suggestions`, none gives `pass`. `--post` maps blocking to `REQUEST_CHANGES` and everything else to `APPROVE`. Stated 5 times. **Coverage checked:** `rg -n 'pass with suggestions' scripts/*.py` finds only `co-review-carry.py`, which _consumes_ the verdict and does not compute it. **Action:** add `--rollup` to an existing asset. `co-review-carry.py` already takes `--applied-blocking`, so a `co-review-evidence.py rollup < decorations.json` is about 20 lines. Keep one statement of the rule. **Confidence:** med. The decorations themselves are J, but the roll-up over them is not.
- `[E] SKILL.md:407-413 (~3.9 KB)`: the reconciler fallback contract. **Self-warning:** "a deliberate mirror of agents/co-review-reconciler.md: keep the two in sync". **Coverage checked:** `rg -ln 'co-review-reconciler' scripts test` returns nothing. **Action:** section 3, #5. **Confidence:** high.
- `[E] SKILL.md:459 (~600 B)`: "Never commit/push to the default branch". **Predicate:** the current branch equals `gh repo view --json defaultBranchRef`. **Coverage checked:** `rg -n 'default.?branch|main|master' scripts/pr-fix-guard.sh` finds only `--base` defaults and no refusal. **Action:** have `pr-fix-guard.sh check` exit 4 with `PRGUARD: state=default-branch` when the current branch is the default, then delete the bullet down to its `--non-interactive` clause. **Confidence:** med.
- `[E] SKILL.md:467 (~450 B)`: the upstream/remote push logic. It is deterministic, and could be a `pr-fix-guard.sh push` subcommand. **Confidence:** low-med, since it is small.
- `[E] SKILL.md:219, 505`: "a cwd-reset notice is a hard stop". **Predicate:** the Bash tool output contains `Shell cwd was reset to`. **Coverage checked:** `rg -ln 'cwd was reset' hooks scripts` returns nothing. The only `PostToolUse` hook in `hooks/hooks.json:110` is `ExitWorktree`. **Action:** a `PostToolUse` Bash hook that injects a stop message. **Confidence:** low. I could not confirm that the harness-appended notice reaches the hook's `tool_response`. Verify that before building it.
- `[E] SKILL.md:403`: the tree-state snapshot uses porcelain plus `git diff HEAD | shasum`. A one-call `coreview-tree-snapshot.sh` with a `compare` mode is S-sized. **Confidence:** low priority.
- `[J-verbose] SKILL.md:429 (~3.1 KB)`: the consult rules for medium items. It could be halved by deleting the post-push overturn mechanics (also at 456 and 477) and the fallback-subagent detail.
- `[J-verbose] SKILL.md:195-197 (~1.6 KB)`: the motivation for "why stand in the right tree". It belongs in `reaching-the-prs-branch.md` or dev_docs. Keep one sentence.
- `[J-verbose] SKILL.md:477 (~2 KB)`: one paragraph chaining the re-stamp, carry and shadow-lander calls. **Action:** reduce to three one-line pointers. The carry conditions are restated from `status.md:104-116` and `co-review-carry.py:12-24`, so that part is R.
- `[R] SKILL.md:464`: "Detection is by content diff… The fixture encodes this". It restates the header of `pr-fix-guard.sh:17`. **Action:** delete.

### references/

- `[E] complexity.md:67-75 (~800 B)`: "a failed `gh pr diff` reaches the script as an empty diff and scores 0/100… Treat `f=0` with `excluded=0`… as a failed run". This is a hand heuristic for a defect the prose itself documents. **Coverage checked:** `scripts/pr-complexity.py:429-500` reads stdin with no emptiness check. `coreview-reviewer-diff.py:34` already exits 3 on empty stdin. **Action:** section 3, #4. **Confidence:** high.
- `[R] complexity.md:37-52, 141-159, 21-24 (~2.4 KB)`. The output format, the `COMPLEXITY:` fields, config keys and flags restate the `pr-complexity.py` docstring (lines 2-85, "Output, on stdout"), which the prose itself calls "their one home" (line 52). **Action:** keep the three example lines and point at the script. **Confidence:** high.
- `[R] status.md:17-24, 98-116 (~2.2 KB)`. The owner-list semantics restate the scripts ("The scripts apply the list themselves", line 20). The carry conditions restate `co-review-carry.py:12-24`, and the prose says "the script decides" (105). **Action:** delete the restated conditions and keep how to compute the three counts it takes. **Confidence:** high.
- `[E] status.md:31-52 (~2 KB)`: success means ≥2 reviewers ran and no failure or timeout, with skipped-by-configuration not counted. It is deterministic over the dispositions in `run.json`. **Action:** `co-review-status.py --from-run <run.json>` derives the state. Delete the definition prose, keeping the skip/fail taxonomy in recording.md only. **Coverage checked:** I did not open `co-review-status.py`; its documented interface (status.md:72) takes `--state` from the caller. **Confidence:** med.
- `[E] status.md:129-142, stamping.md:77-86, recording.md:252-270, shadow-landing.md:54-61, status.md:118-124 (~3 KB total)`: exit code → reviewer-line token tables, five copies. **Predicate:** a fixed mapping. **Action:** each script prints a final `LINE: <token>` (for example `LINE: stamp ✅ created`), and the prose becomes "put the `LINE:` value on the reviewer line". **Confidence:** med-high.
- `[H] recording.md:88-110 (~1.6 KB)`: the PR #1050 / #1051 incident with timestamps. **Action:** move it to a dated record and keep the two rules at 112-120. **Confidence:** high.
- `[E] recording.md:201-203`: run_id minting (ts with `-` for `:` plus 4 hex) is deterministic. **Action:** `co-review-record.py --mint-run-id` prints `RUN_ID: … TS: …`. **Confidence:** med. It is small, but it runs every run and is used before step 5.
- `[R] recording.md:243-250, stamping.md:49-52, status.md:75-76, complexity.md:21-24, generated-files.md:26-27, shadow-landing.md:39-40, grok.md:85, 126, agy.md:70, devin.md:46 (~3 KB total)`: **ten copies** of "type the path as SKILL.md renders `${CLAUDE_PLUGIN_ROOT}`; it is not expanded here". **Action:** state it once in SKILL.md near the top ("paths in references/ and reviewers/ show `${CLAUDE_PLUGIN_ROOT}` literally; substitute `<this value>`") and delete the other nine. A validate.py rule could then fail any new copy: a FORBIDDEN_WORDING regex `not expanded in this file` scoped to `skills/co-review/{references,reviewers}/`. **Confidence:** high.
- `[R] stamping.md:64-73 (~650 B)`: edit-in-place and duplicate deletion restate `co-review-stamp.py`. **Action:** delete. **Confidence:** med.
- `[R] shadow-landing.md:42-50 (~700 B)`: the `--dry-run --if-policy` rationale belongs in the `land-pr-shadow.sh` header. **Confidence:** med.
- `[R] generated-files.md:38-44 (~550 B)`: the generated-file rule restates `coreview-reviewer-diff.py:9-12` and the pr-complexity header. `[H] 3-9 (~400 B)`: the #1714 token-count anecdote. **Action:** pointer, plus one sentence of motivation.
- `[J-verbose/move] reaching-the-prs-branch.md:7-22, 41-44 (~1.3 KB)`: the invariant reasoning ("If `unknown` ever becomes warn-and-continue, staleness must go back…") is a contributor note. Move it to dev_docs. If E-2 lands, the invariant is encoded in the script.
- `[H] permissions.md:31, 37-47 (~3.5 KB)`: the measurement methodology and tables (`claude -p --permission-mode default`, 2 of 2 runs per row). They are runtime-adjacent, since SKILL.md links here often. **Action:** move to a dated record and keep the outcome rules. **Confidence:** high.
- `[R] permissions.md:29 (~1.5 KB)` restates the script list in SKILL.md's `allowed-tools` frontmatter. `[R] permissions.md:57 (~1.4 KB)` restates every reviewer file's flag set. **Action:** pointers. **Confidence:** high.

### reviewers/ (literal commands kept, per "Do not re-propose")

- `[E] all six reviewer files`: the dispatch tail must equal the JSON allow-rule byte for byte. **Self-warnings:** codex.md:58, agy.md:76, devin.md:61, copilot.md:40, crush.md:103, grok.md:159, permissions.md:57. **Coverage checked:** `coreview-rule-drift.py` compares rule templates against the user's _settings_ (docstring lines 10-12). `test/coreview-conventions.bats:215` checks only the assembling `cat` prefix. `rg 'Review ONLY the rubric' scripts test` finds only a bats fixture. Nothing compares invocation and rule within a file. **A drift exists today:** `agy.md:74` shows `<AGY-POINTER>` with markdown backticks around `` `<INPUT>` ``, while the rule at `agy.md:85` has a bare `<INPUT>`. SKILL.md:179 says to "copy it from there byte-for-byte". Done literally, that gives a dispatch whose `-p "…"` contains a backtick command substitution. The command then matches no rule and runs `<INPUT>`'s path as a command. **Action:** section 3, #3. **Confidence:** high that the drift exists (checked with a Python comparison). Medium that agents copy the backticks.
- `[E] grok.md:95-97, crush.md:31`: the version gates. crush compares the whole line byte for byte; grok compares the second whitespace field against `1.0.34`. Both are hand-walked. `validate.py:804` checks crush's pin only against its own link, and no check covers grok's pin, which appears at grok.md:9 and 95. **Action:** fold into E-1.
- `[E] agy.md:92, devin.md:63, SKILL.md:146`: "if you change the probe command, update it in both places". `scripts/probe-coders.sh:69, 77` hold `agy models` and `devin auth status`. **Predicate:** each probe-rule string in a reviewer file occurs in `probe-coders.sh`. **Action:** about 10 lines in the E-3 check. **Confidence:** med.
- `[H] codex.md:11, 13-40 (~5 KB)`: the model-pin history (METR percentages, gpt-5.5's 404, the retracted `codex config get model`). The file itself says "this section is not an instruction to you" (line 19). **Action:** move to `dev_docs/decisions/<date>-codex-review-model-pin.md`. Keep about 3 lines: pinned to terra, never Sol, never unpinned, and `codex doctor` to check. **Confidence:** high.
- `[H] grok.md:9, 13-39, 89, 114, 140 (~7 KB)`: incident narrative, third-party citations and measurement anecdotes. **Action:** move to a dated record and keep the controls and one line of why. **Confidence:** high. Line 89's grep→script story is classic H.
- `[H] devin.md:23-31, 33-35, 38, 48 (~5 KB)`: the `--sandbox` bisect, the marketplace survey and the upgrade lineage. **Action:** same. **Confidence:** med, since the lines are sampled.
- `[H/J] crush.md:59-91 (~5 KB)`: the oversize and NO-INPUT diagnosis with the `prompt_len` table. It is a troubleshooting runbook loaded on every crush dispatch. **Action:** move to `reviewers/crush-diagnosis.md` (loaded only on a NO INPUT result) or to dev_docs. **Confidence:** med.
- `[H] agy.md:16-27, 34-47 (~3 KB)`: the stdin and read_file-gate discovery narrative. Keep the rules: no stdin, a file pointer, `--add-dir`, not `--dangerously-skip-permissions`. **Confidence:** med (sampled).
- `[R] every reviewer file's "Read the shared dispatch contract…" and "If X errors… never fatal" lines (~300 B × 6)`, and the "advisory-only, always reconciled" bullets, which restate SKILL.md:107. **Action:** delete. **Confidence:** high.

## 3. Top 5 conversion candidates (ranked: prior defect > determinism > call sites > hot path > size)

**1. Reviewer gate and output classifier: `scripts/coreview-reviewer-gate.py` (M, ~150 lines plus a test pair).**

- **Prior defects:** the `timeout`→127 false negative on two reviewers (SKILL.md:111, 2026-07-04), the codex partial read recorded as `failed` (#1051, recording.md:102), agy's spurious NO INPUT, and copilot's NO INPUT on `-p`.
- **Determinism and call sites:** deterministic, and called per reviewer per run.
- **Interface:**
  - `pre <agent>` runs the right gate itself (agy and devin rc, crush's whole-line version, grok's second field against a pinned constant plus `grok-telemetry-gate.py`) and prints `GATE: pass|skip reason=…`.
  - `classify <agent> --output <file>` prints `DISPOSITION: ran|failed reason=… [sentinel=missing]`. The predicates:
    - `REVIEW_COMPLETE: (PASS|FINDINGS)` as the last non-empty line gives `ran`.
    - A copilot auth or policy first line, devin's `/upgrade to access this model`, or `NO INPUT` gives `failed`.
    - No sentinel but at least one `file:line`-shaped line gives `ran sentinel=missing`.
    - Anything else gives `failed`.
- **Prose it deletes:** SKILL.md:109-113 and 146 (~5 KB) and the sentinel half of 384 and 185 (~1.5 KB); recording.md:219-228 (the disposition definitions move to the script header); status.md:41-52 (the skip/fail taxonomy); each reviewer's "Reading the result" and "Pre-flight gates" prose (crush.md:31, 50; grok.md:79-97, 136-145; copilot.md:9; devin.md:9-13). About 12 KB.
- **Side benefit:** the exact-match probe rules `Bash(crush --version)`, `Bash(grok --version)`, `Bash(agy models)` and `Bash(devin auth status)` go away, because the script is granted by `allowed-tools`. grok.md:149 already records this pattern for gate 1.
- **Constraint:** the script needs network for agy and devin, so it runs unsandboxed.

**2. Pre-flight decision table: `scripts/coreview-preflight.sh` (M, ~120 lines).**

- **Prior defect:** a warning the prose gives itself (SKILL.md:264 and 360): omitting `--ref HEAD` under `--local` "re-aborts the very detached-tree `--local` run". The invariant in reaching-the-prs-branch.md:21-22 also silently couples staleness to the `unknown` stop.
- **Determinism and call sites:** deterministic over (mode × verdict × `--non-interactive`). It is restated 3 times (sections 191-268, step 3, Non-interactive 284-287) plus Rules 504, and runs on every run.
- **Interface:** `--mode default|local|post [--non-interactive] --head <headRefName> --base <b> [--remote r]` calls `preflight-cwd.sh`, `preflight-freshness.sh` and `preflight-conflict.sh` (or `gh pr view --json mergeable,mergeStateStatus` under `--post`) with the mode-correct arguments. It prints one `PREFLIGHT: action=proceed|stop|route|hard-error reasons=… warn=…` line plus, on route, the `reach-pr-branch.sh` result.
- **Boundary:** the agent still calls `EnterWorktree` (tool-only) and re-runs.
- **Prose it deletes:** SKILL.md:205-217, 229-239, 255-267 (verdict lists, ~4 KB), 360 (~3.6 KB) and 284-287 (~2.9 KB). About 10 KB, keeping the motivation paragraphs (193-195, 245-247).

**3. Invocation, rule and pointer sync in `validate.py` (S, ~60 lines, modelled on the crush-asset block at validate.py:792).**

- **Prior defect:** seven self-warnings ("must match byte-for-byte; if you edit one, edit the other"), and **a live drift found by this predicate** (agy.md:74 vs 85, backticks).
- **Predicate,** per `reviewers/<agent>.md`:
  - Take the "no requests" invocation and cut it at the segment that starts with `<agent>` (after the last `&&`, `|` or `;`), stripping a trailing `2>&1`.
  - Substitute `<POINTER>` from SKILL.md:175 and `<AGY-POINTER>` from agy.md's blockquote with inline code unwrapped. Better still, require that blockquote to contain no backticks.
  - Assert the result equals a JSON-unescaped `"Bash(<agent> …)"` rule in the same file.
  - Assert the "with requests" bullet equals the "no requests" bullet plus exactly `"<REQUESTS>"`.
  - Assert the probe rules appear in `scripts/probe-coders.sh`.
  - Assert grok's provenance version equals its gate-2 pin.
- **Prose it deletes:** the seven "must match byte-for-byte… update both" sentences (~2.5 KB), shrinking each to "validate.py checks this".

**4. `pr-complexity.py` refuses empty input (S, ~6 lines plus one case in `scripts/test_pr_complexity.py`).**

- **Prior defect:** documented in complexity.md:67-75. A failed `gh pr diff` piped in scores `0 / 100 (small)`, and the agent is asked to detect that with an `f=0`/`excluded=0` heuristic.
- **Determinism and call sites:** deterministic, and runs on every run.
- **Predicate:** stdin, or `--diff-file`, is empty or whitespace-only, which gives exit 3 with `pr-complexity: empty diff on stdin`. This mirrors `coreview-reviewer-diff.py`'s exit 3 (its docstring line 34).
- **Prose it deletes:** complexity.md:67-72 (~600 B), keeping "non-zero exit → `Complexity: unavailable — <stderr>`".

**5. Reconciler contract mirror check (S, ~30 lines in `validate.py`).**

- **Prior defect:** a self-warning: "a deliberate mirror… keep the two in sync" (SKILL.md:407).
- **Determinism and call sites:** deterministic, with two copies.
- **Predicate:** every `-` bullet under SKILL.md step 8's "Ask the sub-agent to" list, except the `--post` one, occurs verbatim (whitespace-normalised) in `agents/co-review-reconciler.md`. Today the fix-judging paragraph is already identical in both (SKILL.md:412 vs agent:52).
- **Better alternative:** have `scripts/build-claude-ai-zips.sh` inline the agent body into the skill, and have the fallback path read `agents/co-review-reconciler.md`. That deletes SKILL.md:408-412 (~3.5 KB) outright. As a check alone, it deletes only the ~500 B self-warning.

**Runner-up (#6): `scripts/coreview-resolve.py`** for flags, config dir and reviewer resolution (M, ~150 lines). It deletes about 7 KB, including two fenced `$(...)` blocks that contradict SKILL.md:353's own matcher rule. It ranks below #5 only because its prior-defect evidence is weaker (the gemini retirement note and that contradiction).

Also worth doing: have the scripts print a `LINE:` reviewer-line token (deletes ~3 KB across five reference files), and collapse the ten `${CLAUDE_PLUGIN_ROOT}`-not-expanded copies into one (~3 KB).

## 4. Totals (estimates)

| Bucket                            | Bytes (approx.) | Main sources                                                                                                     |
| --------------------------------- | --------------: | ---------------------------------------------------------------------------------------------------------------- |
| R, deletable                      |          ~60 KB | SKILL.md in-file restatements (~35 KB), references restating scripts (~13 KB), reviewer-file dupes (~12 KB)      |
| H, movable to dated records       |          ~40 KB | reviewer files (~30 KB), permissions.md (~3.5 KB), recording.md (~1.6 KB), SKILL.md (~2 KB)                      |
| **R + H total**                   |     **~100 KB** | about 33% of the 303 KB area. About 45 KB of it is in the every-run files (SKILL.md plus the PR-mode references) |
| E, prose deleted once checks land |          ~35 KB | overlaps R. The top 5 alone delete about 28 KB                                                                   |
| J-verbose, shrinkable             |          ~12 KB | SKILL.md:429, 195-197, 477, 421, 401-405; reaching-the-prs-branch.md reasoning                                   |

The H estimate for agy, devin, copilot and crush is the least certain,
because those files were sampled with long lines cut.
