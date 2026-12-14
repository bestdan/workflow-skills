---
name: deliver-task
description: Take ONE identified task through its full per-task delivery lifecycle — claim, implement via a routed coder worker, verify, open a PR, run co-review (non-interactive only when the run is unattended), iterate on the findings, and hand off at needs_review — then land the PR when its merge tier is auto and the repo's AGENT_LAND is on, completing the task; anything unmerged is never completed, and stays for /sweep-for-complete. Handler-dispatched (repo-pr / linear / gh-issue / jira) like the other task skills, and the per-task unit the /auto-pilot orchestrator calls. Use when the user wants one specific task driven all the way to a reviewed, hand-off-ready PR (e.g. /deliver-task <slug>), not a batch.
---

# deliver-task — one task, claimed, implemented, reviewed, handed off

One task in; a **reviewed PR handed off at `needs_review`** out.
`/deliver-task` is the per-task lifecycle primitive: the depth verb (drive _one_
task properly), as opposed to `/do-tasks`, the breadth verb (select _which_ and
_how many_). The `/auto-pilot` orchestrator calls this once per task.

**The full lifecycle:** claim → do → open PR → co-review → iterate → hand-off →
land. It ends at **hand-off** (`needs_review`, PR linked) unless an `auto`-tier
PR lands. **Unmerged work is never `done`** (the `linear-claim.md` hard rule).

## Compose, never duplicate

Every discrete step delegates to an existing, battle-tested procedure; this skill
adds only the per-task spine that strings them together. It contains **zero
restated claim logic** — the claim is the handler's own protocol, referenced, not
copied.

| Step                                            | Delegates to                                                                                    |
| ----------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Claim                                           | the handler's own claim section (see step 2) — never a bespoke claim                            |
| Route the worker                                | `select-coder` (`skills/select-coder/SKILL.md`), non-interactive                                |
| Run the worker in isolation, integrate the diff | the worktree + integrate rules in `orchestrate-coders` (`skills/orchestrate-coders/SKILL.md`)   |
| Base-freshness                                  | `"${CLAUDE_PLUGIN_ROOT}/scripts/preflight-freshness.sh"`                                        |
| Exercise the feature                            | driving the changed behavior end-to-end, inline (see step 3)                                    |
| Review the PR                                   | `/co-review`, `--non-interactive` only when unattended (`skills/co-review/SKILL.md`)            |
| Open the PR + hand off                          | the handler's own PR-link + review-state sections (see steps 4, 7) — never a bespoke transition |

## Arguments

- `<slug>` / `<identifier>` — the one task to deliver (a file slug for `repo-pr`,
  or a tracker id like `PRE-12`). Required — this skill never selects a task; it
  delivers the one named.
- `--base <branch>` — the branch the task's work branch is based on. Default
  `main`. The `/auto-pilot` orchestrator passes a parent task's frozen tip here
  for a **stacked** (dependency-chained) task, so the child builds on the parent.
- `--questions <path>` — a `QUESTIONS.md` decision log to append deferred
  judgment calls to (step 6). The `/auto-pilot` orchestrator passes its run's
  log; standalone, omit it — the calls are asked, or under `--non-interactive`
  ride out in the hand-off summary (this skill never writes run-state files).
- `--non-interactive` — no human is present: steps 5–6 run co-review that way
  and defer judgment calls. `--run-state` implies it.
- `--run-state <RUN.md>` — the auto-pilot run's durable state, passed only by
  `/auto-pilot` (standalone behavior is unchanged without it). It enables the
  reserve gate below and the less-claude profile reads at their named steps; it
  defines no run state, except the reserve gate's one atomic usage update.
- `--no-land` — skip the real lander at hand-off (`references/landing.md`);
  `/auto-pilot` passes it for a task another run task is stacked on.
