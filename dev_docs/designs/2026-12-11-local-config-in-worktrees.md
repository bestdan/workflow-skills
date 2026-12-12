---
created: 2026-12-11
status: proposed
---

# Local config in linked worktrees

The plugin keeps four git-ignored files under `dev_docs/`. A linked worktree
checks out tracked files only, so none of them is ever present in one, and the
plugin does most of its work in linked worktrees: every `/deliver-task` run, every
`EnterWorktree` session, every T3 thread handoff. Each reader handles the gap its
own way, and one of them did not handle it at all, which is how a `/deliver-task`
run on lindev chose a coder without probing which coders the machine has
([#1891](https://github.com/bestdan/workflow-skills/pull/1891)).

This design classifies the files by what they hold, gives each class one
storage rule, and replaces the four ad hoc lookups with one resolver.

## The files today

| File                                      | Holds                                                                      | Resolved from                     | Where                                         |
| ----------------------------------------- | -------------------------------------------------------------------------- | --------------------------------- | --------------------------------------------- |
| `dev_docs/co-review/.co-review.yml`       | reviewer set, per-repo choices                                             | main checkout only                | bash in `skills/co-review/SKILL.md` prose     |
| `dev_docs/worktrees/.worktree-config.yml` | worktree root, branch prefix                                               | main checkout only                | `scripts/worktree-config.sh` `repo_root()`    |
| `dev_docs/tasks/.task-config.local.yml`   | tracker overrides                                                          | this checkout, then main checkout | `commands/handlers/assets/_task_config.py:49` |
| `dev_docs/orchestrate-coders/.coders.yml` | `default_coder`, `coders`, and select-coder's `availability:` probe result | this checkout only                | `coder-availability.py` (#1891), skill prose  |

Three resolution rules for four files. Only `.coders.yml` reads the current
checkout alone, so only it was missing in every worktree. It also mixes two
kinds of value: `default_coder` is a choice the user made for this repo;
`availability:` is a fact about the machine (which coder CLIs are installed and
logged in), the same for every repo on it.

## What the wider ecosystem does

Researched 2026-12-11.

- **Copy at creation.** `.worktreeinclude`, a gitignore-syntax list of ignored
  files to copy into each new worktree, is the emerging convention: Claude Code
  ([docs](https://code.claude.com/docs/en/worktrees#copy-gitignored-files-into-worktrees)),
  Worktrunk's `wt step copy-ignored`
  ([docs](https://worktrunk.dev/step/#wt-step-copy-ignored)), and small
  standalone CLIs. A copy is a snapshot, so a file that is written later
  diverges between worktrees.
- **Read shared state through the common dir.** git itself keeps config, hooks
  and refs in `$GIT_COMMON_DIR`, which every worktree reads
  ([git-worktree](https://git-scm.com/docs/git-worktree)). Nothing is copied,
  so nothing drifts.
- **Keep machine facts out of the repo** in a per-user directory.
- **`extensions.worktreeConfig`** gives a worktree its own overrides; it solves
  the opposite problem.

Copy-at-creation does not fit this plugin. Claude Code skips `.worktreeinclude`
whenever a `WorktreeCreate` hook is configured ("Because the hook replaces the
default git behavior, `.worktreeinclude` is not processed"), and this plugin
installs one (`scripts/worktree-create-hook.sh:33` notes it). Two other paths
make worktrees without that hook at all: T3's handoff and
`scripts/task-worktree.sh`. A rule that depends on how the worktree was born
would need three implementations and would still miss worktrees made by hand.

## Proposal

### 1. One rule per class of value

| Class                                       | Rule                                                                 | Files                                                                                                                        |
| ------------------------------------------- | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Choices the user made for a repo            | Read this checkout, then the main checkout. Write the main checkout. | `.co-review.yml`, `.worktree-config.yml`, `.task-config.local.yml`, `.coders.yml` (`default_coder`, `coders`, `data_policy`) |
| Facts about the machine                     | Per-user state file outside any repo                                 | select-coder's `availability:` block                                                                                         |
| Secrets or env a running app reads as files | Copy at creation via `.worktreeinclude`                              | none in this plugin today                                                                                                    |

"This checkout, then the main checkout" is `_task_config.checkout_roots`'s
existing order. A worktree-local file still wins, so a deliberate per-worktree
override keeps working. For the two files read from the main checkout only
today, this adds the worktree as a first stop. No worktree the plugin creates
holds those files, so nothing changes unless someone puts a copy in a worktree
by hand; that copy then wins, which is the override this order exists for.

Resolution is whole-file, not a key merge: the first root holding the file is
the file. A partial copy in a worktree hides the main checkout's keys, as
`.task-config.local.yml` does today.

Writes go to the main checkout so the next worktree sees them. `.co-review.yml`
setup already does this. Exclusion goes to the common dir's `info/exclude`:
the prose writers that use `$(git rev-parse --git-dir)/info/exclude`
(`skills/orchestrate-coders/SKILL.md:65`, `commands/task-config.md:94` and `:166`) write
a file git never reads from a linked worktree, and moving them onto the module
fixes that.

### 2. One resolver for repo choices

Lift `checkout_roots` out of `_task_config.py` into
`commands/handlers/assets/_local_config.py`, and add a CLI, `local-config.py`,
with two subcommands. `path <rel>` prints the path to read: the first root
holding the file. `write <rel> --from <file>` writes the main checkout's copy
atomically, adds the exclude entry, and on a refused write prints one error
line naming the path and exits non-zero; it never falls back to the worktree.
The write lives in the module because three callers would otherwise each
re-implement it, and two already get the exclude step wrong. Prose and bash
callers use the CLI; Python callers import the module.

- `skills/co-review/SKILL.md`: replace the `CO_REVIEW_DIR` bash with the CLI.
- `scripts/worktree-config.sh`: `repo_root()` becomes a call to the CLI for
  `CONFIG_REL`. Its bats tests already cover the linked-worktree case.
- `_task_config.py`: imports `checkout_roots` from the new module; behaviour
  unchanged.
- orchestrate-coders: reads `.coders.yml` through the CLI.

**Part 2 depends on Part 3.** Under whole-file resolution, a worktree
`.coders.yml` that holds only `availability:`, which #1891 writes into every
worktree, would hide the main checkout's `default_coder` and `coders`. So
availability leaves `.coders.yml` before orchestrate-coders reads through the
resolver.

### 3. Coder availability moves to a per-user file

`coder-availability.py` (#1891) reads and writes
`~/.claude/workflow-skills/coder-availability.yml` instead of the repo file.
One probe per machine, not one per worktree, and the probe result stops sharing
a file with the user's coder choices.

Why `~/.claude/` and not `${XDG_CACHE_HOME:-~/.cache}`: the plugin already
keeps per-user state there (`~/.claude/co-review/findings.jsonl`), so a user
looking for the plugin's state finds it in one place. Either path needs its own
sandbox write-allowlist entry: on lindev the allowlist names
`~/.claude/co-review` but not `~/.claude/workflow-skills`. Until it does, the
script runs unsandboxed, which a probe with agy or devin installed needs anyway.

Part 3 is independent of Parts 1–2 and changes:

- `coder-availability.py`: the new path; `ensure_excluded` goes, since the file
  is no longer in a repo.
- `skills/select-coder/SKILL.md`: the cache location, and the paragraph saying a
  missing cache is normal in a worktree.
- `skills/deliver-task/SKILL.md` step 3.1: the sentence about the worktree
  starting with no `.coders.yml`.
- `commands/doctor.md`: a new check that reports an `availability:` block left
  in a `.coders.yml`, which nothing reads any more, so the user can delete it.
  Nothing deletes it automatically.

### 4. `.worktreeinclude`: deferred

When a repo using this plugin needs `.env` in its worktrees, teach
`worktree-create-hook.sh` to honour `.worktreeinclude` with Claude Code's
semantics (match the pattern and be git-ignored). No caller needs it today, and
the copy would still miss T3 and `task-worktree.sh` worktrees.

## Alternatives considered

- **Copy every ignored config file at creation.** Rejected above: three
  creation paths, and copies diverge.
- **Symlink the files into each worktree.** Writes that replace the file break
  the link, and some sandboxes resolve a link out of the checkout differently
  from the file it names.
- **Store everything in `$GIT_COMMON_DIR` (`.git/workflow-skills/…`).** Shared
  by construction, but it hides user-edited config inside `.git`, where users
  don't look, and the Claude Code sandbox makes the repo's `.git/worktrees`
  read-only apart from the session's own worktree, so writes there need the
  sandbox escape.
- **Keep availability per worktree and probe each time** (#1891 as written).
  Correct, but it pays a probe of a few seconds, unsandboxed when agy or devin is
  installed, on every `/deliver-task` run.

## Open questions

1. **Writing the main checkout from a sandboxed worktree.** The default Claude
   Code sandbox allows writes to the session's working directory; the main
   checkout may be outside it. co-review setup already writes there, so either
   it works on these machines because `~/src` is allowlisted, or that path is
   unexercised elsewhere. Part 2's `write` subcommand reports a refusal; what is
   unverified is whether it passes the plugin's `guard-foreign-worktree.py` hook
   from a linked-worktree session, which already counts main-checkout paths as
   writes in some command shapes
   (`skills/co-review/references/generated-files.md`).
2. **Is a per-user file right for a remote or cloud session?** A `claude-web`
   session has no coder CLIs, so availability there is constant; a fresh
   container probes once. Probably fine, unverified.
3. **Order of work.** #1891 ships the per-worktree cache as an interim fix.
   Part 3 is the smallest next step and removes the probe-per-worktree cost;
   it is undecided whether it follows #1891 directly or waits for Parts 1–2,
   which refactor three working readers.
