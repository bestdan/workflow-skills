# Dispatch routes

Use the route the host authorizes for reviewer launches. On the CLI route, use
[the reviewer playbook](../reviewers/) with its existing probes, pin and permissions.
On T3, `codex` maps to the Codex provider and `agy` to Antigravity. Use the
child-task registry for discovery, including when the CLI is absent. An unmapped
built-in has no T3 route. Keep the existing approval gate for custom commands.

## Resolving the model (T3 route)

1. **Take the model to request** from the reviewer's file: its pinned `--model`,
   or the config `model:` where that file says the reviewer reads one. A local
   override replaces the pin and is checked the same way.
2. **Keep the initial `orchestrator_capabilities` result for the round.** Save its JSON payload (the object containing `providers`) as `<catalog>` in the run’s input directory. Initially `<caps>` is that file.
3. **Run the helper**, and act on its `status` (it prints one JSON object):

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-route.py" resolve --reviewer <name> --pin "<model>" --capabilities "<caps>" --catalog "<catalog>" [--approve "<model>"] [--searched "<model>" --provider-instance "<instance>"]
   ```

   | `status`               | Meaning and action                                                                                                                                                                                                                                                                                                                 |
   | ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
   | `ok`                   | The route serves the model. Dispatch `model`.                                                                                                                                                                                                                                                                                      |
   | `replaced`             | The pin is missing and the approved replacement is served. Dispatch `model`; the pin stays as `requested_model`.                                                                                                                                                                                                                   |
   | `provider_unavailable` | The provider instance is missing, disabled or cannot run tasks. Skip the reviewer. **Do not offer a different model**: this is decided before any model is looked at, and no pin fixes it.                                                                                                                                         |
   | `model_unavailable`    | The provider works, the list is complete, and it lacks the model. Offer `eligible` (below), or skip.                                                                                                                                                                                                                               |
   | `model_unconfirmed`    | The list is partial (`omittedModels`), so a missing model proves nothing. Call `orchestrator_capabilities` with `search` set to the helper's `search` value, save the filtered result as a separate `<caps>` and rerun for the same `provider_instance` with `--searched <that value>`. Keep `<catalog>` for the choices to offer. |
   | `replacement_refused`  | The approved model is one the reviewer must not run (the Codex playbook excludes `gpt-5.6-sol`; [`codex.md`](../reviewers/codex.md)). Skip, or ask for another.                                                                                                                                                                    |

   A list still partial after its own targeted search stays `model_unconfirmed`:
   skip the reviewer, never dispatch on a guess.

4. **A replacement is the operator's call, never yours.** On `model_unavailable`,
   interactively, name the requested ID and show `eligible`; if the operator picks
   one, rerun with `--approve <it>`. Under `--non-interactive` there is no one to
   ask, so only a `--reviewer-model <reviewer>=<model>` passed by the caller counts
   as approval (the caller's, never read from a repo's config), and without one the
   reviewer is skipped. An approval covers this run only: it edits no installed file,
   and a served pin always wins over it.

## Dispatching and recording

Send the assembled review bundle (including the working-tree diff in `--local`
mode) as the `task`, or explicitly instruct the child to read only its accessible
input file. Use a fresh `delegate_task`, `role: "review"`, `isolation: "worktree"`
and `target: {providerInstanceId, model}` from the resolver. Request a read-only
review. The terminal verdict rule in SKILL.md step 5 also applies to child replies.

A launch error before child creation is a skip unless an approved retry succeeds:

- `provider_unavailable`: record the provider reason and stop this reviewer.
- `model_unavailable` for the pin: show the rejected ID and the provider’s available
  choices. Refresh the catalog for that instance and rerun `resolve` with
  `--pin-rejected` so a stale listing cannot select the rejected pin again. Retry
  once with an eligible replacement approved under step 4. If that launch is
  refused, record its error and stop. A rejected launch never counts as a review.

Record, per reviewer, on the run record ([`recording.md`](recording.md)):

- `route`: `cli` or `t3`.
- `requested_model`: what was asked for (the pin, or the override).
- `model`: the model that **returned** the review, null for any reviewer that did
  not. Use the completed child’s execution metadata when available; a queued model alone is insufficient. After a replacement say so on the
  reviewer line (`codex: t3, gpt-5.6-terra requested, gpt-6.1-terra ran`).
- `reason` on a skip: the helper's `status`, then its `detail`, e.g.
  `provider_unavailable: Provider instance is disabled.` or
  `model_unavailable: gpt-5.6-terra is not served on this route`.

Only a reviewer that returned a review counts toward the two-reviewer minimum, and
a skip for either reason is a skip by configuration ([`status.md`](status.md)).
`co-review-route.py count --run <run.json>` reports the returned-review count.
The commit status also uses the failure classifications in `status.md`.
