---
created: 2026-12-30
status: accepted
---

# Start the test review beside the code review, and finish it on the final commit

## Context

A repository can ask co-review for a [test review](../../skills/co-review/references/test-review.md).
It ran last, for two reasons: a result counts only for the exact commit it read, and
the agent was given what CI saved for that commit. Neither needs the agent to start last.

The review is quick, but a finding then cost a fix, another code review round and
another wait for CI. In the trial in
[bestdan/cladogen#96](https://github.com/bestdan/cladogen/issues/96), that made three of the
first four pull requests with a review ready more than 10 minutes later.

Starting earlier is not enough. In 12 rounds on five of its pull requests (112, 113, 114, 117 and
119), `collect` finished 1 to 4 minutes after `prepare`. The checks took about 4 to 6 minutes. In
119, the push of the fix cancelled the first commit's checks before they had saved
everything. An early review that waited for the checks would have come too late, or never.

## Decision

1. **Start a test review in every round, beside the code reviewers,** on the commit under
   review. It does not wait for the checks. Its draft is judged with the checks `pending`.
2. **Take its findings until the fix commit,** not only until `collect`. They skip the
   reconciler, because the repository's own command has judged their proof. A fix for one
   means another round, because no reviewer has read that fix.
3. **Post only a review of the final commit.** If that is the commit the early review read, and
   the base branch has not moved, the same agent finishes the draft with what the
   checks saved. Otherwise a fresh agent starts again.
4. **Start the final review's agent before the checks end too.**
5. **The round never waits for the early review.** Late findings go to the author at
   once, for a new commit and round.

A replay shows that a draft is enough. The review that found the lost check in 119 was judged
again by that repository's own command, with both checks `pending` and none of their files. It
still named the lost check, and the bug that proves it.

## Cost

Full reviews by an agent, for each pull request:

| Pull request                                | Before | Now                                 |
| ------------------------------------------- | ------ | ----------------------------------- |
| No fix is pushed                            | 1      | 1, and often one message to finish  |
| A code fix, and nothing wrong in the tests  | 1      | 2                                   |
| A finding in the tests, fixed in time       | 2      | 2, with one code review round fewer |
| Each further round that pushes a fix        | 0      | 1                                   |
| The judge needs no review, or no rules file | 0      | 0                                   |

## Rejected

- **Give the findings to the reconciler.** That closes at `collect`, before most early reviews
  would end, and lets a second agent overrule a proof that was run.
- **Hold the fix commit for the early review.** A slow or stuck agent would then hold up
  every round.
- **Review early only in the first round.** A later round's commit is more likely to be the
  final one, and then the early review is the only one.
- **Post the early review at once.** It could not be complete before the checks end, and the
  user can still decline to publish.

## Revisit when

The trial's next pull requests. If most early reviews come after the fix commit, the overlap does
not pay for the second agent.
