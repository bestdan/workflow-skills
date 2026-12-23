---
created: 2026-12-22
question: "How close is each repo to the 30 clean would-land PRs that agent landing needs, and what holds the rest?"
---

# Shadow landing across five repos, interim count (2026-12-22)

**workflow-skills has 20 of the 30 clean would-land PRs it needs, and no other
repo has more than 4.** No would-land PR in any repo drew a later commit or a
fix that the audit counts against it. Policy holds more PRs than review does,
which qualifies the finding in
[the 2026-12-13 policy-widening record](2026-12-13-merge-policy-widening.md) that the policy is
not what holds the count back.

These counts were taken before
[PR #1988](https://github.com/bestdan/workflow-skills/pull/1988) merged later the
same day. It stops optional review findings from holding a PR, so this is the
baseline to compare later counts with.

The 20 carry over: the owner decided on 2026-12-22 that PRs counted before that
merge still count toward the 30
([decision record](../decisions/2026-12-13-only-blocking-findings-hold-the-lander.md)).

## Counts per repo

PRs merged since 2026-10-01 that carry a lander dry-run comment. The gate in the
[design](../designs/2026-10-03-graduated-merge-autonomy.md) is per repo, so the
total does not count toward it.

| Repo                               | Shadowed | Clean would-land | Policy holds only | Other holds only | Both |
| ---------------------------------- | -------: | ---------------: | ----------------: | ---------------: | ---: |
| workflow-skills                    |      174 |               20 |                36 |               17 |  101 |
| dotfiles                           |       64 |                4 |                19 |                1 |   40 |
| finplan                            |       63 |                1 |                11 |                3 |   48 |
| A private app repo, 3 days old     |       16 |                0 |                 5 |                0 |   11 |
| cladogen, which had no policy then |        2 |                0 |                 1 |                0 |    1 |
| All                                |      319 |               25 |                72 |               21 |  201 |

"Other" is a review hold, a check that is not green, or no checks reported.

## What holds PRs

A PR counts once for each kind of hold it has, so the rows overlap.

| Kind   | Hold                                         | workflow-skills | All five |
| ------ | -------------------------------------------- | --------------: | -------: |
| Policy | Touches an `always_human` path               |             121 |      228 |
| Policy | Over `size_cap`                              |              69 |      128 |
| Policy | A path matches no `auto` glob                |              25 |      125 |
| Policy | Title type not allowed                       |               0 |       43 |
| Policy | Landing-gate file, repo rule or no policy    |              12 |       14 |
| Review | Unresolved findings                          |              53 |      101 |
| Review | Co-review status or record missing or failed |              43 |       72 |
| Review | Open verification item                       |              17 |       43 |
| Review | Call reserved for the owner                  |              25 |       42 |

In workflow-skills, policy holds 137 of the 174 PRs and review holds 115. The
"Other" and "Both" columns above add up to 118 because they also count 3 PRs
held by checks and not by review.

## What this changes

- **Review holds are not the main limit.** The policy-widening record put 99 of 134
  PRs under evidence or checks and 15 under an always-human path. The other 20
  were 14 that would land and 6 that some candidate policy might free. It gave
  each PR one reason. Counting every hold shows that most PRs with a review hold
  have a policy hold too, so clearing the review hold alone would not land
  them.
- **Clearing every review and check hold would free at most 17 more
  workflow-skills PRs.** Clearing every policy hold would free at most 36.
- **PR #1988 frees less than the findings row suggests.** Unresolved findings
  are the only hold on 8 of the 319 PRs, 5 of them in workflow-skills. The
  co-review evidence record does not say how many of those findings were
  optional.
- **This is not a case for widening the policy.** Most policy holds are
  `always_human` paths, which are human on purpose. The policy-widening record
  re-judged wider policies, and none reached 30.
- **The other repos will not reach 30 soon.** Their `auto` lists are narrow by
  design. finplan's covers tests, READMEs and user docs only.

## Method

Clean would-land counts come from this command, run once per repo:

```sh
python3 scripts/merge-audit.py --repo bestdan/workflow-skills --mode shadow --since 2026-10-01
```

```
AUDIT: shadow shadowed=174 clean=20 owner-call=0 unknown=0 would-land=20/30
```

The hold tally came from a one-off script that read the last `land-pr` comment
on each PR and sorted its hold lines by their wording. It left out the
`AGENT_LAND` switch, draft and pending-check holds, as the audit does. The same
script counted the PRs whose only hold is unresolved findings.
[PR #1987](https://github.com/bestdan/workflow-skills/pull/1987) adds a hold
tally to `merge-audit.py`, which should replace the script for later counts.

## Caveats

- **Comments are frozen.** Each hold is what the lander posted at the time,
  under the policy and rules of that day.
- **The tally does not re-check pending checks.** The audit does. The two agree
  on the would-land count in all five repos.
- **finplan's two reads differ by one PR.** Its audit saw 62 shadowed PRs and
  the later tally 63. The extra PR has a policy hold.
- **"Clean" is what the audit can see.** A follow-up fix that does not cite the
  PR it repairs is missed.
