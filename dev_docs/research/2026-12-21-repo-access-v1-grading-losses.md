---
created: 2026-12-21
question: "Why did repo-access-v1 grader runs end invalid, why was base_matches_live false, and does v2 take the same path?"
---

# Repo-access trial: why v1 lost its gradings (diagnosed 2026-12-21)

**Both faults are systematic, both are still in v2, and neither changes what a
grader judged.** This follows up the v1 pipeline-health record
([#2095](https://github.com/bestdan/workflow-skills/pull/2095)), which found
that only 3 of 8 v1 gradings were usable. It works through that record's
"On lindev" steps, on lindev, from data read in place.

- **`base_matches_live: false` (4 of 8 gradings) is a transcription artifact.**
  The text the live reconciler saw and the enrolled reviewer's `diff.out`
  have the same content. They differ only at the end: either a trailing
  newline was added, or the `REVIEW_COMPLETE:` sentinel line was dropped.
  The live side is the `sources.json` that the co-review agent writes by
  hand, and `Grading.prepare` compares it byte for byte. Fix:
  [#2111](https://github.com/bestdan/workflow-skills/issues/2111).
- **Invalid runs (12 v1 rows) have two causes.** 9 rows failed the citation
  rule for `static` evidence. 8 of the 9 certainly ran under the reconciler
  text from before #2050, which fixed that prose and which v2 pins, and the
  ninth probably did. The other 3 rows are
  `Expecting value: line 1 column 1 (char 0)`: the grader exited cleanly but
  its `result` was not a bare JSON array. #2050 did not touch this, and one
  of the 3 ran after it. Fix:
  [#2112](https://github.com/bestdan/workflow-skills/issues/2112).

Both fixes change pinned files, so they wait for the protocol re-freeze
(v3 / astra-v2). Nothing here was re-registered, recovered or re-run. No v1
outcome is broken down by arm.

## Sources

Read on lindev on 2026-12-21, without writing to any of them:

- `~/.claude/co-review/trial-repo-access.jsonl`: 86 rows, all
  `repo-access-v1`. 66 are `graded`, 12 `invalid`, and 8 are appendix rows.
  This is the same set as the synced `trial/lindev.jsonl`, plus `reason`.
- `~/.claude/co-review-trial/runs/<run_id>/`: each run's `grade/grade.json`
  (the submitted grading input), `grade/grade.out` (the runner's summary) and
  each enrolled pair's `<reviewer>/diff.out`.
- `~/.claude/co-review-trial/gradings/<grading_id>/manifest.json`, for
  `created_at` and the packet labels.
- The code at `origin/main` `c61594d6`, whose `grade.py`,
  `co_review_verdicts.py` and `agents/co-review-reconciler.md` hash to the
  values pinned in `repo-access-v2.json` and `repo-access-astra-v1.json`.

## Invalid runs

### The reasons

All 12 `invalid` rows, in time order. `rec` marks a row from a `recover`
attempt.

| Grading    | Packet     | rec | Graded at (UTC)  | Reason                                                     |
| ---------- | ---------- | :-: | ---------------- | ---------------------------------------------------------- |
| `c6f5fe21` | swap codex |     | 2026-12-14 03:53 | `Expecting value: line 1 column 1 (char 0)`                |
| `c6f5fe21` | swap agy   |     | 2026-12-14 03:53 | `verdict 4 needs a file:line citation for static evidence` |
| `aa087306` | swap codex |     | 2026-12-14 04:02 | `verdict 2 needs a file:line citation …`                   |
| `aa087306` | swap agy   |     | 2026-12-14 04:02 | `verdict 3 needs a file:line citation …`                   |
| `aa087306` | base       |     | 2026-12-14 04:02 | `verdict 4 needs a file:line citation …`                   |
| `aa087306` | swap agy   |  ✓  | 2026-12-15 04:09 | `verdict 4 needs a file:line citation …`                   |
| `aa087306` | base       |  ✓  | 2026-12-15 04:09 | `verdict 2 needs a file:line citation …`                   |
| `c6f5fe21` | swap agy   |  ✓  | 2026-12-15 04:10 | `verdict 6 needs a file:line citation …`                   |
| `c6f5fe21` | swap codex |  ✓  | 2026-12-15 04:10 | `verdict 3 needs a file:line citation …`                   |
| `b562613d` | base       |     | 2026-12-15 13:52 | `Expecting value: line 1 column 1 (char 0)`                |
| `b562613d` | swap codex |     | 2026-12-15 13:52 | `verdict 10 needs a file:line citation …`                  |
| `3889e97e` | base       |     | 2026-12-16 03:13 | `Expecting value: line 1 column 1 (char 0)`                |

No row has a `stderr_tail`. `_collect` writes one only when the grader's
stderr is non-empty, so every invalid grader exited with empty stderr. No row
says `exit <n>`, so every one exited 0. Neither reason is a deadline,
cancellation or export failure: those make a run `missing`, not `invalid`.

8 runs ended `invalid` on their first attempt. The 2026-12-15 `recover`
attempt re-ran 5 of them. 4 failed again, as the table shows. The fifth,
`aa087306` swap codex, graded on recovery: it has no `invalid` recovery row,
and all 8 rows with `recovered: true` and `status: graded` in the rows file
are this run's, graded at 2026-12-15 04:09 UTC. That leaves the 7 invalid runs
the earlier record counted, taking each run's state from its latest row. The
earlier record says all 4 recoveries failed: those are the 4 that failed, and
it leaves out the fifth, which graded. Each run that failed twice failed the
same rule both times, though at a different verdict index, except `c6f5fe21`
swap codex. It first failed to parse, and on recovery it failed the citation
rule.

### Cause 1: a static verdict with no `path:line` in its rationale (9 rows)

`validate_verdicts` in `scripts/co_review_verdicts.py` raises
`verdict {i} needs a file:line citation for static evidence` when a verdict's
evidence is `static` and its `rationale` has no `CITATION` match.
`parse_grader_output` in `grade.py` turns that into the run's reason. One
failing verdict voids the whole run: the failing index ranges from 2 to 10, so
each of these runs had earlier verdicts that passed.

The reconciler text graders received said only to "cite the checked code or
contract as `path:line`", without saying the citation belongs in `rationale`.
#2050 (merged 2026-12-15 13:46 UTC) rewrote it: "cite checked code or contract
in `rationale` as a `path:line` token; `file`/`line` name the finding". It also
moved v1's pinned hash for `agents/co-review-reconciler.md` from `4b8c24ea…`
to `ece4c79f…`.

- 8 of the 9 rows graded before #2050 merged, so they ran under the old text.
- `b562613d` enrolled at 13:44 UTC, under the old pin, and its grading started
  at 13:51 UTC. The graders read the reconciler from the installed plugin
  (`grader_instructions(plugin_root)`), and release v2.297.17 was cut at 13:47
  UTC. Whether the plugin had updated by 13:51 is not recorded, so this row is
  probably, but not certainly, old text.
- The only grading that certainly ran under the new text, `3889e97e`, has no
  citation failure. That is one grading of 2 runs, which is too few to show
  that #2050 is enough.

**No new fix issue for the citation prose.** v2 and astra-v1 both pin
`ece4c79f…`, so #2050's wording is already in force. #2112 item 3 asks the
re-freeze to decide whether one bad verdict should still void a whole run. The
v2 safety look should count invalid rows by reason, so that a recurrence shows
up early.

### Cause 2: the grader's `result` is not a bare JSON array (3 rows)

`Expecting value: line 1 column 1 (char 0)` is the `ValueError` text from
`json.loads`. `parse_grader_output` parses twice. A failure on the outer
envelope returns the fixed reason `output is not JSON`, so this message comes
from the inner `json.loads(result)`. The envelope parsed, `is_error` was not
true, and `result` was a string. That string, after `.strip()` and the
`_FENCE_RE` unwrap, does not begin with JSON.

The grader token counts back this up. Every row carries
`grader_input_tokens`, which `attempt_usage` fills in only when every started
grader's envelope reported `usage`. So each grader returned a well-formed
`claude -p --output-format json` envelope.

What the `result` held can't be read. The grader's stdout goes to
`tempfile.mkdtemp(prefix="co-review-grade-")` and is not kept, and the stderr
tail is empty. The candidates are prose before the array, a fence with text
around it (`_FENCE_RE` matches only a result that is wholly one fenced block),
or an empty reply. The instruction "Return a JSON array and nothing else" is
prose, and the grader command has no `--json-schema`. The matcher has one
(`MATCHER_SCHEMA`) and reads `structured_output`. `3889e97e` hit this after
#2050, so #2050 does not cover it.

**Fix: [#2112](https://github.com/bestdan/workflow-skills/issues/2112).**
Make the grader's output structural (`--json-schema`), and keep an invalid
run's `result` text in the run dir, named on the row like `stderr_tail`, so
the next one can be diagnosed without a re-run.

## `base_matches_live: false`

`Grading.prepare` in `grade.py` sets
`base_matches_live = all(s["diff"] == live_by_label[s["label"]] …)`. Here
`s["diff"]` is the enrolled pair's `diff.out`, decoded by `arm_section`, and
`live_by_label` is the `findings` from the `sources.json` that the co-review
agent writes at step 8 of `skills/co-review/references/repo-access-trial.md`.

For grading `9d563885` (run `2026-12-15T08-38-16Z-bcd4`, codex as
`Reviewer E`), the two texts are one finding at
`…/monarch/tests/test_normalize.py:263`, with the same wording. They differ
only at the end:

```text
diff.out: "…or retain the fixture test.\n\nREVIEW_COMPLETE: FINDINGS"
live:     "…or retain the fixture test.\n\n"
```

The same comparison across every enrolled label in all 8 gradings, with an
extra check that removes the terminal `REVIEW_COMPLETE:` line and trailing
newlines from both sides:

| Grading    | Reviewer | Byte-equal | Difference                                   |
| ---------- | -------- | :--------: | -------------------------------------------- |
| `c6f5fe21` | codex    |     no     | live adds a trailing `\n` after the sentinel |
| `c6f5fe21` | agy      |    yes     | —                                            |
| `aa087306` | codex    |     no     | live adds a trailing `\n` after the sentinel |
| `aa087306` | agy      |    yes     | —                                            |
| `9d563885` | codex    |     no     | live drops the sentinel line                 |
| `f95cb784` | codex    |    yes     | —                                            |
| `eba8335c` | codex    |    yes     | —                                            |
| `d16f3c08` | codex    |    yes     | —                                            |
| `b562613d` | codex    |     no     | live drops the sentinel line                 |
| `3889e97e` | codex    |    yes     | —                                            |

**The difference is rendering only, in all 4.** After normalising, every
label matches. No finding was added, dropped or reworded. agy's `diff.out`
ends in a newline and codex's does not, which is why only codex labels miss:
the agent's copy tends to end the text with a newline, and sometimes leaves the
sentinel out.

The packets the graders saw differ even less. `render_packet` strips leading
and trailing newlines from each source's findings, so for `c6f5fe21` and
`aa087306` the rendered base and live packets are byte-identical. For
`9d563885` and `b562613d` they differ by the one `REVIEW_COMPLETE:` sentinel
line. Dropping these gradings whole costs half the v1 gradings and protects
nothing.

**Fix: [#2111](https://github.com/bestdan/workflow-skills/issues/2111).**
Either `submit` takes an enrolled source's live text from its `diff.out`, so
both sides come from the same bytes, or the comparison normalises the sentinel
and trailing newlines first.

## Does v2 take the same path?

Yes, for both faults.

- `grade.py`, `co_review_verdicts.py` and the reconciler at `origin/main` hash
  to the values pinned in `repo-access-v2.json` and
  `repo-access-astra-v1.json`. The only change to `grade.py` since v1's
  gradings is #2057 (CLI-version handling). It does not touch
  `parse_grader_output`, `_FENCE_RE`, `arm_section` or `Grading.prepare`.
- Step 8 of `repo-access-trial.md` still has the agent write `sources.json`
  by hand.
- lindev has no v2 or astra rows yet. The rows file holds only
  `repo-access-v1`, and `~/.claude/co-review-trial/repo-access-astra-v1/`
  holds setup state but no gradings. There are no v2 invalid reasons to count.

## What this record did not do

- It did not compute or report any verdict, agreement or high-finding overlap
  by arm. v1's cohorts are closed and not analysed (design, "CLI versions").
- It did not run `audit` or `recover`, re-register v1, re-run a grader, or
  write anywhere under `~/.claude/co-review-trial/` or
  `~/.claude/co-review/`.
