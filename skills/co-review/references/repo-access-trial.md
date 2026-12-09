# The repo-access trial

How a co-review run takes part in the paired repo-access trial
([design](../../../dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md)).
An enrolled reviewer runs twice from one start barrier: a **diff** child,
which reviews exactly what its ordinary dispatch would, and a **repo** child,
which may also read a frozen snapshot of the reviewed tree. The live review
uses only the diff child. Both are graded later, off the user's path, and the
repo child's extra high findings come back as an appendix.

Read this file only when step 4's two checks both passed for at least one
reviewer. With the gate closed, which is the default, nothing here runs and
the review is unchanged.

`<TRIAL>` below is
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial.py"`, and `<SNAP>` is
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-snapshot.py"`. Both are in
`SKILL.md`'s `allowed-tools`. Type them out in full: the variable is
substituted in `SKILL.md`, not here.

## Invariants

- **The live report never waits on a repo child.** Step 5 waits on
  `diff.done` alone. The repo child can still be running when the live report
  is shown, fixed and pushed.
- **No trial identity reaches the live reconciler.** It gets the enrolled
  reviewer's `diff.out` under that reviewer's neutral label, like any other
  source. Never the word trial, an arm, a timing, a pair key or a path.
- **`--post` never enrolls.** `eligible --mode post` always answers no, so
  this file is never read under `--post`.
- **No step reads `$HOME/.claude/co-review/`.** `grade` appends its rows
  there, write-only. This is the ledger firewall in `SKILL.md`'s Rules. The
  trial's own state lives under `$HOME/.claude/co-review-trial/`, and its
  verification records under `$HOME/.claude/co-review-trial/verification/`.
- **An accepted appendix fix is a separate follow-up commit.** It is never
  part of the round's fix commit or its evidence record.
- **Any trial failure is non-fatal.** Before a reviewer has produced output,
  an error in `eligible`, `gate`, the capture, `reserve` or `launch` falls back
  to that reviewer's ordinary dispatch, and the run notes it. Later failures
  end in `➖ skipped — <reason>` in the appendix and nothing else.
- **A reserved pair's slot is consumed.** When `launch` exits before it
  detaches, nothing records its children's failure: the pair stays
  non-terminal in the reservation store, and the owner's `audit` reports it.
  Fall back to the ordinary dispatch and do not try to mark the pair failed.
  No subcommand exists for that, on purpose.

## Step 4: candidates

`SKILL.md` step 4 runs `eligible` and `gate` for each of `codex` and `agy`.
A reviewer that passed both is a **candidate**, not yet enrolled:
enrollment is the `reserve` in step 5, so a reviewer whose pre-flight gate
skips it is never enrolled. `--own-repo` holds because the default
disposition and `--local` both review the user's own work. Under `--local`,
`--repo` is `origin`'s owner/name; with no GitHub `origin` there is no
candidate. `gate` runs only after `eligible` exits 0, and without
`--protocol`.

## Step 5: capture, reserve, launch

Run the reviewer pre-flight gates first, as usual. Then, when at least one
candidate passed its gate:

1. **Capture once per run, before `<REVIEWER-DIFF>` is written.** One capture
   serves every candidate. In GitHub mode,
   write `<RAW>` as `references/generated-files.md` does, then:

   ```bash
   <SNAP> capture --mode pr --head <headRefOid> --raw-diff "<RAW>"
   ```

   Under `--local`: `<SNAP> capture --mode local --base <merge-base>`. Keep the
   receipt's `capture_id` and `digest`. Then write `<REVIEWER-DIFF>` for
   **every** reviewer from the capture, with the same `--config`, `--root` and
   `--json` the ordinary call passes, so the live input and both children
   review one state:

   ```bash
   <SNAP> diff --capture <capture_id> --config "<config>" --root "<checkout>" --json --out "<REVIEWER-DIFF>"
   ```

   Exit 3 means the diff is empty, as for the ordinary writer. Any other
   failure → no reviewer is enrolled this run; write `<REVIEWER-DIFF>` the
   ordinary way.

