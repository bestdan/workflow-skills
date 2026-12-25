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

- **First PR (3 points):** a `prepare` phase for ordinary PR rounds. It needs
  no trial amendment and helps from the day it ships.
- **Whole job:** 10 small PRs, 25 points. One PR changes `SKILL.md`. That one
  needs the owner's amendment if the repo-access trial is still open.
- **Main question for the owner:** switch rounds to the full driver while the
  trial runs, or wait until it closes? I recommend waiting.

In this document, **verified** means I read the code or ran a count, and
**inferred** means I did not test it.

## What is wrong today

Verified by counting this machine's Claude Code transcripts from 2026-12-18 to
2026-12-25, for the 221 rounds that reached `co-review-record-inputs.py finish`.
Codex-led rounds are not in the count.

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

**Recommendation: C, delivered so that B is its first PR.** If the work stops
after PR 1, the result is option B. The driver uses A's idea at every stop.

## 1. Phases and hand-backs

Each command is `python3 "<plugin>/scripts/co-review-round.py" <phase> --run <id>`
plus the arguments shown. Its last output line is one JSON object: `result`
(`ok`, `ask`, `again` or `stop`), `next`, and the absolute paths of any files.
`next` is either a literal command or one thing for the agent to do.

| Phase       | Takes                                         | Does, through existing scripts                                                                                                         | Hands back                                                                |
| ----------- | --------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `prepare`   | The invocation arguments; no run ID yet       | Reads config, saves PR details, runs the PR guard and pre-flights, saves the diff, starts the run record, posts pending                | The run ID, or a question (no config yet, stale branch, another worktree) |
| `launch`    | Answers to route questions                    | Resolves reviewers, runs their gates, builds the input, saves the plan, scores complexity, starts trial pairs                          | One launch per reviewer, then "write your own review"                     |
| `collect`   | Own findings file, child ID per hosted review | Waits for the bot and trial diff child, classifies outputs, saves replies, checks completion, assigns blind labels, snapshots the tree | The reconciler's input file, then "spawn the reconciler"                  |
| `record`    | The reconciler's child ID                     | Saves and validates its reply, checks for tree drift, runs `finish --record-only`, stamps, posts status, submits trial grading         | The validated findings, then "present, ask, fix"                          |
| `fix-check` | `--with-edits` after the first batch          | Runs guard `fix` with the saved push target                                                                                            | Clear to edit or stage, or a block reason                                 |
| `push`      | The fix commit                                | Runs guard `push`                                                                                                                      | The exact push command, which the agent runs under its normal approval    |
| `close`     | Recommendation and final dispositions         | Checks the fix landed, runs `finish`, re-stamps, carries the pass, prints the trial appendix                                           | The evidence and carry results                                            |
| `next`      | A run ID, or a PR                             | Reads state only                                                                                                                       | Where the round stands and the next step                                  |

The agent keeps every judgment: its own review, the reconciler spawn, the
consult, the owner's questions, the edits and the commit. The driver never
edits the tree, commits, pushes, merges or posts a PR review.

**CLI reviewers stay in the agent's hands.** `launch` prints the line from
`coreview-dispatch.py command`, and the agent runs it in the background, as it
does today. Those lines match exact approval rules
(`skills/co-review/references/permissions.md`). If the driver started them
itself, no approval rule would see them. Trial pairs are the exception that
exists now: `co-review-trial.py launch` already starts those.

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
- child IDs, launch times, and the saved push target.

PR number, head, base, mode, reviewer plan and labels stay in `meta.json` and
`mapping.json`. The driver uses its own lock file, because `finish` takes the
recorder's lock itself.

A phase refuses to run when:

- an earlier phase has not finished; it names that phase;
- its inputs differ from the ones it finished with. `fix-check` and `push` are
  exempt, because a round calls them more than once;
- the PR's live head or base no longer matches the saved one. The existing PR
  guard decides this, and the driver calls it where `SKILL.md` calls it now;
