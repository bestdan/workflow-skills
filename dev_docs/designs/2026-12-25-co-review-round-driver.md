---
created: 2026-12-25
status: proposed
tracks: https://github.com/bestdan/dotfiles/issues/1711
---

# One driver for a co-review round

## Summary

A co-review round is a long chain of small scripts, and the agent retypes the
chain by hand every time. In one week of rounds on one machine, the median
round took 17 shell commands, and 83 of 221 rounds had at least one command
refused by a guard.

I recommend one script, `scripts/co-review-round.py`, that runs the chain in
phases. Each phase stops where the agent or the owner has to do something, and
prints the next step. The script remembers the round, so the agent's commands
carry a run ID and little else. It calls the scripts that exist today and
copies none of their rules.

- **First useful result (PR 2, 5 points):** a `prepare` phase for ordinary PR
  rounds. It covers the stretch with the most refusals.
- **Whole job:** 10 small PRs, 26 points. Each phase replaces its own written
  steps in `SKILL.md` in the PR that adds it, so there is no single switch-over.
- **Question for the owner:** may one permission rule cover the driver's PR
  stamp and status posts? I recommend yes. PR 2 needs the answer.

In this document, **verified** means I read the code or ran a count, and
**inferred** means I did not test it.

## What is wrong today

Verified by counting this machine's Claude Code transcripts from 2026-12-18 to
2026-12-25, for the 221 rounds that reached `co-review-record-inputs.py finish`.
Codex-led rounds are not in the count.

**The baseline is a little high for today's rounds.** The repo-access trial
[ended on December 25](../research/2026-12-25-repo-access-trial-closing.md) and
its steps are gone. While it was live, most sessions that ran a review also ran
trial commands, a little over one per recorded round (a rough recount). PR 1
takes a new baseline before any phase ships.

| Per round                                     | Median | 90th percentile |
| --------------------------------------------- | ------ | --------------- |
| Shell commands naming a co-review script/file | 17     | 30              |
| Characters of shell typed                     | 15,296 | 24,897          |
| Commands with a heredoc or `python3 -c`       | 2      | 5               |
| Commands with a `$` expansion                 | 14     | 25              |

There were 129 refusals, in 83 rounds:

- 95 came from a machine-local network guard. It refuses a command that holds
  both `gh` text and a `$` expansion.
