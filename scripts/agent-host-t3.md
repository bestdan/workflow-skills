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
`agy` to `antigravity`. Other drivers require an explicit provider instance.
A pin written as a label and thinking level, such as `Gemini 4 Hydrogen (High)`,
resolves to the host's ID when a runnable account lists a model with that
exact label and offers that `thought_level`; the result then names `options`
and that account. A catalog without labels or options leaves the pin unmatched.
A rejection naming the host ID counts as a rejection of the pin.

If resolution requests a lookup, call `orchestrator_capabilities` with `search`
set to that model. Save the filtered payload separately. Pass back the search
term and the original catalog. Include the provider instance only when the
resolver returned one. An unbound lookup searches all matching accounts. The
filtered payload establishes which account serves the pin. The initial catalog
supplies choices to show after a miss.

For a delegated launch, pass the resolved `provider_instance` as
`target.providerInstanceId`, `model` as `target.model` and any `options` as
`target.options` to a fresh `delegate_task`. Pass the workflow's task and
role. For a read-only review, request `role: "review"` and
`isolation: "worktree"`. The isolated checkout
starts at a commit, so include any uncommitted input in the task itself.
Follow the child's completion and obtain its execution metadata. A
`provider_unavailable` or `model_unavailable` rejection before child creation
is a launch result. Pass it to the workflow that requested the agent.
