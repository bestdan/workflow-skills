# `book` — the Book standards reviewer

`book` checks the change against the engineering standards the `the-book` CLI serves, and cites
the rule behind each finding. Unlike the other reviewers it is not an outside CLI: it is the
bundled [`co-review-book-reviewer`](../../../agents/co-review-book-reviewer.md) subagent,
launched with the Agent tool, which reads the rules through `the-book` and the tree for context.
It never goes through a [dispatch route](../references/routes.md), and `--reviewer-model` does not
apply to it.

## When it runs

- **Only when the repo's `.co-review.yml` lists it** (`- book`). A machine with the CLI installed
  may also hold repos those standards don't govern, so `book` is not on the CLI detection list:
  discovery never offers it and a config-absent `--non-interactive` run never runs it.
- **Not under** `--remote` (no local reviewers) or `--reviewer-set cheap-single` (exactly one CLI
  reviewer).
- **Gate.** `coreview-reviewer-gate.py pre book` passes only when `the-book --version` exits 0.
  A mise shim with no version set fails here, and the skip reason names it. Unlike the CLI gates,
  run it sandboxed: it needs no network, and a sandboxed probe tests the same environment the
  subagent's own `the-book` calls run in.

## Dispatch

`launch` returns this prompt as an entry, once it has the gate's line. On the written
steps, write it yourself.

Dispatch it in step 5, in parallel with the CLI reviewers, once `coreview-dispatch.py input` has written `<REVIEWER-DIFF>` (its `reviewer_diff`).
Use `subagent_type: workflow-skills:co-review-book-reviewer` and run it in the background. Its
prompt holds only:

- the absolute path of `<REVIEWER-DIFF>`;
- the base ref and, in a PR mode, the PR number and its repo;
- its marker, alone on a line: `co-review-child: run=<run_id> reviewer=book attempt=<n>`, where
  `<n>` is 1, and one more on each relaunch;
- that every finding, the `Rules read:` line and the verdict go in one final message, because
  only that message is copied;
- under `--post`, that its findings go to someone else's PR as suggestions.

No rubric file and no conventions are attached: the agent file carries its own output contract.
If the harness has no such agent type (a claude.ai zip ships no `agents/`), skip `book` and log
`agent type unavailable`. Do not fall back to a general-purpose agent with no Book procedure.

Once it ends, give `collect` its agent ID: `--finished book=<agent id>`. The rest of this
section is that work by hand, for the written steps. Time it as a host-managed child per
[recording.md](../references/recording.md#timing-every-reviewer): write
`date +%s > "$HOME/.claude/co-review-input/book.<run_id>.time"` before the launch and append a
second stamp when it returns. Under `--non-interactive`, stop waiting at the 15-minute bound,
stop the background agent task if the harness allows it, and record `book` as timed-out. Copy its
reply to `$HOME/.claude/co-review-input/book.<run_id>.out` with `save-reply`, giving the
agent ID the Agent tool returned ([the rules](../references/routes.md#saving-a-hosted-reply)),
then classify:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-round.py" save-reply --run <run_id> --child <agent id> --reviewer book [--attempt <n>]
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-gate.py" classify book --output "$HOME/.claude/co-review-input/book.<run_id>.out" --stamps "$HOME/.claude/co-review-input/book.<run_id>.time"
```

`ran` sends the findings to the reconciler like any reviewer's. The `Rules read:` line is
coverage, not a finding: carry it (`collect`'s `rules_read`) onto the reviewer line (`book ✅ 4 findings · rules: ruby,
general/naming`) and leave it out of the reconciler's input. In the run record, map it as
`{"name": "book", "kind": "agent", "context": "repo"}`.

## Permissions

The subagent's only Bash command is `the-book`; it reads files with `Read`. Merge this into the
`permissions.allow` array (see [`../references/permissions.md`](../references/permissions.md)):

```json
"Bash(the-book:*)"
```

Without the rule, an interactive run prompts on the first `the-book` call; under `--non-interactive` the
call is denied and `classify` reports the reviewer as failed.
