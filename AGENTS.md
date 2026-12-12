# AGENTS.md

Guidance for anyone — human or agent — working **on** this repository. It is
the map and the short list of rules that are load-bearing here; everything
deeper is one link away.

| You want to…                                                       | Go to                                                                                            |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------ |
| Install and use the plugin                                         | [`README.md`](README.md)                                                                         |
| Set up the dev loop, run the gate, add a skill/command/handler     | [`CONTRIBUTING.md`](CONTRIBUTING.md)                                                             |
| Add a Python script — register it in a `scripts/typecheck.sh` tier | [`CONTRIBUTING.md` → The gate](CONTRIBUTING.md#the-gate-just-check)                              |
| Cut a release, fix a failed one, land a stack of PRs               | [`dev_docs/releasing.md`](dev_docs/releasing.md)                                                 |
| Interpret a skipped test, or add a host-dependent one              | [`dev_docs/testing.md`](dev_docs/testing.md)                                                     |
| Speed the gate up, or add concurrency to it                        | [`dev_docs/gate-performance.md`](dev_docs/gate-performance.md)                                   |
| Call codex/agy/devin from a workflow                               | [`dev_docs/external-agents.md`](dev_docs/external-agents.md)                                     |
| Change what the nightly routine does to the board                  | [`dev_docs/nightly-gh-issue-routine.md`](dev_docs/nightly-gh-issue-routine.md)                   |
| Change what the nightly test tidy-up does to the tests             | [`dev_docs/routines/test-tidy-up.md`](dev_docs/routines/test-tidy-up.md)                         |
| Understand secret/API-key resolution                               | [`dev_docs/auth_key_access.md`](dev_docs/auth_key_access.md)                                     |
| Propose a typed model call (Jev) for some judgment                 | [`dev_docs/typed-model-calls.md`](dev_docs/typed-model-calls.md)                                 |
| Understand the gh-issue label/claim/completion model               | [`dev_docs/gh_issue_task_loop.md`](dev_docs/gh_issue_task_loop.md)                               |
| Find prose that should be a helper script, and extract it          | [`dev_docs/finding-prose-that-should-be-code.md`](dev_docs/finding-prose-that-should-be-code.md) |
| Read a design decision, or file a doc under `dev_docs/`            | [`dev_docs/README.md`](dev_docs/README.md)                                                       |
| Pick up work a previous session left for you                       | `$HOME/src/worktrees/workflow-skills/.handoffs/` ([why](dev_docs/.handoffs/README.md))           |

## What this repo is

<!-- copilot:begin id=repo-shape -->

A **Claude Code plugin**. The product is prompt text, not a program:
`skills/`, `commands/` (with per-tracker `commands/handlers/`) and `agents/` are
loaded into an agent's context at runtime; `scripts/` holds both CI tooling and
runtime helpers the prompts shell out to, so check who calls a script before
treating it as disposable.

- **Editing a skill or command body changes agent behavior for every installed
  user.** Treat it as production code, and treat its length as a cost: every
  line is tokens in someone's context window.
- **Where `commands/<name>.md` sits beside `skills/<name>/SKILL.md`, the
  command's `description` is the one that routes**; the skill's never reaches
  the model's listing. Tune the command's, or the edit changes nothing
  ([decision record](dev_docs/decisions/2026-09-21-command-descriptions-shadow-skill-descriptions.md)).

<!-- copilot:end -->

## Progressive disclosure is the house style

<!-- copilot:begin id=progressive-disclosure -->

- A top-level file states the rule and links to the detail. A SKILL.md body
  carries the judgment; procedures, tables and worked examples go in
  `references/`, loaded only when needed
  ([what loads when](CONTRIBUTING.md#what-loads-at-runtime-vs-contributor-only)).
- One fact, one home. If something is already true elsewhere, link to it — a
  second copy rots silently.

<!-- copilot:end -->

## Rules that bite here

The gate, `just check` (CI runs the same `scripts/check.sh`), enforces the
mechanical rules: formatting, frontmatter, component counts, manifest versions,
fenced shell logic, the `dev_docs/` layout, temp paths, the handler capability
matrix, generated Copilot files, Bash 3.2, and git fixture isolation. Each
failure says how to fix it. Run it before pushing; it needs network, so under
Claude Code's sandbox run it unsandboxed from the first call. What it cannot
check:

<!-- copilot:begin id=rules-that-bite -->

- **The PR title is the release lever.** Merges are squashed, so the title's
  Conventional Commit type (`feat` / `fix` / `chore` / …) decides whether a
  version ships and how big the bump is. A wrong type ships a wrong release.
- **Logic goes in a typed file, not prose.** The gate catches fenced shell
  blocks; it cannot catch a procedure written out in sentences. Put the logic
  in `commands/handlers/assets/<name>.py` or `scripts/<name>.sh` with a test
  pair, and call it from the prose
  ([rule and exceptions](CONTRIBUTING.md#logic-goes-in-a-typed-file)).
- **Don't commit state another system owns.** Linear, GitHub and the changelog
  already know their own facts; write a link, not a copy. A file that records a
  moment carries its date in the name.

<!-- copilot:end -->

## Working style

- Read `origin/main`'s `.gitignore` and a file's history before untracking or
  deleting it — several things here are tracked on purpose.

<!-- copilot:begin id=working-style-code -->

- Don't delete or disable a test to make the gate pass. Removing a redundant
  test is allowed when its PR names the test that still covers the behavior.
- Don't add dependencies without discussing it first. `scripts/validate.py`'s
  one dependency is hash-locked in `scripts/validate.py.lock`.

<!-- copilot:end -->

<!-- copilot:begin id=merge-status -->

- **Determine merge status from PR state, not commit ancestry.** This repo
  squash-merges, so `git merge-base --is-ancestor` reports every landed branch
  as unmerged. Use `gh pr list --head <branch> --state all --json state`.

<!-- copilot:end -->

## Shell and script conventions

<!-- copilot:begin id=shell-conventions -->

- Never redirect a failable command into a tracked file. `cmd > real_file`
  truncates the destination even when `cmd` fails; write to a temp path and
  `mv` on success.

<!-- copilot:end -->
