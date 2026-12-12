# Duplicate search per handler

Test 2 of `vet-new-work` asks whether the spotted work is already tracked. Search
the tracker the resolved handler names, and open PRs on every handler, since a
PR in flight may already do the work. `<repo>` is what
`task-config-resolve.py repo` prints (exit `4`: relay its stderr and hold the
item). Read the other scope values (`<linear.team>`, `<jira.site>`,
`<jira.project>`) with `task-config-resolve.py get --key <section>.<key>`;
`commands/task-config.md` → "Resolving the handler" documents its exits. Any
non-zero exit for a key the handler's query needs (1 means unset) leaves test 2
unanswered: hold the item.

Each search is read-only. Use two or three distinctive terms from the item, and
try a second phrasing before calling an item untracked: tracker search matches
words, not meaning. For a candidate match, read the issue, PR or task file and
its discussion before deciding whether it already covers what you saw.

| Handler    | Tracker search                                                                                                                                                                                                                                                                                                                                      | Call conventions                                                               |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `gh-issue` | `gh issue list --repo <repo> --state open --search "<terms>" --json number,title,url`.                                                                                                                                                                                                                                                              | `${CLAUDE_PLUGIN_ROOT}/commands/handlers/gh-issue.md` step 1 (auth preflight)  |
| `linear`   | `<linear-mcp>__list_issues` with `team: <linear.team>`, `query: "<terms>"`, `includeArchived: false`. Treat completed and canceled results as tracked only if they landed the same change.                                                                                                                                                          | `${CLAUDE_PLUGIN_ROOT}/commands/handlers/linear-common.md` (prefix, preflight) |
| `jira`     | `<atlassian-mcp>__searchJiraIssuesUsingJql` with `cloudId: <jira.site>`, `jql: project = "<jira.project>" AND statusCategory != Done AND text ~ "<terms>"`, `fields: ["summary", "status"]`, `maxResults: 20`. On the `twg` backend, use its mapped command.                                                                                        | `${CLAUDE_PLUGIN_ROOT}/commands/handlers/jira.md` step 1, and `jira-twg.md`    |
| `repo-pr`  | Grep `dev_docs/tasks/` for the terms in task titles and bodies, skipping `_archive/`; treat a `status: done` file as tracked only if it landed the same change. Then run `gh pr list --state open --label task-add --search "<terms>"` for task files in flight that have not reached `main`; skip the `gh pr list` when the repo is not on GitHub. | `${CLAUDE_PLUGIN_ROOT}/commands/handlers/repo-pr.md`                           |
| any        | Open PRs: `gh pr list --state open --search "<terms>" --json number,title,url`. Skip it when the repo is not on GitHub.                                                                                                                                                                                                                             | —                                                                              |

A search that fails (auth, network, a missing MCP) leaves test 2 unanswered. The
item cannot pass on an unanswered test: list it as `Held for your call: <item> — <the error>`,
rather than filing a possible duplicate.
