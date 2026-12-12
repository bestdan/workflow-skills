# Auth key access

How a credential reference becomes a credential in this plugin. Follow this for **any** secret a skill, command, or
asset script needs: the Linear API key today, a Jira token or a GitHub token tomorrow.

This document is the contract. You can follow it without reading the decision records; they hold the reasons and the
rejected alternatives, for whoever revisits a choice, and are listed under [Decision records](#decision-records).

The code does not match all of this yet. See [Current code](#current-code).

## Before calling a consumer

A consumer is anything that resolves a credential through `_secret_resolve.py`: the asset scripts, `/doctor`'s probe,
the live test harnesses.

1. **Bridge nothing.** Don't read the credential, its pointer or its resolver yourself, and don't put any of them on
   the command line. Don't `cat` `.task-config.local.yml` to find one. Run the consumer as documented; the helper reads
   every rung itself.
2. **Run it from the checkout whose config should apply.** The helper reads `dev_docs/tasks/.task-config.yml` from the
   checkout it runs in, and `dev_docs/tasks/.task-config.local.yml` from that checkout if it has one, else from the
   main checkout. From a linked worktree, the main checkout is the parent directory of
   `git rev-parse --path-format=absolute --git-common-dir`. Name that path when you tell the operator where to change
   the local file.
3. **Run it unsandboxed.** A resolver talks to a desktop app over a socket the sandbox blocks, and a `file://` target
   sits outside every checkout. Sandboxed, both fail, and the failure looks like a misconfiguration.
4. **On a warning on stderr, carry on.** The consumer still ran. Relay the warning to the operator once, as printed: it
   names the file and the key, never the value. Don't edit the file or move the key yourself unless asked.
5. **On a non-zero exit, read the category** from the message (see [Diagnostics](#diagnostics)):
   - `unconfigured`: until #1547 lands, say the one line in [Current code](#current-code) and nothing more; after
     that, say nothing. The consumer floors or stops as its documentation says (see
     [Failure semantics](#failure-semantics)).
   - A committed-config refusal: stop, and tell the operator which value belongs in `.task-config.local.yml` or the
     environment. For a raw key, also tell them it is published and must be rotated.
   - Any other category: report it once with its usual fix. Don't retry down a lower rung, don't read the config to
     find the key another way, and don't bridge anything to get past it.

## The names

For a credential named `<NAME>`:

| Layer    | Environment        | Config                            | Holds                              |
| -------- | ------------------ | --------------------------------- | ---------------------------------- |
| Secret   | `$<NAME>`          | `<service>.<credential>`          | the raw secret value               |
| Pointer  | `$<NAME>_REF`      | `<service>.<credential>_ref`      | an opaque `<scheme>://…` reference |
| Resolver | `$<NAME>_RESOLVER` | `<service>.<credential>_resolver` | an identifier from the allow-list  |

**From the name to the config key.** Lowercase `<NAME>` and split it at the **first** underscore: the part before is the
config section, the rest is the key. So `LINEAR_API_KEY` maps to `linear.api_key`, `linear.api_key_ref` and
`linear.api_key_resolver`. A two-word service does not stay together: `GOOGLE_CLOUD_TOKEN` maps to `google.cloud_token`,
not `google_cloud.token`. A name with no underscore has no config rungs, only the environment ones. In YAML:

```yaml
linear:
  api_key_ref: op://Private/Linear API/credential
```

The helper reads block mappings with plain or quoted scalars, one leaf per line. Inline mappings
(`linear: {api_key_ref: …}`) and quoted keys are not supported.

## The ladders

The pointer and the resolver are resolved **independently**: any pointer source composes with any resolver source.

**Secret / pointer**, first hit wins:

1. `$<NAME>`: the raw secret in the environment, used directly, with no resolver. It may be injected for one command
   (`op run`, a wrapper, a CI platform secret) or exported by the operator's own setup. It is never warned about.
2. `$<NAME>_REF`: a reference, resolved.
3. `<service>.<credential>_ref` from the **merged** config: the committed file overlaid by the local one, local winning.
4. `<service>.<credential>` from the `.task-config.local.yml` that [step 2](#before-calling-a-consumer) picks: a raw
   key, read by the helper and warned about (see [A raw key in the local config](#a-raw-key-in-the-local-config)).
5. Nothing: `unconfigured`. The message lists each source checked, and for each config file whether it was absent or
   lacked the key.

**Resolver**, first hit wins:

1. `$<NAME>_RESOLVER`.
2. `<service>.<credential>_resolver` from `.task-config.local.yml` only (see [Provenance](#provenance)).
3. Default: `op`.

A **failed** resolve never falls through to the next rung. A config file the helper cannot parse is an error, not an
empty file.

## A raw key in the local config

Supported, not recommended. Not read until #1547 lands; see [Current code](#current-code). The helper resolves from the one local file [step 2](#before-calling-a-consumer) picks, but
scans both the worktree's copy and the main checkout's, even when the worktree's shadows it. If either holds a raw
`<service>.<credential>`, it prints a warning on stderr, whichever rung wins. The warning names the file and the key,
never the value, and says how to move off it:

- put the key in a secret manager and set `<credential>_ref`, or point at a key file with `file://` (next section);
- rotate the key if it may already have reached a transcript.

When the same file also holds `<credential>_ref`, the pointer wins and the warning says the raw key is shadowed and can
be deleted.

When you adopt a new shape, delete the raw key from **both** local files the helper scans, then run `--probe` (see
[Using it](#using-it)). Once #1547 lands, a clean removal prints no warning.

## Key files: `file://` pointers

A raw key kept in a file outside every checkout is named with a pointer, never read from a conventional path:

```sh
LINEAR_API_KEY_REF='file:///<absolute path to the key file>' <command>
```

or `linear.api_key_ref: file:///<absolute path>` in `.task-config.local.yml`. The helper reads a `file://` reference
itself, in-process; every other scheme goes through a resolver.

- The path must be absolute.
- The file must be a regular file, not a symlink, owned by you, mode 600, and not empty. The helper refuses anything
  else: an empty file is `empty`, and a symlink, wrong mode or wrong owner each fails with a category of its own, named
  by #1547 (see [Diagnostics](#diagnostics)). A missing file is `not-found`; one it cannot read is `denied`, and the message names
  the file without guessing why.
- Masking the file from same-user agent sessions is your job; the plugin cannot install a mask. Run the consumer
  unsandboxed, so the helper can still read it.
- A `file://` reference in the committed `.task-config.yml` is refused.

## Which shape to pick

The **recommended** shapes:

| Shape                                                              | Exposure                                                      |
| ------------------------------------------------------------------ | ------------------------------------------------------------- |
| A pointer plus a resolver (`op`, `opx`)                            | the reference's location; the secret only inside the consumer |
| Unattended (cron, launchd): a wrapper that hands `op` its token    | one token, one call at a time; none in the job's environment  |
| CI: only the scoped credential the job needs, as a platform secret | that one credential, to that job; never a vault token         |

**Supported, but not recommended:**

| Shape                                                                         | Exposure                                                                     |
| ----------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| A `file://` pointer to a mode-600 key file outside any checkout (after #1547) | whatever can read the file; hidden from agent sessions only if you mask it   |
| A raw `$<NAME>` exported from a shell profile                                 | every process of every login session, for as long as the line is there       |
| An exported `$OP_SERVICE_ACCOUNT_TOKEN`                                       | every secret the account can read, to every process in that environment      |
| A raw key in `.task-config.local.yml` (warned; after #1547)                   | the repo tree: every agent session, editor index, checkout-wide grep, backup |

A repo whose own conventions define its keys as environment variables follows them; the helper supports that shape
without comment.

An unattended job's wrapper needs three things: an opt-in flag that turns it on, a profile naming the project whose
token it hands over, and a `PATH` with the wrapper ahead of the real `op`. Such a job uses the `op` resolver: an
approval-based resolver like `opx` has no dialog to show unattended, and correctly fails closed. The plugin does not
ship the wrapper; [`task-dashboard.md`](task-dashboard.md#linear-now-and-workstreams) shows one LaunchAgent set up this way.

## Provenance

`*_resolver` and a `file://` reference are honoured **only** from the environment or `.task-config.local.yml`. In the
committed `.task-config.yml`, which every clone carries, each is a hard error, as is a raw secret (after #1547; see
[Current code](#current-code)). The committed config
can name a pointer, never the program that runs or the file that is read.

## The resolver allow-list

| Identifier     | argv invoked          |
| -------------- | --------------------- |
| `op` (default) | `["op", "read", ref]` |
| `opx`          | `["opx", ref]`        |

The config names an **identifier**, never a command line. The argv is built in
`commands/handlers/assets/_secret_resolve.py`. An identifier not on the list fails with `unknown-resolver`; it never
falls back to `op`. A `file://` reference needs no resolver.

**Adding a backend.** Add an entry to the allow-list in `_secret_resolve.py`, with a test. It must take the reference
as its **final** argument, write exactly one secret value to stdout, and exit non-zero when it cannot. Until a backend
is on the list, inject the resolved value into the environment for one command instead (rung 1), for example with
`op run` or `opx run --env NAME=op://… -- CMD`. **Arbitrary command execution never becomes a config feature.**

## Reference grammar

A reference must start with a scheme, `^[a-z][a-z0-9+.-]*://` at position 0, with no leading or trailing whitespace and
no newline. Whitespace **inside** a reference is legal and must stay legal: `op://Private/Linear API/credential`, with a
space in the item title, is valid. A value that begins with something else, such as `opx op://Private/x/y`, fails as
`malformed-ref`.

## What may appear in a committed file

None of these may be committed:

|                                  | Where it belongs                                    | Enforced by                                        |
| -------------------------------- | --------------------------------------------------- | -------------------------------------------------- |
| A raw secret                     | the environment, or a pointer to where it is stored | a hard error in the committed config (after #1547) |
| A `*_resolver` identifier        | `.task-config.local.yml`, or the environment        | a hard error in the committed config (after #1547) |
| A `file://` reference            | `.task-config.local.yml`, or the environment        | a hard error in the committed config (after #1547) |
| **A personal `op://` reference** | `.task-config.local.yml`                            | **nothing: prose only**                            |

The last is the one that gets committed, because it looks harmless: it is a pointer, not a key. Committing it publishes
the **location** of a full-account token (which vault, which item, which field), and on any machine with a live `op`
session it resolves. `commands/handlers/linear-config.md` forbids advertising it too. This applies to prose and test
fixtures as well as config.

**Use a non-resolving form in anything committed:**

| Form                                      | Use                               |
| ----------------------------------------- | --------------------------------- |
| `op://Private/Linear API/credential`      | the canonical example in prose    |
| `op://TestVault/Item With Spaces/<field>` | tests and fixtures                |
| `op://<vault>/<item>/<field>`             | when the shape alone is the point |

The first two keep a space in the item title on purpose, so they still exercise the [grammar](#reference-grammar).

## If a reference or key reaches the tree anyway

**Rotate the referent. Do not reach for a history rewrite.** Revoke the key, issue a new one, and update the pointer in
`.task-config.local.yml`. Every copy of the old reference, in history, clones and forks, then names a dead credential.
Remove it at `HEAD` too, but that is cleanup, not the fix. Renaming a vault, item or field is not a substitute for
revoking. A rewrite breaks clones, forks and every cited commit hash, and still leaves the blob fetchable by SHA.

**Search for the vault/item prefix, not the whole reference**, and read every hit. A full-reference search misses a
reference assembled at runtime (`f"op://{vault}/{item}/{secret}"`) and a truncated one that elides the field.

## Failure semantics

Unavailable means the helper raises `SecretUnavailable`; the script exits non-zero with an already-redacted message.
**What that means is the caller's decision**, and callers differ:

| Consumer                                                   | On unavailable                                          |
| ---------------------------------------------------------- | ------------------------------------------------------- |
| `linear-ready.py`, `linear-scan.py`, `linear-relations.py` | floor to the MCP path; non-fatal, reported once per run |
| `linear-archive.py`, `linear-false-closures.py`            | fatal: these have no MCP floor, so the command stops    |

If you add a consumer, say which of these it is in its own documentation. Do not assume "floors" is the default.

## Timeouts

The resolver call is bounded at **120 seconds**, one value for all resolvers, because `op read` and `opx` both block on
a human approving a dialog. A timeout is category `timeout`.

## Diagnostics

- **Never** print a full reference. Reduce it: `op://<vault>/…` for `op://` refs, the phrase "configured secret
  reference" for anything else.
- **Never** print a secret value, and never pass a resolver's stderr through verbatim.
- Report the **reason category**. Until #1547 lands, report `unconfigured` with the one line in
  [Current code](#current-code). After that, it is the one category a caller stays **quiet** about: the host named no
  credential, which is a legitimate configuration.
  Every other category deserves a line.

| Category           | Means                                                        | Usual fix                                                                                |
| ------------------ | ------------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| `unconfigured`     | nothing named a secret or a reference                        | none: this host is deliberately keyless (until #1547, see [Current code](#current-code)) |
| `no-session`       | no authorized 1Password session                              | run `op signin` in your own terminal                                                     |
| `not-found`        | the vault/item/field, or the `file://` target, doesn't exist | fix the reference                                                                        |
| `denied`           | the resolver refused, or the `file://` target is unreadable  | approve the prompt; check access; run unsandboxed                                        |
| `no-binary`        | the resolver isn't installed                                 | install it, or change the resolver identifier                                            |
| `timeout`          | no answer within 120s                                        | approve the dialog, or use an unattended shape                                           |
| `empty`            | the resolver or the key file returned nothing                | check the field name or the file                                                         |
| `malformed-ref`    | the reference isn't a `<scheme>://…` value                   | fix the reference (see grammar above)                                                    |
| `unknown-resolver` | identifier not on the allow-list                             | fix it, or add the backend in code                                                       |

A `file://` target that is a symlink, or has the wrong mode or owner, fails with a category of its own, named in its
message; [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547) sets the names. The fix is to replace
the symlink with the file itself, `chmod 600` the file, or `chown` it to yourself.

## Cloud

Cloud sessions receive no `.task-config.local.yml`, no `*_REF`, no `*_RESOLVER` and no `file://` target, so resolution
fails before any API call and the run floors to the OAuth-scoped MCP path. That is enforced by **delivery**, not by this
contract. Never hand a cloud session a full-account key.

## Using it

From a script in `commands/handlers/assets/`:

```python
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _secret_resolve import SecretUnavailable, resolve_key

try:
    key = resolve_key("LINEAR_API_KEY")
except SecretUnavailable as e:
    sys.exit(str(e))  # already redacted
```

From anywhere else in the repo, put the assets directory on `sys.path` by an absolute path built from the repo root, so
the script runs from any cwd. The embedded Python in `scripts/test-linear-archive-live.sh` does this:

```python
sys.path.insert(0, os.path.join(root, "commands/handlers/assets"))
from _secret_resolve import resolve_key
```

To check whether a credential resolves **without** revealing it, which is what `/doctor` uses:

```sh
python3 commands/handlers/assets/_secret_resolve.py --probe LINEAR_API_KEY
```

It writes nothing to stdout, prints only a reason category to stderr on failure, and exits non-zero when the credential
is unavailable.

## Current code

[Issue #1547](https://github.com/bestdan/workflow-skills/issues/1547) brings the helper and the handler docs in line
with this document. Until it lands:

- the helper reads rungs 1 to 3 only. It does not read a raw key in `.task-config.local.yml` and prints no warning
  about one, so with no other rung set the consumer reports `unconfigured`;
- a `file://` reference is handed to the resolver, which fails;
- a `*_resolver` in the committed config is reported on stderr and ignored, not refused, and the helper does not check
  the committed config for a raw secret or a `file://` reference;
- a config the leaf reader cannot parse reads as absent;
- some handler docs still tell the agent to bridge a config value, and handler resolution still prints the whole local
  config.

Bridge nothing regardless: where a handler or command doc still says to bridge a config value, skip that step; this
document wins until #1547 updates them. That stops a raw `<service>.<credential>` in `.task-config.local.yml` from
working until #1547 lands. The regression is deliberate, because the bridge writes the key into the transcript. So
until then, on `unconfigured` tell the operator once per run that the helper does not yet read that raw key, and that
an injected `$<NAME>` or a pointer works today. Say it even on a host that may be deliberately keyless; don't read the
config to check which it is.

## One gotcha worth knowing

`opx` invalidates the `op` session after every read. So once something resolves through `opx`, the next plain `op read`
in that shell (`/doctor`'s probe, a live smoke test, a manual read) fails until the next approval. That is `opx` working
as designed, not a broken session.

## Decision records

- [The environment beats the config on every rung, and the helper reads every rung itself](decisions/2026-12-01-auth-key-environment-first-and-the-helper-reads-every-rung.md)
- [A raw key in the local config is the last rung, warned about, not refused](decisions/2026-12-01-auth-key-raw-local-key-is-warned-not-refused.md)
- [A key file is named by a `file://` pointer](decisions/2026-12-01-auth-key-key-file-is-a-file-pointer.md)
- [The helper reads the config pointer and resolver itself](decisions/2026-11-06-auth-key-helper-reads-config-rungs.md)
- [The resolver is an allow-listed identifier, never a command](decisions/2026-08-01-auth-key-resolver-is-an-allow-listed-identifier.md)
- [The resolver is machine-scoped](decisions/2026-08-01-auth-key-resolver-is-machine-scoped.md)
- [A reference must start with a scheme](decisions/2026-08-01-auth-key-reference-grammar.md)
- [Failures are typed, redacted categories](decisions/2026-08-01-auth-key-failures-are-redacted-categories.md)
- [The resolver timeout is 120 seconds](decisions/2026-08-01-auth-key-resolver-timeout.md)
- [The TypeSafe key moves out of the repo tree](decisions/2026-09-20-typesafe-key-out-of-tree.md), whose
  conventional-path key file is replaced by the `file://` pointer
