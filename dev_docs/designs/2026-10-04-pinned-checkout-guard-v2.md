---
created: 2026-10-04
status: proposed
tracks: https://github.com/bestdan/workflow-skills/issues/967
---

# Pinned-checkout state check

After every Bash call, ask git where the pinned main checkout's `HEAD` is, and put it back if that call moved it. The
check reads the repo's state instead of predicting it from command text, so it covers the shapes the guard lets through.

## What is true today

Two layers of the pin have shipped: the guard that refuses common shapes before git runs, and the opt-in git
`post-checkout` hook that restores after. What they do is in the
[`pinned-checkout` skill](../../skills/pinned-checkout/SKILL.md). Why they are shaped that way is in four records:

- [two layers](../decisions/2026-10-04-pinned-checkout-refuse-before-git-restore-after.md)
- [the guard's fixed scope](../decisions/2026-10-04-pinned-checkout-guard-judges-fixed-shapes.md)
- [the override](../decisions/2026-10-04-pinned-checkout-one-override-and-a-fixed-sentence.md)
- [detached `HEAD`](../decisions/2026-10-04-pinned-checkout-detach-is-refused-not-restored.md)

That leaves two gaps for Claude's Bash calls:

- Where the hook is not installed, a shape outside the guard's scope moves `HEAD` and nothing notices.
- Even where it is installed, a move that is not a checkout, such as `git symbolic-ref HEAD refs/heads/x`, fires no hook.

## State check

A `PreToolUse` and `PostToolUse` pair on Bash, about 80 lines, using no parser beyond `bash_command.segments`.

- From the payload's `cwd` it finds the main worktree and reads `hooks.pinnedBranch`. With no pin it does nothing, and
  linked worktrees are never touched.
- Before the call it records `git symbolic-ref --short -q HEAD`, keyed by the call's `tool_use_id` so that parallel calls
  do not collide. After the call it reads `HEAD` again.
- If `HEAD` was on the pin before the call and is on another branch after it, and no segment carries the override, it
  switches back and says why.
- It leaves a detached `HEAD` alone, as `post-checkout` does (but see question 6).
- The restore is a plain `git checkout <pin>`, never forced. If it fails, for example on a dirty tree, it leaves the tree
  untouched and prints a loud message naming the current branch and the manual fix. A test covers that path.

It acts only on a move that happened during the current call. Otherwise a deliberate move made in a terminal would be
undone by the next Bash call in that repo, from any Claude session.

After a failed restore, `HEAD` is the same before and after the next call, so the move is not flagged again. Either keep a
"restore pending" marker, or accept the message as the only signal.

## The override

The check honours `WORKFLOW_SKILLS_ALLOW_HEAD_MOVE=1` when any segment of the command sets it in its leading assignments.
That is looser than the guard, which counts it only on the git call itself, because the check cannot tell which segment
moved `HEAD`. So `env WORKFLOW_SKILLS_ALLOW_HEAD_MOVE=1 true; git checkout x` passes the check. The guard still refuses
that shape before git runs, and the pin is a protection against accidents, not an access control.

## What it does not cover

- **The rest of the same Bash call.** The check runs once the whole call returns, so a command chained after an unseen
  checkout runs on the wrong branch first. The `post-checkout` hook closes that window where it is installed, which is why
  the two overlap on purpose. The check needs only the plugin.
- **A pinned repo the session is not in.** The check looks only at the repo holding the payload's `cwd`. A call from
  elsewhere that reaches a pinned checkout in a shape the guard lets through, such as
  `bash -c "cd <repo> && ./switch.sh"`, is not caught.
- **Anything that is not a foreground Bash call from Claude:** MCP tools, background processes, other sessions, a human
  terminal.

## Verified and inferred

| Claim                                                                         | Status                                                       |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------ |
| PostToolUse cannot block, but receives `cwd` and the command, and can run git | Verified against the Claude Code hooks reference, 2026-10-04 |
| PostToolUse fires when the Bash command exits non-zero                        | Unverified. A command can move `HEAD` and then fail          |

## Open questions

The numbers are the ones [issue #967](https://github.com/bestdan/workflow-skills/issues/967) cites.

- **Question 1: is restoring after the fact acceptable?** Until the restore, the machine reads the wrong branch's files,
  and a chained `just` or `setup.sh` has already run against them.
- **Question 2: should the check restore, or only report?** Restoring is automatic but can collide with the agent's next
  command. Reporting leaves the repo moved until someone acts.
- **Question 6: does pin-to-detached during a call count as a move,** unless a rebase or bisect is in progress? Today a
  detach the guard misses is never caught.

## Graduation

- Decision records: restore or report (question 2), detached `HEAD` (question 6), and the failed-restore signal.
- Conventions: the layers table and the "Detached HEAD" section of `skills/pinned-checkout/SKILL.md`, and the state-check
  sentences in the guard's docstring and `README.md`.
