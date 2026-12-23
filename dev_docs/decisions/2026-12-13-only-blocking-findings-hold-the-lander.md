---
created: 2026-12-13
status: accepted
issue: https://github.com/bestdan/workflow-skills/issues/1984
convention: ../designs/2026-10-03-graduated-merge-autonomy.md
---

# Only a `(blocking)` finding left unfixed holds the lander

## Context

The [graduated merge autonomy design](../designs/2026-10-03-graduated-merge-autonomy.md), component 3, demoted a PR to
human on "any unresolved finding of any severity". `unresolved_findings()` in `scripts/co-review-evidence.py` counted
every high or medium finding not `fixed`, whatever its decoration, and `land-pr.py` held on any non-zero count. So an
optional suggestion that co-review deferred held the PR. On [PR #928](https://github.com/bestdan/workflow-skills/pull/928), two deferred link suggestions held it.

co-review's decoration says what a finding costs the merge: `(blocking)` only when the change should not merge as-is,
otherwise `(non-blocking)`, or `(if-minor)` when the fix is worth doing only if cheap (co-review SKILL.md, "Comment
style"). The reconciler's verdict says how sure it is that the finding is real, not how much it matters.

The owner's decision, 2026-12-13: "'option, non-blocking suggestions' by **definition** should not stop a PR from
landing. However, that also doesn't mean that is isn't ok to decide they are worth doing."

## Decision

An unresolved finding is a high or medium `(blocking)` finding whose disposition is not `fixed`. A declined blocking
finding marked `dropped` still counts. A `(non-blocking)` or `(if-minor)` finding never counts, whatever its verdict or
disposition. One worth doing becomes follow-up work (`vet-new-work` or `/add-task`), and the lander never waits on it.

The rule lives in `unresolved_findings()`, so the evidence record, the lander's hold and `co-review-carry.py` all read
it from one place:

- The record's `unresolved_findings` counts blocking findings only. The lander's hold reads
  `evidence: N unresolved blocking finding(s)`.
- `co-review-carry.py` now refuses any carry whose record counts an unresolved finding, for `pass with suggestions` as
  well as `pass`. Its `--unresolved-high` flag is gone: a high finding left unfixed holds the carry only when it is
  blocking, and the record already counts that. A deferred optional high no longer refuses the carry. A refused carry
  leaves the fix commit without `success`, which holds the lander, so keeping that refusal would have held the PR
  anyway. When the carry is given `--findings`, the carried status still names how many optional findings were left
  unfixed.
- Step 9's roll-up is unchanged. It already rolls decorations up into `pass with suggestions` when only `deferred` or
  `posted` optional findings remain, and that verdict never held. It leaves `dropped` ones out, so when the carry is given
  `--findings` it treats a dropped optional finding like a deferred one, and still requires wording-only fixes.

The other evidence holds are unchanged: open verification items, a consult-decided call below the bar, a preference or
stack call, and an "another round" recommendation.

## Consequences

- Good, because a PR whose only open items are optional suggestions can land, as the decoration already promised.
- Good, because a suggestion worth doing still reaches the backlog, through the follow-up route instead of a hold.
- Bad, because the decoration now decides a hold. A review that marks a real defect `(non-blocking)` lets it through, so
  decoration accuracy matters more than before. co-review's step 9 already replaces any reviewer-written decoration with
  the reconciled one, which narrows but does not remove this risk.
- Neutral: clean would-land PRs shadowed under the old rule still count toward the 30 (amended 2026-12-22, owner's
  decision). This record first said to count again from the merge. The new rule only loosens the findings hold, so a PR
  with no unresolved finding under the old rule has none under the new one. The carried PRs say nothing about PRs that
  land with an optional finding left open, so watch those in the audit.
- Evidence stamped before this change keeps the old count. Such a PR may still be held, and the hold may call an optional
  finding blocking, until co-review stamps its head again.
- The evidence record still carries only the count. To report how often an optional finding is a PR's only would-be
  hold, the record would need a count of optional findings too; that is a follow-up for the shadow audit
  ([issue #1983](https://github.com/bestdan/workflow-skills/issues/1983)).

## Revisit when

- A PR lands with a real defect that co-review decorated `(non-blocking)` or `(if-minor)`.
- The shadow or live audit shows optional findings that later needed a fix-up PR at a rate that matters.

## Confirmation

`scripts/test_co_review_evidence.py` (`test_only_blocking_findings_count_as_unresolved`) builds a record from mixed
decorations and checks only the blocking one counts. `scripts/test_co_review_carry.py`
(`test_saved_optional_high_left_unfixed_still_carries`) checks a deferred or dropped optional high carries.

## Alternatives

- **Keep counting every actionable finding:** rejected by the owner. It holds PRs on findings the review itself called
  optional.
- **Count optional highs but not optional mediums:** rejected, because the verdict measures confidence, not cost. A
  confident optional finding is still optional.
