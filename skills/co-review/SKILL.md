---
name: co-review
description: Use when the user wants a collaborative review of a PR — their own read reconciled against existing bot/reviewer comments, with high-confidence fixes applied and judgment calls surfaced — typically via /co-review or asking for a "co-review". Flags — --local reviews the uncommitted working tree (no PR); --remote skips local reviewer agents; --post reviews someone else's PR and posts vetted findings to GitHub instead of editing files; --non-interactive runs unattended with no prompts and bounded reviewer waits.
allowed-tools:
  - Bash(date:*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-evidence.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-stamp.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-status.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-carry.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-route.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-args.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-input-lock.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-rule-drift.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/diff-anchor-check.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-gate.py":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/await-pr-review.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/land-pr-shadow.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/coreview-conventions.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/pr-fix-guard.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/tree-drift-guard.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/coreview-preflight.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/preflight-conflict.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/preflight-cwd.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/preflight-freshness.sh":*)
  - Bash("${CLAUDE_PLUGIN_ROOT}/scripts/reach-pr-branch.sh":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pr-complexity.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-diff.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-dispatch.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial.py":*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-snapshot.py":*)
  - Bash(GIT_NO_REPLACE_OBJECTS=1 python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-snapshot.py":*)
---

# co-review — collaborative PR review

Combines a fresh review of the PR with whatever comments are already on GitHub — plus, optionally, reviews from other local agents you have installed — then splits the result into "auto-fix" and "ask the user."

## Independence note

The main agent writes the review _and_ applies fixes, but does **not** judge whether its own findings are correct. That job is delegated to a sub-agent (the reconciler) which sees the main agent's review, any local-agent reviews, and the GitHub comments side-by-side under neutral labels, without knowing which came from "you" or who wrote any of them. This isn't perfect independence — the main agent still chooses what to flag and writes the prose the reconciler reads — but it prevents the obvious failure mode (an agent grading its own homework).

## Modes

- **GitHub vs local** — by default co-review operates on a PR (fetches the diff and comments from GitHub). With `--local` it operates on your working tree instead: no PR required, no GitHub calls.
- **Which reviewers** — the main agent always reviews. Other local agents (codex, agy, copilot, crush, grok, …) join the pool if configured. `--remote` forces them off for one run.
- **What happens to the findings** — by default co-review assumes the PR is **yours**: it auto-fixes high-confidence items in your working tree. With `--post` it assumes you're reviewing **someone else's** PR: it never touches the code and instead posts the vetted findings back to GitHub as a PR review.

### Flags

- `--local` — review local changes instead of a PR. Diff comes from `git diff <base>`: your working tree (committed **and** uncommitted changes) compared against `<base>`, **plus** any untracked files (`git ls-files --others --exclude-standard`), which `git diff` does not show — read those so brand-new files aren't silently skipped. No `gh` calls are made and no PR is required. Caveat: `git diff <base>` compares against `<base>`'s current tip, so if `<base>` has advanced since you branched it will also surface those upstream commits as reversed changes — diff against the merge-base instead (compute it in a separate call; don't use `$(...)`, per step 2).
- `--base <branch>` — base to diff against in `--local` mode, and the base the conflict pre-flight tests the merge against. Defaults to `main`. In the PR modes the base comes from the PR (`baseRefName`), not from this flag.
- `--remote` — skip local agents for this run: the main agent reviews and folds in GitHub comments as usual, but codex is not probed, asked about, or dispatched, and the config is left untouched. Useful for a quick "just the normal PR review" without spinning up extra agents.
- `--post` — review someone else's PR and post the vetted findings **back to the PR** instead of editing local files. The review and reconciliation are identical to the default flow, but the auto-fix step is replaced: nothing in the working tree is ever changed, and high/medium findings (after you vet them) are submitted as a single GitHub PR review with inline comments. Composes with `--remote` (post a Claude-only review) and with local reviewers (post a reconciled multi-agent review).
- `--non-interactive` — run unattended: never prompt, bound every reviewer wait, and disable untrusted custom commands. Built for callers with no human in the loop (the auto-pilot `/deliver-task` lifecycle). Every decision that would otherwise prompt takes a documented default or is skipped with a logged note, and the run summary reports which reviewer classes actually ran. See **Non-interactive mode** for the full policy. Composes with all other flags.
- `--reviewer-set cheap-single` — under `--non-interactive`, run exactly one available cheap built-in local reviewer (`codex` first, then `agy`) plus the normal main-agent/reconciler path. Do not dispatch any other configured local reviewer or remote bot; log the selected reviewer or that none was available.
- `--reviewer-model <reviewer>=<model>` — approve `<model>` as this run's replacement when `<reviewer>`'s pin is not served on the dispatch route (repeatable). It is the caller's approval, so it is the only way a `--non-interactive` run takes a replacement, and it changes no installed file. A pin the route serves is still used. See [`references/routes.md`](references/routes.md).
- `--allow-command <cmd>` — pre-approve one custom reviewer command: it runs unconfirmed, even under `--non-interactive` (repeatable). This allowlist is the **caller's** explicit approval (the user or orchestrator passing the flag) — it is never sourced from the repo's `.co-review.yml`, so a repo can't self-approve its own custom command.

## Local reviewers

Other local agents can act as extra reviewers. Resolution mirrors the task system's config pattern.

**Config file (local):** `dev_docs/co-review/.co-review.yml`. Treat this as **local** config — the setup step below adds the entire `dev_docs/co-review/` folder to the repo's `.gitignore` so it stays out of `git status` and never lands in an accidental commit. (If someone _has_ committed a `.co-review.yml` to a repo you're reviewing, the untrusted-config rules below still apply.)

Because the folder is git-ignored, it lives only in the **main working tree** — a linked git worktree checks out tracked files only, so it never receives the config. Always resolve the config dir against the main working tree, not the current worktree, so every worktree shares one copy. Run

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh"
```

and use the path it prints as `$CO_REVIEW_DIR` wherever this skill reads or writes `.co-review.yml`; from a linked worktree it names the main tree's copy. Exit `1`: no main working tree; treat the config as absent. Never compute it inline: a worktree-isolated session refuses that.

```yaml
local_reviewers:
  - codex # known agent → built-in default invocation
  - agy # known agent (Google Antigravity CLI) → built-in default invocation
  - copilot # known agent (GitHub Copilot CLI) → built-in default invocation
  - crush # known agent (Charm Crush CLI, pinned to an open-weight model) → built-in default invocation
  - grok # known agent (xAI Grok Build CLI) → built-in default invocation; needs a one-time telemetry pin, see reviewers/grok.md
  # or, in place of the bare `- copilot` above (a second copilot entry is dropped as a duplicate):
  - name: copilot # object form for a built-in agent → optional model override
    model: <model> # appends --model to copilot's invocation; check which models your Copilot plan serves
  - name: my-agent # custom agent → explicit invocation
    command: "my-agent review --stdin"
```

A built-in agent may be written as a bare string (`- copilot`) or, to set its `--model`, as an object with just `name:` and `model:` (`- {name: copilot, model: <model>}`). A `model:` override changes the reviewer command string, so it re-prompts the exact-match approval and the allow-rule must be updated to the new model. (only `copilot` reads `model:` today — it appends an otherwise-omitted `--model`, see its note below; a `command:` still marks an agent as a custom, untrusted invocation.)

> **`gemini` and `devin` are retired** (Google sunset the Gemini CLI; devin is no longer a coder backend or a built-in reviewer): never probe or run either entry; offer to drop it from the config.

**Resolution** is `scripts/co-review-args.py`, which steps 1 and 4 run: it reads argv and `.co-review.yml`, and prints JSON with `mode`, `flags`, and either `reviewers` or one `action`. Each reviewer is `builtin`, run silently, or `custom` (untrusted, see the safety note below), whose `approved: false` means confirm the exact command first. Note every `ignored` entry in the run summary. `config: empty` is the user's remembered "none": never re-ask it.

**Choose the dispatch route before detection.** When the host launches reviewers, select them per [the active route](references/routes.md) in every mode, including first-time discovery and `cheap-single`. PATH, CLI auth and command probes below apply only to CLI dispatch and its `cli` list.

**CLI detection:** the known default list is `codex`, `agy`, `copilot`, `crush`, and `grok`. Probe each with `command -v`. The config may also name agents that aren't on the default list, supplying a `command:` for how to invoke them.

**Built-in reviewer files.** Each built-in reviewer's full playbook — auth/availability quirks, what its pre-flight gate checks, driving rules, the shape of its rendered command, and permission allow-rule(s) — lives in its own file under [`reviewers/`](reviewers/). **Before dispatching a reviewer, read its file** and follow it. Load only the files for the reviewers that survive config resolution + PATH probe (+ auth probe), so a run pays for only the reviewers it actually uses:

| Reviewer  | Voice         | Cloud (needs login + network)? | Pre-flight gate                  | Playbook                                       |
| --------- | ------------- | ------------------------------ | -------------------------------- | ---------------------------------------------- |
| `codex`   | OpenAI        | no — stateless, sandboxed      | none needed                      | [`reviewers/codex.md`](reviewers/codex.md)     |
| `agy`     | Gemini        | yes — Antigravity              | `agy models` (rc-gate)           | [`reviewers/agy.md`](reviewers/agy.md)         |
| `copilot` | GitHub-routed | yes — GitHub Copilot           | none — caught from output        | [`reviewers/copilot.md`](reviewers/copilot.md) |
| `crush`   | open-weight   | yes — Charm Hyper              | `crush --version` (version gate) | [`reviewers/crush.md`](reviewers/crush.md)     |
| `grok`    | xAI           | yes — xAI                      | telemetry pin + version gate     | [`reviewers/grok.md`](reviewers/grok.md)       |
| `book`    | Book rules    | no — a bundled subagent        | `the-book --version` (cli probe) | [`reviewers/book.md`](reviewers/book.md)       |

All six are **advisory-only** and must pass through the reconciler; a missing, unauthenticated, or failing reviewer is always noted and skipped, **never fatal**. The four cloud reviewers run **unsandboxed** in the Bash tool (they need network; `crush` also needs to write its own data directory). Everything they share — the pre-flight gates, and the input and commands `coreview-dispatch.py` builds — is documented below; the shared permission rules live in [`references/permissions.md`](references/permissions.md).

**Pre-flight gates.** Before a CLI dispatch, run the reviewer's gate, unsandboxed (the `agy` probe needs network): `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-gate.py" pre <agent>`. It prints `GATE: pass …` (exit 0) or `GATE: skip … reason=<text>` (exit 1). Dispatch only the reviewers that passed; a skip is noted on the reviewer line with its reason, never fatal. Which reviewer gets which gate, and why, is in the script's header and the table above. A pass is not a passing dispatch: `copilot` has no gate at all, so its auth failures are caught from output by `classify` in step 5.

**Pre-flight allow-rule check.** An auth probe answers "can this reviewer log
in?", not "will its dispatch be approved?" — and the second failure is the
quieter one: an unapproved command is **denied** under `--non-interactive`, not
queued, so the reviewer vanishes from the run summary with nothing logged.
Alongside the gates, run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-rule-drift.py" \
  --plugin-root "${CLAUDE_PLUGIN_ROOT}" --json
```

The skill grants its own pre-flight via the `allowed-tools` entry above (if it still prompts, a `deny`/`ask` rule or a `PreToolUse` rewriter overrode the grant).

Pass `--plugin-root` explicitly to give the script the installed plugin path,
because the skill interpolates `${CLAUDE_PLUGIN_ROOT}` without exporting it to Bash.

It is read-only and costs milliseconds. Exit `1` means at least one configured
reviewer, or the shared rules, has a missing rule; **do not skip any reviewer on
this signal** — the check is a heuristic over settings files it may not have all
of, so let the dispatch decide. Instead, note a reviewer's finding beside that
reviewer and a shared-rule finding once on the reviewer line, so a reviewer
that then produces nothing is explained rather than silently absent. Dead rules alone exit `0` with `stale: true`: they deny
nothing, so note once in the run summary that they can be deleted when convenient (`/doctor` lists them). Exit `2` means the check itself could not run
(usually an unresolvable `${CLAUDE_PLUGIN_ROOT}`); note it and carry on — this is
advisory, never fatal. `/doctor`'s Check 7 runs the same script and owns the full
classification and repair guidance; see `commands/doctor.md`.

The gates run **before** dispatch, not alongside it: in step 5, run them first (about 1s each; batch them in parallel if you like), wait for them, then dispatch only the reviewers that passed. They probe **live** rather than read the `select-coder` skill's availability cache, which may be 30 days stale: a stale `agy: logged_in: true` would bring back agy's 30s auth hang.

**Reviewer input and commands.** The reviewers get no repo context, so everything they read travels in one input file: `review_prompt.md`, the review conventions from the installed [`agent-guidance`](https://github.com/bestdan/agent-guidance) plugin (`writing_about_code.md`, then `reviewing.md`), any reviewer-specific requests, and the diff with generated files stubbed ([`references/generated-files.md`](references/generated-files.md)). `scripts/coreview-dispatch.py` builds it once per run and renders each reviewer's command, so neither is assembled by hand; its header is the full contract.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-dispatch.py" input (--pr <n> --repo <owner>/<name> | --local [--base <base>]) --head <full sha> --run <run_id> [--raw "<RAW>"] [--config "<config>"] [--root "<checkout>"] [--requests <reviewer>=<file>]...
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-dispatch.py" command <reviewer> --input "<input>" --run <run_id> [--route <route>] [--model <model>]
```

- **`input`** runs unsandboxed in PR mode, since it calls `gh`. `--head` is `headRefOid` in full (`git rev-parse HEAD` under `--local`); a short id is refused, and a PR head that moves during the fetch exits `4`. `--raw` is the read-only fallback's pinned `<RAW>`. `<config>` and `<checkout>` are what [`references/complexity.md`](references/complexity.md) passes `pr-complexity.py`; drop `--root` under `--post` and in the read-only fallback, where the checkout is not the PR's head. Exit `0` prints JSON: `input`, `inputs.<reviewer>` for each reviewer given `--requests`, `raw`, `reviewer_diff`, `omitted` and `conventions`. Exit `3` (empty diff) or `4` → dispatch no local reviewer, record each as ➖ skipped with the stderr line, and carry on.
- **`conventions.status`** `attached` with a `note` (an older install ships one file) → carry the `note` onto section 1's reviewer line. `absent` → record `conventions ➖ not attached — <note>` on section 1's reviewer line. `misconfigured` (`AGENT_GUIDANCE_DIR` names no plugin root) → interactively, stop and show the `note` before dispatching; under `--non-interactive`, dispatch and record `conventions ➖ not attached — AGENT_GUIDANCE_DIR is set but is not a plugin root`.
- **`command`** renders built-ins only. On the CLI route it prints one line: run it **as printed**, in one Bash call, unsandboxed and backgrounded (`run_in_background: true`). Each reviewer's tail is its playbook's exact-match allow-rule byte for byte, so an edited line is denied, silently under `--non-interactive`. The line stamps `$HOME/.claude/co-review-input/<reviewer>.<run_id>.time` and captures to `<reviewer>.<run_id>.out` beside it. `<NEUTRAL>` and the fixed `<INPUT>` come from one coherent rule of the operator's own `~/.claude/settings.json`, never a git checkout, else the script's defaults. `agy` and `grok` copy the input to that fixed path under `coreview-input-lock.py`; when another run holds it past ten minutes, the lock prints `coreview-input-lock: … skip this reviewer` on the call's stderr and the reviewer never starts. On a host route it prints JSON for the host's launcher ([`references/routes.md`](references/routes.md)), and exit `3` skips host-managed `grok`. Exit `2` refuses `book`, custom agents, unsafe values and conflicting rules.
- A custom agent's `command:` is never rendered: it keeps the approval gate below. Once approved, run `date +%s > "<T>"; cat "<input>" | <command> > "<O>" 2>&1; date +%s >> "<T>"`, `<T>` and `<O>` its `<name>.<run_id>.time` and `.out` beside the built-ins', and classify those.

> **Long reviews.** Wait on the dispatch's background task, never on its files, then classify it (step 5). `classify` reads the stamps and prints `pending` until the closing one lands, and refuses output written before the dispatch began. `review_prompt.md` requires a terminal `REVIEW_COMPLETE: PASS` / `REVIEW_COMPLETE: FINDINGS` line: output without one is **incomplete, not PASS**, noted and never fatal ([`references/recording.md`](references/recording.md#why-the-stamp-file-carries-the-run-id)).

These agents must be constrained to **read-only**: they should emit a review and nothing else. Agentic CLIs like `codex exec`, `agy`, `copilot`, `crush`, and `grok` can edit files or run commands by default — the pointer/rubric says read-only and each built-in invocation pins the agent's own read-only posture (`codex --sandbox read-only`, `agy --sandbox`, `copilot --no-ask-user` **with no** `--allow-all-tools`/`--yolo`, `grok --sandbox strict`), but never rely on the prompt alone: keep the read-only flag(s) in both the command and its allow-rule, especially in `--local` mode where edits are in flight. **`crush` is the exception that proves the rule: it has no read-only flag at all**, and its permission config is silently inert in headless mode — its posture comes from a shipped `disabled_tools` config pinned into place by `--cwd`, so read [`reviewers/crush.md`](reviewers/crush.md) before dispatching it. `codex` is dispatched from a fixed neutral cwd, `<NEUTRAL>`, for a reason its sandbox does not cover: codex runs the reviewed repo's `.codex/hooks.json` hooks with the operator's write access, and from the repo cwd they load ([`reviewers/codex.md`](reviewers/codex.md#why-a-neutral-cwd)). **`grok` is the inverse of `crush`** — it has a kernel-enforced sandbox and pins the tightest profile in the pool (`strict` confines reads to the working directory, not just writes), but its risk sits on a channel no sandbox reaches: xAI's own telemetry. Its posture is therefore split between the command string and a one-time operator config pin that a pre-flight gate checks before every dispatch. Read [`reviewers/grok.md`](reviewers/grok.md) before dispatching it.

> **Untrusted config — `.co-review.yml` is committed to the repo under review.** This skill runs in repos you don't control, so the config (and any custom `command:`) can be supplied by whoever wrote the repo. Treat a custom `command:`, or any agent not in the built-in list (`codex`, `agy`, `copilot`, `crush`, `grok`, `book`), as untrusted code: **never run it silently.** Print the agent name and the exact command, and get explicit user confirmation before executing. Only the built-in agents invoked through their documented commands may run without a prompt.

## Running the pre-flights

Step 3 runs three pre-flights before any reviewer is dispatched: the working directory, staleness, and base conflicts, described in the sections below. One call runs all three with the arguments the mode needs, unsandboxed (its fetches need network):

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/coreview-preflight.sh" --mode <default|local|post> [--non-interactive] [--no-handoff] <mode arguments>
```

The mode arguments are `--head '<headRefName>' --head-sha <headRefOid> --base '<baseRefName>'` in the default disposition (add `--remote <upstream>` when `origin` is a fork rather than the repository the PR targets; it reaches only the conflict check), `--base <base>` under `--local`, and `--pr <n> --repo <owner>/<name>` under `--post`. In the default disposition, pass `--no-handoff` when the harness has no supported way to move the current session root, as in Codex when its worktree tool only attaches a checkout. Always run from the actual session checkout. Act on the script's final line:

- **`action=proceed`** → continue. Record every `warn=` token in the run summary, and under `--local` and `--post` record the `CWD:` line's `cwd=`, so the reviewed tree is named rather than assumed. A `switched-here` warn means the run switched the current clean detached worktree onto the PR branch in place.
- **`action=stop`** → stop and tell the user the `log=` text. On `cwd-not-reached`, `cwd-unknown`, `route-none` or `route-enter-path`, re-run from the actual session root with `--no-handoff` instead, but only when the harness has no session handoff: where it has one, the user can enter the worktree the text names, and a run from there can apply fixes and post the status. On `reason=stale`, offer to update (`git pull --ff-only`, or fetch + rebase); on `reason=conflicting`, name the paths from the `CONFLICT:` line's `paths=` and offer to rebase. Do neither yourself: moving the branch under in-flight work is the user's call.
- **`action=route`** → use the harness's supported session handoff, such as `EnterWorktree` with the `name` or `path` from the `ROUTE:` line. Re-run with `--after-route` from the new session root. If it cannot reach the PR's checkout, re-run from the actual session root with `--no-handoff` and report the reason. Record any successful handoff and whether it created a tree. See [reaching the PR branch](references/reaching-the-prs-branch.md).
- **`action=review-read-only`** → use the [pinned PR inputs and chat hand-off](references/reaching-the-prs-branch.md#reviewing-without-a-handoff) in steps 3–9. The report includes reconciled findings, deferred fixes and checkout checks. End after step 9.
- **`action=hard-error`** (`--non-interactive` only) → log the `log=` text and end the run. Never re-run with `--no-handoff` to get past it: unattended, that is a hard error too (`reason=no-handoff`), because a read-only review posts no stamp or status for the caller to read.

## Working-directory pre-flight

The two pre-flights below are about the **branch**. Only a session rooted in the PR checkout can run the fix steps and their checkout-dependent validation. Preserve that boundary throughout the run.

A shell-only `cd`, per-command working directory or `git -C <path>` leaves the session, editor and subsequent commands pointed at the original checkout. Use a supported session handoff for edits. A read-only review uses the pinned PR capture for context and can stay in the original checkout.

There is a second reason to stand in the right tree, and it is the one that scales: **where the session is standing is how a multi-session UI tells its sessions apart.** A session list that shows twenty rows reading `main` / `~/src/<repo>` says nothing about what any of them is doing; the same twenty rows reading `bestdan/<name>` / `~/src/worktrees/<repo>/<name>` are self-describing. Reaching into a worktree from the main checkout keeps the row saying `main` while the work happens elsewhere — it defeats the coordination signal on purpose-built tooling, not just the verification.

**A cwd-reset notice is a hard stop, not noise.** If a Bash result reports that the shell's working directory was reset out of the directory this run is writing to (Claude Code appends `Shell cwd was reset to <path>` when a `cd` leaves the session's primary working directory), the run is editing a tree it is not in. That is this section's failure happening live, after the pre-flight passed or was skipped. Say so and stop. Re-prefixing the next command with `cd <path> &&` repeats the failure; it does not fix it.

## Staleness pre-flight

Stale local git state silently poisons a review: in `--local` mode the diff is computed against a `<base>` branch that's behind its remote (upstream commits show up as reversed changes, or are missed entirely), and in the default disposition auto-fixes get committed and pushed onto a branch whose remote tip has already moved.

## Conflict pre-flight

The freshness check above answers one question: is the local copy behind its own remote tip? It never asks whether the branch is behind its **base**. A branch that matches its remote exactly can still conflict with `main`, and `fresh` is then a correct answer to the wrong question — the review gets spent on text the rebase is about to delete.

**Distance is not the signal.** A branch 25 commits behind its base can merge cleanly, and a branch one commit behind can conflict, so counting drift answers nothing and has no threshold to tune. `preflight-conflict.sh` simulates the merge instead, in the object store, so the working tree, the index and the current branch are untouched.

Under `--local` it tests `HEAD`'s **commits** against the base and says nothing about uncommitted work, which is usually most of what `--local` reviews. It is still worth running: a conflict in the committed history poisons the review either way.

## Non-interactive mode

`--non-interactive` makes the whole flow safe to run with **no human in the loop** — the auto-pilot orchestrator's `/deliver-task` lifecycle calls it this way. Two guarantees hold for the entire run: **it never prompts**, and **every wait is bounded**. When the flag is absent, everything below is unchanged — the interactive behavior documented elsewhere in this file is the default.

The governing rule: **any decision that would prompt takes the documented default below, or is skipped with a logged note** — never a pending prompt. The run summary (step 9) then reports which reviewer classes ran, which timed out, and which were skipped, so the caller can act on the gaps in the morning.

**Reviewer-class timeouts.** Three classes, three bounds:

- **Local reviewer agents** (the main Claude review and the reconciler sub-agent, in-process) — **no extra bound**; they don't wait on anything external.
- **CLI reviewers** (`codex`, `agy`, `copilot`, `crush`, `grok` dispatched as local CLIs) — **15 min** each. Background the dispatch (`run_in_background: true`, per the **Long reviews** note) and stop waiting at 15 min; a reviewer still running is treated as timed-out — noted, skipped, never fatal. **Kill the backgrounded process and discard its partial output** when you stop waiting, so no orphaned reviewer keeps running or emits late output into its scratch file after the run moves on.
- **Remote bots** (a GitHub bot review polled via `await-pr-review.sh`, e.g. Copilot) — **20 min**, i.e. pass `--timeout 1200`, alongside step 3's `--grace 30 --commit <headRefOid>`. The script **exits non-zero on timeout and on not-requested**, which would fail the Bash tool call and halt the run — so invoke it tolerantly (`… --timeout 1200 || true`, or capture and inspect the `AWAIT_REVIEW:` line) and, on either, proceed with whatever landed.

**Per-decision defaults (each replaces a prompt):**

- **Conflicting flags** — `co-review-args.py` returns them as an `error`: stop with its reason. A correct caller passes a valid combination; the orchestrator does.
- **Pre-flights** (step 3) — pass `--non-interactive` to `coreview-preflight.sh`. It never returns `stop`: a stale branch is logged and proceeded past, because the auto-pilot caller runs its own freshness gate, and every other stop becomes `hard-error`, which ends the run with its `log=` text before any reviewer is dispatched. It returns `route` only for `EnterWorktree` by `name`, which needs no approval. It never returns `review-read-only`: with `--no-handoff`, a PR branch that is not checked out here is a `hard-error` with `reason=no-handoff`. A read-only review fixes nothing and posts no stamp or status, so the run ends and the `/deliver-task` caller parks the task rather than handing off a PR nobody reviewed. The run never falls back to `git -C`: a reconciler would judge the diff against the wrong tree, and fixes would be pushed to a tree nobody is looking at.
- **Reviewer config absent** (step 4) — the script returns the built-in defaults instead of asking; never write `.co-review.yml`. Log which ran. (The auto-pilot launch phase is where reviewer config is meant to be resolved deliberately; absent config unattended just means "built-ins if present.")
- **Untrusted custom command** (step 4) — the script lists it as `ignored` unless `--allow-command` pre-approved it byte-for-byte. Repo-controlled code is never run unattended on the strength of the config alone.
- **Medium findings** (default disposition, steps 9/11) — there's no one to answer the per-item yes/no. Apply **only** the high auto-fixes; record every medium finding as a **deferred judgment call** in the summary (the `/deliver-task` caller logs these to its `QUESTIONS.md` for morning review). Never apply a medium item unattended. Tag a stack-reaching one (step 9) as a **provisional stack call**, with the reconciler's recommended pick as the provisional answer, and record it in the evidence record with `kind: stack`, which keeps the lander holding the PR until the owner confirms ([`references/stamping.md`](references/stamping.md#the-evidence-record)).
- **Verification tests** (step 9) — no human is present to run the real-machine checks, and the agent-runnable items are not executed in that step anyway. Record **every** item as a deferred verification item in the summary; the `/deliver-task` caller carries them into the PR body and its hand-off. Report the empty list too, so the caller can tell "none needed" from "never derived".
- **Next round** (step 12) — there is no one to put the recommendation to, so record it in the run summary — the template's **Next round** section, with the fix commit sha and the reason — and never launch the round yourself; the `/deliver-task` caller carries it into the hand-off, where a human decides in the morning. Under `--post --non-interactive` the section reads `not applicable`, as in step 13.
- **`--post`** — use the step-11 event and post the high+medium set without a vetting prompt.

**Bots-unavailable fallback.** If the remote bot times out (20 min) or can't run at all (e.g. a draft PR on a repo whose bots don't review drafts), fall back to **local reviewers only** — the run still completes and the summary records that the bot class was skipped and why.

## Comment style — conventional comments

Every finding you show the user or post to GitHub starts with a
[conventional comment](https://conventionalcomments.org/) label:

```
<label> [(decorations)]: <subject>
```

Labels: `praise`, `nitpick`, `suggestion`, `issue`, `todo`, `question`,
`thought`, `chore`, `note`. Decorations: `(non-blocking)`, `(blocking)`,
`(if-minor)`.

The **label** says what the finding is; the **decoration** says what it costs
the merge. The reconciler's verdict decides neither — it only sets the default:

- **Label** — a defect is `issue`, a clear improvement is `suggestion`, an
  uncertainty is `question` or `thought`, housekeeping is `chore`.
- **Decoration** — `(blocking)` only when the change should not merge as-is.
  Otherwise `(non-blocking)`, or `(if-minor)` when the fix is worth doing only
  if it turns out cheap.
- **The verdict sets the default label, not the weight.** High findings are
  usually `issue:`/`suggestion:`, medium usually `suggestion:`/`question:`, the
  skip verdicts usually `thought:`/`note:`. But a high typo fix is still
  non-blocking, and a medium data-loss bug is still blocking — the reconciler's
  verdict is how sure it is, not how much the finding matters.
- **The decorations decide the whole-review verdict.** Step 9's Overview verdict
  (`pass` / `pass with suggestions` / `blocking`) rolls them up for the pinned
  head in the read-only fallback and for the change after the auto-fixes in
  editable reviews. The roll-up rule is at step 9.

Two rules that carry the weight here:

- **The label is a claim about the finding, not decoration.** Don't label a
  defect `nitpick` to soften it, and don't label a preference `issue` to force
  it. A blocking decoration on someone else's PR says the change should not
  merge as-is — mean it.
- **`praise:` is a real label — use it.** A review that is only defects reads as
  hostile, especially on someone else's PR. Praise is yours to give, not the
  reviewer pipeline's: it has no `recommended_fix` and no verdict, so it
  goes in the summary you present and in the `--post` review `body` — never
  through the finding list.

This applies to **all** dispositions: the lists at step 9, the `body` and
inline `comments` of a `--post` review, and — most of all — a local read of
someone else's PR that you present as an FYI rather than posting, where the
label is the only signal of how hard each finding is meant to land.

## Steps

1. **Parse invocation.** First save `date +%s` as the run record's `invoked_at`. Then resolve `CO_REVIEW_DIR` (**Local reviewers → Config file**) and run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-args.py" --config "<CO_REVIEW_DIR>/.co-review.yml" -- <each invocation argument, quoted>`, without `--config` when `coreview-config-dir.sh` exited `1`. Its `mode` and `flags` are this run's. Exit `1` (`action: error <reason>`) → stop with that reason. `ask-user` with `mode` null → ask that question, then rerun it without the unwanted flag; keep that argv. An `ask-user` with `config: absent` waits for step 4.

2. **Identify the PR** (skip entirely in `--local` mode).
   - If the user passed a full PR URL (`https://github.com/<owner>/<name>/pull/<n>`), parse `<owner>/<name>` and `<n>` out of it directly — don't discard the repo half and keep only the number.
   - Else if the user passed a bare PR number, use it as `<n>` (no repo to compare below — a bare number always means "in `cwd`'s repo").
   - Otherwise: run `git branch --show-current` first, then `gh pr list --head <branch> --json number,url` with the literal branch value substituted in. Do **not** combine them with `$(...)` — command substitution inside a Bash tool call is rejected by the permission matcher even when both subcommands are allowlisted. This path always targets `cwd`'s own repo too, so it has no repo to compare either.
   - If none, stop and say so (or suggest `--local` if the user just wants to review uncommitted work).
   - **When a PR URL supplied `<owner>/<name>`, check it against `cwd` before anything else runs — including the staleness pre-flight in step 3.** This is the one check that must happen first, so a mismatch is caught before any local search, diff, or validation is attempted against the wrong checkout. Resolve `cwd`'s own repo the same way (`git remote get-url origin`, or `gh repo view --json owner,name` if `origin` doesn't resolve) and compare.
     - **On a mismatch, stop immediately** and say so plainly: name both repos (`PR is in <url owner>/<url name>; this checkout is <cwd owner>/<cwd name>`), and offer the two ways forward — `cd` into a checkout of the PR's repo and re-run, or re-run with `--post` (which never touches local files, so it doesn't need to be in that checkout at all). Under `--non-interactive`, there's no one to offer this to: log the same message and end the run rather than guessing which the caller wanted.
     - **Exception: already running `--post`.** `--post` is exactly the "review a PR that isn't checked out here" mode, so a URL-repo mismatch there isn't an error — it's the expected case. Don't stop; carry `<owner>/<name>` from the URL forward as the PR's repo for the rest of this run.
   - Once the PR's repo is known (from the URL, or implicitly `cwd`'s own for a bare number / branch lookup), pass it explicitly on every `gh pr view`/`gh pr diff`/`gh api` call in step 3 and beyond (`--repo <owner>/<name>`, or the equivalent `repos/<owner>/<name>/...` API path) — never let those calls fall back to `gh`'s own `cwd`-inferred default, which silently targets the wrong repo whenever the PR is not `cwd`'s.

