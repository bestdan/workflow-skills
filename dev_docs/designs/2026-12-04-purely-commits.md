---
created: 2026-12-04
status: proposed
---

# `purely` commits: review the commands, not the diff

_Design proposal, 2026-12-04. Not yet built. Extends
[graduated merge autonomy](2026-10-03-graduated-merge-autonomy.md)._

## Bottom line

Adopt the `purely` commit convention from Betterment's `coach` CLI, using our
own verifier. A `purely` commit declares, in its message, the commands that
produced it. A verifier replays those commands on the commit's parent and fails
unless the result is the commit's tree. Coach is not available on personal
repos, so this proposes `scripts/purely-verify.py`, a reimplementation of the
same check that accepts the same commit-message format.

It does two things here, built in this order:

1. **A review aid, with no effect on the tier.** Co-review and the owner read a
   verified commit's commands instead of its diff.
2. **A route to `auto` for approved recipes, gated on shadow data.** A PR made
   only of verified commits that each run a recipe listed in the base branch's
   merge policy is `auto` whatever paths it touches. Its landing route is
   deferred, and only its shadow count is built now (see
   [Decisions](#decisions)).

Do not expect much autonomy from the second part in this repo. In the 60 days
to 2026-12-04, every PR that changed `.github/copilot-instructions.md` also
changed the human-tier source it was generated from, and every `INDEX.md`
change rode with the record it indexes (see [Evidence](#evidence)). The case
for building the first part is review cost. The second part is cheap once the
verifier exists, and shadow counts decide whether it is ever switched on.

## The convention

Same format as coach, so the habit carries between work and personal repos. A
`purely:` line in the commit message, followed by one fenced block:

````
chore: regenerate the dev_docs indexes

purely:
```
scripts/dev-docs-layout.sh --write-index
```
````

A `purely` commit is exactly the output of its commands, nothing more and
nothing less. Merge commits cannot be `purely`. One block per commit.

## Verifier: `scripts/purely-verify.py`

A typed script with its test pair, per this repo's logic-in-typed-files rule.

```
python3 scripts/purely-verify.py --base-ref origin/main [--head HEAD]
```

For each commit in `merge-base(base, head)..head` whose message has a
`purely:` line:

1. Add a detached worktree at the commit's parent in a temp directory from
   `scripts/work-tmp.sh`.
2. Run the block with `bash -eo pipefail` from that worktree's root, with the
   repo's `mise.toml` tools on `PATH`.
3. Stage everything (`git add -A`, which respects `.gitignore`), compute
   `git write-tree`, and compare it with the commit's tree. So a commit that
   force-adds an ignored file cannot be `purely`: it shows as a mismatch.
4. Remove the worktree.

Output: one line per commit, `PURELY: ok <sha>`, `PURELY: mismatch <sha>
paths=<p1,p2>`, or `PURELY: error <sha> reason=<why>`, then a final `PURELY:
pass|fail count=<n>`. It exits 0 only when every `purely` commit is `ok`,
including when there are none. A malformed block (no fence, two blocks, a
`purely:` line in a merge commit) is an `error`, never a skip. That keeps it
failing closed: a commit that claims `purely` and cannot be checked counts as
a failure.

Reimplementing it costs about the same as wiring coach in, because the
algorithm is four steps. The test pair builds git fixtures with
`GIT_CONFIG_GLOBAL=/dev/null` and covers: a matching commit, an extra hand
edit, a missing output, a command that fails, a malformed block, a merge
commit, and a range with no `purely` commits.

## Use 1: the review aid (no tier effect)

- **Co-review** assembles reviewer input per commit, in place of today's
  single `gh pr diff`: the diff of each ordinary or unverified commit, and the
  command block and verifier line of each verified `purely` commit. An
  unverified or failed `purely` commit is reviewed as a normal diff, and the
  failure is a finding.
- **The hand-off** lists verified `purely` commits by command, so the owner
  reads `rg -l old | xargs sed -i '' s/old/new/g` instead of 400 changed
  lines.
- **No tier effect.** `merge-tier.py` still sees every changed path and line.
  An arbitrary command decides nothing: a sed rename across `skills/` changes
  agent behaviour, and its command is what the owner judges.

This is where the value is. Mechanical changes ride along inside ordinary
PRs: renames such as
[#1626](https://github.com/bestdan/workflow-skills/pull/1626) and
[#1631](https://github.com/bestdan/workflow-skills/pull/1631), the `INDEX.md` regeneration every new record
needs, and `.github/copilot-instructions.md` rebuilds.

## Use 2: recipes that reach `auto`

_The landing route is deferred (see [Decisions](#decisions)). Only the shadow
reason in rollout step 3 is built now._

A new merge-policy key, read from the base branch like every other key:

```yaml
purely_recipes:
  - scripts/dev-docs-layout.sh --write-index
  - python3 scripts/build-copilot-instructions.py
```

`merge-tier.py` gives a PR `auto` through this route only when all of these
hold:

- every commit in the PR is `purely`;
- each block, after trimming whitespace from each line, exactly equals one
  listed recipe;
- the `purely` check run on the PR's head concluded `success`. A skipped,
  neutral or missing result counts as not verified, unlike the lander's
  checks-green rule, which accepts `skipped` and `neutral`;
- the PR's merge-base is the base branch's tip when the lander judges it (see
  below);
- the PR's other demotions do not fire: title type, breaking change, hold
  label, `AGENT_LAND`.

The `auto` and `always_human` path rules and `size_cap` do not apply on this
route. That is the point: the output's location is not what needs judging, and
a listed recipe writes into always-human paths by design
(`build-copilot-instructions.py` writes `.github/copilot-instructions.md`). The
gate paths still demote on every route: `SELF_PATHS`, plus the two files this
design adds to it (below). A recipe whose output touches the gate is human,
like any other edit to it.

**Why all-`purely` PRs only.** A recipe runs whatever code its parent tree
holds. In a mixed PR, an earlier `auto`-tier commit could change the generator
(`scripts/dev-docs-layout.py` is under `scripts/**`), and a later recipe
commit would then write that generator's output into human-tier paths. In an
all-`purely` PR, the first commit runs on the base, and every later commit runs
on the base plus earlier verified recipe output. So every byte in the PR is
base content or the output of a listed recipe, which is what replaying the
whole sequence from the base would prove. Exempting files in mixed PRs, such as taking recipe
output out of `size_cap`, needs a provenance rule for which files only recipe
commits touched. That is left out until shadow data shows a need.

**Recipe output must be current against the base it lands on.** The verifier
proves each commit equals its recipe run on its parent, and so the PR on the
base it branched from, but the squash
lands on main as it is at merge time. Once main has moved, the landed tree is a
three-way merge of that output, not the recipe run on main. A stale regenerated
`INDEX.md` is the usual case. The checks-green rule does not cover it, because
the `protect-main` ruleset does not require branches to be up to date
(`strict_required_status_checks_policy: false`, read 2026-12-04), so the checks
may have run on an old merge ref. So the recipe route holds unless the PR's
merge-base is the base tip. A rebase re-runs the recipes, which is cheap.

**Recipes must be deterministic.** A recipe that resolves anything at run time
without a pin does not belong on the list. Nondeterminism shows up as a
verifier mismatch, which holds the PR. It cannot cause a wrong landing. One
listed recipe falls short of this: `scripts/dev-docs-layout.sh --write-index`
runs the agent-guidance plugin's checker, which CI fetches at `@main`
(`ci.yml`, "Fetch agent-guidance") and a laptop takes from its installed copy.
A change to that checker's index format can make CI and `just purely`
disagree, or make an older recipe commit stop verifying. That fails closed, so
the recipe stays on the list. If shadow data shows mismatches from it, pin the
fetch to a tag.

## Where verification runs

**CI, as a required check named `purely`,** in a new job in `ci.yml`. It runs
on every PR, and skips nothing for docs-only changes. It needs `fetch-depth: 0`
for the range, and the same `mise-action` step the gate uses.

A CI check can be stronger evidence than the `co-review` status, which the
merge-autonomy design accepts as self-attested: every agent holds the same
token. That token can also post a commit status named `purely`, and
`land-pr.py` today merges statuses and check runs of one name. So the result
has to come from the GitHub Actions app, not from the token. The required
`purely` check in `protect-main` names the Actions app as its integration, and
`land-pr.py` reads `purely` only from a check run by that app and ignores any
commit status of the same name. A user token cannot create check runs: GitHub
allows write access to checks only for GitHub Apps
([REST docs, check runs](https://docs.github.com/en/rest/checks/runs)). So
this closes the status route. A PR could edit the job to make it pass, but the job and
the verifier then run from the PR head, so both join `merge-tier.py`'s
`SELF_PATHS`, which demote on every route:

- `.github/workflows/ci.yml`. `.github/**` is always-human in the policy, but
  the recipe route skips policy path rules, so that alone does not protect it.
- `scripts/purely-verify.py`, which also joins `always_human`.

**`land-pr.py`** changes in three ways, all deferred with the landing route:

- one new hold, the merge-base check above, on the recipe route only;
- a changed read of `purely`: only the Actions app's check run counts, and a
  commit status of that name is ignored;
- three new inputs for `merge-tier.py`: the PR's commits with their messages,
  that check run's conclusion, and whether the merge-base is the base tip.
  Today `merge-tier.py` sees only files, title, body and labels.

Every check on the head must already be green, and the base branch's rulesets
make `purely` required.

**Locally**, `just purely` runs the verifier against `origin/main`.

**The squash** drops the commit messages, so the lander records what it
verified in the squash body: one `Purely-verified: <sha> <recipe>` trailer per
commit, next to the existing `Landed-by` and `Co-review-head` trailers.

## Evidence

From `git log` on `main`, 2026-10-05 to 2026-12-04: 327 non-release commits,
each a squash-merged PR.

- **Copilot instructions with no human-tier source.** None. The five PRs that
  changed `.github/copilot-instructions.md` or `.github/instructions/`
  ([#1262](https://github.com/bestdan/workflow-skills/pull/1262),
  [#1305](https://github.com/bestdan/workflow-skills/pull/1305),
  [#1450](https://github.com/bestdan/workflow-skills/pull/1450),
  [#1491](https://github.com/bestdan/workflow-skills/pull/1491),
  [#1541](https://github.com/bestdan/workflow-skills/pull/1541)) all also
  changed `AGENTS.md` or `CONTRIBUTING.md`, which are human tier anyway.
- **`INDEX.md` changes** ride with the record they index. Under
  `dev_docs/research/` and `dev_docs/decisions/`, the record and its index are
  both `auto` already, so the recipe route adds nothing there. Under
  `dev_docs/designs/` the record is human tier.
- **Standalone mechanical PRs.** Three dependency bumps from Dependabot
  ([#412](https://github.com/bestdan/workflow-skills/pull/412),
  [#1335](https://github.com/bestdan/workflow-skills/pull/1335),
  [#1446](https://github.com/bestdan/workflow-skills/pull/1446)). Each changed
  only `.github/workflows/ci.yml`, which no recipe produces and this design
  adds to `SELF_PATHS`, so none would have qualified.
- **Mechanical changes inside ordinary PRs.** Several PRs titled as renames
  ([#1414](https://github.com/bestdan/workflow-skills/pull/1414),
  [#1626](https://github.com/bestdan/workflow-skills/pull/1626),
  [#1631](https://github.com/bestdan/workflow-skills/pull/1631),
  [#1241](https://github.com/bestdan/workflow-skills/pull/1241)), and every PR
  that added a record. I have not measured what
  share of those diffs was mechanical. Use 1's shadow counter is meant to
  measure it.

So Use 2 has no PR to land in this repo's recent history. It may do better in
dotfiles or finplan, where lockfile and version-pin PRs are more common. I have
not measured either.

## Rollout

1. **Verifier and CI job.** `purely-verify.py` with its test pair, the `ci.yml`
   job, `just purely`, and the always-human entries. The check is not yet
   required.
2. **Review aid.** Co-review and the hand-off read verified commands. Agents
   that make a mechanical change commit it on its own as a `purely` commit:
   `/deliver-task`'s coder brief, and co-review's fix step when the fix is a
   formatter run.
3. **Shadow for Use 2.** `merge-tier.py` reports `would be auto via purely
   recipes` as a reason without changing the tier, and `merge-audit.py --mode
   shadow` counts it.
4. **Deferred (see [Decisions](#decisions)). Make `purely` required** in the
   `protect-main` ruleset
   ([merge autonomy, component 1](2026-10-03-graduated-merge-autonomy.md#1-review-complete-status-check-phase-0)),
   bound to the GitHub Actions app's integration.
   That needs the owner (`dli as-owner`), and Use 2 is switched on per repo
   only once its shadow count would meet the
   [graduation bar](2026-10-03-graduated-merge-autonomy.md#rollout): at
   least 30 would-land PRs per repo, none with a substantive owner change and
   none followed by a fix a gate could not have caught.

## Risks and what would reopen this

- **Commands are code.** The verifier executes what a commit message says, in
  CI and locally. On a fork PR that would run untrusted input, so the job runs
  only when the PR's head repository is this one
  (`github.event.pull_request.head.repo.full_name == github.repository`). On
  a fork PR the job reports `skipped`, and Use 2's success-only condition is
  what keeps that PR human.
- **A forged check run from another PR's workflow.** A same-repo PR runs its
  own version of the workflows, so it could add a job with `checks: write`
  that posts a check run named `purely`, as the Actions app, on another PR's
  head. The PR carrying that workflow is human tier, but its workflow runs
  before anyone reviews it. Accepted residual risk for now. The weekly
  landing audit should list any `Purely-verified` landing whose check run came
  from a workflow other than `ci.yml`.
- **Reading commands is still review.** Use 1 moves the owner's attention from
  400 lines to one, but a subtle `sed` is still subtle. The main agent, the
  reconciler and the owner can still read the full diff.
- **Agents stop splitting commits.** Use 1 works only if mechanical changes are
  committed apart from hand edits. If the shadow counter shows few `purely`
  commits after rollout step 2, the coder brief is not landing, and that is
  where to look.
- **Divergence from coach.** If coach's format changes, the commit habit will
  differ between work and personal repos. Track coach's `docs/purely.md` and
  stay compatible: same `purely:` marker, same single block, same `bash -eo
  pipefail` from the repo root.

## Decisions

- **Use 2's landing route is deferred** (owner, 2026-12-04). Rollout steps 1–3
  go ahead: the verifier, the review aid, and the shadow reason that counts
  would-be recipe PRs. The `auto` route in `merge-tier.py`, the new
  `land-pr.py` inputs and hold, and rollout step 4 wait. No PR in this repo's
  last 60 days would have qualified. What would reopen it: the shadow count
  reaching the graduation bar, or dotfiles or finplan showing a steady supply
  of recipe-only PRs.
- **`just fmt` is not a recipe; only the two generators are** (blind consult,
  85%). `just check` already fails on any tree `dprint` or `shfmt` would
  change, so on a main that passed the gate a `just fmt` commit can only be
  empty. The one large reformat, after a `dprint`, plugin or `shfmt` version
  bump, ships inside the bump PR, which edits human-tier `mise.toml` or
  `dprint.json`. So the recipe would only ever be a no-op, or a way for a
  rewrite of prompt text under `skills/` to skip review if gate enforcement
  lapsed. Crux: "whether a formatter-only diff can ever reach main without
  passing through a human-tier PR". `just fmt` stays useful under Use 1. If
  shadow data shows a generator whose output needs formatting, fix the
  generator or add a narrow recipe for that file, not `just fmt`.