- `--handler <h>` — override the §0 config read; one of `repo-pr | linear |
  gh-issue | jira`. Omit to resolve from `.task-config.yml` as today. The
  `/auto-pilot` orchestrator passes its run's effective handler (a plan source
  ⇒ `repo-pr`, per `skills/auto-pilot/references/adapters/plan.md`) so the handler is never
  mis-derived from a repo whose `.task-config.yml` default differs from the
  run's source.

## Auto-pilot reserve gate

Only when `--run-state <RUN.md>` is supplied. Obtain
`"${CLAUDE_PLUGIN_ROOT}/scripts/claude-usage.sh" --session-status` **once** at
the start of this delivery cycle and cache that cycle's successful `<percent>
<reset_epoch>`; do not re-read it at later lifecycle boundaries. Then each
Claude-consuming boundary is **one call**:

```bash
# a successful --session-status read
"${CLAUDE_PLUGIN_ROOT}/scripts/spawn-orchestrator.sh" reserve-gate \
  --run-md <RUN.md> --percent <percent> --reset-epoch <reset_epoch>
# a failed (non-zero) one
"${CLAUDE_PLUGIN_ROOT}/scripts/spawn-orchestrator.sh" reserve-gate \
  --run-md <RUN.md> --read-failed
```

That subcommand owns **both** halves of the boundary — the atomic
`usage_delta_baseline` / `usage_deltas` rewrite and the go/no-go — and its
header comment in `scripts/spawn-orchestrator.sh` is the **one home** of the
arithmetic: the floor, the 1.25 safety factor, the five-sample threshold, the
epoch-match rule and the 20-entry cap. Do not restate or hand-walk any of it.
Re-presenting the one cached reading at all four boundaries is deliberate: the
subcommand records one interval per cycle, not one per call. It reads the
persisted `reserve` as its fixed floor and never rewrites it, and the record
measures only this Claude orchestrator — never Codex/Antigravity worker usage.

Branch on the exit code and nothing else:

| exit | stdout             | do                                                                                                                                                                                                                                                                                                                                                                                             |
| ---- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`  | `verdict=proceed`  | cross the boundary.                                                                                                                                                                                                                                                                                                                                                                            |
| `1`  | `verdict=pause`    | follow auto-pilot's [`run-budget.md`](../auto-pilot/references/run-budget.md) "Near-cap → pause + relaunch past reset" checkpoint-then-exit protocol — atomically write `paused_until = reset_epoch + grace` (with `pause_observed_at` and `pause_source`) in canonical ISO-8601 form — and stop this lifecycle before the boundary. An expected auto-pilot pause, **not a delivery failure**. |
| `2`  | —                  | malformed input or an unrewritable `RUN.md`. Fail-closed: a delivery error, not a proceed.                                                                                                                                                                                                                                                                                                     |
| `3`  | `verdict=fallback` | the usage read failed, so the gate did not decide. The baseline is cleared and nothing recorded; use auto-pilot's existing conservative time/dispatch proxy for this boundary, and if that crosses its threshold take the same near-cap path. Never read this as headroom or as a sample.                                                                                                      |

Call it immediately before step 2 **Claim**, step 3 **Verify**, step 5
**Co-review**, and — in step 6 **Iterate** — every **re-verify** and every
repeated **co-review**. The usage query is predictive only; an actual 429
remains authoritatively classified by auto-pilot's `supervisor-check` /
`classify-exit` path.

## 0. Resolve the handler

