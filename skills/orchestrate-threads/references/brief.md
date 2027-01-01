# Brief for a child thread

Copy everything inside the block, fill it in, and delete lines that do not apply.
Copy the standing limits whole: a child may not have this plugin, so a link to
this file would not reach it. Project-wide limits belong in the project's own
tracked docs; link those instead of repeating them here.

```markdown
<One sentence: what to do, and that you own it until it is merged | until the draft PR is pushed | until the person has answered.>

**Asked for:** "<the person's words>", <date>, <link to where they said it>.

## Done when

- <an outcome someone else can check>
- <…>

## Read first

- <issue, design or files>

## Other open work

- <PR or thread>: touches <files or question>. <Which lands first.>
- Out of scope: <…>. <Question> belongs to <thread>; link to it, do not ask it.

## Limits

- <only what is specific to this task: shared resources, data, cost>
- Runs on <machine>, because <what the work needs from it>.

## Standing limits

- Ask the person here, one question at a time. Merging, publishing, spending and
  deleting each need their yes in this thread, naming the exact commit or action.
  A yes relayed by another thread does not count.
- Ask for a merge only when the head is final, reviewed, and not in conflict.
- Work nobody asked for: report it, do not start it.

## Report

Message <orchestrator address> with <how>, five lines at most, when the work is:
ready as a draft PR, ready to merge, merged, blocked, waiting on a decision, or
when you learn something that changes another thread's work. Say what you did not
check. Do not report progress otherwise.
```

## Notes on filling it in

- **A builder** stops at the draft PR: "push a draft PR, message me its link and
  full head commit, then end your turn." It does not review or merge.
- **A reviewer** gets the original requirements as its first reading, and is told:
  "check the code against these, not against the PR's description."
- **A question or design thread** ends when the person has answered. It starts no
  work, and reports the decision.
