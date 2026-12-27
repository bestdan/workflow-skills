---
created: 2026-12-25
status: proposed
tracks: https://github.com/bestdan/dotfiles/issues/1711
---

# One driver for a co-review round

## Summary

A co-review round is a long chain of small scripts, and the agent retypes the
chain by hand every time. In one week of rounds on one machine, the median
round took 20 shell commands, counting those that name a co-review script or
file ("co-review commands" below) and the push. In 189 of 322 rounds at least
one of these, or another command doing `prepare`'s work, was refused
([baseline](../research/2026-12-26-co-review-round-baseline.md)).

I recommend one script, `scripts/co-review-round.py`, that runs the chain in
phases. Each phase stops where the agent or the owner has to do something, and
prints the next step. The script remembers the round, so the agent's commands
carry a run ID and little else. It calls the scripts that exist today and
copies none of their rules.

- **First useful result (PR 2, 5 points):** a `prepare` phase for ordinary PR
  rounds. It covers the stretch with the most refusals.
- **Whole job:** 10 small PRs, 30 points. Each phase replaces its own written
  steps in `SKILL.md` in the PR that adds it, so there is no single switch-over.
- **Accepted: the owner approved building it on 2026-12-26.** The front matter
  still says `proposed`, the only status the layout check allows a design.
- **Decided by the owner on 2026-12-26:** one permission rule covers the
  driver's PR stamp and status posts ([section 4](#4-permissions)).

In this document, **verified** means I read the code or ran a count, and
**inferred** means I did not test it.

## What is wrong today

Verified by counting this machine's Claude Code transcripts from 2026-12-18 to
2026-12-25, for the 221 rounds that reached `co-review-record-inputs.py finish`.
Codex-led rounds are not in the count.

