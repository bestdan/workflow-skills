# The test review

A repository can ask co-review for a second review, of its tests alone, by an agent
that did not write the change. Co-review does only what is the same everywhere. The
repository owns the rules, the form of the result and the command that judges it.

`launch` and `close` look for `.github/test-review.md` on the PR's base branch. With no such
file `close` says `not applicable`, and the round is as it was. The file is never read from the
PR, or a change could rewrite the rules for its own review.

## When it runs

It starts early, so that its findings can share the round's fix commit. Only a review
of the final commit is posted.
[Why](../../../dev_docs/decisions/2026-12-30-start-the-test-review-beside-the-code-review.md).

- **Early, beside the code reviewers.** `launch` looks for the rules file, and offers
  `test-review --early` if it is there. It reviews the commit that the round reviews. It
  posts nothing, and is never a pass.
- **Last, on the commit that the round leaves the PR at.** That is the fix commit if
  there is one. The PR guard checks the head and the base branch at each step and
  just before the comment. If either moved, the review is `not done`.
- **Not last while another round is recommended,** because that round can push again,
  and begins with an early review of its own. Run it then only if no other round will
  follow.
- **In default and `--github-actions` rounds,** attended or not. Never under
  `--local`, `--post` or a read-only review, and not when the user declined to publish.

It never changes the round: the stamp, the evidence and the `co-review` status are
already published when the last one ends.

### The early review

**The round never waits for it.** Take its steps in the background. What it finds goes by
when it arrives:

| The early review ends        | What happens                                                                                                                                                        |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Before the fix commit        | The author fixes its findings in that commit, and counts them in `test_review_fixes`. `close` then takes only `another round`, because nobody has reviewed that fix |
| After it (`late`)            | The author reads the findings at once. Any that the new head still has go into a new commit and a new round, and a final review that is running stops               |
| With nothing found           | The round goes on. This is not a pass                                                                                                                               |
| Not at all, or with an error | The round goes on. The final commit gets a new review                                                                                                               |

A judge that fails a draft only because a check is `pending` also ends as `findings`. If
`output` then has nothing for the author to clear, the count is 0.

Its findings skip the reconciler. The agent gave its proof, and the repository's own command
has judged it.

**If the commit does not change, the final review goes on from the early one.** It is not run
twice. The same agent finishes its result with what the checks saved, or the result is
posted as it is if it already had that. A new review starts instead if the round pushed a
fix, or if the base branch has moved, because the rules and the judge can be others then.

## What happens

`test-review --run <run_id>`, with `--early` for the early one, gives one step at a time.

1. It makes four copies, none with a remote to push to: the old version, the new
   version, one of the new version for the judge to run in, and one of the base branch
   as it is now. The reviewing agent must not change the last two.
2. You run `co-review-test-review.py start`. It sets the copies up and runs the judge
   with no result. If the judge needs none, the review ends here as `not needed`.
