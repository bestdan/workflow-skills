# Written steps: starting a round without the driver

`SKILL.md` step 2 runs `co-review-round.py prepare`, which starts default PR
rounds. This file holds the same stretch as written steps, for the rounds it
does not cover yet. Read it only for one of these.

**`${CLAUDE_PLUGIN_ROOT}` is not filled in here.** Type the plugin path that
`SKILL.md` step 1 shows, or a copied command runs `/scripts/…`.

## Default review led by Codex

Take steps 1 to 3 below. Continue in `SKILL.md` from step 3's bot wait, then
settle [the reviewers](#step-4-resolve-the-reviewers).

## Local review

Take step 1. In place of steps 2 and 3, run the
[pre-flights](#the-pre-flights) with `--mode local`, then read the change:

**Local mode** (`--local`): `git diff <base>` (default `base = main`) for tracked changes, **plus** untracked files via `git ls-files --others --exclude-standard` so new files aren't missed (mind the merge-base caveat in the Flags section if `<base>` has advanced). No `gh` calls. There are no GitHub comments to reconcile.

Settle [the reviewers](#step-4-resolve-the-reviewers) and continue in `SKILL.md`
from step 5. Start the run record with its `--local` form when step 5 needs it.

## Posting a review

Take steps 1 to 3 below, with `--mode post` in the pre-flights and the guard.
Never post a pending status. Continue in `SKILL.md` from step 3's bot wait, then
settle [the reviewers](#step-4-resolve-the-reviewers).

## GitHub Actions review

Take steps 1 to 3 below under the
[GitHub Actions rules](pr-guards.md#github-actions), which replace the
pre-flights and the PR diff with a pinned capture. Continue in `SKILL.md` from
step 3's bot wait, then settle [the reviewers](#step-4-resolve-the-reviewers).

## Chat-only review

For a PR this session cannot edit, when the user is there to read the answer.
`prepare` hands over here with `run_id`, `invoked_at`, `metadata` and the pinned
IDs, after its PR guard passed. Use those in place of steps 1 and 2. When the
user chose this path without `prepare`, take steps 1 and 2 first.

1. Run the PR guard's `prepare` with `--mode read-only`.
2. Follow [Reviewing without a handoff](reaching-the-prs-branch.md#reviewing-without-a-handoff),
   from its pinned capture on. The guard's `dispatch` must pass after the capture.
3. Start the run record with [`init`](recording.md#save-the-run-decisions), using
   the handed-over `run_id`, or one from `mint` when `prepare` did not run. Post
   no pending status.
4. Continue in `SKILL.md` from step 3's bot wait, then settle
   [the reviewers](#step-4-resolve-the-reviewers).

## The steps

### Step 1: parse the invocation

First save `date +%s` as the run record's `invoked_at`. Then resolve `CO_REVIEW_DIR` ([config folder](#the-config-folder)) and run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-args.py" --config "<CO_REVIEW_DIR>/.co-review.yml" -- <each invocation argument, quoted>`, without `--config` when `coreview-config-dir.sh` exited `1`. Its `mode` and `flags` are this run's. Exit `1` (`action: error <reason>`) → stop with that reason. `ask-user` with `mode` null → ask that question, then rerun it without the unwanted flag; keep that argv. An `ask-user` with `config: absent` waits for step 4.

### Step 2: identify the PR

Skip this in `--local` mode.

- If the user passed a full PR URL (`https://github.com/<owner>/<name>/pull/<n>`), parse `<owner>/<name>` and `<n>` out of it directly — don't discard the repo half and keep only the number.
- Else if the user passed a bare PR number, use it as `<n>` (no repo to compare below — a bare number always means "in `cwd`'s repo").
- Otherwise: run `git branch --show-current` first, then `gh pr list --head <branch> --json number,url` with the literal branch value substituted in. Do **not** combine them with `$(...)` — command substitution inside a Bash tool call is rejected by the permission matcher even when both subcommands are allowlisted. This path always targets `cwd`'s own repo too, so it has no repo to compare either.
- If none, stop and say so (or suggest `--local` if the user just wants to review uncommitted work).
- **When a PR URL supplied `<owner>/<name>`, check it against `cwd` before anything else runs — including the staleness pre-flight in step 3.** This is the one check that must happen first, so a mismatch is caught before any local search, diff, or validation is attempted against the wrong checkout. Compare the PR's repo with the checkout's GitHub fetch remotes, including upstream in a fork checkout. Use `gh repo view --json owner,name` if no remote resolves.
  - **On a mismatch, stop immediately** and say so plainly: name both repos (`PR is in <url owner>/<url name>; this checkout is <cwd owner>/<cwd name>`), and offer the two ways forward — `cd` into a checkout of the PR's repo and re-run, or re-run with `--post` (which never touches local files, so it doesn't need to be in that checkout at all). Under `--non-interactive`, there's no one to offer this to: log the same message and end the run rather than guessing which the caller wanted.
  - **Exception: already running `--post`.** `--post` is exactly the "review a PR that isn't checked out here" mode, so a URL-repo mismatch there isn't an error — it's the expected case. Don't stop; carry `<owner>/<name>` from the URL forward as the PR's repo for the rest of this run.
- Once the PR's repo is known (from the URL, or implicitly `cwd`'s own for a bare number / branch lookup), pass it explicitly on every `gh pr view`/`gh pr diff`/`gh api` call in step 3 and beyond (`--repo <owner>/<name>`, or the equivalent `repos/<owner>/<name>/...` API path) — never let those calls fall back to `gh`'s own `cwd`-inferred default, which silently targets the wrong repo whenever the PR is not `cwd`'s.

### Step 3: gather the inputs

In PR modes, save `gh pr view <n> --repo <owner>/<name> --json title,body,files,additions,deletions,baseRefName,baseRefOid,headRefName,headRefOid,number` for recording and pin its IDs. Run PR guard `prepare` before routing, then the [mode pre-flights](#the-pre-flights) with quoted branch arguments. For a chat-only review run the guard with `read-only` and use the pinned capture, skipping checkout pre-flights if already explicitly chosen. Save `gh pr diff <n> --repo <owner>/<name>` to an absolute file in a fresh private temp directory for this run. On failure or empty output, discard the file and stop. In chat-only mode use the capture's `raw.diff`. Guard `dispatch` must pass after capture and before the bot wait or pending status. In editable PR mode [initialize the round](recording.md#save-the-run-decisions) before starting the bot wait or posting pending. Post pending only in editable PR mode on the pinned head. If the editable run stops after pending, post failure when possible per [status rules](status.md).

### Step 4: resolve the reviewers

Run step 1's call again, adding `--non-interactive` before its `--` when `coreview-config-dir.sh` exited `1` or the read-only fallback met `config: absent`. Then `SKILL.md` step 4 says which of the `reviewers` run.

- `ask-user` with `config: absent` → check the active route for the known agents and ask, then write the choice (an empty list if they decline all) to `$CO_REVIEW_DIR/.co-review.yml` and keep it out of git with the call below, which writes only when git does not already ignore the folder. Then run the call again.

  ```bash
  "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh" --ensure-ignored
  ```

### The config folder

The `dev_docs/co-review/` folder is git-ignored, so it lives only in the **main working tree** — a linked git worktree checks out tracked files only, so it never receives the config. Always resolve the config dir against the main working tree, not the current worktree, so every worktree shares one copy. Run

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh"
```

and use the path it prints as `$CO_REVIEW_DIR` wherever a step reads or writes `.co-review.yml`; from a linked worktree it names the main tree's copy. Exit `1`: no main working tree; treat the config as absent. Never compute it inline: a worktree-isolated session refuses that.

### The pre-flights

Step 3 runs three pre-flights before any reviewer is dispatched: the working directory, staleness, and base conflicts. One call runs all three with the arguments the mode needs, unsandboxed (its fetches need network):

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/coreview-preflight.sh" --mode <default|local|post> [--non-interactive] [--no-handoff] <mode arguments>
```

The mode arguments are `--head '<headRefName>' --head-sha <headRefOid> --base '<baseRefName>'` in the default disposition (add `--remote <upstream>` when `origin` is a fork rather than the repository the PR targets; it reaches only the conflict check), `--base <base>` under `--local`, and `--pr <n> --repo <owner>/<name>` under `--post`. In the default disposition, pass `--no-handoff` when the harness has no supported way to move the current session root, as in Codex when its worktree tool only attaches a checkout. Always run from the actual session checkout. Act on the script's final line:

- **`action=proceed`** → continue. Record every `warn=` token in the run summary, and under `--local` and `--post` record the `CWD:` line's `cwd=`, so the reviewed tree is named rather than assumed. A `switched-here` warn means the run switched the current clean detached worktree onto the PR branch in place.
- **`action=stop`** → stop and tell the user the `log=` text. On `cwd-not-reached`, `cwd-unknown`, `route-none` or `route-enter-path`, re-run from the actual session root with `--no-handoff` instead, but only when the harness has no session handoff: where it has one, the user can enter the worktree the text names, and a run from there can apply fixes and post the status. On `reason=stale`, offer to update (`git pull --ff-only`, or fetch + rebase); on `reason=conflicting`, name the paths from the `CONFLICT:` line's `paths=` and offer to rebase. Do neither yourself: moving the branch under in-flight work is the user's call.
- **`action=route`** → use the harness's supported session handoff, such as `EnterWorktree` with the `name` or `path` from the `ROUTE:` line. Re-run with `--after-route` from the new session root. If it cannot reach the PR's checkout, re-run from the actual session root with `--no-handoff` and report the reason. Record any successful handoff and whether it created a tree. See [reaching the PR branch](reaching-the-prs-branch.md).
- **`action=review-read-only`** → use the [pinned PR inputs and chat hand-off](reaching-the-prs-branch.md#reviewing-without-a-handoff) in steps 3–9. The report includes reconciled findings, deferred fixes and checkout checks. End after step 9.
- **`action=hard-error`** (`--non-interactive` only) → log the `log=` text and end the run. Never re-run with `--no-handoff` to get past it: unattended, that is a hard error too (`reason=no-handoff`), because a read-only review posts no stamp or status for the caller to read.

### Unattended defaults

Under `--non-interactive`, on top of `SKILL.md`'s own list:

- **Conflicting flags** — `co-review-args.py` returns them as an `error`: stop with its reason. A correct caller passes a valid combination; the orchestrator does.
- **Pre-flights** (step 3) — pass `--non-interactive` to `coreview-preflight.sh`. It never returns `stop`: a stale branch is logged and proceeded past, because the auto-pilot caller runs its own freshness gate, and every other stop becomes `hard-error`, which ends the run with its `log=` text before any reviewer is dispatched. It returns `route` only for `EnterWorktree` by `name`, which needs no approval. It never returns `review-read-only`: with `--no-handoff`, a PR branch that is not checked out here is a `hard-error` with `reason=no-handoff`. A read-only review fixes nothing and posts no stamp or status, so the run ends and the `/deliver-task` caller parks the task rather than handing off a PR nobody reviewed. The run never falls back to `git -C`: a reconciler would judge the diff against the wrong tree, and fixes would be pushed to a tree nobody is looking at.
- **Reviewer config absent** (step 4) — the script returns the built-in defaults instead of asking; never write `.co-review.yml`. Log which ran. (The auto-pilot launch phase is where reviewer config is meant to be resolved deliberately; absent config unattended just means "built-ins if present.")
