---
description: Use when choosing which coder agent, model, effort and speed should execute a coding task — e.g. "which model should implement this", "pick the best coder for these packets", "figure out which agent fits each task", "what's the cheapest model that can handle X", or /select-coder. Probes locally available backends (opus, codex, agy) once into a cached config, scores the task against a capability matrix (correctness, speed, cost, context, creativity, autonomy, verification, secret exposure, containment), and returns ranked coder specs, each with an effort and speed; usable standalone or as orchestrate-coders --coder arguments. Choosing the coder is the whole job — it never splits the work, dispatches, or integrates, so "which agent fits each of these" is this skill even when the tasks are about to be farmed out.
allowed-tools: Bash, Glob, Grep, Read, Write, Edit, WebSearch, WebFetch, AskUserQuestion, Skill
argument-hint: "<task description> [--plan <name>] [--refresh] [-n N]"
---

# Select Coder

Invoke the **select-coder** skill with the arguments as given. The skill
(`skills/select-coder/SKILL.md`) owns all behavior — the availability
pre-flight and its cache, the capability matrix, task profiling, and the
routing rules. This command adds nothing beyond routing; do not re-derive or
restate the workflow here. `--refresh` below re-probes this machine only;
re-researching the matrix itself is `/refresh-coder-comparison`.
Treat installed CLI coders as available delegates even though they are not
Claude Agent-tool subagents; the orchestrator dispatches them through Bash.

- `<task description>` — the task to route to a coder.
- `--plan <name>` — score each task file in `dev_docs/tasks/<name>_plan/`
  and emit one coder spec per packet.
- `--refresh` — force a re-probe of backend/model availability.
- `-n N` — top N candidates per task (default 3).
