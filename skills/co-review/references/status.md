# The `co-review` commit status

What the driver posts, and how to report it: `pending` from `prepare`,
`success` or `failure` from `record`, and `failure` when a round stops after
`pending`. The stamp ([`stamping.md`](stamping.md)) tells a human reader which
head was reviewed. The status tells a machine: it is a commit status with
context `co-review`, and a ruleset can require it, so a merge lander can read
"review-complete on this exact SHA" without parsing a comment.

## When

Only in the default and [GitHub Actions](pr-guards.md#github-actions)
dispositions, `--non-interactive` included. Never under
`--local`, which has no PR, and never under `--post`, where the PR is someone
else's and a status from this account would gate their merge. Record it as
`status ➖ not applicable — --local` or `— --post` on the reviewer line.

**Only on repos whose owner is listed**, when
`WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS` (comma-separated GitHub owners, case
ignored) is set; unset or empty, every repo gets it. Outside the list the
status is a check no lander reads, on someone else's PRs. The scripts apply
the list themselves: on an unlisted repo nothing is posted, and carrying is refused the
same way.
A repo whose ruleset requires the `co-review` check needs its owner on the
list, or every PR there waits on a check that is never posted.

- **`pending`** once `prepare`'s pre-flights have passed, before
  any reviewer is dispatched. A run that stops on a stale or
  conflicting branch leaves no status at all, which is accurate: nothing was
  reviewed.
- **Terminal coverage** at step 8 comes from the saved reviewer plan and
  dispositions. The completion gate reports `success` when at least two
  reviewers ran, including the main review, and all other outcomes were legitimate skips. Otherwise it
  explains the failures, timeouts, or insufficient coverage. The main review
  counts once. Findings and their grades do not determine coverage.
- **Explicit `failure`** when a run aborts after posting `pending`, whenever
  it can still be posted: `abort`, or the phase that ended the round, posts it. The next run on the same head can replace
  a pending status left by a crash or interrupt.

## Which head

**Always the pinned `head_sha`**, for all three states. That is the head every
reviewer read and the one the stamp names. It is never the commit step 12
pushes: that commit is unreviewed by construction. So after an auto-fix push
the PR's new head carries no `co-review` status, and a required check waits
for the next round.

The one exception is a round that passed, below: its `success` is carried to
the fix commit, marked as carried, rather than reposted as a review of it.

## What success needs

Before it posts success, the publisher checks the saved plan, dispositions, reconciled
findings and labels, and that the PR's head and base branch are still the pinned ones. The
base branch's tip may advance.
If the PR is retargeted, start a
fresh round against the current base. Its pending or terminal status replaces
any pending status left by the prior round on the same head.

## Carrying a pass to the fix commit

A round that passes but pushes wording fixes would otherwise leave the PR
waiting on a round that reviews only those fixes, and finds more wording to
fix. So at the very end of step 12, after the evidence re-stamp, and
only when step 12 pushed a fix commit, `close` runs `scripts/co-review-carry.py`, with the
`applied_behavioural` count you gave it. Include applied changes to prompt text and
other behaviour. Exclude code comments, docstrings, test wording and
prose nothing loads at runtime. Count it honestly anyway: the script lowers it to 0 only when
every path the fix commit changes, a rename's old path included, is known
documentation: a `.md` under the top-level `dev_docs/` or `docs/`, or a root
`README.md`, `CHANGELOG.md` or `CONTRIBUTING.md`. An instruction file such as
`AGENTS.md`, and anything under a directory named `skills`, `commands`,
`agents`, `.claude`, `.codex` or `.github` in any letter case, never counts.
Any other `.md` keeps the count, because a prompt can live anywhere. It never raises the count. It carries when the record counts no unresolved
(`blocking`) finding and the verdict is `pass`, or `pass with suggestions` with
every applied fix wording, so only optional findings remain. From the findings,
an optional finding marked `dropped` makes the verdict `pass with suggestions`
here, as a `deferred` one does. In both cases no
applied fix was blocking, the record says `no further round`,
the reviewed head's own `co-review` status is `success`, and the fix commit is
exactly one commit on top of the reviewed head. Then it
re-stamps the PR for the fix commit, with `carried_from` naming the reviewed
head in the record, and posts `success` on the fix commit described as
`carried from <short sha>`, with the count of optional findings left unfixed
when there are any.

Report the carry on the Next round section's fix-commit line:

- `carried from=<short> to=<short> …`: `status ✅ carried to <short>`.
- `refused reason=<why>`, which wrote nothing: `status ➖ not carried — <why>`. The fix
  commit waits for a round, except on an unlisted owner's repo, where no round posts one.
- A failed GitHub call is a warning like the others: `status ❌ not carried — <reason>`.

The lander reads `carried_from` and names the reviewed head in its verdict
comment, so a carried head is never mistaken for a reviewed one.

## Reading the outcome

On section 1's reviewer line:

- Posted: `status ✅ <state>`.
- In `failed`: `status ❌ not posted — <reason>`. It is a warning, never a stop, once the
  one rerun `next` asks for is done. A missing `success` costs one more round before
  landing, and a failed run costs the whole review.
- Skipped, because the repo's owner is not in `WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS`:
  `status ➖ not applicable — owner not listed`.
