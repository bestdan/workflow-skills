# The test review

A repository can ask co-review for a second review, of its tests alone, by an agent
that did not write the change. Co-review does only what is the same everywhere. The
repository owns the rules, the form of the result and the command that judges it.

`close` looks for `.github/test-review.md` on the PR's base branch. With no such file
it says `not applicable`, and the round is as it was. The file is never read from the
PR, or a change could rewrite the rules for its own review.

## When it runs

- **Last, on the commit that the round leaves the PR at.** That is the fix commit if
  there is one. The PR guard checks the head and the base branch at each step and
  just before the comment. If either moved, the review is `not done`.
- **Not while another round is recommended,** because that round can push again. Run
  it then only if no other round will follow.
- **In default and `--github-actions` rounds,** attended or not. Never under
  `--local`, `--post` or a read-only review, and not when the user declined to publish.

It never changes the round: the stamp, the evidence and the `co-review` status are
already published.

## What happens

`test-review --run <run_id>` gives one step at a time.

1. It makes four copies, none with a remote to push to: the old version, the new
   version, one of the new version for the judge to run in, and one of the base branch
   as it is now. The reviewing agent must not change the last two.
2. You run `co-review-test-review.py start`. It sets the copies up and runs the judge
   with no result. If the judge needs none, the review ends here as `not needed`.
3. It waits for the checks that the rules name, and unpacks what they saved. It stops
   early if a named check never started and GitHub Actions has nothing left to do.
4. You start a fresh agent with the prompt it gives. The prompt holds the rules, both
   versions and the saved files. It does not hold the PR's text, a commit message or
   anything that this round found.
5. You run `co-review-test-review.py check`, which has the judge read the result. A
   result that it refuses goes back to the agent once.
6. It posts the result as a new comment.

`state` ends as `posted`, `not needed`, `not applicable` or `not done`. For `not done`
nothing is posted, so the repository's own check stays red. When the reason was only
a late check, `test-review --run <run_id> --restart` tries again without a new round.

`summary` gives the time that the review took and the time spent waiting for checks.
The first includes the judging and any correction.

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

| Key              | Holds                                                                                     |
| ---------------- | ----------------------------------------------------------------------------------------- |
| `judge`          | The command that judges a result. The only key that is required                           |
| `checks`         | The names of the checks to wait for, as the PR shows them                                 |
| `artifacts`      | The GitHub Actions artifacts to give the agent, saved by the runs of `checks`             |
| `setup`          | A command to run first in each copy but the base branch's                                 |
| `wait_minutes`   | How long to wait for `checks`. Default 20, at most 60                                     |
| `review_minutes` | How long the agent has, for the review and again for a correction. Default 30, at most 90 |
| `judge_minutes`  | How long one run of `judge` has. Default 10, at most 30                                   |

A list has one `- item` on each line. Any other value is the rest of its line, as it
stands. An unknown key is refused.

Both commands run with `bash -c` from the root of a copy. `judge` runs in a copy of the
PR's head, where `origin/<base branch>` and `origin/<default branch>` are refs. They get
`PATH`, `HOME`, `TMPDIR`, the locale, `USER` and `SHELL`, and:

| Variable                   | Holds                                                                                                                  |
| -------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `TEST_REVIEW_RESULT`       | The result's file. It does not exist when `start` runs the judge                                                       |
| `TEST_REVIEW_FILES`        | A folder with one folder for each artifact, by its name                                                                |
| `TEST_REVIEW_OLD`          | The old version, where the PR starts from its base branch                                                              |
| `TEST_REVIEW_BASE`         | The base branch as it is now, which nobody has changed                                                                 |
| `TEST_REVIEW_COMMIT`       | The commit under review                                                                                                |
| `TEST_REVIEW_BASE_BRANCH`  | The branch that the PR goes into                                                                                       |
| `TEST_REVIEW_CHECK_<NAME>` | How each check ended, such as `failure`, or `pending` when `start` runs the judge. `unit-mutants` gives `UNIT_MUTANTS` |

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
