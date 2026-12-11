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
today, this adds the worktree as a first stop and changes nothing else: no
worktree holds those files now.

Writes go to the main checkout so the next worktree sees them. `.co-review.yml`
setup already does this.

### 2. One resolver for repo choices

Lift `checkout_roots` out of `_task_config.py` into
`commands/handlers/assets/_local_config.py`, and add a CLI,
`local-config-path.py <rel> [--write]`, that prints the path to read (the first
root holding the file) or to write (the main checkout's). Prose and bash
callers use the CLI; Python callers import the module.

- `skills/co-review/SKILL.md`: replace the `CO_REVIEW_DIR` bash with the CLI.
- `scripts/worktree-config.sh`: `repo_root()` becomes a call to the CLI for
  `CONFIG_REL`. Its bats tests already cover the linked-worktree case.
- `_task_config.py`: imports `checkout_roots` from the new module; behaviour
  unchanged.
- orchestrate-coders: reads `.coders.yml` through the CLI.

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

An `availability:` block left in an existing `.coders.yml` is ignored. `/doctor`
reports it as stale so the user can delete it; nothing deletes it
automatically.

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
  don't look, and the Claude Code sandbox treats `.git` paths specially.
- **Keep availability per worktree and probe each time** (#1891 as written).
  Correct, but it pays a probe of a few seconds, unsandboxed when agy or devin is
  installed, on every `/deliver-task` run.

## Open questions

1. **Writing the main checkout from a sandboxed worktree.** The default Claude
   Code sandbox allows writes to the session's working directory; the main
   checkout may be outside it. co-review setup already writes there, so either
   it works on these machines because `~/src` is allowlisted, or that path is
   unexercised elsewhere. The resolver should report a refused write with the
   path, not fall back to the worktree silently.
2. **Is a per-user file right for a remote or cloud session?** A `claude-web`
   session has no coder CLIs, so availability there is constant; a fresh
   container probes once. Probably fine, unverified.
3. **Order of work.** Part 3 is the smallest and fixes the lindev symptom
   without the probe-per-worktree cost; it could ship in #1891. Parts 1–2 are a
   refactor of three working readers and can follow.
