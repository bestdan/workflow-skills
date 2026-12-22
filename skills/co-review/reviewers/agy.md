# co-review reviewer — `agy` (Google Antigravity CLI)

For any hosted agy model, follow the [hosted input rules](../references/routes.md#hosted-agy-input). The rest of this playbook covers the CLI.

`agy` is a built-in default reviewer. Unlike `codex`, it talks to a cloud backend, so it **requires an Antigravity login** and **network access** — its invocation cannot run inside a restrictive Bash sandbox. If `agy` errors with `not logged into Antigravity` or a network/permission failure, treat it like any missing reviewer: note it, skip it, never fatal.

Its dispatch line is rendered by `scripts/coreview-dispatch.py command agy` ([`../SKILL.md`](../SKILL.md), **Reviewer input and commands**); this file says why that line has the shape it has, including its **Pre-flight gates**.

## Auth has a storage split that bites headless/SSH sessions — probe before dispatching

`agy` keeps its OAuth token in **two different places depending on the session**: an interactive GUI login writes it to the **macOS Keychain**, but when it detects an **SSH session** (any of `SSH_TTY`/`SSH_CLIENT`/`SSH_CONNECTION` set — which is how the Claude Code Bash tool commonly runs, e.g. tmux-over-SSH) it switches to a **file-based token store** at `~/.gemini/antigravity-cli/antigravity-oauth-token`. GUI logins only refresh the Keychain, so the file store goes stale/absent, `agy` decides it's "not logged in", and in `-p` print mode it launches an **interactive OAuth flow with a 30s timeout** that can never complete non-interactively — dying with `Error: authentication failed or timed out` after burning 30s **on every dispatch**. (Unsetting the SSH vars doesn't help: `agy` then tries the Keychain and macOS refuses non-interactive access from an SSH session — `exit status 36`, `errSecInteractionNotAllowed`.)

- For ordinary CLI reviews, run `coreview-dispatch.py command agy --json` with the requested pin. The renderer checks `agy models` and exits 3 on a roster error or an unavailable pin with no approved fallback. Hydrogen fallback requires its exact allow rule for the rendered command in the operator’s `~/.claude/settings.json`. Run the returned command through the usual Bash permission checks. The renderer turns a known display name into its model ID, so the command always names the ID. For a classified `ran` result, record the JSON `model` and report any change from `requested_model`. For skips, report the reason. Trial admission and both trial arms require the roster to list the protocol pin exactly as written, with no such translation.
- **Reseed fix (one-time, run by the user in a _GUI_ terminal on the machine — not over SSH).** `SSH_TTY=1 agy` forces file-storage mode while the browser + Keychain are reachable, so its login writes a **fresh `~/.gemini/antigravity-cli/antigravity-oauth-token`**; after that, `agy` over SSH reads that file and self-refreshes it from the stored refresh token. If the probe later starts failing again, that refresh token was rotated/revoked — reseed the same way. (The session may still print a timeout message even when the token was written; verify by re-running the `agy models` probe.)

## `agy` does not read stdin — hand it the input file's **path**

**This is the single most important rule on this page.** In print mode (`-p`/`--print`), `agy` (verified on **1.1.2**) **ignores stdin entirely** — both `cat "<INPUT>" | agy …` and `agy … < "<INPUT>"` deliver nothing. The pipe is not "empty"; it is never read.

The failure is silent and looks like a co-review success. Given a stdin-worded pointer, `agy` receives only the pointer — no rubric, no diff — dutifully hits its `If there is no input … output exactly NO INPUT` clause, and prints **`NO INPUT`** even when `<INPUT>` is 62KB and the `[ -s "<INPUT>" ]` guard passed. Without that clause it does something worse: it goes looking for the input it was told to expect, wandering its own conversation SQLite store and the filesystem for a diff that was never handed to it, then dies on `Error: timeout waiting for response` (observed 2026-07-13). The old "empty stdin makes `agy` fabricate from a prior conversation" lore was a **misdiagnosis of this same bug** — stdin was never empty, it was never read.

