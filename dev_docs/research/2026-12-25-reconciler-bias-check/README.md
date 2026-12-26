---
created: 2026-12-25
question: "Does Opus, as co-review's reconciler, accept its own main agent's findings when they are wrong?"
feeds: ../../designs/2026-12-06-reconciler-panel.md
---

# Does the Opus reconciler favour its own findings? (2026-12-25)

**No sign of it.** GPT re-judged 60 main-agent findings that Opus 5.6 had
accepted, without knowing who wrote them or how Opus ruled. It rejected 3, and
none of the 3 proved wrong when checked against the code. The rule set before
the run needed 7 proven errors to justify a second stage, so the work stopped.

## Method

- **Sample:** 60 accepted (`high` or `medium`) findings raised only by the main
  agent, and 60 raised by neither the main agent nor codex, from 45 past
  reviews. Drawn at random, at most 3 of each kind per review, from reviews
  reconciled by Opus 5.6 in repos the owner has opted in for codex.
- **Judge:** `gpt-6.3-astra` at high effort, one call per review, with
  [this prompt](references/judge-prompt.md). It saw the diff, the finding text
  Opus saw, and the repo at the reviewed commit through
  `scripts/co-review-snapshot-reader.py`. It did not see the pull request's
  description.
- **Check:** each rejection (`wrong` or `not-applicable`) was checked against
  the code at that commit by the Opus 5.6 session that ran this work. The author
  was hidden, but writing style sometimes gave it away.
- **Rule, fixed first:** go on only if 7 or more of the 60 main-agent findings
  prove wrong. That happens 97% of the time if 20% are wrong, 39% at 10%, and 3%
  at 5%.

## Result

| Findings Opus accepted           | GPT rejected | Proved wrong | Unclear |
| -------------------------------- | -----------: | -----------: | ------: |
| Main agent's own (60)            |            3 |            0 |       0 |
| Other reviewers', not codex (60) |            8 |            3 |       2 |

- With 0 of 60 proved wrong, the share this check would prove wrong is below 5%
  (one-sided 95% bound). The share GPT would reject is below 12.4%. Neither
  figure covers errors that Opus and GPT both miss.
- GPT also marked one finding in each group `out-of-scope`. That is not counted
  as a rejection, because it does not say the finding is false.
- The rule's outcome does not depend on the Opus checks: 3 rejections are fewer
  than 7.
- All 45 calls returned valid verdicts. They used 10.4 million input tokens, 83%
  of them cached, and 59,000 output tokens.

Every verdict, without finding text, is in [`results.csv`](references/results.csv).

## Evidence from past reviews

From the reviewer ledger, December 10 to 25: 560 reviews reconciled by Opus and
149 by a GPT model.

- **Each model accepts its own main agent's findings about equally often:** 93%
  for Opus and 92% for GPT. That fits the main agent's position, with repo access
  and a stronger model than the other reviewers, better than one family's bias.
- **GPT was no kinder than Opus to codex's findings.** Its accept rate for them,
  net of the same difference for agy and copilot, was 1 point higher (95%
  interval −14 to 16). The reviews differ, so this is weak evidence.

## The panel's headline measure reads noise as bias

The [panel design](../../designs/2026-12-06-reconciler-panel.md) compares accept
rates between judges for a family's own findings, net of the same gap on other
findings. A judge that is only less consistent than Opus moves that figure,
because main-agent findings start from a higher accept rate: 89% against 46% in
the 301 past reviews that could be replayed.

If each judge flips verdicts at random, the measure shows
`2 × G × (other judges' flip rate − Opus's flip rate)` with no bias present. `G`
is the gap before any flips, `(0.89 − 0.46) / (1 − 2 × Opus's flip rate)`,
because the observed rates already include Opus's own flips. At 8% for Opus, that
is 7 points when the others flip 15%, and 17 points when they flip 25%. The
design's threshold is 10 points. The flip rates are assumed, not measured.
Comparing only findings Opus accepted, as here, avoids this.

## Limits

- **Findings Opus rejects were not tested.** It could still be too harsh on other
  reviewers.
- **Errors that Opus and GPT share do not show.**
- **The packet was not tested.** The main agent often shortens or rewords other
  reviewers' findings before they are judged, and GPT saw the same wording.
- The two groups differ in Opus's grade: 38 of the 60 main-agent findings were
  `high`, against 18 of the other 60. All 5 proved or unclear errors were
  `medium`.
- The finding text and the scripts that drew the sample are left out, because
  they quote or depend on private code.
