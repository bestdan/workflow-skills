---
created: 2026-12-01
status: accepted
convention: ../auth_key_access.md
---

# A key file outside the checkout is named by a `file://` pointer, not read as a rung of its own

## Context

An operator who wants a raw key out of the repo tree, but has no secret manager or cannot use one unattended, keeps it
in a mode-600 file outside every checkout. [`2026-09-20-typesafe-key-out-of-tree.md`](2026-09-20-typesafe-key-out-of-tree.md)
moved one key to such a file. The convention then described it as an optional, unnumbered rung at a conventional path,
read by some consumers and not by `_secret_resolve.py`, so the handler assets never saw it.

A rung at a conventional path has two faults. A stale file there shadows a configured pointer silently, and an
unrelated file at that path can select a different identity. And when the file is unreadable because the session is
sandboxed, its absence cannot be told apart from no key at all, so the failure looks like `unconfigured`.

## Decision

A key file is named with `file:///<absolute path>` in `$<NAME>_REF` or in `<service>.<credential>_ref` in
`.task-config.local.yml`. It is a pointer on the existing ladder, not a new rung. The helper reads a `file://` reference
itself, in-process; every other scheme still goes through the resolver allow-list. Only an absolute path is accepted. A
`file://` reference in the committed `.task-config.yml` is refused, as a committed resolver is, so a cloned repo cannot
make the helper read an arbitrary file. The helper checks the file and refuses one that is not mode 600, not owned by
the user, a symlink, or empty, each with its own category. A missing file is `not-found`; `EACCES` or `EPERM` is
`denied`, with a message that names the file and does not guess why. The documented invocation runs unsandboxed, so no
sandbox detection is needed. Masking the file from same-user sessions is the operator's job, because the plugin cannot
install a mask.

## Consequences

- Good, because the file is read only when it is configured: a stale file cannot shadow a pointer, and an unrelated one
  cannot select an identity.
- Good, because a configured file that cannot be read is a resolve failure with a category, not `unconfigured`.
- Good, because it needs no new rung, no new name and no guess about the sandbox; the pointer ladder carries it.
- Bad, because the plugin cannot enforce the mask; it is a step the operator follows.
- Bad, because until [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547) lands the current code still
  behaves the old way: the helper hands a `file://` reference to the resolver, which fails, and consumers that read a key
  file at a conventional path still do.

## Revisit when

- A secret manager the plugin supports can serve the unattended hosts that use key files today.
- A consumer has to run sandboxed, so that `denied` from the sandbox becomes routine rather than a misconfiguration.

## Confirmation

Pending, to be added by [issue #1547](https://github.com/bestdan/workflow-skills/issues/1547), each with an isolated
`HOME`: each `file://` failure (missing, denied, wrong mode, wrong owner, symlink, empty); a `file://` reference in the
committed config refused; and redaction of every diagnostic. Until then nothing tests this
decision.

## Alternatives

- **A key file as its own rung, at a conventional path:** rejected for the shadowing and sandbox faults above.
