# After a converged round

What follows once step 10 has called a round converged: how the deferred
items are counted, and how step 12's record and the carry fit together.
Deciding convergence, and what step 12 records in each case, stays in step 10.

## The deferred items

Every item step 10 does not apply on a converged round, high or decided-yes
medium, is deferred:

- Record it as `deferred` in the final findings, or `dropped` when the user
  declined it. An optional
  (`non-blocking` or `if-minor`) item does not count in the evidence record's
  `unresolved_findings` and never holds the lander; a `(blocking)` item left
  unapplied, such as one the user declined, still counts and holds
  ([`stamping.md`](stamping.md#the-evidence-record)).
- List it in section 3 as deferred, so the user can still pull any of it in,
  or file it as follow-up work.

## Why nothing else is committed

With no `(blocking)` finding nothing is committed, so the reviewed head's stamp
and `co-review` status are already the ones the merge reads. A fix commit would
be unreviewed, the carry would refuse it whenever it holds a behavioural fix,
and the PR would start another round to review it.

## The record and the head must agree

The carry refuses any fix commit that applies a `(blocking)` fix. So once one
is committed, the new head carries no `success`, and a record saying
`no further round` would contradict it. That is why step 12 records
`another round` for that case, naming the blocking fix as the reason.

An item the user pulls back in on a converged round is committed like any fix.
With no `(blocking)` fix among them, step 12 judges the round from its usual
signals, and the carry decides from the record and the counts as it does for
any round.
