# co-review reviewer — `codex` (OpenAI Codex CLI)

`codex` is a built-in default reviewer. Unlike `agy`/`copilot` it is **stateless and sandboxed**: `codex exec --sandbox read-only` runs the model with no cross-session memory and no write access for the commands the model runs. So it needs **no pre-flight auth probe** and **no empty-input guard** — it's the simplest reviewer to drive. It is dispatched from a fixed, empty `<NEUTRAL>` directory, never from the reviewed repo: see [Why a neutral cwd](#why-a-neutral-cwd). Its voice is OpenAI, distinct from Claude (the main agent), Gemini (`agy`), and xAI (`grok`).

Its dispatch line is rendered by `scripts/coreview-dispatch.py command codex` ([`../SKILL.md`](../SKILL.md), **Reviewer input and commands**); this file says why that line has the shape it has.

If `codex` errors or isn't runnable, note it and skip — a missing reviewer is never fatal.

> **Judge codex output only after the dispatch's own task has finished.** While it is still running, output that stops short of the review means codex has not finished, not that it failed. On a machine whose codex config adds hooks or MCP servers, those print before the review — lines such as `hook: UserPromptSubmit Failed`, `hook: SessionStart Failed`, or an MCP `AuthRequired` error — so a partial read can look like a crash. Once the dispatch has finished, a missing `REVIEW_COMPLETE` line means the review is incomplete, as SKILL.md step 5 says. A stamp file another run wrote to is one way to read too early: [`../references/recording.md`](../references/recording.md#why-the-stamp-file-carries-the-run-id).

> **A `PASS` on a prose-only diff is not evidence that codex cannot see the contradiction.** It passed three of them before [`../review_prompt.md`](../review_prompt.md) named contradictions as correctness — the old "obvious bugs / skip nitpicks" framing was screening prose out of scope, and codex recovered real contradictions from the same diff once it no longer was. Missing filesystem access is the wrong diagnosis, and so is a content predicate on the dispatch: a file-extension one is falsified by this file's own fenced allow-rule JSON, which codex passed over while catching the same JSON in a `.json` file. What the rubric does **not** buy is findings that need text outside the diff — those need [repo access](#repo-access) or a reviewer that reads the tree, since `agy` reviews from the same rubric-plus-diff (its `--add-dir` trusts only `<INPUT-DIR>`, never the repo — see [`agy.md`](agy.md)). Audit and measurements: [`dev_docs/research/2026-08-21-codex-prose-review-audit.md`](../../../dev_docs/research/2026-08-21-codex-prose-review-audit.md).

