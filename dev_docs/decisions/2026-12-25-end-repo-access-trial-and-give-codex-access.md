---
created: 2026-12-25
status: accepted
---

# End the paired repo-access trial, give codex repo access, and check agy's cost first

## Context

The [paired trial](../designs/2026-12-06-reviewer-repo-access-rct.md) was built
to decide whether codex and agy should read the repo during a co-review, not
only the diff. A [review of its size and cost](../research/2026-12-25-repo-access-trial-sizing/README.md)
found:

- **It would probably not settle the question.** Its rule passes agy about 8% of
  the time even if access cuts wrong findings by 10 points at no loss. The most
  codex could plausibly gain is about 9 points, and at half that, 285 pairs
  would usually miss it.
- **The gain is modest.** The reconciler already catches wrong findings. Access
  would take at most about 0.1 of them per codex review and 0.5 per agy review
  off the Skipped list. Whether it adds useful findings is unknown.
- **For codex, access is nearly free:** about 1,500 more input tokens in a
  typical review (14,000 on average) and one more second.
- **For agy, access looks expensive:** about 235,000 more input tokens in a
  typical review (640,000 on average) and 30 more seconds. About 90% of that is
  the same conversation read again from cache at each step. Uncached input rises
  from 29,000 to 94,000 on average.

No record was found of access being withheld because it made reviews worse. The
documented reasons are safety, agy wandering, and which project settings each
CLI loads.

## Decision

1. **End the paired trial,** both cohorts, without reaching the targets. No
   adoption decision comes from its pairs.
2. **Give codex repo access in everyday reviews,** with no further test first.
   - Only through the confined reader built for the trial. Loosening the prompt
     alone is not enough: codex's `read-only` sandbox stops writes, not reads
     elsewhere on the machine.
   - Only in repos the owner has opted in, and never under `--post`.
   - The prompt tells codex to open the code before it makes a claim about code
     outside the diff. Under the trial's prompt it opened a file in 6 of 18 runs.
   - If access cannot be set up, the review runs on the diff alone.
3. **Keep agy on the diff alone for now, and check whether its cost comes from
   settings we chose.** Its reasoning effort, its unlimited reads of the whole
   repo copy, and its prompt are all ours. The owner decides on agy after that
   check.

## Consequences

- Good, because codex can check a claim before making it, at almost no cost.
- Good, because the trial's duplicate runs and grading stop, and most of about
  19,000 lines of trial code can go.
- Good, because nothing is pinned: a new model or CLI version needs no new
  protocol. The ledger records the model and whether the reviewer had access.
- Bad, because no controlled result will show that access helps codex. A
  before-and-after comparison can catch clear harm, not prove a benefit.
- Bad, because more code goes to codex's provider: other files in an opted-in
  repo, not only the diff.
- Bad, because codex may raise more findings about old problems outside the
  diff. The reconciler marks those `out-of-scope`, and the check below counts
  them.
- Neutral: the [reconciler panel](https://github.com/bestdan/workflow-skills/issues/1750)
  was waiting for the trial to end.

## Revisit when

- About 200 codex reviews with access are recorded.
  [Issue #2188](https://github.com/bestdan/workflow-skills/issues/2188) then compares failed runs and `high`, `wrong` and
  `out-of-scope` findings per review with the diff-only rate. Turn access off if
  more runs fail, or if `high` findings per review fall clearly below that rate.
- The agy check ([issue #2189](https://github.com/bestdan/workflow-skills/issues/2189)) reports. If better settings bring its cost down to a level the
  owner accepts, give it access on the same terms as codex.
- codex or agy changes how it confines file reads.

## Confirmation

Nothing tests this yet. [Issue #2187](https://github.com/bestdan/workflow-skills/issues/2187) adds it: codex reads only through the
confined reader, a repo that has not opted in stays diff-only, and the ledger
records which reviews had access.

## Alternatives

- **Finish the trial as planned:** rejected. It costs about 80 million reviewer
  input tokens and up to 110 million for grading in each cohort, and would
  probably end undecided.
- **A smaller paired trial of agy:** rejected for now. Its cost should be
  understood first.
- **Access in a random half of everyday reviews:** rejected for codex. A
  realistic gain would take months to detect, and access is cheap enough that it
  only has to do no harm.
- **Replay past mistakes with and without access:** rejected for codex as more
  work than the decision needs. The material exists if a later question calls
  for it.
- **Leave both on the diff alone:** rejected for codex. Both raters put the
  disproof of 58% of its past wrong findings in repo text it could not see.