Resolve it as `commands/task-config.md` → "Resolving the handler" describes,
adding `--handler <h>` when `--handler <h>` was given (it is authoritative and
skips the config):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" handler --verb execute [--handler <h>]
```

Read the `read:` files. Exit `3` or `4` → relay its stderr and stop.

**This read is provisional.** Where `.task-config.yml` is tracked, step 1's fetch
can move it — so resolve which handler file to read here, but do not carry any
**value** out of this step into the claim. Step 1 owns that rule, including the
case where the file is untracked and the fetch therefore cannot move it at all.

## 1. Fetch the base (before the claim)

The claim step (below) acquires the work branch, so the base must be fresh
**before** it runs — otherwise the branch is cut from a stale local base. Update
the local base ref **explicitly** (a bare `git fetch` may not move the local
`<base>` branch, which is the ref the freshness check reads), then check it:

```bash
git fetch origin <base>:<base>          # default <base> = main
"${CLAUDE_PLUGIN_ROOT}/scripts/preflight-freshness.sh" --ref <base>
```

Git refuses to fetch into a branch that any worktree has checked out
(`refusing to fetch into branch 'refs/heads/main' checked out at <path>`). When
`<path>` is this checkout (`git rev-parse --show-toplevel`), update it with
`git pull --ff-only origin <base>` instead, then run the same freshness check.
When `<path>` is another worktree, a pull here would move this checkout's branch,
not `<base>`: stop and report that `<base>` is checked out at `<path>` and must be
updated there.

On `stale`, stop and surface it (the work branch would start behind); on
`unknown`, warn and proceed.

**Then re-resolve the handler config from the fetched base — every value the claim
uses is read _after_ this fetch, never before it.** Where
`dev_docs/tasks/.task-config.yml` is tracked, the base that just moved can carry a
different config, and step 2 is the first consumer of its handler-specific keys.

**It refreshes the chosen handler's _keys_, not the handler.** `handler:` itself is
not re-resolved mid-delivery: an explicit `--handler` stays authoritative per
**Arguments**, and a handler flip inside this window would be incoherent anyway,
since the `<slug>`/`<identifier>` this skill was invoked with is handler-specific —
a `PRE-12` cannot be delivered by `gh-issue`. What the re-read is for is the keys
under the already-chosen handler, `gh-issue.branch_prefix` above all.

**Which source is correct has three cases, not two, so ask the helper:**

```bash
ROOT="$(git rev-parse --show-toplevel)"
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" committed --base <base> --root "$ROOT"
cat "$ROOT/dev_docs/tasks/.task-config.local.yml" 2>/dev/null   # override — always untracked
```

`ROOT` is re-assigned here on purpose: steps run as separate tool calls with no
shared shell state, so step 0's copy is not in scope, and the `2>/dev/null` on
the override would hide the miss rather than report it. If `$CLAUDE_PLUGIN_ROOT`
is unset, find the helper with **Glob** (`**/handlers/assets/task-config-resolve.py`).

Overlay the override on the committed layer (mappings merge recursively, local
leaf values win). The helper prints the committed layer on stdout
(possibly empty) and names the source it chose on stderr; **exit `4` means git
could not answer, so stop rather than overlaying a guessed layer.** The three
cases it exists to keep apart — conflate any two and the claim can lock under a
stale `branch_prefix`, so two sessions each take a different ref for the same
issue:

- **Tracked and present in `<base>`** — only the fetched revision sees the new
  value, because a fetch updates a ref and leaves the index and working tree
  alone.
- **Untracked** (`gh-issue`, `jira`, `linear`, since `/task-config` puts
  `dev_docs/tasks/` in the repo's local exclude for every handler but `repo-pr`)
  — a fetch cannot move a file git does not track, so the working tree is both
  the only and the correct source.
- **Tracked but deleted in `<base>`** — the committed layer is **empty**. This is
  the one that reads backwards: the old file is still checked out, so falling
  back to the working tree succeeds and hands back a stale `branch_prefix`.

Tracked-ness is decided by the index, never by presence in `<base>` — those are
different questions, and only the first separates the second case from the third.
The override stays a plain `cat`: it is gitignored by construction, so no
revision holds it and a fetch can never move it.

This is a script rather than three lines of shell here for the reason the
cross-prefix probe is: as markdown shell it is unlinted by the gate, and both of
this step's earlier shell forms shipped a defect that a reviewer rather than the
gate had to catch.

The key that makes this load-bearing rather than tidy is `gh-issue.branch_prefix`:
it is the claim **lock ref**, not just a branch name. A prefix read before the
fetch and used after it locks `task-<n>` where the fetched config says
`<prefix>task-<n>` — so this session and a concurrent one each acquire a ref the
other cannot see, and both conclude they won the claim. The `<branch>`-derived
pre-flight probe cannot catch it: it probes the mis-derived ref and reports the
issue free. Only the prefix-agnostic probe in `gh-issue-claim.md` → pre-flight
can, and only once the other session's ref already exists; `/doctor` Check 1c
flags the inverse case. Recovery is not free either: renaming the work branch to
the correct ref **closes** the open PR, because GitHub retargets a pull request
whose _base_ is renamed, not whose _head_ is — so a replacement PR has to be
opened. See `gh-issue-claim.md` → "Branch name".

**Known gap:** the claim's step 2 fetches again and cuts the ref at
`origin/<base>`, so the prefix and the `base_sha` can come from different
revisions. The cross-prefix probe contains it — the later session stops and
reports rather than double-claiming — and closing it properly means pinning one
SHA through the `claim-lock.md` contract, which is open as [#818](https://github.com/bestdan/workflow-skills/issues/818).

## 2. Claim (the handler's protocol, verbatim)

Run the resolved handler's **claim** section for the named task — do not restate
or reinvent it here. The claim is the loop's distributed lock, and each handler's
version has hard-won race handling that must not be forked:

- **repo-pr** → the **Claim protocol** in `repo-pr-execute.md` (pre-claim check →
  acquire the work branch + flip `status: ready → in_progress` → open the draft
  `task-claim` PR that names the slug → reconcile). The lock is that draft PR, not
  the branch name.
- **linear** → "Pre-flight: is work already in flight?" then "Claim the issue" in
  `linear-claim.md` (the token-comment election with the live-window + state-backed
  eligibility filters).
- **gh-issue** → "Claim the issue" in `gh-issue-claim.md` (acquire the atomic
  `<branch_prefix>task-<n>` ref lock per `${CLAUDE_PLUGIN_ROOT}/commands/handlers/claim-lock.md`, then write
  the assignee + label board marker). The lock is the ref **creation**, not the
  assignee; a 422 is a lost race, and a create blocked by a branch-pinned environment
  degrades to the comment-token election with an explicit note.
- **jira** → "Claim the issue" in `jira-claim.md` (re-read the assignee: empty, or this
  caller on a named key, proceeds; anyone else is a race; then self-assign, confirm, and transition to
  In Progress). The claim is the assignee, not a ref — a leftover `task/<KEY>` branch is
  reported as stale with a fix, never as a lost claim.

**`--base`:** when the handler acquires or creates the work branch (jira creates it
in "Branch + execute", after the claim), base it on
`--base` (default `main`) instead of the handler's default base — step 1 has
already fetched it, so the branch starts from its current tip. Everything else in
the claim section is unchanged.

If the claim reports the task already claimed / in flight / blocked, **stop** and
report it — never double-claim. Report it as a **claim refusal**, as
`claim refused: <the handler's reason>`: that line is what `/auto-pilot` keys
off to record the task `skipped` rather than leave it `pending` for reselection
(`skills/auto-pilot/references/run-state.md` "Task lifecycle phases"). A refusal
holds no claim, so there is nothing to bail. A WIP-limit decline
(`WIP limit <n> reached …`) is **not** a claim refusal — step 2 never runs a
handler's pre-claim WIP gate, and the cap is not about this task — so never
report one as `claim refused:`.

