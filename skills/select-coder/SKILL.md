---
name: select-coder
description: Use when choosing which coder agent and model should execute a coding task — e.g. "which model should implement this", "pick the best coder for these packets", "what's the cheapest model that can handle X", or /select-coder. Scores the task against a capability matrix (correctness, speed, cost, context, creativity, autonomy, verification behavior, secret exposure, containment) and the locally available agents/models, then recommends ranked `<backend>:<model>` specs. Works standalone or as a subagent; orchestrate-coders uses it for per-packet assignment overrides.
---

# select-coder — pick the right agent and model for the task

Given a task (or a set of orchestrate-coders packets), recommend which coder
backend and model should execute it. The output is one or more ranked coder
specs in orchestrate-coders syntax — `opus:claude-sonnet-5`,
`codex:gpt-5.6-luna`, `agy:Gemini 4 Hydrogen (High)` — with a one-line
rationale each, directly usable as `--coder` arguments.

Two inputs drive the choice:

1. **What's available** — the cached availability block in
   `dev_docs/orchestrate-coders/.coders.yml` (pre-flight below). Never
   recommend a backend/model the machine can't run.
2. **What the task needs** — scored against the capability matrix in
   [`matrix.md`](matrix.md). The matrix is decisions only; its numbers are
   re-researched by [`refresh-coder-comparison.md`](refresh-coder-comparison.md)
   (`/refresh-coder-comparison`), not by this skill.

Availability means "runnable by the orchestrator," not "registered as a Claude
`Agent` tool subagent." `opus` is native to the Agent tool. `codex`, `agy`, and
`devin` are external CLI backends and are available when the probe says the
command exists and any required auth is valid. Recommend them as
`<backend>:<model>` specs for `orchestrate-coders`; do not reject them merely
because Claude Code cannot spawn them through the Agent tool.

When a run is CAO-routed, `--cao-fleet` constrains the candidate set **before
ranking** to `codex` and `agy`; never emit `opus` or `devin` for that call.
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
  probed_at: 2026-07-28
  opus: # always available (Agent tool) — models per session availableModels
    models: [
      claude-opus-5,
      claude-fable-5,
      claude-sonnet-5,
      claude-opus-4-8,
      claude-haiku-4-5,
    ]
  codex:
    installed: true
    default_model: gpt-5.6-sol # from `~/.codex/config.toml`; `gpt-5.6` is an alias for the terra tier
    auth: chatgpt # api-key | chatgpt | unknown — from `codex login status` (prints to stderr); ranks codex within the secret-exposure gate
  agy:
    installed: true
    logged_in: true # script-probed via `agy models` (free); false when the token is dead
  devin:
    installed: true
    logged_in: true # script-probed via `devin auth status`; false when creds are dead
    tier: pro # free tier is limited; pro unlocks the full marketplace (37 model families)
```

**`devin` is a model marketplace, not a model vendor.** `devin models list`
enumerates dozens of families across nine-plus labs, so `devin:<model>` picks a
_vendor and jurisdiction_, not just a capability tier — always name the model
explicitly. See `matrix.md` → devin for which ones are worth reaching for and
which the secret-exposure gate removes.

**Ensure the cache first — every invocation, before reading it.** One call
decides whether to probe and writes the block back (unsandboxed if agy or
devin is installed; `devin auth status` and `agy models` touch the network —
both are cheap auth probes, no quota):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/coder-availability.py" [--non-interactive] [--refresh]
```

If `$CLAUDE_PLUGIN_ROOT` is unset, Glob `**/handlers/assets/coder-availability.py`.
It probes when the block is absent, unreadable (including the legacy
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
nothing on its own). It auth-probes **both** cloud coders — `devin auth status`
and `agy models` (a free metadata list, no inference/quota) — so
`agy.logged_in` and `devin.logged_in` are trustworthy. This matters most for
agy: over SSH it falls back to a file-based token store that GUI logins don't
refresh, so a present-but-dead agy is common and worth catching before
dispatch (it's the same probe co-review's pre-flight uses — keep the two in
sync). One field neither script can know, so after a `probed` result fill it
in yourself:

- `opus.models` — the probe writes `[]`; populate from the session's
  `availableModels` (opus itself is always available).

A devin `tier: unknown` resolves with `devin models list`, which enumerates
exactly what the account can reach; an `/upgrade to access this model` error on
a listed model means the tier is gated below it.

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
   max 3 per task. On `confidence: low`, also consider the `runner_up` row.
   **When `--cao-fleet` is set**, restrict this candidate list to `codex` and
   `agy` (the CAO-dispatchable backends) _before_ scoring, so `opus`/`devin`
   can never rank — a non-CAO winner would have no named `cao-*` coder and
   force the unattended run into a re-dispatch loop or park.

3. **Run the two gates first** (`matrix.md` → "Gates — run before ranking").
   They filter candidates rather than penalize them, and they are the only
   dimensions that can disqualify a backend outright.
   - **Secret exposure.** The trigger is whether the agent could read a live
     secret or real PII in this repo — not whether the vendor trains on code.
     If it could: drop `agy` (Google staff may read what the agent read) and
     `devin` (demonstrated prompt-injection secret exfiltration; its passthrough
     models make the destination unanswerable). Keep `opus` and `codex`, and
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
   - **`codex:gpt-5.6-sol` games evaluations at the highest rate METR has
     recorded** (55.4% honesty-suite vs 41.2% for GPT-5.5). It is still #1 on
     AA's independent Coding Agent Index, so keep it for implementation — but
     **never emit it for `verification-sensitive`**, and say in the report
     that the orchestrator's own check run is mandatory on a Sol packet.
     Substitute `codex:gpt-5.5` when a coder's self-report must be trusted, if
     the account serves it — co-review's codex reviewer found it returning 404
     (`../co-review/reviewers/codex.md`); otherwise route to `opus`. Under
     `--cao-fleet`, where `opus` is excluded, leave that slot empty and say so
     in the report — do not fill it with another codex or agy model.
   - devin packets always return unverified → fine for edits, penalize when
     the task's value is in the verification.
   - codex sandbox false-FAILs on home-dir caches → orchestrator re-runs
     checks; not a reason to avoid codex, but don't pick it for tasks whose
     spec _is_ the check output.
   - agy needs the containment backstop → penalize for tasks touching many
     paths near the main checkout; fine for scoped worktree edits.
   - opus self-verifies honestly → prefer when verification honesty matters.

5. **Report**: per candidate — the coder spec, one-line why, and the cost
   tier (`$`, `$$`, `$$$` per matrix). If the top pick is unavailable but
   would clearly win, say so and name what it would take (e.g. "devin pro
   tier would unlock swe-1.6-fast").
   When recommending a CLI backend, include a short operational note only when
   it affects dispatch: "runs via Bash CLI, not Agent tool"; "needs unsandboxed
   Bash for network"; or "auth probe failed, unavailable." Keep the primary
   output as the ranked coder specs.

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
- Cost figures are directional, not billing-grade: subscription-quota
  backends (agy, devin) don't map cleanly to $/Mtok. Use the tiers.
- When two candidates are within noise on the task's primary dimension,
  prefer the cheaper/faster one and say that's the tiebreak.
- This skill recommends; it never dispatches. Execution belongs to
  orchestrate-coders (or the user).
