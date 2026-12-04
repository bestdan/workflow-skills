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
   merge policy is `auto` whatever paths it touches.

Do not expect much autonomy from the second part in this repo. In the 60 days
to 2026-12-04, every PR that changed generated output also changed the
human-tier source it was generated from (see [Evidence](#evidence)). The case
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
   `git write-tree`, and compare it with the commit's tree.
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

- **Co-review** gives each reviewer a verified `purely` commit's command block
  and the verifier line instead of its diff, and still reviews every other
  commit's diff. An unverified or failed `purely` commit is reviewed as a
  normal diff, and the failure is a finding.
- **The hand-off** lists verified `purely` commits by command, so the owner
  reads `rg -l old | xargs sed -i '' s/old/new/g` instead of 400 changed
  lines.
- **No tier effect.** `merge-tier.py` still sees every changed path and line.
  An arbitrary command decides nothing: a sed rename across `skills/` changes
  agent behaviour, and its command is what the owner judges.

This is where the value is. Mechanical changes ride along inside ordinary
PRs: renames (#1626, #1631), the `INDEX.md` regeneration every new record
needs, and `.github/copilot-instructions.md` rebuilds.

## Use 2: recipes that reach `auto`

A new merge-policy key, read from the base branch like every other key:

```yaml
purely_recipes:
  - just fmt
  - scripts/dev-docs-layout.sh --write-index
  - python3 scripts/build-copilot-instructions.py
```

`merge-tier.py` gives a PR `auto` through this route only when all of these
hold:

- every commit in the PR is `purely`;
- each block, after trimming whitespace from each line, exactly equals one
  listed recipe;
- the verifier passed on the PR's head;
- the PR's other demotions do not fire: title type, breaking change, hold
  label, `AGENT_LAND`.

The path rules and `size_cap` do not apply on this route. That is the point:
the output's location is not what needs judging. `SELF_PATHS`, the
landing-gate files, still demote. A recipe whose output touches the gate is
human, like any other edit to it.

**Why all-`purely` PRs only.** A recipe runs whatever code its parent tree
holds. In a mixed PR, an earlier `auto`-tier commit could change the generator
(`scripts/dev-docs-layout.py` is under `scripts/**`), and a later recipe
commit would then write that generator's output into human-tier paths. In an
all-`purely` PR, the first commit runs the base branch's tools, and every later
commit runs tools that are either the base's or the output of an approved
recipe run on the base. Exempting files in mixed PRs, such as taking recipe
output out of `size_cap`, needs a provenance rule for which files only recipe
commits touched. That is left out until shadow data shows a need.

**Recipes must be deterministic.** `mise.toml` pins `dprint`, `shellcheck` and
`shfmt`, and `dprint.json` pins its plugins. A recipe that resolves anything at
run time without a lockfile does not belong on the list. Nondeterminism shows
up as a verifier mismatch, which holds the PR. It cannot cause a wrong landing.

## Where verification runs

**CI, as a required check named `purely`,** in a new job in `ci.yml`. It runs
on every PR, and skips nothing for docs-only changes. It needs `fetch-depth: 0`
for the range, and the same `mise-action` step the gate uses.

A CI check is the strongest evidence the lander has. The design's accepted
risk is that the `co-review` status is self-attested: every agent holds the
same token. The authoring session cannot post a `purely` result, because
Actions computes it. A PR could edit the job to make it pass, but the job and
the verifier then run from the PR head, so both must be always-human:

- `.github/**` is already always-human.
- `scripts/purely-verify.py` joins `always_human` and `merge-tier.py`'s
  `SELF_PATHS`.

**`land-pr.py`** needs no new check of its own. Every check on the head must
already be green, and the base branch's rulesets make `purely` required. The
tier comes from `merge-tier.py`, which receives each commit's message and
whether the `purely` check passed. That is new input: today it sees only
files, title, body and labels.

**Locally**, `just purely` runs the verifier against `origin/main`.

**The squash** drops the commit messages, so the lander records what it
verified in the squash body: one `Purely-verified: <sha> <recipe>` trailer per
commit, next to the existing `Landed-by` and `Co-review-head` trailers.

## Evidence

From `git log` on `main`, 2026-10-05 to 2026-12-04: 327 non-release commits,
each a squash-merged PR.

- **Generated output with no human-tier source.** None. The five PRs that
  changed `.github/copilot-instructions.md` or `.github/instructions/` (#1262,
  #1305, #1450, #1491, #1541) all also changed `AGENTS.md` or
  `CONTRIBUTING.md`, which are human tier anyway. New `INDEX.md` rows ride with
  the record they index.
- **Standalone mechanical PRs.** Three dependency bumps from Dependabot
  (#412, #1335, #1446), which no agent delivered.
- **Mechanical changes inside ordinary PRs.** Several renames (#1414, #1626,
  #1631, #1241), and every PR that added a record. I have not measured what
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
4. **Make `purely` required** in the `protect-main` ruleset. That needs the
   owner (`dli as-owner`), and Use 2 is switched on per repo only once its
   shadow count would meet the merge-autonomy graduation bar.

## Risks and what would reopen this

- **Commands are code.** The verifier executes what a commit message says, in
  CI and locally. On a fork PR that would run untrusted input, so the job runs
  only when the PR's head repository is this one
  (`github.event.pull_request.head.repo.full_name == github.repository`), and
  a fork PR's `purely` commits stay unverified, which is human tier.
- **Reading commands is still review.** Use 1 moves the owner's attention from
  400 lines to one, but a subtle `sed` is still subtle. Co-review keeps the
  diff available, and a reviewer may ask for it.
- **Agents stop splitting commits.** Use 1 works only if mechanical changes are
  committed apart from hand edits. If the shadow counter shows few `purely`
  commits after rollout step 2, the coder brief is not landing, and that is
  where to look.
- **Divergence from coach.** If coach's format changes, the commit habit will
  differ between work and personal repos. Track coach's `docs/purely.md` and
  stay compatible: same `purely:` marker, same single block, same `bash -eo
  pipefail` from the repo root.

## Open questions for the owner

- **Q1.** Should Use 2 be built at all, given no recent PR in this repo would
  have qualified? Recommended: build it only once rollout steps 1–3 show a
  count, or once dotfiles or finplan shows demand.
- **Q2.** Should `just fmt` be a recipe, or only the two generators? `fmt`
  touches every file type, and its shfmt step lists files with `git ls-files`
  inside the recipe, so its output depends on the tree it runs in. Within an
  all-`purely` PR that tree is safe, but it is the broadest recipe.
