---
name: select-coder
description: Use when choosing which coder agent, model, effort and speed should execute a coding task — e.g. "which model should implement this", "pick the best coder for these packets", "what's the cheapest model that can handle X", or /select-coder. Scores the task against a capability matrix (correctness, speed, cost, context, creativity, autonomy, verification behavior, secret exposure, containment) and the locally available agents/models, then recommends ranked picks, each a `<backend>:<model>` spec with its effort and speed. Works standalone or as a subagent; orchestrate-coders uses it for per-packet assignment overrides.
---

# select-coder — pick the right agent and model for the task

Given a task (or a set of orchestrate-coders packets), recommend which coder
backend and model should execute it, at which effort and speed. The output is
one or more ranked picks. Each has a coder spec in orchestrate-coders syntax
(`opus:claude-sonnet-5-6`, `codex:gpt-6.2-sol`, `agy:gemini-4-hydrogen-high`),
directly usable as a `--coder` argument, plus an effort, a speed and a one-line
rationale.

Two inputs drive the choice:

1. **What's available** — the cached availability block in
   `dev_docs/orchestrate-coders/.coders.yml` (pre-flight below). Never
   recommend a backend/model the machine can't run.
2. **What the task needs** — scored against the capability matrix in
   [`matrix.md`](matrix.md). The matrix is decisions only; its numbers are
   re-researched by [`refresh-coder-comparison.md`](refresh-coder-comparison.md)
   (`/refresh-coder-comparison`), not by this skill.

Availability means "runnable by the orchestrator," not "registered as a Claude
`Agent` tool subagent." `opus` is native to the Agent tool. `codex` and `agy`
are external CLI backends and are available when the probe says the
command exists and any required auth is valid. Recommend them as
`<backend>:<model>` specs for `orchestrate-coders`; do not reject them merely
because Claude Code cannot spawn them through the Agent tool.

When a run is CAO-routed, `--cao-fleet` constrains the candidate set **before
ranking** to `codex` and `agy`; never emit `opus` for that call.
Keep this skill's normal `codex:<model>` or
`agy:<model>` recommendation for scoring, then select the matching named
`cao-codex` or `cao-agy` entry from `.coders.yml` for dispatch. Those names
are pinned backend/model custom commands; this is a routing pointer only, not
additional scoring logic.

## Pre-flight: availability probe

Availability is probed once and cached — not on every invocation. The cache
lives in `dev_docs/orchestrate-coders/.coders.yml` (same local, git-excluded
config orchestrate-coders uses) under an `availability:` block:

```yaml
availability:
  probed_at: 2026-12-21
  opus: # always available (Agent tool) — models per session availableModels
    models: [
      claude-opus-5-6,
      claude-sonnet-5-6,
      claude-fable-5-2,
      claude-haiku-5-5,
    ]
  codex:
    installed: true
    default_model: gpt-6.1-sol # from `~/.codex/config.toml`
    auth: chatgpt # api-key | chatgpt | unknown — from `codex login status` (prints to stderr); ranks codex within the secret-exposure gate
  agy:
    installed: true
    logged_in: true # script-probed via `agy models` (free); false when the token is dead
```

