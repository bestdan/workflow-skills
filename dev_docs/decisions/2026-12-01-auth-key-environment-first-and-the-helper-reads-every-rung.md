---
created: 2026-12-01
status: accepted
supersedes: 2026-08-01-auth-key-pointer-and-resolver-ladders-are-independent.md
convention: ../auth_key_access.md
---

# The environment beats the config on every rung, and the helper reads every rung itself

## Context

The ladders record of 2026-08-01 put a raw key in `.task-config.local.yml` (rung 0) ahead of `$<NAME>`, and had the
agent bridge that key into the environment. Every other rung puts the environment first, and the record's own
Consequences said a raw `$LINEAR_API_KEY` "wins outright". The handler docs bridge nothing when `$LINEAR_API_KEY` is
already set, so in practice the environment already won. The written order and the working order disagreed.

The bridge is the larger problem. To bridge a raw key the agent writes the literal value into the command it runs, so
the key reaches the transcript. Nothing tests the bridge, and a missed bridge fails silently, in the shape of a host
with no key at all ([issue #1426](https://github.com/bestdan/workflow-skills/issues/1426)). Since
[PR #1428](https://github.com/bestdan/workflow-skills/pull/1428) the helper has read the config pointer and resolver
itself (see [`2026-11-06-auth-key-helper-reads-config-rungs.md`](2026-11-06-auth-key-helper-reads-config-rungs.md)),
which left the raw local key as the only rung that still needed the agent.

The pointer and resolver ladders stay independent, for the reason the superseded record gives: a pointer says which
secret and belongs to the checkout or the launching environment, a resolver says how this machine unlocks secrets.
Pairing them per layer let an inherited `$<NAME>_REF` silently suppress the configured resolver.

## Decision

`_secret_resolve.py` reads every rung itself, and the agent bridges none. The secret/pointer ladder is `$<NAME>`, then
`$<NAME>_REF`, then `<service>.<credential>_ref` from the merged config, then the raw `<service>.<credential>` from
`.task-config.local.yml`, then `unconfigured`. The resolver ladder is unchanged: `$<NAME>_RESOLVER`, then
`<service>.<credential>_resolver` from `.task-config.local.yml`, then `op`. A `*_resolver` in the committed
`.task-config.yml` is refused as a hard error rather than reported and ignored. First hit wins on each, and any pointer
source composes with any resolver source. A resolve that fails at a rung raises its category and stops; it never tries
the next rung. A config file the helper cannot parse is an error, not an empty file, because treating it as empty would
silently skip a pointer. The supported syntax is block mappings with plain or quoted scalars; the leaf reader rejects
inline mappings and quoted keys rather than returning nothing.

## Consequences

- Good, because one precedence rule covers every rung: the environment first, then the config.
- Good, because every rung is a helper rung that a test can reach, and no rung depends on an agent remembering a step.
- Good, because no supported path writes a key into a command line.
- Good, because the fast-path gate is unchanged: for the read fast paths any non-zero exit still means the fast path is
  unavailable, and the verb floors to MCP.
- Bad, because a correct lower rung is ignored when a higher one is configured wrongly; the operator must fix the higher
  one rather than rely on a fallback.
- Bad, because the records get ahead of the code. Until
  [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547) lands, the helper does not read the raw local
  rung, a config it cannot parse reads as absent, a `*_resolver` in the committed config is still reported and ignored
  rather than refused, and the handler docs still describe the bridge.

## Revisit when

- A consumer needs a resolver tied to a particular pointer, for example two credentials on one machine held in different
  secret managers. The per-credential `<NAME>` prefix covers that today.
- The plugin takes a YAML dependency in its assets, which would change what "cannot parse" means.

## Confirmation

Held today by `scripts/test_secret_resolve.py`: `test_no_fallthrough_on_failed_resolve`,
`test_a_malformed_config_ref_does_not_fall_through`, `test_env_ref_beats_config_ref`,
`test_local_resolver_applies_to_an_env_ref` and `test_env_resolver_beats_local_resolver`.

Pending, to be added by [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547), each with an isolated
`HOME`: the full ladder order, with the raw local rung reached only when the three rungs above it are absent; an
unparseable config is an error; a `*_resolver` in the committed config is refused; no fall-through after a failure at
the raw local rung; and the handler docs no longer bridging anything. Until then the current code still behaves the old
way for the raw local rung.

## Alternatives

- **Keep the raw local key first, bridged by the agent:** rejected because the bridge writes the key into the
  transcript, is untested, and fails silently.
- **Keep the bridge, but pass the key by command substitution:** rejected for the same reasons; it still depends on the
  agent and leaves the key in a file the agent reads.
- **Pair pointer and resolver per layer:** rejected for the inherited-export failure above.
- **Fall through to the next rung on a failed resolve:** rejected because it masks a misconfiguration as absence.
