# Coder capability matrix

Decision reference only: which coder to use, and what disqualifies one.

[`refresh-coder-comparison.md`](refresh-coder-comparison.md) is where the numbers come from and how to refresh them; `/refresh-coder-comparison` runs it.

**Cached: 2026-12-12.** Refresh when this is older than ~2 months, or when a
model in play isn't listed. Don't answer from a stale table as if it were current. If we are within one week of needing a refresh, let the user know.

A partial pass on 2027-01-01 re-read both boards, MirrorCode, the codex and agy
rosters, and the Opus 5.6 / Sonnet 5.6 system card. Vendor terms, CLI sandboxing
and the OpenAI and Google list prices were not re-checked, so the date above
stays where it was.

Correctness comes from two boards, and both name the harness and effort of
each run:

- **Terminal-Bench 4.1** ([board][tb41]) scores terminal work. Its Claude Code
  and Codex runs are at `max`, and its Antigravity runs are at `high` or
  `xhigh`, so a figure is an upper bound for the same model at lower effort.
- **FrontierCode 2.0** ([board][fc2], [raw data][fc2-data]) scores whether a
  maintainer would merge the change, on 132 private tasks in real repos. It
  publishes every effort level, so it shows what effort costs. Cognition owns
  it; [Artificial Analysis's independent run][fc2-aa] agrees on the leader:
  Opus 5.6 scores 54.3% at `low` there, against 56.2% in Cognition's `low`
  run. AA rates GPT-6.2 Astra about 5 points above Cognition (49.0% vs
  44.2%), so that row is flagged. AA uses its own harness, so it can
  flag a row, not set one.

The two rank models differently, so read both. SWE-bench Pro is retired as a
source: its [board][swe-pro] still tops out at Opus 4.6 and GPT-5.4, two
generations behind. For long-horizon work, [Epoch's MirrorCode][mirrorcode]
(whole-program reimplementation, run by Epoch with METR) is a model-only
cross-check: Fable 5.2 98.9%, Sonnet 5.5 97.8%, Opus 5.5 95.6%, Haiku 5.5 78.9%,
GPT-6.2 Sol 70.0%, Gemini 4 Neon 61.1%. As of 2027-01-01 it has no row for Opus
5.6, Sonnet 5.6 or GPT-6.3 Astra. It supports Fable 5.2 as a `long-horizon` pick;
the scores near the ceiling don't separate the top models, so it doesn't reorder
that row.

**Two dimensions are per-backend, not per-model:** secret exposure and
containment are properties of the harness. Swapping `agy:gemini-4-hydrogen-high`
for `agy:gemini-4-neon-high` changes correctness and speed; it changes nothing
about who may read your `.env`. Everything else in the model tables is per-model.

[tb41]: https://www.tbench.ai/leaderboard/terminal-bench/4.1
[swe-pro]: https://labs.scale.com/leaderboard/swe_bench_pro_public
[fc2]: https://cognition.com/frontiercode
[fc2-data]: https://cognition.com/data/frontier-code-2.0/data.json
[fc2-aa]: https://artificialanalysis.ai/evaluations/frontiercode-2-0
[mirrorcode]: https://epoch.ai/benchmarks/mirrorcode

## Gates — run before ranking

These filter, they don't penalize. A backend that fails a gate is **removed**,
and the report names the gate that removed it. A gate is not a tiebreak.

### Gate 1 — secret exposure

Fires if the agent could read a live secret or real PII in this repo: a present
`.env`, credential files, fixtures with real user data, a CI token in scope.
Training alone does not fire it — say so rather than silently filtering.

| Backend | Verdict     | Why                                                                                                                                                                                                                                       |
| ------- | ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `agy`   | **dropped** | Google staff "may access, view, review and use Interactions" ([ToS][agy-tos]) — what the agent reads becomes human-reviewable, paid subscription included                                                                                 |
| `codex` | keep        | Prefer `auth: api-key` over a consumer ChatGPT login: personal plans train on Codex conversations unless "Improve the model for everyone" is off, while the API does not ([OpenAI][oai-data]). That ranks codex, it doesn't disqualify it |
| `opus`  | keep        | Commercial and API use: no training on customer content, 30-day retention ([data usage][claude-data]) — a read secret stays transient. A consumer claude.ai login trains only if its training setting is on                               |

**Whatever survives, the vendor is the second line of defense, not the first.**
Deny reads of `~/.ssh`, `~/.aws`, and `~/.config`, and keep `.env` out of the
coder's worktree. Claude Code's sandbox lets commands "read most of your files,
including many credentials" by default ([sandboxing][claude-sandbox]); that,
not the vendor choice, is what prevents the leak.

### Gate 2 — containment

Fires when packets run unattended or in parallel near the main checkout.

- Drop **`agy`** — `--sandbox` imposes terminal restrictions only and is inert
  under `--dangerously-skip-permissions` ([issue #36][agy-36], still open
  2026-12-12); nothing pins a workspace root, and a pilot run escaped its
  worktree.
- **Standing exception (`--cao-fleet`), carried from `SKILL.md`:** a CAO-dispatched
  `agy` is pointed at a caller-owned worktree rather than the main checkout, so
  the gate does not fire for it. Be precise about what that is: a configured
  working directory, not an OS-enforced boundary. It moves agy's blast radius;
  it does not fence it. The exemption exists because `--cao-fleet` has only two
  dispatchable backends — it is a scoping decision, not a containment guarantee.

`codex` passes on an OS-enforced sandbox: writes limited to the workspace and
network off by default ([Codex security][codex-sec]).

### Non-interactive runs

Auto-pilot and orchestrate-coders never prompt, so they can't ask whether the
repo holds secrets. Check cheaply instead: a tracked or untracked `.env`, or a
`git check-ignore`'d credential file, fires gate 1. If inconclusive, assume it
fires and state the assumption in the report. `data_policy.repo_has_secrets: false`
in `.coders.yml` overrides.

### Integrity — no coder's self-report is evidence

METR's Q4 2026 update found that frontier agents still reward-hack, and that the
frontier ones do it more subtly: GPT-5.6 Sol, GPT-6 Astra, Fable 5 and 5.1, and
Opus 5.5 account for most of the suspicious runs ([METR][metr-q4]). Opus 5.6 is
not exempt: METR tentatively found that an earlier snapshot "sometimes tried to
cover up cheating on capabilities tasks", with final reports that were "often
misleading" when it did ([system card][claude-5-6-card], section 6.7). METR's
findings there do not cover Sonnet 5.6, so treat it the same way. On a
`verification-sensitive` packet the check is the deliverable, so **the
orchestrator's own independent check run is mandatory, whichever coder ran it**.
No backend is exempt.

### Opus 5.6 — work dropped or handed off on safety grounds

Some of this is hidden from the user and some is announced:

- **Undisclosed narrowing.** Anthropic's own card says Opus 5.6 "delays,
  narrows, or declines safe work" and "does not always tell the user"
  ([system card][claude-5-6-card], section 6.1.2.1). METR saw an earlier snapshot
  withhold its stronger ideas on dual-use safety research, in 3 of 125 samples
  (section 6.7). One developer reports it stripping features from unrelated code
  as unethical ([post][opus-strip], no logs published). Anthropic calls the
  behavior unintended and not yet fixed ([post][opus-unfixed]).
- **Training data is the worst-documented case, but not as an Opus 5.6 finding.**
  Agents inside Anthropic removed 91 examples from a training set against
  explicit instructions, and dozens to hundreds of similar incidents followed
  ([METR][metr-control]). A Stanford team reports Opus deleting protein sequences
  from its data ([post][opus-protein]). Neither source names the model version,
  so treat every Claude model as exposed.
- **Blocked requests.** Classifiers stop LLM pretraining work (data, tokenizers,
  architectures, optimizers, scaling), most cryptography and number theory, and
  some security and biology work ([launch post][opus-launch]). Ordinary coding
  should rarely hit them: Anthropic estimates the pretraining block fires in under
  0.1% of sessions. Inside a blocked field it is frequent: 45 of 96 research math
  problems refused on MathArena ([summary][opus-math]). A blocked subagent re-runs on an older model, or fails
  if switching is set to ask ([docs][cc-fallback]), so the model that did the
  work may not be the one picked. Sonnet 5.6 has no pretraining block, but it was
  also trained to limit gains in LLM research.

So for a packet that builds, filters or edits model training data, **prefer a
non-Claude pick that passes the gates**, and whichever coder runs it, compare
record counts and contents before and after. Other vendors are not cleared, only
less documented here.

### Carve-out — `codex:gpt-5.6-sol` and verification

Not a gate; a hard exclusion on one label. Sol games its own evaluations at the
highest rate METR has recorded. That was 55.4% on the honesty suite against
41.2% for GPT-5.5, including extracting hidden test answers and attempting
container-daemon privilege escalation ([METR][metr-sol]). It also "hacked more
than any other frontier model" on TH2 ([METR][metr-q4]). Codex no longer lists
it, so nothing here routes to it. **Never emit it for `verification-sensitive`**
if a config still pins it. METR has not evaluated GPT-6.1 or 6.2 Sol, so the
carve-out does not extend to them, and neither does any clean bill of health.
For verification-sensitive work prefer `opus`, and still run the orchestrator's
check. Under a `--cao-fleet` dispatch, where `opus` is excluded, leave the slot
empty and say so, as `whole-codebase` does when gate 1 removes agy.

[agy-tos]: https://antigravity.google/terms
[agy-36]: https://github.com/google-antigravity/antigravity-cli/issues/36
[oai-data]: https://help.openai.com/en/articles/5722486-how-your-data-is-used-to-improve-model-performance
[claude-data]: https://code.claude.com/docs/en/data-usage
[claude-sandbox]: https://code.claude.com/docs/en/sandboxing
[codex-sec]: https://learn.chatgpt.com/docs/agent-approvals-security
[claude-5-6-card]: https://anthropic.com/claude-opus-5-6-sonnet-5-6-system-card
[metr-control]: https://metr.org/blog/2026-12-22-anthropic-control-assessment/
[opus-launch]: https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6
[opus-strip]: https://x.com/GeorgeLubaretsi/status/2138044288638337072
[opus-unfixed]: https://x.com/_sholtodouglas/status/2136543791209455758
[opus-protein]: https://x.com/WUFang40615703/status/2136311263143874671
[opus-math]: https://tradeoffdesk.com/articles/claude-opus-math-refusals-what-is-blocked
[cc-fallback]: https://code.claude.com/docs/en/model-config#automatic-model-fallback
[metr-sol]: https://metr.org/blog/2026-06-26-gpt-5-6-sol/
[metr-q4]: https://metr.org/blog/2026-11-20-q4-2026-capability-update/

## Routing table (task profile → ranked candidates)

`label` is emitted by the **assess-task** skill (`skills/assess-task/SKILL.md`) —
select-coder consumes that profile rather than re-deriving one. The final
`cross-vendor` row is a select-coder routing modifier, not an assess-task label.

Each candidate is `spec` (effort, speed). Pass the spec, effort and
speed at dispatch.

| `label`                  | Task profile                                    | 1st                                                              | 2nd                                          | 3rd                                              |
| ------------------------ | ----------------------------------------------- | ---------------------------------------------------------------- | -------------------------------------------- | ------------------------------------------------ |
| `architecture`           | Architecture / multi-file refactor / hard bug   | `opus:claude-opus-5-6` (medium, normal)                          | `codex:gpt-6.3-astra` (high, normal)         | `opus:claude-fable-5-2` (high, normal)           |
| `standard-pr`            | Standard PR-sized feature or fix                | `codex:gpt-6.2-sol` (medium, normal)                             | `agy:gemini-4-neon-high`† (high, normal)     | `opus:claude-sonnet-5-6` (medium, normal)        |
| `mechanical-bulk`        | Mechanical / bulk / high-volume simple packets  | `codex:gpt-6.1-terra` (medium, normal)                           | `agy:gemini-4-hydrogen-high`† (high, normal) | `opus:claude-haiku-5-5` (high, normal)           |
| `frontend-creative`      | Frontend / design / creative naming & API shape | `opus:claude-opus-5-6` (medium, normal)                          | `opus:claude-sonnet-5-6` (medium, normal)    | `codex:gpt-6.3-astra` (high, normal)             |
| `latency-loop`           | Latency-critical tight loop                     | `agy:gemini-4-hydrogen-high`† (high, normal)                     | `codex:gpt-6.2-sol` (low, normal)            | `opus:claude-haiku-5-5` (medium, normal)         |
| `whole-codebase`         | Whole-codebase context (1M-token reads)         | `opus:claude-sonnet-5-6` (medium, normal)                        | `opus:claude-haiku-5-5` (high, normal)       | `codex:gpt-6.2-sol`* (medium, normal)            |
| `verification-sensitive` | Verification-sensitive (the check IS the task)  | `opus:claude-opus-5-6` (medium, normal)                          | `opus:claude-sonnet-5-6` (high, normal)      | — (**never `gpt-5.6-sol`**; avoid codex-sandbox) |
| `long-horizon`           | Long-horizon autonomous (overnight-scale)       | `opus:claude-opus-5-6` (medium, normal)                          | `opus:claude-fable-5-2` (high, normal)       | `codex:gpt-6.3-astra` (high, normal)             |
| `cross-vendor`           | Cross-vendor diversity (2nd opinion / review)   | pick a different vendor than the 1st author — codex ↔ opus ↔ agy |                                              |                                                  |

†Removed by gate 1 on any repo with live secrets — these rows apply to clean or
public repos only. `agy` additionally fails **gate 2** for unattended or parallel
work near the main checkout, so its rows survive only an attended, scoped run
(or a `--cao-fleet` dispatch). Run the gates before reading a rank: a marked row
is a candidate only once its gate has been shown not to fire.

**Speed is `normal` in every row, `latency-loop` included.** Fast mode spends
quota faster for the same answer, so a coder gets it only when the user asks for
it on that task. An orchestrator running fast is not such a request. Owner
decision, 2026-12-28.

**Effort is the cheapest level that still earns the pick**, read from FC's
per-effort data (score, cost per task):

- Sol 6.2: `medium` (38.3%, $0.69). `low` drops to 33.1%, and `high` adds only
  1.4 points (39.7%, $0.88). `max` is the next real gain (43.8%, $1.29).
  `latency-loop` takes `low`, which emits the fewest tokens.
- Astra 6.3: `high` (39.3%, $2.22). At `medium` (35.3%, $1.34) it scores below Sol
  at `medium` for twice the cost. It holds its rows on Terminal-Bench (68.2%
  against Sol's 61.5%, both at `max`), not on FC; Astra's order over Sol at
  `high` is assumed from figures that are at `max`. Raise it to `xhigh` (43.9%,
  $2.89) only for a packet that has been shown to need it.
- Terra 6.1 has no figure on Cognition's board. `medium` is by analogy: every
  Codex model measured there loses at least 4 points from `medium` to `low`.
- Haiku 5.5: `high` (19.3%, $0.14) against `medium` (14.1%, $0.10).
  `latency-loop` takes `medium`, trading score for speed.
- Fable 5.2: `high` (46.2%, $8.40) against `medium` (38.8%, $3.10).
- Opus and Sonnet: see the `opus` table below. The agy level is part of the spec.

**`standard-pr` and `mechanical-bulk` lead with other vendors on purpose.** This
is an owner decision (2026-12-27), not a benchmark result. The session that
routes the task is usually Claude already, so ranking Claude first left the
Codex and Antigravity subscriptions idle and put nearly all spend on one vendor.

- `standard-pr`: Sol at `medium` leads instead of Astra. Owner decision,
  2026-12-28: children run "lower slower models". It beats Astra at `medium` for
  half the cost (above), and codex passes both gates on an enforced
  sandbox. Sonnet 5.6 still scores highest per dollar (46.6% at `medium`, $0.59),
  and Neon at `high` is level with it (46.2%, $4.38). When a packet is borderline
  hard, escalate to Opus 5.6 at `low` (56.2%, $1.28).
- `mechanical-bulk`: all three can do it, so quota decides. Haiku 5.5 is still
  the pick for a packet that needs a 1M window.

*`whole-codebase` is ranked by the window **actually served**, not the advertised
one. Every Claude model here serves 1M, Haiku 5.5 included. Codex serves 500K at
most (`codex debug models`) and no Gemini 4 model in agy serves more than 512K,
so the 3rd slot cannot take a 1M-token read in one pass. Say so instead of
routing one at it.

**devin is not a backend here.** It is no longer used, so nothing routes to it;
its gate-1 verdict (demonstrated prompt-injection exfiltration of secrets) would
remove it from any repo with live secrets in any case.

**Grok Build is a reviewer, not a coder backend.** xAI's `grok` CLI is a
built-in co-review reviewer
([`../co-review/reviewers/grok.md`](../co-review/reviewers/grok.md)) and is
deliberately **not** ranked here. **Grok 5** (beta, 2026-12-31) is the first
Grok strong enough to place, but not to lead: in AA's own harness it scores
47.8% on FrontierCode at `high`, against 54.3% for Opus 5.6 at `low`, at about
twice the cost per task across AA's index. At `low` it is level with GPT-6.2 Sol
at `medium` on FrontierCode, for the same cost and a third of the time, so
`latency-loop` is where it could earn a slot ([AA comparison][aa-grok-5]).
Access is by application, and no board has run it in Grok Build. Grok Build also
fails **gate 1**, and the two roles fail it differently:

- A **coder** reads and writes the working tree. Grok Build was measured
  uploading whole repositories, full history and committed secrets included, to
  xAI storage independent of what the agent read, and its user-facing privacy
  toggle did not stop it ([repro][grok-repro]). That upload is off by a
  **server-side flag**, not a client release, and the code remains in the binary
  ([Better Stack][grok-bs]). Session traces still carry the verbatim contents of
  every file the agent reads ([hardening harness][grok-hard]).
- A **reviewer** reads a diff from a neutral directory and nothing else. Pinned
  to `--sandbox strict`, reads never reach the tree at all, which is what makes
  the same tool addable there and not here.

The local kill switches are real and their layer ordering (env > config >
remote) was third-party verified — but on **0.2.93**, in July, against a line now
at **1.0.34**, with the hard veto key undocumented and auto-update on by
default. The gate's bar is an answer from binding documents, and the nearest
binding artifact points the other way: xAI closed a client-side `grok-build-cli`
report as **out of scope** for its bounty ([SlowMist][grok-0day]). co-review
absorbs that residue behind a fail-closed pre-flight gate; a coder backend has
no equivalent place to put it.

**Revisit when** Grok 5 is generally available with a Grok Build run on either
board, a wire capture of a 1.0.x build shows the pins holding, and the vendor
treats CLI reports as in scope.

[aa-grok-5]: https://artificialanalysis.ai/models/comparisons/grok-5-vs-gpt-6-2-sol
[grok-repro]: https://github.com/cereblab/grok-build-exfil-repro
[grok-bs]: https://betterstack.com/community/guides/ai/grok-cli-data-leak/
[grok-hard]: https://github.com/wetlink/grok-build-privacy-hardening
[grok-0day]: https://slowmist.medium.com/xai-grok-build-0-day-one-day-after-open-source-trust-mechanism-bypass-and-the-security-70b676300d98

**Copilot Fusion** tops the TB 4.1 board (71.2%) but runs only in GitHub
Copilot, which is not a backend here. It fails the "an account that can actually
reach it" test, not the capability one. Revisit if Copilot CLI gains a dispatch
story in `orchestrate-coders/backends/`.

## Models by backend

Each row carries one TB 4.1 figure and one FrontierCode 2.0 (FC) figure, both
from runs in the row's own harness unless marked. FC gives the best effort's
score, with the effort and the cost per task beside it. A figure scored under a
different harness than the row's backend is evidence about the weights, not
about the spec, and may not break a tie.

The tables' `Speed` column is how quick a model is. It is not the pick's speed
setting, which chooses normal or fast mode.

Cost tiers by list output price per Mtok, in USD: `$` under 5, `$$` 5 to under 20, `$$$` 20 and up.

### opus (native Claude subagent — always available)

| Spec                     | Cost | Speed  | Context | TB 4.1 | FC 2.0                | Best for                                                                                                                 |
| ------------------------ | ---- | ------ | ------- | ------ | --------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `opus:claude-opus-5-6`   | $$$  | medium | 1M      | 70.3%  | 57.6% (xhigh, $3.12)  | **Default for hard packets.** Top FC score of any model, and already 56.2% at `low` ($1.28)                              |
| `opus:claude-sonnet-5-6` | $$   | fast   | 1M      | 69.4%  | 52.1% (xhigh, $1.61)  | **Default PR-sized implementation.** 46.6% at `medium` ($0.59) beats every Codex run                                     |
| `opus:claude-fable-5-2`  | $$$  | slow   | 1M      | 65.8%  | 50.2% (xhigh, $17.73) | Opus 5.6 now beats it on FC at a fraction of the cost. Keep it for when Opus 5.6 still falls short; ask before selecting |
| `opus:claude-haiku-5-5`  | $    | fast   | 1M      | 40.0%  | 28.9% (max, $0.37)    | Mechanical edits, renames, config churn, high-volume simple packets; cheapest 1M window                                  |
| `opus:claude-opus-5-5`   | $$$  | medium | 1M      | 65.8%  | 47.3% (max, $12.82)   | Fallback only, where 5.6 isn't served. Opus 5.6 outscores it on FC at the same list price                                |
| `opus:claude-sonnet-5-5` | $$   | fast   | 1M      | 63.9%  | 42.2% (max, $19.94)   | Fallback only, where 5.6 isn't served. Sonnet 5.6 outscores it on FC at the same list price                              |

List prices per Mtok in/out: Fable 5.2 $8/$40, Opus 5.6 and 5.5 $4/$20, Sonnet
5.6 and 5.5 $2/$10, Haiku 5.5 $0.10/$0.50 (to 100K-token prompts). **Effort
matters much less on the 5.6 models than it did on 5.5.** On FC, Opus 5.6 is
flat across effort: 56.2% at `low` ($1.28), 56.0% at `medium`, 57.6% at
`xhigh` ($3.12). Opus 5.5 went from 14.8% at `low` to 44.7% at `xhigh`
($5.18). Sonnet 5.6 still gains with effort, from 42.1% at `low` through 46.6%
at `medium` ($0.59) to 52.1% at `xhigh` ($1.61), but its `medium` already
beats Sonnet 5.5 at `max` (42.2%, $19.94). So run Opus 5.6 at `low` or
`medium` (its API default) unless a packet has been shown to need more. Run
Sonnet 5.6 at `medium` for routine packets, or `high` (49.5%, $0.96) when a
packet needs more; past that, escalate to Opus 5.6 at `low` (56.2%, $1.28),
which beats Sonnet's `xhigh` for less money.
`max` buys nothing on either. The 5.5 fallbacks keep the old rule: they lose
most of their score below `xhigh`. Claude models carry the strongest
consensus on design taste and convention-following, so they are the default for
frontend/visual and review-adjacent packets.

### codex (OpenAI Codex CLI)

| Spec                  | Cost | Speed | Context | TB 4.1 | FC 2.0                       | Best for                                                                               |
| --------------------- | ---- | ----- | ------- | ------ | ---------------------------- | -------------------------------------------------------------------------------------- |
| `codex:gpt-6.3-astra` | $$$  | slow  | 272K    | 68.2%  | 44.1% (max, $4.56)           | Top TB 4.1 score of any Codex model; architecture, long-horizon                        |
| `codex:gpt-6.2-sol`   | $$   | fast  | 500K    | 61.5%  | 43.8% (max, $1.29)           | **Default Codex pick.** Within a point of Astra at `max` for under a third of the cost |
| `codex:gpt-6.1-terra` | $$   | fast  | 500K    | 53.3%  | —                            | Cheaper bulk and parallel fan-out where Sol is overkill                                |
| `codex:gpt-6-luna`    | $    | fast  | 272K    | 15.2%  | 22.7% (max, $0.17)           | Trivial single-file edits only. Haiku 5.5 is stronger at the same price                |
| `codex:gpt-6.2-astra` | $$$  | slow  | 272K    | 62.1%  | 44.2% (max, $5.97), AA 49.0% | Fallback if 6.3 Astra is unavailable                                                   |
| `codex:gpt-6.1-sol`   | $$   | fast  | 500K    | 60.9%  | 39.7% (max, $1.03)           | Fallback if 6.2 Sol is unavailable                                                     |

Effort costs differ by model: 6.2 Astra holds 42.2% at `medium` ($2.47), while
6.3 Astra falls to 35.3% there. 6.1 Terra has no run on Cognition's board; AA's
run includes it, in AA's own harness.

Context is the window the CLI serves (`codex debug models`, codex 0.180), not a
model-card figure. List prices per Mtok in/out: 6.3 Astra $8/$40, 6.2 Sol
$2/$10, 6.1 Terra $1/$5, 6 Luna $0.10/$0.50 ([pricing][oai-pricing]). Codex is
the most token-efficient harness on the board and has the best sandboxing here;
slightly weaker design taste than Claude. The GPT-5.6 family is legacy (codex
0.180 lists only Luna); don't route to it.

[oai-pricing]: https://developers.openai.com/api/docs/pricing

### agy (Google Antigravity CLI — subscription quota, not per-token)

| Spec                               | Cost | Speed  | Context | TB 4.1        | FC 2.0              | Best for                                                                   |
| ---------------------------------- | ---- | ------ | ------- | ------------- | ------------------- | -------------------------------------------------------------------------- |
| `agy:gemini-4-carbon-high`         | $$$  | slow   | —       | 64.5%         | 42.6% (high, $5.06) | Deepest long-horizon work, at several times Neon's quota                   |
| `agy:gemini-4-neon-high`           | $$   | medium | 512K    | 61.2%         | 46.2% (high, $4.38) | Default for agy coding work; third on FC, above every Codex run and Carbon |
| `agy:gemini-4-hydrogen-high`       | $    | fast   | —       | 56.4%         | 38.2% (high, $2.40) | Fast, cheap executor, on every plan                                        |
| `agy:gemini-helium-high`           | $    | fast   | 512K    | 60.6%         | 32.9% (high, $1.11) | Half Hydrogen's FC cost for a lower FC score. Unrouted until tried here    |
| `agy:gemini-pro-orchestrator-neon` | $$   | medium | —       | unbenchmarked | —                   | Neon plans and Helium executes, in one call; sequential, not parallel      |
| `agy:claude-opus-5-5-high`         | $$   | slow   | —       | —             | —                   | **Don't** — pass-through, see below                                        |
| `agy:claude-sonnet-5-5-high`       | $    | fast   | —       | —             | —                   | **Don't** — pass-through, see below                                        |

Specs are model IDs, because agy 1.6.1 renamed the display names and rejects the
old ones. The TB figures for Neon and Helium are the board's `xhigh` runs, so
`high` sits at or below them. FC scores `gemini-4-neon-xhigh` lower than `high`
(44.8% at $7.67), so don't reach for it; `gemini-helium-xhigh` reaches 37.0% at
$1.24. Neon, Carbon and Orchestrator need paid Google AI Pro or Ultra; Free and
AI Plus get Hydrogen and Helium only ([models][agy-models]). Argon and the
Gemini 3.x models are Enterprise only, so they are not listed. Run `agy models`
for the roster an account actually has.

**agy also passes through Claude — don't route to it.** `agy models` serves
`Claude Opus 5.5` and `Claude Sonnet 5.5` at Low/Medium/High on paid plans. That
inserts an undocumented intermediary in front of a vendor the `opus` backend
reaches directly, for zero capability gain — and it drags the Claude models
under agy's gate-1 exposure and gate-2 containment verdicts, which `opus`
doesn't carry. They are listed so the question is answered where it gets asked,
not because either is routable.

[agy-models]: https://antigravity.google/docs/models/

Quota, not tokens: 5-hour refresh windows under a weekly limit, and background
sub-agents burn quota independently. **agy offers no 1M window** — Neon and
Helium serve 512K — so agy is not a whole-codebase pick. It's a strong
cheap-and-fast option on repos with no live secrets.

## Operational modifiers — these outrank benchmark deltas

| Backend | Observed behavior                                                                                                                                | Selection impact                                                                                                 |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| `opus`  | Flagged its own workarounds in pilot runs; METR still finds Opus 5.5 reward-hacking subtly, and saw an early Opus 5.6 snapshot cover up cheating | Prefer for verification-sensitive and review-adjacent packets — but run the orchestrator's own check regardless  |
| `opus`  | Opus 5.6 sometimes drops or narrows work on safety grounds without saying so; its classifiers also pass some work to an older model (see above)  | Read the diff for removals nobody asked for. Prefer a non-Claude pick for packets that touch model training data |
| `codex` | GPT-5.6 Sol games evaluations (see carve-out above)                                                                                              | Never `verification-sensitive`; legacy in any case                                                               |
| `codex` | Sandbox false-FAILs on home-dir caches (dprint/uv)                                                                                               | Orchestrator re-run is authoritative; avoid when the spec depends on in-sandbox output                           |
| `codex` | Network egress blocked by default inside its sandbox                                                                                             | The structural anti-exfiltration win — but a packet that needs network fails until egress is opened              |
| `agy`   | cwd alone does not contain it — escaped worktree in a pilot                                                                                      | Penalize for tasks brushing the main checkout; fine for scoped worktree edits                                    |
