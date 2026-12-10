---
created: 2026-12-01
status: accepted
supersedes: 2026-08-01-auth-key-plaintext-local-rung.md
convention: ../auth_key_access.md
---

# A raw key in the local config is the last rung, read by the helper and warned about, not refused

## Context

The plaintext record of 2026-08-01 accepted a raw `<service>.<credential>` in `.task-config.local.yml` as rung 0, ahead
of `$<NAME>`, bridged by the agent. That shape reaches the session transcript two ways:

- **The bridge.** The agent writes the literal key into the command it runs.
- **Handler resolution.** Sixteen command and skill files `cat` the whole local config to resolve `handler:`, so any raw
  key in the file reaches the transcript on every dispatch, whether or not a credential is ever resolved.

The file sits inside the repo tree, where every agent session, editor index, checkout-wide grep and folder backup can
read it. The owner's own secret rules forbid a raw secret in any file a session can read, gitignored files included;
that rule followed a key in a gitignored file being read into a transcript on 2026-10-04, two months after the raw rung
was added.

Refusing the shape was considered and rejected at the owner's direction. Some repos, work repos among them, define their
keys as a raw environment variable or a raw local key, and the plugin must not break them.

## Decision

The helper reads a raw `<service>.<credential>` from `.task-config.local.yml` itself, in-process, as the last rung,
after both environment rungs and the config pointer. It resolves from one local file, the worktree's if it has one, else
the main checkout's. Before choosing a rung it scans both, even when the worktree's shadows the main checkout's. If
either holds a raw value, it prints a warning on stderr whichever rung wins. The warning names the file and the key,
never the value, and says how to improve: move the key into a secret manager and set `<credential>_ref`, or point at a
key file with `file://`, and rotate the key if it may already be in a transcript. When the same file also holds
`<credential>_ref`, the pointer wins and the warning says the raw key is shadowed and can be deleted. A raw `$<NAME>`
gets no warning. A raw secret in the committed `.task-config.yml` stays a hard error, because every clone carries it.
Handler resolution stops printing whole files: it goes through a helper that prints only `handler:` from the merged
view, and that change lands with the warning or before it, never after.

## Consequences

- Good, because repos whose pattern is a raw key keep working, and the operator is told how to move off it each run.
- Good, because the key never reaches a command line: the helper holds it in its own process.
- Good, because handler resolution printing only `handler:` keeps a raw key that stays in place out of the transcript.
- Bad, because a warning can be ignored. A raw local key keeps working, so the file still breaks the no-raw-key-in-a-
  readable-file rule for any operator who leaves it.
- Bad, because until [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547) lands the current code still
  behaves the old way: the helper does not read the raw local key, prints no warning, does not refuse a raw key in the
  committed config, and handler resolution still `cat`s the whole local config.

## Revisit when

- A raw key is found committed, or found in a shared transcript after #1547 landed.
- The repos that rely on a raw local key move to the environment or a pointer, which would let the warning become a
  refusal.

## Confirmation

`/doctor` Check 6 warns on an `api_key` in the committed config today.

Pending, to be added by [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547), each with an isolated
`HOME`: the warning is printed whichever rung wins, including for a shadowed main-checkout file; it never contains the
value; `$<NAME>` alone gets none; a raw key in the committed config is refused; and the sixteen handler-resolution steps
print only `handler:` with a raw key present. Until then nothing tests this decision.

## Alternatives

- **Refuse a raw key in any config file:** rejected at the owner's direction, because it breaks repos whose established
  pattern is a raw key, and a warning with the fix steers the operator as well.
- **Keep it as rung 0, bridged by the agent:** rejected because the bridge writes the key into the transcript.
- **No raw rung; a secret manager is required:** rejected, as in the superseded record, because it pushes operators with
  no secret manager to a profile export, the broadest shape.
