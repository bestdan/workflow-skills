# Launching an agent through T3

When T3 is the authorized launcher, read the child-task registry with
`orchestrator_capabilities`. Save the payload containing `providers` as the initial
catalog. The model picker can show enabled models even when the provider cannot
start a child task.

The [T3 adapter](agent_host_t3.py) converts matching driver instances into
[provider snapshots](agent_host.py). The resolver searches runnable accounts
for the pin first. After a confirmed miss it offers choices across those
accounts. Dispatch uses the first account currently advertising the selected
model. An explicit instance limits the search and any retry to that account.
Co-review accepts the native payload
with `--route t3`. It maps reviewer `codex` to driver `codex` and reviewer
`agy` to `antigravity`. Reviewer `copilot` matches driver `githubCopilot`, and
an `acpRegistry` provider whose ID is `acpRegistry_github_copilot`, with or
without a `_<number>` suffix. It runs only when exactly one of them can run a
child task. Otherwise it is skipped with a reason that lists the ones found.
Other reviewers, and a copilot provider relabelled in T3, require an explicit
provider instance.
A leveled pin requires one matching model ID and a runnable account offering
the requested `thought_level`. The pin `gemini-4-hydrogen-high` runs as
`gemini-4-hydrogen` with `"options": {"thought_level": "high"}`, whatever label
the account shows, when a runnable account lists that ID and offers `high`. The
result includes the account. The ID can match even in a partial listing. A host
that lists the whole pin as a model ID runs it as is. A pin that ends in no
level, such as `gpt-6.1-terra`, is only ever matched whole.

The label form still works. A label alone needs a complete listing or a
complete search across eligible accounts. For `Gemini 4 Hydrogen (High)`,
Antigravity must list `gemini-4-hydrogen` with label `Gemini 4 Hydrogen` or
`Gemini Hydrogen` and offer `high`.

Co-review sets advertised effort and speed options for the selected account's
model. Effort follows the [select-coder bare-spec rule](../skills/select-coder/SKILL.md#effort-and-speed),
with medium as the fallback and the pin's thinking level when it resolves to
a model and level. If the target effort is unavailable, use the nearest lower
advertised level. Speed uses the normal value. If an advertised option cannot
take a permitted value, skip the reviewer and report why.

If resolution requests a lookup, call `orchestrator_capabilities` with `search`
set to the returned search term. For a leveled pin this is the ID or label
without its level (`gemini-4-hydrogen`). Save the filtered payload separately.
Pass back the search term and the original catalog. Include the provider
instance only when the resolver returned one. An unbound lookup searches all
matching accounts. The filtered payload establishes which account serves the
pin. The initial catalog supplies choices to show after a miss.

For a delegated launch, pass the resolved `provider_instance` as
`target.providerInstanceId`, `model` as `target.model` and any `options` as
`target.options` to a fresh `delegate_task`. Pass the workflow's task and
role. For a read-only review, request `role: "review"` and
`isolation: "worktree"`. The isolated checkout
starts at a commit, so include any uncommitted input in the task itself.
Follow the child's completion and obtain its execution metadata. A
`provider_unavailable` or `model_unavailable` rejection before child creation
is a launch result. Pass it to the workflow that requested the agent.
Keep the listing that authorized the launch so a rejected ID can be
recognized even if the refreshed catalog omits it.
