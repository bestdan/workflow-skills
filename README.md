# workflow-skills

[![CI](https://github.com/bestdan/workflow-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/bestdan/workflow-skills/actions/workflows/ci.yml)

A Claude Code plugin bundling Daniel's general engineering workflow skills: collaborative PR review, durable multi-step planning, auditable quantitative analysis pipelines with independent fact-checking, and a repo-native task loop for capturing and processing follow-up work.

## Install

```sh
/plugin marketplace add bestdan/workflow-skills
/plugin install workflow-skills@workflow-skills
```

## What's in the box

22 skills, 26 commands, and 3 subagents, organized into eight workflows. Each
entry links to its own doc — that's where the flags, edge cases, and handler
support live.

### PR review

| Skill                                              | Trigger                                                               | What it does                                                                                                                                                                                                                                                            |
| -------------------------------------------------- | --------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [**co-review**](skills/co-review/SKILL.md)         | `/co-review [PR# \| --local \| --remote \| --post] [--base <branch>]` | Review a PR yourself, pull in other local agents (codex, agy, copilot, crush, grok, and a `the-book` standards subagent) as extra reviewers, reconcile everything against existing GitHub comments, auto-fix the high-confidence items, and surface the judgment calls. |
| [**co-review-stats**](commands/co-review-stats.md) | `/co-review-stats [--since <date>] [--repo <owner/name>]`             | Print the per-reviewer quality table from the co-review ledger, verbatim. Human-run only: the one reader of the ledger, so scores never reach a review.                                                                                                                 |
| [**revert-landing**](commands/revert-landing.md)   | `/revert-landing <pr> [--repo <owner/name>] [--reason <text>]`        | Open a `fix: revert #<pr> (<title>)` PR of a merged PR's squash commit, so the undo of a bad landing ships in the next release, and check its diff mirrors the original's.                                                                                              |
| [**local-review**](skills/local-review/SKILL.md)   | "let me look over these changes", "open the diff so I can comment"    | Open a GitHub-style split-diff UI on localhost so _you_ read an agent's changes and leave inline line comments; the feedback is written to a file the agent acts on. Local-only — nothing touches GitHub unless you flag a comment for it.                              |

**Run local-review by hand** (no agent needed): the server is a plain script —
alias it once and review any patch:

```bash
# ~/.zshrc — a function, not an alias: the cache keeps one directory per
# installed plugin version, so pick the newest deterministically instead of
# letting a glob expand to several paths.
local-review() {
  python3 "$(ls -d "$HOME"/.claude/plugins/cache/workflow-skills/workflow-skills/*/scripts/local-review/server.py | sort -V | tail -1)" "$@"
}

cd my-worktree
local-review --git main       # committed diff of my-branch vs main
local-review --git uncommitted  # live diff of uncommitted worktree edits
```

Open the printed `Review UI:` URL. `--git uncommitted` re-reads the worktree
live, so further edits show up via the Refresh button; `--git <ref>` and
`--git <A>...<B>` diff commit-to-commit, so Refresh only picks up new content
when the refs themselves move (a new commit, a rebase), not a worktree edit.
For a patch file instead, pass `--diff-file PATCH --title "<label>"` (a
static snapshot; `--title` names the change in the header, otherwise the
patch path is shown).

With no configured reviewer list, unattended and read-only co-review rounds
select `codex` and `agy`. Add `copilot`, `crush` or `grok` to `local_reviewers` in
`dev_docs/co-review/.co-review.yml` to use them.

**Approve the reviewer commands once.** co-review hands each local reviewer a
fixed input file (on stdin for codex, crush and copilot, through `--prompt-file` for grok, or named by path in agy's pointer), so the command
string never changes and you can approve each reviewer with an exact-match,
read-only rule instead of a broad wildcard. The skill's **Permissions** section
has the exact JSON — merge it into `permissions.allow` in
`~/.claude/settings.json` or the repo's `.claude/settings.json`.

### Planning

| Skill                                                | Trigger                                                                                            | What it does                                                                                                                                     |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| [**plan-with-docs**](skills/plan-with-docs/SKILL.md) | `/plan-with-docs`, or after approving a plan in plan mode                                          | Write a multi-step plan as one markdown file per PR-sized task under `dev_docs/tasks/<name>_plan/`, then refine it through clarifying questions. |
| [**research-spike**](skills/research-spike/SKILL.md) | filing/answering a question, registering an obligation, promoting a decision, checking convergence | Run a research spike through an **obligation ledger**, so a converging question count can't hide a climbing count of deferred work.              |

### Task loop

Capture follow-up work with full context during development, then process it
automatically. The [`task`](skills/task/SKILL.md) skill auto-triggers on
deferred-work language and carries the file format, capture workflow, and
handler abstraction; the commands below do the work.

Where tasks land is configured per repo — `repo-pr` (markdown PR, default),
`gh-issue`, `jira`, or `linear`. **Handler support is jagged**, and
[`commands/task-config.md`](commands/task-config.md) holds the authoritative
capability matrix.

| Command                                                       | Trigger                                                                                                            | What it does                                                                                                                                   |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| [**`/add-task`**](commands/add-task.md)                       | `/add-task [description]`                                                                                          | Capture follow-up work and deliver it via the configured handler.                                                                              |
| [**`/do-tasks`**](commands/do-tasks.md)                       | `/do-tasks [slug \| --all \| -n N] [--remote\|--local]`                                                            | The single execute verb — turn dependency-ready tasks into PRs, one in-session or N dispatched, bounded by `wip_limit`.                        |
| [**`/list-tasks`**](commands/list-tasks.md)                   | `/list-tasks [status]`                                                                                             | Table of all tasks with status, priority, size, blockers, tags, and expiry.                                                                    |
| [**`/promote-tasks`**](commands/promote-tasks.md)             | `/promote-tasks [dry-run \| apply]`                                                                                | Score `new` tasks against the confidence check and promote them to `ready` or `needs_refinement`.                                              |
| [**`/push-plan`**](commands/push-plan.md)                     | `/push-plan <name> [--ready-only]`                                                                                 | Push a vetted local plan to the tracker in dependency order, recording ids back so re-runs don't duplicate.                                    |
| [**`/reoptimize-tasks`**](commands/reoptimize-tasks.md)       | `/reoptimize-tasks [project \| initiative \| team] [name]`                                                         | The inverse of `/push-plan` — reconcile prose dependencies against native relations and fix cycles, stale links, and overlap.                  |
| [**`/garden-backlog`**](commands/garden-backlog.md)           | `/garden-backlog <epic> [--wide] [dry-run] [--limit N] \| apply <report>`                                          | Judge each backlog ticket's validity, quality, size, importance and status; apply only approved writes. **jira**.                              |
| [**`/task-config`**](commands/task-config.md)                 | `/task-config [handler]`                                                                                           | Choose the handler and verify its prerequisites (writes `dev_docs/tasks/.task-config.yml`).                                                    |
| [**`/complete-task`**](commands/complete-task.md)             | `/complete-task <identifier> [--dry-run]`                                                                          | Transition one identified work item to its tracker's completed state, then re-check its dependents. All four handlers.                         |
| [**`/archive-tasks`**](commands/archive-tasks.md)             | `/archive-tasks [--older-than <N>d] [--issues <refs>] [--all] [dry-run]`                                           | Retire terminal-state work past an age threshold. A sweep refuses to mutate without a threshold.                                               |
| [**`/sweep-for-complete`**](commands/sweep-for-complete.md)   | `/sweep-for-complete [--apply] [--all] [--project <id\|name>]`                                                     | Find started-state issues whose linked PR merged and complete exactly those. **linear and jira**.                                              |
| [**`/reconcile-tasks`**](commands/reconcile-tasks.md)         | `/reconcile-tasks [--apply] [--all] [--project <id\|name>]`                                                        | Fix issues sitting in the wrong state, against a fixed rule table. **linear** and **gh-issue**, each with its own table.                       |
| [**`/sweep-stale-claims`**](commands/sweep-stale-claims.md)   | `/sweep-stale-claims [--apply] [--hours <n>]`                                                                      | Release claims a dead session stranded (no open PR, no pushed commits, past a threshold) back to ready. **gh-issue-only**.                     |
| [**`/find-false-closures`**](commands/find-false-closures.md) | `/find-false-closures [--apply] [--project <uuid>] [--repo <owner/name>]`                                          | Detect completed issues no merged PR owns (the bare-id over-close bug) and restore them. **linear-only**.                                      |
| [**`/sweep-for-archive`**](commands/sweep-for-archive.md)     | `/sweep-for-archive [--since 24h] [--apply] [...]`                                                                 | Close-out sweep: verify the window's closures, complete what merged, archive exactly what was proved delivered. **linear-only**.               |
| [**`/doctor`**](commands/doctor.md)                           | `/doctor [--fix]`                                                                                                  | Diagnose the setup — config, prerequisites, legacy dirs, schema drift, allow-rules, worktree config — as `PASS`/`WARN`/`FAIL`.                 |
| [**break-down-task**](skills/break-down-task/SKILL.md)        | a task is too big for one PR, or "split / slice / break down this task"                                            | Find the natural shear points in an over-sized task and replace it with PR-sized components chained by `is_blocked_by`.                        |
| [**vet-new-work**](skills/vet-new-work/SKILL.md)              | an agent spots extra work, or before a PR or merge ask (needs the trigger line in your `AGENTS.md`; see the skill) | Vet spotted work (worth doing, already tracked, worth its cost), file survivors a second agent agrees on, and list every drop with its reason. |

`/sweep-for-complete`, `/reconcile-tasks`, `/find-false-closures`, and
`/sweep-for-archive` are dry-run-by-default and safe to schedule via `/loop` or
`/schedule`. `/sweep-stale-claims` is too, but on `/loop` only: a cloud routine
cannot delete the refs it releases.

### Coder orchestration

| Skill                                                                   | Trigger                                                                           | What it does                                                                                                                                                                                |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [**orchestrate-coders**](skills/orchestrate-coders/SKILL.md)            | `/orchestrate-coders <task> [--coder <backend>[:<model>]]... [-n N]`              | Turn the session into an orchestrator that writes no feature code: decompose into PR-sized packets, dispatch each to a coder backend in an isolated worktree, verify every diff, integrate. |
| [**orchestrate-threads**](skills/orchestrate-threads/SKILL.md)          | "be the quarterback for this project", or "coordinate these threads and PRs"      | Run a body of work across many threads, one per PR or question: keep the order and open questions, notice anything stuck, and never edit, review or merge. T3 Code or plain Claude Code.    |
| [**select-coder**](skills/select-coder/SKILL.md)                        | `/select-coder <task> [--refresh] [-n N]`, or "which model should implement this" | Probe which backends are actually available, profile the task, and return N ranked `<backend>:<model>` specs with effort, speed and rationale.                                              |
| [**assess-task**](skills/assess-task/SKILL.md)                          | `/assess-task <task>`, or "how hard / mechanical is this task"                    | Profile what a task demands — complexity, creativity, scope, autonomy, cost sensitivity, verification criticality. Never picks a model.                                                     |
| [**`/refresh-coder-comparison`**](commands/refresh-coder-comparison.md) | `/refresh-coder-comparison [backend \| model]`, or a stale matrix cache date      | Re-research the capability matrix — benchmarks, pricing, model rosters, vendor terms — and write it back into `select-coder/matrix.md`.                                                     |

### Autonomous execution

| Skill                                            | Trigger                                                             | What it does                                                                                                                                                                                                                       |
| ------------------------------------------------ | ------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [**deliver-task**](skills/deliver-task/SKILL.md) | `/deliver-task <slug \| id> [--base <branch>] [--questions <path>]` | One task, all the way: claim → implement via a routed worker in an isolated worktree → verify → PR → co-review (non-interactive when unattended) → hand off at `needs_review`, then land it if `auto`-tier and `AGENT_LAND` is on. |
| [**auto-pilot**](skills/auto-pilot/SKILL.md)     | `/auto-pilot <linear-project \| plan-dir>` _(in progress)_          | Advance a whole task graph unattended — a thin orchestrator walking the graph via `/deliver-task`, with crash-resumable state. See [the design notes](dev_docs/auto-pilot.md).                                                     |

### Auditable analysis

| Skill                                                            | Trigger                                                               | What it does                                                                                                                                           |
| ---------------------------------------------------------------- | --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [**analysis-pipeline**](skills/analysis-pipeline/SKILL.md)       | `/analysis-pipeline`, or auto when building report-producing analyses | Structure quantitative work as model → template → fill pipelines, with input provenance and reproducible output. Ships a working `example/`.           |
| [**review-facts**](skills/review-facts/SKILL.md)                 | `/review-facts`                                                       | Spawn the `fact-reviewer` subagent to verify links, cited values, reproducibility, number-trace, descriptors, units, formulas, and the recommendation. |
| [**analysis-conventions**](skills/analysis-conventions/SKILL.md) | auto when writing notebooks or analysis scripts                       | Conventions for analysis code: marimo vs plain scripts, `uv run`, scratchpad patterns, notebook structure. Not user-invocable.                         |

### Understanding the work

| Skill                                                                  | Trigger                                                               | What it does                                                                                                                                                         |
| ---------------------------------------------------------------------- | --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [**tutor**](skills/tutor/SKILL.md)                                     | `/tutor [--pr <N> \| --diff [<ref>] \| <path>]`, or "quiz me on this" | Teach you the work until you can defend it: elicit first, close the gap, verify with a counterfactual quiz. An item is checked off only once you've demonstrated it. |
| [**research-spike-tutorial**](skills/research-spike-tutorial/SKILL.md) | "walk me through how the research-spike obligation ledger works"      | A hands-on tutorial against a disposable tree under a temp dir — hit the "destination must already exist" wall for real, then watch the divergence.                  |

### Worktree lifecycle

The plugin registers nine hooks. Three of them create and tear down an
isolated worktree without anything being typed: `WorktreeCreate` puts it where
[`scripts/worktree-config.sh`](scripts/worktree-config.sh) says worktrees live
(not inside the repo, which aborts in a repo that versions its own agent
config), `WorktreeRemove` tears down only what the exiting session itself
created, and a `PostToolUse` reminder on `ExitWorktree` says teardown ends
there. Teardown covers the paths the harness dispatches: an explicit
`ExitWorktree` and the interactive exit dialog, though an `ExitWorktree`
remove of a hook-supplied worktree needs `discard_changes: true` —
[the teardown reference](skills/worktree-teardown/SKILL.md) says what to check
first, and a `PreToolUse` guard on `ExitWorktree`
([`scripts/exit-worktree-guard.sh`](scripts/exit-worktree-guard.sh)) denies the
flag unless the tree is clean and its branch has landed. An unattended (`claude -p`)
exit fires `SessionEnd` and nothing else, and subagent worktrees are never
handed to the hook, so both still need a manual run of the same scripts —
they are plain scripts you can run by hand either way:
`scripts/worktree-remove.sh <path>` and `scripts/branch-remove.sh <branch>`.

The fourth, a `PreToolUse` guard
([`scripts/guard-foreign-worktree.py`](scripts/guard-foreign-worktree.py)),
refuses a write into a worktree of the same repo that the session never
entered — `git -C <path> commit`, a redirect or copy into it, `cd <path> &&`
anything not known to only read, or interpreter code naming the path — and points
at `EnterWorktree` instead. Reads are allowed: a source or `--config` argument, a
script that lives in that tree run from this one, a heredoc body that is data
(not fed to a shell or an interpreter) and mentions it, and `cd <path> && git log`.
Two writes into the main checkout are allowed too. One is writing, but not
removing, a file git ignores and does not track (outside `.claude/` and `.git/`),
such as co-review's `.co-review.yml`. The other is a fast-forward by
`git merge --ff-only --no-overwrite-ignore origin/<branch>`, after a `git fetch`,
while main has no modified tracked file and is on its default branch. `git pull` is
refused, because it can replace an ignored file and has no option to prevent that.
The owner can bypass it for one Bash call with
`env WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE=1 <command>`. The refusal does not name
this on purpose: it is not a route for an agent that was refused.

The same script refuses a write into any repo's main checkout:
[Writing in a main checkout](#writing-in-a-main-checkout) has the rules and the
ways to allow one.

The fifth, also on `PreToolUse`
([`scripts/guard-pinned-branch.py`](scripts/guard-pinned-branch.py)), applies
only to a repo that opts in with `git config --local hooks.pinnedBranch main`:
it refuses a `git checkout`/`git switch` (or a `gh pr checkout`) that would move that repo's main
checkout off the pinned branch, so branch work goes to a worktree. The refusal
names the worktree an `EnterWorktree` call would create, at the root and branch
prefix `scripts/worktree-config.sh` resolves, and points at the
`worktree-entry` skill for every other target, and at the
[`pinned-checkout`](skills/pinned-checkout/SKILL.md) skill for why. Each call is
judged where it actually runs — a `cd <worktree> && git checkout -b x` is
allowed — and linked worktrees are never pinned. Bypass one call with
`env WORKFLOW_SKILLS_ALLOW_HEAD_MOVE=1 git checkout <branch>`; the assignment
has to sit immediately before that call's `git` (or `gh`) word. The guard reads command
text, so it judges plain shapes only —
`[cd <dir> &&] [env VAR=1] git [global options] checkout|switch …` and
`[cd <dir> &&] [env VAR=1] gh [-R <repo>] pr checkout|co …` (judged at its
`--worktree <path>` when it names one) — and lets
executors (`bash -c`, `eval`), subshells, wrappers with options, git aliases
and scripts through by design. A `post-checkout` hook, where one is installed,
is the backstop for those, and a state check is planned.

To opt a repo in, run
[`scripts/pin-checkout.sh <branch>`](scripts/pin-checkout.sh) from it: it sets
`hooks.pinnedBranch` and, when `core.hooksPath` is unset, installs that
`post-checkout` hook in `.git/hooks`. It never overwrites an existing hook, and
with `core.hooksPath` set it installs nothing and says where the hook belongs.
Run it outside the Claude Code sandbox, which denies writes to `.git/config`
and `.git/hooks`.

The sixth, on `PreToolUse` for `EnterWorktree`
([`scripts/guard-enter-by-path.py`](scripts/guard-enter-by-path.py)), refuses a
`path` call when [`scripts/worktree-name-for.sh`](scripts/worktree-name-for.sh)
says `EnterWorktree` with `name: <n>` would hand the same worktree back. The
path form raises an approval prompt nothing can lift, which stops an unattended
or Remote Control session; the refusal names the prompt-free route instead
(`ExitWorktree` `keep` first only when already in a worktree, then `name`).
With no name, or on any error, it stays silent and the prompt appears as
before.

The eighth, on `SessionEnd`, is not about worktrees. It pushes this machine's
new co-review ledger rows to the shared repo
([`scripts/co-review-ledger-sync.py`](scripts/co-review-ledger-sync.py)
`--push --detach`), in the background so the session's exit does not wait on
the network. With `CO_REVIEW_LEDGER_REMOTE` unset it does nothing.

The ninth, on `UserPromptSubmit`, `Stop` and `Notification`, is the fleet
view's session-state hook
([`scripts/session-state-hook.py`](scripts/session-state-hook.py)). It is **off
unless the machine opts in** with `[collector] enabled = true` in
`~/.config/task-dashboard/config.toml`: a literal `[collector]` table header
followed by an `enabled = true` line. A dotted key
(`collector.enabled = true`) or an inline table
(`collector = {enabled = true}`) reads as off. Otherwise it reads up to 64 MiB
of the payload, exits, and writes nothing. Opted in, it appends one line of event metadata per event — time,
event, session id, cwd, branch, and for a notification whether it was a
permission prompt, and for a turn end whether its last reply ended in a
question — to `~/.local/state/fleet/sessions/<session_id>.jsonl`. To tell, it
reads the harness's `last_assistant_message`, or else the last 64 KiB of the
session transcript, in memory. The hook never records prompt or reply text, and it
never fails a turn. The fleet collector
deletes a session's file once the server has accepted all of it and it is older
than `[collector] retention_days` (default 30). The collector does send some
text: for each live or recently active session, the first 200 characters of its
first prompt and the last 400 of its last reply, with its branch and Remote
Control id, read from the transcript on that machine. It never sends tool
calls, tool output or attachments.

| Skill                                                      | Trigger                                                                                                    | What it does                                                                                                                                                                                                                                            |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [**worktree-teardown**](skills/worktree-teardown/SKILL.md) | `/worktree-teardown <path> \| --branch <branch>`, or auto when a removal fails, refuses, or half-completes | Run the teardown scripts, granted by the command so a typed teardown needs no allow rule, and the mechanics behind them: the submodule force gates, the PR-evidence branch delete, and the half-deleted and locked recovery cases.                      |
| [**worktree-entry**](skills/worktree-entry/SKILL.md)       | auto when entering, re-entering, or writing into a worktree                                                | Which `EnterWorktree` call reaches a worktree or branch with no prompt, when `ExitWorktree` (`keep`) comes first, the remote-only and unprefixed branch routes, when `path` is right, and what re-entering a shared worktree costs. Not user-invocable. |
| [**pinned-checkout**](skills/pinned-checkout/SKILL.md)     | auto on a "This checkout is pinned to" refusal, or a checkout undone by the `post-checkout` hook           | How a repo opts in and out of the branch pin, why the guard runs before `git` and no git hook can, the `reference-transaction` trap, which layer covers what the guard lets through, and the one-call override. Not user-invocable.                     |

### Writing in a main checkout

A main checkout is shared, so an edit left there blocks the next `git pull` and
mixes one task's work into another's. In Claude Code and Codex, the guard refuses
a command, edit or patch that would change a tracked file, or add one git does
not ignore, in the main checkout of any repo on the machine. The refusal names
the way into a worktree.

Still allowed: reading; `git pull`, `merge`, `commit`, `restore` and `worktree
add`; writing ignored files; anything in a linked worktree; and running a script
that lives in the repo, whatever it writes. Repos under `/tmp` and hosted or CI
checkouts are left alone.

To allow a write on purpose:

| For                         | Run                                                     |
| --------------------------- | ------------------------------------------------------- |
| One command                 | `env WORKFLOW_SKILLS_ALLOW_MAIN_WRITE=1 <command>`      |
| One checkout, this session  | `env WORKFLOW_SKILLS_ALLOW_MAIN_WRITE=<checkout> true`  |
| A repo that works on `main` | `git config workflow-skills.allowMainWrites true` in it |

These are for when the owner says to work in the current checkout. The refusal
points here and does not spell them out, so that an agent does not reach for
them by itself.

**What it misses.** The guard reads the command's text before it runs, and lets
through what it cannot work out. That includes:

- a script file or build tool that writes, such as `just fmt` or `python3 gen.py`
- a path built at run time, such as `$(pwd)/x`, or read from a file
- editors and less common tools: `vim`, `ed`, `gawk -i inplace`, `find -delete`
- Node and Ruby code, unless the path is written out in the call
- text typed into a shell that is already running, and MCP tools

So a `Stop` hook ([`scripts/main-checkout-notice.py`](scripts/main-checkout-notice.py))
looks again when the turn ends. If files changed in a main checkout the session
went near, it shows the user which ones. It changes nothing and tells the agent
nothing, because another session or the user may have made the edit.

### Bundled subagents

- [**fact-reviewer**](agents/fact-reviewer.md) — read-only auditor used by
  `/review-facts`. Fresh context, `Read`/`Glob`/`Grep`/`Bash`/`WebFetch`.
  Reports findings; never edits the analysis.
- [**co-review-reconciler**](agents/co-review-reconciler.md) — judges review
  findings for `/co-review`. `Read`/`Glob`/`Grep`/`Bash`, no `Edit`/`Write`:
  it returns a verdict, never the fix it just graded.
- [**co-review-book-reviewer**](agents/co-review-book-reviewer.md) — the
  `/co-review` `book` reviewer: checks a diff against the standards the
  `the-book` CLI serves and cites the rule behind each finding. Read-only.

### Also included

- [**task-dashboard**](skills/task-dashboard/SKILL.md) — `/task-dashboard
  install | status | sync-now | open | export | import | uninstall`. A
  localhost-only dashboard that mirrors your Jira work (through `acli` or `twg`) and
  GitHub PRs (through `gh`) into SQLite and ranks it, run on macOS as a login
  LaunchAgent. Read-only toward Jira and GitHub; `/doctor` reports whether the
  agent is loaded and syncing.
- [**Overnight auto-resume (`car`)**](dev_docs/claude-auto-resume.md) — an
  external launcher you run instead of `claude` that survives the 5-hour usage
  cap: it detects a cap-kill, sleeps until reset, and resumes the same
  conversation.

## Why auditable analysis matters

When you ask Claude to analyze something — compare vendors, project costs, evaluate options — the default behavior is to do the math in its head and write the answer directly into prose:

> Based on the pricing, Vendor A costs $2,510/year, Vendor B costs $2,627/year,
> and Vendor C costs $2,197/year. **I recommend Vendor C**, saving $430/year.

This looks helpful but is fragile: you can't tell where the numbers came from, you can't update them when inputs change, and you can't verify the math. The `analysis-pipeline` and `review-facts` skills push Claude to structure analyses as reproducible pipelines instead — every number traces back to a named, sourced input, and a separate agent audits the result before it ships.

## Example

`skills/analysis-pipeline/example/` contains a complete working pipeline (vendor cost comparison) you can run:

```sh
cd skills/analysis-pipeline/example
uv run model.py              # compute all values -> model_output.json
uv run fill_templates.py     # fill template placeholders -> memo.filled.md
```

Then audit it:

```
/review-facts .
```

## Staying up to date

Third-party marketplaces have auto-update disabled by default. Enable auto-update in the `/plugin` UI (Marketplaces tab), or update manually:

```sh
/plugin marketplace update bestdan/workflow-skills
/reload-plugins
```

## Development

Run the full quality gate locally with `just check`. Start at
[`AGENTS.md`](AGENTS.md) for the map of the repo and the conventions that are
load-bearing, then [`CONTRIBUTING.md`](CONTRIBUTING.md) for the dev loop and the
"adding a skill" checklist.

## License

MIT
