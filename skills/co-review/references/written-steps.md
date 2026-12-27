# Written steps: a round led by Codex

A Codex lead still runs the round by hand, in every mode, unless the user asks for a round on the [driver](routes.md#codexs-own-sub-agents). `co-review-round.py` can read a
Codex sub-agent's reply only when the driver itself gave out that child's launch. Read this file only when Codex leads the session, except that a claude.ai zip session takes items 1 to 3 of [Record the grades](#record-the-grades), as its note says.
It needs no particular host: the lead can start the reviewers from the command line
and the reconciler as its own sub-agent.

**`${CLAUDE_PLUGIN_ROOT}` is not filled in here, nor in `SKILL.md` under Codex.** It is
the plugin folder, the one that holds `skills/` and `scripts/`. Type its absolute path,
or a copied command runs `/scripts/…`.

## How this fits SKILL.md

Follow `SKILL.md` for the judgment and the output, and this file for the commands.
Where it names a phase of `co-review-round.py`, take the row below instead: `save-reply` is
the only command of that script a Codex lead runs. Its `abort` and `next` do not apply
either. If the round stops after posting pending, post the failure
[status](status.md) yourself.

| `SKILL.md`          | Under a Codex lead                                                                                                     |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Steps 2 and 3       | [Steps 1 to 3](#step-1-parse-the-invocation), then [the bot wait](#the-bot-wait-and-the-prs-comments)                  |
| Steps 4 and 5       | [Steps 4 and 5](#step-4-resolve-the-reviewers)                                                                         |
| Step 6              | [Score the change](#step-6-score-the-change), then its scope judgment                                                  |
| Step 7              | As written                                                                                                             |
| Step 8              | [Finish the reviews](#finish-the-reviews), its blind-packet and judging rules, [Record the grades](#record-the-grades) |
| Steps 9 to 12       | As written, with [Fix and finish](#fix-and-finish) for `fix-check`, `push` and `close`                                 |
| The `--post` ending | As written, with [Post the review](#post-the-review) for `post` and `close`                                            |

## What each mode changes

- **Default:** nothing.
- **`--github-actions`** follows [its own rules](pr-guards.md#github-actions).
- **Chat-only review:** run the guard's `prepare` with `--mode read-only`, then follow
  [Reviewing without a handoff](reaching-the-prs-branch.md#reviewing-without-a-handoff).
  Start the run record, and post no pending status. The round ends at step 9.
- **`--post`:** use `--mode post` in the pre-flights and the guard. Post no status, and
  no stamp before [the review is up](#post-the-review).
- **`--local`:** take step 1. In place of steps 2 and 3, run the
  [pre-flights](#the-pre-flights) with `--mode local`, then read the change: run
  `git merge-base <base> HEAD` (default `base = main`) as a call of its own, never with
  `$(...)`. Then run `git diff <the SHA it printed>` for tracked changes, **plus**
  `git ls-files --others --exclude-standard` for untracked files, so new files aren't
  missed. Start the run record with its `--local` form. There is no PR, so skip the bot
  wait and every guard but `fix` and `push`, and make no `gh` calls.

## The steps

### Step 1: parse the invocation

First save `date +%s` as the run record's `invoked_at`. Then resolve `CO_REVIEW_DIR` ([config folder](#the-config-folder)) and run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-args.py" --config "<CO_REVIEW_DIR>/.co-review.yml" -- <each invocation argument, quoted>`, without `--config` when `coreview-config-dir.sh` exited `1`. Its `mode` and `flags` are this run's. Exit `1` (`action: error <reason>`) → stop with that reason. `ask-user` with `mode` null → ask that question, then rerun it without the unwanted flag; keep that argv. An `ask-user` with `config: absent` waits for step 4.

### Step 2: identify the PR

Skip this in `--local` mode.

- If the user passed a full PR URL (`https://github.com/<owner>/<name>/pull/<n>`), parse `<owner>/<name>` and `<n>` out of it directly — don't discard the repo half and keep only the number.
- Else if the user passed a bare PR number, use it as `<n>` (no repo to compare below — a bare number always means "in `cwd`'s repo").
- Otherwise: run `git branch --show-current` first, then `gh pr list --head <branch> --json number,url` with the literal branch value substituted in. Run them as two calls, never as one with `$(...)`, which a permission check can refuse. This path always targets `cwd`'s own repo too, so it has no repo to compare either.
- If none, stop and say so (or suggest `--local` if the user just wants to review uncommitted work).
- **When a PR URL supplied `<owner>/<name>`, check it against `cwd` before anything else runs — including the staleness pre-flight in step 3.** This is the one check that must happen first, so a mismatch is caught before any local search, diff, or validation is attempted against the wrong checkout. Compare the PR's repo with the checkout's GitHub fetch remotes, including upstream in a fork checkout. Use `gh repo view --json owner,name` if no remote resolves.
  - **On a mismatch, unless this is a `--post` round, stop immediately** and say so plainly: name both repos (`PR is in <url owner>/<url name>; this checkout is <cwd owner>/<cwd name>`), and offer the two ways forward — `cd` into a checkout of the PR's repo and re-run, or re-run with `--post` (which never touches local files, so it doesn't need to be in that checkout at all). Under `--non-interactive`, there's no one to offer this to: log the same message and end the run rather than guessing which the caller wanted.
  - **Exception: already running `--post`.** `--post` is exactly the "review a PR that isn't checked out here" mode, so a URL-repo mismatch there isn't an error — it's the expected case. Don't stop; carry `<owner>/<name>` from the URL forward as the PR's repo for the rest of this run.
- Once the PR's repo is known (from the URL, or implicitly `cwd`'s own for a bare number / branch lookup), pass it explicitly on every `gh pr view`/`gh pr diff`/`gh api` call in step 3 and beyond (`--repo <owner>/<name>`, or the equivalent `repos/<owner>/<name>/...` API path) — never let those calls fall back to `gh`'s own `cwd`-inferred default, which silently targets the wrong repo whenever the PR is not `cwd`'s.

### Step 3: gather the inputs

In PR modes, save `gh pr view <n> --repo <owner>/<name> --json title,body,files,additions,deletions,baseRefName,baseRefOid,headRefName,headRefOid,number` for recording and pin its IDs. Run PR guard `prepare` before routing, then the [mode pre-flights](#the-pre-flights) with quoted branch arguments. For a chat-only review run the guard with `read-only` and use the pinned capture, skipping checkout pre-flights if already explicitly chosen. Save `gh pr diff <n> --repo <owner>/<name>` to an absolute file in a fresh private temp directory for this run. On failure or empty output, discard the file and stop. In chat-only mode use the capture's `raw.diff`. Guard `dispatch` must pass after capture and before the bot wait or pending status. In editable PR mode [initialize the round](recording.md#save-the-run-decisions) before starting the bot wait or posting pending. Post pending only in editable PR mode on the pinned head. If the editable run stops after pending, post failure when possible per [status rules](status.md).

### The bot wait and the PR's comments

In every PR mode, wait for the bot's review of the current head, rather than
judging whether one is coming: a new PR has no review yet. Never hand-write a poll
loop:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/await-pr-review.sh" --pr <n> --repo <owner>/<name> --grace 30 --commit <headRefOid> || true
```

Add `--timeout 1200` under `--non-interactive`. Reconcile `landed`; record
`not-requested` as skipped and `timeout` as timed out. The last two exit nonzero, so
keep `|| true`. After the wait, read both of these. The first leaves out inline
comments:

- `gh pr view <n> --repo <owner>/<name> --json reviews,comments`
- `gh api repos/<owner>/<name>/pulls/<n>/comments`

### Step 4: resolve the reviewers

Run step 1's call again, adding `--non-interactive` before its `--` when `coreview-config-dir.sh` exited `1` or the read-only fallback met `config: absent`. Then [step 5](#step-5-start-the-reviewers) says which of the `reviewers` run.

- `ask-user` with `config: absent` → check the active route for the known agents and ask, then write the choice (an empty list if they decline all) to `$CO_REVIEW_DIR/.co-review.yml` and keep it out of git with the call below, which writes only when git does not already ignore the folder. Then run the call again.

  ```bash
  "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh" --ensure-ignored
  ```

### Step 5: start the reviewers

- **Pick them.** No reviewers (`--remote`, or `config: empty`) → continue with your own review only. `select: first-available` (cheap-single) → take the first available one in list order and skip the others: on a host-managed route that is `co-review-route.py select`'s `selected` ([routes](routes.md)), otherwise the CLI detection below. Run the ones that are available and pass their gates, confirming each unapproved `custom` one first, and note which will run.
- **Start them in parallel.** Save the [reviewer plan](recording.md#reviewer-completion) first, and read each [playbook](../reviewers/). Host-managed launches follow [routes](routes.md) and skip Grok. Dispatch CLI reviewers only on `GATE: pass`, except agy, which uses its [roster check and approved fallback](../reviewers/agy.md); record the returned actual model for a classified `ran`. Build the input once, then render one `command` per built-in reviewer with its route. A custom command needs approval, including preapproval under `--non-interactive`.
- **In PR modes,** pass step 3's saved diff to `input --raw <RAW>`, and re-run guard `dispatch` after the input and the gates, immediately before starting reviewers. Stop on failure.
- **`book`** needs a bundled Claude agent type that Codex does not have. Skip it with the reason `agent type unavailable`.

**Choose the dispatch route before detection.** When the host launches reviewers, select them per [the active route](routes.md) in every mode, including first-time discovery and `cheap-single`. PATH, CLI auth and command probes below apply only to CLI dispatch and its `cli` list.

**CLI detection:** the known default list is `codex`, `agy`, `copilot`, `crush`, and `grok`. Probe each with `command -v`. The config may also name agents that aren't on the default list, supplying a `command:` for how to invoke them.

**Pre-flight gates.** For ordinary CLI agy, the command renderer checks the model roster instead (see [agy](../reviewers/agy.md)). Before any other CLI dispatch, run the reviewer's gate, unsandboxed (the `agy` probe needs network): `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-gate.py" pre <agent>`. It prints `GATE: pass …` (exit 0) or `GATE: skip … reason=<text>` (exit 1). Dispatch only the reviewers that passed; a skip is noted on the reviewer line with its reason, never fatal. Which reviewer gets which gate, and why, is in the script's header and `SKILL.md`'s reviewer table. A pass is not a passing dispatch: `copilot` has no gate at all, so its auth failures are caught from output by `classify`.

**Reviewer input and commands.** A reviewer reads one input file (codex also reads a repo you [opted in](../reviewers/codex.md#repo-access)): `review_prompt.md`, the review conventions from the installed [`agent-guidance`](https://github.com/bestdan/agent-guidance) plugin (`writing_about_code.md`, then `reviewing.md`), any reviewer-specific requests, and the diff with generated files stubbed ([`references/generated-files.md`](generated-files.md)). `scripts/coreview-dispatch.py` builds it once per run and renders each reviewer's command (contract: its header).

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-dispatch.py" input (--pr <n> --repo <owner>/<name> | --local [--base <base>]) --head <full sha> --run <run_id> [--raw "<RAW>"] [--config "<config>"] [--root "<checkout>"] [--requests <reviewer>=<file>]...
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-dispatch.py" command <reviewer> --input "<input>" --run <run_id> [--route <route>] [--model <model>] [--json]
```

- **`input`** runs unsandboxed in PR mode, since it calls `gh`. `--head` is `headRefOid` in full (`git rev-parse HEAD` under `--local`); a short id is refused, and a PR head that moves during the fetch exits `4`. In PR modes use `--raw` with step 3's saved diff. `<config>` and `<checkout>` are what [`references/complexity.md`](complexity.md) passes `pr-complexity.py`; drop `--root` under `--post` and in the read-only fallback, where the checkout is not the PR's head. Exit `0` prints JSON: `input`, `inputs.<reviewer>` for each reviewer given `--requests`, `raw`, `reviewer_diff`, `omitted` and `conventions`. Exit `3` (empty diff) or `4` → dispatch no local reviewer, record each as ➖ skipped with the stderr line, and carry on.
- **`conventions.status`** `attached` with a `note` (an older install ships one file) → carry the `note` onto section 1's reviewer line. `absent` → record `conventions ➖ not attached — <note>` on section 1's reviewer line. `misconfigured` (`AGENT_GUIDANCE_DIR` names no plugin root) → interactively, stop and show the `note` before dispatching; under `--non-interactive`, dispatch and record `conventions ➖ not attached — AGENT_GUIDANCE_DIR is set but is not a plugin root`.
- **`command`** renders built-ins only. For CLI agy, render unsandboxed with `--json` and use its `command`. Other CLI reviewers print the shell line directly. Run the line **as printed**, in one shell call, outside the sandbox and in the background. The line stamps `$HOME/.claude/co-review-input/<reviewer>.<run_id>.time` and captures to `<reviewer>.<run_id>.out` beside it. `<NEUTRAL>` and the fixed `<INPUT>` come from one coherent rule of the operator's own `~/.claude/settings.json`, never a git checkout, else the script's defaults, so a machine without Claude Code needs no such file. `agy` and `grok` copy the input to that fixed path under `coreview-input-lock.py`; when another run holds it past ten minutes, the lock prints `coreview-input-lock: … skip this reviewer` on the call's stderr and the reviewer never starts. On a host route it prints JSON saying who launches it ([`references/routes.md`](routes.md)), and exit `3` skips host-managed `grok` or CLI agy when no roster-checked model can be selected. Exit `2` refuses `book`, custom agents, unsafe values and conflicting rules. Run the gates before dispatch and use their live results.
- After custom command approval, run `date +%s > "<T>"; (`, then the exact approved bytes on their own lines, then `) > "<O>" 2>&1 < "<input>"; date +%s >> "<T>"` on a fresh line, in one shell call. Classify `<T>` and `<O>` (`<name>.<run_id>.time` and `.out`).

### Step 6: score the change

In PR modes, re-run guard `dispatch` with the pinned head and base after the bot wait, even if step 5 launched nobody, and stop on failure. Then score the review input before reviewing lines with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pr-complexity.py"` as [documented](complexity.md), and judge the scope as `SKILL.md` step 6 says.

### Finish the reviews

Join each reviewer through its background task or its host, and cancel it at the bound
`SKILL.md` gives. Save a hosted reply as [routes](routes.md#saving-a-hosted-reply) says.
Then classify and record every reviewer, the bot and your own review, and run the
completion gate, as [recording](recording.md#reviewer-completion) says. Assign the
[blind labels](recording.md#save-the-run-decisions).

Build the reconciler's packet by `SKILL.md` step 8's rules: the full diff and every
source's findings under its neutral label. Then take item 1 below and spawn the
reconciler.

### Record the grades

In the claude.ai zip, use the bundled `scripts/` by absolute path, and stop after
item 3: the zip has no recorder.

1. **Before the spawn,** run `"${CLAUDE_PLUGIN_ROOT}/scripts/tree-drift-guard.sh" snapshot "<TREE_SNAPSHOT>"`
   with a temp path outside the worktree. Spawn one fresh read-only sub-agent that
   inherits none of this conversation. Give it the packet, the diff, the text of
   [`co-review-reconciler`](../../../agents/co-review-reconciler.md) and step 8's judging
   rules, and ask for only the JSON array. The claude.ai zip ships no `agents/`: there,
   leave that text out, and tell the sub-agent to change no file, stage nothing and run no
   command that writes. Put
   `co-review-child: run=<run_id> role=reconciler attempt=1` alone on a line in its
   prompt. A relaunch raises `attempt`.
2. **When it returns,** run the guard's `verify` with the same path. Exit 1 means drift:
   report it without attribution and exclude unexpected edits from fixes. Report guard
   errors as unverified. Repeat this if the child runs again.
3. **Save and validate the array.** Save the whole reply, unchanged, to a file outside the
   worktree. Require exit 0 from
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co_review_verdicts.py" <reconciler.json>` with
   one `--label "<neutral label>"` per packet source. A child that ran as a T3 thread is
   read by the command below instead. On `again`, do what `next` says. If a permission
   check refuses it, report that; never copy that reply another way.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-round.py" save-reply --run <run_id> --child <its ID> --reconciler [--attempt <n>]
   ```

   If validation still fails after a correction, report an incomplete review, resolve a
   pending [status](status.md) as failure, and stop before recording, stamping or using
   the grades.
4. **Record and publish.** As [recording](recording.md#record-on-return) says, which
   covers ledger failures, save `reconciled_at`, the array and the reconciler's model,
   then run `finish --record-only`. In a default or GitHub Actions round, follow the
   [publication guards](pr-guards.md#review-publication), [stamp](stamping.md) and
   [status](status.md) rules. Every other round writes nothing to the PR here. Continue
   at `SKILL.md` step 9.

### Fix and finish

1. **The overview verdict.** Pass step 9's array of `decoration` and `disposition`
   on stdin to `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-evidence.py" roll-up --stage 9`
   and use its JSON verdict. A chat-only round ends with step 9's report. A `--post`
   round goes on to [Post the review](#post-the-review), and a GitHub Actions one
   [finishes its own way](pr-guards.md#github-actions).
2. **Before the first edit,** guard `fix` must pass. Pin its
   [push target](pr-guards.md#push-and-recovery).
3. **Before a later batch, and before staging,** run guard `fix --with-edits` with the
   pinned target.
4. **Before staging, after all approved fixes,** run
   `"${CLAUDE_PLUGIN_ROOT}/scripts/tree-drift-guard.sh" snapshot "<FIX_SNAPSHOT>"` with
   a temp path outside the worktree. Check its status and diff stats against the fix
   list. Apply or drop missing fixes and refresh the evidence. Report capture errors.
5. **After committing,** run guard `push` immediately before the approved push, and
   follow [push and recovery](pr-guards.md#push-and-recovery).
6. **Finish a default PR round** per [review publication](pr-guards.md#review-publication).
   A local round publishes nothing. Report failures on the reviewer line.

### Post the review

Nothing goes to the PR before the user approves it. Under `--non-interactive` there is
no one to ask, so take the high and medium findings and go through the items without
stopping.

1. **Vet the findings** as `SKILL.md` step 10 of the `--post` disposition says. If the user
   approves none, stop there and say that nothing was posted.
2. **Get the verdict.** Mark the final comments `posted` and every other finding `dropped`.
   Pass that array on stdin to `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-evidence.py" roll-up --stage 11 --post`
   and use its `event`.
3. **Write the text.** Step 11 there says what goes in `body` and `comments`. Save the
   comments to `<COMMENTS>`, then check their lines against step 3's saved diff, because
   one bad line makes GitHub reject the whole review:

   ```bash
   cat "<COMMENTS>" | python3 "${CLAUDE_PLUGIN_ROOT}/scripts/diff-anchor-check.py" --diff "<DIFF>"
   ```

   It prints `anchored` and `unanchored`. Save `anchored` as the new `<COMMENTS>`. Add each
   `unanchored` entry's `body` to the review's body, and end that body with the Coverage
   line. Save it as `<BODY>`.
4. **Build the review**, never by hand:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-evidence.py" review-payload --findings "<FINDINGS>" --body "<BODY>" --comments "<COMMENTS>" --commit <headRefOid> --out "<REVIEW>" [--event <the user's flip>]
   ```

   A `COMMENT` review also needs `--comment-requested-by-user`, and only when the user
   named it.
5. **Ask.** Show the user the verdict, the body and every comment. Say that the one-line
   stamp follows. Ask them to confirm or flip the verdict, and to approve posting. After
   any change, build the review and ask again. If they decline, stop there.
6. **Post it once.** Run guard `publish` with `--mode post` immediately before the POST,
   then `gh api repos/<owner>/<name>/pulls/<n>/reviews --method POST --input "<REVIEW>"`.
   If GitHub rejects a comment's line, move that comment to the body, build the review
   again and retry once, guard included. The response's `html_url` is the review's URL.
7. **Stamp the PR** only now. Run guard `publish` once more, then
   [the call](stamping.md#the-call). If the PR has moved, leave it unstamped and say so.
   Finish with `SKILL.md` step 13 of the `--post` disposition.

### The config folder

The `dev_docs/co-review/` folder is git-ignored, so it lives only in the **main working tree** — a linked git worktree checks out tracked files only, so it never receives the config. Always resolve the config dir against the main working tree, not the current worktree, so every worktree shares one copy. Run

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh"
```

and use the path it prints as `$CO_REVIEW_DIR` wherever a step reads or writes `.co-review.yml`; from a linked worktree it names the main tree's copy. Exit `1`: no main working tree; treat the config as absent.

### The pre-flights

Step 3 runs three pre-flights before any reviewer is dispatched: the working directory, staleness, and base conflicts. One call runs all three with the arguments the mode needs, unsandboxed (its fetches need network):

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/coreview-preflight.sh" --mode <default|local|post> [--non-interactive] [--no-handoff] <mode arguments>
```

The mode arguments are `--head '<headRefName>' --head-sha <headRefOid> --base '<baseRefName>'` in the default disposition (add `--remote <upstream>` when `origin` is a fork rather than the repository the PR targets; it reaches only the conflict check), `--base <base>` under `--local`, and `--pr <n> --repo <owner>/<name>` under `--post`. In the default disposition, pass `--no-handoff` unless this session can move its own root to another worktree. A Codex worktree tool that only attaches a checkout cannot. Always run from the actual session checkout. Act on the script's final line:

- **`action=proceed`** → continue. Record every `warn=` token in the run summary, and under `--local` and `--post` record the `CWD:` line's `cwd=`, so the reviewed tree is named rather than assumed. A `switched-here` warn means the run switched the current clean detached worktree onto the PR branch in place.
- **`action=stop`** → stop and tell the user the `log=` text. On `cwd-not-reached`, `cwd-unknown` or `route-none`, the user can start again from the worktree the text names, where a run can apply fixes and post the status. Or re-run from the actual session root with `--no-handoff`. On `reason=stale`, offer to update (`git pull --ff-only`, or fetch + rebase); on `reason=conflicting`, name the paths from the `CONFLICT:` line's `paths=` and offer to rebase. Do neither yourself: moving the branch under in-flight work is the user's call.
- **`action=route`** (never with `--no-handoff`) → move the session to the tree the `ROUTE:` line names, and re-run with `--after-route` from there. If it cannot get there, re-run from the actual session root with `--no-handoff` and report the reason. See [reaching the PR branch](reaching-the-prs-branch.md).
- **`action=review-read-only`** → use the [pinned PR inputs and chat hand-off](reaching-the-prs-branch.md#reviewing-without-a-handoff) in steps 3–9. The report includes reconciled findings, deferred fixes and checkout checks. End after step 9.
- **`action=hard-error`** (`--non-interactive` only) → log the `log=` text and end the run. Never re-run with `--no-handoff` to get past it: unattended, that is a hard error too (`reason=no-handoff`), because a read-only review posts no stamp or status for the caller to read.

### Unattended defaults

Under `--non-interactive`, on top of `SKILL.md`'s own list:

- **Conflicting flags** — `co-review-args.py` returns them as an `error`: stop with its reason. A correct caller passes a valid combination; the orchestrator does.
- **Pre-flights** (step 3) — pass `--non-interactive` to `coreview-preflight.sh`. It never returns `stop`: a stale branch is logged and proceeded past, because the auto-pilot caller runs its own freshness gate, and every other stop becomes `hard-error`, which ends the run with its `log=` text before any reviewer is dispatched. It never returns `review-read-only`: with `--no-handoff`, a PR branch that is not checked out here is a `hard-error` with `reason=no-handoff`. A read-only review fixes nothing and posts no stamp or status, so the run ends and the `/deliver-task` caller parks the task rather than handing off a PR nobody reviewed. The run never falls back to `git -C`: a reconciler would judge the diff against the wrong tree, and fixes would be pushed to a tree nobody is looking at.
- **Reviewer config absent** (step 4) — the script returns the built-in defaults instead of asking; never write `.co-review.yml`. Log which ran. (The auto-pilot launch phase is where reviewer config is meant to be resolved deliberately; absent config unattended just means "built-ins if present.")