**Fix: `agy` is the one reviewer whose pointer names the input _file_** and lets `agy` read it (it is agentic; under `--sandbox` that read is read-only). This is the same shape `grok` uses via `--prompt-file "<INPUT>"` — file-handoff is the house pattern here, not a workaround.

**Do not inline the input into `-p` instead** (`-p "<POINTER>\n\n$(cat "<INPUT>")"`). It looks like the obvious fix and it is a trap, for two independent reasons:

- **It cannot be approved.** The command would contain a `$(…)` substitution, and **command substitution inside a Bash tool call is rejected by the permission matcher even when every subcommand is allowlisted** (see SKILL.md → step 2, and the `--local` note). So the approve-once exact-match rule can't hold. Worse, under `--non-interactive` an unapprovable command isn't merely a re-prompt — it is **denied**, so `agy` silently drops out of exactly the unattended `/deliver-task` flow where a second opinion matters most.
- **It doesn't fit.** The whole diff would ride in a single `argv` string, capped at **128KiB** on Linux (`MAX_ARG_STRLEN`, 32 pages — independent of the much larger `ARG_MAX`) and 1MB on macOS. Overflow fails outright with `argument list too long` (observed on a 1.4MB diff). The file-pointer form has no such ceiling.

The trade is worth naming: `agy` performs the read itself, so you lose the hard guarantee that it saw exactly the bytes you assembled. `--sandbox` bounds that read to read-only, and the pointer forbids reading anything else — which beats a transport that can't run at all.

- **Never place `<INPUT>` under `.git/`.** In a git **worktree** `.git` is a _file_ (a gitdir pointer), not a directory, so a redirect into `.git/…` fails and `<INPUT>` never gets written. Use a real directory.

## Headless `-p` gates `read_file` — trust the input dir with `--add-dir` (agy ≥ 1.1.5)

Because agy reads `<INPUT>` itself (previous section), it invokes its `read_file` tool — and starting in **1.1.5**, headless `-p`/`--print` runs that tool through a permission gate **no prompt can answer**, so it auto-denies and prints:

> jetski: no output produced — a tool required the "read_file" permission that headless mode cannot prompt for, so it was auto-denied.

The cause: a headless run executes under agy's **default "CLI Project" context**, which does **not** treat the cwd (or `trustedWorkspaces` in `settings.json`) as trusted, so the read is gated. Interactive `agy` in the same directory auto-allows the read because it resolves that directory as a trusted workspace — which is why this never reproduces by hand and looks like an auth problem when it isn't.

**Fix: pass `--add-dir "<INPUT-DIR>"`** — the directory that contains `<INPUT>`. That adds it to the run's workspace, so agy's read of `<INPUT>` auto-allows. Verified on **1.1.5**: with `--add-dir` the review runs, and **`write_file` stays gated** — a write attempt still auto-denies and creates no file — so agy remains effectively **read-only**. `<INPUT-DIR>` is the parent of the fixed `<INPUT>` path, so it is itself fixed: adding it keeps the command invariant and the approve-once exact-match rule intact.

