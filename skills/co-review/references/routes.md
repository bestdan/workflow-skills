# Dispatch routes

A reviewer reaches its model by one of two routes, and each serves its own set of
models. The **CLI route** runs the reviewer's command from its file under
[`../reviewers/`](../reviewers/), and is the default: everything in SKILL.md
and those files applies unchanged. The **T3 route** is for a session that
cannot run a reviewer's CLI itself but has T3's `orchestrator_capabilities` and
`delegate_task` tools: it starts the reviewer as a child task. Use it only for a
reviewer the CLI route cannot run here, and never to replace a CLI dispatch
that works. Only `codex` and `agy` have a T3 provider mapped; any other
reviewer has no T3 route and is skipped as `provider_unavailable`.

The same pin can be served by one route and refused by the other: on one
machine the CLI ran `gpt-5.6-terra` while T3 rejected that ID and listed
`gpt-6.1-terra` instead ([#1752](https://github.com/bestdan/workflow-skills/issues/1752)).
So check the pin against the route that will launch the review.

## Resolving the model (T3 route)

1. **Take the model to request** from the reviewer's file: its pinned `--model`,
   or the config `model:` where that file says the reviewer reads one. A local
   override replaces the pin and is checked the same way.
2. **Call `orchestrator_capabilities`** with no arguments. Write its JSON result
   with the Write tool to `$HOME/.claude/co-review-input/route/<run_id>.<reviewer>.json`.
3. **Run the helper**, and act on its `status` (it prints one JSON object):

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-route.py" resolve --reviewer <name> --pin "<model>" --capabilities "$HOME/.claude/co-review-input/route/<run_id>.<reviewer>.json" [--approve "<model>"] [--searched "<model>"]
   ```

   | `status`               | Meaning and action                                                                                                                                                                                                                         |
   | ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
   | `ok`                   | The route serves the model. Dispatch `model`.                                                                                                                                                                                              |
   | `replaced`             | The pin is missing and the approved replacement is served. Dispatch `model`; the pin stays as `requested_model`.                                                                                                                           |
   | `provider_unavailable` | The provider instance is missing, disabled or cannot run tasks. Skip the reviewer. **Do not offer a different model**: this is decided before any model is looked at, and no pin fixes it.                                                 |
   | `model_unavailable`    | The provider works, the list is complete, and it lacks the model. Offer `eligible` (below), or skip.                                                                                                                                       |
   | `model_unconfirmed`    | The list is partial (`omittedModels`), so a missing model proves nothing. Call `orchestrator_capabilities` with `search` set to the helper's `search` value, write that result to the same path, and rerun with `--searched <that value>`. |
   | `replacement_refused`  | The approved model is one the reviewer must not run (codex never runs a Sol-tier model; [`codex.md`](../reviewers/codex.md)). Skip, or ask for another.                                                                                    |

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

Start the child with `delegate_task` using `role: "review"`, `isolation: "shared"`
and `target: {providerInstanceId, model}` from the helper's `provider_instance` and
`model`. Its `task` is the reviewer file's pointer prompt, naming the `<INPUT>` path
(built exactly as for the CLI) and saying the review is read-only. `delegate_task`
cannot enforce that as `--sandbox read-only` does, so compare the tree before and
after the child as step 8 does around the reconciler. The verdict-line rule in
SKILL.md step 5 applies to the child's reply unchanged.

Record, per reviewer, on the run record ([`recording.md`](recording.md)):

- `route`: `cli` or `t3`.
- `requested_model`: what was asked for (the pin, or the override).
- `model`: the model that **returned** the review, null for any reviewer that did
  not. After a replacement it differs from `requested_model`; say so on the
  reviewer line (`codex: t3, gpt-5.6-terra requested, gpt-6.1-terra ran`).
- `reason` on a skip: the helper's `status`, then its `detail`, e.g.
  `provider_unavailable: Provider instance is disabled.` or
  `model_unavailable: gpt-5.6-terra is not served on this route`.

Only a reviewer that returned a review counts toward the two-reviewer minimum, and
a skip for either reason is a skip by configuration ([`status.md`](status.md)).
`co-review-route.py count --run <run.json>` applies the rule to the run record.
