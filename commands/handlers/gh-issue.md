---
description: Handler procedure read by its dispatching command; not run directly.
disable-model-invocation: true
user-invocable: false
---

# Handler: gh-issue

Creates a GitHub Issue via the `gh` CLI. Runs in the **foreground in the current session** — one API call, no git plumbing, no remote/subagent/local cascade.

Config block in `dev_docs/tasks/.task-config.yml`:

```yaml
handler: gh-issue
gh-issue:
  repo: owner/name # optional; defaults to the current repo
  labels: [follow-up] # optional; each is created if missing
  assignees: [] # optional GitHub usernames
  remote_batch: false # optional, DEFAULT false (unlike linear.remote_batch, which
  # defaults true). true → /do-tasks --all dispatches one cloud session per issue.
  # Leave it false unless the dispatched environment BOTH installs this plugin some
  # other way AND gives the session a working gh credential. Probed 2026-09-05: a cloud
  # session installed nothing from a committed .claude/settings.json, and its gh 403'd
  # on reads as well as writes. See
  # dev_docs/research/2026-09-05-cloud-session-plugin-and-proxy.md and
  # commands/do-tasks.md §4 "gh-issue batch".
  max_estimate: 3 # optional — upper bound /do-tasks gates an issue's `est:` label against
  # AT CLAIM. Same key name, same Fibonacci scale, same default (3) and — since v2.59 —
  # the same lifecycle point as `linear.max_estimate` (see commands/handlers/linear-common.md
  # "Config block"). It used to differ: this handler gated at promote and demoted the card,
  # which is the divergence bestdan/workflow-skills#746 named. commands/handlers/task-fill.md
  # "Where the estimate gate lives" owns the rule for both handlers.
  # An oversized issue stays `status:2_ready` and is passed over at selection, not demoted.
  # Override it for one run with `max-estimate=<n>` (commands/task-config.md
  # "Run-scoped overrides") rather than editing this file.
  # gh-issue has no per-project list, so there is no per-scope override — this one value
  # covers the repo.
```

## Steps

1. **Preflight auth.** Run `gh auth status 2>&1`. If it fails:
   - If the error mentions TLS/x509/certificate, it is likely the sandbox blocking keychain access — tell the user to re-run outside sandbox mode.
   - Otherwise report the auth failure.
   - Either way, **stop**. Do not silently fall back to `repo-pr` — the destination was chosen deliberately.

2. **Build the issue body.** Take the drafted task's `body` and append a source footer (omit lines whose value is empty):

   ```
   ---
   Source branch: <source_branch>
   Source PR: #<source_pr>
   Blocked by task: <is_blocked_by>
   ```

   Write it to a temp file to avoid shell-quoting problems with multi-line markdown.

   > When the caller supplies `is_blocked_by` as **issue references** rather than
   > task slugs — e.g. `/push-plan` translates blockers to `#142`, `#143` after
   > creating them in dependency order — render this line as
   > `Blocked by: #142, #143` instead of `Blocked by task: …`, so the footer is a
   > real cross-issue link. It is a **human-readable echo** of the native
   > `blocked_by` edge `/push-plan` §5.5 draws, never a substitute for it —
   > `/list-tasks` and `/do-tasks` read the native edge, not the footer, and so
   > does `/reoptimize-tasks` (`gh-issue-reoptimize.md`), which creates and
   > removes edges and reconciles this footer against them.

3. **Ensure labels exist.** For each label in `gh-issue.labels`:

   ```bash
   gh label create "<label>" --repo "<repo>" 2>/dev/null   # no-op if it already exists
   ```

   (Omit `--repo` when no `gh-issue.repo` is configured, matching step 4 — labels must be created in the same repo the issue lands in.)