- 24 came from `scripts/guard-foreign-worktree.py`. It refuses inline code
  beside a path in the main checkout, which is where the config file lives
  ([issue #2017](https://github.com/bestdan/workflow-skills/issues/2017)).
- 5 came from Claude Code's auto-mode check, and 5 from other hooks.

Most refusals come early. Of the 129 refused commands, 86 did work that
`prepare` would take over, 65 `launch`, 37 `collect`, 65 `record` and 11 the
closing steps (the phases are defined in [section 1](#1-phases-and-hand-backs)).
One command can count under several phases. Another 95 co-review commands failed
for other reasons.

The steps are separate because each was moved out of prose on its own.
[Issue #1951](https://github.com/bestdan/workflow-skills/issues/1951) joined the last
stretch into one `finish`.
[PR #2184](https://github.com/bestdan/workflow-skills/pull/2184) made the push
check print its exact command. This design extends both ideas.

## Options

| Option                                                                | Good                                                              | Bad                                                                               |
| --------------------------------------------------------------------- | ----------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| **A. Print next commands.** Each script prints the next exact command | Smallest change; removes `$` and quoting errors                   | Still about as many commands, and `SKILL.md` still has to explain every step      |
| **B. `prepare` only.** One script up to the saved diff                | Covers the stretch with the most refusals                         | Leaves most of the 17 commands, the hand-copied replies, and the publishing chain |
| **C. Phased driver.** Phases cover the round, stopping for the agent  | Fewest commands; a lost session can resume; `SKILL.md` can shrink | Most work, and one file many steps depend on                                      |

**Recommendation: C, delivered so that B comes first.** If the work stops
after PR 2, the result is option B. The driver uses A's idea at every stop.

## 1. Phases and hand-backs

Each command is `python3 "<plugin>/scripts/co-review-round.py" <phase> --run <id>`
plus the arguments shown. Its last output line is one JSON object: `result`
(`ok`, `ask`, `again` or `stop`), `next`, and the absolute paths of any files.
`next` is either a literal command or one thing for the agent to do.

| Phase       | Takes                                         | Does, through existing scripts                                                                                          | Hands back                                                                |
| ----------- | --------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `prepare`   | The invocation arguments; no run ID yet       | Reads config, saves PR details, runs the PR guard and pre-flights, saves the diff, starts the run record, posts pending | The run ID, or a question (no config yet, stale branch, another worktree) |
| `launch`    | Answers to route questions                    | Resolves reviewers, runs their gates, builds the input, saves the plan, renders each command, scores complexity         | One launch per reviewer, then "write your own review"                     |
| `collect`   | Own findings file, child ID per hosted review | Waits for the bot, classifies outputs, saves replies, checks completion, assigns blind labels, snapshots the tree       | The reconciler's input file, then "spawn the reconciler"                  |
| `record`    | The reconciler's child ID                     | Saves and validates its reply, checks for tree drift, runs `finish --record-only`, stamps, posts status                 | The validated findings, then "present, ask, fix"                          |
| `fix-check` | `--with-edits` after the first batch          | Runs guard `fix` with the saved push target                                                                             | Clear to edit or stage, or a block reason                                 |
| `push`      | The fix commit                                | Runs guard `push`                                                                                                       | The exact push command, which the agent runs under its normal approval    |
| `close`     | Recommendation and final dispositions         | Checks the fix landed, runs `finish`, re-stamps, carries the pass                                                       | The evidence and carry results                                            |
| `next`      | A run ID, or a PR                             | Reads state only                                                                                                        | Where the round stands and the next step                                  |

The agent keeps every judgment: its own review, the reconciler spawn, the
consult, the owner's questions, the edits and the commit. The driver never
edits the tree, commits, pushes, merges or posts a PR review.

**CLI reviewers stay in the agent's hands.** `launch` prints the line from
`coreview-dispatch.py command`, and the agent runs it in the background, as it
does today. Those lines match exact approval rules
(`skills/co-review/references/permissions.md`). If the driver started them
itself, no approval rule would see them.

**Codex with repo access** needs three things from `launch`. Verified in
`scripts/coreview-dispatch.py` and `scripts/coreview-codex-access.py`:

- In a repo the owner opted in, `command codex` prints a different line, which
  runs codex on a private copy of the commit. On a host such as T3 it also moves
  codex, and only codex, to the command line. So one round can hand back both
  kinds of launch.
- Rendering that command saves a decision for the run, and it is refused once
  codex has started. `launch` therefore renders it once and saves the line; a
  rerun returns the saved line.
- If the harness refuses the line, the way back is a diff-only render, which
  itself records the review as diff-only. `launch` must not render it in
  advance. It prints `launch --run <id> --diff-only codex` as the step to take
  on a refusal.

The driver never reads or writes the owner's opt-in file. The recorder already
takes codex's `context` and route from what the access script saved.

**After a failure**, the agent reruns the same phase. A finished phase given
the same inputs returns its saved result, except `fix-check` and `push`, which
always run their live check again. `again` means a wait slice ended and the same
command should run again.

**After a lost session**, `next --pr <n>` finds the newest unfinished saved run
for that PR, and the phase it names checks the live head. The driver first learns a hosted reviewer's ID when `collect`
runs, and saves it then. If the session is lost before that, the agent finds the
child in its host's list or starts that reviewer again.

## 2. The state file

Verified: `co-review-record-inputs.py` already keeps
`~/.claude/co-review-input/record/<run_id>.inputs/`. It holds `meta.json` and
`mapping.json`, replaces files atomically, takes a per-run lock, and refuses to
change a saved decision.

The driver adds one file there, `round.json`. It holds only what the recorder
does not:

- which phases finished, with a hash of each one's inputs;
- the checkout path and the resolved arguments;
- a copy of the config, and the path it came from;
- the rendered launch lines, child IDs, launch times, and the saved push target.

PR number, head, base, mode, reviewer plan and labels stay in `meta.json` and
`mapping.json`. The driver uses its own lock file, because `finish` takes the
recorder's lock itself.

A phase refuses to run when:

- an earlier phase has not finished; it names that phase;
- its inputs differ from the ones it finished with. `fix-check` and `push` are
  exempt, because a round calls them more than once. So is
  `launch --diff-only codex`, which changes only codex's saved line;
- the PR's live head or base no longer matches the saved one. The existing PR
  guard decides this, and the driver calls it where `SKILL.md` calls it now;
- it runs from a different checkout than `prepare` did.

`fix-check` and `push` are required only when the round has a fix commit.
Without one, `close` skips them and the landed check, and records that nothing
was applied. A read-only round ends after `record`, which then skips the stamp
and status. A GitHub Actions round always closes without a fix commit.

**Why the guards stop firing.** A driver command has no `gh`, no `$`, no
heredoc and no main-checkout path. The script reads the config itself, so the
agent never names that file. Verified: on 2026-12-26 I fed
`prepare`, `collect` and `push` commands of this shape to both guards. Neither
refused one, and each still refused a command of the kind it blocks today. Values
that hold prose, such as findings, go into a file the agent writes with its file tool.

## 3. Getting replies in without retyping

A hosted reviewer's or the reconciler's reply lives in a transcript the agent
does not own. Today the agent writes it out again. All 5 auto-mode refusals in
the count were that kind of write
([bestdan/dotfiles issue #1729](https://github.com/bestdan/dotfiles/issues/1729)).

**Proposal:** `collect` and `record` take the child's ID and copy its reply.

| Child                        | Source                                            | State                                                                                                                                                          |
| ---------------------------- | ------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Claude sub-agent             | `~/.claude/projects/…/subagents/agent-<id>.jsonl` | Verified: the reply is there. In 289 reconciler transcripts it was a `SubagentHandback` call 257 times and final text 32 times, so the reader must handle both |
| T3 child thread              | `t3 thread show <id> --json`                      | Verified: returns message text for my own thread, outside the sandbox. A finished child's review is untested                                                   |
| Codex sub-agent (Codex lead) | Codex's session files                             | Not checked. Codex-led rounds keep today's step for the reconciler until a test passes                                                                         |

The copy must bind to the run. The driver does not see the child start, so it
checks the child's launch prompt: `launch` and `collect` print a prompt that
names this round's input file, and a child whose launch prompt lacks that path
is refused. The child must also have finished, and a reconciler reply must pass
`co_review_verdicts.py`. A partial reply is refused.

**Test before relying on it.** Nobody has checked that auto mode allows a
plugin script to do this copy. In this PR's own review, auto mode allowed one
hand-written script to copy the reconciler's reply by ID. That is a single case.
PR 3 starts with that test, on a throwaway PR:

1. `/co-review` typed by the owner;
2. co-review started by the model;
3. a delivery run in a T3 child thread;
4. a Codex lead with its own approval reviewer.

Each case also checks that the prompt binding works for that kind of child.

The driver already has its grant by then (PR 2), but a grant covers only a typed
`/co-review`. `save-reply` goes live only for the cases that pass.

If auto mode refuses, that is the answer: the agent reports it and does not try
another route. The fallback to put to the owner is a plugin hook. Claude Code's
[hooks reference](https://code.claude.com/docs/en/hooks#subagentstop) says a hook
matched on the `SubagentHandback` tool receives the report as
`tool_input.message`. For a sub-agent that ends in plain text, `SubagentStop`
gives `last_assistant_message`. The hook would need both, because
`last_assistant_message` is not the report when the sub-agent used
`SubagentHandback`. I did not choose the hook first because T3 and Codex would
each still need their own reader.

## 4. Permissions

- **One new rule:** the driver script, any arguments, in `SKILL.md`'s
  `allowed-tools`, which has 31 Bash lines today. PR 2 adds it. That list applies
  only when a typed command opened the turn.
- **Where the grant does not apply**, a person can add a settings rule. It must
  name the full versioned path, so it stops matching at the next release
  (`skills/co-review/references/permissions.md`). One driver rule replaces
  one per script, but does not remove the upkeep.
- **What that rule covers:** the driver would stamp the PR and post the
  `co-review` status under one approval. `SKILL.md` already grants both scripts
  one by one, so a typed `/co-review` gains no new power. A person who adds the
  settings rule does approve both at once.
- **Unchanged:** the push, posting a PR review, landing, custom reviewers, and
  the exact CLI reviewer lines all keep their own approvals. So does the
  `coreview-codex-access.py` line, which the agent runs itself.
- **Removed last:** rules for scripts only the driver calls. Modes that have not
  moved yet still call them, so they go in PR 10.
- **Sandbox:** in PR modes every phase runs outside the sandbox, because each
  one reads GitHub or T3. In `--local` mode the driver can run sandboxed, except
  to read a T3 reply. `next` always can.

In auto mode the check decides where no grant applies, and it refused 5 of 4,125
co-review commands in the count. A session that prompts asks once per phase.

## 5. Modes

| Mode                      | Moves in   | Notes                                                                                                                                                                                                                                                                                                       |
| ------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Default PR                | PRs 2 to 7 |                                                                                                                                                                                                                                                                                                             |
| `--non-interactive`       | PRs 2 to 7 | No phase returns `ask`. Each question takes the default `SKILL.md` gives it: no config means the built-in reviewers, a stale branch is logged and passed, an unapproved replacement model skips that reviewer. Only today's hard errors become `stop`. `/deliver-task` still gets a run ID and reviewed SHA |
| `--local`                 | PR 8       | Different input: the working tree and untracked files; no stamp or status                                                                                                                                                                                                                                   |
| Read-only, GitHub Actions | PR 9       | Read-only is one result of the pre-flight, so before PR 9 `prepare` returns the pinned details and stops                                                                                                                                                                                                    |
| `--post`                  | PR 10      | Different ending: vetting, line anchors, one posted review                                                                                                                                                                                                                                                  |
| Claude Code lead          | All PRs    |                                                                                                                                                                                                                                                                                                             |
| Codex lead                | All PRs    | Same script and state. The reconciler reply waits on the test in section 3                                                                                                                                                                                                                                  |
| claude.ai zip             | Stays      | It has no driver to run. Its `CLAUDE-AI-NOTE.md` sends the reader to step 8, so that text must stay in a file the zip ships                                                                                                                                                                                 |

Until its PR lands, each mode stays on the written steps.

## 6. What gets removed

`SKILL.md` is 75,034 bytes, and its limit is set to exactly that
(`scripts/validate.py:202`). So every PR that edits it must shrink it, and each
one lowers the limit to the new size.

- As each phase ships, its written steps in `SKILL.md` become one line for the
  phase. Steps 2 to 5, and the mechanical halves of 6, 8 and 12, go this way.
- Modes that have not moved yet still need those steps. They move, unchanged,
  into one reference file, `references/written-steps.md`, which only those modes
  read. PRs 8 to 10 empty it.
- The pre-flight section and most of the CLI detection text go, because the
  driver acts on those results.
- The blind-packet and judging rules in step 8 stay, for the claude.ai zip and as
  the reconciler's fallback contract.

I expect 15 to 20 KB to leave `SKILL.md` (inferred from section sizes). The
judgment text stays: how to review, how to grade, what to ask, and the output
rules.

At least three tests read `SKILL.md`'s text and will need edits as steps move:
`scripts/test_coreview_pr_guard.py`, `scripts/test_co_review_carry.py` and
`scripts/test-coreview-rule-drift.sh`.

Expected commands per round fall from a median of 17 to about 9, plus one per
CLI reviewer (inferred). That is seven phase calls, a second `fix-check` before
staging, and the push. Each extra `collect` wait adds one.

**New reviewer models** need no driver change. Names, efforts and routes stay
in `coreview-dispatch.py` and `co-review-route.py`. The driver passes their
output through, and passes reviewer names as plain text.

## 7. Delivery

| PR | Points | What                                                                                                        | Useful alone because                        |
| -- | ------ | ----------------------------------------------------------------------------------------------------------- | ------------------------------------------- |
| 1  | 1      | The transcript counter as a script, and a new baseline                                                      | Makes every later claim checkable           |
| 2  | 5      | `prepare` and `next` for default PR rounds, the permission rule, and `written-steps.md` for the other modes | Replaces the stretch with the most refusals |
| 3  | 2      | The auto-mode test, then `save-reply` for hosted reviewers and the reconciler                               | Ends hand-copied reviews                    |
| 4  | 3      | `launch`, including codex with repo access                                                                  | Replaces steps 4 and 5                      |
| 5  | 3      | `collect`, which takes over `save-reply` for reviewers                                                      | One wait and one reconciler packet          |
| 6  | 2      | `record`, which takes over `save-reply` for the reconciler                                                  | One command from verdicts to status         |
| 7  | 3      | `fix-check`, `push` and `close`                                                                             | Default PR rounds are fully on the driver   |
| 8  | 2      | `--local`                                                                                                   | Local rounds drop the written steps         |
| 9  | 2      | Read-only and GitHub Actions                                                                                | Same, for those modes                       |
| 10 | 3      | `--post`; delete `written-steps.md` and the old permission rules                                            | One path for every mode                     |

**Each PR goes live on release, and the rollback is to revert it.** Until PR 7,
a round is part driver and part written steps: the last phase that exists ends by
naming the written step to continue from, with the values that step needs. I
chose this over building every phase behind a flag and switching once, because
each phase then gets real use before the next one depends on it. The cost is
that `SKILL.md` changes in most of these PRs.

Before merging PRs 2 to 10, run one full round on a throwaway PR with the
branch's own copy of the plugin.

If the test in PR 3 fails for a kind of child, that kind keeps today's step, and
`collect` and `record` take a file the agent wrote in place of a child ID.

**The measure.** Run PR 1's counter over seven days of rounds before and after:

- **PR 2:** refused commands that do `prepare`'s work, per round, fall by at
  least 80%. In the count above there were 86 of them over 221 rounds.
- **PR 7:** driver calls plus the push come to a median of 10 or fewer a round,
  against 17 co-review commands in the count above. Count CLI reviewer launches
  apart. Rounds with a refusal fall from 38% to under 10%.

If PR 2 misses its mark, stop and find out why before PR 4.

## Question for the owner

**May one permission rule cover the driver's stamp and status posts?**
**I recommend yes.** It is the same power the skill grants now, and pushes and PR
reviews keep their own approvals. If no, `prepare`, `record` and `close` print
those commands instead, which adds about five commands to a round. PR 2 needs
this answer, because `prepare` posts the pending status.