- it runs from a different checkout than `prepare` did.

`fix-check` and `push` are required only when the round has a fix commit.
Without one, `close` skips them and the landed check, and records that nothing
was applied. A read-only round ends after `record`, which then skips the stamp
and status. A GitHub Actions round always closes without a fix commit.

**Why the guards stop firing.** A driver command has no `gh`, no `$`, no
heredoc and no main-checkout path. The script reads the config itself, so the
agent never names that file. From reading both guards, such a command matches
neither (inferred; PR 1 tests it). Values that hold prose, such as findings, go
into a file the agent writes with its file tool.

## 3. Getting replies in without retyping

A hosted reviewer's or the reconciler's reply lives in a transcript the agent
does not own. Today the agent writes it out again. All 5 auto-mode refusals in
the count were that kind of write
([bestdan/dotfiles issue #1729](https://github.com/bestdan/dotfiles/issues/1729)).

**Proposal:** `collect` and `record` take the child's ID and copy its reply.

| Child                        | Source                                            | State                                                                                                                                                          |
| ---------------------------- | ------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Claude sub-agent             | `~/.claude/projects/…/subagents/agent-<id>.jsonl` | Verified: the reply is there. In 289 reconciler transcripts it was a `SubagentHandback` call 257 times and final text 32 times, so the reader must handle both |
| T3 child thread              | `t3 thread show <id> --json`                      | Verified: returns full message text for my own thread, and only outside the sandbox. A finished child's review is untested                                     |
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

The driver has no permission grant at that point, so PR 3 goes live only if auto
mode allows the copy without one. Repeat the test when PR 7 adds the grant.

If auto mode refuses, that is the answer: the agent reports it and does not try
another route. The fallback to put to the owner is a plugin hook. Claude Code's
[hooks reference](https://code.claude.com/docs/en/hooks) says `SubagentStop`
receives the sub-agent's last message and transcript path, and that a hook can
also match the `SubagentHandback` tool. I did not choose the hook first because
T3 and Codex would each still need their own reader.

## 4. Permissions

- **One new rule:** the driver script, any arguments. It goes in `SKILL.md`'s
  `allowed-tools`, which has 31 Bash lines today. That list applies only when
  the user typed the command, so `permissions.md` also gains one settings rule
  and one Codex rule.
- **What that rule covers:** the driver would stamp the PR and post the
  `co-review` status under one approval. `SKILL.md` already grants both scripts
  one by one, so a typed `/co-review` gains no new power. A person who adds the
  settings rule does approve both at once.
- **Unchanged:** the push, posting a PR review, landing, custom reviewers, and
  the exact CLI reviewer lines all keep their own approvals.
- **Removed last:** rules for scripts only the driver calls. They sit in
  `SKILL.md` and `permissions.md`, so removing them waits until the trial
  closes.
- **Sandbox:** in PR modes every phase runs outside the sandbox, because each
  one reads GitHub, T3 or the shared trial store. In `--local` mode the driver
  can run sandboxed, except to start a trial pair or read a T3 reply. `next`
  always can.

Until PR 7 adds the grant, every phase runs without one: `prepare`,
`save-reply` and the opt-in phases. PRs 1 to 6 do not edit `SKILL.md`. In auto
mode the check decides, and it refused 5 of 4,125 co-review commands in the
count. A session that prompts asks once per phase.

## 5. Modes

| Mode                      | Moves in     | Notes                                                                                                                                                                                                                                                                                                       |
| ------------------------- | ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Default PR                | PR 1, then 7 |                                                                                                                                                                                                                                                                                                             |
| `--non-interactive`       | PR 1, then 7 | No phase returns `ask`. Each question takes the default `SKILL.md` gives it: no config means the built-in reviewers, a stale branch is logged and passed, an unapproved replacement model skips that reviewer. Only today's hard errors become `stop`. `/deliver-task` still gets a run ID and reviewed SHA |
| `--local`                 | PR 8         | Different input: the working tree and untracked files; no stamp or status                                                                                                                                                                                                                                   |
| Read-only, GitHub Actions | PR 9         | Read-only is one result of the pre-flight, so before PR 9 `prepare` returns the pinned details and stops                                                                                                                                                                                                    |
| `--post`                  | PR 10        | Different ending: vetting, line anchors, one posted review                                                                                                                                                                                                                                                  |
| Claude Code lead          | All PRs      |                                                                                                                                                                                                                                                                                                             |
| Codex lead                | All PRs      | Same script and state. The reconciler reply waits on the test in section 3                                                                                                                                                                                                                                  |
| claude.ai zip             | Stays        | It has no plugin scripts to drive. `CLAUDE-AI-NOTE.md` covers it                                                                                                                                                                                                                                            |

Until its PR lands, each mode stays on the written steps.

## 6. What gets removed

`SKILL.md` is 77,354 bytes against a limit of 77,414
(`scripts/validate.py:202`). PR 7 is where it shrinks:

- steps 2 to 5, and the mechanical halves of 6, 8 and 12, become one line per
  phase;
- the pre-flight section and most of the CLI detection text go, because the
  driver acts on those results;
- the four trial paragraphs go, because the driver makes those calls;
- each mode that has not moved yet keeps its full written steps, the shared
  ones included, in its own reference file. PRs 8 to 10 delete them there.

I expect 15 to 20 KB to go (inferred from section sizes). PR 7 lowers the limit
to the new size, so it cannot grow back. The judgment text stays: how to
review, how to grade, what to ask, and the output rules.

Expected commands per round fall from a median of 17 to about 9, plus one per
CLI reviewer (inferred). That is seven phase calls, a second `fix-check` before
staging, and the push. Each extra `collect` wait adds one.

## 7. The repo-access trial

**What needs an amendment** (verified from both protocols' `.ops.json` files):

| File                                                                                              | Amendment?                                                 |
| ------------------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| The core list: 25 files, including `co-review-trial.py`, the grader and the reconciler's brief    | Not touched by any PR here                                 |
| `SKILL.md`, `permissions.md`, `recording.md`, `coreview-dispatch.py`, `coreview-reviewer-gate.py` | Yes. Only PR 7 edits any of them, and only the first three |
| The driver, the PR guard, `co-review-record-inputs.py`, `routes.md`, `pr-guards.md`, `status.md`  | No                                                         |

So there is one batch: PR 7, with one `amend` run for each of the two
protocols, committed in that PR. CI fails without them
(`scripts/test_co_review_trial_registry.py`). PR 7 also updates
`scripts/test_co_review_trial_wiring.py`, which today requires the trial
paragraphs in `SKILL.md` and is not pinned. PRs 8 to 10 avoid a second batch
because PR 7 first moves their text into reference files that are not pinned,
and because removing the old permission rules waits until the trial closes.

**Could a mid-trial switch bias the comparison?** I see no direct route.
Verified: both arms start from the same `start` call with the same input bytes
and one shared deadline, and the live review uses only the diff arm. A driver
bug would hit both arms' inputs alike.

There is an indirect route. Verified: `_mishandled` in
`scripts/co-review-trial/driver.py` drops a pair's grade when the live review
never waited on the diff child, or when its output did not reach the
reconciler. `collect` and `record` own exactly those two steps. A driver bug
there loses pairs, and a driver that is better than hand assembly keeps more of
them. Either way the amount of missing data changes partway through. Live
timing would shift too. Both would show up by plugin version, which each pair
records.

`prepare` ends before any trial call, so it has no such route. That is why PR 1
can go live now and PR 7 is a question for the owner.

**Keeping the trial out of the driver.** The driver calls `candidates`,
`start`, `wait-diff`, `submit` and `appendix`, and acts on their exit codes. On
anything but success it uses the ordinary path. It holds no eligibility rules,
arm names, model names or targets. It is not added to the pinned files. When
the trial ends, those five calls are deleted.

**New reviewer models** need no driver change. Names, efforts and routes stay
in `coreview-dispatch.py` and `co-review-route.py`. The driver passes their
output through, and passes reviewer names as plain text.

## 8. Delivery

| PR | Points | What                                                                                   | Useful alone because                        | Live when                                  | Rollback                                                     |
| -- | ------ | -------------------------------------------------------------------------------------- | ------------------------------------------- | ------------------------------------------ | ------------------------------------------------------------ |
| 1  | 3      | `prepare` and `next` for default PR rounds, called from `pr-guards.md`                 | Replaces the stretch with the most refusals | On release                                 | Remove the paragraph in `pr-guards.md`                       |
| 2  | 1      | The transcript counter as a script, with the baseline above                            | Makes every later claim checkable           | On release                                 | Revert                                                       |
| 3  | 2      | The auto-mode test, then `save-reply`, called from `routes.md` for hosted reviewers    | Ends hand-copied reviews                    | On release, if the test passes             | Remove the call from `routes.md`                             |
| 4  | 3      | `launch`                                                                               | Usable in opted-in rounds                   | Opt-in                                     | Revert                                                       |
| 5  | 3      | `collect`                                                                              | Usable in opted-in rounds                   | Opt-in                                     | Revert                                                       |
| 6  | 3      | `record`, `fix-check`, `push`, `close`                                                 | Usable in opted-in rounds                   | Opt-in                                     | Revert                                                       |
| 7  | 3      | Switch and shrink `SKILL.md`, `permissions.md`, `recording.md`. **Owner amendment**    | Every default PR round uses the driver      | On release, after the owner's answer below | Revert, plus a second amendment if trial open                |
| 8  | 2      | `--local`                                                                              | Local rounds drop the written steps         | On release                                 | Revert, which restores the written steps in that mode's file |
| 9  | 2      | Read-only and GitHub Actions                                                           | Same, for those modes                       | On release                                 | Same                                                         |
| 10 | 3      | `--post`; remove text nothing uses, and old permission rules once the trial has closed | One path for every mode                     | On release                                 | Same                                                         |

Opt-in means `prepare --driver`: from then on the printed next step is a driver
phase. Without the flag, `prepare` ends by naming the written step to continue
from. Rehearse opt-in rounds only in repos the owner has not opted in to the
trial, so no pair is at risk.

PR 1 leaves one rough edge. `SKILL.md` still lists the separate commands, while
`pr-guards.md` and the script's output say they are done. PR 7 removes that.

**The measure.** Run PR 2's counter over seven days of rounds before and after:

- **PR 1:** refused commands that do `prepare`'s work fall from 86 a week to
  under 15. Adjust for the number of rounds in each week.
- **PR 7:** driver calls plus the push come to a median of 10 or fewer a round,
  against 17 co-review commands today. Count CLI reviewer launches apart. Rounds
  with a refusal fall from 38% to under 10%.

If PR 1 misses its mark, stop and find out why before PR 4.

## Questions for the owner

1. **When should rounds switch to the full driver (PR 7)?** Waiting until both
   trial cohorts close keeps the trial's live handling the same throughout, and
   may need no amendment. The cost is that rounds keep most of today's friction
   until then. Switching now helps sooner but changes how pairs can be lost
   partway through. **I recommend waiting.** PRs 1 to 3 still help in the
   meantime. I do not know when the cohorts will fill, so if that is months
   away, switching right after a clean rehearsal is the better choice.
2. **May one permission rule cover the driver's stamp and status posts?**
   **I recommend yes.** It is the same power the skill grants now, and pushes
   and PR reviews keep their own approvals. If no, `prepare`, `record` and
   `close` print those commands instead, which adds about five commands to a
   round. PR 1 needs this answer, because `prepare` posts the pending status.