**These are the first, provisional counts, and they are too low.** PR 1's counter
replaced them with the
[baseline](../research/2026-12-26-co-review-round-baseline.md) that
[section 7](#7-delivery) measures against. Keying on the text of the `finish`
command missed rounds whose agent held the script's path in a variable. The
counts below stay because the new counter does not repeat them: characters
typed, heredocs, and refusals by guard and by phase. The repo-access trial, which
[ended on December 25](../research/2026-12-25-repo-access-trial-closing.md),
adds about one command to the median.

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

| Option                                                                | Good                                                              | Bad                                                                                         |
| --------------------------------------------------------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| **A. Print next commands.** Each script prints the next exact command | Smallest change; removes `$` and quoting errors                   | Still about as many commands, and `SKILL.md` still has to explain every step                |
| **B. `prepare` only.** One script up to the saved diff                | Covers the stretch with the most refusals                         | Leaves most of the 20 co-review commands, the hand-copied replies, and the publishing chain |
| **C. Phased driver.** Phases cover the round, stopping for the agent  | Fewest commands; a lost session can resume; `SKILL.md` can shrink | Most work, and one file many steps depend on                                                |

**Recommendation: C, delivered so that B comes first.** If the work stops
after PR 2, the result is option B. The driver uses A's idea at every stop.

## 1. Phases and hand-backs

Each command is `python3 "<plugin>/scripts/co-review-round.py" <phase> --run <id>`
plus the arguments shown. Its last output line is one JSON object: `result`
(`ok`, `ask`, `again` or `stop`), `next`, and the absolute paths of any files.
`next` is either a literal command or one thing for the agent to do.

| Phase       | Takes                                                                                                                                                                                                                                           | Does, through existing scripts                                                                                                                                                                                  | Hands back                                                                                                                                                                            |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `prepare`   | The invocation arguments, plus answers to its questions on a rerun; no run ID yet                                                                                                                                                               | Reads config, saves PR details, runs the PR guard and pre-flights, saves the diff, starts the run record, posts pending (default and GitHub Actions rounds only, once the pre-flights have ruled out read-only) | The run ID, or a question (no config yet, stale branch, another worktree)                                                                                                             |
| `launch`    | Answers to its questions; the `book` gate's result; on a host-managed route, the route name and the host's catalog saved to a file; after a host refuses a launch, `--rejected <reviewer>` with the refreshed catalog, or `--failed <reviewer>` | Resolves reviewers, runs their gates except `book`'s, builds the input, saves the plan with the awaited bot in it, renders each command, scores complexity                                                      | One launch per reviewer, then "write your own review"; or a question (a replacement model, an unapproved custom command); or a step for the agent (the `book` gate, a catalog lookup) |
| `collect`   | Own findings file with its start and end times; one outcome per launched reviewer: finished (with the child ID if hosted), timed out or failed, plus the actual model when the host reports one                                                 | Waits for the bot, re-runs guard `dispatch`, fetches PR reviews and comments, classifies outputs, saves replies, checks completion, assigns blind labels, snapshots the tree                                    | The reconciler's input file, then "spawn the reconciler"                                                                                                                              |
| `record`    | The reconciler's child ID                                                                                                                                                                                                                       | Saves and validates its reply, checks for tree drift, runs `finish --record-only`, stamps, posts status                                                                                                         | The validated findings, then "present, ask, fix"                                                                                                                                      |
| `fix-check` | `--with-edits` after the first batch                                                                                                                                                                                                            | Runs guard `fix` with the saved push target                                                                                                                                                                     | Clear to edit or stage, or a block reason                                                                                                                                             |
| `push`      | The fix commit                                                                                                                                                                                                                                  | Runs guard `push`                                                                                                                                                                                               | The exact push command, which the agent runs under its normal approval                                                                                                                |
| `close`     | One file: the recommendation, final findings in reconciler order, consult calls, and open and post-release verification counts. With a fix commit, also the behavioural-fix count. Or `--declined`                                              | Checks the fix landed, runs `finish`, re-stamps, carries the pass                                                                                                                                               | The evidence and carry results, then "run shadow landing" when `references/shadow-landing.md` calls for it                                                                            |
| `abort`     | `--reason <text>`                                                                                                                                                                                                                               | Marks the round aborted; posts `failure` if this round posted pending                                                                                                                                           | Whether the status was posted                                                                                                                                                         |
| `next`      | A run ID, or a PR (from PR 7)                                                                                                                                                                                                                   | Reads state only                                                                                                                                                                                                | Where the round stands and the next step                                                                                                                                              |

The agent keeps every judgment: its own review, the reconciler spawn, the
consult, the owner's questions, the edits and the commit. The driver never
edits the tree, commits, pushes, merges or posts a PR review.

`prepare` asks its questions before it starts the run record or posts pending, so
an unanswered question leaves nothing to abort.

**No round leaves the status pending on purpose.** Once `prepare` has posted
pending, any phase that returns `stop` posts `failure` with its reason, through
the publish guard, when it still can. `abort` does the same for a stop that the
agent or a written step decides. An error the agent can fix and retry is not a
`stop`. If `record` fails only on the ledger, it still stamps and posts status.

**The bot wait moves into `collect`**, so it runs beside the reviews. `launch`
puts the awaited bot in the saved plan, because the recorder refuses a reviewer
the plan does not name, and `collect` records it as ran, skipped or timed out.
`prepare` saves the wait's deadline as it finishes, 15 minutes away or 20
unattended, because `await-pr-review.sh` restarts its clock on each call. The agent joins or cancels each reviewer
through its host before it reports an outcome: files alone do not show that a
reviewer has ended.

**The owner approves publication before `close`.** In an attended default round
the agent gives its recommendation and asks, with or without a fix commit. If
the owner declines, `close --declined` ends the round and publishes nothing. If
the owner reverses a decided item after the push, the recommendation becomes
`another round` and `close` skips the carry. Shadow landing stays an agent step
under its existing approval.

**If the PR merges around the push**, so that `push` reports `merged` or `close`
finds the fix did not land, the phase runs the `base-target` guard and hands
back the recovery in `references/pr-guards.md`. The agent does the cherry-pick
and the follow-up PR.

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
  codex has started. `launch` therefore renders it once and saves the line.
- If the harness refuses the line, the way back is a diff-only render, which
  itself records the review as diff-only. `launch` must not render it in
  advance. It prints `launch --run <id> --diff-only codex` as the step to take
  on a refusal.

The driver never reads or writes the owner's opt-in file. The recorder already
takes codex's `context` and route from what the access script saved.

**A rerun of `launch`** returns the saved line only for a reviewer with no
opening stamp or child ID for this run. For one that has started, it says so and
tells the agent to join it. The saved codex line has no such check of its own, so
returning it again could run codex twice.

**After a failure**, the agent reruns the same phase. A finished phase given
the same inputs returns its saved result, except `fix-check` and `push`, which
always run their live check again. `again` means no owner decision is
needed: a wait slice ended and the same command should run again, or `prepare`
found the PR in another worktree and the agent must enter it first. Unattended
runs get `again` too.

**After a lost session**, `next --run <id>` says where the round stands, and the
phase it names checks the live head. From PR 7, `next --pr <n>` finds the
unfinished run for that repo and PR; if there is more than one, it lists them and
asks. It waits for PR 7 because until then the written steps finish rounds
without telling the driver, so finished rounds would look unfinished.

**What PR 4 settled.** Every PR round waits for the same bot, so `launch` always
plans it and takes no bot argument. `launch` returns `again`, not `stop`, for what the
agent can put right: a guard that could not read the PR, the wrong checkout, or, when
the user is there, a dirty or moved one. A hosted launch's opening stamp comes before
the launch, so `--rejected` and `--failed` remove it, and are refused once the reviewer
has output. A rerun after `launch` finished checks the live PR only while something is
left to start.

**What PR 5 settled.** `collect` remembers its answers as `launch` does, and records
each reviewer that is ready even when another is not. A reviewer on record as finished
cannot become failed or timed out, or the reverse. A corrected child ID or model is
taken until the labels exist. After that no answer can change, because the recorder
never changes a label. One call waits at most eight minutes for the bot, then returns `again`. Labels
are shuffled, so a letter does not hint at a source. Everyone else who commented on
the PR, other bots included, gets a label the recorder counts as a human's, and so do
the awaited bot's reviews of earlier commits: neither is a reviewer of this round. The
packet quotes every source line by line, so a comment cannot pass for another section.
It names the saved diff rather than holding it. `--prereqs-ready-at` is not recorded:
the bot wait now overlaps the reviews, and `collect` sees only when both have ended.

**What PR 6 settled.** `record` answers `again` when a write fails, after making the
others, so that `ok` always means the ledger has the round. A rerun makes only the
missing writes. The grades can still change until the ledger write is first tried; from
then on `record` refuses another child and no longer reads the reply, because the ledger
never replaces a round. A PR that moved ends the round only while nothing is written.
`record` takes `--model`, because a T3 thread does not name the model that ran. It
returns the stamp's line as `summary`: the stamp and the carry in step 12 must repeat it.

**What PR 7 settled.** One decisions file serves `fix-check` and `close`. With it,
`fix-check` returns the overview's verdict, and `--with-edits` returns what changed, so
a round needs neither the separate roll-up nor the separate tree check. `fix-check` and
`push` end the round when the PR moved, merged or closed, or on another block the agent
cannot put right; a block on the checkout or on the push target is `again`. A
`fix-check` that passes forgets a fix commit that never reached the PR, so a withdrawn
fix does not keep the round from closing. A block that comes from the sandbox's
placeholder files names them. `push` takes the checkout's HEAD unless told otherwise,
and `close` remembers its decisions, so neither needs a shell variable. `close` answers
`again` when a write fails, as `record` does. With nothing pushed, a merged PR ends the round without publishing.
`next --pr` offers only rounds that began on the installed version and lists the others,
because rounds from before `close` existed left no sign that they had finished.

**What PR 9 settled.** `prepare` answers with the round's `mode`. A read-only and a
GitHub Actions round never use the checkout: `prepare` reads the diff by its two
commits and saves the PR's files at the head in `~/.claude/co-review-captures`, and
each later phase names that folder as the only place to read them. It is outside
`co-review-input`, because agy may read all of that folder. A guard block prints a
`prepare --read-only` line for the user to choose, so a closed PR can be reviewed too.
A read-only round takes the default reviewers when none are configured, without asking.
`record` ends it, and afterwards only `record` and `fix-check` still answer. In both
modes `fix-check` gives only the verdict, and refuses a finding marked `fixed`. A
GitHub Actions round whose coverage failed closes without final evidence.

**What PR 10 settled.** A `--post` round has one more phase, `post`, between `fix-check`
and `close`. It checks the comments' lines, builds the review and returns `ask` with all
of it. Only `post --approved` prints the command that posts the review, which the agent
runs under its own approval. A round that starts as `--non-interactive` gets the command
at once, as before. `record` writes only the ledger, and the stamp now follows the
review: the written steps used to stamp someone else's PR before the user had approved
anything on it. `close` looks for the review on the PR before it stamps, so a post that
failed leaves no stamp, and `close --declined` ends a round with nothing posted.

The driver first learns a hosted reviewer's ID when `collect` runs, and saves it
then. If the session is lost before that, the agent finds the
child in its host's list or starts that reviewer again.

## 2. The state file

Verified: `co-review-record-inputs.py` already keeps
`~/.claude/co-review-input/record/<run_id>.inputs/`. It holds `meta.json` and
`mapping.json`, replaces files atomically, takes a per-run lock, and refuses to
change a saved decision.

The driver adds one file there, `round.json`. It holds only what the recorder
does not:

- which phases finished, with a hash of each one's inputs;
- how the round ended: completed, declined, aborted, or handed to the written
  steps;
- whether pending was posted, and the bot wait's deadline;
- the checkout path and the resolved arguments;
- a copy of the config, and the path it came from;
- the PR's URL and head branch, which `abort` needs and `meta.json` lacks;
- the rendered launch lines, child IDs, launch times, and the saved push target.

The saved PR details, diff and resolved arguments sit outside that folder, in
`~/.claude/co-review-input/`, because `mapping.json` names who is behind each
blind label and the reconciler is handed paths to read.

PR number, head, base, mode, reviewer plan and labels stay in `meta.json` and
`mapping.json`. The driver uses its own lock file, because `finish` takes the
recorder's lock itself.

A phase refuses to run when:

- an earlier phase has not finished; it names that phase;
- its inputs differ from the ones it finished with. `fix-check` and `push` are
  exempt, because a round calls them more than once. So is
  `launch` with `--diff-only codex`, `--rejected <reviewer>` or
  `--failed <reviewer>`. The last two pass a host's refusal to
  `co-review-route.py select`. Each changes only that reviewer's saved launch;
  reviewers already launched keep theirs, and their deadlines;
- the PR's live head is not the one this phase expects (the reviewed SHA, or the
  saved fix SHA after the push), or its base branch changed. The base branch's
  tip must match only in `prepare`, `launch` and the guard re-run after the bot
  wait. GitHub Actions pins it throughout, and a read-only round checks it only in
  `prepare`. The existing PR guard decides this,
  and the driver calls it where `SKILL.md` calls it now. With a fix commit,
  `close` runs the landed check first, so a PR that merged around the push goes to
  the recovery in section 1 instead of this refusal;
