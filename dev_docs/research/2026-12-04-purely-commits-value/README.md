---
created: 2026-12-04
question: "Would `purely` commits, replayed and verified, let agents land dependency upgrades and other mechanical PRs without the owner, in the repos that have them?"
---

# `purely` commits: no value found for auto-landing (2026-12-04)

**No. We are not building it.** The design
([`designs/2026-12-04-purely-commits.md`](https://github.com/bestdan/workflow-skills/blob/8635ab58/dev_docs/designs/2026-12-04-purely-commits.md),
deleted by this PR) aimed to let mechanical PRs land without review. A survey of
90 days of merged PRs found no repo where that would land anything that is not
landing already.

The two candidates were finplan and quest-arena. finplan's mechanical PRs either
land without the owner already, or cannot be replayed. quest-arena has none. The
missing piece for auto-upgrading dependencies is not verification. finplan's
nightly job runs `uv lock --refresh` where `uv lock --upgrade` is needed, and
nothing merges Dependabot's PRs once CI passes. Both are tracked in finplan.

## What `purely` was

A `purely` commit's message carries a `purely:` line and one fenced block of
commands. This is the format of Betterment's `coach` CLI. A verifier replays the
block on the commit's parent and fails unless the result is the commit's tree.
The design had two uses:

- **Use 1, review aid:** co-review and the owner read a verified commit's
  command instead of its diff. No effect on the merge tier.
- **Use 2, recipes reach `auto`:** a PR made only of verified commits, each
  running a recipe listed in the merge policy, lands without the owner.

Only rollout step 1 was built, as
[#1710](https://github.com/bestdan/workflow-skills/pull/1710). It was closed
unmerged, and its verifier and tests are kept in [`references/`](references/).
The 11 tests pass when run from this directory. The verifier calls
`scripts/work-tmp.sh` from the checkout it sits in.

## Evidence

Merged PRs, `gh pr list --state merged`, read 2026-12-04.

**workflow-skills (60 days, from the design).** No PR would have qualified for
Use 2. Every change to the generated Copilot instructions came with a
human-tier source edit, and every `INDEX.md` change came with the record it
indexes. The three Dependabot bumps edited only `ci.yml`.

**finplan (380 PRs since 2026-09-05).**

| Kind                                          | Merged | How it lands today                                                                                                                                                  |
| --------------------------------------------- | -----: | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Nightly `exclude-newer` + `uv lock --refresh` |     63 | 59 merged by the bot with `gh pr merge --auto`, median wait 0 h; 24 more superseded                                                                                 |
| Dependabot: GitHub Actions                    |      5 | By hand, waits 0–189 h                                                                                                                                              |
| Dependabot: npm                               |      3 | By hand; [#1448](https://github.com/bestdan/finplan/pull/1448) needed Astro 7 edits                                                                                 |
| Hand Python upgrades                          |      3 | [#1466](https://github.com/bestdan/finplan/pull/1466), [#1498](https://github.com/bestdan/finplan/pull/1498), [#1515](https://github.com/bestdan/finplan/pull/1515) |

The nightly PRs land without the owner already. Their trust comes from the
workflow running from `main`, not from replaying them. The other two kinds
cannot be recipes. A Dependabot or `uv lock --upgrade` change asks a registry
for the newest versions, so a later replay may resolve differently and fail
verification. That fails closed, but it means nothing ever passes. finplan's own
[decision record](https://github.com/bestdan/finplan/blob/main/dev_docs/decisions/2026-10-14-dependabot-for-actions-and-npm-only.md)
names the real gap: "Moving `exclude-newer` is not an upgrade; `uv lock
--upgrade` would be, and nothing runs it."

**quest-arena (218 PRs since 2026-11-02, the repo's whole history).** No
dependency PRs, no Dependabot, no nightly job. The obvious mechanical work, the
sprite pipeline, calls the PixelLab API, which is not repeatable.

## Why verification does not help here

`purely` proves that a commit made on a PR branch holds only what its commands
produce. That matters when the author is not trusted, such as an agent writing
on a branch. A dependency upgrade comes from a scheduled workflow on `main`,
which is trusted already, and finplan's nightly job shows that is enough to
land once CI passes.

## What would reopen this

- A repo with a steady supply of mechanical PRs that an agent writes on a
  branch, and whose output replays to the same bytes. A generator run, a
  codemod and a pinned formatter are examples. A registry lookup is not.
- Evidence that Use 1 saves review time. Nobody measured what share of PR
  diffs is mechanical.
