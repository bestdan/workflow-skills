# Permissions (approve once)

One-time human setup, done before the first `/co-review` run that dispatches a
local reviewer — the agent never executes this file. Each reviewer's own
exact-match rules live beside it in [`../reviewers/`](../reviewers/).

The reviewer command is **invariant**: everything that varies per PR (the diff and any reviewer-specific requests) travels in the `<INPUT>` file — reached on stdin with a fixed pointer argument, from a fixed neutral cwd (`codex` and `crush`; see [`reviewers/codex.md`](../reviewers/codex.md#why-a-neutral-cwd) and [`reviewers/crush.md`](../reviewers/crush.md)) or on stdin as the whole prompt (`copilot`), named by its fixed path inside the `-p` pointer (`agy`), or via `--prompt-file "<INPUT>"` from a fixed neutral cwd (`grok` — that cwd is load-bearing, not incidental; see [`reviewers/grok.md`](../reviewers/grok.md)) — so the command string never changes. Approve each reviewer **once** with an **exact-match** rule — no broad wildcard. Two layers of rules:

**Shared rules** (reading the input file, the timing stamps) — add once, they cover every reviewer:

```json
{
  "permissions": {
    "allow": [
      "Bash(cat:*)",
      "Bash(date:*)"
    ]
  }
}
```

<a id="plugin-scripts"></a>

**When the skill's own slash command opens the turn, the plugin's own scripts need no rule: `SKILL.md` grants them.** When the model invokes the skill instead — including from another command that lacks a matching grant — the grant does not apply; see below. Its `allowed-tools` front-matter grants only the lines the agent itself runs, each as `${CLAUDE_PLUGIN_ROOT}/scripts/<name>`:

- `co-review-round.py`, the round driver. It runs the pre-flights, guards, bot wait, scoring, recorder, stamp and status itself, so none of those scripts needs a grant.
- `coreview-reviewer-gate.py`, for the gates `launch` asks for.
- `coreview-input-lock.py`, which sits **inside** a dispatch line, at the head of the `agy` and `grok` chains. Where the grant does not apply it takes those two reviewers' dispatches down with it, as a denied `date` stamp does.
- `coreview-codex-access.py`, the whole of codex's line in a repo with [repo access](../reviewers/codex.md#repo-access). When it is denied, `launch --diff-only codex`, which the entry names, gives the ordinary line.
- `tree-drift-guard.sh`, for the tree check before a fix commit.
- `land-pr-shadow.sh`, for [shadow landing](shadow-landing.md).

`co-review-test-review.py` is left out on purpose. It runs commands that the reviewed repo names, on the PR's code, so your own rules and sandbox decide. See [test review](test-review.md#where-the-code-runs).

It grants `Bash(date:*)` for the timing stamps too, which is why that shared rule above matters only when the skill is reached without its command. The variable is substituted when the skill loads, so the grant follows the plugin into each new version directory and never goes stale. Where the grant does not apply, the only settings rule that fires is the full versioned path as SKILL.md renders it, which is absolute, not `$HOME`-spelled: `Bash(python3 "/Users/<you>/.claude/plugins/cache/workflow-skills/workflow-skills/<version>/scripts/co-review-round.py":*)`, the `installPath` in `~/.claude/plugins/installed_plugins.json`. It is per host as well as per release, for the reason the next paragraph gives.

A settings rule cannot do this. The matcher compares a prefix rule only up to a whole shell token, and the quoted script path is one token that includes the version (`"…/workflow-skills/2.70.4/scripts/preflight-cwd.sh"`). A rule that stops above the version segment matches nothing, with or without the opening quote; only a rule naming the full path does, and that dies at the next release. Measured with `claude -p --permission-mode default` and one rule at a time: `Bash("…/ws/ws/:*)` and `Bash(…/ws/ws/:*)` were denied, `Bash("…/ws/ws/1.0/scripts/x.sh":*)` was allowed. If your settings still carry a `…/workflow-skills/workflow-skills/:*` rule, delete it; it has never fired, and the drift checker reports it DEAD.

**Rules you can delete.** A full-path settings rule for a co-review script that is not in the list above, because the driver runs that script now. Also `Bash(gh pr diff:*)`, `Bash(gh pr view:*)`, `Bash(git diff:*)` and `Bash(git ls-remote:*)`, unless you want them for something else: this page used to ask for them, and the driver makes those reads now. Keep the rules for the listed scripts if you reach the skill without its command.

**The driver's rule covers its stamp and status posts.** `co-review-round.py prepare` posts the pending `co-review` status. `record` stamps the PR and posts the final status. `close` stamps it again with the evidence and can carry the pass to the fix commit. `abort`, or any phase that ends the round while its own pending status is still live, posts a failure. `test-review` posts one comment, in a repo whose base branch [asks for it](test-review.md). All of it is behind the PR guard, so a settings rule for the driver approves those posts too. It does not approve a push or a review: `push` and `post` only print the command, which keeps its own approval. `post` prints it only once you have approved the review, and `close` stamps a `--post` round only after finding that review on the PR.

<a id="pr-review-comments-outside-a-skill"></a>

**Calling `pr-review-comments.sh` outside a skill takes a full-path rule, one per release.** An agent that edits review comments with it directly, with no skill granting it, gets no `allowed-tools` grant, so the only settings rule that fires is the full versioned path, for the reason above: `Bash("$HOME/.claude/plugins/cache/workflow-skills/workflow-skills/<version>/scripts/pr-review-comments.sh":*)`. It stops matching at the next release and has to be rewritten then. No `rtk`-prefixed twin is needed: `rtk rewrite` leaves a command that starts with a script path unchanged (it exits 1, meaning no rewrite), so the matcher sees the path as typed.

**A model-invoked skill's grant is never applied; the slash command that opened the turn is what grants.** Measured on a probe plugin under `claude -p --permission-mode default`, 2 of 2 runs per row, with user settings excluded (`--setting-sources project` and the sandbox off — with sandbox auto-allow on, every row runs, including a script no skill grants, so the measurement says nothing):

| How the skill is reached                                                                  | Its script                                     |
| ----------------------------------------------------------------------------------------- | ---------------------------------------------- |
| Its own slash command; the skill grants the script                                        | ran                                            |
| The model invokes it with the Skill tool, `Skill(<plugin>:<skill>)` allowed               | denied                                         |
| A slash command whose `allowed-tools` lists `Bash`, then the Skill tool, 1 or 2 hops      | ran, with or without the skill's own grant     |
| A slash command whose `allowed-tools` lists the script's path, then the Skill tool, 1 hop | ran (measured only with the skill's own grant) |
| A slash command whose `allowed-tools` lists only `Skill`, or nothing, then the Skill tool | denied, even with the skill's own grant        |

So `/co-review` typed as a command runs under this skill's grant, and `/deliver-task` typed as a command covers co-review's review step through `commands/deliver-task.md`'s `allowed-tools: Bash`, which carries through both Skill hops. What stays uncovered is `/deliver-task` reached **without** its command — routed by the `task` skill from "pick up #<n>", or invoked by another skill. There each co-review script prompts in `default` mode and is denied silently under `claude -p`, and no grant in this plugin can reach it: the only grant that applies is the opening command's, and the model has no tool that opens one (a nested `claude -p "/co-review …"` would, and was not measured). Start it as `/deliver-task`, or run with `bypassPermissions` as `/auto-pilot` does. Interactive sessions were not measured.

**Per-reviewer rules** — each reviewer's own exact-match rule(s) (the review command, and the segments that prepare and enter a neutral cwd for `codex`, `crush` and `grok`) live in its file under [`reviewers/`](../reviewers/). `codex` has one more, [for `gpt-6.3-astra`](codex-model.md#allow-rule-for-astra-exact-match-approve-once). Add only the ones for the reviewers you use and copy them verbatim. Automatic CLI agy fallback requires the exact Hydrogen grant in the operator’s `~/.claude/settings.json` so a reviewed checkout cannot authorize a substitution. Merge everything into the `permissions.allow` array in `~/.claude/settings.json` (user-wide) or the repo's `.claude/settings.json` — don't overwrite an existing settings file.

<a id="home-rooted-paths"></a>

**Spell a home-rooted path `$HOME/…`, not `/Users/you/…` — in the rule _and_ in the invocation.** Claude Code's permission matcher compares the two strings **before** either is expanded, so a literal `$HOME` on both sides matches byte-for-byte and the shell expands it at exec time. That makes one rule correct on every machine, which matters for a settings file synced across hosts whose home directories differ: the literal form needs one rule per host, and each host then reports the others' as unusable. The two sides must agree on the _spelling_, not merely on the path they name — `$HOME/co-review-input` in the rule and `/Users/you/co-review-input` in the command are different strings and **do not match**. That mismatch fails in the worst way: under `/co-review --non-interactive` the dispatch is denied rather than queued, so the reviewer simply stops appearing in the run summary with nothing logged. **`~` is not a substitute**, and it fails differently: every path here is double-quoted, and a quoted tilde is never expanded, so `"~/co-review-input"` matches its rule byte-for-byte, is duly approved, and then names a literal `./~/…` directory that does not exist. [`../../../scripts/coreview-rule-drift.py`](../../../scripts/coreview-rule-drift.py) accepts either spelling and expands before checking whether the path resolves here, so a `$HOME` rule is not reported as drift.

Why this is narrow:

- The per-reviewer rules are **exact** — each authorizes only its one read-only review command with that exact prompt/flags, pinning the read-only posture into the approved string (see each reviewer file for the details: `codex --sandbox read-only` from a fixed neutral cwd outside any git repository, so the reviewed repo's `.codex/` hooks never load; `agy --sandbox --model …`; `copilot --no-ask-user --no-custom-instructions` with **no** `-p` and **no** `--allow-all-tools`/`--yolo`; `crush --cwd "<NEUTRAL>"`, which points it at the shipped `disabled_tools` config that pins its read-only posture, gated by a version match; `grok --cwd "<NEUTRAL>" --sandbox strict --permission-mode auto --tools read_file`, where the sandbox profile confines reads as well as writes and the tool allowlist is the only tool filter that was measured working, gated by a telemetry-pin check and a version match). None grant arbitrary runs of the agent. Edit the pointer, path, or flags and Claude Code re-prompts, so the approval can't silently come to mean something else. The pointer/flags must match **byte-for-byte** between the reviewer file's invocation and its rule — if you edit one, edit the other.
- The pre-flight gates need no rule of their own: `scripts/coreview-reviewer-gate.py` runs every probe and version check itself, and it is one of the [plugin scripts `SKILL.md` grants](#plugin-scripts). If it is denied, every gated reviewer skips the run. Exact-match probe rules from older releases (`Bash(agy models)`, `Bash(devin auth status)`, `Bash(crush --version)`, `Bash(grok --version)`) are dead and can be deleted. So is every `Bash(devin …)` rule: devin is retired as a reviewer, and the drift check cannot flag them because no reviewer file owns the `devin` binary any more. Keep the neutral-cwd `Bash(mkdir -p "<NEUTRAL>")` and `Bash(cd "<NEUTRAL>")` rules that devin's setup added: older releases had codex and devin share that directory and those two rules, so they are codex's live rules too.
- `Bash(date:*)` covers the `date +%s` stamps that open and close each reviewer's dispatch call and bracket the main agent's own review, which is how the run record's `duration_s` is measured ([`recording.md`](recording.md#timing-every-reviewer)). It only reads the clock; the stamp's redirect writes a file beside that reviewer's `<INPUT>`. It is not optional: the stamps share the dispatch call, and a call is approved only when every segment is, so without this rule the reviewer's dispatch is denied with them.
- `Bash("<installPath>/scripts/tree-drift-guard.sh":*)` covers the tree check before a fix commit. Use the versioned plugin path when invoking co-review from a command without the matching grant.
- `Bash(cat:*)` covers the `cat` that feeds each reviewer line its input. It only **reads**: a reviewer chain's sole write is a redirected temp file, and redirection targets aren't constrained by the rule.
- These do **not** cover custom `command:` agents from `.co-review.yml` — those are untrusted by design (see `SKILL.md` → Local reviewers) and must stay prompt-on-every-run. (A skill can self-grant its own fixed commands through `allowed-tools` front-matter, as `SKILL.md` does for the [plugin scripts](#plugin-scripts), but a plugin cannot ship `permissions` entries into your settings — so every rule on this page stays a manual one-time step per user.)