**`<INPUT-DIR>` must be a _dedicated_ directory holding only co-review input — never the repo root, `$HOME`, or a shared temp dir.** `--add-dir` trusts the **whole** directory, not just `<INPUT>`, and agy is cloud-backed and only _prompt_-restrained from wandering (see the stateful-agent section — it explores despite instructions). Point `<INPUT-DIR>` at a broad or shared tree and untrusted diff content could induce agy to read — and upload — sibling files (secrets, other repos). Give `<INPUT>` its own directory (the default is `$HOME/.claude/co-review-agy/`) so the read-trust `--add-dir` grants covers nothing but the review input. Not `$HOME/.claude/co-review-input/`, which holds every run's inputs, diffs and outputs: `command` ignores a rule that trusts it, warns, and falls back to the default, whose rules you then add. **Migrating from that older default:** change both agy rules to `$HOME/.claude/co-review-agy/co-review-input.agy` and `--add-dir "$HOME/.claude/co-review-agy"`. Until then agy's dispatch is unapproved: it prompts interactively and is denied under `--non-interactive`. `/doctor` does not catch this, because its rule check accepts an agy rule naming any directory; the signal is the warning `command agy` prints, or `rg 'co-review-input/co-review-input.agy' ~/.claude/settings.json`. The same refusal covers any `--add-dir` that resolves, through symlinks too, to a directory holding run files (`--dir`, the assembled input's directory). This is also why `<INPUT>` should not simply sit at a repo/`$HOME` path even though the shared contract permits any fixed absolute path.

Two tempting non-fixes, both rejected:

- **`--dangerously-skip-permissions`** makes the read work but is **not read-only**: `--sandbox` restricts only the _terminal_, not the `write_file` tool, so under skip-permissions agy will write files (verified — it created a file on request). Never use it for a reviewer, especially in `--local` mode with uncommitted changes in flight.
- **`permission.allow` / `toolPermission` in `settings.json`** are **not honored in headless mode** (the CLI logs `permissions=<nil>, toolPermission=request-review` no matter what you set). Runtime grants live in agy-managed `~/.gemini/config/config.json`, which agy rewrites on every run, so a hand-authored grant doesn't stick.

## `agy` is a stateful, memory-backed agent — not a stateless review function like `codex exec`

It persists every session to a per-conversation SQLite store and keeps cross-session memory (`~/.gemini/antigravity-cli/{conversations,brain,knowledge}`). This changes how you must drive it as a reviewer:

- **Always start a fresh conversation.** Never pass `--continue` / `--conversation` for a review — each review must depend only on the current diff, never on accumulated memory.
- **Treat `agy` as advisory-only, always reconciled.** It emits confidently-wrong findings on substance (in testing it invented a non-existent `BashUnsandboxed` permission prefix), and being agentic it explores/writes state even under `--sandbox -p`. Never let it be the sole reviewer; its output must always pass through the reconciler.
- A host can advertise Hydrogen under a different model ID. Check provider availability before offering the host ID as a [per-run replacement](../references/routes.md).
- **Pin `--model`** for a reproducible reviewer identity (the unpinned default drifts between runs) **and** to exploit agy's real edge — a non-Claude voice. The built-in invocation defaults to `"gemini-4-hydrogen-high"`: the one Gemini 4 model on every Antigravity plan, and the cheapest in quota. Reserve `"gemini-4-neon-high"` for deep or high-stakes reviews. It needs paid Pro or Ultra, and it burns quota several times faster. The earlier pins, Gemini 3.8 Flash and 3.1 Pro, left the consumer plans on 2026-11-30 ([models](https://antigravity.google/docs/models/)); agy now rejects them with `model … is not recognized` and exit 1, so a stale pin drops the reviewer. Re-run on 2026-12-04 against the planted-bug fixture that chose the 3.8 pin, both Gemini 4 models caught both bugs and both test gaps; Hydrogen took ~42s against Neon's ~143s ([results](../../../dev_docs/research/2026-09-27-co-review-reviewer-models/README.md#re-run-on-gemini-4-2026-12-04)).

## Invocation

`python3 "<plugin root>/scripts/coreview-input-lock.py" agy --input "<INPUT>" && cat "<input>" > "<INPUT>" && agy --sandbox --add-dir "<INPUT-DIR>" -p "<AGY-POINTER>" --model "gemini-4-hydrogen-high"` — `&&` between every step, so the dispatch happens only if the input landed at agy's fixed `<INPUT>`, which the lock keeps to one co-review run at a time.

`--sandbox` enables `agy`'s read-only terminal restrictions. `--add-dir "<INPUT-DIR>"` (the directory holding `<INPUT>`) trusts the input's workspace so headless `read_file` auto-allows while `write_file` stays gated — **omit it and every headless dispatch auto-denies with "no output produced"** (see the read_file-gate section above). `--model "gemini-4-hydrogen-high"` pins a non-Claude model for genuine reviewer diversity at low quota cost — `command --model "gemini-4-neon-high"` gives a deeper (higher-consumption) review; both are pre-approved via their own exact-match allow-rule below, so switching between the two does not re-prompt (see the note under the allow-rules for why the tail is **not** wildcarded). `agy` needs network + an Antigravity login, so the line runs **unsandboxed**.

`<AGY-POINTER>` is agy's own pointer — the stdin pointer retargeted to the input **file**, since agy has no stdin (a pointer that claims otherwise is what produced the spurious `NO INPUT`):

> Your entire input is the file at <INPUT> (a review rubric followed by a diff). Read that file and review ONLY it. Do NOT explore any other file, run commands, or retrieve any prior conversation or memory. If that file is missing or empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.

`<INPUT>` is the operator's fixed absolute path, and `<INPUT-DIR>` its directory: the path is inside the approved prompt string, so the command and the allow-rule below must agree byte-for-byte. `command` takes both from that rule. **Where the path is under your home directory, spell it `$HOME/…` — required, not merely permitted** (e.g. `$HOME/.claude/co-review-agy/co-review-input.agy`), and identically in the rule: `/Users/you/…` on one side and `$HOME` on the other do not match, and under `--non-interactive` a non-matching dispatch is denied silently. Why the literal `$HOME` is what matches: [`../references/permissions.md`](../references/permissions.md#home-rooted-paths).

## Permission allow-rules (exact-match, approve once)

Merge into the `permissions.allow` array (see [`../references/permissions.md`](../references/permissions.md)). The two rules are the reviewer command, one per pre-approved model (default + deep-review escalation). Replace `<INPUT>` with your real fixed absolute path — and `<INPUT-DIR>` with its containing directory — in both rules, spelled `$HOME/…` for the home-rooted part and identically to the invocation ([why](../references/permissions.md#home-rooted-paths)):

```json
"Bash(agy --sandbox --add-dir \"<INPUT-DIR>\" -p \"Your entire input is the file at <INPUT> (a review rubric followed by a diff). Read that file and review ONLY it. Do NOT explore any other file, run commands, or retrieve any prior conversation or memory. If that file is missing or empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.\" --model \"gemini-4-hydrogen-high\")",
"Bash(agy --sandbox --add-dir \"<INPUT-DIR>\" -p \"Your entire input is the file at <INPUT> (a review rubric followed by a diff). Read that file and review ONLY it. Do NOT explore any other file, run commands, or retrieve any prior conversation or memory. If that file is missing or empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.\" --model \"gemini-4-neon-high\")"
```

Nothing that varies per PR appears in the command — the rubric and diff live in `<INPUT>`, and both `<INPUT>` and `<INPUT-DIR>` are fixed — so each rule above is a genuine **exact-match, approve-once** rule with no command substitution to trip the matcher. **Do not wildcard the tail with `--model:*`**: Claude Code's Bash permission patterns match any suffix following the fixed prefix, not just the next token, so a trailing wildcard would also approve extra flags appended after the model (e.g. `--dangerously-skip-permissions`, which this file's stdin section notes defeats `--sandbox`'s read-only guarantee). Add one exact-match rule per pinned model instead — a model outside this pre-approved pair is expected to re-prompt. The pointer, flags, and paths must match **byte-for-byte** between the invocation and each rule; if you change the `<INPUT>` / `<INPUT-DIR>` path, update all of them.

**Upgrading from the display-name rules.** agy 1.6.1 renamed its models (`Gemini 4 Hydrogen (High)` became `Gemini Hydrogen (High)`) and rejects the old names; the IDs did not change, so the rules above now name IDs. Replace both rules in `~/.claude/settings.json`:

- Rules that end in `--model "Gemini 4 … (High)"` no longer match. agy's dispatch prompts interactively and is denied under `--non-interactive` until you replace them.
- The old Hydrogen rule also stops approving the Neon-to-Hydrogen fallback, so a Neon request on a plan without Neon is skipped.
- `/doctor`'s rule-drift check reports both.

These IDs were checked on agy 1.6.1. Whether an older agy accepts them for `--model` was not tested; if yours rejects one, update agy.

> The probe command is `AUTH_PROBES` in [`scripts/coreview-reviewer-gate.py`](../../../scripts/coreview-reviewer-gate.py). The `select-coder` skill's [`scripts/probe-coders.sh`](../../../scripts/probe-coders.sh) still runs its own copy for its availability cache (consolidating the two is open as [#657](https://github.com/bestdan/workflow-skills/issues/657)); co-review never reads that cache, because it may be 30 days stale.
