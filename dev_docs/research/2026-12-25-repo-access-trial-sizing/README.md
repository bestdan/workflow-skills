---
created: 2026-12-25
question: "Is the paired repo-access trial worth running at its planned size, and is there a cheaper way to learn whether codex and agy should read the repo in everyday reviews?"
---

# Is the repo-access trial worth running?

**No.** The paired trial would probably not settle the question, and grading
doubles its cost.

- **agy** passes the trial's rule about 8% of the time, even if access cuts its
  wrong share by 10 points and costs no useful findings.
- **codex** opened a file in only 6 of 18 runs, and any realistic fall in its
  wrong share is too small for 285 pairs to detect reliably.

**The benefit it measures is small.** Reading the repo could have avoided many
past wrong findings, but the reconciler already catches those. At best, access
would take about 0.1 items per codex review and 0.5 per agy review off the
Skipped list. Whether it brings more useful findings is unknown, and no design
here measures that well.

**What was decided:** end the trial, give codex access without a further test,
and check whether agy's cost comes from our own settings. See the
[decision](../../decisions/2026-12-25-end-repo-access-trial-and-give-codex-access.md).
The [options](#options) below are what it chose from.

The [trial](../../designs/2026-12-06-reviewer-repo-access-rct.md) runs each
reviewer twice on the same review, with the diff alone and with read access to
the repo. It plans 285 codex and 100 agy pairs in each of two cohorts: reviews
led by Claude (`repo-access-v3`) and by Codex (`repo-access-astra-v2`).

## Sources

- **Ordinary reviews** from the reviewer ledger, reconciled by an Opus model.
  "Recent" means December 6 to 24, after the trial was planned and before it
  opened, without any review the trial has a record of: 631 with codex, 533
  with agy. "Design" is the data the trial was planned on.
- **The trial's own state**, for counts, tokens, times and whether codex opened
  a file: 10 pairs per reviewer under v3, plus 8 codex pairs from v1. **No
  trial grade was read.**

| Reproduce                             | With                                                                                                                                 |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Past rates, pairs needed, early looks | [`references/sizing.py`](references/sizing.py)                                                                                       |
| The chance that agy passes the rule   | [`references/decision.py`](references/decision.py)                                                                                   |
| The audit of wrong findings           | [`references/audit.py`](references/audit.py), [`ratings.csv`](references/ratings.csv), [`rater-brief.md`](references/rater-brief.md) |
| Tokens, run times and failures        | [`references/costs.py`](references/costs.py)                                                                                         |
| The coin flip's power                 | [`references/coin_flip.py`](references/coin_flip.py)                                                                                 |

`audit.py` and `decision.py` run anywhere. The others read this machine's
ledger or trial state. The audited findings are left out because they quote
private code. No script here reproduces these figures, which come from separate counts:

- the grading tokens and lost grades;
- the replay section's counts of reviews, commits, saved inputs and matching
  diffs;
- the reviews that repeat an identical diff;
- the two repos' 85% share of the audited findings.

## Could access help? Yes, for most wrong findings

The ledger keeps the grader's reason for each verdict. Two Claude models read
the reasons for all 126 recent codex findings graded wrong that have one, and
for a random 130 of agy's 358. They worked separately and were not told which
reviewer raised a finding. They agreed on 89% (kappa 0.75).

| What would have avoided the error             | codex (95% interval) | agy (95% interval) |
| --------------------------------------------- | -------------------: | -----------------: |
| Repo text outside the diff, both raters agree |         58% (49–66%) |       78% (71–85%) |
| The same, and in an obvious place to look     |         46% (38–55%) |       70% (62–77%) |
| Repo text outside the diff, either rater      |         69% (61–76%) |       85% (78–90%) |

The rest misread the diff, or needed something that reading files does not
give, such as running code.

Wrong findings are 19.8% of codex's findings and 21.9% of agy's. If access
corrected every one that both raters put in an obvious place, those shares would
fall by about 9 points for codex and 15 for agy.

**Treat that as a generous ceiling.**

- The raters did not see the diffs, and they split one way on whether the
  disproof was already visible there. On 20 items one rater said "in the diff"
  and the other "in the repo", and it was the same rater each time.
- They read the grader's reason, which names the place to look, so "obvious" is
  hindsight.
- A reviewer still has to look, and to believe what it reads.

## Why the paired trial would probably not answer it

A reviewer gets access only if the wrong share falls (95% interval below
zero), `high` findings per review do not (interval above −0.1), and failed runs
rise by at most 5 points. The targets were sized for the first condition alone.

**agy cannot pass the second condition at 100 pairs.** It averages 0.98 `high`
findings per review with a standard deviation of 1.42, so 100 pairs measure the
change only to about ±0.3. If access changes nothing about useful findings, agy
passes that condition 7–10% of the time. Proof at −0.1 would take about 2,000
pairs. At a correlation of 0.35 between the two copies in a pair:

| True change in agy's wrong share | True change in `high` findings | Passes the whole rule |
| -------------------------------- | ------------------------------ | --------------------: |
| −5 points                        | None                           |                    4% |
| −10 points                       | None                           |                    8% |
| −10 points                       | +30%                           |                   64% |

**codex may not look often enough.** It opened a file in 2 of 10 runs under v3
and 4 of 8 under v1, with the same prompt: 33%, interval about 13–59%. The
prompt allows a read "only to check a premise the diff relies on". A wrong
finding usually rests on the reviewer's own premise, which the prompt does not
mention.

The possible fall in codex's wrong share depends on which runs read. This takes
the audit's 46% as the most that reading can fix:

| If the runs that read are             | At 20% reading | At 33% reading |
| ------------------------------------- | -------------: | -------------: |
| A random sample                       |       2 points |       3 points |
| Only runs that report a finding       |       3 points |       4 points |
| Exactly the runs with a wrong finding |       9 points |       9 points |

The last row is possible because wrong codex findings come from only 18% of
reviews. At 285 pairs, the chance of detecting a 4-point fall is 22–39%, and a
7-point fall 58–86%.

**Pairing probably helps, by an unknown amount.** The targets assume that the
two copies in a pair are uncorrelated. Neighbouring rounds of one PR, the
closest stand-in, correlate at 0.32 for codex and 0.56 for agy. They review
different diffs, so this is weak evidence. Only 5 codex and 3 agy reviews in the
ledger repeat an identical diff. At a correlation of 0.35, a 10-point fall needs
143 codex pairs or 66 agy pairs, against 214 and 97 at zero.

**One lost grade blocks a decision.** 3 of the first 30 grading runs were lost,
each because the grader left out a required `file:line` citation and its one
retry failed the same check. `co-review-trial.py recover` can rerun them for a
limited time.

## What access costs

Per review, over the first 10 pairs per reviewer and 8 gradings. Input includes
cached tokens.

|                      | Mean input | Median input | Median run time |
| -------------------- | ---------: | -----------: | --------------: |
| codex, diff only     |     19,000 |       18,000 |            11 s |
| codex, with access   |     32,000 |       20,000 |            12 s |
| agy, diff only       |     74,000 |       36,000 |            96 s |
| agy, with access     |    711,000 |      271,000 |           126 s |
| Grading and matching |    386,000 | not measured |    not measured |

Increases quoted in this record and in the decision are computed before rounding:
for codex, about 1,500 at the median and 14,000 at the mean.

"Grading and matching" is per enrolled review, for all of its grading runs. All
40 reviewer runs finished, so there is no sign yet that access causes failures.

One agy run of 3.3 million tokens pulls the mean up: without it the mean is
about 420,000.

**Most of agy's extra input is re-reading.** Its total counts the whole
conversation again at each step, mostly from cache. Uncached input is the
smaller part:

|                  | agy, diff only | agy, with access |
| ---------------- | -------------: | ---------------: |
| Uncached, mean   |         29,000 |           94,000 |
| Uncached, median |         24,000 |           64,000 |
| Cached, mean     |         45,000 |          617,000 |
| Output, mean     |         22,000 |           28,000 |

So the total overstates the cost, by an amount that depends on how cached input
counts against the quota. That was not found. How many steps agy took, and which
files it opened, were not recorded either.

**Adopting access costs far more than testing it, for agy.** At 28 reviews a
day, access would add about 7 million input tokens a day at the median and 18
million at the mean. For codex it would add under 0.5 million.

**What it would buy is modest.** The reconciler already moves wrong findings to
the review's Skipped list: about 0.20 per codex review and 0.67 per agy review.
At the ceiling, access removes 0.09 and 0.47 of them. That means a shorter list
and less checking, not fewer bad fixes.

**The value of a reviewer lies in useful findings nobody else raises.** Of
`high` findings, codex alone raised 55 of 173 and agy alone 291 of 523. Whether
access adds to those is the more valuable question, and it is unanswered.

## Options

| Option                                | Added input tokens                        | What it can show                                               |
| ------------------------------------- | ----------------------------------------- | -------------------------------------------------------------- |
| A. Stop, and leave both diff-only     | None                                      | Nothing more                                                   |
| B. Replay past mistakes               | About 2 million codex, 40 million agy     | Whether a reviewer looks, and drops a claim the repo disproves |
| C. Coin flip in everyday reviews      | 3 million codex, 64 million agy           | A large fall in wrong share, and failures in real use          |
| D. Switch access on without a test    | Under 0.5 million a day codex, 7–18 agy   | Only a before-and-after comparison                             |
| E. The paired trial, one of 2 cohorts | 80 million, and up to 110 million grading | As above: probably undecided                                   |

B assumes 50 past reviews, each run once with access and once without, at mean
rates and with one prompt. C assumes 400 codex and 200 agy reviews, half with
access.

### Replay past mistakes

Take past reviews with a wrong finding that both raters put in an obvious place
in the repo: 58 codex findings and 91 agy findings qualify in the audited
sample. Rerun the reviewer with access and without. Check whether it opened a
file, and whether the known wrong finding came back.

It needs a match against one known finding, not a full grading, and it does not
touch live reviews. It can also compare prompts before one is chosen, such as
one that says to open the code before making a claim about it. It cannot show
new mistakes that access causes, or a change in useful findings. So it tells
whether to go further, not whether to adopt.

**The material exists.** Those findings come from 50 codex and 83 agy reviews.
Every codex review's commits are still in the local repos, as are all but 3 of
agy's. The exact input the reviewer read is saved for 41 of the codex reviews and 25
of the agy ones. In 62 of those 66, the diff rebuilt from git has the same changed
lines. The other 4 had generated files stubbed out, which the dispatch script
does again. The trial's launcher takes its record store as an argument, so a
small script should be able to run it without reserving a pair. That has not
been tried.

**The open question is how often a mistake comes back without access.** A
reviewer does not repeat every finding, so a mistake that vanishes with access
proves nothing alone. If mistakes rarely return either way, the replay can still
show whether the reviewer looks, but not whether looking helps. A pilot of about
10 codex reviews, three runs each way, would show which.

### Coin flip in everyday reviews

For each review and reviewer, chance decides whether that reviewer gets access.
The review then runs and is graded as usual, with no duplicate runs. The trial
built the confined reader, and the ledger can record which reviewer saw what.
Its saving over the paired trial is the grading: both use about 100 agy runs
with access.

Chance of detecting a fall in wrong share, if access reaches the audit's ceiling
or half of it, from resampling the recent reviews:

| Reviews, half with access | codex, 4.5 points | codex, 9 points | agy, 8 points | agy, 15 points |
| ------------------------: | ----------------: | --------------: | ------------: | -------------: |
|                       200 |               13% |             42% |           56% |           100% |
|                       400 |               20% |             69% |           82% |           100% |
|                       800 |               37% |             93% |           99% |           100% |
|                     1,600 |               61% |            100% |          100% |           100% |

The opted-in repos had about 32 codex and 28 agy reviews a day in the recent
window. So agy could give an answer in about two weeks. For codex, a realistic
effect would take months, and the coin flip is better seen as a cautious
rollout.

It has weaknesses to design around:

- **Live reviews change before the answer is known.**
- **The grader can often tell.** It sees neutral labels, but a finding that
  cites files outside the diff gives access away.
- **Wrong share can mislead.** It falls if access only adds more findings of
  other grades. Wrong findings and `high` findings per review say more.
- **Useful findings stay loosely measured:** to about ±0.11 per review for codex
  at 400 reviews, and ±0.28 for agy.
- **Graders vary.** The live reconciler grades, whichever model it is. In
  Codex-led reviews a GPT model would grade codex, so report those apart.
- **One round affects the next,** because access changes which fixes land.
- **Results are visible as they arrive,** so the stopping rule must be set first.

### By reviewer

- **codex:** access costs almost nothing, so the bar is that it does no harm.
  The evidence favours a replay to find a prompt that makes it look, then a
  coin-flip rollout that watches failures and `high` findings. The owner chose to
  switch access on without either
  ([decision](../../decisions/2026-12-25-end-repo-access-trial-and-give-codex-access.md)).
- **agy:** cost decides. If about half a skipped item per review is not worth
  roughly 235,000 to 640,000 more input tokens, choose A. If it might be, a
  replay comes before anything larger.

## Independent reviews

**This record.** A fresh Claude Fable model checked it against the scripts and
the code. It reproduced every figure that a script produced at the time, and
proposed the replay and the option of not testing. Its own answers:

| Question             | Answer                                                         | Confidence |
| -------------------- | -------------------------------------------------------------- | ---------: |
| End the paired trial | Yes                                                            |        85% |
| codex                | No powered test: replay, then switch on by coin flip and watch |        65% |
| agy                  | Decide on cost first, and by default do not test               |        60% |

**The sizing figures,** before the audit existed. Another Fable model and
OpenAI's `gpt-6.2-astra` reviewed them separately, without seeing a
recommendation. Both said to pause the trial (80% and 95%), to add planned early
looks, and to put Claude-led and Codex-led reviews in one trial. On codex, Fable
would change the prompt (60%) and Astra would stop (75%). On agy, Fable would run
a smaller trial (75%) and Astra would stop, given its cost (85%).

## Limits

- The audit rests on reasons that an Opus grader wrote. Two repos supplied 85% of
  the audited findings.
- Both raters are Claude models, as is the grader.
- "Wrong" is the grader's verdict, not an independent truth.
- The power figures treat a prevented wrong finding as one that becomes not
  wrong, and treat rounds of one PR as unrelated reviews.
- Token, time and read figures come from 10 to 18 runs each.