3. **Gather inputs.** First, **in the PR modes, read the PR metadata** — `gh pr view <n> --json title,body,files,additions,deletions,baseRefName,baseRefOid,headRefName,headRefOid` (reviews and comments are read after the bot wait, below) — so `headRefName`, `headRefOid` and `baseRefName` are all in hand for the checks below. Then run the **pre-flights** in one call, per **Running the pre-flights**: `coreview-preflight.sh` with the mode's arguments, acting on its `PREFLIGHT:` line. Substitute `headRefName` as a **quoted** argument (`--head '<headRefName>'`), as step 2 already requires for the `gh pr list --head` lookup: it is contributor-supplied metadata, and a valid branch name may contain `;`, `&`, `$()` or backticks. **The working-directory check matches by branch name, not by PR-head identity** — so on a fork PR an unrelated local branch of the same name would read `ok`. That gap is left open deliberately: fork PRs are rare in this workflow, and closing it costs a SHA comparison that false-alarms whenever your local branch is ahead of the pushed head. Run the pre-flights **before dispatching any reviewer**, so a wrong tree, a stale branch or a conflicting one costs one metadata read and one check rather than a whole review — the expensive item in this step is the bot wait below, which stays after it. **After `action=proceed` in the default disposition, post the `co-review` commit status `pending` on `headRefOid`** via `scripts/co-review-status.py`; never under `--local` or `--post`, and a run that stops after this point posts `failure` before it stops whenever it can ([`references/status.md`](references/status.md)). Then:
   - **GitHub mode** — use the pinned capture in read-only mode and the ordinary diff below otherwise. The diff fetch (and step 5's local reviewers) run in parallel with the bot wait; the two review/comment reads run **after** it returns, so a review that landed during the wait reaches the reconciler:
     - **Wait for the bot reviewer of the current head.** Always run this in the PR modes rather than judging whether a bot is coming: a freshly opened PR has no review yet, and its auto-requested Copilot appears in `reviewRequests[]` about a second after opening, often before this step runs. Don't hand-write a `gh pr view … | sleep` poll loop — they drift on interval, timeout, and (critically) the reviewer login. Invoke the shared fixture instead:

       ```bash
       "${CLAUDE_PLUGIN_ROOT}/scripts/await-pr-review.sh" --pr <n> --repo <owner>/<name> --grace 30 --commit <headRefOid> || true
       ```

       `<owner>/<name>` is the repo resolved in step 2 (from the PR URL, or `cwd` when none was given), never assumed to be `cwd`'s repo by default. `<headRefOid>` comes from the step-3 metadata read. It defaults to the `Copilot` reviewer and matches both of its logins — see the script header. `--commit` makes only a review of the current head count, so after a re-push the previous round's review does not end the wait early. `--grace 30` ends the wait after 30s when no bot was ever requested, which is what keeps it cheap in a repo without one. Read the final line: `landed` → reconcile the review; `not-requested` (exit 3) → no bot is reviewing this head, so note `bot review: not requested` and carry on; `timeout` (exit 1) → proceed with whatever landed. Invoke it tolerantly (`… || true`, or capture the `AWAIT_REVIEW:` line) since both non-landed outcomes exit non-zero and would otherwise fail the Bash call. Under `--non-interactive`, also bound the wait at the remote-bot ceiling — pass `--timeout 1200` (20 min) — and note a timed-out bot class as skipped (see **Non-interactive mode**).
     - Outside the read-only fallback, fetch the diff with `gh pr diff <n> --repo <owner>/<name>`.
     - **After the wait:** `gh pr view <n> --repo <owner>/<name> --json reviews,comments`. Everything else comes from the metadata read at the top of this step.
     - **After the wait:** `gh api repos/<owner>/<name>/pulls/<n>/comments` for inline review comments (top-level `comments` from `gh pr view` does not include inline diff comments). `<owner>/<name>` here and above is the same resolved repo from step 2 — never re-derive it from `cwd`.
   - **Local mode** (`--local`): `git diff <base>` (default `base = main`) for tracked changes, **plus** untracked files via `git ls-files --others --exclude-standard` so new files aren't missed (mind the merge-base caveat in the Flags section if `<base>` has advanced). No `gh` calls. There are no GitHub comments to reconcile.

4. **Resolve local reviewers.** Run step 1's call again, adding `--non-interactive` before its `--` when `coreview-config-dir.sh` exited `1` or the read-only fallback met `config: absent`. No `reviewers` (`--remote`, or `config: empty`) → continue Claude-only. `select: first-available` (cheap-single) → select the first available one in list order and skip all others: on a host-managed route that is `co-review-route.py select`'s `selected` ([`references/routes.md`](references/routes.md)), otherwise [CLI detection](#local-reviewers).
   - `ask-user` with `config: absent` → check the active route for the known agents and ask, then write the choice (an empty list if they decline all) to `$CO_REVIEW_DIR/.co-review.yml` and keep it out of git with the call below, which writes only when git does not already ignore the folder. Then run the call again.

     ```bash
     "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-config-dir.sh" --ensure-ignored
     ```
   - Otherwise run the `reviewers` that are available and pass their gates (Claude-only if none), confirming each unapproved `custom` one first, and note which will run.

   **Repo-access trial.** In the editable and `--local` flows, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial.py" candidates --mode <pr|local> [--repo <owner>/<name>] --review-mode <unattended|interactive> --reconciler-model <this session's model> --reviewer <name>=<the model reviewers/<name>.md pins> --root "<checkout>"` with one `--reviewer` per selected `codex` or `agy` that dispatches over the CLI route (a reviewer on a host-managed route is never a candidate and dispatches through [`references/routes.md`](references/routes.md)): `local` and no `--repo` under `--local`, `unattended` under `--non-interactive`. Read [`references/repo-access-trial.md`](references/repo-access-trial.md) only when it exits 0; otherwise every reviewer dispatches as usual, and an exit 2 is noted, never fatal.

5. **Dispatch local-agent reviews** (if any) **in parallel.** Read each dispatched reviewer's file under [`reviewers/`](reviewers/) first for its quirks. For host-managed launches, skip Grok (its telemetry and upload checks cover the CLI) and use [the route playbook](references/routes.md) for the other reviewers. **Run each CLI reviewer's gate first** (`coreview-reviewer-gate.py pre <agent>`, under **Pre-flight gates** above) and dispatch only the ones that print `GATE: pass`. Never dispatch `grok` on a skip: its telemetry gate is what keeps the reviewed diff out of xAI's trace channel. Mint `<run_id>` ([`references/recording.md`](references/recording.md#timing-every-reviewer)), run `coreview-dispatch.py input` once, then `command` per surviving reviewer, and run each line it prints, per **Reviewer input and commands**. For any custom `command:` or non-built-in agent, show the command and get explicit user confirmation before the first run (untrusted config; see the note in Local reviewers) — **under `--non-interactive` this cannot be confirmed, so the custom command is skipped and logged unless it was pre-approved via `--allow-command <cmd>`** (see **Non-interactive mode**). If an agent errors, times out, or isn't actually runnable, note it and continue — a missing reviewer is not fatal. **Classify each reviewer once its own dispatch has finished:** `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-gate.py" classify <agent> --output "<its .out>" --stamps "<its .time>"`, the two paths above; a host-managed reviewer writes the same two files per [recording.md](references/recording.md#timing-every-reviewer). `DISPOSITION: pending` (exit 3) means the dispatch has not ended: wait for its task, then classify again. `DISPOSITION: stale` (exit 3) means the output predates the dispatch, so this run's reviewer never wrote it: never reconcile it, and record the reviewer as failed (`stale output`). Record neither as a verdict. `DISPOSITION: failed … reason=no output` means the dispatch finished without creating its capture file: record it as skipped (`input in use by another co-review run`) when the dispatch call's own output holds the lock's `skip this reviewer` line, and as failed otherwise. `DISPOSITION: ran` sends its output to the reconciler; `verdict=missing` means findings without a `REVIEW_COMPLETE` line, so note the missing verdict in the summary. `DISPOSITION: failed` keeps its output away from the reconciler: note the reason and continue, never fatal. Never read a missing verdict as PASS. Under `--non-interactive`, also stop waiting on a CLI or host-managed reviewer at its **15-min** bound and treat a still-running reviewer as timed-out. Output is free-form prose; do not impose a JSON contract on external tools — the one terminal verdict line is a completion sentinel, not a schema.

   **Repo-access trial.** When step 4 found a candidate, `co-review-trial.py start`, run after `input` with its paths, launches each CLI-routed candidate whose pre-flight gate passed in place of its ordinary dispatch; then `co-review-trial.py wait-diff` waits on each enrolled reviewer, whose output goes to the reconciler only on exit 0. Branch on their JSON per [`references/repo-access-trial.md`](references/repo-access-trial.md).

6. **Assess scope first.** Before any per-line review, **score the diff** with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pr-complexity.py"`, in every mode — the invocation, config and handling are in [`references/complexity.md`](references/complexity.md). Its two report lines open the summary; never estimate a score it did not print. Then judge whether the change is too big and should be split, weighing the script's `size=` band against the signals below: at `small` and `medium` raise a split only with **high confidence**, at `large` any signal is enough, and at `very-large` the verdict is 🟡 **too big** unless the change is one mechanical unit — the table, the split prompt with its `gh stack` commands, and the guidance on prose and copied code are in the same reference. After step 7, fill the **Coverage** line per [`references/coverage.md`](references/coverage.md). Don't flag every multi-file change. Signals that justify a split call:
   - Multiple unrelated concerns in one diff (e.g., a refactor + a feature + a config change).
   - Distinct logical units that could land independently without breaking each other.
   - A reviewer realistically cannot hold the whole change in their head.

   Below `very-large`, line count or file count alone is **not** sufficient, and a large mechanical rename is fine as one unit at any size. If you do call a split, name the proposed pieces concretely (files/hunks + one-line description each). Either way the verdict goes on the output template's **Scope** line, with any proposed pieces listed beneath it, and that line is never omitted: an appropriately sized change says so there, so a missing verdict can't pass for a clean one. (This runs in `--local` mode too — useful before a PR even exists.)

7. **Review the change yourself.** Form an independent review focused on:
   - Correctness and obvious bugs
   - Contradictions — a claim in the diff that conflicts with another claim in the diff, or with text it quotes or cites, including in documentation and instruction files
   - Project conventions (CLAUDE.md / AGENTS.md already in context; the pinned `files/` copies in read-only mode)
   - Security and perf where relevant
   - Test coverage gaps that matter
     Skip nitpicks, formatting, and pre-existing issues. Produce a list of findings with `file:line`, the issue, and your suggested fix. Run a bare `date +%s` immediately before you start and again when the list is complete: the difference is your own `duration_s` for the run record.

8. **Spawn the reconciler sub-agent** (`co-review-reconciler`, bundled at [`agents/co-review-reconciler.md`](../../agents/co-review-reconciler.md)). It is dispatched **without `Edit`/`Write`/`NotebookEdit`** on purpose: the reconciler judges findings and must never author the fix it just graded. Steps 10–11 exist so the user sees the finding list before the tree changes, and under `--post` the tree is never touched at all — a writing reconciler breaks both. If that agent type is unavailable in the harness, fall back to `general-purpose` **and** state in the prompt that the reconciler is read-only and must not modify any file, run any writing command, or stage anything.

   Run `"${CLAUDE_PLUGIN_ROOT}/scripts/tree-drift-guard.sh" snapshot "<TREE_SNAPSHOT>"` with a temp path outside the worktree before dispatch and `verify` with the same path on return. Exit 1 means drift: report it without attribution and exclude unexpected edits from fixes. Report guard errors as unverified. In the claude.ai zip, use the bundled `scripts/tree-drift-guard.sh` from the unpacked skill by absolute path.

   In read-only mode, give the reconciler the pinned capture path as its sole source of file context. Give it the full diff and every source's findings — your own, each local agent's, and every GitHub review and inline comment (with path + line; none in `--local` mode), bots and humans alike — each source relabelled to a neutral "Reviewer A", "Reviewer B", …, one label per source. **No name, login, or agent tag reaches it:** a finding graded under "Copilot" or a colleague's name is not a blind grade, and the reconciler should not know which list came from "you" or which came from codex. Keep the label → identity mapping yourself, because the recording below needs it, and tell the reconciler nothing about that recording or what it feeds.

   Ask the sub-agent to — **this list is the fallback contract, and it is a deliberate mirror of [`agents/co-review-reconciler.md`](../../agents/co-review-reconciler.md): keep the two in sync.** Every bullet in that file's "How to judge" appears here word for word, and `scripts/test_reconciler_mirror.py` fails when one does not; the two bullets only this list carries are the JSON shape, which the agent file states in its own section, and `--post` mode, which only the caller knows about. The agent file governs a `co-review-reconciler` dispatch, but the fallback never loads it, and neither does any distribution that ships this skill without the plugin's `agents/` directory (the claude.ai zips do exactly that — see [`scripts/build-claude-ai-zips.sh`](../../scripts/build-claude-ai-zips.sh)). So this copy is the only judging contract those paths get. Change a judging rule in one place and change it in the other:
   - Decide correctness against the diff and the project context you can read from the repository — conventions files, neighbouring code, existing tests.
   - Rate a finding **high** when it is clearly correct and its fix low-risk, and **medium** when it is probably correct but a judgment call. Mark it **out-of-scope** when it is over-engineered for this codebase (enterprise hardening on a personal repo) or pre-existing, **not-applicable** when it does not apply to its actual setup (worktree handling on a directly-cloned repo), and **wrong** when it is false about the code, and say why. You cannot see the caller's rules section unless the caller passed it along.
   - Return a JSON array, **one object per distinct issue**: `{file, line, issue, sources, verdict, recommended_fix, rationale}`, where `sources` lists the label of every reviewer who raised it. Duplicate findings from different reviewers are one object with several sources, not several objects.
   - A finding that recommends pinning or SHA-pinning a GitHub Action to a version/tag is **never high** unless the finding (or your own check — e.g. `gh api repos/<owner>/<repo>/releases/latest`) confirms that version is current — a reviewer endorsing a stale major version is exactly the failure mode this check exists to catch. Downgrade an unverified pin recommendation to medium and say why in the rationale.
   - **Judge the proposed fix, not only the finding.** A finding and its `recommended_fix` are two claims that fail independently: a reviewer can correctly notice something and then propose a change that breaks the code. Run the fix against the diff before rating it. When the fix would introduce a new defect, do not inherit it. If you can state a sound replacement, put that in `recommended_fix` and rate the finding **medium** at most — a fix you authored yourself has been checked by no one, and **high** applies it unasked. If you cannot, leave `recommended_fix` empty and still rate the finding **medium**, so it reaches the user as an open question rather than an edit, and say in the rationale that the observation stands but no sound fix is known. The verdict rates the observation: the fix's quality can cap a finding at **medium**, but never pushes it to **wrong**, **not-applicable** or **out-of-scope**, which stay reserved for findings that are themselves wrong, inapplicable, or out of scope. A finding whose premise is checkable is not reconciled until it has been checked: read the regex, trace the control flow, evaluate the glob. A reviewer describing code is evidence about the reviewer, not about the code. List each finding's premises yourself before judging it, and always include reachability — that the triggering condition can actually hold at the flagged site, checked by tracing callers, dispatch, and polymorphic or type resolution; a premise list the finding or the dispatch brief supplies is a floor, not the whole set, and `rationale` names each premise and how it was checked.
   - **In `--post` mode**, tell the reconciler the findings will be posted as comments on **someone else's** PR, so each `recommended_fix` should read as a concrete suggestion addressed to the author, not as an edit you're about to make.

   Worked examples of fixes that break the code they claim to repair are in [`references/judging-fixes.md`](references/judging-fixes.md).

   **Record the grades the moment the reconciler returns** (one `date +%s` as it returns is the run's `reconciled_at`) — after the tree-state comparison, before step 9 presents anything and before any fix is applied or review posted, in every mode including `--non-interactive` and `--post`. Write the run metadata (each reviewer's measured `duration_s` included, and on a routed reviewer its `route`, `requested_model` and the `model` that returned the review), the reconciler's array as returned, and the label mapping to three files, then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-record.py" --run <meta.json> --findings <recon.json> --mapping <map.json>`. **Never fatal:** a failure is a warning on section 1's reviewer line, and the review carries on. Paths, JSON shapes, and the outcome handling are in [`references/recording.md`](references/recording.md). **Then, in PR modes outside the read-only fallback, stamp the PR** with the head this run reviewed — step 3's `headRefOid`, never a head co-review's own fixes pushed later — via `scripts/co-review-stamp.py`, which edits one comment in place. Not under `--local`. **Never fatal** either; the call and its reporting are in [`references/stamping.md`](references/stamping.md). **Then, after `action=proceed` in the default disposition, set the `co-review` status on that same head** — `success` when at least two reviewers ran (yours counts) and none failed or timed out, `failure` otherwise; also never fatal, and the definitions are in [`references/status.md`](references/status.md).

   **Repo-access trial.** After recording, when step 5 ran `start`, `co-review-trial.py submit` hands the live sources and findings to grading in the background, per [`references/repo-access-trial.md`](references/repo-access-trial.md). Nothing naming the trial reaches the reconciler.

9. **Reconcile and present** to the user. Label every finding per **Comment style** above — exactly one label each: the reconciled tier's label **replaces** any prefix a reviewer agent already wrote into the finding text, so a downgraded item can't keep a stale `(blocking)`. A **wrong**, **not-applicable** or **out-of-scope** verdict puts a finding on the **Skipped** list, each with its verdict and the reconciler's reason, so the user can pull any of them back in.

   **Read [`references/output-template.md`](references/output-template.md) and fill it.** It is the template and nothing else, the way a PR template is; it owns the sections and their names, and every rule governing it is here. Read it on every run; unlike the reviewer files, this one is not conditional. **Follow its sections in the order it gives them** — that order is the point: everything already resolved comes first and the review ends on the questions, so the one part addressed to the reader is never buried mid-output. Don't reorder them, and don't drop one that came out empty — say it is empty (`➖ none`). **Use the template's symbols and nothing else**, each with the meaning the legend gives it, so every run reads the same; each verdict keeps its word beside its symbol, so a caller reading the summary never has to decode a glyph. The symbols are for the output shown to the user only — a posted GitHub review stays plain conventional-comment text. The two dispositions below change what goes in a section, never the template's shape.

   **You may have many open calls; ask one at a time. This is a rule, not a preference.** Say how many are open ("1 of 3") so the user knows the shape, then put the highest-priority one to them as a single yes/no question and wait before raising the next. Never emit a numbered list of open questions in one message: a batch of judgment calls gets answered in one reply, which loses the per-item yes/no that step 11 assumes it will get.

   **Consult on the medium items before asking the user, and ask only what the consult leaves open.** In read-only mode, report these items as deferred and skip the consult and fix prompts. A medium item is usually a technical question with a defensible answer, or a call too small to need the user at all. Run the `agent-guidance:consult` skill **once, over every medium item** except two kinds, which go to the user directly: those that are genuinely user-preference (priority, scope, whether the work is worth doing at all), and **stack-reaching** calls, whose answer later PRs build on (an interface, a name, a schema, a convention). Consult never settles a stack-reaching call, however confident it is. Consult's own rules decide the rest: its low-stakes test settles wording and taste calls without a consultant, and its step-4 table settles an agreed, confident, cheap-to-undo call. A fix applied to your own unmerged PR branch counts as cheap to undo there, so a decided item is acted on: a yes is applied in step 10 and a no is not. List each one only under **Decided without asking**, with its pick and the consultant's confidence and crux, or `low-stakes`; the Overview counts a yes among its fixes and a no among its skipped. Nothing waits on a decided item: when no calls are open, step 12 commits and pushes straight away. The user can still overturn any of them. Before the commit, step 11 handles it. After the push, undo or apply just that item with Edit, and commit and push it as a follow-up on the same branch, bracketed by step 12's `pr-fix-guard.sh` check and verify (GitHub mode). Don't `git revert` the fix commit, because it bundles every applied fix. Only the items consult hands back become **Calls for you to make**, each carrying both picks and the crux. Co-review adds one rule to consult's brief: it holds the item, the diff hunk it concerns and the files the item cites, and **never the reconciler's verdict or rationale** — a consultant that sees the grade is checking the reconciler, not the code. **Without the consult skill** (agent-guidance not installed, or a claude.ai zip), fall back to one fresh, read-only, non-`fork` subagent — `Plan`, or `general-purpose` told it must not modify any file, run any writing command, or stage anything — given the same brief and told to commit to one answer per item, at the session's model tier or higher (pin the model; a type whose default is small, like `Explore`, is no second opinion). Put each recommendation to the user as a go/no-go; without consult's confidence nothing is decided for them. **A failed consult is never fatal** — if the subagent can't be spawned or doesn't come back, note it and ask the open questions as you would have without this rule, rather than stalling the review on it. This governs the **default disposition (your PR)**, where a medium item becomes a question you have to answer. It does not apply under `--non-interactive` (step 11 already skips every medium item there; there's no question to consult on), and it does not apply in `--post` mode, where medium findings aren't asked at all — they go onto the post-candidate list and you vet them at step 10.

   **Compute the overview verdict after consult and fix planning.** Build a JSON array with each finding’s `decoration` (`blocking`, `non-blocking`, `if-minor`) and `disposition` (`fixed`, `deferred`, `posted`, `dropped`). Mark planned auto-fixes fixed, open calls and skipped blockers deferred, and dismissed findings dropped. In read-only mode defer the high+medium findings and report `0 fixes`. In post mode defer the candidates pending vetting. Before presenting, pass the array on stdin to `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-evidence.py" roll-up --stage 9` and use its JSON verdict.

   **Deriving section 2's verification tests.** These are the real-machine checks this diff needs — the ones `just check` and CI cannot cover by construction: driving the actual CLI in the actual shell, calling the real tracker API, tearing down a real worktree on the real OS. They are not unit tests; a gap in the test suite is a **finding**, not a verification test. For each item name five things: the command or action, the environment it needs (this machine / a remote host / CI / a specific OS), what a pass looks like, **who runs it** — you or the user — and **when it can run**: `pre-merge` (against the PR branch) or `post-release` (only once the change is merged, released and installed somewhere, such as a smoke test against a deployed host). An item you cannot run yourself, because it needs the user's own shell, real credentials, or a particular machine, is the user's, and must say so. Tag an item `post-release` only when no pre-merge form of it exists: the evidence record counts it apart, and the lander does not wait for it ([`references/stamping.md`](references/stamping.md#the-evidence-record)).

   **State the verification-test verdict even when the list is empty.**

   **Co-review lists; it never runs.** Offer the items you could run yourself; do not execute them in this step. The local-agent reviewers are read-only and sandboxed, and under `--post` the tree is never touched at all.

   **The template's last two sections, Next round and Repo-access appendix, are not this step's.** Next round judges the fix commit, which does not exist until step 12 — step 12 prints it with the fix commit summary, and step 13 under `--post` prints it as not applicable. The appendix is printed after both, by the paragraph after step 13. Everything else in the template is filled here.

   The disposition can reshape the sections without reordering them:
   - **`review-read-only`:** present every high and medium finding with its suggested fix and list deferred checks as described in the [chat hand-off](references/reaching-the-prs-branch.md#reviewing-without-a-handoff). The run ends here, so print the last two sections now: **Next round** as `Fix commit: not applicable — read-only review` and `Recommendation: not applicable — fixes deferred to a session in the PR checkout`, and the **Repo-access appendix** as `➖ skipped — read-only review`.
   - **`--post` mode (someone else's PR):** section 2 keeps only the skip list (wrong / not-applicable / out-of-scope) and the verification list, and the **post-candidate list moves to section 3**, because vetting it (step 10) is the call the user makes — **high + medium** findings as a single numbered list, each with `file:line`, the issue, the suggested fix, and its tier. That list is the one place the one-at-a-time rule doesn't apply: step 10 vets it as a set. The verification list is presented to the user only and is **never posted to the PR** — you cannot know the author's environment, and a verification list is not a review finding.
   - **`--non-interactive`, default disposition:** there is no one to answer, so **section 3 becomes the deferred log** — every medium finding recorded as a deferred judgment call and every verification item recorded as a deferred entry, so the `/deliver-task` caller can carry them into the PR body and the hand-off.
   - **`--post --non-interactive`:** the `--post` shape wins — **section 3 stays the post-candidate list**, because step 10 skips the vetting gate and step 11 posts that high+medium set. The verification list stays in section 2, user-facing only, and is still never posted.

   Under `--non-interactive` in either disposition, section 1's reviewer line is the run's machine-readable outcome: report each **reviewer class** (local agents, CLI reviewers, remote bots) as ✅ ran / ❌ failed / ⏱️ timed out / ➖ skipped — reason, whether the review conventions were attached to `<INPUT>` (and if not, why — see **Review conventions**), and whether the run was recorded, the PR stamped and the `co-review` status posted (steps 3 and 8), so the caller can see the coverage gaps.

**Default disposition (your PR):**

10. **Apply high-confidence fixes**, and the medium items step 9's consult decided yes, with Edit. **Except on a converged round: apply only the `(blocking)` findings, and defer every other item.** Decide convergence now, before editing. A round has converged when step 12 would recommend `no further round` from the yield alone: findings falling round over round, mostly refutations, a reviewer passing clean. A PR's first round never converges, because the rule needs an earlier co-review round on the PR: a `co-review` status on an earlier commit of the PR, or a stamp naming an earlier head. Judge the stamp from step 3's read of the PR's comments, not a fresh one: step 8 has since re-stamped it with this head. What step 12 records then follows from the case. **A first round, or any round not converged:** step 12 recommends from its usual signals. **A converged round with nothing committed:** step 12 records `no further round`. **A converged round with a committed `(blocking)` fix:** step 12 records `another round`, naming that fix, because `co-review-carry.py` refuses to carry a blocking fix and the new head has no review. Counting the deferred items, and how the carry and step 12 interact, including an item the user pulls back in, are in [`references/converged-round.md`](references/converged-round.md). Verify each applied fix:
    - Shell scripts: `bash -n`
    - Code: lint / type-check / tests if the project has them
    - Don't bundle in unrelated cleanups.
    - Apply each fix with Edit/Write. Step 12 checks the changed files before any applied claim.

11. **Wait for the user's answers** on the medium items step 9 left open; never wait on decided items alone. If the user overturns a decided item before step 12 commits, revert its step-10 fix with Edit when it was decided yes, or apply it when it was decided no. Apply the open items they say yes to. Under `--non-interactive` there is no one to answer: **skip every medium item** and record it as a deferred judgment call in the summary (the `/deliver-task` caller logs these for morning review) — never apply a medium item unattended. See **Non-interactive mode**.

12. **Commit and push the changes.** Once the fixes are applied and verified, commit them and push to the current branch's upstream:
    - **Never commit/push to the default branch.** If the current branch is the repo's default branch (`main`/`master`), stop and tell the user to move the fixes onto a feature branch first — don't auto-commit or push review fixes straight to the default branch. **Under `--non-interactive`** there is no one to tell: this is a **logged hard error that ends the run** (never a prompt), preserving the no-prompt guarantee. A correct caller (the `/deliver-task` orchestrator) always runs on a feature branch, so this shouldn't trigger.
    - **Guard against pushing into a merged PR (GitHub mode only).** A PR can merge in the window between the review starting and this push. Pushing then still "succeeds" but the fixes land on a dead branch and never reach the base — silently. Two cheap checks bracket the push, both via the shared fixture (parseable trailing `PRGUARD:` line, exit-code gated; runs unsandboxed — it calls `gh` and `git fetch`):
      - **Before committing:** `"${CLAUDE_PLUGIN_ROOT}/scripts/pr-fix-guard.sh" check --pr <n> [--repo <owner/name>]`. On `state=merged`/`state=closed` (exit 4), **do not push** — jump straight to recovery below. On `state=unknown` (exit 3, gh offline) warn and proceed; the after-check still backstops.
      - **After pushing:** `"${CLAUDE_PLUGIN_ROOT}/scripts/pr-fix-guard.sh" verify --pr <n> --commit <pushed-sha> [--base <branch>] [--remote <name>] [--repo <owner/name>]`. `verdict=landed`/`verdict=open` → done. `verdict=orphaned` (exit 5) → the merge raced the push; run recovery.
      - **Recovery:** branch from fresh base (`git fetch <remote> <base>`, `git checkout -B <fix-branch> <remote>/<base>`), cherry-pick the orphaned fix commit, push it, and open a follow-up PR referencing the merged one. Interactively, tell the user and confirm the follow-up PR title; **under `--non-interactive`, open the follow-up PR automatically and record its URL in the run summary** — never prompt.
      - Detection is by **content diff, not commit ancestry** — squash merges make the branch's commits non-ancestors of base even on a healthy merge, so an `--is-ancestor` check reports every squash as orphaned. The fixture encodes this; don't second-guess it with a hand-rolled ancestry test.
    - Before staging, after all approved fixes, use a temp path outside the worktree and run `"${CLAUDE_PLUGIN_ROOT}/scripts/tree-drift-guard.sh" snapshot "<FIX_SNAPSHOT>"`. Check its status and diff stats against the fix list. Apply or drop missing fixes and refresh the evidence. Report capture errors and withhold applied claims lacking evidence. Quote the evidence with the tree and commit SHA in the summary.
    - Stage only the files you changed as part of the review fixes — don't sweep in unrelated work that was already in the working tree.
    - Write a concise commit message describing the review fixes (e.g., `Apply co-review fixes`), summarizing the items addressed.
    - Push the current branch. If it already has an upstream (`git rev-parse --abbrev-ref --symbolic-full-name @{u}` succeeds), a plain `git push` is enough. Otherwise set one explicitly against the branch's intended remote — `git push -u <remote> HEAD`, where `<remote>` is the configured remote (default `origin`, but don't assume it: fall back to whatever `git remote` reports if `origin` isn't present).
    - If there are no committable changes (nothing was auto-fixed and the user approved nothing), skip the commit and push — but still print the **Next round** section below, with the fix commit recorded as `none — nothing was applied`.
    - Then summarize what changed, confirm the commit/push, and **fill the template's Next round section: recommend whether another round is warranted, and say why.** The fix commit is unreviewed code by construction — the reconciler is dispatched before the fixes exist and never grades a fix it wrote, so nothing in this round has looked at this round's output. The recommendation is a judgment, not a score — weigh these signals, roughly strongest first, and name the ones that decided it:
      - **A fix changed an interface or a contract** — a new or changed flag, a changed output format, a failure mode moved from skip to blocker. These carry their own new defects; a one-line doc correction does not.
      - **The reconciler authored the `recommended_fix` rather than a reviewer.** Step 8 caps those at medium because a fix you authored yourself has been checked by no one; applying one is a strong argument for another look.
      - **A fix touched code no finding was about.** Collateral edits are unreviewed by construction.
      - **Round-over-round yield.** Falling yield, findings that are mostly refutations, and findings arriving only from internal reviewers all point at convergence — and a review that has converged is a legitimate reason to recommend **against** another round. Say so plainly; "no further round" is an answer, not the absence of one.
      - **A new test was never mutation-checked.** A test written alongside a fix and never shown to fail against the unfixed code is not evidence the fix works.

      A bare yes/no is not a recommendation. Interactively, put it to the user; if they overturn a decided item at this point, undo or apply just that item with Edit and push it as a follow-up commit on the same branch, as step 9 describes; under `--non-interactive`, record it in the run summary (see **Non-interactive mode**). Never launch the next round yourself — running it is the user's call, or the orchestrator's. **Last, re-stamp the PR with the round's evidence record**: the same `co-review-stamp.py` call as step 8 (same head, same summary), plus `--evidence`. Never fatal. How each field is counted is in [`references/stamping.md`](references/stamping.md#the-evidence-record). **Then, if this step pushed a fix commit, run `scripts/co-review-carry.py`** with the round's verdict, its counts of applied `(blocking)` and behavioural fixes and of unapplied high findings, and the same evidence file. It carries the reviewed head's `success` and record to the fix commit only when the verdict is ✅ `pass`, or 🟡 `pass with suggestions` with only wording fixes applied and only deferred mediums left, nothing applied was blocking, the record says `no further round`, and the fix is the one commit on top; otherwise it refuses and writes nothing, so the new head waits for another round as before. Never fatal; the call is in [`references/status.md`](references/status.md#carrying-a-pass-to-the-fix-commit). **Finally, in the default disposition outside `--non-interactive`, run the merge lander in shadow** (`land-pr-shadow.sh <pr> --repo <owner/name>`), so the PR gets the would-land comment the graduation count reads. Never fatal; when it is skipped and how to read it are in [`references/shadow-landing.md`](references/shadow-landing.md).

**`--post` disposition (someone else's PR):**

10. **Vet before posting.** Never touch the working tree — you don't own this code. The numbered post-candidate list is section 3 of the step-9 output; let the user deselect, edit the wording of, or pull a skipped finding into the candidates. Nothing is posted until the user explicitly approves the final set. If they approve none, stop and say so — post nothing. **Under `--non-interactive`** there is no one to vet: skip this gate and treat the reconciled high+medium set as the final post set (skipped findings stay excluded), then continue to step 11 — see **Non-interactive mode**.

11. **Choose the verdict.** Mark step 10’s final comments `posted` and rejected candidates `dropped`. Pass the updated array on stdin to `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-evidence.py" roll-up --stage 11 --post`. Ask the user to confirm or flip the proposed event. Under `--non-interactive`, submit it with the high+medium set.

12. **Post one batched PR review.** Submit a single review via `gh api repos/<owner>/<name>/pulls/<n>/reviews` — `<owner>/<name>` is the repo resolved in step 2, not necessarily `cwd`'s — (use `--method POST` with `--input` reading a JSON file you write, so quoting and newlines survive):
    - `event` = the chosen verdict.
    - `body` = opens with a short summary addressed to the author: what the review found and why the verdict is what it is. **Never open it with the complexity score**: the author needs the verdict first, not a number. The report lines and the Scope line go in only when Scope is 🟡 split recommended or 🟡 too big, after the summary, as the evidence for that ask ([`references/complexity.md`](references/complexity.md#where-the-report-goes)). Then come any findings that can't be anchored to a specific diff line (e.g., "missing test for X", whole-file concerns), each keeping its conventional-comment label. The Coverage line closes the body.
    - `comments` = an array of `{path, line, body}`, one per anchored candidate. Each `body` opens with the finding's conventional-comment label (see **Comment style**). `line` is the **actual file line number on the right/new side** of the diff (not a relative diff position) — a comment on an unchanged line is rejected by the API. **Anchor-check every candidate before submitting** — a bad line rejects the whole review and posts nothing, so validate up front rather than reacting to a rejection:

      ```bash
      gh pr diff <n> --repo <owner>/<name> > "<DIFF>"
      cat "<COMMENTS>" | python3 "${CLAUDE_PLUGIN_ROOT}/scripts/diff-anchor-check.py" --diff "<DIFF>"
      ```

      `<DIFF>` and `<COMMENTS>` are fixed absolute paths (not `$TMPDIR`); write the candidate `[{path, line, body}]` array to `<COMMENTS>` before this call. The helper prints `{"anchored": [...], "unanchored": [...]}` on stdout — each entry keeps its original fields. Use `anchored` as the `comments` array above and fold every `unanchored` entry's `body` into the review's top-level `body` instead (each keeps its conventional-comment label). If the POST still fails after that split — the helper and GitHub disagree — retry once with the offending comment(s) moved to `body`.

13. **Report the result.** Print the review URL (`gh pr view <n> --repo <owner>/<name> --json url` plus the review, or the API response's `html_url` — `<owner>/<name>` is the same resolved repo from step 2, not necessarily `cwd`'s). Don't commit or push anything — you changed no files. Print the template's **Next round** section with both fields filled — `Fix commit: not applicable — --post changes no files` and `Recommendation: not applicable` — there is no fix commit to judge, and saying so is what keeps an omitted section distinguishable from a forgotten one.

**After step 12 (step 13 under `--post`): the repo-access appendix.** Print the template's last section: `➖ none — no reviewer enrolled` when step 5 skipped `start`, else the `markdown` of `co-review-trial.py appendix`, per [`references/repo-access-trial.md`](references/repo-access-trial.md). Its findings are judgment calls, never fixes (deferred under `--non-interactive`).

## Rules

- Respect AGENTS.md / CLAUDE.md instructions already loaded.
- Don't re-litigate decisions the user made earlier in the conversation.
- **A PR URL from a repo other than `cwd`'s is a stop, not a silent fallback.** Step 2 resolves and compares the repo before anything else runs; a mismatch (outside `--post`, where it's the expected case) ends the run right there with both repo names and the two ways forward, rather than letting a `gh`/local-search call quietly operate on the wrong checkout.
- **Never edit a worktree the session has not entered.** Step 3's working-directory pre-flight resolves the PR's head branch and routes on `foreign`; enter that worktree with a supported handoff, or review with a pinned capture in the current session. A run that writes to a tree it is not standing in diverges from the user's shell, editor, prompt and build with no shared signal — and on a multi-session UI it leaves the session's row reading `main` while the work happens somewhere else.
- **A cwd-reset notice ends the run.** A Bash result reporting that the working directory was reset out of the tree being written to means the run is already ghost-editing. Stop and say so; don't re-prefix the next command.
- **No "applied" claim without a tool call and a diff behind it.** Steps 10 and 12 require an Edit/Write call per fix and changed-file evidence in the summary.
- If a bot or local-agent comment is wrong for this codebase (e.g., over-engineering for a personal repo, worktree-handling on a directly-cloned repo), the reconciler should mark it `out-of-scope` or `not-applicable` — say so explicitly so the user sees why it was skipped.
- **co-review is write-only to the reviewer ledger.** It never reads `~/.claude/co-review/findings.jsonl`, in any mode, at any step — not to confirm a write, not for a "helpful" mid-run nudge about a reviewer. An agent that knows a reviewer's score grades the reviewer instead of the finding, and the ledger then confirms whatever it already believed. The recording script's own duplicate scan is the one read, and it returns nothing but its receipt. If aggregate reviewer scores are already in context when a run starts, say so in the run summary so that run's rows can be discounted.
- **The reconciler never writes, in any disposition.** It is dispatched as `co-review-reconciler`, which has no `Edit`/`Write`/`NotebookEdit`, and its own prompt forbids writing commands. A reconciler that authors a fix has both jumped the user-approval step and graded its own homework. Run the tree guard across the dispatch (step 8).
- Never auto-fix items the user has already declined in this session.
- Outside the read-only fallback, medium items go through one `agent-guidance:consult` batch before any reaches the user; what consult decides is applied or skipped and listed as decided, and only what it hands back is asked. Genuine user-preference calls (priority, scope, whether to do the work) go to the user directly. See step 9.
- Every run produces a verification-test verdict at step 9 — the real-machine checks `just check` and CI cannot cover. Co-review derives and presents that list; it never runs the items, and never posts them to a PR. An empty list is a valid verdict, but it must be stated rather than omitted.
- Every editable run in the default disposition ends with a **Next round** recommendation (step 12), whether or not anything was applied: whether another round is warranted and why, grounded in what the fixes changed. Recommending against one is a legitimate answer; a bare yes/no is not. Co-review advises — it never launches the next round itself.
- A local agent that fails to run is noted and skipped, never fatal.
- Don't re-ask the local-reviewer question once a config (including an explicit empty list) exists.
- Never silently run a custom `command:` or non-built-in agent from `.co-review.yml` — it's repo-controlled, untrusted code. Show it and confirm first.
- In `--post` mode, never edit the reviewed code — it isn't yours. The only output is the GitHub review.
- Follow steps 10–11 for approval and event selection in `--post` mode.
- `--non-interactive` never prompts and bounds every reviewer wait. It takes a documented default at each decision point, disables untrusted custom commands (unless pre-approved via `--allow-command`), applies only high-confidence fixes (medium items are logged, never applied), and reports every reviewer class as ran / timed-out / skipped. When the flag is absent, all interactive behavior is unchanged.
- **Validation fixtures / schema changes: run the validator, don't reason on paper.** When validation fixtures — or the schema/rules that validate them — are **changed in this diff**, **execute the real validator over each fixture row** instead of reasoning about which rules _should_ fire. Execution catches masked or secondary violations (e.g. a malformed UUID, or a field that trips a second rule only once the first passes) that abstract analysis misses. This is for Claude's own review pass, and only where the code is trusted **and** the checkout matches what you're reviewing:
  - **`--local` and the editable PR disposition:** run the validator in the current working tree. In GitHub mode, confirm the session checkout matches the PR head. If it does not, or this is a read-only review, list the validator as a deferred check with a coverage note.
  - **`--post` (someone else's PR):** the validator is contributor-controlled, **untrusted** code — treat it exactly like a custom `command:`. Don't run it silently: confirm with the user and run it only in an isolated environment (no credentials, no network). Under `--non-interactive`, **skip it unless pre-approved via `--allow-command`** and report the fixtures as unvalidated. Otherwise reason from the diff and flag them as unvalidated.
  - The sandboxed external reviewers are read-only and can't run commands, so closing this gap (where it's safe to close) is on Claude.
  - **A disputed claim about behavior outside the diff** (how an unchanged tool behaves, or how an earlier version behaved): don't run external validation to settle it — you'd be testing code other than what's under review. Pass the finding to the reconciler marked unverified, with no tier: its premise was not executed and must not be, though the reconciler may still check it by reading code, and may grade it `out-of-scope` when it concerns pre-existing behavior.