## 3. Do (implement + verify)

Start with the base fetched (step 1), the claim held, and the work branch checked out.
Under `--run-state` the branch is in its own worktree (never the run worktree), placed by
`scripts/task-worktree.sh`, entered for steps 3–6 once the `--run-state` and `--questions`
paths are absolute, and left with `ExitWorktree` (`keep`) when the task ends: [`references/task-worktree.md`](references/task-worktree.md).

1. **Route the worker.** Read the task's **content** first — the card body
   (`repo-pr`) or the issue description (tracker) — and pass _that_ (not the bare
   slug/id, which carries no signal) to `select-coder --non-interactive` (via the
   `Skill` tool) to pick the coder backend/model. The non-interactive path never
   prompts. A worktree has no `.coders.yml` (git-ignored); select-coder probes
   and writes it. Route mechanical work cheap, judgment-heavy work strong. If
   the same `--run-state` says `run_profile: less-claude`, invoke
   `select-coder --cao-fleet --non-interactive`, then map its `codex:*` result
   to the recorded `cao-codex` or its `agy:*` result to `cao-agy`; set
   `orchestrate-coders`' `default_coder` to that named entry for this dispatch.
   Do not substitute a model placeholder: the named CAO command pins it. A
   result outside the recorded mapping is a fail-closed delivery error.
