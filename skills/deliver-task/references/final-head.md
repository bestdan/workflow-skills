# The final-head check

Co-review is bounded at two rounds, and a round's own fix commit is unreviewed
by construction ([`stamping.md`](../../co-review/references/stamping.md#which-head)).
So a fix pushed after the last round sits on a head no reviewer has read. The
hand-off has to say so as a merge blocker, not as a recommendation.

## Require a completed round

Capture the run ID and pinned reviewed SHA from every started co-review
invocation, including an early exit. At step 7 use the latest started round,
even when an earlier round passed:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record-inputs.py" handoff --run-id <id> --repo <owner/name> --pr <n> --head-sha <reviewed-sha>
```

Require exit 0. This rechecks successful reviewer coverage, validated grades
and recording preflight from the saved decisions under the run lock. It also
requires GitHub's live base branch to match the saved branch. The branch tip
may advance. Reconciliation uses the reviewed SHA, and the final-head check
below handles a later carried fix. The gate reads neither the ledger nor
GitHub status. If the check fails or the started round has no usable run ID,
report the gap, leave the draft and tracker state in place and park under
`--run-state` per step 5. Step 5 still owns explicit skips and pre-dispatch
unavailability when no round started.

## The final-head check

After the completed-round gate and before the handler's hand-off, write the
PR's current body to a file in the task's temp directory (step 4), then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/final-head-check.py" --repo <owner/name> --pr <n> --body-file <body>
```

The script compares the PR's head with the head each trusted co-review stamp
names. A head a round reviewed counts as seen, and so does a fix commit that
`co-review-carry.py` carried a passing round's verdict to.

| exit | meaning                     | do                                                                                                 |
| ---- | --------------------------- | -------------------------------------------------------------------------------------------------- |
| `0`  | a round saw this head       | push the body (the script has removed any earlier blocker block from it)                           |
| `3`  | no round saw it             | the script has put the blocker block at the top of the body file; follow "When the head is unseen" |
| `1`  | no verdict (a `gh` failure) | the body file is untouched; re-run once, then follow "When the check cannot answer"                |
| `2`  | usage error                 | fix the call                                                                                       |

Push the body with `gh pr edit --body-file` only once the check is final, after
any extra round below and its re-run, then run the closing check (step 4).

## When the check cannot answer

Exit `1` twice: put `final head review unverified: <reason>` on the hand-off's
verdict line and make it the first **For you** item. The `<reason>` is the text
after `reason=` on the script's `HEAD: unknown` line. The options are to read
the PR's co-review stamp comment against its head by hand, or to hand off
unverified. The PR body is left as it was.

## When the head is unseen

**A `GUARDED: <path>` line** names a guard or hook file changed since the
nearest reviewed head (the set is in the script's docstring). That is the code
where an unread fix costs most, so the two-round bound gives way once: run
**one** more co-review round on the PR, naming those paths as its focus, and
apply only its `(blocking)` fixes. Require that round to pass the
[completed-round gate](#require-a-completed-round) before re-running the
final-head check or making any hand-off writes. If that round pushed
a fix, expect exit `3` again: co-review never carries a pass past an applied
`(blocking)` fix. Whatever it says next stands; a third round never earns a
fourth. `GUARDED: unknown` means no
reviewed head is an ancestor of this one, or the clone lacks a commit, so the
guard question has no answer. It earns no extra round; name it in the
hand-off's **For you** item as unverified guard coverage.

Once the check is final and still exits `3`:

- **Post the `MARKER:` line** to the task's tracker item: the issue on gh-issue,
  Linear and Jira, the PR itself on repo-pr. Not before: a re-run that exits
  `0` clears the body's block, but nothing clears a tracker comment.
- **Lead the hand-off with it.** It goes on the summary's verdict line and is
  the first **For you** item, with the options: run another round on the head,
  or merge it unread. With `--questions`, append it there too, because the
  hand-off summary never reaches `REPORT.md`.

The hand-off still goes ahead. The lander already holds a head that has no
co-review evidence (`scripts/land-pr.py`), so the marker tells the reviewer
why, rather than adding a second gate.