- the plugin version differs from `co_review_version` in `meta.json`. The driver
  says to start a new round;
- it runs from a different checkout than `prepare` did.

`abort` and `next` are exempt from all of these. `next` only reads state, and
`abort` uses the saved PR identity and posts only through the publish guard. It
also posts only when the newest co-review status is this round's own pending,
which it finds by the run ID in the status description, so it leaves a pass or a
newer round's status alone. The check and the post are separate calls, so a
status posted between them can still be overwritten.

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

| Child                        | Source                                            | State                                                                                                                                                                 |
| ---------------------------- | ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Claude sub-agent             | `~/.claude/projects/…/subagents/agent-<id>.jsonl` | Verified: the reply is there. In 289 reconciler transcripts it was a `SubagentHandback` call 257 times and final text 32 times, so the reader must handle both        |
| T3 child thread              | `t3 thread show <id> --json`                      | Verified: returns message text for my own thread, outside the sandbox. Finished children's reviews copied in all four cases below                                     |
| Codex sub-agent (Codex lead) | Codex's session files                             | Verified: the driver takes the reply. The launch prompt is saved encrypted, so the child is bound [by name and a repeated marker](#binding-a-codex-sub-agent) instead |

The copy must bind to the run. The driver does not see the child start, so it
checks the child's launch prompt. Every prompt the driver prints carries a marker
line with the run ID, the role or reviewer name, and the attempt number, and a
child whose launch prompt lacks the expected marker is refused. The input file's
path would not do: reviewers normally share one file, so two swapped child IDs
would pass and credit findings to the wrong reviewer. The reconciler's marker
names no reviewer, so it stays blind. Until `launch` and `collect` exist, the
written steps add the marker (PR 3).

