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

## What this does not fix

A long review of a final commit that has a fix. Pull request 121 had nothing wrong in its tests
and was ready 16m33s after its checks. Its agent took 915 seconds, where the ten before it took 39
to 235. Setup took under 30 seconds, the judge about 5, and nothing was corrected. 767 of the
915 went to two runs of a script that planted the agent's own bugs one after another. 502 of those
were three runs of one slow test file, which took 67 seconds in CI and 154 to 175 on a machine
with a load of 82 on 12 cores.

Beside the checks, the same review would still be ready about 12 minutes after them. So the prompt
now tells the agent to run commands side by side, not to repeat what a check does, and to run
a slow file only for a bug that the others miss. It cuts nothing that the rules ask for. Whether
agents then take less time is not measured yet.

## Rejected

- **Have the early agent review only what the fix changed.** The repository's judge would accept
  such a result, and it would still name the new commit. But the time saved is at most the time from
  `launch` to the push of the fix, because a long early review is still running then. In 121 that was
  under 4 minutes, which puts it at about 9 minutes with no margin. The agent would also carry its
  first conclusions over, and be shown what the code review changed.
- **Give the findings to the reconciler.** That closes at `collect`, before most early reviews
  would end, and lets a second agent overrule a proof that was run.
- **Hold the fix commit for the early review.** A slow or stuck agent would then hold up
  every round.
- **Review early only in the first round.** A later round's commit is more likely to be the
  final one, and then the early review is the only one.
- **Post the early review at once.** It could not be complete before the checks end, and the
  user can still decline to publish.

## Revisit when

The trial's next pull requests. If clean ones with a fix are still ready more than 10 minutes late,
the reviewing agent's time is what to cut, not the order. If most early reviews come after the fix commit, the overlap does
not pay for the second agent.