3. You start a fresh agent with the prompt it gives. The prompt holds the rules, both
   versions and, if the checks that the rules name have ended, the files they saved. It
   does not hold the PR's text, a commit message or anything that this round found.
   [Keep it to its time](#the-agents-time).
4. If those checks had not ended, the agent's result is a draft. The early review stops at
   step 5 with it. The final one waits for the checks, unpacks what they saved, and has
   the same agent finish. It stops early if a named check never started and GitHub
   Actions has nothing left to do.
5. You run `co-review-test-review.py check`, which has the judge read the result. A
   result that it refuses goes back to the agent once.
6. The final review posts the result as a new comment. The early one gives the author
   what the judge said, in `output`.

`state` ends as `posted`, `not needed`, `not applicable` or `not done`. For `not done`
nothing is posted, so the repository's own check stays red. When the reason was only
a late check, `test-review --run <run_id> --restart` tries again without a new round.
The early one ends as `findings` or `no findings` in place of `posted`.

`summary` gives the time that the agent and the judge took, and the time spent only
waiting for checks. The first includes any correction.

### The agent's time

**An agent that is stuck reports nothing.** One that waits for an approval does not fail, so
nothing ends the wait unless you do. The step that starts the agent also gives you a
`co-review-test-review.py wait` command. It ends when `review_minutes` are over, or a minute
after the agent has handed over its result. Then cancel the agent and give `--timed-out`.
One whose agent you have reported as ended says that there is nothing to do.

| You are                       | What holds the limit                                                                                                        |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| Claude Code, also in T3 Code  | The end of `wait`, in the background, starts a new turn for you, even while the agent waits for an approval                 |
| Codex                         | You do. Do not count on the end of a background command to wake you: give each `wait_agent` a `timeout_ms` inside the limit |
| Any, with the agent in a call | Nothing. You are blocked until it ends, so never start it that way. In Claude Code that is `run_in_background: false`       |

No harness stops the agent by itself, and the driver cannot: it can only tell you to.
[Why it works this way](../../../dev_docs/decisions/2027-01-01-wake-the-lead-when-the-test-reviewer-is-stuck.md).

**A result that was handed over still counts.** The agent's last command is `done`, which
records the result as it is then. With `--timed-out`, the driver takes a result only if it
has not changed since, and has the judge read it like any other. Anything else is `not
done`, and so is a finished draft whose agent did not hand it over again with the checks.

**The tool undoes the planted bugs.** When the agent has ended, and before the judge or
another agent uses the two copies, the driver puts back every file that `setup` left,
and deletes new ones. It leaves files that git ignores, such as installed packages, as they
are. So the agent has nothing to tidy up, and needs no git command that could ask for an
approval.

## The rules file

Front matter for co-review, then the rules for the reviewing agent, in any form:

```markdown
---
checks:
  - unit-mutants
artifacts:
  - mutants
setup: npm ci
judge: node "$TEST_REVIEW_BASE/scripts/judge.mjs" "$TEST_REVIEW_RESULT" --mutants "$TEST_REVIEW_FILES/mutants/mutants.json"
wait_minutes: 20
---

Hunt for checks that the change loses. …
```

| Key              | Holds                                                                             |
| ---------------- | --------------------------------------------------------------------------------- |
| `judge`          | The command that judges a result. The only key that is required                   |
| `checks`         | The names of the checks to wait for, as the PR shows them                         |
| `artifacts`      | The GitHub Actions artifacts to give the agent, saved by the runs of `checks`     |
| `setup`          | A command to run first in each copy but the base branch's                         |
| `wait_minutes`   | How long to wait for `checks`. Default 20, at most 60                             |
| `review_minutes` | [How long the agent has](#the-agents-time), for each step. Default 30, at most 90 |
| `judge_minutes`  | How long one run of `judge` has. Default 10, at most 30                           |

A list has one `- item` on each line. Any other value is the rest of its line, as it
stands. An unknown key is refused.

Both commands run with `bash -c` from the root of a copy. `judge` runs in a copy of the
PR's head, where `origin/<base branch>` and `origin/<default branch>` are refs. They get
`PATH`, `HOME`, `TMPDIR`, the locale, `USER` and `SHELL`, and:

| Variable                   | Holds                                                                                                                                  |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `TEST_REVIEW_RESULT`       | The result's file. It does not exist when `start` runs the judge                                                                       |
| `TEST_REVIEW_FILES`        | A folder with one folder for each artifact, by its name                                                                                |
| `TEST_REVIEW_OLD`          | The old version, where the PR starts from its base branch                                                                              |
| `TEST_REVIEW_BASE`         | The base branch as it is now, which nobody has changed                                                                                 |
| `TEST_REVIEW_COMMIT`       | The commit under review                                                                                                                |
| `TEST_REVIEW_BASE_BRANCH`  | The branch that the PR goes into                                                                                                       |
| `TEST_REVIEW_CHECK_<NAME>` | How each check ended, such as `failure`, or `pending` for a draft and when `start` runs the judge. `unit-mutants` gives `UNIT_MUTANTS` |

**The judge also reads drafts,** while every `TEST_REVIEW_CHECK_<NAME>` is `pending` and
`TEST_REVIEW_FILES` holds no artifact. It should then judge what it can, and end with 1 and
print the findings, not with 2 over what only the checks could tell. If it cannot, the
early review ends as `not done`, and only the final one counts.

The judge ends with one of these. Anything else, or running out of time, is `not done`.

| Exit | With a result                                       | With no result               |
| ---- | --------------------------------------------------- | ---------------------------- |
| 0    | It is sound, and the PR passes                      | This PR needs no test review |
| 1    | It is sound, and the PR does not pass. It is posted | The judge cannot run here    |
| 2    | The agent must correct it                           | This PR needs a test review  |

## The comment

The first line is the marker. `base` is percent-encoded:

```text
<!-- co-review:test-review v1 commit=<full hash> base=<branch> run=<run id> -->
```

The result follows, unchanged, in the comment's only fenced block. The fence is longer
than any run of backticks in the result, so read from the first line that is only
backticks to the next line that is the same. The newline before that last line is not
part of the result. The whole comment can have 65,536 characters, which leaves a result
about 64,000.

**Whoever reads the comment must not trust it for more than it is.** Anyone can write
that marker, so check that the author can push, and take the commit and base branch from
the result itself. A round adds a comment and never edits one, so take the newest.

## Where the code runs

The judge runs the PR's code and any bug in the result. The reviewing agent runs its own
bugs. So:

- **The driver never runs any of it.** It has the network and the user's sign-ins. You
  run `start` and `check` as you would the project's tests, under the harness's sandbox
  and approvals. The skill's own grants leave that script out. `setup` can need the
  network or a package store that the sandbox refuses. `start` runs no planted bug, so it
  can run again the way you install the project's dependencies. Keep `check` inside.
- **No token is in the environment** of `setup` or `judge`.
- **A run that hangs is stopped** at its limit, with every process in its group.
- **The sandbox is the only wall.** Without one, that code can read the user's files and
  use the network, as the project's own tests can.
- **The commands come from the base branch, and the scripts that they call need not.**
  `judge` runs in the PR's version, so name its script in `TEST_REVIEW_BASE`, or a PR can
  change its own judge. That copy has had no `setup`. Never use `TEST_REVIEW_OLD` for
  this, because the agent plants bugs there. The PR's code still runs beside the judge, so
  a check of the repository's own has the last word.