2. **Reserve each candidate's pair**, with `<run_id>` this run's id from
   `references/recording.md`:

   ```bash
   mkdir -p "<TRIAL-DIR>" && <TRIAL> reserve --reviewer <reviewer> --run-id <run_id> --capture-digest <digest> > "<TRIAL-DIR>/<reviewer>.pair.json"
   ```

   `<TRIAL-DIR>` is `$HOME/.claude/co-review-trial/runs/<run_id>`. Exit 0 (`reserved` or `existing`) → launch. Exit 1
   (`refused`, the target is reached), 3 (`unreachable`) or 4 (`contended`)
   → nothing was reserved; dispatch ordinarily and note the outcome. Exit 2 →
   the same, noting the error.

3. **Assemble the input and launch.** The command opens the reviewer's stamp
   file, `<TRIAL-DIR>/<reviewer>.time`, with the start time. The input is the
   bytes the reviewer's ordinary dispatch would read, and it must open with
   `review_prompt.md`:

   ```bash
   date +%s > "<TRIAL-DIR>/<reviewer>.time" && cat "<this skill dir>/review_prompt.md" <CONVENTIONS> ["<REQUESTS>"] "<REVIEWER-DIFF>" > "<TRIAL-DIR>/<reviewer>.input" && <TRIAL> launch --pair "<TRIAL-DIR>/<reviewer>.pair.json" --capture <capture_id> --input "<TRIAL-DIR>/<reviewer>.input" --run-dir "<TRIAL-DIR>/<reviewer>"
   ```

   Exit 0 prints `{"detached": true, "run_dir"}` and returns at once: the
   reviewer is **enrolled**, and its ordinary dispatch does not run. Exit 2 →
   the reserved slot stays non-terminal for `audit` (Invariants); dispatch the
   reviewer ordinarily.

4. **Start everything, then wait on `diff.done` only.** Start every ordinary
   dispatch and every `launch` before waiting on any `diff.done`, so no
   reviewer starts late behind another's wait. Wait in the foreground, with an
   until-loop or Monitor, and stop at
   `deadlines.shared_deadline_seconds` from the default protocol
   `${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial/repo-access-v1.json`
   (typed out in full) plus 60 seconds of grace, counted from the opening
   stamp. The diff child is bounded by that same deadline, so `diff.done`
   normally lands well inside it. A `diff.done` still absent at the bound
   counts as `timed-out`; close the stamp file then. The moment it does land,
   run `date +%s >> "<TRIAL-DIR>/<reviewer>.time"`: that closing stamp is the
   reviewer's `ready_at`, and its `duration_s` for the run record is the
   closing stamp minus the opening one, since the ordinary dispatch's stamps
   never run. Its `disposition` (`ran`, `failed`, `timed-out`, `abandoned`)
   is the reviewer's result. Only on `ran` treat
   `<TRIAL-DIR>/<reviewer>/diff.out` exactly as the ordinary output:
   `coreview-reviewer-gate.py classify <reviewer> --output
   "<TRIAL-DIR>/<reviewer>/diff.out" --stamps "<TRIAL-DIR>/<reviewer>.time"`,
   and a missing `REVIEW_COMPLETE` line
   is incomplete and never PASS. On `failed`, `timed-out` or `abandoned`
   (recorded as failed), note it on the reviewer line, do not classify, and
   keep `diff.out` away from the reconciler, even when it holds partial
   findings. Never wait on `repo.done`.

## Step 8: the live packet and grading

The reconciler gets the enrolled reviewer's `diff.out` verbatim under its
label. Then record the run as usual, and in the mapping give each enrolled
reviewer `"context": "diff"`. Give it `ready_at` and `ready_disposition` in
the run metadata, as `references/recording.md` describes.

Then write two files to `<TRIAL-DIR>/grade/` (make it with `mkdir -p`):

