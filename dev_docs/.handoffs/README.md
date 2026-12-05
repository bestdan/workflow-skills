---
created: 2026-09-09
purpose: where this repo's handoffs went
---

# Handoffs

Handoffs no longer live here. Write and look for them in
`$HOME/src/worktrees/workflow-skills/.handoffs/`, beside this repo's worktrees
and outside every checkout. The `agent-guidance:handoff` skill carries the
steps, and its `conventions.md` carries what goes in one, the front matter, and
the closing instruction to delete it.

The reasons are in agent-guidance's decision record
`dev_docs/decisions/2026-10-14-handoff-means-a-file.md`. A note in this
directory sat inside a checkout: a gitignored note written in a worktree was
deleted with it at teardown, and a worktree-isolated session could not write
into the main checkout's copy at all. Auto-pilot's run handoffs
(`spawn-orchestrator.sh`) and the task dashboard already use the new location.

This directory stays only so a note left here by an older session is found.
Move any you find to the location above. `.gitignore` and `dprint.json` both
still exclude the directory, and `scripts/test-handoffs-untracked.sh` fails if
anything here other than this README is tracked.

This README is force-added. To stage an edit, use `git add -A` or
`git commit -a`: naming the ignored path to `git add` stages the change but
exits 1.
