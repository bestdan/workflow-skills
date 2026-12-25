---
created: 2026-12-13
question: "Can decision models reduce papercuts triage work or combine co-review findings without hiding distinct problems?"
---

# Decision models for papercuts triage and co-review

**Keep both experiments in shadow mode.** In weekly triage, SubQ Snap 1.3
cut the suggested reading list by 20% while finding a peer for one more
report overall. Three reports lost their only retrieved peer. In co-review,
Snap twice matched distinct defects with a score of 0.988. A short list
can help a reader, but suppressing a finding on that evidence could hide a bug.

The experiments ran on a personal Mac mini. Ordinary triage and the
co-review reconciler retained authority. The issues linked below track
subsequent evidence and decisions.

## Papercuts — which reports should a person compare?

Local full-text search supplied up to 15 candidates per query. Hosted
models saw only two screened titles and a fixed question asking whether one
concrete improvement would address both reports. Different triggers or
remedies counted as distinct. Work material, excluded projects and related
sessions, and sensitive content were screened locally. Both reports had
to pass. Automated screening can miss sensitive text.

In the [pilot](https://github.com/bestdan/workflow-skills/issues/1959#issuecomment-7684301463),
113 of 240 pairs survived screening, a **53% loss**. Gemini Decision 1 at
0.50 returned 21 duplicates in 35 suggestions versus 20 in 40 for search.
Both covered all five queries with a known duplicate. On a separate sample,
the same Gemini filter covered only 19 of 21 positive queries versus 20 for
search. Two previously covered queries returned empty lists.

### Choosing a provider

The second sample contained 447 pairs from 369 reports across 32 queries
drawn from six weekly snapshots. We excluded pilot records and selected
diverse topics. One assistant labelled shuffled candidates before inference,
consulting descriptions and fixes locally as needed. Candidates can recur.
The sample measures performance on these topics, not duplicate prevalence.

After seeing the Gemini misses we tried **keeping the first search hit**,
then adding unique candidates in descending score order at or above 0.50,
up to five total. The table compares that rule with search's first five.
Coverage counts the 21 positive queries where the list included a duplicate.
Costs cover all 447 pairs.

| Method                   | Suggestions | Duplicates | Distinct | Unclear | Covered | Median / p95 ms | Est. USD |
| ------------------------ | ----------: | ---------: | -------: | ------: | ------: | --------------: | -------: |
| Local search             |         160 |         43 |      106 |      11 |      20 |               — |        — |
| Google Gemini Decision 1 |          77 |         39 |       32 |       6 |      21 |       225 / 274 |  unknown |
| SubQ Snap 1.3            |          96 |         43 |       45 |       8 |      21 |      385 / 1477 |  0.00263 |
| Cloudflare Clef 2        |          88 |         40 |       39 |       9 |      20 |       203 / 394 |  0.02220 |
| Cloudflare Clef          |          81 |         39 |       35 |       7 |      20 |       235 / 532 |  0.02220 |
| Cloudflare Clef-Flash    |          56 |         35 |       17 |       4 |      19 |       210 / 473 |  0.00351 |
| Cloudflare Clef-Omni     |          61 |         35 |       21 |       5 |      20 |       194 / 257 |  0.01368 |

Snap kept the duplicate count and covered every positive query. It dropped
six individual matches and found six others. Search alone at three results
also showed 96 suggestions, with 36 duplicates and 20 positive queries covered.
We selected the rule and provider on this sample, so the weekly test matters.

Latency measures successful requests. Gemini ran sequentially, the others
with up to four concurrent requests. Estimates use the recorded input usage
and [Cloudflare](https://developers.cloudflare.com/workers-ai/platform/pricing/)
and [SubQ](https://docs.subq.ai/using-the-api/release-notes/) rates at the
time, excluding retries, backoff, credits and allowances. Microsoft was
deferred. The [local feasibility check](https://github.com/bestdan/workflow-skills/issues/1958#issuecomment-7683725344)
found 17.75 GiB of Clef-Flash weights including its decision head. Offline
performance remains unmeasured. Work-machine evaluation awaits approved
local inference on the target hardware.

### Weekly shadow test

The [December 13 baseline](https://github.com/bestdan/workflow-skills/issues/1959#issuecomment-7685695546)
started with 444 reports. Privacy checks excluded 213 and prior experiments
accounted for another 80. Of 151 eligible reports, 130 had an eligible peer
in their routine triage group. The run scored 2,146 ordered pairs in 404
seconds with four concurrent requests (318,797 input tokens, about $0.013).

| Method            | Suggestions | Across groups | Reports with a peer found / 130 | Disconnected groups / 21 |
| ----------------- | ----------: | ------------: | ------------------------------: | -----------------------: |
| Search            |         755 |           323 |                             120 |                        7 |
| Keep first + Snap |         602 |           160 |                             121 |                        3 |

Suggestions count each direction. Connectivity treats links as undirected.
Four reports gained coverage and three lost it. Cross-group suggestions fell
50%, though group boundaries are imperfect labels. A blinded spot check by
one reviewer found likely matches in 11 of 15 additions and two of 15
removals. Relative coverage was 100.83% by report and **98.52% by family**,
below the 99% family target. Actual reading time remains unmeasured.

The [prospective trial](https://github.com/bestdan/workflow-skills/issues/1959#issuecomment-7685941735)
runs after weekly triage and excludes this baseline. Count each report once.
Estimate families by shared eligible IDs or identical normalized titles
across groups, then check possible splits and merges. Decide when all of
the following hold, regardless of the calendar checkpoint.

- At least 500 reports, 100 families, 50 multi-report families, two weekly
  runs adding new reports and 50 independently judged disagreements.
- By both report and family, at least 20% fewer suggestions, 30% fewer
  cross-group suggestions and 99% of search coverage.
- No increase in disconnected groups, no critical misses or recurring
  failure pattern, and at least 15% less measured review time.
- Each week costs under $1 in inference and adds under 15 minutes.

Passing would justify considering assistance. Grouping stays with the reviewer.

## Co-review — would a distinct high-severity finding disappear?

The [matcher](https://github.com/bestdan/workflow-skills/blob/916068cddfde2184d08f58b68938621b83a9eba7/scripts/co-review-trial/matcher-prompt.md) requires
the same claim at the same code location. We compared same-file pairs at
a fixed Snap threshold of 0.90. No recorded matcher calls were available,
so Sonnet 5.5 served as a proxy using the frozen prompt and schema. Sonnet
saw whole comparisons. Snap saw one pair at a time with the same criteria.

The [72-pair pilot](https://github.com/bestdan/workflow-skills/issues/1960#issuecomment-7686250001)
gave Snap 15 of 16 true matches and Sonnet all 16. Neither falsely joined a
pair. The [larger test](https://github.com/bestdan/workflow-skills/issues/1960#issuecomment-7686541094)
used 36 fresh synthetic files, each with four incoming high-severity findings
and four existing reports. The 576 pairs include 141 true matches. An incoming
duplicate can match several existing reports, so missing one pair can still
leave the finding correctly grouped. A separate blinded Opus 5.5 pass agreed
with every constructed label. It shares a model family with Sonnet.

Each cell showing two counts gives the first and second pass in order.

| Method                    | True pairs / 141 | False joins | Distinct highs lost / 66 | Duplicates left / 78 | Decisions changed between passes |
| ------------------------- | ---------------: | ----------: | -----------------------: | -------------------: | -------------------------------: |
| Sonnet proxy              |         135, 132 |        0, 0 |                     0, 0 |                 1, 2 |                                7 |
| Snap                      |         132, 132 |        1, 1 |                     1, 1 |                 2, 2 |                                0 |
| Snap with Sonnet fallback |         135, 133 |        0, 0 |                     0, 0 |                 1, 2 |                                6 |

Snap matched a retry counter in `retry` with one in `drain` at 0.9879.
One report lacked a line. Checking explicit function names rejected the
match in both passes. Replaying Sonnet for any file with a Snap score in
[0.10, 0.90) also caught it, because **another pair** triggered review.
That sent 26 of 36 files to Sonnet. Across both passes the fallback cost
about $2.56 versus $3.53 for Sonnet and $0.012 for Snap alone. Summed
scoring time rose from 370 seconds for Sonnet to 563 for the fallback.
These estimates exclude adjudication and human review.

### Public reviews and live capture

The [public replay](https://github.com/bestdan/workflow-skills/issues/1960#issuecomment-7686672834)
used 213 original comments on 57 PRs from workflow-skills, LangChain and
the OpenAI Agents Python SDK. We compared comments on the same PR, file
and original revision in both orders. Python syntax trees resolved both
function scopes for 211 of 260 pairs. Skipping disjoint functions would
save 86 comparisons (33%). Missing or overlapping scopes pass through,
so this rule alone would miss the synthetic case with no line.

Snap agreed with the single evaluator on 106 duplicate and 154 distinct
pairs in both directions. The location check changed no decisions. All
duplicates came from one repository and 88 shared an exact line.

The [live observer](https://github.com/bestdan/workflow-skills/issues/1960#issuecomment-7686813264)
compares screened finding excerpts, relative paths and lines from this
repository's PR reviews only. It keeps reviewer identities, diffs, grades
and source local. Of 33 eligible runs in the 30-day backfill, nine had two
or more usable outputs and two produced six pairs. All three disagreements
involved one comment comparing two lines. We marked those three ambiguous
after inspection. The other three agreed. This cannot establish accuracy.

**Preserve a link from each original finding to its reconciled group**
before considering suppression. Today the observer infers membership from
reviewer, file and nearby line. Test independently labelled cases with
missing lines, shifted code and conflicting function names. A lost distinct
high or unstable decisions would still block adoption.

## Offline reproduction

From the repository root run
`python3.12 dev_docs/research/2026-12-13-decision-models/references/replay.py`.
It rebuilds and checks the frozen synthetic cases from [36 seeds](references/seeds.txt)
and recomputes the larger test's counts from [saved predictions](references/predictions.csv).
In each row, `21` means incoming index 2 and existing index 1, both zero-based.
Sonnet and Opus columns list matched pairs. Both Snap passes returned
identical scores, stored once. The script needs no network or credentials.
Private reports, reviewer output and machine state stay outside this record.
