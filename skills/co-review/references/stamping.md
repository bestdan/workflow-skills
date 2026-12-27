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

In a round `prepare` started, `co-review-round.py record` makes the step-8 stamp and
returns its `summary`, and `close` makes the step-12 stamp with that same summary.

Stamp right after the recording call in step 8, in the default disposition,
in [GitHub Actions mode](pr-guards.md#github-actions) with its extra pins,
and under `--non-interactive`. Never under `--local`, which
has no PR. Record it as `stamp ➖ not applicable — --local` on the reviewer
line.

**Under `--post` the stamp waits until the approved review is on the PR**, where `close`
makes it. The PR is someone else's, so nothing goes on it before the user approves, and
a round they decline leaves no stamp.

Step 8 is the right point because the review is finished there. The reconciler
has graded every finding, and everything after step 8 acts on those grades
without reviewing anything again.

## Which head

**The stamp names `headRefOid` from step 3's metadata read, which is the head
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

## The call

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-stamp.py" --repo <owner>/<name> --pr <n> --head <headRefOid> --expect-current-head <headRefOid> --expect-base-branch '<baseRefName>' --summary "<one line>"
```

**Type the plugin's absolute path in place of `${CLAUDE_PLUGIN_ROOT}`.** The variable is
not expanded in this file or in the Bash tool, so a literal copy runs
`/scripts/co-review-stamp.py` and exits `2`.

- `<owner>/<name>` is the repo resolved in step 2. Under `--post` that can be
  a repo other than `cwd`'s.
- `--head` takes the full 40-character sha, never a short one. The script
  refuses anything else, because a short sha would never equal the head the
  gauge compares it against.
- `--expect-base-branch` takes step 3's pinned branch name. The branch's tip may advance after dispatch.
- `--summary` is one line naming the reviewers that ran and counting the
  reconciler's verdicts, drawn from the same facts as the reviewer line, for
  example `claude ✅ · codex ✅ · agy ➖ — 7 findings: 2 high, 3 medium, 2 skipped`.
  Never put scores or ledger contents in it.

Call it by the plugin-root path exactly as written, as with the recorder. A
relative `scripts/…` path resolves only inside this plugin's own repo.
It writes to GitHub, so run it unsandboxed.

The script reads the PR's comments, edits this account's existing stamp in
place, and posts one only when there is none. A rerun with the same head and
the same summary writes nothing; a changed summary on the same head edits the
comment in place. If this account has left more than one stamp, it keeps the
oldest and deletes the rest. It never touches another account's comment.

## Reading the outcome

- **Exit 0** prints `STAMPED: <created|updated|unchanged> <url>`. Put
  `stamp ✅ <created|updated|unchanged>` on section 1's reviewer line.
- **Exit 0 with a `co-review-stamp: warning:` line on stderr** means the kept
  stamp was written but a duplicate could not be deleted. The PR names the
  right head, and the next run retries the delete. Put `stamp ⚠️ <outcome> —
  <the warning>` on the reviewer line and carry on.
- **Any other exit** is a warning, never a stop. Put `stamp ❌ not written —
  <the script's error line>` on the reviewer line and carry on. Don't retry
  in a loop. A missing stamp costs the gauge one PR until the next run, and a
  failed run costs the whole review.

## The evidence record

The merge lander needs the round's outcome as data, not prose, and only the
facts it demotes on. So at the end of step 12, in the default and GitHub
Actions dispositions, co-review stamps again with `--evidence <file>`: the same call, the same
head and summary, plus a JSON file holding one record. The script validates
the record and keeps it in the same comment as a hidden block after the
summary line. A commit status cannot carry it, because its description holds
only 140 characters.

In a round `prepare` started, `close` writes the files below, runs `finish`, stamps
and carries. Give it one JSON file, whose values mean what the rest of this section
says:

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

`applied_behavioural` is needed only with a fix commit. The commands below are for the
[written steps](written-steps.md#fix-and-finish).

After fixes and user answers, save the final findings array as
`$HOME/.claude/co-review-input/record/<run_id>.final-findings.json`. Update the
entries to their actual dispositions. Include every finding in reconciler
order, including skipped findings, and retain its verdict. Save only `verdict`, `disposition` and `decoration`.
For example, a deferred medium finding looks like this.

```json
[{
  "verdict": "medium",
  "disposition": "deferred",
  "decoration": "non-blocking"
}]
```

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

Save consult calls in `<run_id>.consult-calls.json` in the same directory.
Use `[]` when there are none. Include each medium call settled or left
provisional without the owner. Each entry has `confidence` (integer percent,
or `100` for a low-stakes call decided without a consultant) and `kind`
(`technical` or `preference`). For provisional stack decisions use
`{"confidence": 0, "kind": "stack"}`. The lander holds on stack decisions.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" finish \
  --pr <n> --run-id <id> --head-sha <full-reviewed-sha> \
  --verification-open <n> --next-round "<recommendation>" [--post-release <n>] \
  [--fix-head <full-pushed-fix-sha> --applied-behavioural <n>]
```

- Count open or inconclusive pre-merge checks in `--verification-open`.
  Pass `0` if all are closed. Pass `--post-release` for checks that need a
  release. The lander reports them separately.
- Pass step 12's `another round` or `no further round` recommendation.
- `launch` has saved `<run_id>.reviewer-diff.json` beside the other decisions. On the
  [written steps](written-steps.md), save step 5's successful JSON output (with its
  `omitted` array) there yourself. Its `--out` file holds the diff text ([generated files](generated-files.md)).
- Supply the pushed fix commit only when step 12 pushed it, with the
  [behavioural fix count](status.md#carrying-a-pass-to-the-fix-commit).
  The command checks the live PR head and previews the same carry rule the
  publisher uses.
- Use the `EVIDENCE:` path only after this invocation exits 0. It rebuilds
  the recorder inputs and evidence together before recording. A retry can
  report `RECORDED: duplicate, skipped` if step 8 already recorded the round.
  On success, stamp the reviewed SHA with this evidence. For
  `--expect-current-head`, use the pushed fix SHA if supplied to `finish` and
  the reviewed SHA otherwise. After that stamp,
  use the separate carry call only if the preview printed `CARRY: eligible`.
  The preview makes no GitHub writes.

A run that never reaches the end of step 12 leaves the step-8 stamp, which
carries no record, so the lander reads "no evidence" and holds the PR. That is
the intended failure mode. Read it back with
`scripts/co-review-evidence.py --repo <owner>/<name> --pr <n> --head <sha>`,
which prints the record or exits 3 when there is none for that head. It reads
the calling account's stamp and the repo owner's, so a round the owner ran
still counts when a bot account lands the PR. On an org-owned repo only the
calling account's stamp counts.