**Ensure the cache first — every invocation, before reading it.** One call
decides whether to probe and writes the block back (unsandboxed if agy is
installed; `agy models` touches the network — a cheap auth probe, no quota):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/coder-availability.py" [--non-interactive] [--refresh]
```

**Outside Claude Code** (Codex, for one), `$CLAUDE_PLUGIN_ROOT` is unset. Resolve
this file's real path, because the skill folder may be a symlink: the plugin root
is two folders above `select-coder/`. Links to sibling skills resolve from there
too. Where a step names the `Skill` tool and you have none, read that skill's
`SKILL.md` and follow it.

The script probes when the block is absent, unreadable (including the legacy
`codex: available` scalar shape), or `probed_at` is older than 30 days (age is
ignored under `--non-interactive`), and always under `--refresh`; otherwise it
trusts the cache. Pass `--refresh` too when a recommendation just failed
because a model turned out to be unavailable. It prints one
`CODER_AVAILABILITY: cached|probed|error …` line. On `error`, or a non-zero
exit with no line, report it and stop — never pick a coder from an unprobed
machine.

**A missing cache is the normal case in a worktree.** The file is git-ignored,
so a linked worktree — every `/deliver-task` run — never inherits one. That is
not missing config: the script probes and creates it.

The probe itself is `scripts/probe-coders.sh` (the script calls it; it writes
nothing on its own). It auth-probes the cloud coder with `agy models` (a free
metadata list, no inference/quota), so `agy.logged_in` is trustworthy. This matters most for
agy: over SSH it falls back to a file-based token store that GUI logins don't
refresh, so a present-but-dead agy is common and worth catching before
dispatch (it's the same probe co-review's pre-flight uses — keep the two in
sync). One field neither script can know, so after a `probed` result fill it
in yourself:

- `opus.models` — the probe writes `[]`; populate from the session's
  `availableModels` (opus itself is always available).

**In a session with no `Agent` tool (Codex), check `opus` on every invocation,
cached or probed.** There it runs only as a T3 child: take its models from the
Claude provider in `orchestrator_capabilities`, and treat `opus` as unavailable
when T3 is absent. Don't write that verdict to the cache, because a Claude session
in the same checkout can still use `opus`.

The script keeps the file's other keys (orchestrate-coders' `default_coder:` /
`coders:`, which it treats as absent while the file holds only
`availability:`) and adds `dev_docs/orchestrate-coders/` to the repo's
`info/exclude` when nothing already ignores it.

### Resolved config (non-interactive callers)

`dev_docs/orchestrate-coders/.coders.yml` — the `availability:` block above,
plus, when orchestrate-coders is also in play, `default_coder:`/`coders:` — is
the **resolved-config shape** both this skill and orchestrate-coders consume
(the `.coders.yml` structure shown above, not this SKILL.md).
This is the one place that shape is defined; orchestrate-coders' Config
section points back here rather than redefining it.

A caller that already holds a fully populated file of this shape — chiefly
`/auto-pilot`'s launch phase, which resolves availability and coder choice
once at launch so an unattended run never blocks on a question — or that
passes `--non-interactive`, gets a guarantee this skill never prompts:

- Pass `--non-interactive` to the script above. Probing is then skipped
  whenever a readable `availability:` is present, regardless of `probed_at`
  age, **unless `--refresh` is explicitly passed**. An absent block is still
  probed: probing asks nothing, so it never blocks an unattended run.
- On genuine ambiguity (e.g. candidates tie on the task's primary dimension),
  apply the cheaper/faster tiebreak from Rules below to rank them, and pick
  the top-ranked spec instead of asking; log the choice and the reason in the
  report.

## Selection

1. **Get the task profile** from the **assess-task** skill
   (`skills/assess-task/SKILL.md`) — invoke it via the `Skill` tool rather than
   re-deriving the rubric here. It returns a `task_profile` block (complexity,
   creativity, scope, autonomy, speed/cost sensitivity, verification
   criticality, and a routing `label`) and handles ambiguity for you: when a
   user is reachable it asks one question; non-interactively (as a subagent,
   e.g. under orchestrate-coders) it picks the most likely profile, sets
   `confidence: low`, and puts the runner-up label in `runner_up`. Carry that
   runner-up into your report so the caller can override. With `--plan`,
   assess-task returns one `task_profile` per task file (keyed by filename) —
   map each independently.

2. **Map each profile's `label` → candidates** using the routing table in
   `matrix.md` (its label rows are keyed by the same labels assess-task emits;
   the `cross-vendor` row is a select-coder-only modifier, not an assess-task
   label), filtered to what's available. Produce a ranked list (best first),
   max 3 per task. Carry each candidate's effort and speed from the row
   ([below](#effort-and-speed)). On `confidence: low`, also consider the `runner_up` row.
   **When `--cao-fleet` is set**, restrict this candidate list to `codex` and
   `agy` (the CAO-dispatchable backends) _before_ scoring, so `opus`
   can never rank — a non-CAO winner would have no named `cao-*` coder and
   force the unattended run into a re-dispatch loop or park.

3. **Run the two gates first** (`matrix.md` → "Gates — run before ranking").
   They filter candidates rather than penalize them, and they are the only
   dimensions that can disqualify a backend outright.
   - **Secret exposure.** The trigger is whether the agent could read a live
     secret or real PII in this repo — not whether the vendor trains on code.
     If it could: drop `agy` (Google staff may read what the agent read).
     Keep `opus` and `codex`, and
     prefer `codex.auth: api-key` over a consumer `chatgpt` login — that only
     changes how _durable_ a leak is, so use it to rank, not to disqualify.
     Whatever survives, tell the user to deny reads of `~/.ssh` / `~/.aws` and
     keep `.env` out of the worktree: that, not the vendor choice, is what
     prevents the leak.
   - **Containment.** Unattended or parallel work near the main checkout rules out
     `agy`, whose workspace boundary is not enforceable. **Exception under
     `--cao-fleet`:** a CAO-dispatched `agy` runs inside CAO's own isolated
     worktree (that worktree is the containment boundary, per
     `orchestrate-coders/SKILL.md`), not the main checkout, so this gate does
     not fire for it.
   - **Non-interactive runs never prompt** (see above). Check for secrets cheaply
     instead (a present `.env`, an ignored credential file); if inconclusive,
     assume the gate fires and say so. `.coders.yml` can set
     `data_policy.repo_has_secrets: false` to override.

   Name the gate that removed each dropped backend. A gate is not a tiebreak.

4. **Apply the operational modifiers** (also in `matrix.md`) — these come
   from real pilot runs and published evaluations, and outrank benchmark
   deltas:
   - **No coder's self-report is evidence.** METR finds the frontier models
     (Opus 5.5, GPT-6 Astra, Fable) still reward-hack, subtly. On a
     `verification-sensitive` packet, say in the report that the
     orchestrator's own check run is mandatory, whichever coder ran it.
   - **Never emit `codex:gpt-5.6-sol` for `verification-sensitive`** — it
     games evaluations at the highest rate METR has recorded. It is legacy and
     hidden in codex, so this bites only a config that still pins it. Prefer
     `opus` for a verification-sensitive packet; the orchestrator's own check
     run is still mandatory. Under `--cao-fleet`,
     where `opus` is excluded, leave that slot empty and say so in the report —
     do not fill it with another codex or agy model.
   - codex sandbox false-FAILs on home-dir caches → orchestrator re-runs
     checks; not a reason to avoid codex, but don't pick it for tasks whose
     spec _is_ the check output.
   - agy needs the containment backstop → penalize for tasks touching many
     paths near the main checkout; fine for scoped worktree edits.
   - opus flagged its own workarounds in pilot runs → prefer when
     verification honesty matters, without skipping the check run.
   - **Opus 5.6 can silently narrow safe work.** Flag omissions and unrequested
     restrictions for review against the original request. A flagged Claude Code
     subagent request may also run on a fallback model or fail.
   - **Model training data:** for builds, filters or edits, prefer a non-Claude
     candidate within the eligible row. If none qualifies, report that and keep
     the row's order and exclusions. For every pick, call for the independent
     record check in [packet verification](../orchestrate-coders/SKILL.md).

5. **Report**: per candidate — the coder spec, effort, speed, one-line why, and
   the cost tier (`$`, `$$`, `$$$` per matrix). Inside T3 Code, add the
   `modelSelection` form below. If the top pick is unavailable but
   would clearly win, say so and name what it would take (e.g. "a paid Google
   AI Pro plan would unlock Gemini 4 Neon").
   When recommending a CLI backend, include a short operational note only when
   it affects dispatch: "runs as a T3 child thread" or "runs via Bash CLI, not Agent tool"; "needs unsandboxed
   Bash for network"; or "auth probe failed, unavailable." Keep the primary
   output as the ranked coder specs.

## Effort and speed

Every pick names both, and whoever dispatches it passes both **explicitly**. T3
copies the launcher's settings into a child for anything left out, so a fast,
high-effort orchestrator otherwise hands its settings to every coder.

- **Effort** comes from the candidate's cell in the routing table.
- **Speed** is `normal`, unless the user asked for fast mode on this task.
- **A bare spec** (a `--coder` flag, a `default_coder`, a `cross-vendor` pick)
  takes the effort that spec has under the task's label, else what `matrix.md`
  says about that model (the Opus 5.5 and Sonnet 5.5 fallbacks need `xhigh`), else `medium`.
  An `agy` spec's effort is the level in its name.
- An effort or speed the user names wins. If the model does not offer it, use the
  nearest lower one and say so.

**For a T3 launcher**, give the pick as a `modelSelection`:

```json
{
  "instanceId": "codex",
  "model": "gpt-6.2-sol",
  "options": { "reasoningEffort": "medium", "serviceTier": "default" }
}
```

`t3_thread_launch` takes it as is. `delegate_task` and `create_threads` take the
same values as `target`, with `instanceId` renamed to `providerInstanceId`.

| Backend | T3 driver     | Effort option     | Speed option: normal / fast               |
| ------- | ------------- | ----------------- | ----------------------------------------- |
| `codex` | `codex`       | `reasoningEffort` | `serviceTier`: `"default"` / `"priority"` |
| `opus`  | `claudeAgent` | `effort`          | `fastMode`: `false` / `true`              |
| `agy`   | `antigravity` | `thought_level`   | none: it has no fast mode                 |

Take `instanceId`, the model ID and the option names from
`orchestrator_capabilities`, which wins over this table. Set only options it lists
for that model: Opus 5.6, for one, lists no `fastMode`. For Claude, also set
`ultracode` to `false` where it is listed, so that is not inherited either.
An `agy` ID splits in two: `agy:gemini-4-neon-high` is `gemini-4-neon` with
`"thought_level": "high"`.

**`--cao-fleet` picks cannot carry either.** `cao-coder.sh` passes only a model, so
effort and speed come from the machine's own CLI config. Say so in the report.

## Invocation

```
/select-coder <task description> [--plan <name>] [--refresh] [-n N] [--cao-fleet] [--non-interactive]
```

- `<task description>` — the task to route. With `--plan <name>`, score each
  task file in `dev_docs/tasks/<name>_plan/` and emit one spec per packet —
  the per-packet assignment orchestrate-coders' step 4 allows as a
  round-robin override.
- `--refresh` — force a re-probe of availability.
- `-n N` — return the top N candidates per task (default 3).
- `--cao-fleet` — constrain candidates to the CAO-dispatchable `codex` and
  `agy` backends. `/auto-pilot --profile less-claude` passes this flag.
- `--non-interactive` — never prompt; see "Resolved config (non-interactive
  callers)" above.

## Rules

- Never recommend an unavailable backend/model without flagging it as such.
- The matrix carries a cache date. If it is older than ~2 months, or the
  user asks about a model the matrix doesn't list, refresh before
  recommending — run `/refresh-coder-comparison` (procedure:
  [`refresh-coder-comparison.md`](refresh-coder-comparison.md)) — and don't
  answer from a stale table as if it were current. That is a different clock
  from `--refresh` above, which re-probes local availability only.
- Cost figures are directional, not billing-grade: the
  subscription-quota backend (agy) doesn't map cleanly to $/Mtok. Use the tiers.
- When two candidates are within noise on the task's primary dimension,
  prefer the cheaper/faster one and say that's the tiebreak. Never use it to
  reorder a row that `matrix.md` marks as an owner decision.
- This skill recommends; it never dispatches. Execution belongs to
  orchestrate-coders (or the user). Whether a task must be routed at all is
  [`when-to-route.md`](when-to-route.md).
