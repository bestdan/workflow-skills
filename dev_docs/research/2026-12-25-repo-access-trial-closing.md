---
created: 2026-12-25
question: "How far had the paired repo-access trial got when it was ended, and what was lost?"
---

# The repo-access trial ended unfinished (2026-12-25)

**The trial stopped at 13 of 285 codex pairs and 10 of 100 agy pairs in its
Claude-led cohort, and at none in its Codex-led cohort. It decides nothing about
adoption.** The owner ended it early, for the reasons in the
[decision](../decisions/2026-12-25-end-repo-access-trial-and-give-codex-access.md).
No safety look or outcome analysis was run, and this record gives no result.

The [trial](../designs/2026-12-06-reviewer-repo-access-rct.md) ran each reviewer
twice on the same review, with the diff alone and with read access to the repo.
It had two cohorts, each with its own targets: `repo-access-v3` for reviews led
by Claude, and `repo-access-astra-v2` for reviews led by Codex.

## Pairs

| Cohort                 | Reviewer | Target | Reserved | Finished | With every grade |
| ---------------------- | -------- | -----: | -------: | -------: | ---------------: |
| `repo-access-v3`       | codex    |    285 |       13 |       13 |               11 |
| `repo-access-v3`       | agy      |    100 |       10 |       10 |                8 |
| `repo-access-astra-v2` | codex    |    285 |        0 |        0 |                0 |
| `repo-access-astra-v2` | agy      |    100 |        0 |        0 |                0 |

- **No reviewer run was lost.** All 46 finished, and none was aborted or left
  open.
- **3 of 36 grading runs were lost,** all for one reason: a verdict lacked the
  `file:line` citation that static evidence needs. They fall in 2 reviews that
  each enrolled both reviewers, so 2 codex and 2 agy pairs lack a grade. They
  were not rerun, because the trial decides nothing. A review takes one grading
  run for all its diff-only findings, and one more per enrolled reviewer for the
  findings made with access.
- **No Codex-led review reserved a pair.** The cause was not looked into.
- The pairs come from 13 reviews on two machines, reserved between 22:22 UTC on
  December 24 and 09:40 UTC on December 25. Machine A ran 10 reviews with both
  reviewers. Machine B ran 3 with codex alone.

## Tokens and run times

Per run, over all finished pairs. Input includes cached tokens.

|                    | Runs | Mean input | Median input | Median run time |
| ------------------ | ---: | ---------: | -----------: | --------------: |
| codex, diff only   |   13 |     18,000 |       17,000 |            12 s |
| codex, with access |   13 |     29,000 |       19,000 |            12 s |
| agy, diff only     |   10 |     74,000 |       36,000 |            96 s |
| agy, with access   |   10 |    711,000 |      271,000 |           126 s |

Grading, with the matching of findings, took a mean of 437,000 input tokens per
review and a median of 337,000. In total the trial used about 8.5 million
reviewer input tokens and 5.7 million for grading.

The [sizing record](2026-12-25-repo-access-trial-sizing/README.md#what-access-costs)
breaks the costs down and says what they mean. Its codex and grading figures
differ because it was written with fewer pairs in hand.

## Closing

Both cohorts were paused on December 25, after the last pair had finished, and
then set to `closed`. That was checked on machine A. The owner reports running
the same command on machine B, and nobody else has checked it there.

The trial's code was then deleted
([#2190](https://github.com/bestdan/workflow-skills/issues/2190)). The last commit
on `main` that has all of it is
[`26f81ea7278faae9a08c17e8cb32d5b4721ab488`](https://github.com/bestdan/workflow-skills/tree/26f81ea7278faae9a08c17e8cb32d5b4721ab488).

## Sources

- **Pairs, tokens and run times:** the trial's reservation store, which both
  machines write.
- **Grading runs:** each machine's grading records in the synced reviewer
  ledger, read for status and token counts only.
- **Reasons for loss:** `co-review-trial.py audit --trial-version <version>`,
  run for each cohort on machine A, which holds the 3 lost runs. All 6 of
  machine B's grading runs have grades.

No verdict was tallied or compared between the two conditions.