2. **Dispatch in isolation, then integrate.** Dispatch the implementation to the
   chosen coder **in its own git worktree on its own branch**, per the
   `orchestrate-coders` dispatch + integrate rules — the worker never edits this
   session's checkout. The orchestrating session then **owns the task branch**:
   read the worker's diff, integrate it onto the task branch, and **clean up the
   worker worktree**.
3. **Diff judgment, then verify.** For an auto-pilot invocation, run the one
   `reserve-gate` call immediately before this diff-judgment / verify
   boundary. After
   integration and before the shell check, inspect the worker diff against the
   task packet and evidence. By default the
   orchestrator keeps its existing judgment. If the same `--run-state` says
   `diff_judgment_tier: sonnet`, the orchestrator **must spawn the judgment
   subagent with `model: sonnet`** and give it only the packet, changed-file
   summary/diff, and this bounded checklist: task scope satisfied; no unrelated
   changes; stated acceptance criteria addressed; verification plan is adequate.
   Require exactly `accept`, `iterate`, or `escalate` plus short evidence.
   `accept` proceeds to verify; `iterate` returns bounded feedback to the
   worker; only `escalate` / park decisions return to the Opus orchestrator.
   This is the model-override hook; never merely record the tier without
   spawning the Sonnet judgment subagent. Run the project's named check command — the caller/config names it;
   else detect it (a `just check` recipe, an executable `scripts/check.sh` /
   `scripts/check.py`, or `dli check` — locate the actual file before running it,
   don't shell-glob `scripts/check.*`) — **and exercise the feature itself**:
   drive the changed behavior end-to-end, not just the tests. Capture
   **observable evidence**: the check output,
   and any screenshots / command output / artifact paths. Record those paths —
   step 4 puts them in the PR body.

   **Under a jailed `/auto-pilot` run, verify goes through the un-jailed verify
   broker.** A `sandbox-exec`-jailed orchestrator can't run `bash scripts/check.sh`
   directly — the harnesses execve-deny (`bad interpreter`, exit 126) and children
   inherit the jail — so when the run installed a verify broker
   (`"${CLAUDE_PLUGIN_ROOT}/scripts/spawn-orchestrator.sh" write-verify-broker`,
   [`launch-runtime.md`](../auto-pilot/references/launch-runtime.md) §5), verify is:
   drop a request (`verify-request --worktree <task worktree> --cmd-hash <hash of
   the pinned verify_command>`), then block on `verify-await` and gate on the
   broker's result — the authoritative check. The in-jail content gates (`dprint`,
   `validate.py`, `bash -n`) are a fast pre-check, not the definition of done. The
   broker runs a **pinned** command only, in a worktree **confined to the run
   root** — never a command this step composes. Also, **inside the jail invoke any
   coder with its own sandbox disabled** (e.g. codex without `--sandbox
   workspace-write`): the outer jail is strictly stronger and a nested
   `sandbox-exec` can't even apply.

