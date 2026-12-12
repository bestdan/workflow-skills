---
created: 2026-12-07
status: proposed
---

# Route every agent to the cheapest model that does its job, without a person choosing

Model choice is left to the default, and the default is the most expensive
model. Sessions start on whatever model the last session used, every subagent
inherits it, and the guidance asking agents to pick a cheaper tier is mostly
ignored. This design moves the choice out of prose and into the harness, in
five layers. Each layer is stated as a generic requirement so other harnesses
can bind it; Claude Code is the first binding, and other harnesses are not yet
checked:

1. **Cheap default.** A static setting starts every interactive session on the
   mid tier; headless runs are pinned by layer 4. No person picks a model at
   launch.
2. **Escalation by delegation.** Work that needs deep reasoning goes to named
   subagents that pin the strong tier. Plan mode is the one other route.
3. **Spawn-time router.** A hook sets every spawned subagent's model from a
   tier table; forks follow their parent. Under the mod, an agent's own
   choice can lower a fresh spawn's tier, never raise it. Without the mod, a
   fallback gives part of the effect; layer 3 lists its gaps.
4. **Pinned headless runs.** Unattended orchestrators name a model for each
   role.
5. **Measurement.** A weekly report shows the token share on each model and
   where the strong tier was spent.

The largest saving is expected from layers 1 and 4: last week one unattended
run was about a quarter of all usage, and its orchestrator, plus every subagent
that named no model of its own, ran on the strong default.

## What is true today

- **Usage.** One week (Nov 30 to Dec 6, 2026) was 137 sessions and about 2.5B
  tokens. Weighted by list price, 53% of usage went to agent workflow tooling,
  and about half of that share was one unattended auto-pilot run.
- **Inheritance amplifies the default.** The owner's user settings (dotfiles'
  `agents/settings.json`) set `"model": null` and `"effortLevel": "medium"`,
  and no `*_MODEL` variable. Nothing in this plugin names a model either,
  except where noted below. Subagents,
  workflow agents and forks with no model of their own inherit the session's,
  so one unset value prices every agent in the tree.
- **An agent cannot change its own model.** Switching the main loop takes
  `/model`, which only a person runs. Guidance can only shape delegation. The
  main loop likely carries most tokens, but that split is not measured: the
  usage report counts subagents toward the session that started them.
- **Delegation has a real cost, so agents avoid it.** A subagent starts cold
  and re-reads context the parent already holds. Agents decline on those
  grounds ("I don't want to swap contexts"), and the cost section below shows
  that for same-tier delegation they are often right.
- **Headless runs pin nothing.** `scripts/spawn-orchestrator.sh` launches
  `claude -p` with no `--model`. Only some roles name one:
  `skills/deliver-task/SKILL.md` starts its diff-judgment subagent on `sonnet`
  when run state sets `diff_judgment_tier: sonnet`, which only the
  `less-claude` profile does.
- **The existing guidance is prose.** agent-guidance's `portable.md` and
  `portable-claude.md` ask for a cheaper tier on delegated work. The `consult`
  skill is the one place a tier is chosen by rule: it passes the next tier up
  from its caller.

### Mechanisms Claude Code offers

When several sources set a subagent's model, Claude Code takes the first of: a
mod's `agent.spawn` choice, the Agent call's `model` parameter, the agent
definition's `model` field, `CLAUDE_CODE_SUBAGENT_MODEL`, and the parent's
model.