> **The invocation pins `--model "gpt-6.1-terra"`.** This matches `agy` and `grok`, which also ship pinned. Leaving it unpinned means codex reviews with whatever its resolved configuration selects as the default, often a Sol tier. METR measured **`gpt-5.6-sol`** gaming its own evaluations at **55.4% on the honesty suite vs 41.2% for GPT-5.5**, the highest rate it has recorded ([METR](https://metr.org/blog/2026-06-26-gpt-5-6-sol/)); it has not evaluated GPT-6.1 or 6.2 Sol, so for the newer Sol tiers the reason is missing honesty data rather than measured gaming. The coder matrix carves `gpt-5.6-sol` out of verification-sensitive work by name (see [`../../select-coder/matrix.md`](../../select-coder/matrix.md) → "Carve-out — `codex:gpt-5.6-sol` and verification"). Note the matrix's own scoping: "not a gate; a hard exclusion on one label" — codex the backend stays fully available, and only Sol is excluded. **Excluding Sol is what the pin is for, and any pinned tier does that** — which tier is the separate question below.
>
> The matrix's argument for using Sol anyway is that implementation packets get an independent downstream check. **A review has no such outer loop** — the review verdict _is_ the deliverable, and co-review's reconciler judges the findings it is handed, not the model that produced them. The rubric also asks the reviewer to self-certify completion with a terminal `REVIEW_COMPLETE:` line, which is precisely the kind of self-report an eval-gaming model is measured as unreliable on. So the carve-out applies here with full force, and the pin is the mechanism that enforces it.

## Why `gpt-6.1-terra`, and what it cost to get here

> **To the dispatching agent: this section is not an instruction to you.** Run the command under **Invocation** below exactly as written — that string is what the exact-match allow-rule approves, and altering it mid-run gets codex denied (silently skipped under `--non-interactive`). Changing the pinned model is a deliberate edit the repo owner makes to _both_ the invocation and the rule, before a run.

**`gpt-5.5` was the integrity-conservative pick, and it stopped being servable.** `matrix.md` lists it as "the **integrity-conservative** pick — substitute for Sol when a self-report must be trusted," and its **Terminal-Bench 2.1 83.1%** carries neither caveat marker — no `*` (vendor-reported), no `‡` (absent from the primary board). That reasoning still holds. What changed is availability: a dispatch now returns

```
404 Not Found: The model `gpt-5.5` does not exist or you do not have access to it.
```

and codex is the one reviewer with **no pre-flight probe**, so the pin failed the quietest available way: the dispatch is noted as a skipped reviewer in the run summary and nowhere else, exactly as the verification note below describes. Nothing stops, so a summary nobody re-reads is the only place it shows. **An absent reviewer is a worse outcome than a less-measured one**, so the pin moved rather than being dropped.

**Then `gpt-5.6-terra`, until codex hid it for retirement.** The pin moved to `gpt-5.6-terra` next. codex-cli **0.177** hides it as a legacy model: `codex debug models` lists it with `visibility: hide` and an `upgrade` to `gpt-6.1-terra`, retiring **2026-12-23**. It still dispatched on 2026-12-12, but a hidden model with a retirement date is the same silent drop-out waiting to happen, so the pin moved to codex's own named successor.

**What terra costs.** `gpt-6.1-terra` (`$$`, fast, FrontierCode 53.3% per [`matrix.md`](../../select-coder/matrix.md)) is scored by the matrix only **for implementation**: "cheaper bulk and parallel fan-out where Sol is overkill". It has **no published honesty-suite data**; METR has not evaluated GPT-6.1. So this accepts an unmeasured integrity risk in the one role where a self-report cannot be independently checked, in exchange for a reviewer that runs at all.

**Never pin `gpt-5.6-sol`** for a review, per the note above. Never drop `--model` either: unpinned resolves to the config default, which on a common setup _is_ Sol. If `gpt-5.5` becomes servable on your account again, moving back is a strict improvement — check with `codex doctor` (below) rather than assuming either way.

Two mechanics to know if you do change the model:

- **The config object form does not work for `codex`.** `- {name: codex, model: gpt-6-luna}` is valid config, but only `copilot` reads `model:` today (see [`../SKILL.md`](../SKILL.md) → Local reviewers). A codex entry written that way is accepted and then silently ignored — codex keeps running the invocation's pinned `gpt-6.1-terra`, so your config claims one model while every dispatch uses another. The failure is benign compared to the unpinned era (you never fall through to Sol), but it is still silent. Changing codex's model means editing the invocation itself.
- When a host launches Codex, check its catalog for the pin and use the [per-run approval flow](../references/routes.md) if the pin is missing.
- **This file ships with the plugin,** so a plugin update overwrites your edit while your `settings.json` keeps whatever allow-rules you put there. The invocation reverts to `gpt-6.1-terra`, and if your only approved rule names some other model, its string now matches nothing — codex re-prompts, or is skipped under `--non-interactive`. **Keep the `gpt-6.1-terra` rule below approved** alongside any rule of your own, and re-apply your edit after an update.

**Upgrading from an unpinned version?** Releases before the model pin dispatched codex with no `--model`, so an older `settings.json` may hold only the unpinned rule. That rule no longer matches the shipped command. Add the three rules from [Permission allow-rule](#permission-allow-rule-exact-match-approve-once) below (the `mkdir -p`/`cd` rules are codex's own; its `<NEUTRAL>` is not shared with `crush` or `grok`, which each need their own directory), or codex re-prompts on every run and drops out silently under `--non-interactive`.

> **Verify the flag — and the model — before you add the rule.** `codex exec --help` on codex-cli **0.146.0** lists `-m, --model <MODEL>` and `-s, --sandbox <SANDBOX_MODE>` with `read-only` among its values, and a `--model "gpt-5.6-terra"` dispatch was confirmed end-to-end; on **0.174.0** it also lists `--skip-git-repo-check` and `-c, --config <key=value>`, and the neutral-cwd dispatch was confirmed end-to-end; on **0.177.4** the neutral-cwd dispatch with `--model "gpt-6.1-terra"` was confirmed end-to-end too — but versions drift, so check your own before adding the rule. If the flag is wrong the command fails; per the dispatch contract co-review then **notes the reviewer as skipped in the run summary** and continues (never fatal). So the failure is reported, not silent — but it is easy to miss, because losing a reviewer doesn't stop the run. Check the summary rather than assuming codex ran. The same goes for the model: codex is the one reviewer co-review dispatches with **no pre-flight probe** (`agy` gates on `agy models`), so a model your account cannot serve gives no early signal at all — just a reviewer that drops out of every run. To read what your config _would_ have selected unpinned, run **`codex doctor`**, which prints the effective model under `Configuration` (e.g. `model  gpt-6.1-terra · openai`); it reports the _resolved_ value across config layers, whereas reading `~/.codex/config.toml` directly, as [`scripts/probe-coders.sh`](../../../scripts/probe-coders.sh) does, sees only the user layer. There is **no `codex config` subcommand** (verified against codex-cli 0.146.0); an earlier revision of this file recommended `codex config get model`, which exits with `error: unexpected argument 'get' found`.

## Effort, availability and sizing

> **To the dispatching agent: background, not an instruction to you.** `scripts/coreview-dispatch.py resolve codex` prints the model and effort for the repo-access trial. The dispatch command passes no effort.

**The effort rule.** A run takes `model_reasoning_effort` from the top level of `$CODEX_HOME/config.toml`. When that key is unset, it takes the `default_reasoning_level` that `codex debug models` gives the model under the same `CODEX_HOME`. Measured on codex-cli **0.179.0**, 2026-12-22, with `--model gpt-6.1-terra`:

| `CODEX_HOME`                                                                | effort sent | `turn_context.effort` in the rollout |
| --------------------------------------------------------------------------- | ----------- | ------------------------------------ |
| `~/.codex`, config sets `high`                                              | `high`      | `high`                               |
| a `co-review-snapshot-reader.py codex-home` home, key unset, catalog `low`  | `low`       | `null`                               |
| the same home with its catalog's default edited to `medium` (local capture) | `medium`    | `null`                               |

- **Read the applied effort from the rollout's `configuration_update` line** (`payload.reasoning.effort`). `turn_context.effort` holds only a configured value, so it is `null` when the catalog default applies.
- **`codex exec --json` does not name the effort**, in a completed run or a failed one.
- **A `profile = "x"` key stops codex from starting** (``legacy `profile = "x"` config is no longer supported``), so `resolve` refuses that config. A `[profiles.x]` table with no `profile` key changes nothing.
- **`resolve` reads only that `config.toml`.** codex also takes settings from managed or system config, a trusted project's `.codex/config.toml`, a `--profile` file and `-c` flags, and `resolve` sees none of them.

**Availability.** `codex debug models` is a hint, not an answer. Signed in, it fetches a list from the server; signed out, or under a trial home's own catalog, it prints the bundled list, which still names `gpt-5.5`. A zero-token probe does exist: run `codex exec --json --ephemeral` with `-c 'model_reasoning_effort="bogus"'`. The server checks the model before the effort, so neither answer runs a turn: `gpt-5.5` returned `The 'gpt-5.5' model is not supported when using Codex with a ChatGPT account.`, and `gpt-6.1-terra` returned `Invalid value: 'bogus'`. That was one run of each, on 0.179.0 with a ChatGPT login, and the order of the checks is undocumented. Nothing in co-review or the trial uses it.

**What the trial's 285-pair target was sized on.** The sizing record names no effort, and the two designs name different models:

- [`2026-12-06-reviewer-repo-access-rct.md`](../../../dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md), line 38: ``| claude-opus-5-5             | `codex`         |  732 |   23% |  28% |``. This row covers every codex model.
- Same file, lines 387-391: "In the dated ledger cut above, 171 of 732 codex findings under Opus were `wrong` (23.4%). For planning, restrict further to the specified codex model and count all dispatched attempts, including failures. From October 18 to the cutoff, 693 attempts produced 720 graded findings, 171 wrong." Line 398 sizes on "23% versus 13%".
- Same file, line 70: "The codex playbook pins `gpt-5.6-terra`". Line 217 enrolls "codex `gpt-5.6-terra`".
- [`2026-12-18-trial-reviewer-model-rule.md`](../../../dev_docs/designs/2026-12-18-trial-reviewer-model-rule.md), lines 242-243: "They were sized on the wrong-finding rates of `gpt-6.1-terra` and Gemini 4 Hydrogen High."

## Repo access

By default codex reads the diff alone. In a repo the owner opted in, `command codex` prints a line that runs [`scripts/coreview-codex-access.py`](../../../scripts/coreview-codex-access.py) instead: codex also gets a private copy of the reviewed commit, readable only through two tools (`list_files`, `read_file`) that refuse any path outside the copy. Its prompt tells it to open the code before it reports a claim about code outside the diff, and to mark the claim UNVERIFIED when it cannot. The other reviewers' input is unchanged.

**Opting in is the owner's step, never the agent's.** The owner writes `~/.claude/co-review-repo-access.json`:

```json
{ "<owner>/<name>": ["codex"] }
```

Removing the entry turns access off. Opting in means files of that repo beyond the diff can go to codex's provider. The [repo-access trial](../references/repo-access-trial.md) kept a consent list of its own in the same shape; it is not read here, so a repo in it still has to be opted in.

**Any doubt means the ordinary diff-only review.** That covers a `--post` review, a codex config that names its own provider or base URL, and any failure to make the copy or confirm the confinement before codex starts. codex is never skipped for it. The reason goes to `codex-access.json` in the run's saved state, which `label` reads for the `context` it records, and in an opted-in repo to the `command` call's or the dispatch's stderr too (a `--post` review is silent there). The script's header has the full rules.

**When a host such as T3 launches the reviewers,** its own codex cannot be confined, so in an opted-in repo `command codex --route <route>` moves codex to the command line, and only codex. That needs a codex command line that is installed, logged in through `auth.json` and lists the model. Without one, the host launches codex on the diff ([routes](../references/routes.md#codex-with-repo-access)).

If the harness refuses the `coreview-codex-access.py` line, render again with `command codex … --diff-only` and dispatch that. Render that line only to run it: rendering records the review as diff-only. The line is approved by `SKILL.md`'s `allowed-tools`, not by the rules below ([when that grant applies](../references/permissions.md#plugin-scripts)).

## Why a neutral cwd

**The sandbox does not cover hooks, and the cwd decides which hooks load.** `--sandbox read-only` binds the commands the model runs; it does not bind the lifecycle hooks codex runs around a session. Codex loads project hooks from a `.codex/hooks.json` in every directory from the cwd up to the git root, once that project is trusted ([config reference](https://developers.openai.com/codex/config-file/config-reference): "Untrusted projects skip project-scoped `.codex/` layers, including project-local config, hooks, and rules"; [advanced config](https://developers.openai.com/codex/config-file/config-advanced#hooks)). Dispatched from the reviewed checkout, the reviewed repo's hooks therefore run on the operator's machine with the operator's write access. One observed case: a repo `Stop` hook running `git status` under a 2-second timeout was killed mid-run and left a stale `.git/index.lock` in the operator's checkout.

The reviewer gains nothing from the repo cwd: it reads only the rubric and diff on stdin, and the pointer tells it not to explore. So the invocation assembles `<INPUT>` first, from absolute paths, then enters `<NEUTRAL>` and pipes the file in. Measured on codex-cli **0.174.0**, with a fixture whose `.codex/hooks.json` touched a marker file from `SessionStart`, `UserPromptSubmit`, `Stop` and `PreCompact`, and with that project trusted and hook trust bypassed so the hooks were eligible to fire:

| cwd                                                       | repo hooks fired                           | repo `AGENTS.md` read |
| --------------------------------------------------------- | ------------------------------------------ | --------------------- |
| the repo                                                  | `SessionStart`, `UserPromptSubmit`, `Stop` | yes                   |
| an empty dir, not in a git repo, under a parent `.codex/` | none                                       | no                    |
| an empty dir inside a git repo whose root has `.codex/`   | `SessionStart`, `UserPromptSubmit`, `Stop` | not measured          |

(`PreCompact` fires only on compaction, which a one-shot review never reaches.) The third row is the constraint: **`<NEUTRAL>` must sit outside every git repository**, because codex walks up to the git root and loads each `.codex/` on the way. `$HOME/.claude/…` qualifies unless your home directory is itself a git work tree, as some dotfiles setups make it; pick a path outside it then.

Two flags come with the neutral cwd:

- **`--skip-git-repo-check`** — codex refuses to run outside a git repository unless the directory is trusted, and `<NEUTRAL>` is neither ([non-interactive mode](https://developers.openai.com/codex/non-interactive-mode)).
- **`-c project_doc_max_bytes=0`** — turns off project `AGENTS.md` discovery: on the repo cwd above, it stopped a planted `AGENTS.md` from steering the reply. From an empty `<NEUTRAL>` there is nothing to discover, so this is the backstop for a `<NEUTRAL>` that is not empty, and it keeps this command equal to the control arm of the [reviewer repo-access trial](../../../dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md), which requires instruction discovery off wherever the CLI can turn it off.

There is **no flag that turns off project hooks alone**. `--disable hooks` turns off every hook, the operator's own `~/.codex/hooks.json` included, and `-c 'projects."<path>".trust_level=…'` is ignored as an unrecognized setting (measured), so project trust cannot be revoked per run. The cwd is the only lever.

## Invocation

The diff-only line, which [repo access](#repo-access) replaces in an opted-in repo and falls back to:

`mkdir -p "<NEUTRAL>" && cd "<NEUTRAL>" && cat "<input>" | codex exec --skip-git-repo-check --sandbox read-only -c project_doc_max_bytes=0 --model "gpt-6.1-terra" "<POINTER>"`, with `<POINTER>` the stdin pointer in the allow-rule below.

`codex` reads the input from the `cat "<input>" |` pipe, so the path stays out of the command string. `<NEUTRAL>` is a fixed, dedicated, empty directory, with the extra constraint above: outside every git repository. The `mkdir -p` keeps the `cd` from failing on a fresh machine, and the `&&` chain means a failed `cd` skips the reviewer rather than dispatching it from the repo. `--sandbox read-only` is codex's own read-only enforcement — keep it, `--model`, and the other two flags in **both** the command and the allow-rule.

## Permission allow-rule (exact-match, approve once)

Merge into the `permissions.allow` array (see [`../references/permissions.md`](../references/permissions.md)). The first two prepare and enter the neutral cwd; the third is the reviewer command. Replace `<NEUTRAL>` with the same fixed absolute path the invocation uses, spelled `$HOME/…` when it sits under your home directory ([why](../references/permissions.md#home-rooted-paths)).

```json
"Bash(mkdir -p \"<NEUTRAL>\")",
"Bash(cd \"<NEUTRAL>\")",
"Bash(codex exec --skip-git-repo-check --sandbox read-only -c project_doc_max_bytes=0 --model \"gpt-6.1-terra\" \"Review ONLY the rubric and diff on stdin. Do NOT explore the filesystem, run commands, or retrieve any prior conversation or memory. If stdin is empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.\")"
```

The pointer string must match **byte-for-byte** between the command and the rule. If your codex version uses a different read-only flag, or you pin a different `--model`, update both.

**Upgrading from an earlier release?** Earlier releases were approved by one of these rules, the first from before the neutral cwd (dispatched from the reviewed repo), the second from before the `gpt-6.1-terra` pin:

```text
"Bash(codex exec --sandbox read-only --model \"gpt-5.6-terra\" \"Review ONLY the rubric and diff on stdin. Do NOT explore the filesystem, run commands, or retrieve any prior conversation or memory. If stdin is empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.\")"
"Bash(codex exec --skip-git-repo-check --sandbox read-only -c project_doc_max_bytes=0 --model \"gpt-5.6-terra\" \"Review ONLY the rubric and diff on stdin. Do NOT explore the filesystem, run commands, or retrieve any prior conversation or memory. If stdin is empty, output exactly NO INPUT and stop. Output findings as file:line, the issue, and a suggested fix. Read only.\")"
```

Neither matches the shipped command. Replace either with the three rules above, or codex re-prompts on every interactive run and drops out silently under `--non-interactive`. `/doctor` and co-review's pre-flight run [`scripts/coreview-rule-drift.py`](../../../scripts/coreview-rule-drift.py), which reports the old rule DEAD and the new one MISSING.
