# Which model codex reviews with

Codex reviews with `gpt-6.1-terra`, or with `gpt-6.3-astra` at high effort when the change
demands it. Astra's list price is eight times Terra's. You profile the change, and
[`scripts/coreview_codex_model.py`](../../../scripts/coreview_codex_model.py) picks the
model: its table is the one home of the mapping. Never pick the model yourself.

## Profile the change

Do this before `launch`, when `codex` is one of the round's reviewers. Read the diff in
`raw` and the PR's title and body. Score **the change under review** on
[assess-task's dimensions](../../assess-task/SKILL.md#the-task_profile-contract), as the
task of making it, and derive its label from the table there. Size alone never raises a
score: a 2,000-line rename is `mechanical-bulk`. That the change is being reviewed does not
make it `verification-sensitive`. Never ask the user to settle a label. Then give `launch`:

- `--task-label <label>`, the first choice even when the profile's `confidence` is `low`
- `--costly <what>`, only when a mistake in this change would be costly or hard to undo.
  The change must alter how one of these behaves, not only sit near it, mention it or test it:
  - `auth`: who may sign in, or what an identity, token, sandbox or approval rule permits
  - `secrets`: how a credential is stored, read, passed on or masked
  - `money`: code that moves or charges money. Computing or showing an amount is not enough.
  - `data`: a migration, or deleting or overwriting data that cannot be rebuilt

`launch` and `record` answer with `codex_model`, the model and the reason. Copy `record`'s
to the summary's reviewer line: it names the model you gave `--actual-model`, or else the
one codex was launched with, which a T3 thread does not confirm. Neither has one when somebody
named the model or codex was skipped. The first choice stands for the round: a relaunch keeps it.

## What `launch` does with it

- **No profile:** the [size band](complexity.md) chooses: `large` and `very-large` get
  Astra. A warning says so.
- **`--reviewer-set cheap-single`:** Terra, whatever the profile or size. A model named
  with `--reviewer-model` still applies when the host does not serve Terra.
- **A model somebody named for codex** (`model:` in the config, `--reviewer-model codex=…`
  or `--pin codex=…`) turns the choice off. Each of those means what it did before.
- **Astra cannot run:** codex reviews with Terra, and a warning says why. That covers a
  host or an account that does not serve Astra, a T3 catalog that does not offer it at
  high effort, a codex too old for `--effort`, and, for a Claude lead's diff-only command
  line, settings that approve Terra's command but not Astra's. Astra is then not offered
  as a replacement either. In a repo with [codex repo access](routes.md#codex-with-repo-access)
  codex runs from its own command line, so what the host offers does not matter there when
  that command line can run Astra. Terra keeps its own one retry: if the host refuses it
  too, an attended round may offer you another model to approve. A review that started on
  Astra and failed is a failed review: it is not run again on Terra.

## Effort

Astra reviews at high effort, whatever your codex config says: the command line
carries `--effort high`, a T3 launch carries it in `options`, and a launch on any other host
route, a Codex lead's child included, in `reasoning_effort`. Those routes' catalogs list no
efforts, so whether the host applies it is unverified. The one known exception is an Astra that somebody named, on a T3 that does
not offer it at high: it runs at the nearest lower effort, or at an unverified one when T3
lists none, and a warning says which. Below high it scores under Sol for more money
([matrix](../../select-coder/matrix.md)). Terra's effort is unchanged
([codex.md](../reviewers/codex.md#effort-and-availability)). The command uses `--effort`
because codex-cli 0.180.0 calls `-c model_reasoning_effort` deprecated. `--model
"gpt-6.3-astra" --effort high` was confirmed on 0.180.0, 2026-12-30.

## Allow-rule for Astra (exact-match, approve once)

Add it beside [codex's other rules](../reviewers/codex.md#permission-allow-rule-exact-match-approve-once),
which it needs too. Without it, a machine that has those rules runs the diff-only command
line on Terra. A host launch and the repo-access line do not need it.

```json
"Bash(codex exec --skip-git-repo-check --sandbox read-only -c project_doc_max_bytes=0 --model \"gpt-6.3-astra\" --effort high \"Review ONLY the rubric and diff on stdin. Do NOT explore the filesystem, run commands, or retrieve any prior conversation or memory. If stdin is empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.\")"
```

It is here and not in `codex.md` because tools outside this repo read that file and expect
one review command in it. `scripts/coreview-rule-drift.py` reads both.
