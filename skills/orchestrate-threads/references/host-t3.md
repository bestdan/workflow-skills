# Host: T3 Code

Load the `t3-code` tools by name if they are deferred.

| To…                      | Use                                                                                                                               |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| launch a thread          | `t3_thread_launch` with `modelSelection`, `workspaceStrategy`, a `clientRequestId` and, for a builder, `notifyOnCompletion: true` |
| list threads live        | `t3_thread_list` with `settled: false` (add `allProjects: true` when the work spans repos)                                        |
| read one                 | `t3_thread_read`; `view: activity` shows what it is waiting on                                                                    |
| see its pending question | `t3_pending_request` with `action: list`. Permission prompts are **not** listed: a `waiting` thread with no question has one      |
| message one              | `t3_thread_send`                                                                                                                  |
| settle one               | `t3_thread_organize` with `action: settle`                                                                                        |
| read a machine's load    | `t3_environment_read`: `machine.pressure` for CPU, memory and disk; pass `environmentId` for a linked machine                     |
| check yourself later     | `schedule_task`, below                                                                                                            |

- **Never `delegate_task` for a PR.** A delegated child cannot watch its own PR, so
  its CI failures and review comments come back to you.
- **Use one `clientRequestId` per PR and role**, such as `export-12-review`. A
  builder can signal twice, by message and by completion notice; the same id keeps
  the second signal from starting a second reviewer.
- **New work:** `workspaceStrategy` type `worktree`, from the remote default branch
  with `startFromOrigin: true`. **A reviewer taking over a builder's PR:** type
  `existing_worktree` with the builder's path, after `t3_thread_wait` shows its
  run has ended.
- **`modelSelection`:** `select-coder` gives it in this shape. Name every option it
  lists, because an omitted one is copied from you.
- **The address for reports** is your thread id, sent with `t3_thread_send`. A child
  on a linked machine may not be able to reach you, so check that one yourself.
- **`notifyOnCompletion` fires once**, when the first run ends. That can be long
  before the PR merges, so it backs up the builder's message and nothing later.
- In a reply to the person, name a thread by its `link`, verbatim.

## The self-check

`schedule_task` is only for a user who asked for scheduling. Ask once, when you set
up: "May I schedule one check on myself while work is pending?" Without a yes,
rely on reports, and say that a thread that dies silently will go unnoticed until
someone writes to you.

Use `schedule: {type: "once", runAt: …}`, `bindToCurrentThread: true`, and the
prompt "Self-check: sweep the open threads." Pass the same `scheduledTaskId` to move
it instead of adding another. Set it for when you would worry, an hour or two out;
reports cover the rest.
