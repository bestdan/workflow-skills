---
description: Configure where /add-task delivers tasks (repo PR, GitHub issue, Jira, or Linear)
allowed-tools: Bash(git *), Bash(gh *), Bash(cat *), Bash(mkdir *), Bash(python3 *), Read, Write, Glob, AskUserQuestion, mcp__claude_ai_Atlassian__getAccessibleAtlassianResources, mcp__claude_ai_Atlassian__getVisibleJiraProjects, mcp__claude_ai_Atlassian__searchJiraIssuesUsingJql, mcp__atlassian__getAccessibleAtlassianResources, mcp__atlassian__getVisibleJiraProjects, mcp__atlassian__searchJiraIssuesUsingJql, mcp__claude_ai_Linear__list_teams, mcp__claude_ai_Linear__list_projects, mcp__linear__list_teams, mcp__linear__list_projects, Bash(twg *), Bash("${CLAUDE_PLUGIN_ROOT}/scripts/work-tmp.sh")
argument-hint: [repo-pr | gh-issue | jira | linear]
---

# Task Config

Set up the destination handler for `/add-task` in this repo. Writes `dev_docs/tasks/.task-config.yml`, which `/add-task` reads to decide where a captured task lands. For every handler **except `repo-pr`**, treat this as **local** config: the setup step below adds `dev_docs/tasks/` to the repo's local git exclude (`.git/info/exclude`) so it stays out of `git status` and accidental commits, and each person configures their own destination.

> **Why `repo-pr` is excepted.** The `repo-pr` handler commits task markdown into `dev_docs/tasks/` (via `git add dev_docs/tasks/<slug>.md`) — that's how the loop shares work. Adding `dev_docs/tasks/` to the local exclude would make `git add` of a new task file fail without `-f`, so the setup step **skips the exclude entirely when the handler is `repo-pr`** and the config is meant to be committed and shared. The exclude applies only to the external-tracker handlers (`gh-issue`, `jira`, `linear`), where nothing under `dev_docs/tasks/` is committed.

This command is a thin dispatcher. The per-handler setup logic (preflight checks, prompts, config block shape) lives in `${CLAUDE_PLUGIN_ROOT}/commands/handlers/<handler>-config.md`. The runtime delivery logic for each handler lives in `${CLAUDE_PLUGIN_ROOT}/commands/handlers/<handler>.md`.

## Handler capability matrix

Handler feature parity is jagged — `linear` supports every verb in the table but `/sweep-stale-claims` (gh-issue only), `repo-pr` supports all but `reoptimize`, and the CLI-backed `gh-issue`/`jira` are thinner still (`gh-issue` less so since it gained native reoptimize). This table is the **single source of truth** for which verbs each handler supports; step 5 reads it to warn the user about what they're opting out of. Keep it in sync as handlers gain verbs (see "Adding a handler" in `CONTRIBUTING.md`).

| Verb (command)                             | `repo-pr` | `gh-issue` | `jira`  | `linear` |
| ------------------------------------------ | --------- | ---------- | ------- | -------- |
| capture (`/add-task`)                      | yes       | yes        | yes     | yes      |
| list (`/list-tasks`)                       | yes       | yes        | yes     | yes      |
| promote (`/promote-tasks`)                 | yes       | yes        | yes     | yes      |
| ↳ backfills priority/estimate              | both      | both       | neither | both     |
| ↳ backfill-only (any rung)                 | no        | yes        | no      | no       |
| ↳ dependents only (`after=`)               | yes       | yes        | no      | yes      |
| do — single (`/do-tasks`)                  | yes       | yes        | yes     | yes      |
| process — batch (`/do-tasks --all`)        | yes       | opt        | no      | yes      |
| archive (`/archive-tasks`)                 | yes       | hygiene    | opt     | yes      |
| reoptimize (`/reoptimize-tasks`)           | no        | yes        | no      | yes      |
| reconcile (`/reconcile-tasks`)             | no        | audit      | no      | yes      |
| garden (`/garden-backlog`)                 | no        | no         | yes     | no       |
| sweep stale claims (`/sweep-stale-claims`) | no        | yes        | no      | no       |
| sweep for complete (`/sweep-for-complete`) | n/a       | n/a        | yes     | yes      |
| auto-pilot (`/auto-pilot`)                 | plan      | yes        | no      | yes      |

`auto-pilot` on `repo-pr` is **`plan`**: its source is a `/plan-with-docs` directory (`dev_docs/tasks/<name>_plan/`) rather than the whole task list.

