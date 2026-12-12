# `dev_docs/` in this repo

The layout follows `dev_docs_layout.md` at the root of the `bestdan/agent-guidance`
plugin: a date in the filename means the file is a record, no date means it is
live and kept current. This file lists the directories this repo has and the
exceptions it makes; it does not restate the convention.

`scripts/dev-docs-layout.sh` runs the plugin's checker over this directory as
part of `just check`.

Each record directory (`decisions/`, `designs/`, `research/`,
`workflow-review/`) lists its records, newest first, in an `INDEX.md`.
`scripts/dev-docs-layout.sh --write-index` generates it from each record's
front matter and title, and the layout check fails while one is out of date, so
it is never edited by hand. Adding or retitling a record therefore means
re-running `--write-index` in the same PR. Two PRs that each add a record
conflict on `INDEX.md`. Resolve it by taking either side, re-running
`--write-index`, and committing the regenerated `INDEX.md` as part of the
resolution; never merge the table by hand.

| Path                  | Holds                                                                         |
| --------------------- | ----------------------------------------------------------------------------- |
| `<topic>.md`          | conventions and runbooks — how a subsystem works, how to release, how to test |
| `routines/`           | prompts that unattended scheduled jobs follow; a scheduler names each path    |
| `designs/`            | proposals for changes not yet made                                            |
| `decisions/`          | why a choice was made and what would reopen it                                |
| `research/`           | evidence gathered to answer a question, including run and review records      |
| `workflow-review/`    | recurring reviews of the task workflow as a whole                             |
| `tasks/`              | `.task-config.yml` and `/plan-with-docs` scaffolding                          |
| `.handoffs/`          | a pointer: handoffs now live outside the checkout                             |
| `co-review/`          | `/co-review`'s machine-local config                                           |
| `orchestrate-coders/` | `/orchestrate-coders`' machine-local config                                   |

A convention doc keeps its rules and the few numbers a reader needs today. The
measurements behind them, with their machines, dates and raw figures, go in a
dated record under `research/` (or `decisions/` for the choice they settled),
and the convention doc links to it.

## Exceptions

- **`tasks/` is ignored except `.task-config.yml`.** This repo's handler is
  `gh-issue`, so GitHub owns task state and plan scaffolding stays local. The
  reasoning is in the `.gitignore` comment block.
- **`.handoffs/` is ignored except its `README.md`**, which is force-added and
  says where handoffs live now:
  `$HOME/src/worktrees/workflow-skills/.handoffs/`, outside every checkout
  ([`.handoffs/README.md`](.handoffs/README.md)).
- **`co-review/` and `orchestrate-coders/`** are the machine-local config
  directories the layout allows one per skill, both ignored.