4. **Create the issue.** Map the drafted task: `--title` ← `title`, body ← step 2, `--label`/`--assignee` ← config, `--repo` ← `gh-issue.repo` if set.

   ```bash
   gh issue create \
     --repo "<repo>" \
     --title "<title>" \
     --label "<label>" --label "<label2>" \
     --assignee "<assignee>" --assignee "<assignee2>" \
     --body-file "<path-to-body>"
   ```

   (Omit `--repo` to use the current repo; omit `--label`/`--assignee` flags that have no configured values.)

   Then stamp the new issue's initial state. Take `<n>` from the trailing path segment of the URL `gh issue create` printed, and `<repo>` from `python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" repo` (if `$CLAUDE_PLUGIN_ROOT` is unset, Glob `**/handlers/assets/task-config-resolve.py`; exit `4` → report its stderr and stop):

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-backfill.py" \
     encode --human-set [--priority <priority>] [--estimate <size>]
   ```

   Then write the pair plus whatever names `encode` printed, as a separate call:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-state.py" \
     --repo "<repo>" --issue <n> \
     --labels "status:0_untriaged,auto:human-review-needed[,<encode's output>]" --apply
   ```

   `encode` turns the drafted task's `priority` and `size` into its `prio:`/`est:` labels, so a vetted value lands on the issue instead of being backfilled over by `/promote-tasks` later. Pass each flag only when the drafted task carries that field. A missing field adds no label, and the promoter backfills it as usual. `--human-set` is what lets a drafted `urgent` through as `prio:0`: the never-auto-set-`urgent` rule is about the promoter guessing, and a drafted task's priority is a person's call (`commands/handlers/task-fill.md`).

   Keep the two calls separate: gluing them with `$(…)` both trips the permission matcher and hides a failed `encode` behind the write's success. If `encode` exits non-zero (a refusal, a missing helper, a vocabulary that won't load), stamp the pair alone and name the dropped fields and `encode`'s stderr in the step-5 report, because the issue already exists. A `# …` note on stderr with exit `0` is a deliberate unset (priority `none`, or a size over the ladder's top); name that dropped value in the report too.

   If `$CLAUDE_PLUGIN_ROOT` is unset and a path doesn't resolve, Glob `**/handlers/assets/<name>.py`. The write replaces the whole label set but carries forward everything outside the four managed namespaces, so the configured `gh-issue.labels` (`follow-up` and friends) survive it — see `commands/handlers/assets/labels.yml` for the vocabulary and its invariants.

   **The pair is the point.** `status:` says where the work is; `auto:` says whether automation may take it. They are independent axes, and a fresh issue is neither scored nor automation's to touch, so it gets a rung on each. That is what keeps an unscored issue _visibly_ unscored: it renders in `new`, it is exactly what `/promote-tasks` selects, and it appears in no automation queue. One conflated label could not say both, so it would have to default the issue into one of those queues by omission.

5. **Return the URL.** `gh issue create` prints the new issue URL to stdout — capture it and return it as this handler's artifact URL for `/add-task` step 8.

This handler does **not** create any `dev_docs/tasks/*.md` file, branch, or PR.

## List

Invoked from `/list-tasks` when `handler: gh-issue` is configured. Read-only — one board query through the trust gate, no edits, no claims. Renders the repo's issues as the same vertical-section kanban the file-based path uses, so `$ARGUMENTS` and the layout match `commands/list-tasks.md` step 4.

> **Coverage note.** `gh-issue` supports capture (`/add-task`), list (this section), **promote** (`/promote-tasks` → `commands/handlers/gh-issue-promote.md`, which scores an issue to `status:2_ready` + `auto:eligible` or `status:1_needs_refinement` + `auto:human-review-needed`), and single **do** (`/do-tasks` → `commands/handlers/gh-issue-claim.md`, which claims an issue — an atomic `<branch_prefix>task-<n>` ref-creation lock plus the `@me` + `status:3_started` board marker — then opens a draft PR and swaps to the needs-review rung at hand-off). So issues now move `new → needs_refinement`/`ready → in_progress → needs_review` through these commands, and reach `done` when the PR merges via `Closes #<n>` — with `/complete-task` → `commands/handlers/gh-issue-complete.md` as the explicit fallback when that auto-close doesn't fire. Batch `/do-tasks --all` is supported **on opt-in** (`gh-issue.remote_batch: true`, off by default — see the config block above) — one dispatched remote session per dependency-ready issue, bounded by the WIP limit (`commands/do-tasks.md` §4 "gh-issue batch").

**The vocabulary lives in `commands/handlers/assets/labels.yml`** — four namespaces (`status:`, `auto:`, `prio:`, `est:`) and the invariants that govern them. Read the names from there; never hardcode one. Two of those invariants decide how this section reads a board: an **open** issue carries exactly one `status:` and exactly one `auto:` rung, and a **closed** issue carries neither while keeping its `prio:`/`est:`. `status:` and `auto:` answer different questions — where the work is, versus whether automation may take it — so listing reads `status:` for the section and ignores `auto:` entirely.

1. **Preflight auth.** Run `gh auth status 2>&1`. If it fails, use the same handling as the create flow's step 1 (TLS/x509 → sandbox keychain hint; otherwise report the auth failure) and **stop** — do not fall back to another handler.

2. **Query issues through the trust gate.** Never run `gh issue list` with `title` yourself: on a public repo anyone can open an issue, and its title would reach your context. The helper runs the list and prints a title only when the author is trusted (the rule is `dev_docs/gh_issue_task_loop.md` §6):

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-trust.py" \
     --repo "<repo>" --board --label "<label>" --label "<label2>" --limit 50
   ```

   - `--repo` is required: `<repo>` is what `python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" repo` prints (if `$CLAUDE_PLUGIN_ROOT` is unset, Glob `**/handlers/assets/task-config-resolve.py`; exit `4` → report its stderr and stop).
   - Pass one `--label` per entry in `gh-issue.labels` (AND filter) so the board shows only the issues this loop files. Omit `--label` entirely when no labels are configured.
   - It lists `--state all`, so closed issues populate the `done` section.
   - Each row under `issues` carries `number`, `labels`, `assignees`, `state`, `createdAt`, `author`, `association` and `trusted`, plus `title` when `trusted` is true. A non-zero exit means the read failed: report it and stop, rather than rendering a partial board.