The child must also have finished, and a reconciler reply must pass
`co_review_verdicts.py`. A partial reply is refused.

**Test before relying on it.** Before PR 3, nobody had checked that auto mode
allows a plugin script to do this copy. In the review of
[PR #2186](https://github.com/bestdan/workflow-skills/pull/2186), which added
this document, auto mode allowed one hand-written script to copy the
reconciler's reply by ID. That is a single case.
PR 3 starts with that test, on a throwaway PR:

1. `/co-review` typed by the owner;
2. co-review started by the model;
3. a delivery run in a T3 child thread;
4. a Codex lead with its own approval reviewer.

Each case also checks that the prompt binding works for that kind of child.

Results, each from the PR 3 branch's own copy of the plugin on a throwaway PR:

| Case                    | T3 child                                      | Claude sub-agent (reconciler) | Round                                                                                      |
| ----------------------- | --------------------------------------------- | ----------------------------- | ------------------------------------------------------------------------------------------ |
| 1. Typed by the owner   | Allowed, `agy` and `copilot`                  | Allowed                       | [#2219](https://github.com/bestdan/workflow-skills/pull/2219), `2026-12-26T20-31-50Z-df49` |
| 2. Started by the model | Allowed, `agy` and `copilot`                  | Allowed                       | [#2217](https://github.com/bestdan/workflow-skills/pull/2217), `2026-12-26T20-15-04Z-a115` |
| 3. T3 child thread      | Allowed, `agy`                                | Allowed                       | [#2218](https://github.com/bestdan/workflow-skills/pull/2218), `2026-12-26T20-15-24Z-9e7f` |
| 4. Codex lead           | Approved, `agy`, `copilot` and the reconciler | None in this round            | [#2220](https://github.com/bestdan/workflow-skills/pull/2220), `2026-12-26T20-22-39Z-656d` |

Every marker was accepted. In case 2, one reviewer's ID given under the other's
name was refused.

In case 1 the typed command's grant named the installed plugin's path, not the
branch copy that ran, so the check allowed those commands without the grant.

In case 4 Codex's own approval reviewer approved each command. The orchestrator
agent, not the owner, sent the message that started it. Its reconciler ran as a
T3 child. The [Codex-led test round](#the-codex-led-test-round) covers a native Codex
sub-agent.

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

### The Codex-led test round

**The first round failed: the driver could not take the lead's own sub-agents.** Issue
[#2241](https://github.com/bestdan/workflow-skills/issues/2241) fixed that, and
[the second round](#the-second-codex-led-round) passed. On
2026-12-27 one lead ran every phase on plugin 2.337.0 (codex-cli 0.180.0), as run
`2026-12-27T18-01-38Z-ebc4` on the throwaway
[PR #2235](https://github.com/bestdan/workflow-skills/pull/2235). It reached `close`
only because the reconciler was run again as a T3 child. The ledger write, the PR stamp
and the status were made. The status is `failure`, because the `codex` review could not
be taken.

| Question                                                   | T3 child                              | Codex's own sub-agent                                                                                                             |
| ---------------------------------------------------------- | ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Does the driver take the reply without retyping?           | Yes: `agy`, `copilot`, the reconciler | No: `collect`, `save-reply` and `record` each exit 2 on the ID, with no JSON line                                                 |
| Is a child launched without the marker refused?            | Yes: `again`, naming the missing line | Nothing was saved, but only because its ID was rejected. The marker was never checked                                             |
| Does `save-reply` run under Codex's own approval reviewer? | Yes: approved both times              | Not answered: the two `save-reply` calls for these children ran without a request, and failed on the ID before they read anything |

There were two causes:

- **The marker cannot be read**
  (issue [#2240](https://github.com/bestdan/workflow-skills/issues/2240)). Codex saves the
  message given to `spawn_agent` encrypted, in the lead's file and in the child's. The
  child's file does name the lead's session and the child's task name in plain text. The
  [binding below](#binding-a-codex-sub-agent) uses them, which settles that issue.
- **The driver had no reader for these children**
  (issue [#2241](https://github.com/bestdan/workflow-skills/issues/2241)). It
  rejected the ID `spawn_agent` returns, such as `/root/reconciler`. The reply itself was in
  the child's session file as plain text.

Every driver phase that asked for approval got it from Codex's approval reviewer, and none
was refused. Codex's sandbox did not cause a `dirty-checkout`.

The round was not quite a default one. This repo is opted in to repo access, so `launch`
gave `codex` a command line. The lead ran `launch --diff-only codex` to get a hosted
reviewer to test. The repo-access line is therefore untested under a Codex lead on the
driver.

### The second Codex-led round

**A Codex lead with no T3 ran a default round to `close` with its own sub-agents.** On
2026-12-27 one `codex exec` lead (codex-cli 0.180.0, its normal approval and sandbox
settings) ran the issue #2241 branch's copy of the plugin, as run
`2026-12-27T21-43-16Z-b6b0` on the throwaway
[PR #2246](https://github.com/bestdan/workflow-skills/pull/2246). It ran eight driver
commands. Codex's approval reviewer allowed each one.

| Check                                             | Result                                                                                                                         |
| ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| A `codex` child given the prompt marked for `agy` | `collect` returned `again`: `the child had another prompt`. The reviewer's output file did not exist afterwards                |
| Recovery                                          | The same answer held attempt 2. The lead started it with `spawn_agent`, and the next `collect` took its reply. Nothing used T3 |
| Native reconciler                                 | `record` took its reply on attempt 1 and made the ledger, stamp and status writes                                              |
| `close`                                           | `ok`. The lead was told to defer every finding, so there was no fix commit                                                     |

Not covered by this round: `push` under a Codex lead, the request to repeat a missing
marker, a new session taking over, and the repo-access line, which the lead was told to
decline. The middle two have unit tests with hand-written session files. The other modes
have not been run under a Codex lead.

A default round led by Claude Code, with the same copy on the same PR, also reached
`close`, with three CLI reviewers, a fix commit and a push (run
`2026-12-27T21-47-30Z-48f9`).

### The third Codex-led round

**An ordinary co-review request took a Codex lead with no T3 through a default round to
`close`, with a fix commit and a push.** On 2026-12-27 `codex exec` leads (codex-cli 0.180.0,
their normal approval and sandbox settings, no T3 variables) ran the issue #2248 branch's
copy of the skill on the throwaway
[PR #2249](https://github.com/bestdan/workflow-skills/pull/2249). The requests named the
skill's path, because the installed copy is an older release, and said nothing about the
driver.

| Mode                | Run                         | How far it got                                                                                                                                                                                             |
| ------------------- | --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Default             | `2026-12-27T23-12-26Z-02de` | `close`. Native `agy`, `copilot` and reconciler children, seven fixes in one commit, and `push`. The user answered three questions: a stand-in model for `agy`, one for `copilot`, and approval to publish |
| `--non-interactive` | `2026-12-27T23-25-35Z-3c0c` | `close`, on the fix commit, with status `success`. `agy` and `copilot` were skipped, because Codex does not serve their models and nobody could approve another                                            |
| Chat-only           | `2026-12-27T23-27-46Z-77b5` | Its end, the report at step 9                                                                                                                                                                              |
| `--post`            | `2026-12-27T23-25-24Z-d3ed` | `close --declined`. The user was shown the review and declined it, so nothing was posted                                                                                                                   |
| `--local`           | `2026-12-27T23-28-29Z-59bc` | `close`, with two fixes left uncommitted                                                                                                                                                                   |

**The repo-access line ran as printed** in the unattended, chat-only and `--local` rounds, and
the run's saved state says `context: repo`. codex opened no file in any of them. In the first
round it did not run: the owner's own Codex instructions name a wrapper for the codex reviewer,
and the lead used that instead. The wrapper gives codex only the diff, and the round recorded
that. `routes.md` now says to run an entry with `repo_access` as printed, and to tell the user when
their own instructions require a wrapper.

An earlier chat-only round, `2026-12-27T23-25-26Z-5fdc`, stopped before `record`. Its request
said to change nothing, and the lead took the ledger to be covered by that.

A default round led by Claude Code, with the same copy on the same PR, also reached `close`,
with three CLI reviewers, a fix commit and a push (run `2026-12-27T23-33-27Z-0aae`).

Not run under a Codex lead: `--github-actions`, which needs a PR that GitHub Actions opened;
posting a `--post` review; the request to repeat a missing marker; and a new session taking
over a lost round. The last two have unit tests with hand-written session files.

### Binding a Codex sub-agent

**Decided by the owner on 2026-12-27: a Codex lead may use its own sub-agents, and the
driver binds each one by its name and by a marker line repeated in its reply.** Requiring
T3 children would have needed no new reader, but the owner runs Codex where there is no T3.
Nothing here may depend on T3, including the way out of a refusal. T3 children stay allowed
under a Codex lead and keep the launch-prompt check. The rules below are for native children
only. Issue
[#2241](https://github.com/bestdan/workflow-skills/issues/2241) built this.

For a Codex lead, `launch`, `collect` and `record` print three more things for each native
child they tell the lead to start, a relaunch included:

- **The task name**: the reviewer or role, the attempt, and the first 12 hex digits of the
  SHA-256 of the marker line, such as `agy_1_4b68770ab4a3`. The reviewer or role is
  lowercased, and each character outside `[a-z0-9_]` becomes `_`. The digest is taken from
  the unchanged marker line, so it carries the run ID.
  It also keeps two reviewers apart when their names differ only in characters that a task
  name cannot hold.
- **`fork_turns` set to `none`**. The default is `all`, which gives the child the lead's
  whole conversation, so a reconciler would not be blind.
- **A request to start the final message with the marker line**, in the prompt itself.

The driver takes a reply only when all of these hold. Anything else is refused and nothing
is saved:

1. Exactly one session file has this child's `agent_path`, with `session_id` equal to
   `CODEX_SESSION_ID` and `parent_thread_id` equal to `CODEX_THREAD_ID`. Codex sets both
   variables for each command the lead runs, so the lead never types them.
2. The last part of `agent_path` is the name the driver expects for that run, role or
   reviewer, and attempt.
3. The child's own `session_meta`, the first line of the file, has no `forked_from_id`.
4. Its latest turn has completed.
5. The first line of its last message is the expected marker. The driver removes that line
   before it uses the reply, so the reconciler's array still parses.

The name alone is not enough. The name and the prompt are separate arguments to
`spawn_agent`, so a lead can give one reviewer's prompt to a child with another's name. The
repeated line ties the reply to the prompt, as the marker in the launch prompt does for
other children. Like that marker, this catches mistakes, not a lead that sets out to
deceive the driver.

**After a refusal**, the lead stays in Codex:

- When check 4 fails because the child is still running, it waits for the child to finish
  and runs the same command again, with the same attempt.
- When only the marker line is missing, it asks the same child, once per attempt, to send
  its whole final message again, starting with the marker line from its own launch prompt.
  That request, and the `next` text the driver prints for it, must not quote the marker or
  name its reviewer, role or attempt. A child with the wrong prompt could copy it and pass
  check 5.
- Otherwise it launches the child again as the next attempt. That includes a child that
  stopped without completing its turn, a marker line that is there but wrong, and a second
  reply without one. Codex refuses a name already used in that session, so the same attempt
  cannot be launched twice.
- Codex writes `turn_aborted` when a child is interrupted or its lead is terminated, and the
  driver reads that as stopped. A child whose Codex process died leaves an open turn, which
  looks the same as one still running. When `list_agents` no longer shows it, the lead says
  so with `--stopped`.
- The first two steps apply to the relaunched child as well. If it then reaches a refusal
  that would call for another launch, the reviewer is recorded as failed. For the
  reconciler, the review is incomplete, as step 8 of `SKILL.md` says.

A new session that picks up a lost round cannot take native children the earlier lead
started, because check 1 ties them to that lead. It launches them again as the next attempt.
The attempt number goes up, but this does not use the one relaunch allowed after a refusal.
It does not give another either: each reviewer, and the reconciler, gets one such relaunch per
round, whichever session leads.
Resuming the original lead keeps its session ID, so its children are still accepted.

**Evidence.** On 2026-12-27, with codex-cli 0.180.0, a throwaway read-only script made
checks 1 and 2 and reported the rest. Three leads ran it: two under `codex exec` and one in
a T3 thread. One of the first two was then resumed.

| Case                                                               | Result                                                                                         |
| ------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- |
| Right run, reviewer, attempt and lead                              | Accepted, under `codex exec` and in T3                                                         |
| Another run, another reviewer, another attempt                     | Each refused: the name differs                                                                 |
| Another lead's child with the same path                            | Refused: the session differs. With the same name in two sessions, each lead found only its own |
| Right name, another reviewer's prompt                              | **Accepted by the name**. The marker line in the reply showed the mismatch                     |
| Name with a capital, `-`, `:` or `.`                               | Refused by `spawn_agent`: only lowercase letters, digits and underscores                       |
| Name of 200 characters                                             | Allowed. The 0.180.0 source checks no length                                                   |
| Name used again in the session, before and after resuming the lead | Refused by `spawn_agent`: `already exists`                                                     |
| Follow-up to a finished child                                      | Same file and name. The new reply becomes the last one, without the marker unless asked for    |
| Lead resumed with `codex exec resume`                              | Same session ID, and its earlier child was still accepted                                      |
| Child started with `fork_turns` set to `all`                       | `forked_from_id` is set, and the file also holds a second `session_meta`                       |

All three children asked to repeat the marker line did so. That is too few to say how often
one will forget.

**What this rests on:**

- I found no documented way to keep the prompt readable, and the 0.180.0 source always declares
  it encrypted. The release notes for 0.177.3 to 0.180.0 mention no change to that.
- Codex says its [transcript format](https://learn.chatgpt.com/docs/hooks) is not a stable
  interface. I found the two variables in its source, not its docs. If either changes, the
  checks must refuse the child, never skip a check.
- Codex's `SubagentStop` hook gives the reply and the child's transcript path, but neither
  the task name nor the prompt, and the user must trust the hook first. It would not remove
  the need to read the file.
- Not tested: a lead that is itself a sub-agent, and a Codex setup that runs the older
  multi-agent tools, which take no task name. The driver must refuse children of the
  second kind.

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
  settings rule does approve both at once. The owner agreed to this on
  2026-12-26. The alternative was for `prepare`, `record` and `close` to print
  those commands, which adds about five commands to a round.
- **Unchanged:** the push, posting a PR review, landing, custom reviewers, and
  the exact CLI reviewer lines all keep their own approvals. So does the
  `coreview-codex-access.py` line, which the agent runs itself.
- **Removed last:** rules for scripts only the driver calls. Modes that have not
  moved yet still call them, so they go in PR 10.
- **Sandbox:** in PR modes every phase runs outside the sandbox, because each
  one reads GitHub or T3. In `--local` mode the driver can run sandboxed, except
  for `fix-check` and `push`, whose guard asks GitHub for the default branch, and
  to read a T3 reply. `next` always can. The `book` reviewer's gate must run
  sandboxed, to test the environment its sub-agent will use, so when `book` is
  configured `launch` first returns that line as `next`, before it saves the plan,
  and the agent reruns `launch` with the gate's result. That is an agent step, not
  an owner question, so it also happens unattended.

In auto mode the check decides where no grant applies, and it refused 5 of 4,125
co-review commands in the count. A session that prompts asks once per phase.

## 5. Modes

| Mode                      | Moves in    | Notes                                                                                                                                                                                                                                                                                                       |
| ------------------------- | ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Default PR                | PRs 2 to 7  |                                                                                                                                                                                                                                                                                                             |
| `--non-interactive`       | PRs 2 to 7  | No phase returns `ask`. Each question takes the default `SKILL.md` gives it: no config means the built-in reviewers, a stale branch is logged and passed, an unapproved replacement model skips that reviewer. Only today's hard errors become `stop`. `/deliver-task` still gets a run ID and reviewed SHA |
| `--local`                 | PR 8        | Different input: the working tree and untracked files; no stamp or status                                                                                                                                                                                                                                   |
| Read-only, GitHub Actions | PR 9        | Read-only is one result of the pre-flight, or the user's choice after a block. Unattended, it returns `stop`, as before                                                                                                                                                                                     |
| `--post`                  | PR 10       | Different ending: vetting, line anchors, one posted review                                                                                                                                                                                                                                                  |
| Claude Code lead          | All PRs     |                                                                                                                                                                                                                                                                                                             |
| Codex lead                | Issue #2248 | Every mode, with `--route codex`, or `--route t3` for a lead that launches T3 children. What differs from a Claude lead is in `skills/co-review/references/routes.md` under "When Codex leads". [The third round](#the-third-codex-led-round) shows what has been run                                       |
| claude.ai zip             | Stays       | It has no driver to run. Its `CLAUDE-AI-NOTE.md` sends the reader to step 8, and holds the grading steps itself                                                                                                                                                                                             |

Every mode has now moved. The written steps are gone, and so is the `save-reply` command,
which only they used.

## 6. What gets removed

`SKILL.md` is 75,034 bytes, and its limit is set to exactly that
(`scripts/validate.py:202`). So every PR that edits it must shrink it, and each
one lowers the limit to the new size.

- As each phase ships, its written steps in `SKILL.md` become one line for the
  phase. Steps 2 to 5, and the mechanical halves of 6, 8 and 12, go this way.
- Modes that have not moved yet still need those steps. They move
  into one reference file, `references/written-steps.md`, which only those modes
  and Codex leads read. PRs 8 to 10 empty it.
- The moved steps need one change. The plugin path is filled in only inside
  `SKILL.md`, so a copied command would run `/scripts/…`. `SKILL.md` keeps one
  rendered plugin path and says who reads the file, and the file says to use that
  path. References that point at a removed step's path, such as `complexity.md`,
  change in the same PR.
- The pre-flight section and most of the CLI detection text go, because the
  driver acts on those results.
- The blind-packet and judging rules in step 8 stay, for the claude.ai zip and as
  the reconciler's fallback contract.

I expect 15 to 20 KB to leave `SKILL.md` (inferred from section sizes). The
judgment text stays: how to review, how to grade, what to ask, and the output
rules.

At least three tests read `SKILL.md`'s text and will need edits as steps move:
`scripts/test_coreview_pr_guard.py`, `scripts/test_reconciler_mirror.py` and
`scripts/test-coreview-rule-drift.sh`.

Expected co-review commands per round fall from a median of 20 to about 10, plus
one per CLI reviewer (inferred). That is seven phase calls, a second `fix-check`
before staging, the agent's own tree check before a fix commit, and the push.
Each extra `collect` wait adds one.

**New reviewer models** need no driver change. Names, efforts and routes stay
in `coreview-dispatch.py` and `co-review-route.py`. The driver passes their
output through, and passes reviewer names as plain text.

## 7. Delivery

| PR | Points | What                                                                                                                                                                                                                          | Useful alone because                        |
| -- | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------- |
| 1  | 1      | The transcript counter as a script, counting every started round, and a new baseline                                                                                                                                          | Makes every later claim checkable           |
| 2  | 5      | `prepare`, `abort` and `next --run` for default PR rounds, the permission rule, and `written-steps.md` for the other modes                                                                                                    | Replaces the stretch with the most refusals |
| 3  | 2      | The auto-mode test, then `save-reply` for hosted reviewers and the reconciler. The written steps (`routes.md`, `book.md` and step 8) put the marker in each prompt until `launch` and `collect` do                            | Ends hand-copied reviews                    |
| 4  | 5      | `launch`, including codex with repo access, host refusals and custom-command approval                                                                                                                                         | Replaces steps 4 and 5                      |
| 5  | 5      | `collect`, including the bot wait and per-reviewer outcomes; it takes over `save-reply` for reviewers                                                                                                                         | One wait and one reconciler packet          |
| 6  | 2      | `record`, which takes over `save-reply` for the reconciler                                                                                                                                                                    | One command from verdicts to status         |
| 7  | 3      | `fix-check`, `push`, `close` and `next --pr`                                                                                                                                                                                  | Default PR rounds are fully on the driver   |
| 8  | 2      | `--local`                                                                                                                                                                                                                     | Local rounds drop the written steps         |
| 9  | 2      | Read-only and GitHub Actions                                                                                                                                                                                                  | Same, for those modes                       |
| 10 | 3      | `--post`; delete `written-steps.md` once Codex leads have passed their test round; remove the calls the driver absorbed from the other references and reviewer files, then their rules; update `permissions.md` and `/doctor` | One path for every mode                     |

`save-reply` stays its own command until PR 10, for the modes and hosts still on
the written steps. PR 10 also keeps the rules for lines the agent still runs:
`date`, the input lock, codex access, and the tree check before a fix commit. If
Codex leads have not passed their test round by then, `written-steps.md` stays. **They had
not when PR 10 merged, so it kept the file.** They passed
[the second round](#the-second-codex-led-round) once issue
[#2241](https://github.com/bestdan/workflow-skills/issues/2241) added the reader. Issue
[#2248](https://github.com/bestdan/workflow-skills/issues/2248) then moved them to the driver,
moved the items the claude.ai zip uses into its own note, and deleted the file.
The 10 PRs and 30 points above leave out the Codex wrapper fix (PR
[bestdan/dotfiles#1784](https://github.com/bestdan/dotfiles/pull/1784)), the Codex test
round (issue [#2203](https://github.com/bestdan/workflow-skills/issues/2203)) and the two
fixes that round showed are needed (issue
[#2240](https://github.com/bestdan/workflow-skills/issues/2240) and issue
[#2241](https://github.com/bestdan/workflow-skills/issues/2241)).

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

**The measure.** Run PR 1's counter over seven days of rounds before and after.
Count started rounds by run ID, from `co-review-record-inputs.py init` or
`co-review-round.py prepare`, and report completed and abandoned ones apart. A
count keyed on `finish`, like the first one, would lose nearly every round once
the driver runs `finish` itself. Both targets compare with
[PR 1's baseline](../research/2026-12-26-co-review-round-baseline.md):

- **PR 2:** refused commands that do `prepare`'s work, per round, fall by at
  least 80%. The baseline is 184 over 322 rounds, or 0.57 a round, so the target
  is 0.11 or fewer.
- **PR 7:** co-review commands plus the push come to a median of 10 or fewer a
  round, from 20. Both periods count every shell command the agent
  types that names a co-review script or file, and report CLI reviewer launches
  apart. Rounds with a refusal fall to under 10%, from 59%.

If PR 2 misses its mark, stop and find out why before PR 4.
