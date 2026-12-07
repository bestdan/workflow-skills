# Launching an agent through T3

When T3 is the authorized launcher, read the child-task registry with
`orchestrator_capabilities`. Save the payload containing `providers` as the initial
catalog. The model picker can show enabled models even when the provider cannot
start a child task.

[`agent_host_t3.select_provider`](agent_host_t3.py) prefers a runnable instance
of the requested driver that advertises the pin. If any runnable account has a
partial listing and none advertises the pin, search for the pin across the driver
before choosing an account. A complete miss uses the first runnable account.
An explicit instance keeps lookups and retries bound to that account and its
mapped driver. The adapter translates the
instance's constraints, `canRunChildTask`, model IDs and `omittedModels` into
a [`Provider` snapshot](agent_host.py). Co-review accepts the native payload
with `--route t3`. It maps reviewer `codex` to driver `codex` and reviewer
`agy` to `antigravity`. Other drivers require an explicit provider instance.

If resolution requests a lookup, call `orchestrator_capabilities` with `search`
set to that model. Save the filtered payload separately. Pass back the search
term and the original catalog. Include the provider instance only when the
resolver returned one. An unbound lookup searches all matching accounts. The
filtered payload establishes which account serves the pin. The initial catalog
supplies choices to show after a miss.

For a delegated launch, pass the resolved `provider_instance` as
`target.providerInstanceId` and `model` as `target.model` to a fresh
`delegate_task`. Pass the workflow's task and role. For a read-only review,
request `role: "review"` and `isolation: "worktree"`. The isolated checkout
starts at a commit, so include any uncommitted input in the task itself.
Follow the child's completion and obtain its execution metadata. A
`provider_unavailable` or `model_unavailable` rejection before child creation
is a launch result. Pass it to the workflow that requested the agent.