3. **Group into kanban sections.** Map each issue into a row and classify with the shared helper, `commands/handlers/assets/kanban-classify.py`, rather than hand-walking the section table:

   | Row field   | Source                                                                                                                                      |
   | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
   | `id`        | `#<number>`                                                                                                                                 |
   | `category`  | `closed` when `state == "closed"`; else the `status:<value>` label's `<value>` (e.g. `2_ready`); else `""` (no `status:` label, open issue) |
   | `labels`    | label names on the issue — **including** a `blocked` entry folded in per the dependency check below                                         |
   | `priority`  | the `prio:<0-3>` label's `<n>` (int), or `null` when absent                                                                                 |
   | `sort_date` | `createdAt`                                                                                                                                 |

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/kanban-classify.py" --tracker gh-issue
   ```

   (If `$CLAUDE_PLUGIN_ROOT` is unset and the path doesn't resolve, Glob `**/handlers/assets/kanban-classify.py`.) The helper's header carries the fixed render order and the canonical precedence sentence (`blocked > needs_review > in_progress > ready > needs_refinement`) — link there rather than restating it, matching the Linear and jira handlers.

   Select the `done` category's (`closed`) rows down to the 10 most recent by `createdAt` before building rows — the helper classifies and ranks whatever it's given, so this selection cap runs before the call, not after.

   **Blocked has two independent sources; report both in that one section.**
   - **The `blocked` label** is a manual override, and stays the only way to mark an issue blocked by something outside GitHub. It sits outside the four managed namespaces, so `gh-issue-state.py` carries it forward through every state write instead of dropping it — a human's override survives a promote or a claim.
   - **An open dependency** comes from GitHub's native dependency graph, not from a label. Read it per issue at `repos/<repo>/issues/<n>/dependencies/blocked_by`; the issue is dependency-blocked when any entry is still `open`.

     **Check dependencies for `status:2_ready` issues only** — one `gh api` GET each, and readiness is the only claim an open blocker contradicts. No other section asserts anything about dependencies, so spending a call on all 50 buys nothing. `commands/handlers/assets/gh-issue-ready.py` already runs exactly this pass and splits the ready issues into ready and blocked; run it rather than re-deriving the loop:

     ```bash
     python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-ready.py" \
       --repo "<repo>" --json [--label "<label>" --label "<label2>"]
     ```

     Pass one `--label` per entry in `gh-issue.labels`, the same filters step 2 used. Without them the helper draws its own 50-issue window over the **whole** repo, so an in-scope issue can fall outside it and get no verdict at all — and a missing verdict is indistinguishable from a ready one, which the intersection below cannot detect.

     If `$CLAUDE_PLUGIN_ROOT` is unset and the path doesn't resolve, Glob `**/handlers/assets/gh-issue-ready.py`. `<repo>` is the one step 2 resolved. **Intersect its output with the issue numbers step 2 returned**, then for each of those it reports as blocked, add `blocked` to that issue's `labels` row field (annotated with the open blockers it names) before calling the helper. The helper queries the whole repo, while step 2 may be narrowed by `gh-issue.labels` (which defaults to `[follow-up]`), so applying its verdicts unfiltered would put a card on the board that this board never listed.

4. **Render** the helper's `sections` in the fixed render order stated in its header, using the same `## <section> (N)` header, single-line bullet, and `---` separator layout as `commands/list-tasks.md` step 4 (don't re-specify it). Card line:

   ```
   - [p1] #142 Fix broken import (est 3) — assignee dan
   ```

   Field mapping (vs. the `repo-pr` card line, which uses slug + frontmatter):

   | Field       | Source                                                                                                                                                       |
   | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
   | Priority    | the `prio:<0-3>` label if present, rendered `[p<n>]`; otherwise `[—]`, sorted last in the tier                                                               |
   | Identifier  | `#<number>`                                                                                                                                                  |
   | Title       | the row's `title`; for an untrusted row (no `title`), `(untrusted: @<author>, <association>)` — never look the title up another way                          |
   | Estimate    | the `est:<n>` label if present, rendered `(est <n>)` after the title; omit the parenthetical when the issue carries none                                     |
   | Assignee    | first `assignees[].login` (omit `— assignee …` when unassigned)                                                                                              |
   | Annotations | `blocked` when the label is present, and `waiting on #<n>[, #<m>]` for a dependency-blocked issue — comma-separated and appended after the assignee with `—` |

   The helper already sorted each section (priority `prio:0` first through `prio:3`, none last, then `createdAt` oldest first) — render its order as-is.

5. **Summary line.** Same shape as the file-based path:

   ```
   8 issues (1 new, 1 needs_refinement, 2 ready, 1 in_progress, 0 blocked, 2 needs_review, 1 done)
   ```

6. **Filter argument.** If `$ARGUMENTS` is a section name (`new|needs_refinement|ready|in_progress|blocked|needs_review|done|all`), render only that section. Default: every non-empty section.

7. **Empty board.** If the query returns no issues, report `No tasks found in <repo>.` (or `… in this repo.` when `gh-issue.repo` is unset) rather than erroring.
