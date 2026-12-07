# The final-head check

Co-review is bounded at two rounds, and a round's own fix commit is unreviewed
by construction ([`stamping.md`](../../co-review/references/stamping.md#which-head)).
So a fix pushed after the last round sits on a head no reviewer has read. The
hand-off has to say so as a merge blocker, not as a recommendation (#1012).

## The call

Run it first in step 7, before the handler's hand-off. Write the PR's current
body to a file in the task's temp directory (step 4), then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/final-head-check.py" --repo <owner/name> --pr <n> --body-file <body>
```

The script compares the PR's head with the head each trusted co-review stamp
names. A head a round reviewed counts as seen, and so does a fix commit that
`co-review-carry.py` carried a passing round's verdict to.

| exit | meaning                     | do                                                                                                    |
| ---- | --------------------------- | ----------------------------------------------------------------------------------------------------- |
| `0`  | a round saw this head       | push the body back (the script removes any earlier blocker block from it)                             |
| `3`  | no round saw it             | the script has put the blocker block at the top of the body file; follow "When the head is unseen"    |
| `1`  | no verdict (a `gh` failure) | the body file is untouched; re-run once, then carry `final head review unverified: <reason>` as below |
| `2`  | usage error                 | fix the call                                                                                          |

On `0` or `3`, push the body with `gh pr edit --body-file` and run the closing
check (step 4) after it.

## When the head is unseen

- **A `GUARDED:` line** names a guard or hook file (`scripts/guard-*.py`,
  `hooks/`) changed since the nearest reviewed head. That is the code where an
  unread fix costs most, so the two-round bound gives way once: run **one**
  more co-review round on the PR, naming those paths as its focus, and apply
  only its `(blocking)` fixes. Then re-run the check. Whatever it says next
  stands; a third round never earns a fourth.
- **Post the `MARKER:` line** to the task's tracker item: the issue on gh-issue,
  Linear and Jira, the PR itself on repo-pr.
- **Lead the hand-off with it.** It goes on the summary's verdict line and is
  the first **For you** item, with the options: run another round on the head,
  or merge it unread. With `--questions`, append it there too, because the
  hand-off summary never reaches `REPORT.md`.

The hand-off still goes ahead. The lander already holds a head that has no
co-review evidence (`scripts/land-pr.py`), so the marker tells the reviewer
why, rather than adding a second gate.
