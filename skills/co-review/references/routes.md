# Reviewer dispatch routes

Use the route the host authorizes for this review. Take the requested model from
the reviewer's playbook, including a configured override where the playbook
supports one. On the CLI route use the [reviewer's probes, invocation and
permissions](../reviewers/). Keep the approval gate for custom commands.

Skip host-managed Grok before sending any review input, including on hosts without
a catalog. Its telemetry and upload checks apply to the local CLI.

On a host-managed route, use that host's catalog and launcher. For T3, use the
[child-task registry and dispatch instructions](../../../scripts/agent-host-t3.md).
Other hosts can supply a snapshot of their selected provider directly:

```json
{ "instance": "workspace-account", "runnable": true, "models": ["model-v2"] }
```

Optional fields are `disabled`, `detail` (the provider's reason) and `partial`
(true when more model IDs may exist). For a host without a catalog, run the same resolver
with `--no-catalog` in place of `--capabilities` and `--catalog` before sending
review input. An unverified `ok` permits an attempt with the returned pin on
the chosen host. If the launcher rejects it, use its provider and reported
choices as the snapshot for the approved retry below. Skip if it supplies no
eligible choice.

## Resolving and dispatching a reviewer

Save the initial listing as `<catalog>` and use it as the first `<caps>`.
Supply the actual route name. T3 accepts its native payload, and other
catalog-backed routes accept the provider snapshot above.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-route.py" resolve --route <route> --reviewer <name> --pin "<model>" --capabilities "<caps>" --catalog "<catalog>"
```

- `ok` or `replaced`: dispatch the returned `model` on its `provider_instance` when supplied.
- `provider_unavailable`: skip with the provider's reason. A disabled instance
  cannot launch any of its listed models.
- `model_unconfirmed`: skip if `search` is null. Otherwise look up that model and
  rerun with the filtered listing as `<caps>`, the initial `<catalog>` and
  `--searched <model>`. If the result named a `provider_instance`, keep it via
  `--provider-instance <instance>`. An unbound lookup searches all matching accounts.
- `model_unavailable`: show `requested_model` and `eligible`. Rerun with `--approve <model>`
  only if the operator selects that replacement for this run. Include
  `--provider-instance <instance>` when the result names a bound account. Under `--non-interactive`, only the caller's repeatable
  `--reviewer-model <reviewer>=<model>` supplies approval. A served pin wins.
- `model_refused` or `replacement_refused`: the model is excluded by the
  [reviewer policy](../reviewers/codex.md). Skip and record the reason.

Send the assembled review input, including the diff for `--local`, and request
a read-only review. Apply the completion rule in SKILL.md step 5. A provider
rejection before a child starts is a skip. If the launcher rejects the pin
with `model_unavailable`, refresh the provider's choices and pass
`--pin-rejected --provider-instance <instance>` to the resolver. Retry once
with an explicitly approved eligible model. Record a refused retry as a skip.

## Recording the outcome

Record the route name, requested model, and the model that returned the review.
Use the completed child's execution metadata when available. On a skip record
the status and detail and leave the actual model null. Show substitutions on
the reviewer line, for example `codex: t3, gpt-5.6-terra requested, gpt-6.1-terra ran`.
See [the run record](recording.md).

Only returned reviews count toward the two-reviewer minimum.
`co-review-route.py count --run <run.json>` reports that count.
[Commit status](status.md) also accounts for failed or timed-out reviewers.
