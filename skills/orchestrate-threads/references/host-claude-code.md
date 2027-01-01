# Host: plain Claude Code

Threads are background sessions on this machine
([docs](https://code.claude.com/docs/en/agent-view)). They stop if it shuts down.
Run the `claude` commands outside the Bash sandbox.

| To…                   | Use                                                                                                               |
| --------------------- | ----------------------------------------------------------------------------------------------------------------- |
| launch a thread       | `claude --bg --worktree <name> -n "<name>" --model <model> --effort <level> "<brief>"`, run from the target repo  |
| list threads live     | `claude agents --json --all`                                                                                      |
| read one              | ask it with `SendMessage`. `claude logs <id>` is raw terminal output, often 30 KB; pipe it through `tail -c 3000` |
| message one           | `SendMessage` to its name while it is listed with a `status`                                                      |
| message a stopped one | `claude --bg --resume <sessionId> "<message>"`; `SendMessage` cannot reach it                                     |
| hear when it stops    | `SendMessage` with `notify_when_idle: true` and no message                                                        |
| settle one            | `claude stop <id>`; after its PR merges, `claude rm <id>` also removes its worktree if that is safe               |
| let the person in     | `claude attach <id>`, or the `claude agents` screen                                                               |
| check yourself later  | `CronCreate` with `recurring: false`; `CronDelete` the old one first                                              |

**Read `state` and `waitingFor` from the list:**

| Entry                                      | Means                                                            |
| ------------------------------------------ | ---------------------------------------------------------------- |
| `working`                                  | running, or waiting on something it will act on                  |
| `blocked`, `waitingFor: permission prompt` | needs the person's approval; it cannot message you               |
| `blocked`, `waitingFor: input needed`      | asked the person a question; it cannot message you               |
| `blocked`, no `waitingFor`                 | ended its turn on a question; the idle notice quotes it          |
| `done`                                     | its turn ended. That is not "merged": check the PR               |
| `failed`, `stopped`                        | resume it with a message, as above, or relaunch with a new brief |

- **Names are addresses, so make each one unique and plain**, such as
  `export-button-review`. Give a child your own session name to report to.
  `ListAgents` shows it.
- **Put everything a child may do in its brief.** Your later messages reach it as
  another session's, not the person's, so it may refuse anything beyond the brief.
- **Check the list for the name before launching.** Nothing here stops a second
  launch of the same thread.
- **The repo must be one the person has already trusted,** or the launch fails.
- **A session that edits gets its own worktree,** which `--worktree` makes. Without
  it, a session launched from inside a worktree edits that one. To hand a PR from a
  builder to a reviewer, wait for the builder's `done`, then launch the reviewer
  from the builder's worktree with no `--worktree`.
- **A child starts in the person's default permission mode**, so at first expect
  prompts nobody sees. Report them; never choose a looser mode yourself.
- **End your turn to hear anything.** Idle and exit notices arrive only between turns,
  so never sleep or poll for a child.
- **A session whose process dies may be restarted by itself** and show `working` with
  no `pid` meanwhile. Look again a minute later before you launch a replacement.
- **The self-check lives in this session** and is lost if it exits. Ask before the
  first one. Without a yes, rely on reports and idle notices, and say that a thread
  that dies silently may go unnoticed.
- **Load:** compare `uptime`'s first average with the core count (`nproc`, or
  `sysctl -n hw.ncpu` on a Mac). Well above it is severe.
- Every child runs on Claude here, so take `select-coder`'s best Claude pick for
  `--model`. If `codex` or another CLI is installed, a builder
  session can hand it the coding with `orchestrate-coders`.
