---
created: 2026-12-06
status: proposed
---

# Reviewer repo access: a randomized trial

co-review's CLI reviewers judge a diff without the repository around it, while
the main agent reviews with the whole repo in reach. This design gives codex
read-only access to a snapshot of the reviewed tree on a random half of runs,
and measures whether its findings get more accurate. It is a randomized
controlled trial with its protocol fixed here, before the first run.

It runs before the reconciler panel
([`2026-12-06-reconciler-panel.md`](2026-12-06-reconciler-panel.md)), which
reuses its snapshot and its `context` field, and which starts once this trial
has finished so the panel measures stable reviewer inputs.

## Why

The reviewer ledger (`~/.claude/co-review/findings.jsonl`, 797 runs and 5,338
graded findings on 2026-12-06), cut by the run's `reconciler_model`, rows with
n ≥ 15:

| Reconciler                  | Reviewer        |    n | wrong | high |
| --------------------------- | --------------- | ---: | ----: | ---: |
| claude-opus-5-5             | `claude` (main) |  877 |    3% |  48% |
| claude-opus-5-5             | `codex`         |  732 |   23% |  28% |
| claude-opus-5-5             | `agy`           |  437 |   19% |  28% |
| claude-opus-5-5             | `copilot`       | 3373 |   34% |  13% |
| claude-opus-5-5             | `crush`         |  456 |   38% |  18% |
| claude-fable-5-2            | `claude` (main) |   46 |    2% |  15% |
| gpt-6-astra (Codex session) | `codex`         |   19 |    0% |  79% |

Counts are per source: a finding two reviewers raised counts once for each.

The main agent's findings are graded far better than any CLI reviewer's. Two
explanations fit, and the ledger cannot separate them:

- **Grader self-preference:** the reconciler runs on the main agent's model
  and favours its family's findings. The reconciler panel tests this.
- **Context advantage:** the main agent checks its premises against the
  repository; the CLI reviewers are told `do not explore the filesystem`
  (`skills/co-review/review_prompt.md`), and grok and crush run from an empty
  directory. A reviewer that cannot read the caller of a function it flags
  cannot know the flagged path is unreachable. This trial tests that.

If repo access closes much of codex's gap, co-review gets better findings for
free, and the panel's later comparison is not dominated by a context gap
masquerading as grader bias.

## Why the CLI reviewers are diff-only today

