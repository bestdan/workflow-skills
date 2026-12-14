---
created: 2026-12-13
question: "Should the auto tier in .github/merge-policy.yml be widened before go-live, and is line count the right measure of risk?"
---

# Widening the auto merge policy (reviewed 2026-12-13)

**No, not before go-live.** The policy is not what holds the shadow count back,
and the obvious lever, a larger `size_cap`, lets through the riskiest PRs
first. Line count measures how hard a diff is to review, not how risky it is.
The better axis is reach: whether hooks, skills or commands run the changed
code. It should be declared as a list in the policy, not computed by the tier
check. That is
[issue #1978](https://github.com/bestdan/workflow-skills/issues/1978), after
go-live ([issue #1707](https://github.com/bestdan/workflow-skills/issues/1707)).
Which computable measures best predict a behaviour-changing PR is a separate
study, [issue #1979](https://github.com/bestdan/workflow-skills/issues/1979).

## Shadow counts under candidate policies

`scripts/merge-audit.py --mode shadow --since 2026-10-01 --policy <file>`
re-judges every PR the lander shadowed. The first column was run on
2026-12-13 with main at `e4fc49e`. The second comes from two reviewers' own
runs later that day, below: Fable saw 131 shadowed PRs and Neon 134, because
more merged in between. Go-live needs 30.

| Candidate                                                              | 127 shadowed | 131–134 shadowed |
| ---------------------------------------------------------------------- | -----------: | ---------------: |
| Current policy                                                         |           13 |               14 |
| `dev_docs/*` and `dev_docs/designs/**` moved to auto                   |           13 |               14 |
| `size_cap: 600`, no path change                                        |            — |               17 |
| Both of the above                                                      |           18 |               19 |
| Lines in added files exempt from `size_cap` (by hand, not by the tool) |           14 |               15 |

The two reviewers agreed on every count both ran. Only Neon ran the
`dev_docs`-only candidate.

Of the 134, Neon sorted the PRs by why they did not land:

| Reason                                                      | PRs |
| ----------------------------------------------------------- | --: |
| Co-review evidence or checks not in place on the final head |  99 |
| Touches an always-human path                                |  15 |
| In play under some candidate rule                           |   6 |
| Would land under the current policy                         |  14 |

The six are the five PRs below plus
[PR #1812](https://github.com/bestdan/workflow-skills/pull/1812), which some
candidate touches but which does not land under any of them (Neon's
breakdown; this record did not check why).

Neon broke the evidence holds down further:

| Evidence hold                              | PRs |
| ------------------------------------------ | --: |
| A judgement call reserved for the owner    |  30 |
| Unresolved findings                        | ~32 |
| Open verification items                    |  16 |
| A call that reaches the rest of a PR stack |   7 |

Those rows cover about 85 of the 99. The rest were not sorted further; the
parent row also covers failing checks and a missing `co-review` status on the
head, which the breakdown leaves out.

No policy edit reaches 30. Neon found that 13 of the 14 current would-land PRs
came in the 11 days after
[PR #1544](https://github.com/bestdan/workflow-skills/pull/1544) made the
lander shadow every PR, so the count is rising without a rule change.

Backfill mode moved much more under the `dev_docs` change. On 2026-12-12,
`scripts/merge-audit.py --mode backfill --since 2026-10-01 --policy <file>`
gave 31 under the current policy and 49 with `dev_docs` moved to auto.
Backfill re-judges every merged PR and requires co-review success and green
checks on the merged head, but skips the evidence record's holds: owner calls,
open findings and verification items. The PRs the `dev_docs` change added
there were also oversized or had open review items when shadowed. That is why
backfill overstated what the change would do for go-live.

## The five PRs the widest candidate adds

A 600-line cap on its own adds three PRs: #1934, #1655 and #1927. #1703 and
#1841 also touch `dev_docs/designs/**`, which is always-human, so they land
only when that path moves to auto as well.

| PR    | Lines counted | What they are                                                                                                        | Changes runtime behaviour?                             |
| ----- | ------------: | -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| #1934 |           538 | A new 528-line script, and 10 lines in existing files                                                                | Barely: nothing called the new script yet              |
| #1703 |           323 | A new design doc (needs the `dev_docs` change)                                                                       | No                                                     |
| #1655 |           344 | Rewrites of existing tests, mostly deletions                                                                         | It removes test coverage                               |
| #1841 |           414 | 323 lines in `co-review-ledger-sync.py`, 85 in a design doc, 6 in `co-review-trial.py` (needs the `dev_docs` change) | Yes: `hooks/hooks.json` runs the script at session end |
| #1927 |           548 | 548 lines across `co-review-trial.py` and `co-review-trial/store.py`                                                 | Yes: `skills/co-review/SKILL.md` runs the trial script |

Any cap high enough to admit #1927 also admits every lower one, and a cap as
low as 344 already admits #1655, which removes test coverage. No cap admits
only the PRs that change no runtime code.

## What each axis tracks

Three reviewers were each given the same neutral brief and wrote
recommendations independently: Gemini 4 Neon, GPT-6.3 Astra and Claude Fable
5.2.

- **Line count tracks reviewability.** It asks whether a co-review pass on a
  diff this big is believable. All three would keep it as a backstop, not as
  the main test. Removed test lines should keep counting, which is the case
  [PR #1655](https://github.com/bestdan/workflow-skills/pull/1655) shows.
- **Reach tracks how much can break.** All three named this as the real axis.
  Fable counted 88 script paths referenced from `skills/`, `commands/`,
  `agents/` and `hooks/`. Nearly all of them are auto under `scripts/**`; only
  the landing-gate scripts (`land-pr`, `merge-tier`, `co-review-evidence`,
  `co-review-stamp` and the like) are always-human. So `hooks/hooks.json` is
  always-human, yet the scripts it runs can land unattended. All three advised
  against working reach out inside the tier check: scripts load siblings
  through `importlib.util.spec_from_file_location` and shell dispatch, so a
  grep for call sites misses some. A declared `runtime:` list kept complete by
  a lint fails closed instead
  ([issue #1978](https://github.com/bestdan/workflow-skills/issues/1978)).
- **A new file is neither safe nor risky by itself.** Fable backed exempting
  added files under their own cap of 600. It also wanted a guard: an added
  `.py` named like a stdlib module would shadow that module for every sibling
  script. Astra and Neon were against the exemption. A big new module can be
  switched on by a one-line change in an existing file, and code nothing calls
  yet only stays that way until the next PR. The exemption adds one PR,
  [PR #1934](https://github.com/bestdan/workflow-skills/pull/1934).
- **`dev_docs` is decision content, not low risk.**
  [`2026-10-03-merge-oversight-history.md`](2026-10-03-merge-oversight-history.md)
  found `docs:` PRs drew the most owner corrections, at 21%. On its own the
  path change adds nothing to the shadow count.
- **A model-judged tier is out.** The design's invariant 1 is
  "Rules tier; models only demote"
  ([design](../designs/2026-10-03-graduated-merge-autonomy.md)). A model can
  hold a PR for the owner. It must never make one eligible. Co-review already
  plays that holding role.

## Caveats

- **"Clean" has a stricter meaning in the design.** It requires 30 _clean_
  would-land PRs. The candidate re-judge re-tiers the merged diff while
  checking evidence on the head SHA the lander originally judged, and lists
  later commits and fix or revert follow-ups separately (Astra). Those
  exceptions need reconciling before the count gates go-live.
- **The reasons for holds are approximate.** No reviewer separated PRs held
  only by policy from PRs held only by evidence, or by both. The reason counts
  above come from one reviewer's run.
- **The pace is a projection.** About two weeks to 30 is extrapolated from 11
  days of data (Neon).

## Open question: measuring "behaviour change"

Decision models (`dev_docs/typed-model-calls.md`) could label each shadowed PR
with typed questions:

- Does it change behaviour users see?
- Does it change code that runs at session time?
- Does it weaken a test?

Those labels would then show which exactly-computable measure predicts them.
That keeps the model offline and out of the lander. The weakness is that no
outcome data exists, so the labels measure resemblance to the labeller.
[Issue #1979](https://github.com/bestdan/workflow-skills/issues/1979) scopes
that study.
