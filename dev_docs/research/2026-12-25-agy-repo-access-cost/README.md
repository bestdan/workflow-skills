---
created: 2026-12-25
question: "How much of agy's repo-access cost comes from settings we chose, and what would access cost per review at better ones?"
---

# How much of agy's repo-access cost is our settings?

**Most of it.** With the trial's setup, a review with repo access used about 2.0%
of agy's 5-hour quota, against 0.8% for the diff alone. Medium reasoning effort
brought access down to about 0.8% as well, and agy still read the repo in every
run.

- **Effort matters most.** Medium effort cut the uncached input and the number of
  files opened by more than half, and the output by two thirds.
- **A narrower prompt helps less:** about 1.2% at high effort.
- **The confined reader with small reads does not help.** agy already asks for
  line ranges. It does work in headless mode, which was in doubt.
- **The cheapest access setting mostly skips the repo.** Medium effort with the
  narrower prompt cost about 0.6%, but opened no repo file in 5 of 10 runs and
  reported nothing in any of the 10.

Findings were counted, not graded. This record says what access costs, not
whether it makes agy's reviews better, or whether medium effort makes them worse.

It answers the check that the
[decision to end the repo-access trial](../../decisions/2026-12-25-end-repo-access-trial-and-give-codex-access.md)
asked for ([issue #2189](https://github.com/bestdan/workflow-skills/issues/2189)).

## Results

Ten past reviews, each run once under each of eight settings, on
`gemini-4-hydrogen`: 80 runs, none of which failed. Seven reviews are typical and
three come from the largest 5%.

**Cost per review**, as a share of the 5-hour quota, with mean tokens:

| Setting                                | All ten | Typical | Large | Uncached input | Cached input | Output |
| -------------------------------------- | ------: | ------: | ----: | -------------: | -----------: | -----: |
| Diff only, high effort (today)         |    0.8% |    0.6% |  1.1% |         51,000 |       69,000 | 23,000 |
| Access as in the trial, high effort    |    2.0% |    1.7% |  2.7% |        179,000 |    1,770,000 | 34,000 |
| Access through the reader, high effort |    2.3% |    1.9% |  3.1% |        208,000 |    2,362,000 | 35,000 |
| Access, high effort, narrower prompt   |    1.2% |    0.9% |  1.7% |         95,000 |      473,000 | 27,000 |
| Access, medium effort                  |    0.8% |    0.6% |  1.2% |         81,000 |      463,000 | 11,000 |
| Access, medium effort, narrower prompt |    0.6% |    0.4% |  1.0% |         59,000 |      175,000 |  9,000 |
| The row above, through the reader      |    0.6% |    0.4% |  1.0% |         61,000 |      231,000 |  8,000 |
| Diff only, medium effort               |    0.5% |    0.4% |  0.8% |         49,000 |       60,000 |  9,000 |

**What agy did**, as medians with the range:

| Setting                                |       Run time | Model steps | Repo files opened | Repo read, KB | Runs that opened none | Runs with findings |
| -------------------------------------- | -------------: | ----------: | ----------------: | ------------: | --------------------: | -----------------: |
| Diff only, high effort (today)         |  87 s (32–120) |     3 (2–6) |                 0 |             0 |                     — |            6 of 10 |
| Access as in the trial, high effort    | 156 s (45–222) |   15 (7–24) |         16 (5–48) |  395 (89–485) |               0 of 10 |            6 of 10 |
| Access through the reader, high effort | 169 s (54–212) |  20 (10–31) |         18 (6–74) | 443 (108–683) |               0 of 10 |            6 of 10 |
| Access, high effort, narrower prompt   | 116 s (47–182) |    6 (2–19) |          3 (0–35) |    65 (0–325) |               1 of 10 |            4 of 10 |
| Access, medium effort                  |   56 s (27–81) |   10 (4–14) |          5 (1–18) |   59 (23–175) |               0 of 10 |            5 of 10 |
| Access, medium effort, narrower prompt |   38 s (14–76) |    4 (2–11) |        0.5 (0–15) |     6 (0–153) |               5 of 10 |            0 of 10 |
| The row above, through the reader      |   33 s (14–67) |    4 (2–14) |        0.5 (0–13) |    12 (0–124) |               5 of 10 |            2 of 10 |
| Diff only, medium effort               |   36 s (13–54) |     3 (2–6) |                 0 |             0 |                     — |            3 of 10 |

**Extra over diff-only at high effort**, on the same review, median with the
range:

| Setting                                |                 Uncached input |                        Cached input |                      Output |
| -------------------------------------- | -----------------------------: | ----------------------------------: | --------------------------: |
| Access as in the trial, high effort    | +140,000 (+34,000 to +163,000) | +1,638,000 (+185,000 to +4,237,000) | +10,000 (+1,000 to +26,000) |
| Access through the reader, high effort | +161,000 (+45,000 to +246,000) | +2,051,000 (+331,000 to +5,836,000) | +14,000 (−3,000 to +20,000) |
| Access, high effort, narrower prompt   |   +30,000 (+2,000 to +113,000) |     +169,000 (+2,000 to +2,030,000) |  +5,000 (−7,000 to +14,000) |
| Access, medium effort                  |   +30,000 (+13,000 to +52,000) |      +308,000 (+50,000 to +838,000) | −11,000 (−18,000 to −2,000) |
| Access, medium effort, narrower prompt |     +2,000 (−2,000 to +27,000) |        +27,000 (+2,000 to +540,000) | −13,000 (−24,000 to −5,000) |
| The row above, through the reader      |     +1,000 (−3,000 to +53,000) |     +17,000 (−41,000 to +1,012,000) | −15,000 (−22,000 to −5,000) |

**At the same effort, access still costs more than the diff alone:** 0.8% against
0.5% at medium. It matches today's diff-only cost because medium effort writes
less, not because reading the repo is free.

**Small differences here are not reliable.** Each review ran once per setting, and
reviews of the same setting differ up to about seven times in cost.

## How the quota counts tokens

`agy usage --json` reports the share of the quota left to several decimals. It
was read before and after each batch of runs of one setting, 4 to 6 side by side
except for one batch of a single run. The wait before the closing read was 10
seconds in the first two quota windows and 45 seconds after that.

- **Cached input costs almost nothing.** The best fit puts a cached token at 1% of
  an uncached one. A rate of 10% fits somewhat worse and is not ruled out. Full
  price is. So access as in the trial takes about 16 times the input tokens of a
  diff-only review, but under 3 times the quota.
- **Uncached input and output are what count,** and an output token weighs
  about 2.5 times an uncached input token (1 to 3, leaving out one batch at a time). Lower effort helps by cutting both.
- **A point of the 5-hour quota is about a quarter of a point of the weekly one.**
  At [28 reviews a day](../2026-12-25-repo-access-trial-sizing/README.md), with 1 in 20 of them large, access as in the trial would use
  about 80% of a week's quota. Access at medium effort would use about 30%, as
  diff-only does today.

The quota figures in the tables come from a least-squares fit of the quota used to
the tokens used, over all 17 batches. One batch's reading is good only to about a
point: a charge can show up late, and live reviews on the same account overlapped
10 of the batches, which the fit allows for. Leaving out any one batch moves a
setting's cost by 0.1 points at most. Fitting only the 7 batches without overlap
gives 0.7% for diff-only today, 2.1% for access as in the trial, and 0.8% for
access at medium effort.

## Did any run read outside the repo copy?

**No file tool call named a path outside the review input or the repo copy,** in
any of the 80 runs or the 3 probe runs before them. agy used only its own
`read_file` and the reader's two tools, and ran no command. This was checked over
every call in the saved streams, including the 34 that failed, and covers the
reader's relative paths as well as agy's absolute ones. The `outside` count in `runs.jsonl` is narrower: it
covers only absolute paths in calls that completed.

Nothing was shown to stop it, though. Whether agy would have been refused was not
tested. The reader does not confine agy either: agy keeps its own `read_file`
beside the reader's tools, and used it for the review input.

## The confined reader in headless mode

It works on agy 1.6.4, with nothing changed in agy's own configuration:

- a `.agents/mcp_config.json` in the review input's directory, which `--add-dir`
  makes a workspace, starts the server;
- `--settings '{"permissions":{"allow":["mcp(snapshot/*)"]}}'` grants its tools
  for that run only;
- `"eager": true` on each tool puts it in the model's tool list directly.

The [agy playbook](../../../skills/co-review/reviewers/agy.md) says that headless
mode ignores permission grants in `settings.json`. A grant passed through `--settings` was not
refused here. Whether the tools would have run without it was not tested.

## Method

- **Reviews.** Past pull request reviews that agy took part in since December 6,
  in repos the owner has opted in to sharing with agy, whose exact input is still
  saved. Every review the trial has a record of was left out: 202 reviews of 104
  pull requests remained. One random review per pull request was kept, then seven
  at even steps of input size below the largest 5% (24 to 124 KB) and three from
  the largest 5% (172, 241 and 332 KB).
- **Repo copy.** `scripts/co-review-snapshot.py` exported each reviewed commit to
  its own directory, without Git data or agent configuration. No run saw a live
  checkout.
- **Access as in the trial** uses the trial's prompt and flags: the review input
  and the repo copy through `--add-dir`, under `--sandbox`.
- **The narrower prompt** adds: "First decide, from the diff alone, which findings
  you would report. Then open only the code that one of those findings rests on,
  and only the lines you need, and drop the finding if the code disproves it. If no
  finding rests on code outside the diff, open nothing."
- **The reader** is the trial's confined reader with a limit of 200 lines or 16 KB
  per read and a start line.
- **Effort** was set by model ID, `gemini-4-hydrogen-high` or
  `gemini-4-hydrogen-medium`. Low effort was not run.
- **What agy did** comes from `--output-format stream-json`, which lists every tool
  call and the tokens of every step. For its own `read_file`, agy reports a file's
  size, not what it returned, so bytes read are worked out from the line ranges it
  asked for. For the reader, they are the size of the text it returned.

| Reproduce                               | With                                                                                                                                             |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Choosing the reviews and running agy    | [`references/measure.py`](references/measure.py), [`references/small_reader.py`](references/small_reader.py)                                     |
| Every figure in the tables, and the fit | [`references/summarize.py`](references/summarize.py), from [`runs.jsonl`](references/runs.jsonl) and [`batches.jsonl`](references/batches.jsonl) |

`summarize.py` runs anywhere. `measure.py` needs this machine's ledger, saved
inputs, agy login, opt-in list and the ended trial's run ids, so the choice of reviews
cannot be repeated once that trial's files are cleared. The reviews are named R01 to R10 because some of the repos
are private.

## Limits

- **Quality was not measured.** Whether a run reported findings is a count, not a
  grade. A run that reports nothing may be right.
- **Ten reviews and one run each is small.** The means also lean towards large
  diffs: 3 of 10 here, against 1 in 20 in everyday use.
- **Run times come from up to six runs side by side,** so a single review may be
  faster.
- **Use from another machine on the same account** would be missed. Only
  conversations started on this machine were counted as overlap.
- One model, one CLI version, one day.

## The question for the owner

Give agy repo access at medium effort with the trial's prompt, at about 0.8% of a
5-hour quota per review, or leave it on the diff alone at high effort, which costs
about the same?