`linear` is the most complete handler — it supports every verb in the table but the gh-issue-only `/sweep-stale-claims`, including batch process and reoptimize. `repo-pr` supports all but `reoptimize` (its tasks are local plan files — reoptimize those directly). `gh-issue` batch process is **`opt`** — the machinery is there (one dispatched cloud session per dependency-ready issue, blockers read off GitHub's native `blocked_by` graph), but it is **off by default**: this handler's label writes run a plugin script, and a cloud session does **not** install this plugin from a committed `.claude/settings.json` — probed 2026-09-05, `dev_docs/research/2026-09-05-cloud-session-plugin-and-proxy.md`. Installing the plugin is necessary but not sufficient: every phase of this handler shells out to `gh`, and the probed session's `gh` credential failed on reads as well as writes. A repo whose cloud environment installs the plugin some other way **and** whose sessions have a working `gh` credential sets `gh-issue.remote_batch: true`; otherwise `--all` degrades to a single foreground claim. `jira` adds list, promote, and single `do` but **not** batch process. `/sweep-for-complete` is **`n/a`** on `repo-pr` and `gh-issue` rather than `no`: a merged PR already is the done signal there (`repo-pr`), or closes the issue natively through `Closes #<n>` (`gh-issue`), so there is nothing to sweep. On `jira` it runs over `acli` or the Atlassian MCP (`jira.backend`, `${CLAUDE_PLUGIN_ROOT}/commands/handlers/jira-config.md`). The one sub-row is the promoter's priority/estimate **backfill**, defined once in `${CLAUDE_PLUGIN_ROOT}/commands/handlers/task-fill.md`: three handlers fill both fields, and `jira` fills **neither** — it has no estimate field at all, and its priority scheme names are site-configured, so the shared symbolic vocabulary has no encoding for it yet. That gap is the reason the row is here rather than folded into `promote: yes`. The second sub-row is `/promote-tasks backfill-only`, which fills those same two fields on a card the promoter has **already scored** and writes nothing else — no transition, no `auto:` change. Only `gh-issue` implements it: promotion is one-way and one-time, so a card scored before backfill existed is otherwise unreachable, and on `repo-pr` that card is a local file a human can edit directly. The third sub-row is `/promote-tasks after=<ids>`, which scores only the un-scored dependents of the given ids, the re-check a completion runs. `repo-pr`, `gh-issue` and `linear` implement it; `jira` does not, because it holds only on manual flags, which a completion does not clear. `/complete-task` runs that mode after its completion, `/sweep-for-complete` once per batch (linear), and `/deliver-task` for the task it delivers (on `repo-pr`, on the task branch before co-review; on `gh-issue` and `linear`, after the lander merges and the completion is applied or already complete), so this row is also where they re-check dependents. All four handlers' promote also forecasts each candidate's merge tier and confirms a `human` one's Intent (`skills/task/references/intent-confirmation.md`), so that step has no row of its own. Unsupported verbs aren't broken — the work just lives in the external tracker (your Jira board, `gh issue list`, Linear) instead of through these commands.

**Archive** (`/archive-tasks`) retires terminal-state work past an age threshold; support is jagged: `repo-pr` moves stale `done` files to `dev_docs/tasks/_archive/`; `linear` is the load-bearing case (native team auto-archive plus a GraphQL `issueArchive` backstop) because Linear's free plan caps a workspace at **250 non-archived issues of any state** — completing or cancelling one does not free a slot, only archiving does; `gh-issue` is **hygiene only** (GitHub has no cap and no true archive — it just labels long-closed issues `archived`); `jira` transitions terminal issues to a configured `archive_status` where the project has one and is otherwise an **opt-in no-op** (native archival is Jira Premium). See each handler's `*-archive.md`.

`reoptimize` (`/reoptimize-tasks`) is the exception that runs _against_ the tracker graph rather than the local files. **`linear`** applies relation edits, priority, and duplicates natively. **`gh-issue`** applies dependency edits natively too: it reads, creates and removes the same `blocked_by` edge `/push-plan` draws and `/do-tasks` reads, and detects cycles over that real graph. The `Blocked by:` body footer is a human-readable echo of an edge that exists, never a substitute for one. `Related:` and `duplicateOf` have no native counterpart on GitHub and stay prose. `jira` re-optimize is a planned follow-up, and `repo-pr` is `no` because its tasks are local plan files — re-optimize those directly (or `/push-plan` to a tracker first).

`garden` (`/garden-backlog`) tends an existing tracker backlog ticket by ticket. Its core is handler-agnostic and needs one `<handler>-garden.md` per tracker; `jira` is the one handler shipped, `${CLAUDE_PLUGIN_ROOT}/commands/handlers/jira-garden.md`. Every other handler stops as not yet implemented.

`reconcile` (`/reconcile-tasks`) fixes issues sitting in the wrong state against a **closed** rule table, and the two supporting handlers reconcile different things. **`linear`** repairs drift between an issue's column and its PR — the four rows in `${CLAUDE_PLUGIN_ROOT}/commands/handlers/linear-reconcile.md`. **`gh-issue`** is `audit`: on GitHub the open PR **is** the review state and a merge closes the issue natively, so that drift cannot occur; what can drift is the label state model, which the web UI can edit by hand. Its four rows check the `labels.yml` invariants, and two of them write — row 1 and row 4 (see `${CLAUDE_PLUGIN_ROOT}/commands/handlers/gh-issue-reconcile.md`). `repo-pr` is `no` because a merged PR **is** its done signal, and `jira` is `no` because its GitHub integration or smart commits transition the issue natively.

`/do-tasks` is the single execute verb across handlers: executes a single task by default, `--all` / `-n N` for batch dispatch on `repo-pr` and `linear` (each dispatches one remote session per dependency-ready task or issue, bounded by the WIP limit), and on `gh-issue` **when the repo opts in** (`gh-issue.remote_batch: true`) — absent or `false`, `gh-issue` `--all` degrades to a single foreground claim in the current session. On `jira` it claims and executes one issue in the current session.

## Steps

### 1. Show current config

```bash
cat "$(git rev-parse --show-toplevel)/dev_docs/tasks/.task-config.yml" 2>/dev/null
```

If it exists, show the user what's currently configured so they see what they're changing. If not, say there's no config yet (so `/add-task` currently defaults to `repo-pr`).

### 2. Choose the handler

If `$ARGUMENTS` names a handler (`repo-pr`, `gh-issue`, `jira`, or `linear`), use it. Otherwise ask via `AskUserQuestion` (header: "Destination") which one they want:

- **`repo-pr`** (recommended, first) — commit the task as a markdown file via PR (the default; works with `/do-tasks` and `/list-tasks`)
- **`gh-issue`** — create a GitHub Issue
- **`jira`** — create a Jira work item under an epic
- **`linear`** — create a Linear issue under a team (optionally attached to a project)

### 3. Dispatch to the per-handler setup file

Read `${CLAUDE_PLUGIN_ROOT}/commands/handlers/<handler>-config.md` and follow it. The handler-config file:

- Runs all prerequisite checks (auth, MCP connectivity) and stops with guidance on failure — **do not fall back to writing a config that can't deliver**.
- Prompts for any handler-specific fields, validating values against the source of truth (real projects, real epics, etc.) rather than accepting free-text.
- Returns the config block to be written.

If the per-handler file dispatches to `mcp-setup-offer.md` (the shared MCP install subroutine for `jira` and `linear`), follow that and stop — the user needs to restart Claude Code before the new tools are available, and there's nothing to retry inline.

If that path does not exist (the plugin root was not substituted), find the file with **Glob** (`**/commands/handlers/<handler>-config.md`) and Read the result.

### 4. Write the config

Ensure the directory exists and write the file:

```bash
mkdir -p "$(git rev-parse --show-toplevel)/dev_docs/tasks"
```

Then, **unless the chosen handler is `repo-pr`**, keep the directory out of git by adding it to the repo's local exclude (`.git/info/exclude` is per-clone and never committed). The `git check-ignore` guard makes this idempotent — safe to re-run without duplicating the entry. **For `repo-pr`, do not run this** — it commits task files under `dev_docs/tasks/` (see the note at the top):

```bash
# skip for repo-pr
git check-ignore -q dev_docs/tasks/ || echo 'dev_docs/tasks/' >> "$(git rev-parse --git-dir)/info/exclude"
```

Write the config block returned by the per-handler file to `dev_docs/tasks/.task-config.yml`. Examples of the shape each handler returns:

```yaml
# repo-pr
handler: repo-pr
# archive_after: 30          # optional, top-level — default /archive-tasks age threshold (days)
```

```yaml
# gh-issue
handler: gh-issue
gh-issue:
  repo: owner/name
  labels: [follow-up]
  assignees: []
  # branch_prefix: bestdan/   # optional — prepended to the /do-tasks claim branch, which is `<branch_prefix>task-<issue number>`; must end in `/` (the claim parser reads the segment after the last `/`), empty by default, giving `task-142`
  # stale_claim_hours: 24    # optional — age past which `gh-issue-claim.py stale-claims --hours` treats a PR-less, commit-less claim as dead; default 24
# archive_after: 30          # optional, top-level — default /archive-tasks age threshold (days)
```

```yaml
# jira
handler: jira
jira:
  site: mycompany.atlassian.net
  project: PLAT
  issue_type: Task
  default_epic: PLAT-100
  labels: []
  # additional_fields: {}    # optional — extra createJiraIssue fields (Team, components, custom fields)
  # ready_status: Selected for Development # optional — where a complete, unblocked issue lands at capture
  # archive_status: Archived # optional — terminal-category status /archive-tasks transitions to
  # backend: auto           # optional — auto | twg | acli | mcp; auto prefers twg (see jira-config.md → "Backend")
# archive_after: 30          # optional, top-level — default /archive-tasks age threshold (days)
# garden:                    # optional, top-level, any handler — read by /garden-backlog
#   importance_overlay: docs/importance-overlay.md # absolute, $HOME/…, ~/… or repo-relative
#   importance_writes: true  # let /garden-backlog apply write importance (default off)
```

```yaml
# linear
handler: linear
wip_limit: 3 # top-level — per-project default each linear.projects entry inherits unless overridden
linear:
  team: Platform # team NAME (as shown in Linear) or UUID id — never the team key like "PLAT"
  default_priority: 3
  projects: # replaces scalar default_project; absent/empty → whole team
    - id: ebbc284b-0000-0000-0000-000000000000 # required id/UUID; optional per-entry wip_limit/max_estimate
# Full schema — per-entry overrides, linear.global_wip_limit, linear.api_key_ref —
# in linear-common.md ("Config block" + "Resolve configured projects").
# archive_after: 30          # optional, top-level — default /archive-tasks age threshold (days)
```

**`archive_after`** is a top-level key (sibling of `wip_limit`), shared by every handler: the default age threshold `/archive-tasks` uses when `--older-than` is omitted. With neither set, an `/archive-tasks` **sweep** refuses to mutate (dry-run-only) to avoid a surprise bulk archive — `/archive-tasks --issues <refs>` needs no threshold, since the named list is its own bound. The per-handler archive keys (`jira.archive_status`, `linear.api_key_ref`) are documented in each handler's `*-config.md`. (`repo-pr` has no archive key — it parks files in the fixed `dev_docs/tasks/_archive/`.)

**`review_queue_limit`** is a top-level key (default `8`), shared by every handler: how many open, non-draft PRs waiting on the owner (tier `human`, or `unknown` when it could not be computed) the repo may hold before `/do-tasks` and `/auto-pilot` stop claiming. `wip_limit` counts this caller's own in-flight tasks, while this counts the owner's whole review queue, whoever opened each PR. `scripts/review-queue.py --limit` defines the count (the same PRs its review-queue issue lists), and claiming stops when it is over the limit.

**`garden.importance_overlay`** is an optional top-level `garden:` mapping key, shared by every handler and written nested, as in the jira block above (`garden:` with `importance_overlay:` under it): a path to a markdown overlay that names the repo's own critical harms and examples for the importance rubric. `/garden-backlog` reads it after the generic `skills/task/references/importance.md`, whose **Repo overlay** section says what an overlay may hold, and stops if the key is set and does not name a file. The path may be absolute, start with `$HOME` or `~`, or be relative to the repo root; `${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/garden-overlay.py` resolves it for both readers. Unset, the generic rubric is used alone. `/doctor` Check 1d reports the path it resolved, and warns when that is not a file.

**`garden.importance_writes`** is an optional boolean under the same `garden:` mapping, default off. `true` lets `/garden-backlog apply` write importance verdicts to the tracker's priority field; off, the report shows them and proposes no write. Importance lands in a field the PM and EM use to trade work off, so turning it on is the repo owner's call. A human-set priority is never overwritten either way.

Omit optional keys the user didn't set (the per-handler file already handles this in what it returns).

### Local override (`.task-config.local.yml`)

Alongside the committed `.task-config.yml`, commands also read an **optional, gitignored** `dev_docs/tasks/.task-config.local.yml`. It uses the **same schema** and is **deep-merged over** the committed file. The merge is **recursive for mappings**: a local `linear:` block that sets only `api_key_ref` overlays that one leaf and **preserves** the committed `linear.team`/`linear.projects` — you do not restate the rest of `linear:`. At each leaf the local value wins; scalars and lists are replaced wholesale; keys absent from the local file are kept. Every command that reads the task config reads this **merged view** — `.task-config.yml` overlaid with `.task-config.local.yml`.

> **Two keys are the exception: `linear.api_key` and `linear.api_key_resolver`.** They are read from the **raw `.task-config.local.yml` leaf**, never from the merged view, and are **refused** — reported, not silently dropped — if they appear in the committed file. One is a raw full-account token and the other names a program to run, so neither may come from a checkout you don't control. Everything else, including `api_key_ref`, uses the merged view as described above. See `dev_docs/auth_key_access.md` → "Provenance".

Its purpose is **personal, machine-specific, or secret** keys that must not be committed — chiefly `linear.api_key_ref` (a pointer to a full-account Linear bearer token), plus the local-only `linear.api_key_resolver` and `linear.api_key`. Put those there, not in the shared `.task-config.yml`. It is never written by `/task-config`'s setup flow (which only writes the committed file); the user maintains it by hand. When `handler: linear` and the repo excludes `dev_docs/tasks/` entirely (the non-`repo-pr` default), `api_key_ref` can live in either file since neither is committed — but the local override is the canonical home so the shared file stays portable. Ensure `.task-config.local.yml` is git-ignored:

```bash
git check-ignore -q dev_docs/tasks/.task-config.local.yml || echo 'dev_docs/tasks/.task-config.local.yml' >> "$(git rev-parse --git-dir)/info/exclude"
```

### Resolving the handler (merged view)

Every command or skill that dispatches on `handler:` resolves it with one helper, which reads the **merged view** (so a local override of `handler:` is honored) and looks for each file in the current checkout and then in the main checkout (a linked worktree usually holds neither, since both are untracked):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" handler --verb <verb>
```

If `$CLAUDE_PLUGIN_ROOT` is unset and the path doesn't resolve, Glob `**/handlers/assets/task-config-resolve.py`. It prints `handler: <name>` (a missing or empty value is the default `repo-pr`), `source: <path or default>`, and one `read: <absolute path>` line per handler file the verb reads for that handler, in order. Read and follow those files. No `read:` line means the command handles that handler itself, as its own dispatch list says. Exit `3` is an unknown `handler:` value: relay the stderr message and stop. Exit `4` is a config file it could not read, or a value in YAML it does not parse: report the stderr and stop. A command with no per-handler files omits `--verb`.

To read one other key from the merged view, use `task-config-resolve.py get --key <key>` or `--key <section>.<key>`: it prints the value and exits `0`, exits `1` when the key is unset, `2` on a malformed `--key`, and `4` as above.

### Run-scoped overrides

There is a **third and highest-precedence layer**: a `key=value` token in the
command's own arguments, which applies to that one run and is written nowhere.

```
/do-tasks max-estimate=8 wip-limit=5
```

Precedence, lowest to highest: **committed config → `.task-config.local.yml` →
per-project override → run-scoped token.**

**The token overrides the _resolved effective_ cap, not a config layer.** That
distinction is load-bearing on `linear`, where a per-project `wip_limit` /
`max_estimate` (`linear-common.md` → "Resolve configured projects") is applied
_after_ the handler default: a token that merely replaced the handler default
would be silently beaten by any project carrying its own value, which is the
common case. Apply the token last, to every scope, after all inheritance has
resolved — so `max-estimate=8` means 8 for each scope in the run, whatever each
one's configured value was.

**Why this layer exists.** Without it, changing a bound to get past it means
editing committed config — which in a protected-branch repo means a branch, a
PR, a review and a merge, to change one integer for one command. That cost is
paid at exactly the moment someone is trying to get work done, and it is paid in
a currency (a permanent config change) far larger than the need (this run).
Measured 2026-09-20: clearing five wrongly-demoted cards on `bestdan/dotfiles`
required opening a config PR and waiting for it to merge before the command
could be re-run.

**Rules.**

- **The allowlist is closed, and it is this table.** "Bounds and caps, and the
  like" is not a rule a runtime can apply — a model asked whether
  `global-wip-limit` or `active-issue-quota` is supported has to guess, and a
  guess in either direction is a silent wrong answer. Every overridable key is
  named here, with the config key it resolves to and the commands that read it.
  A token outside this table is **refused by name**, whether it is a typo or a
  real config key nobody wired up — never silently dropped, because a dropped
  override reads as a bound that did not apply. A command's own documented
  argument of the same shape is not an override and is matched first:
  `/promote-tasks after=<ids>` is one.

  | Token                | Resolves to                    | Read by                                        |
  | -------------------- | ------------------------------ | ---------------------------------------------- |
  | `max-estimate`       | `<handler>.max_estimate`       | `/do-tasks` (claim-time gate)                  |
  | `wip-limit`          | top-level `wip_limit`          | `/do-tasks` (pre-claim gate)                   |
  | `review-queue-limit` | top-level `review_queue_limit` | `/do-tasks`, `/auto-pilot` (review-queue gate) |

  Two things the table says that prose kept getting wrong. `wip_limit` is a
  **top-level** key shared across handlers, not `<handler>.wip_limit`
  (`linear-common.md` → "Config block"; `gh-issue-claim.md` reads it there too) —
  so a token written against the nested path would resolve to nothing. And
  `max-estimate` is **not read by `/promote-tasks`**: since the gate moved to
  claim time (`${CLAUDE_PLUGIN_ROOT}/commands/handlers/task-fill.md` → "Where the estimate gate
  lives"), no promoter path consumes it, so passing it there is refused rather
  than accepted and quietly ignored.

- **Report what was overridden, and to what**, in the run report — an override
  nobody can see in the output is indistinguishable from a bug.
- **It works unattended, deliberately.** A dispatched or scheduled run can carry
  one in its own prompt, which is how an `/auto-pilot` run raises a bound
  without a config change. This is not a hole in `attendedness.md`: that file
  governs whether an _unanswered prompt_ may be treated as consent, and a token
  is an explicit instruction, not an inferred one. What it must never become is
  a default — a run with no token gets the configured bound.

### 5. Confirm

Tell the user:

- Which handler is now configured and where the file lives.
- **The handler's supported and unsupported verbs**, read from the capability matrix above. Name them explicitly so the user knows what they've opted into. For example:
  - `repo-pr`: "`repo-pr` runs the full loop: /add-task, /list-tasks, /promote-tasks, /do-tasks, /archive-tasks (moves stale done files to dev_docs/tasks/_archive/)."
  - `jira`: "`jira` supports: /add-task (lands a complete, unblocked task in `ready_status` when that key is set — otherwise it stays in the project's initial status), /list-tasks, /promote-tasks (uses `ready_status`/`refinement_status` if set, else prompts; unlike the other three handlers it backfills neither priority nor estimate — Jira has no estimate field, and its priority scheme is site-configured), /do-tasks (single — needs `ready_status` set), /archive-tasks (only when `archive_status` is set — native Jira archival is Premium), /sweep-for-complete (completes your in-progress issues whose own PR merged, for boards where Jira's GitHub integration does not; over acli or the Atlassian MCP). Not supported: batch /do-tasks --all. You can still manage these in Jira directly."
  - `gh-issue`: "`gh-issue` supports: /add-task, /list-tasks, /promote-tasks (including `/promote-tasks backfill-only`, the one handler that can fill priority/estimate on an already-scored issue without moving it between rungs), /do-tasks (single; batch /do-tasks --all is opt-in via `gh-issue.remote_batch: true`, and leave it off unless your cloud environment installs this plugin itself and gives sessions a working gh credential — probed 2026-09-05, a committed .claude/settings.json did not install the plugin, and the session's gh was uncredentialed on reads as well as writes), /archive-tasks (hygiene only — GitHub has no issue cap; it just labels long-closed issues), /sweep-stale-claims (releases claims a dead session stranded). You can still manage these in GitHub directly."
  - `linear`: "`linear` supports: /add-task, /list-tasks, /promote-tasks, /do-tasks (single and batch /do-tasks --all — one remote session per dependency-ready issue, bounded by the WIP limit), /archive-tasks (native auto-archive + a GraphQL backstop to stay under Linear's non-archived-issue cap). You can still manage issues in Linear directly."
- **For `repo-pr`:** that the config (and the task files under `dev_docs/tasks/`) are meant to be **committed and shared** — no exclude was added — so they should commit `.task-config.yml` for teammates to pick up the same destination.
- **For `gh-issue` / `jira` / `linear`:** that `dev_docs/tasks/` was added to the repo's local git exclude, so the config stays local and out of `git status` (rerun the guarded `git check-ignore … || echo …` command above on any other clone). If they instead want teammates to share this destination, they can **commit** `.task-config.yml` rather than excluding it.
- They can now run `/add-task`, or re-run `/task-config` to switch handlers.
