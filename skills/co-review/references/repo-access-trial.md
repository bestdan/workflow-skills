# The repo-access trial

An enrolled reviewer runs a **diff** child, which reviews what its ordinary
dispatch would and feeds the live review, and a **repo** child, graded off
the user's path, whose extra high findings return as an appendix
([design](../../../dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md)).

`<TRIAL>` is `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial.py"`,
typed out in full; each subcommand's JSON line is in its docstring. Exit 2
is `{"error"}`; follow the subcommand-specific instructions below. Exit 3 means `--max-wait` ran out (540 keeps
a call inside the Bash timeout): run the same command again. The retries
end on their own: `wait-diff` stops about 16 minutes after the reviewer's
input opens, and `appendix` about 35 minutes after grading starts.

## Invariants

- **The live report never waits on a repo child**, only on `wait-diff`.
- **No trial identity reaches the live reconciler**: never the word trial, an
  arm, a timing, a pair key or a path.
- **No step reads `$HOME/.claude/co-review/`**, the ledger firewall.
- **The route does not decide enrollment.** A selected codex or agy is a
  candidate on any route, T3 included: `gate` stays closed unless this
  host's CLI is installed at its verified version. An enrolled reviewer runs
  both arms through the local launcher and is never dispatched again on its
  route.
- **A reviewer that is not enrolled is dispatched the ordinary way, on its
  own route** ([`routes.md`](routes.md) for a host-managed one). Never mark a
  pair failed and never run `grade` yourself: the driver owns both.

## Step 5: `start`, then `wait-diff`

After the pre-flight gates and `coreview-dispatch.py input`, run `start`.
A candidate on a host-managed route runs its CLI pre-flight gate too, as on
the CLI route; one that fails it dispatches on its route. Then:
`candidates`' `trial_version` as `--trial-version`, one `--candidate` per
candidate whose gate passed, `input`'s
`reviewer_diff` as `<REVIEWER-DIFF>`, its `--config`, `--root` and, in PR
mode, its `raw` as `<RAW>`, and one `--input-part` per
`conventions.files` path, in order, then any `<REQUESTS>`. Input parts
apply to every candidate: when candidates' requests differ, enroll one.
When no candidate passed its pre-flight gate, skip `start`.

```bash
<TRIAL> start --run-id <run_id> --mode <pr|local> --reviewer-diff "<REVIEWER-DIFF>" [--input-part "<CONVENTIONS path>"]... [--input-part "<REQUESTS>"] (--head <headRefOid> --raw-diff "<RAW>" | --base <merge-base>) --config "<config>" --root "<checkout>" --trial-version <trial_version> --candidate <reviewer> [--candidate <reviewer>]...
```

- `reviewer_diff.exit` 3 → the diff is empty. Check it first: `written` is
  false then too. Otherwise `written` false, or exit 2 → dispatch every
  candidate the ordinary way, from `input`'s file.
- `written` true → `start` rewrote `<REVIEWER-DIFF>` from its own capture,
  which under `--local` can differ from what `input` read. Before any
  ordinary dispatch, rebuild the ordinary input from that one capture:
  `coreview-dispatch.py input --reviewer-diff "<REVIEWER-DIFF>" --head <head>
  --run <run_id>`, plus the first call's `--requests`, and dispatch from its
  `input`. Take `omitted` from `start`'s `reviewer_diff.report`.
- Each `reviewers[]` entry: `enrolled` → no ordinary dispatch; `fallback`
  (every candidate, on exit 2) → dispatch it ordinarily, noting `reason`.
  A fallback with `reserved: false` consumed no slot. One with `reserved:
  true` did: when its input or launch was refused and both children were
  still `reserved`, `start` recorded the pair `abandoned` (`abandoned: true`)
  and `audit` lists it under `aborted`.
- When the host refuses the `start` call itself, nothing is reserved:
  dispatch every candidate ordinarily. In a Codex session, the
  [`permissions.md`](permissions.md#repo-access-trial-in-codex) rule takes
  it out of Auto-review.

Start every ordinary dispatch, then wait on each enrolled reviewer:

```bash
<TRIAL> wait-diff --run-id <run_id> --reviewer <reviewer> --max-wait 540
```

Record its `duration_s`, `ready_at`, `ready_disposition` (from `record`) and
`context: "diff"`. Exit 0 → `output` is the reviewer's output. Exit 1 → note
`disposition`, `reason` and any `classify` on the reviewer line, and keep
its output from the reconciler. Exit 2 means the wait errored. Leave the
result outstanding and retry until you confirm the child has terminated or
the trial deadline has elapsed. If the error persists after either, record
failure with its diagnostic. If you cannot verify either condition, abort
the round.
Exit 3 means only this wait call reached its limit. Leave the result outstanding
and call `wait-diff` again with the same run and reviewer. Save
`ready_disposition` and the saved reviewer disposition from the terminal
result's `record` field. Use the terminal `reason` or `classify.reason`
for a failed or timed-out result and preserve `classify.class=auth` as
`--failure-class auth` when present.

## Step 8: `submit`

Paste each `output` file into the reconciler verbatim under its neutral
label, like any other source. After recording the run, write the sources the
reconciler got, in label order, as `[{"label", "findings", "reviewer"?}]`:
`findings` is that source's text as a string, exactly as the reconciler got
it, and `reviewer` names the enrolled reviewer whose `output` that source
is; leave it out of every other source. Pass the full diff the reconciler
got as `--diff`: without it, `submit` reads the stubbed `<REVIEWER-DIFF>`.
Pass the model the run's `reconciler` decision recorded
([recording](recording.md#the-coordinator-and-the-reconciler)) as
`--reconciler-model`, or `--reconciler-unknown` when it recorded none. When
the reconciler that ran is not the one planned at step 4, add
`--reconciler-reason "<why the plan failed>"`. The pair is still graded;
`audit` flags it.

```bash
<TRIAL> submit --run-id <run_id> --sources <sources.json> --findings <the recorded findings.json> --diff "<the diff file the reconciler got>" --reconciler-model <model>
```

Whatever it exits, `appendix` reports the outcome; never run `submit` twice.

## After step 12: `appendix`

```bash
<TRIAL> appendix --run-id <run_id> --max-wait 540
```

Print its `markdown` (on exit 2, the section is `➖ skipped — <error>`),
replacing each `<label>` per `SKILL.md`'s **Comment style** as for a high
finding: `issue` for a defect, `suggestion` for an improvement. These are
judgment calls, never applied by this round: interactively, put each to the
user in turn, as step 9 does; under `--non-interactive`, record each as a
deferred judgment call in the run summary. An accepted fix goes in a
separate follow-up commit, after the round's commit and evidence record.
