# Standalone Claude.ai co-review

Use the supplied diff, files and review comments as your review inputs. If the
diff is missing, obtain it before reviewing. Use a pinned capture when the
local checkout differs from the reviewed head.

Review the diff and join every reviewer task you launched before starting
reconciliation. Use only completed reviews in the blind packet. Report a
requested reviewer that exceeded its deadline as timed out. Follow
[step 8](SKILL.md) for the blind packet and judging rules. Spawn the reconciler and
validate its array by items 1 to 3 of
[Record the grades](references/written-steps.md#record-the-grades), with the bundled
`scripts/tree-drift-guard.sh` (in a Git worktree only) and
`scripts/co_review_verdicts.py`.

Present the validated findings in chat. The round driver (every
`co-review-round.py` command in `SKILL.md`), saved reviewer plan, completion
command, ledger, stamp, and commit status are part of the installed plugin
workflow, so skip them here.
