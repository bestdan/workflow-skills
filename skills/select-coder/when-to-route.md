# When a task must go to a coder

Read this before writing any code for a claimed task. `/deliver-task` step 3 and
every executing path of `/do-tasks` follow it.

**Above 2 points, route the task.** Run `select-coder --non-interactive` on the
task's content, then dispatch its top pick, at the effort and speed it names, by
the `orchestrate-coders` rules.
Points come from the tracker's estimate (`est:` label, Linear estimate, `size`).
A task with no estimate counts as above 2. "It is only mechanical" and "it needs
judgment" are not exceptions: the first is what a cheap coder is for, and the
second is what the choice of coder is for.

**In place** means the session that owns the task writes the code. Only three
reasons allow it:

| Reason        | When                                                                                                                                                 |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `small`       | The estimate is 2 points or less. Never under `run_profile: less-claude`, which routes every task                                                    |
| `routed`      | This session is the coder the task was routed to, and its brief says so                                                                              |
| `unreachable` | No coder can be dispatched from here, such as a subagent that cannot enter a worker's worktree. Name what blocked it in the hand-off's process notes |

A coder that fails is not `unreachable`. Follow the retry rule in
`orchestrate-coders`.

## Record it

Put one line in the PR body, saying who wrote the diff:

- `Coder: codex:gpt-6.2-sol (t3)`: a routed coder, and how it was dispatched
  (`t3`, `cli` or `agent`; a custom `command:` coder is `cli`)
- `Coder: in place (small)`: one of the three reasons above

Before hand-off, check the body:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coder-line-check.py" --body-file <body> --points <n|unknown>
```

Add `--less-claude` under that run profile. Exit 1 means the decision is missing
or not allowed, so do not hand off. Correct a line that misstates what happened,
but never write an untrue reason to make the check pass. If a task that had to
be routed was built in place, leave the PR a draft and say so. Exit 2 is a bad
call, not a verdict.
