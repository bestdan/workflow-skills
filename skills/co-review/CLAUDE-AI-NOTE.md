# Standalone Claude.ai co-review

Use the supplied diff, files and review comments as your review inputs. If the
diff is missing, obtain it before reviewing. Use a pinned capture when the
local checkout differs from the reviewed head.

Review the diff and join every reviewer task you launched before starting
reconciliation. Use only completed reviews in the blind packet. Report a
requested reviewer that exceeded its deadline as timed out. Follow
[step 8](SKILL.md) for the blind packet and judging rules, then
[grade the findings](#grade-the-findings) below.

Present the validated findings in chat. The round driver (every
`co-review-round.py` command in `SKILL.md`), saved reviewer plan, completion
command, ledger, stamp, and commit status are part of the installed plugin
workflow, so skip them here.

## Grade the findings

These steps stand in for the driver's `collect` and `record`. `<skill folder>`
is the absolute path of the folder that holds this file.

1. **Before the spawn,** in a Git worktree only, run
   `"<skill folder>/scripts/tree-drift-guard.sh" snapshot "<TREE_SNAPSHOT>"` with a temp path outside the
   worktree. Then spawn one fresh sub-agent that inherits none of this conversation. Give
   it the packet, the diff and step 8's judging rules, and ask for only the JSON array.
   Tell it to change no file, stage nothing and run no command that writes.
2. **When it returns,** if step 1 took a snapshot, run the guard's `verify` with the same path. Exit 1 means drift:
   report it without attribution and exclude unexpected edits from fixes. Report guard
   errors as unverified. Repeat this if the sub-agent runs again.
3. **Save and validate the array.** Save the whole reply, unchanged, to a file outside the
   worktree. Require exit 0 from `python3 "<skill folder>/scripts/co_review_verdicts.py" <reconciler.json>`
   with one `--label "<neutral label>"` per packet source. If validation fails, ask the
   same sub-agent once to correct the array. If it fails again, report an incomplete
   review and do not use the grades.