- **`grade.json`**, the live packet:

  ```json
  {"trial_version": "<from gate's output>", "run_id": "<run_id>",
   "host": "<$CO_REVIEW_HOST, else the hostname>", "capture": "<capture_id>",
   "live": {"diff": "<the diff the reconciler got>",
            "sources": [{"label": "Reviewer A", "findings": "<text>"}]},
   "enrolled": [{"reviewer": "codex", "label": "Reviewer C",
                 "pair_key": <reserve's pair.pair_key>,
                 "launch_dir": "<TRIAL-DIR>/codex"}]}
  ```

  `sources` lists every source the reconciler got, in its label order, with
  the text exactly as pasted. `launch_dir` is an absolute path. `enrolled`
  lists only the reviewers whose `diff.out` reached the reconciler: the diff
  child finished with `ran` **and** `classify` printed `DISPOSITION: ran`.
  `grade` rejects the whole packet when an enrolled label is missing from
  `sources`. Any other reviewer is left out (a diff child that ended
  `failed`, `timed-out` or `abandoned`, or a `ran` whose `classify` printed
  `failed` or `stale`), so its pair's repo half goes ungraded. `audit` lists that pair only while one
  of its children is still non-terminal; once both have ended, no grading
  names it and `audit` does not report it.

- **`live-findings.json`**, the live report: one object per entry of the
  reconciler's array, `{"file", "line", "issue", "severity"}`, where
  `severity` is its verdict and `line` is an integer or `null`.

When no enrolled reviewer remains, write neither file and do not start
`grade`: the appendix is `➖ skipped — <reviewer>'s diff child
<disposition>`, naming each reviewer that was launched, with `classify`'s
disposition and reason in place of `<disposition>` when the child itself
finished `ran`. Otherwise start
grading in the background and move on to step 9 without waiting:

```bash
<TRIAL> grade --run-dir "<TRIAL-DIR>/grade"
```

Run `date +%s` as the live report is shown: the appendix's extra time is
measured from there.

## After step 12: the appendix

When step 8 started no `grade`, print its `➖ skipped — …` line as the whole
section: do not wait, do not read `appendix.json`, and print no extra time.
Everything below applies only when `grade` was started.

Wait for the background `grade` to exit. It waits for every child, then
grades inside the protocol's grading deadline, so the wait is bounded; stop
waiting after `deadlines.shared_deadline_seconds` plus
`deadlines.grading_deadline_seconds`, read from the default protocol
`${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial/repo-access-v1.json` (typed
out in full), and treat that as `grading deadline`. `gate`'s output does not
carry them. Then read `<TRIAL-DIR>/grade/appendix.json`.

- The wait stopped with `grade` still running and `appendix.json` absent →
  `➖ skipped — grading deadline`. Leave `grade` running and do not re-run
  it.
- `grade` exited, with any status, and `appendix.json` is absent →
  `➖ skipped — grading failed: <error, or the exit status when it printed
  none>`. When the error names `appendix.json`, the grading's rows
  are already in the ledger: **never re-run `grade`**. Do not re-run it for
  any other failure either.
- `{"skipped": "<reason>"}` → `➖ skipped — <reason>`. Any `skipped` value
  means no appendix.
- `{"grading_id", "findings": []}` → `➖ none — no extra findings`.
- Otherwise, list each finding as a judgment call, in the template's shape,
  with its `recommended_fix` and its `raised_by` reviewers. Label each
  per `SKILL.md`'s **Comment style** as for a high finding, judged from the
  finding itself (`issue` for a defect, `suggestion` for an improvement, the
  decoration its cost to the merge); any prefix a reviewer wrote is replaced.
  A `null` `line` renders as the bare `` `file` ``, with no `:line`. These are never
  auto-fixes. Interactively, put them to
  the user one at a time, as step 9 does. A fix the user accepts goes in a
  separate follow-up commit on the branch, after the round's commit and
  evidence record. Under `--non-interactive`, record each as a deferred
  judgment call in the run summary.

Close the section with `**Extra time:** <N>s after the live report`, kept
apart from the live report's own latency.
