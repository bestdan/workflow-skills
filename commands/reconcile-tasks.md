---
description: Bounded, schedulable reconciler that fixes issues sitting in the wrong state against a fixed, enumerated rule table (linear repairs PR-versus-column drift; gh-issue audits the label invariants) — composes with /loop and /schedule
allowed-tools: Bash(git *), Bash(gh *), Bash(cat *), Bash(python3 *), Glob, Grep, Read, mcp__claude_ai_Linear__get_issue, mcp__claude_ai_Linear__list_issues, mcp__claude_ai_Linear__list_workflow_states, mcp__claude_ai_Linear__save_issue, mcp__claude_ai_Linear__save_comment, mcp__claude_ai_Linear__list_teams, mcp__claude_ai_Linear__list_projects, mcp__linear__get_issue, mcp__linear__list_issues, mcp__linear__list_workflow_states, mcp__linear__save_issue, mcp__linear__save_comment, mcp__linear__list_teams, mcp__linear__list_projects, Agent, mcp__claude_ai_Linear__list_issue_labels, mcp__claude_ai_Linear__create_issue_label, mcp__claude_ai_Linear__list_comments, mcp__linear__list_issue_labels, mcp__linear__create_issue_label, mcp__linear__list_comments
argument-hint: "[--apply] [--all] [--project <id|name>]"
---

# Reconcile Tasks

`/sweep-for-complete` catches one specific drift: a started-type issue whose
own linked PR merged. `/reconcile-tasks` is the **bounded reconciler** built on
top of it — it fixes issues sitting in the **wrong** state against a fixed,
enumerated rule table, not open-ended "fix whatever looks off" judgment.

**Each handler's table is its own**, because the two trackers drift in different
places. The rows below are the **`linear`** table; the `gh-issue` table is four
rows auditing the label invariants and lives in
`${CLAUDE_PLUGIN_ROOT}/commands/handlers/gh-issue-reconcile.md`. What both tables share is the
doctrine: a closed rule set, and no rule that retires live work on an ambiguous
read.

For `linear`, **v1 enforces exactly two rows**, both promote/complete-only:

1. Linked PR **merged**, issue still in a **started**-type state → **Done**
   (delegated to the `/sweep-for-complete` flow, whose started-type scope this
   row inherits — a merged PR on a non-started issue is reported as an
   anomaly, not acted on).
2. **Open** PR, issue in a **non-started** column (Backlog/Todo) → **In
   Review**.

Both rules only ever move an issue **forward** — toward review or toward
done. Neither ever demotes an issue back to an earlier column. A mistaken read
under this doctrine can at worst leave an issue ahead of where it should be,
never retire live work it shouldn't have touched.

This command is deliberately **safe to schedule**. It defaults to a dry run
and composes with `/loop` (e.g. `/loop 15m /reconcile-tasks --apply`) or
`/schedule` without any new scheduling machinery of its own — the cadence
lives in whichever of those two wraps it.

## Arguments

All three flags pass through to whichever handler file runs. What each one
scopes is that handler's business — the descriptions below are `linear`'s, with
the `gh-issue` reading named alongside.

- **`--apply`** — actually apply the rules' corrections. Without it, the
  command only prints the candidate table and changes nothing (dry-run is the
  default posture, mirroring `/archive-tasks` and `/sweep-for-complete`). For
  `gh-issue` this repairs its **rows 1 and 4 only**; its other two rows are
  flag-only and write nothing at any flag combination.
- **`--all`** — widen scope to the whole team instead of the default (the
  configured projects + project-less Unassigned issues). See the handler
  file's "Preflight + scope" for exactly what this changes. For `gh-issue`
  there is no team: `--all` drops the configured-label scope and audits every
  issue in the repo.
- **`--project <id|name>`** — narrow scope to exactly one project (configured
  or a live/unconfigured one). Mutually exclusive with `--all`. The **default**
  (neither flag) is bounded to your configured `linear.projects` plus issues
  with no project at all — it does **not** include every other project's
  in-flight work on the team; that requires `--all` or a specific `--project`.
  **`gh-issue` does not support this flag** — it has no project dimension yet.
  It says so rather than silently scoping by nothing, and **paired with
  `--apply` it stops**: a request to narrow must not come back as a write
  outside the narrowing.

## 1. Resolve the handler

Resolve it as `commands/task-config.md` → "Resolving the handler" describes (if the path does not resolve, Glob `**/handlers/assets/task-config-resolve.py`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" handler --verb reconcile
```

Exit `3` or `4` → relay its stderr and stop. For `linear` and `gh-issue`, read
and follow the `read:` file, passing `--apply`, `--all`, and `--project`
through.

- `handler: linear` → the file resolves scope, applies row 1 via the
  `/sweep-for-complete` flow, applies row 2 by finding open-PR issues stuck in
  a non-started column, and folds both into one combined report.
- `handler: repo-pr` → **UNSUPPORTED.** Print: "unsupported for
  handler repo-pr — a merged PR **is** the done signal for repo-pr; there is
  no separate tracker state to reconcile. `/reconcile-tasks` has nothing to
  do."
- `handler: gh-issue` → the file audits the `labels.yml` label invariants
  instead of the Linear rows: GitHub closes the issue on merge via
  `Closes #<n>` and the open PR **is** the review state, so PR-versus-column
  drift cannot occur.
- `handler: jira` → **UNSUPPORTED.** Print: "unsupported for handler jira —
  Jira's completion path is its GitHub integration or **smart commits**
  (`<issue-key> #done` / `#comment` in a commit/PR) transitioning the issue
  natively on merge. `/reconcile-tasks` has nothing to add here; configure the
  integration or smart commits if that transition isn't firing."

## 2. Report

The handler file owns its report format, but every outcome fits this
skeleton:

- **Unsupported handler** — the one-line pointer above, nothing mutated.
- **Dry-run (default)** — the scope line, the candidate table grouped by
  rule, plus the left/skipped lines and an explicit "nothing changed
  (dry-run)". `linear` groups by correction (`→ Done` rows, `→ In Review`
  rows), each with its driving PR; `gh-issue` groups by invariant, with no PR
  involved.
- **Applied (`--apply`)** — the same scope line and table, now with each
  row's outcome, plus the per-rule counts the handler's "Report" step
  defines.
