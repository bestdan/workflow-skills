# Stamping the PR

The procedure behind SKILL.md step 8's stamp sentence. The ledger never reaches
the PR, so a reader on GitHub cannot learn from it that the PR was reviewed.
The stamp is the one record of a co-review on the PR itself. It is a single PR comment whose
body opens with a fixed marker:

```
<!-- co-review-stamp v1 head=<40-hex sha> -->
```

followed by one line a human can read. The fleet view's review-queue gauge
(`scripts/task-dashboard/github_fleet.py`) counts a PR as co-reviewed only
when that sha equals the PR's **current** head. The marker format is a
contract with that parser. Change one only together with the other.

## When

`co-review-round.py record` makes the stamp at step 8, in the default disposition,
`--non-interactive` included, and in [GitHub Actions mode](pr-guards.md#github-actions). It
returns the stamp's line as `summary`, and `close` stamps again at step 12 with that same
line. Never under `--local`, which
has no PR. Record it as `stamp ➖ not applicable — --local` on the reviewer
line.

**Under `--post` the stamp waits until the approved review is on the PR**, where `close`
makes it. The PR is someone else's, so nothing goes on it before the user approves, and
a round they decline leaves no stamp.

Step 8 is the right point because the review is finished there. The reconciler
has graded every finding, and everything after step 8 acts on those grades
without reviewing anything again.

## Which head

**The stamp names `head_sha`, which is the head
the diff and every reviewer read.** It never names a commit co-review pushed
itself. Step 12's fix commit is unreviewed by construction: the reconciler
graded findings before the fixes existed, and no step reviews them afterwards.
So once auto-fix pushes, the stamp names the pre-fix head and the gauge reads
the PR's new head as un-reviewed. That is correct, and it is the signal for
the next round that step 12 recommends or declines. A later run that reviews
the new head re-stamps the same comment with that head. The exception is a
round that passed, or passed with only wording fixes and optional findings left
unfixed:
`co-review-carry.py` re-stamps for the fix commit with a line saying whose
pass it carries
([`status.md`](status.md#carrying-a-pass-to-the-fix-commit)).

`scripts/co-review-stamp.py` edits this account's existing stamp in
place, and posts one only when there is none. If this account has left more than one stamp,
it keeps the oldest and deletes the rest. It never touches another account's comment.

## Reading the outcome

`written` holds the receipt, `created`, `updated` or `unchanged`. Put `stamp ✅ <receipt>`
on section 1's reviewer line, or `stamp ⚠️ <receipt> — <the warning>` when a duplicate could
not be deleted. A stamp in `failed` is a warning, never a stop: put
`stamp ❌ not written — <the error>` there and carry on after the one rerun `next` asks for.
A missing stamp costs the gauge one PR until the next run, and a failed run costs the whole
review.

## The evidence record

The merge lander needs the round's outcome as data, not prose, and only the
facts it demotes on. So at the end of step 12, in the default and GitHub
Actions dispositions, `close` stamps again with the same head and summary, plus one
JSON record. It validates the record and keeps it in the same comment as a hidden block after the
summary line. A commit status cannot carry it, because its description holds
only 140 characters.

Give `close` one JSON file, whose values mean what the rest of this section says:

```json
{
  "findings": [
    {
      "verdict": "medium",
      "disposition": "deferred",
      "decoration": "non-blocking"
    }
  ],
  "recommendation": "no further round",
  "consult_calls": [],
  "verification_open": 0,
  "post_release": 0,
  "applied_behavioural": 0
}
```

`findings` lists every finding in the reconciler's order, the skipped ones included, with
its final disposition and its verdict unchanged.

- Verdicts are `high`, `medium`, `wrong`, `not-applicable` and `out-of-scope`.
- Dispositions are `fixed` (actually applied), `deferred`, `posted` and
  `dropped`.
- Decorations are `blocking`, `non-blocking` and `if-minor`.
- A high or medium `(blocking)` finding outside `fixed` counts as unresolved,
  including a declined one marked `dropped`, and holds the lander. A
  `(non-blocking)` or `(if-minor)` finding never counts, whatever its verdict
  or disposition: it is optional by definition, so one worth doing becomes
  follow-up work, not a hold
  ([decision](../../../dev_docs/decisions/2026-12-13-only-blocking-findings-hold-the-lander.md)).

The other keys:

- `recommendation`: step 12's `another round` or `no further round`.
- `consult_calls`: each medium call settled or left
  provisional without the owner, or `[]`. Each entry has `confidence` (integer percent,
  or `100` for a low-stakes call decided without a consultant) and `kind`
  (`technical` or `preference`). For provisional stack decisions use
  `{"confidence": 0, "kind": "stack"}`. The lander holds on stack decisions.
- `verification_open`: open or inconclusive pre-merge checks, `0` if all are closed.
- `post_release`: checks that need a release. The lander reports them separately.
- `applied_behavioural`: needed only with a fix commit. The
  [behavioural fix count](status.md#carrying-a-pass-to-the-fix-commit).
- `test_review_fixes`: needed only if the
  [early test review](test-review.md#the-early-review) had findings in time. How many
  of them the fix commit answers. Above 0, `recommendation` must be `another round`.

A run that never reaches the end of step 12 leaves the step-8 stamp, which
carries no record, so the lander reads "no evidence" and holds the PR. That is
the intended failure mode. Read it back with
`scripts/co-review-evidence.py --repo <owner>/<name> --pr <n> --head <sha>`,
which prints the record or exits 3 when there is none for that head. It reads
the calling account's stamp and the repo owner's, so a round the owner ran
still counts when a bot account lands the PR. On an org-owned repo only the
calling account's stamp counts.
