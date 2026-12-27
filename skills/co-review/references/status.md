# The `co-review` commit status

The procedure behind SKILL.md's status sentences: `pending` in step 3,
`success` or `failure` in step 8, and `failure` when a run stops after
`pending`. The stamp ([`stamping.md`](stamping.md)) tells a human reader which
head was reviewed. The status tells a machine: it is a commit status with
context `co-review`, and a ruleset can require it, so a merge lander can read
"review-complete on this exact SHA" without parsing a comment.

## When

Only in the default and [GitHub Actions](pr-guards.md#github-actions)
dispositions, `--non-interactive` included. Never under
`--local`, which has no PR, and never under `--post`, where the PR is someone
else's and a status from this account would gate their merge. Record it as
`status ➖ not applicable — --local` or `— --post` on the reviewer line.

**Only on repos whose owner is listed**, when
`WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS` (comma-separated GitHub owners, case
ignored) is set; unset or empty, every repo gets it. Outside the list the
status is a check no lander reads, on someone else's PRs. The scripts apply
the list themselves, so make the calls below as usual: an unlisted repo comes
back as exit 3 with nothing posted, and carrying is refused the same way.
A repo whose ruleset requires the `co-review` check needs its owner on the
list, or every PR there waits on a check that is never posted.

- **`pending`** once step 3's pre-flights have passed, before the bot wait and
  before any reviewer is dispatched. Posting after the pre-flights rather than
  straight after the metadata read means a run that stops on a stale or
  conflicting branch leaves no status at all, which is accurate: nothing was
  reviewed.
- **Terminal coverage** at step 8 comes from the saved reviewer plan and
  dispositions. The completion gate reports `success` when at least two
  reviewers ran, including the main review, and all other outcomes were legitimate skips. Otherwise it
  explains the failures, timeouts, or insufficient coverage. The main review
  counts once. Findings and their grades do not determine coverage.
- **Explicit `failure`** when a run aborts after posting `pending`, whenever
  the coordinator can still act. The next run on the same head can replace
  a pending status left by a crash or interrupt.

## Which head

**Always step 3's `headRefOid`**, for all three states. That is the head every
reviewer read and the one the stamp names. It is never the commit step 12
pushes: that commit is unreviewed by construction. So after an auto-fix push
the PR's new head carries no `co-review` status, and a required check waits
for the next round.

The one exception is a round that passed, below: its `success` is carried to
the fix commit, marked as carried, rather than reposted as a review of it.

## The call

In a round that `co-review-round.py prepare` started, `prepare` has posted
`pending`, `record` posts the terminal status, `close` carries it and `abort` posts
the explicit `failure`. Use both commands below only on the [written steps](written-steps.md).

Keep the [publication guard](pr-guards.md#review-publication) and the status
write in the same shell call so approval precedes the live check.
For GitHub Actions substitute `--mode github-actions --base <baseRefOid>`
for `--mode default` in both commands. The base tip must stay pinned.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-pr-guard.py" publish --mode default --pr <n> --repo <owner/name> --head <headRefOid> --branch '<headRefName>' --base-branch '<baseRefName>' &&
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-status.py" --repo <owner>/<name> --sha <headRefOid> --state <pending|failure> --description "<one line>" --target-url <PR url>
```

At step 8, after the recording preflight, publish the derived terminal status
in a separate write, subject to the same approval as the pending write:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-pr-guard.py" publish --mode default --pr <n> --repo <owner/name> --head <headRefOid> --branch '<headRefName>' --base-branch '<baseRefName>' &&
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-status.py" --repo <owner>/<name> --sha <headRefOid> --from-run <id> --target-url <PR url>
```

Use the same `--dir` as the recording commands when overriding their default.
The publisher checks the saved plan, terminal dispositions, repository, head,
and mode under the run lock. Before posting success, it also checks the
reconciled findings and recorder inputs and verifies the current GitHub PR head
and pinned base branch under the same lock. The base branch's tip may advance.
If the PR is retargeted or the saved run has no pinned base branch, start a
fresh round against the current base. Its pending or terminal status replaces
any pending status left by the prior round on the same head.
Every reviewer counted toward success must have a saved agent label, even
when the reconciled findings array is empty.
These checks leave the ledger untouched. When the round aborts, use the first command
with `--state failure --description "<reason>"`. Use the full SHA and the
absolute plugin path. The script clips descriptions to GitHub's 140 characters.

## Carrying a pass to the fix commit

A round that passes but pushes wording fixes would otherwise leave the PR
waiting on a round that reviews only those fixes, and finds more wording to
fix. So at the very end of step 12, after the evidence re-stamp, and
only when step 12 pushed a fix commit, `close` runs this. Type it yourself only on the
[written steps](written-steps.md#fix-and-finish):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-carry.py" --repo <owner>/<name> --pr <n> --reviewed <headRefOid> --head <fix-sha> --check-current-head --expect-base-branch '<baseRefName>' --findings <final-findings.json> --applied-behavioural <n> --evidence <evidence.json> --summary "<the stamp's summary>" --target-url <PR-url>
```

Use the final findings and evidence from a successful
[finish invocation](stamping.md#the-evidence-record) and pass the same
`--applied-behavioural` count. Include applied changes to prompt text and
other behaviour. Exclude code comments, docstrings, test wording and
prose nothing loads at runtime. Count it honestly anyway: the script lowers it to 0 only when
every path the fix commit changes, a rename's old path included, is known
documentation: a `.md` under the top-level `dev_docs/` or `docs/`, or a root
`README.md`, `CHANGELOG.md` or `CONTRIBUTING.md`. An instruction file such as
`AGENTS.md`, and anything under a directory named `skills`, `commands`,
`agents`, `.claude`, `.codex` or `.github` in any letter case, never counts.
Any other `.md` keeps the count, because a prompt can live anywhere. It never raises the count. Pass the verdict as it
is: the script decides, so a round that is not carryable gets a refusal
rather than a status. It carries when the record counts no unresolved
(`blocking`) finding and the verdict is `pass`, or `pass with suggestions` with
every applied fix wording, so only optional findings remain. From `--findings`,
an optional finding marked `dropped` makes the verdict `pass with suggestions`
here, as a `deferred` one does. In both cases no
applied fix was blocking, the record says `no further round`,
the reviewed head's own `co-review` status is `success`, and the fix commit is
exactly one commit on top of the reviewed head. Then it
re-stamps the PR for the fix commit, with `carried_from` naming the reviewed
head in the record, and posts `success` on the fix commit described as
`carried from <short sha>`, with the count of optional findings left unfixed
when there are any (the count comes from `--findings`, so an explicit-input
carry omits it). It writes to GitHub, so run it unsandboxed.

- **Exit 0** prints `CARRY: carried from=<short> to=<short> …`. Put
  `status ✅ carried to <short>` on the Next round section's fix-commit line.
- **Exit 3** prints `CARRY: refused reason=<why>` and wrote nothing. Put
  `status ➖ not carried — <why>` there; the fix commit waits for a round,
  except on an unlisted owner's repo, where no round posts one.
- **Exit 1** is a failed GitHub call, a warning like the others:
  `status ❌ not carried — <reason>`. Don't retry in a loop.

The lander reads `carried_from` and names the reviewed head in its verdict
comment, so a carried head is never mistaken for a reviewed one.

## Reading the outcome

- **Exit 0** prints `STATUS: <state> sha=<short> url=<url>`. Put
  `status ✅ <state>` on section 1's reviewer line.
- **Exit 1** prints `STATUS: error sha=<short> reason=<reason>`. It is a
  warning, never a stop: put `status ❌ not posted — <reason>` on the reviewer
  line and carry on. A missing `success` costs one more round before landing,
  and a failed run costs the whole review. Don't retry in a loop.
- **Exit 2** is a usage error, usually a short sha or an unrendered
  `${CLAUDE_PLUGIN_ROOT}`. Fix the call and run it once more.
- **Exit 3** prints `STATUS: skipped sha=<short> reason=<reason>`: the repo's
  owner is not in `WORKFLOW_SKILLS_CO_REVIEW_STATUS_OWNERS`, and nothing was
  posted. Put `status ➖ not applicable — owner not listed` on the reviewer
  line. The run's later states skip the same way.
