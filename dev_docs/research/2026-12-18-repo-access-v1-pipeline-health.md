---
created: 2026-12-18
question: "Did the repo-access trial's grading pipeline work on the retired v1 data, and what must be fixed before v2 enrolls?"
---

# Repo-access trial: v1 pipeline health (checked 2026-12-18)

**The records join up correctly, but two faults lost five of the eight v1
gradings.** Only 3 of 8 gradings could have been analysed. Seven of the 18
grader runs ended `invalid`, and recovery failed again on every run it was
tried on. Four gradings have `base_matches_live: false`, and
`co-review-trial/descriptive.py` drops those whole. v2 uses the same grader,
recovery and packet code, so it will lose gradings at the same rate unless
these are fixed. A fix to either is a material change under the
[design](../designs/2026-12-06-reviewer-repo-access-rct.md#decision-and-freeze),
which is cheapest now, before v2 has enrolled any pairs.

The causes are not knowable from the synced data. The diagnosis has to run
on lindev, the only host with v1 gradings: see [On lindev](#on-lindev).

## What was checked, and what was not

Source: `trial/lindev.jsonl` in the shared ledger clone
(`~/.claude/co-review/shared/trial/`), pulled 2026-12-18. It holds 86
records, all `repo-access-v1`: 78 `grade` rows and 8 `manifest` records, from
8 runs between 2026-12-14 and 2026-12-16.

The check looked only at the pipeline: joins, run status, field fill and the
packet-integrity flag. **It did not look at verdicts by arm.** v1's cohorts
are closed and not analysed (design, "CLI versions"), and reading outcomes
now would be the interim look the protocol rules out. Keep it that way on
lindev too: nothing below needs a verdict broken down by `diff` or `repo`.

## Findings

**Joins are clean.** Every grade row's `grading_id` has a manifest, and every
manifest has rows. Each manifest's runs match the runs that have rows. Every
row's `pair_keys` matches its manifest's enrolled reviewers. Each enrolled
label is `diff` in the base packet and `repo` in its own swap packet, as
designed. Graded rows have `graded_at`, usage and token fields filled in.

**Invalid grader runs: 7 of 18 runs (39%).** A run's state is the status of
its last row (the ledger-sync design, "Reading it").

| Packet | Target | Runs | Graded | Invalid |
| ------ | ------ | ---: | -----: | ------: |
| base   | —      |    8 |      5 |       3 |
| swap   | codex  |    8 |      6 |       2 |
| swap   | agy    |    2 |      0 |       2 |

- Four invalid runs were sent through `recover`, and all four came back
  `invalid` again (`c6f5fe21`'s two swaps, `aa087306`'s base and agy swap).
  Since every retry failed, the cause is probably something that fails every
  time, not a flaky one.
- Grading `b562613d` lost both of its runs, so its pair has no grades at all.
- The sync drops each row's `reason` on purpose, so the causes are only in
  lindev's local rows file.

**`base_matches_live: false` in 4 of 8 gradings (36 of 78 rows):**
`c6f5fe21`, `aa087306`, `9d563885` and `b562613d`. False means at least one
enrolled label's `diff.out`, as `arm_section` renders it, is not byte-equal
to the findings the live review submitted for that label
(`grade.py`, `Grading.prepare`). Since it happens in half the gradings, the
cause looks systematic, not a rare edge case. One likely kind of cause is a
difference in rendering or whitespace between `arm_section(diff.out)` and
the submitted `findings`, not a real difference in content. That is a guess
to confirm or rule out on lindev.

**Combined loss.** Gradings with neither problem: `f95cb784`, `d16f3c08` and
`eba8335c`, so 3 of 8.

## On lindev

Run these in a worktree of this repo on lindev. Each step says what to
record; put the answers in a follow-up to this record or in the issue that
fixes the fault.

1. **Read the invalid reasons.** The rows file is
   `~/.claude/co-review/trial-repo-access.jsonl`. Select rows with
   `trial_version` `repo-access-v1` and `status` `invalid`, and print
   `grading_id`, `packet`, `target`, `recovered`, `reason` and `stderr_tail`.
   Each `stderr_tail` names a file in the grading's run dir holding the last
   8 KiB of the grader's stderr; read those. The eight gradings are listed
   below. Record the distinct reasons, and whether originals and recoveries
   fail the same way.
   - `audit` and `recover` take `--trial-version`, but v1 is superseded and
     not registered, so they may refuse `repo-access-v1`. If they do, read
     the rows directly as above and don't re-register v1.
2. **Classify each reason.** Into one of the following, and check which
   rule in `grade.py` marks the run invalid:
   - grader output that fails the verdict schema;
   - the grading deadline;
   - a packet or capture export failure;
   - something else.
3. **Find why `base_matches_live` is false.** For one mismatched grading
   (`9d563885` is codex-only, so the simplest), find its run dir under
   `~/.claude/co-review-trial/runs/<run_id>/`. Compare, per enrolled label,
   `arm_section` of the label's `diff.out` with that label's `findings` in the
   submitted grading input (`grade.json`). Diff the two texts and record
   whether they differ in rendering only (whitespace, ordering, headers)
   or in content.
   - If the difference is in rendering only, the fix is to normalise both
     sides before comparing. If the content differs, the diff child is not
     reproducing the live review, which is a bigger finding. Either way,
     write it down before changing code.
4. **Check whether v2 is affected.** Confirm the code path from steps 2 and 3
   is unchanged in the current `grade.py`. If any v2 gradings exist on
   lindev by then, repeat step 1 for `repo-access-v2` (counts and reasons
   only).
5. **Don't** compute or report verdicts, agreement or high-finding overlap by
   arm for v1.

| Grading    | Run id                      | Reviewers  | Invalid runs | `base_matches_live` |
| ---------- | --------------------------- | ---------- | -----------: | ------------------- |
| `c6f5fe21` | `2026-12-14T03-47-20Z-071a` | codex, agy |            2 | false               |
| `aa087306` | `2026-12-14T03-57-43Z-8025` | codex, agy |            2 | false               |
| `9d563885` | `2026-12-15T08-38-16Z-bcd4` | codex      |            0 | false               |
| `f95cb784` | `2026-12-15T12-23-17Z-c08a` | codex      |            0 | true                |
| `eba8335c` | `2026-12-15T13-41-45Z-7c0f` | codex      |            0 | true                |
| `d16f3c08` | `2026-12-15T13-43-05Z-a2c2` | codex      |            0 | true                |
| `b562613d` | `2026-12-15T13-44-16Z-92ab` | codex      |            2 | false               |
| `3889e97e` | `2026-12-16T03-09-57Z-66de` | codex      |            1 | true                |
