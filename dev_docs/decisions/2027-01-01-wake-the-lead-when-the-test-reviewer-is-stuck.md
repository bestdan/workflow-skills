---
created: 2027-01-01
status: accepted
---

# Wake the lead when the test reviewer is stuck, and keep a result it handed over

## Context

The agent that makes a [test review](../../skills/co-review/references/test-review.md) has
`review_minutes`. On 2027-01-01 a final review in a repository that gives 30 took 100. The thread's
log shows why: the agent asked for an approval of a cleanup that held `git -C old checkout -q -- src`,
and ended 10 seconds after the answer. How long the request was open is not in the log.

The lead was Claude Code in T3 Code. It had started the agent in the background and ended its turn 7
seconds after it got the step. So it was not blocked, and could have cancelled the agent. But a
stuck agent sends nothing, and only a sentence told the lead about the 30 minutes.

## Decision

1. **A command beside the agent keeps the time.** `wait` ends at the limit, and its end wakes the lead.
   Tried in T3 Code with a limit of 1 minute: it woke a lead that had ended its turn, while the
   agent's approval request was still open, and the lead could then cancel the agent. Each time the
   lead reports an agent as ended, the plan's `step` goes up. A `wait` from an earlier step sees that
   and says that there is nothing to do, so it does not make the lead stop the next agent.
2. **The agent says when its result is complete,** with `done`. A file that is there is not proof: an
   agent can write a first version early and go on. `wait` ends a minute after `done`, so
   an agent that is stuck in its cleanup costs a minute and not the rest of its time.
3. **A result that was handed over goes to the judge even if the agent had to be stopped.** The work
   was complete, and the judge is the same. Everything else from a stopped agent is `not done`, and so
   is a result that changes after the agent was stopped.
4. **The driver resets the copies.** A correction, the finish of a draft and the judge all use them
   after the agent, which may be another one by then. The driver keeps a tree of each copy as `setup`
   left it, and uses git settings of its own, because code that is not trusted can write to the copy's
   `.git`.

## What this does not fix

- **A lead that starts the agent in a call that waits.** It is blocked until the agent ends. The step
  says not to. Nothing enforces it.
- **Codex.** [Nothing wakes a Codex lead](https://github.com/openai/codex/issues/33712) when a
  background command ends. Its `wait_agent` takes a limit, so a lead can keep the time if it
  follows the step. Nothing enforces that, and it was not tried.
- **Files that git ignores, and files in a submodule.** A change that the agent made to an installed
  package stays in the copy.

## Rejected

- **Allow the git command.** It would loosen a rule that also guards real work.
- **Make new copies for each later step.** They would need `setup` again, which can need
  the network and an approval of its own.
- **Refuse a result that arrives late from an agent that did end.** The time is already spent, and
  the next step would be to spend it again.

## Revisit when

Codex starts a turn when a background command ends, or a harness can stop a sub-agent at a time limit.
Then the step needs one way for every lead. Also if a review ends as `not done` at the limit although its
result was complete: then agents leave out `done`.