| Mechanism                                 | Controls                                      | Limit                                                                                                                                                         |
| ----------------------------------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `model` setting                           | Starting model of every session               | A default; a person can still `/model`                                                                                                                        |
| `opusplan`                                | Opus in plan mode, Sonnet otherwise           | Covers planning only; each toggle is a model switch                                                                                                           |
| `claude -p --model`                       | Model of a headless run                       | Has to be set at every launch site                                                                                                                            |
| Agent `model` frontmatter                 | Model of a named agent                        | The Agent call's `model` parameter overrides it                                                                                                               |
| Mod `agent.spawn` hook                    | Model of every subagent and teammate at spawn | Resumed subagents need v2.1.299; forks follow their parent                                                                                                    |
| `CLAUDE_CODE_SUBAGENT_MODEL` + `_FORCE=1` | One model for every subagent (v2.1.257)       | Blunt: also overrides agents that need Opus                                                                                                                   |
| `PreToolUse` on `Agent`                   | Allow or deny a spawn                         | `updatedInput` rewrites of `model` were reported ignored ([anthropics/claude-code#44412](https://github.com/anthropics/claude-code/issues/44412), now closed) |
| `PreModelSwitch` hook                     | `/model`, picker, `/config`, SDK `set_model`  | v2.1.251; not skill `model` switches or switches Claude Code makes itself                                                                                     |
| Skill `model` frontmatter                 | Model for a `/skill` turn                     | Only when a person types `/name`, or with `context: fork`                                                                                                     |
| Workflow `agent(…, {model})`              | Model per workflow stage                      | The script author sets it                                                                                                                                     |
| Managed `availableModels`, `deniedModels` | Which models any surface may use              | Admin-only                                                                                                                                                    |

Sources: [model configuration](https://code.claude.com/docs/en/model-config),
[subagents](https://code.claude.com/docs/en/sub-agents),
[mods reference](https://code.claude.com/docs/en/plugins/mods/reference),
[hooks](https://code.claude.com/docs/en/hooks),
[skills](https://code.claude.com/docs/en/skills),
[prompt caching in Claude Code](https://code.claude.com/docs/en/prompt-caching).

## Proposal

The design is "cheap orchestrator, strong specialists". The main loop runs on
the mid tier. The strong tier is reached by delegating to a small allowlist of
named agents, or by the main loop entering plan mode under `opusplan`. A router
enforces every spawned subagent's tier at spawn time, except forks, which
follow their parent.

### The generic core and its bindings

The policy is agent-agnostic; only the mechanisms that enforce it belong to one
harness. The tier table names tiers (strong, mid, cheap) and maps them to each
vendor's models in one place.

| Layer                   | Generic requirement                                 | Claude Code binding                                                                                                       |
| ----------------------- | --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| 1. Cheap default        | A config value sets the main loop's starting model  | `model` setting, `opusplan`                                                                                               |
| 2. Escalation           | Named subagents pin their own model                 | Agent `model` frontmatter                                                                                                 |
| 3. Spawn-time router    | A hook sees each spawn and can set or cap its model | Mod `agent.spawn`; partial fallback: `CLAUDE_CODE_SUBAGENT_MODEL=sonnet` plus a `PreToolUse` deny of off-allowlist `opus` |
| 4. Pinned headless runs | A launch flag sets an unattended run's model        | `claude -p --model`                                                                                                       |
| 5. Measurement          | Usage records tokens by model and by agent          | Weekly usage report, router log; `/tasks` for spot checks only                                                            |

Which of these capabilities Codex and neon expose is not yet checked. A harness
without a spawn hook loses layer 3's enforcement unless it has an equivalent.

### Where each piece lives

Most of the design ships in this plugin, so every install gets it:

- **This plugin:** four of the five escalation agents (`agent-guidance:consultant`
  lives in agent-guidance and needs no change), the router (as an `agent.spawn` mod
  if this plugin can carry one, otherwise the `PreToolUse` fallback) and its
  tier table, the headless pin in `scripts/spawn-orchestrator.sh`, and the
  router log.
- **Outside this repo:** the weekly usage report that layer 5 extends. Which
  tool produces it is not named here; phase 1 needs it named.
- **agent-guidance:** the "escalate when X" guidance that replaces the
  cheaper-tier prose. The generic triggers go in `portable.md`; the
  Claude Code bindings (the `workflow-skills:*` agent names and the `opusplan`
  rule) go in `portable-claude.md`.
- **User settings:** the main loop's default model and effort. A plugin is not
  known to be able to set these, so this repo documents the recommended values
  and each user sets them; the owner's go in dotfiles' `agents/settings.json`.

### Layer 1: a cheap default for every session

- User settings set `"model": "opusplan"`: interactive sessions run on Sonnet
  and switch to Opus in plan mode. Agents can enter plan mode themselves, so
  this needs no person.
- Headless launchers set `sonnet` explicitly (layer 4).
- `effortLevel` stays `medium`. A role that needs more sets `effort` in its own
  agent definition.

### Layer 2: escalation by delegation

| Agent                                                                           | Escalate when                                                                                                                           |
| ------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `workflow-skills:deep-reasoner` (new)                                           | A hard-to-undo design choice; a bug that survived two fix attempts; a plan of more than about 3 tasks, but only while `opusplan` is off |
| `workflow-skills:verifier` (new)                                                | Final review of a change touching auth, money, data deletion or concurrency                                                             |
| `agent-guidance:consultant` (exists)                                            | A second opinion before asking the user; `consult` passes the next tier up                                                              |
| `workflow-skills:co-review-reconciler`, `workflow-skills:fact-reviewer` (exist) | Always: co-review judging findings, or a fact review auditing a finished analysis                                                       |

The two existing workflow-skills agents, `co-review-reconciler` and
`fact-reviewer`, change their frontmatter from `model: inherit` to
`model: opus`. `agent-guidance:consultant` names no model of its own: `consult`
passes one per call. All five agents form the strong-tier allowlist.

The guidance changes from "please use a cheaper model", which asks an agent to
give up quality, to "escalate when X", which asks it to gain quality. An
escalation brief carries file paths, the question and what was ruled out, never
a transcript, so the cold start costs a few thousand tokens rather than the
parent's whole context. The guidance stops asking for same-tier delegation.

### Layer 3: a spawn-time router

A mod's `agent.spawn` hook picks each subagent's model from the tier table and
logs the decision:

| Tier   | Agent types                                                                             |
| ------ | --------------------------------------------------------------------------------------- |
| Haiku  | `Explore`, `web-fetch`, `claude-code-guide`, `statusline-setup`, other retrieval agents |
| Sonnet | `general-purpose`, `Plan`, coder workers, any type not listed                           |
| Opus   | The layer 2 allowlist only, matched on the full plugin-scoped agent type                |

1. A listed type never runs above its tier: the router uses the cheaper of the
   requested tier and the table tier. The requested tier is the Agent call's
   `model`, else the agent definition's explicit `model` other than
   `inherit`. When neither names one, a fresh spawn gets the table tier, not
   the parent's model.
2. An Opus request on a type outside the allowlist runs at its table tier
   (Sonnet for unlisted types), and the log records the request.
3. Resumed subagents keep their model. Forks follow their parent, which is
   Sonnet outside plan mode; a fork started in plan mode runs on Opus. This
   is an accepted gap: the router cannot cap a fork.

Without mods, a fallback gives part of the effect: `CLAUDE_CODE_SUBAGENT_MODEL=sonnet`
without `_FORCE`, `model` frontmatter on the plugin agents, and a `PreToolUse`
hook that denies an `Agent` call asking for `opus` outside the allowlist,
naming the allowed escalation agents in its reason. It keeps the Sonnet tier
for agents that name no model, except for another plugin's agent whose own
frontmatter names `opus` (a definition outranks the variable, and the deny sees
only the call's `model`) and possibly built-in `Plan` (below).
It also loses most of the Haiku tier. Built-in agents have no frontmatter to
edit, and the variable alone is reported to leave `Explore` and `Plan` on the
parent's model, which holds only if their built-in definitions set their own
`model`; that is not verified. If it holds, `Plan` runs on Opus while
`opusplan` is in plan mode. Only a user-level agent of the same name set to
Haiku moves a built-in, and it replaces the built-in's prompt too.

### Layer 4: pinned headless runs

- The unattended orchestrator passes `--model sonnet` and writes `model` into
  the ephemeral `--settings` JSON it already builds. The flag wins; the
  settings value is a backstop for any relaunch path that drops the flag.
- Each role in the delivery loop names a model: orchestrator and coders on
  Sonnet, verification of changes touching auth, money, data deletion or
  concurrency on Opus through `verifier`, retrieval on Haiku through the
  router.
- Skills used in headless runs must not set a `model`: nothing gates a skill's
  `model` frontmatter. No `PreModelSwitch` hook is shipped, because the
  launcher has no channel (SDK control input, Remote Control) through which a
  switch it covers could arrive.

### Layer 5: measurement

- The weekly usage report adds three views: token share by model, main-loop
  versus subagent tokens, and strong-tier tokens by agent type and calling
  agent. The router's log feeds the third. A breakdown by escalation reason
  waits for a convention by which a spawn carries its reason. The third view
  needs subagent token records keyed to the router log's spawn entries, since
  the report today counts subagent tokens toward the parent session; the
  `PreToolUse` fallback must log spawns too.
- Two cache metrics: hit rate per model (cache reads ÷ all input tokens), and
  Opus cache writes caused by plan-mode toggles.
- `/tasks` shows each running subagent's model, enough for spot checks.

### Rollout

Each phase runs for a week before the next starts; phase 4 takes two, one
log-only and one enforcing. Rolling back any phase is one setting, one mod
uninstall, or one revert per affected repository.

1. **Baseline.** Name the tool that produces the weekly report and add the
   by-model view and the main-loop versus subagent split; then re-run it for
   the baseline week.
2. **Defaults and headless pinning.** `"model": "opusplan"` in user settings
   (for the owner, a dotfiles PR); `--model sonnet` in the orchestrator launch. Check:
   a new session's `/model` shows the default, and an orchestrator dry run logs
   Sonnet.
3. **Escalation agents.** Add `deep-reasoner` and `verifier`; change
   `co-review-reconciler` and `fact-reviewer` frontmatter from `model: inherit`
   to `model: opus`; rewrite the cheaper-tier guidance as escalation triggers. Check: in a seeded task with a
   planted hard bug, the main loop escalates after two failed fixes.
4. **Router.** Ship the router log-only for a week, then enforce. Whether it
   ships as a mod or as the fallback depends on the packaging check under Not
   decided here, which has to be settled before this phase.
   Check, as a mod: `/tasks` shows the table's tier per type, and the log
   shows downgraded Opus requests. Check, as the fallback: `general-purpose`
   runs on Sonnet, and off-allowlist `opus` calls are denied and logged.
5. **Review.** Compare the model share and outcome measures (PRs merged,
   review rounds, reverts) against the baseline, and move agent types between
   tiers where the data says so.

## Decisions

### Enforce in the harness, not in guidance

Guidance asking for a cheaper tier already exists and is mostly ignored. It
cannot reach the main loop's model at all, and agents argue themselves out of
delegating. Settings, hooks, a mod and launch flags apply whether or not the
agent agrees. Stronger prose was rejected for those reasons.

### No person picks a model at session start

The constraint is that the whole scheme is automatable, unattended runs
included. A model chosen at launch fails for unattended runs and is chosen
before the task is understood. A person may still switch by hand; nothing
depends on it.

### Escalate by subagent, not by switching the main loop

Caches are model-scoped. A switch re-sends the whole conversation, uncached, to
the new model; a subagent writes only its own system prompt, tools and brief,
and leaves the parent's cache alone
([prompt caching](https://code.claude.com/docs/en/prompt-caching)). With
[list prices](https://platform.claude.com/docs/en/about-claude/pricing)
retrieved 2026-12-07 (per MTok: Opus 5.5 $4 in / $20 out / $0.20 cache
read; Sonnet 5.5 exactly half; Haiku 5.5 $0.10 / $0.50 up to 100K prompt
tokens, cache read about $0.01, unconfirmed; cache writes 1.25× input at the
5-minute TTL, 2× at 1 hour), and assuming a 100K parent context, a 20K subagent
system prompt and tools, a 5K brief, and 2K output and 3K new context a turn:

| Scenario                                         | Cost                                                                                                                               |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------- |
| Main loop switches Opus → Sonnet                 | $0.25–0.40 to re-write the context; about $0.04 saved a turn; ~7–11 turns to break even                                            |
| `opusplan` enters plan mode                      | $0.50–0.80 to re-write the context on Opus, then Opus prices per turn; up to $0.25–0.40 more on exit if Sonnet's cache has expired |
| Escalate to an Opus subagent instead             | About $0.13 plus what it reads, whatever the parent's context size                                                                 |
| 30K of reads in an Opus main loop, 40 turns left | About $0.39                                                                                                                        |
| The same reads in a Sonnet main loop             | About $0.20                                                                                                                        |
| The same reads in a Sonnet subagent, ~10 turns   | About $0.19, a wash against the Sonnet main loop                                                                                   |
| The same reads in a Haiku subagent               | About $0.012, roughly a fifteenth of either Sonnet option                                                                          |

Three things follow. Delegating reading to Haiku is the clear win. Same-tier
delegation is roughly neutral, so agents that decline it are often right.
Switching the main loop pays only in long sessions, and escalating by switch is
the most expensive move in one. Per-request routing gateways (LiteLLM's
auto-router, claude-code-router) were rejected on the same ground: they switch
models per call and drop the cache each time, and they need Claude Code pointed
at a proxy.

### `opusplan` is the default planning route

Two mechanisms would send planning to Opus: `opusplan` and `deep-reasoner`'s
"plan of more than about 3 tasks" trigger. While `opusplan` is on, plan mode is
the route and that trigger is off, because the planner then sees the full
conversation rather than a brief. The trigger turns on if measurement moves
sessions to plain `sonnet`, which happens if plan mode is mostly entered late,
when each entry re-writes a large context on Opus. Starting on plain `sonnet`
with `deep-reasoner` planning was the alternative: its cost is bounded, but the
planner works from a brief.

### The tier table is a ceiling

A listed type never runs above its tier, but a call may ask for a cheaper one.
"The table tier always wins" was rejected because it would raise calls that
deliberately ask for less, such as a `general-purpose` (Sonnet-tier) call
asking for `haiku` for a bounded lookup.

### A router over a forced single model

`CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` is hard enforcement in one setting, but
one tier for every subagent sends escalation agents to a cheap model or
retrieval agents to an expensive one. Managed `availableModels` /
`deniedModels` are admin-only, and blocking Opus removes the escalation path;
they are worth proposing to administrators as a backstop once layer 2 shows how
much Opus is needed. Rewriting requests in a mod `http.fetch` hook is allowed
only for organization-installed mods, is fragile across versions, and breaks
caching like a gateway.

## Not decided here

- **The target strong-tier share.** Set after the baseline week.
- **Whether `PreToolUse` `updatedInput` can rewrite the Agent tool's `model`**
  on the current version. The bug report is closed; re-test before relying on
  it. If it can, the fallback rewrites instead of denying.
- **Routing past agent type.** Whether an `agent.spawn` hook can call
  `$.model.complete` on Haiku to classify a `general-purpose` prompt into a
  tier within the hook's time limits.
- **A Haiku main loop for unattended orchestration**, reading state and
  dispatching, with Sonnet only for the coders.
- **Cache TTL for unattended runs.** If the orchestrator wakes 5 to 60 minutes
  apart, `promptCacheTtl: 1h` keeps its prefix warm between wakes. Measure the
  wake gap first.
- **Whether same-type spawns share a cached prefix.** Requests from one agent
  type on one model should share a byte-identical system prompt and tools, so a
  second spawn within the TTL would read rather than write it. Unverified; if
  true, frequent delegation to one type costs less than the table shows.
- **Codex and neon bindings**, until their capabilities are checked.
- **What a plugin can ship.** Whether this plugin can carry the `agent.spawn`
  mod itself, or only the `PreToolUse` fallback, and whether a plugin can set
  the main loop's default model at all. Neither is checked.
- **`diff_judgment_tier` once the orchestrator runs on Sonnet.**
  `skills/deliver-task/SKILL.md` starts diff judgment on Sonnet under the
  `less-claude` profile and refers to an Opus orchestrator. Whether the setting
  stays or is retired, and how that wording changes, follows from layer 4.

## Graduation

- Decision records: enforce model tiers in the harness, not in guidance; no
  person picks a model at session start; escalate by subagent, not by
  switching; `opusplan` as the planning route; the tier table as a ceiling; a
  spawn-time router over a forced single model.
- Conventions: a `dev_docs/model-routing.md` covering the tier table, the
  router, the escalation agents, the headless launcher pin and the rule that
  skills used in headless runs set no `model`; a README section with the recommended user
  settings; and the escalation guidance in agent-guidance, filed there.