Definition of done for the work (from the design's anti-superficiality rule):
fewer tasks genuinely finished beats all tasks superficially touched; you
exercised the feature itself, not just its tests.

## 4. Open the PR

Open the PR for the task branch, targeting **`--base`** (default `main`) — a
stacked/chained task must point at its parent's branch, not the repo default, or
its diff shows the parent's changes too.

Open **every** PR as a draft. A draft keeps CI and ready-only review bots out of
the iteration loop. Step 7 makes a reviewed PR ready at the hand-off boundary,
then writes the handler's review state. Detect write access there with `gh repo
view --json viewerPermission`: only `ADMIN`, `MAINTAIN`, and `WRITE` may mark a
PR ready. If the read fails, treat it as no write access.

- On **repo-pr**, this is the claim PR. Keep its `task-claim` label while the
  task runs. At hand-off, fill its body, mark it ready, then relabel it
  `task-loop` — per `repo-pr-execute.md`; **do not open a second PR**. On
  **linear/gh-issue/jira**, open a draft PR with the handler's title and link
  conventions (for example, `fix(scope): … [PRE-12]` plus the linked issue).
  The title grammar is the `agent-guidance` plugin's `portable.md` (`Git:`
  bullet), not this file.
- **PR body:** step 3's evidence (check output, screenshots, artifact paths),
  **how-to-evaluate steps** for any human-judgment item, and, where a merge
  policy exists, the **decision brief** ([`references/decision-brief.md`](references/decision-brief.md)).
- **Temp files** (the PR body, review inputs, payloads) go in the task-scoped directory `"${CLAUDE_PLUGIN_ROOT}/scripts/work-tmp.sh"` prints, never a bare name in `/tmp/claude/` or `$TMPDIR`.
- **After every PR body write** (`gh pr create`, `gh pr edit --body-file`, in any step), run `"${CLAUDE_PLUGIN_ROOT}/scripts/pr-closing-check.sh" --pr <n> --repo <owner/name>`, with `--expect <n>` (the issue number) on gh-issue; other handlers pass no `--expect`, so the PR must close nothing. A pass takes about 25s, while GitHub's closing set settles.
  Exit 1 means the body is crossed or closes a stray issue: fix the body and re-run before going on. Exit 4 (PR unreadable) is no verdict, never a pass: re-run, and report it if it persists. Exit 2 is a bad call: fix the arguments.
- If the repo's review bots won't run on a **draft** PR, record
  `bot review skipped (draft)` rather than waiting — step 5 falls back to the
  reviewers that can run. Do not request that bot after marking the PR ready
  unless the repository requires the bot's approval.
- On **repo-pr**, re-check the task's dependents before step 5:
  [`references/recheck-dependents.md`](references/recheck-dependents.md).

## 5. Co-review

For an auto-pilot invocation, run the one `reserve-gate` call immediately
before this co-review boundary. Read `co_review_mode` from the same `--run-state` at this
step. `off` means **skip `/co-review` entirely** and record `co-review skipped (profile)` in the hand-off summary. `cheap-single` means run `/co-review
--non-interactive --reviewer-set cheap-single`; `default` runs `/co-review --non-interactive`. With no `--run-state`, the flag follows **Pass `--non-interactive` only when unattended** below. Its never-prompt guarantee and bounded per-class timeouts make it safe in an unattended run. **Record which reviewer classes ran / timed-out / skipped** — that
line goes into the hand-off summary (step 7). If `/co-review` can't run **at all**
(every reviewer unavailable, MCP/auth failure, or a pre-flight hard error that
ends the run before any reviewer is dispatched), don't **Bail** (don't release
the task back to the backlog): the work stays in flight. What happens next
depends on who is waiting:

- **Under `--run-state`: park, don't hand off.** Zero reviewer classes ran, so
  `needs_review` would tell the reader the PR was reviewed when it
  wasn't. Set the task's phase to `parked` and flag it for a human through the
  adapter's `flag_for_human` contract
  ([`../auto-pilot/references/adapters.md`](../auto-pilot/references/adapters.md)
  "`flag_for_human`: the shared park contract"), with the reason
  `co-review unavailable: <why>`. Skip step 7: on gh-issue, the draft PR stays a
  draft and the issue stays `status:3_started`. Each such task parks rather than
  handing off unreviewed, and a run where co-review broke everywhere raises the
  park-storm alarm.
- **Otherwise** (standalone, with no `--run-state`): the work is already
  verified, so note `co-review unavailable` and proceed to hand-off.

**Pass `--non-interactive` only when unattended** (`--run-state`, or the caller
passed `--non-interactive`); otherwise call plain `/co-review`, so medium findings
and the Next round recommendation reach the user as questions. An answered
`AskUserQuestion` (e.g. the held-issue override) makes the run attended, per
`${CLAUDE_PLUGIN_ROOT}/commands/handlers/attendedness.md`. The choice holds for
this delivery only; it records nothing about whether the user is present later.

This plugin grants co-review's own scripts when run as the `/deliver-task` command;
`bypassPermissions` skips the check. Via the Skill tool in `default` mode, with no allow rule or sandbox
auto-allow, each script is denied silently under `claude -p` (measured) and should
prompt interactively (not measured). Why: [`../co-review/references/permissions.md`](../co-review/references/permissions.md#plugin-scripts).

## 6. Iterate (bounded)

Each iteration is a full round: apply co-review's **high-confidence** fixes,
then, for an auto-pilot invocation, run the one `reserve-gate` call
immediately before the **re-verify** (step 3's check), re-push, and run it
again immediately before every repeated **co-review** when re-running `/co-review` (with
`--non-interactive` on the step 5 rule) on the updated PR to gather fresh findings. **Judgment calls** (medium findings)
are never applied silently:

- **unattended, `--questions` passed**: append each to that caller-provided
  decision log (the `/auto-pilot` orchestrator's `QUESTIONS.md`);
- **unattended, no `--questions`**: carry them in the hand-off summary — this
  skill never writes run-state files itself;
- **attended**: ask the user (plain `/co-review` already does) — never defer.

**Co-review's Next round recommendation rides the same path.** After the last
round of an unattended run, append it to `--questions <path>` as one more entry — the question is
whether to run another co-review round on this PR, the options are
`another round` | `no further round`, the call is deferred to the human, and
the reasoning is co-review's stated reason verbatim. The hand-off summary
(step 7) is never written to run state, and `REPORT.md` is rebuilt from
`RUN.md` and `QUESTIONS.md` alone, so this entry is what puts the
recommendation in front of the reader; without it the recommendation
exists only in transient command output. Unattended without `--questions`, it
rides in the hand-off summary like the judgment calls above; attended, ask it.

**Verification tests come back with the findings.** Co-review's step 9 hands
over a list of real-machine checks, each naming the environment it needs and
who runs it. Run the `pre-merge` items marked as yours once, against the final branch tip
— after the last round that changes it, or straight after step 5 when no round
does — and record what each produced; leave the user's items unrun, since you
are not the human they need.
Then refresh the PR body's **how-to-evaluate steps** slot (step 4) with the
results and the still-unrun items: that body was written before this list
existed, so it does not yet describe them. Unrun items ride out in the hand-off
summary (step 7).

**Cross-cutting or round-bound deferrals also get filed.** When `--questions`
is passed (running under `/auto-pilot`) and a deferred finding is
**cross-cutting** — its faithful fix would touch a file outside this task's
`related_files`, or change a spec/section another consumer cites — or is
**still deferred after the second iterate round**, also file it as a tracked
follow-up via `/add-task` tagged `auto-pilot`, and record the created task id
in the `QUESTIONS.md` entry. Dedupe within the run (one follow-up per
underlying finding/spec) and respect the run's cap on auto-filed follow-ups;
excess and any `/add-task` failure go to `REPORT.md`'s **Follow-ups** section
instead — never fatal, the run continues. Full rule and the cap value live in
[`../auto-pilot/references/run-state.md`](../auto-pilot/references/run-state.md)
"`REPORT.md`". Without `--questions`, skip this — findings are asked (attended)
or ride out in the hand-off summary (unattended), as above.

**Hard bound: 2 rounds** (two review→fix passes total), plus at most one round
for unreviewed guard or hook code
([`references/final-head.md`](references/final-head.md)). Stop early when a
round surfaces no new high-confidence fixes; after the last round, record any
remaining findings and proceed — don't loop.

## 7. Hand off (and freeze)

- **Check the last round's completion before hand-off.** When a round
  started, require its successful [coverage result](../co-review/references/recording.md#reviewer-completion).
  An outstanding or failed result keeps the PR draft and task started.
  Report the reason and, under `--run-state`, park using step 5's adapter.
  Honor step 5's explicit profile skips and pre-dispatch unavailable paths.
- **Check the final head** with `scripts/final-head-check.py`: a fix
  pushed after the last round sits on a head no reviewer saw, and the hand-off
  leads with `final head not reviewed: <sha>` as a merge blocker
  ([`references/final-head.md`](references/final-head.md)).
- **Publish, then write the review signal.** The handler owns this whole
  transition. Run its hand-off section, which marks the reviewed PR ready
  exactly once, then writes its review signal. On gh-issue, the signal is
  `status:4_needs_review`; on repo-pr, it is the ready `task-loop` label; on
  Linear and Jira, it is their review state. This order makes a crash
  repairable: a ready PR with stale tracker state can advance, but a tracker
  review state on a draft PR is false. Each state write is idempotent, because
  a ready-for-review hook can race the explicit write.

  If readiness cannot be established, do not write `needs_review`. A standalone
  delivery reports a pending human hand-off and leaves the PR draft. Under
  `--run-state`, call `flag_for_human`, keep the tracker at `started`, and park
  the task. **Never `done`/`completed`** here — completion is merge-verified (the
  `linear-claim.md` **hard rule**): by the landing bullet below when the lander
  merges, else by `/sweep-for-complete`. A successful hand-off is this skill's
  terminal state unless the PR lands.
- **Landing**, never fatal: [`references/landing.md`](references/landing.md) — a
  shadow verdict, then the real lander (`auto` tier, `AGENT_LAND` on).
- **Hand-off summary** (structured — for a human, or the `/auto-pilot`
  report). It ends on what the human must act on, because the end is what a
  terminal leaves on screen. In order:
  1. **Verdict line** — task id, PR URL, the tracker state set (if any),
     `final head not reviewed: <sha>` when the check said so, and how many
     items wait in the closing section (or "nothing needs you").
  2. **What changed** — a few lines, by behavior, not by file.
  3. **Review and evidence** — reviewer classes that ran, what the rounds
     applied, evidence paths, and both of the lander's `LAND:` lines.
  4. **Process notes** — deviations from the normal flow, worktree left in
     place. Omit when empty.
  5. **For you**, always last, numbered, highest impact first: outstanding
     findings (the deferred judgment calls), `pre-merge` verification tests left
     unrun, `post-release` checks to run once it ships (these never hold the PR),
     an acceptance criterion not met, and the last round's **Next round**
     verdict and reason, verbatim — the human decides whether to run it. Each
     item carries its options and their cost, so the human can answer in
     place. Omit the section when it is empty.
- **Freeze rule:** once a task hands off, its PR is **frozen for the rest of a
  run** — late-arriving findings (e.g. a bot review that lands after co-review's
  timeout) are **logged, never applied**. This keeps a stacked child's base
  stable: a parent another task chains onto never moves post-hand-off. Within a
  single `/deliver-task`, step 6 is therefore the only place fixes land; across a
  run, the `/auto-pilot` orchestrator enforces the freeze.

## Bail

If the work can't be completed at any step, use the handler's own **bail** path
(repo-pr: relabel the claim PR `task-blocked`; linear/gh-issue/jira: the
release/bail in their claim files) rather than leaving a half-claim behind.
On repo-pr, if step 4's re-check removed the task file, restore it first
([`references/recheck-dependents.md`](references/recheck-dependents.md)).
