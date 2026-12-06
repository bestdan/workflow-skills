---
description: Re-optimize an existing tracker backlog — across a project, initiative, or team — by reconciling prose dependencies against native relations, surfacing hidden cross-project blockers, detecting cycles/stale links/priority inversions and overlap, then applying the approved fixes. Supports the linear and gh-issue handlers; jira is planned; repo-pr is unsupported (re-optimize the plan files directly).
allowed-tools: Bash(git *), Bash(cat *), Bash(python3 *), Bash(gh *), Glob, Read, AskUserQuestion, mcp__linear__list_teams, mcp__linear__list_projects, mcp__linear__list_initiatives, mcp__linear__list_issues, mcp__linear__get_issue, mcp__linear__list_workflow_states, mcp__linear__save_issue, mcp__claude_ai_Linear__list_teams, mcp__claude_ai_Linear__list_projects, mcp__claude_ai_Linear__list_initiatives, mcp__claude_ai_Linear__list_issues, mcp__claude_ai_Linear__get_issue, mcp__claude_ai_Linear__list_workflow_states, mcp__claude_ai_Linear__save_issue
argument-hint: "[project|initiative|team] [name]"
---

# Re-optimize Tasks

Take an **existing tracker backlog** and re-optimize its dependency graph and
ordering. This is the **inverse of `/push-plan`**: push-plan turns a vetted local
plan into a fresh, topologically-ordered set of tracker issues; this command
audits a backlog that has already drifted — issues added at different times, by
different runs, across projects that were each well-ordered internally but never
ordered against each other, with dependencies that live in description prose
rather than native relations.

It is **propose-then-apply**: every analysis is read-only, the findings are
presented for review, and nothing is mutated until you approve it per group.

This command is a thin dispatcher. It implements the `linear` and `gh-issue`
handlers; each one's analysis + apply logic lives in its handler file under
`${CLAUDE_PLUGIN_ROOT}/commands/handlers/` (`linear-reoptimize.md`,
`gh-issue-reoptimize.md`). `jira` re-optimize is a planned follow-up (see the
capability matrix in `commands/task-config.md`); until it lands, that handler
stops with a "planned" message rather than running a half-wired flow.

## 1. Resolve the handler

Resolve it as `commands/task-config.md` → "Resolving the handler" describes (if the path does not resolve, Glob `**/handlers/assets/task-config-resolve.py`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" handler --verb reoptimize
```

Exit `3` or `4` → relay its stderr and stop.

- `handler: linear` → follow the `read:` file (§Linear below names the steps;
  that file has the detail).
- `handler: gh-issue` → follow the `read:` file. Dimensions 1–2 read and write
  the **native `blocked_by` edge** — the same one `/push-plan` draws and
  `/do-tasks` reads; the `Blocked by:` body footer is a human-readable echo of
  an edge that exists, never a substitute for one.
- `handler: jira` → **planned, not yet implemented.** **stop** with:
  "`/reoptimize-tasks` supports the `linear` and `gh-issue` handlers today;
  `jira` re-optimize is a planned follow-up. For now, re-order in your tracker
  directly."
- `handler: repo-pr` → **stop** with:
  `repo-pr handler: tasks live as local plan files, not a tracker graph — re-optimize the plan directly, or /push-plan first to get a tracker to re-optimize.`

## 2. Resolve the scope

The scope is the set of issues to load into the graph. Resolve it from
`$ARGUMENTS` (`[project|initiative|team] [name]`); if the kind or name is missing,
ask via `AskUserQuestion` (header: "Scope").

- **project** — the named/selected project's issues.
- **initiative** — expand to the initiative's projects (`list_initiatives` with
  `includeProjects`, or `list_projects(initiative=…)`) and **union** their
  issues. This is the scope that exposes cross-project drift, so prefer it when
  the user's concern is "ordering across projects."
- **team** — every issue in the team.

Run the handler's preflight to resolve the team id (Linear: `linear-common.md`;
gh-issue: `gh auth status` + repo resolution, and note gh-issue has no
initiative-level grouping — see `gh-issue-reoptimize.md` §Load).
Match a typed name case-insensitively against the real projects/initiatives; on
no match, push back and re-ask rather than guessing.

## 3. Run the analysis (read-only)

Hand the resolved scope to the handler's **§Analysis**. It returns structured
findings across the four dimensions (repair blocking chains, hidden cross-project
deps, re-order/re-prioritize, duplicates/overlap). No mutation happens here.

## 4. Present the report

Print the findings grouped by dimension, each with the **evidence quoted** (the
prose phrase or `<issue>` mention, the conflicting native relation, the inverted
priorities) and the **proposed mutation**. Mark inferred/semantic findings as
**lower-confidence** so the user vets them. Include the recommended topological
execution order.

## 5. Apply (gated)

Group the proposed mutations by kind (add blocker links, remove stale links, fix
priority inversions, mark duplicates) and confirm each group via
`AskUserQuestion`. Apply **only** approved mutations through the handler's
§Apply. **Hard rules** (carried from the task-loop handlers): never change a
workflow **state**, never mutate a `completed`/`canceled` issue, never auto-merge
a duplicate. Cycles are reported, never auto-resolved. Print a final summary of
what was applied and what was skipped.
