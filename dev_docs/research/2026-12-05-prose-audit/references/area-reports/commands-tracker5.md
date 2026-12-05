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