| Reason                                                                                                                                               | Recorded in                                   | How the trial keeps it                                                      |
| ---------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- | --------------------------------------------------------------------------- |
| Memory-backed agents wander, and with no diff agy reviewed a stale prior conversation                                                                | `skills/co-review/SKILL.md`, the pointer note | The "no prior conversation or memory" clause stays; agy is not in the trial |
| Agentic CLIs load hooks, MCP servers and project config from their working directory; SlowMist found two grok zero-day chains through planted config | `reviewers/grok.md`, `reviewers/crush.md`     | The snapshot strips agent-config paths; grok and crush stay diff-only       |
| Cloud reviewers send what they read to their provider                                                                                                | `reviewers/grok.md`                           | Per-repo opt-in; `--post` (someone else's repo) is never in the trial       |
| Each dispatch is an exact-match allow rule                                                                                                           | `references/permissions.md`                   | One new pointer string for codex, shipped with its rule                     |

codex is the natural first subject: it is stateless, `--sandbox read-only`
already allows it to read, and it already runs in the repository. Only the
rubric's prose keeps it from reading today.

## Machinery

### The snapshot

A disposable copy of the tree the review judged, built by a new
`scripts/co-review-snapshot.py`:

- `create`: `git worktree add --detach <dir> <head_sha>` under
  `$HOME/src/worktrees/<repo>/.co-review-snapshots/<run_id>`, on the sandbox
  write allowlist and outside every checkout. Under `--local`, the uncommitted
  diff and untracked files are applied on top, so the snapshot is the tree the
  reviewers were sent.
- Agent-config paths are deleted from the copy: `.claude/`, `.codex/`,
  `.grok/`, `.crush/`, `.agents/`, `.mcp.json`. `AGENTS.md` and `CLAUDE.md`
  stay, as conventions a reviewer may read.
- `remove`: `git worktree remove --force` and a prune, never `rm -rf`, so no
  worktree entry is stranded. Step 8 calls it once the reconciler has returned.

### The `context` field

Each reviewer row in `<run_id>.run.json` gains `context: "diff" | "repo"`,
validated by `co-review-record.py`, plus `arm: "diff" | "repo" | null`, set
only for a reviewer assigned by the trial. Rows written before the field read
as `diff` for CLI reviewers and `repo` for `claude`, which is true of every run
so far.

### The treatment

A second codex dispatch variant, working directory the snapshot, whose pointer
replaces "Do NOT explore the filesystem" with:

> You may read files under the current directory to verify a finding's
> premises. Do not run commands, write files, or retrieve any prior
> conversation or memory.

Everything else is identical to the control dispatch: model pin
(`gpt-5.6-terra`), sandbox flag, rubric, conventions, diff, timeout.

## Protocol

| Element             | Value                                                                                                      |
| ------------------- | ---------------------------------------------------------------------------------------------------------- |
| Unit                | One codex dispatch in one co-review run                                                                    |
| Population          | Runs in a repo whose `.co-review.yml` carries `repo_access_trial: [codex]`, interactive and unattended     |
| Excluded            | `--post`; `--reviewer-set cheap-single` runs without codex; runs where codex was skipped before assignment |
| Arms                | `diff` (control, today's dispatch) and `repo` (treatment)                                                  |
| Allocation          | 1:1, simple randomization                                                                                  |
| Assignment          | `co-review-snapshot.py assign <run_id>`: the low bit of SHA-256 of `run_id` + a fixed trial salt           |
| Assignment timing   | Before dispatch; written to the run record whatever happens next                                           |
| Blinding            | The reconciler is told nothing of the trial; codex is not told it is in one                                |
| Analysis population | Intent to treat: every assigned run, in its assigned arm, including timeouts and failures                  |

The assignment comes from a script, not an agent, so no agent can pick an arm
for a diff it thinks suits it, and the hash makes it reproducible from the
ledger alone.

The reconciler's blinding is partial: a `repo`-arm finding may cite a file it
read. That is part of the treatment, since a premise backed by a citation is
what repo access is for, and the reconciler checks premises itself regardless
of who claims to have.

### Outcomes

**Primary:** the share of codex's findings that the primary reconciler grades
`wrong`.

**Guardrails**, which can block adoption on their own:

- `high` findings per run (useful yield). Repo access must not buy accuracy by
  saying less.
- Timeout and failure rate, against the 15-minute bound unattended runs use.

**Secondary**, reported, not decided on: `not-applicable` and `out-of-scope`
shares, findings per run, `unique-high` per run, p50 and p90 `duration_s`.

### Sample size

From the ledger's codex runs under Opus (684 runs, 2026-10-18 to 2026-12-06):
23% of codex findings are graded `wrong`; codex reports 1.07 findings per run,
1.63 in runs with any; between-run clustering gives an intra-class correlation
near 0.22, a design effect of about 1.14.

To detect a fall from 23% to 13% wrong (10 percentage points) at α = 0.05,
two-sided, with 80% power: 227 findings per arm unclustered, 259 with the
design effect, which is about **250 runs per arm, 500 in all**. At the last 30
days' rate of 505 codex runs, that is about a month across opted-in repos.

A smaller true effect will likely come back inconclusive; the trial is sized
for an effect worth changing the default for.

### Analysis

Run once, at the fixed sample size, by a new
`co-review-stats.py --trial repo-access`:

- The primary difference in wrong rate (`repo` − `diff`), with a 95% interval
  from a bootstrap that resamples runs, not findings.
- A sensitivity analysis stratified by repo, since repos differ in base rates
  and a month's mix may be uneven between arms.
- Every guardrail and secondary outcome with its own run-clustered interval.

No interim look at the primary outcome. The one interim check is safety: if,
after 50 runs per arm, the `repo` arm's timeout and failure rate exceeds the
`diff` arm's by more than 10 percentage points, pause the trial and find out
why.

### Decision rule

Adopt `repo` as codex's default when all three hold:

1. The wrong rate is lower, with the 95% interval excluding zero.
2. `high` findings per run are not lower by more than 0.1 (lower interval bound
   above −0.1).
3. Timeout and failure rate is not higher by more than 5 percentage points.

Otherwise keep `diff` and drop the variant. Either way the result is written up
as a dated record under `dev_docs/research/`, and the design's status updated.

### What may not change during the trial

The codex model pin, the rubric (`review_prompt.md`), the reconciler contract,
and the snapshot's strip list. A change to any of them splits the trial: record
the date, and analyse the two periods separately. The reconciler panel does not
start until the trial ends, so its shadow judges cannot affect this one.

## After the trial

- **If `repo` is adopted for codex:** the variant becomes codex's only dispatch
  in opted-in repos, and agy becomes the next candidate, once a fresh session
  with memory off is verified and recorded. agy would get its own trial, not a
  stratum of this one, since its baseline and failure modes differ.
- **Either way:** the reconciler panel starts, reusing the snapshot.

## Not in this trial

- **agy, copilot, grok, crush and devin.** agy needs the memory check first;
  copilot auto-routes its model; grok, crush and devin are excluded for their
  sandboxes (their files under `skills/co-review/reviewers/`).
- **Changing the main agent's review.** Making it diff-only would equalize the
  arms the other way, at the cost of the best reviewer's main strength.
- **`--post`.** Someone else's repository is not sent to a provider beyond its
  diff.
