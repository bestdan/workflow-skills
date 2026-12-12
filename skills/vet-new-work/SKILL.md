---
name: vet-new-work
description: Use when you, the agent, spot extra work mid-task that nobody asked for — adjacent cleanup, a follow-up fix, a gap or bug outside the current task's scope, something you were about to file as an issue or list under "Not done" / "Follow-ups" in a PR body, or the minor findings a code review left unfixed (deferred, skipped, leftover nits). Also use before opening a PR and before asking to merge, to reconcile what was filed and dropped. Vets each item (worth doing, already tracked, worth more than it costs), has a second agent confirm survivors, files them via /add-task, and reports every drop as a visible line. Not for work the user asks to capture (that is /add-task directly) or the owner's own new ideas.
---

# vet-new-work — decide spotted work when it is spotted

When you notice work outside the task, two easy moves both cost the owner. Filing
it at once grows the tracker faster than anyone closes it. Listing it under "Not
done" in a PR body buries the decision where nobody reads it again. Decide it
now, cheaply, and let only the survivors reach the tracker.

**Trigger.** Nothing in the tool stream marks the moment work is spotted, so this
skill relies on one always-loaded line in the user's own `AGENTS.md` or
`CLAUDE.md`:

> When you spot extra work, or before opening a PR or asking to merge, load the `workflow-skills:vet-new-work` skill.

**Not this skill:** work inside the current task's scope (just do it), work the
user explicitly asks you to capture (`/add-task` directly), and the owner's own
new ideas.

## 1. Note it and keep going

Write the item down in one line — what it is, where you saw it — and carry on
with the task. Vet items in a batch at a natural pause, or at the latest at the
reconciliation events in step 5. Do not stop the task to vet one item.

## 2. The three tests

Run them in order; the first failure drops the item.

1. **Worth doing?** Name what it moves, concretely: a measured figure (owner
   wait time, agent wait time, trivial or permission prompts, session
   switching), a real breakage with its symptom, or product value a user would
   notice. "Cleaner", "more consistent" or "might bite later" names nothing —
   fail it.
2. **Already tracked?** Search the active tracker and open PRs (step 3). A
   match fails the item as a duplicate; if the match lacks something you saw,
   add one comment to it instead of filing, and list it as a `Commented:` line
   in step 5. Two handlers hold the addition for the owner instead, as a
   `Held for your call:` line: on `jira` (`comment on <key> — <what to add>`),
   because a comment notifies people as a filing does, and on `repo-pr`
   (`add to <task path> — <what to add>`), which has no way to comment on a
   task file. A match that is an open PR still takes the comment
   (`gh pr comment <n> --body-file <file>`).
3. **Worth more than it costs?** Count the cost of vetting, filing, triaging,
   doing and reviewing it, not just the benefit. A small benefit that costs an
   owner review round fails.

**A failure is a decision, not a burial.** Record it as one line for the step-5
list: `Dropped: <item> — <reason>`. The owner can overturn it.

## 3. Search the tracker the handler names

Resolve the handler as `commands/task-config.md` → "Resolving the handler"
describes (if the path does not resolve, Glob
`**/handlers/assets/task-config-resolve.py`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" handler
```

Any non-zero exit → relay its stderr and treat test 2 as unanswered: the item
cannot pass, so list it as `Held for your call: <item> — <the error>`, not
filed. Otherwise search that tracker,
never GitHub by assumption, with the per-handler query in
[`references/tracker-search.md`](references/tracker-search.md). Use two or three
distinctive terms from the item, not its full title.

## 4. Survivors get a second, independent vet

For items that pass all three tests, run the `agent-guidance:consult` skill,
one consult for the whole batch, one decision per item (`D1: file <item>, or
drop it?`). Follow that skill for the brief and the model; give the consultant,
per item:

- what the item is and where you saw it (paths, commands);
- its test-1 justification (a figure, a symptom, or user value), and how you
  know it;
- the tracker search you ran and what it returned;
- your cost estimate from test 3.

This step overrides one row of consult's step-4 table on purpose. Consult
counts anything published as hard to undo and sends it to the user; here the
step-5 list is the owner's undo, since any filing it names can be closed.
The override stops at Jira: a Jira filing notifies people and can start
automation that closing it does not undo.

Then, per item:

- **Consultant says file, at 70% confidence or higher, and the handler is
  `jira`** → do not file: list it as `Held for your call: <item> —
  <justification>` in step 5.
- **Consultant says file, at 70% confidence or higher, on any other handler** →
  file it with `/add-task`, without asking the owner. Its agreement stands in for
  `/add-task`'s confirmations: show `/add-task`'s step-5 draft without waiting, and
  take your own estimate for `/add-task`'s step-4 size (1, 2, 3 or 5) without asking. File at
  `status: new`, priority `low` unless the justification says otherwise, and
  put the test-1 justification in the task's Context. An estimate above 5, a
  failed dependency check, and any prompt the handler itself requires still go
  to the owner.
- **Consultant says drop, or is below 70%** → drop it, with the
  consultant's crux as the reason line.

If `agent-guidance:consult` is not installed, do not file: list each survivor
as `Held for your call: <item> — <justification>` in step 5 instead.

## 5. Reconcile at a concrete event

"End of session" never comes — sessions rarely end on purpose. Reconcile at
these instead:

- **When you open a PR**,
- **When you ask to merge** (or report a PR ready for review), and
- **When you report a task complete without opening a PR**, if any item is
  still unreported.

Vet anything still pending, then put this block in your reply to the owner, not
in the PR body:

```
New work vetted this session:
- Filed: <link, or the staged task path for repo-pr local staging> — <title> (<justification>)
- Commented: <link> — <what was added>
- Dropped: <item> — <reason>
- Held for your call: <item> — <why>
```

List every item since the last reconciliation, including drops. Omit the block
only when nothing is new since the last reconciliation. The owner may overturn
any line: a drop becomes `/add-task`, a filing becomes a close.

## Measuring it

It is working when the tracker's opened-to-closed ratio falls and few
vetted filings are later closed as not worth it.
