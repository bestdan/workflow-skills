---
created: 2026-10-18
status: proposed
tracks: https://github.com/bestdan/workflow-skills/issues/1041
---

# Sync co-review ledgers across machines

Each machine keeps its own co-review ledger at
`~/.claude/co-review/findings.jsonl`, and `/co-review-stats` reads only that
one file. Reviewer quality is a property of the reviewer, not the machine, so
the table should count every machine's runs. A cloud session's ledger is lost
when its container is.

This design moves the rows. Each machine flushes a redacted copy of its own
ledger to a private GitHub repo, `bestdan/co-review-ledgers`, one file per
machine, and the stats read the union. It covers local machines; cloud
sessions are a follow-up (see "Decisions"). The review path is unchanged: it still writes only to the local file,
with no network. The flush is a separate step that runs at session end, by
hand, and before `/co-review-stats`.

> **Built.** The `SessionEnd` hook came last (#1068): it runs
> `co-review-ledger-sync.py --push --detach`, which forks the flush into its
> own session and leaves the receipt in `~/.claude/co-review/last-push.log`.
> On Linux the flush also moves into a systemd scope of its own, because a host
> that runs each session in a scope kills everything in it at exit (see "When
> the flush runs"). Whether it survives the exit on macOS is still the manual
> check under "Tests"; a flush lost at exit lands with the next one.

The ledger's format and the firewall it serves are in
[`2026-07-14-reviewer-quality-score.md`](2026-07-14-reviewer-quality-score.md);
this design depends on both and changes neither.

## What is true today

Checked in the code on `main` (v2.93.0):

- **The writer** (`scripts/co-review-record.py`) appends one run record and
  its findings as one block, under an exclusive `flock`, and refuses a
  `(host, run_id)` already in the file. `host` defaults to
  `socket.gethostname()`. If the file's last line is torn, it ends that line
  before appending.
- **The reader** (`scripts/co-review-stats.py`) takes one `--ledger` path. It
  keys runs on `(host, run_id)`, keeps the first copy of a repeated run, and
  drops the findings that follow a repeat or an unknown-schema run. It relies
  on the writer's one-block layout, not on finding identity.
- **No hook** in the plugin runs at session start or end; `hooks/hooks.json`
  registers only `PreToolUse`, `PostToolUse`, `WorktreeCreate` and
  `WorktreeRemove`.

## Proposal

### The shared repo

A private GitHub repo the owner creates once, holding one file per machine on
a branch pinned to `main`:

```
ledgers/<host>.jsonl
trial/<host>.jsonl
```

`trial/` holds the repo-access trial's grading data (see "The trial's grading
data" below). Each machine writes only its own files, so two machines with distinct hostnames
never edit the same file. A machine is pointed at the repo by one environment
variable:

```
CO_REVIEW_LEDGER_REMOTE=git@github.com:<owner>/<repo>.git
```

It goes in the synced Claude settings (`env` block), so every local machine
that syncs settings gets it at once. Unset means sync is off: the flush exits
0 with `ledger sync: off`, and the stats read the local file alone, as today.
Cloud sessions do not read that block; see "Decisions".

The clone lives at `~/.claude/co-review/shared/`. That keeps it outside every
working tree, and under the path the design's optional deny rule
(`Read(~/.claude/co-review/**)`) already covers, so the shared copy is fenced
exactly as the local one is.

### The clone is disposable

The flush never repairs a clone. Every row in the shared file came from a
local ledger, so a clone can always be rebuilt from the remote plus this
machine's ledger, and rebuilding is simpler and safer than any repair:

- **No rebase or merge, ever.** A rebase can stop on a conflict and leave state
  that makes every later `git pull` fail, and after a history rewrite on the
  remote (the remedy for a leaked field) it can replay the leaked commit and
  push it again. The flush moves its branch only with `git reset --hard` onto
  the fetched upstream, or starts over.
- **Start over when the clone is broken.** Under the lock, before anything
  else, the flush clones afresh when the directory is not a valid repo, a
  rebase or merge is in progress, or the last flush failed and marked the clone
  for rebuilding.
  A dirty working tree is reset (`git reset --hard`, no network). Unpushed
  commits are left for step 7 to reset away.
- **Start over when the remote was rewritten.** After every fetch (step 8 and
  `--pull`), if the last upstream seen is not an ancestor of the fetched one,
  the flush clones afresh. The check needs a fetch, so the no-network path
  cannot see a rewrite; the next fetch does, and the rewrite changes no keys,
  so a stale watermark meanwhile does no harm.
- **Clone atomically, and keep the old copy until then.** A clone is
  built in `shared.tmp/` with `git init -b main` and a fetch, and is renamed to
  `shared/` only once it succeeds, so a killed clone never looks like a clone.
  `HEAD` always names `main`: a remote that has branches but no `main` fails the
  clone, and an empty remote is accepted. The old clone
  is moved to `shared.old/` just before that rename and deleted just after, and
  the next flush moves it back if a kill lands between the two. So a flush that
  fails or is killed never costs the stats their last good copy.

Deleting is always safe, because unpushed rows are rebuilt from the local
ledger. The same property means **rows cannot be deleted from the shared repo
while a local ledger still holds them**: the next flush pushes them back. That
is by design. To remove rows everywhere, remove them from the local ledger
first.

### The flush — `scripts/co-review-ledger-sync.py`

Stdlib Python, PEP 723, the same tier as the writer. It has two modes, because
the two callers need different things: session end wants to send this
machine's rows cheaply, and `/co-review-stats` wants every machine's rows.

**The empty remote.** A fresh remote has no branch, so a clone of it has no
upstream and no `HEAD`, and every git command that names `@{u}` fails. The
flush probes `git rev-parse --verify -q '@{u}'` once. When it fails, the
watermark is empty, steps 7 and 8 skip their reset, and the push is
`git push -u origin HEAD:main`, which creates the branch. The branch is pinned
to `main` throughout.

`--push` (session end, and by hand):

1. If `CO_REVIEW_LEDGER_REMOTE` is unset, print `ledger sync: off` and exit 0.
2. Take an exclusive `flock` on `~/.claude/co-review/shared.lock`, so two
   flushes on one machine never run at once. Try without blocking and retry
   for at most 30 seconds; on timeout, print
   `ledger sync: ❌ another flush is running` and exit 0. A background flush
   at session end can hold the lock through a slow push, and
   `/co-review-stats` must not wait on it without bound.
3. Make sure a usable clone exists, per "The clone is disposable". This is the
   only step that may need the network when nothing is new, and only when the
   clone was missing or broken.
4. Read the **pushed** copy of this machine's file,
   `git show @{u}:ledgers/<host>.jsonl`, and collect its `(host, run_id)` keys.
   That pushed file is the watermark. When `git cat-file -e` says the file is
   absent from `@{u}`, the remote has no file for this host yet and the
   watermark is empty; with no upstream at all, it is empty too (above). Any
   other failure marks the clone for rebuilding and ends the flush. Reading the pushed copy rather than the working tree
   means rows that were appended or committed but never pushed are selected
   again, so a kill at any step loses nothing.
5. Read the local ledger, opened read-only, holding a **shared `flock` on
   `findings.jsonl`** for the whole read. The writer locks the same file
   exclusively, so the flush never sees a write in progress. A missing ledger
   is an empty one. Select every run block (a run
   record and the findings after it) whose key is not in the watermark. A
   block whose last line is unterminated or unparseable is skipped whole, not
   trimmed, so a partial run is never copied and then counted as flushed.
6. If nothing was selected, print `ledger sync: up to date` and exit 0. **This
   path makes no network call.** Rows left in an unpushed commit by an earlier
   flush are not in the watermark, so they are selected again here rather than
   stranded.
7. Otherwise reset the branch to its upstream (`git reset --hard @{u}`, which
   drops any unpushed commit whose rows step 5 just reselected), append the
   selected blocks redacted (below), commit (`ledger: <host> +<n> runs`) and
   push.
8. If the push is rejected because the remote moved, fetch, apply the rewrite
   check, and redo steps 4 to 7 once. The reset in step 7 is what moves the
   branch onto the other machine's commit; the local commit is discarded and
   its rows re-appended from the fresh watermark. This works whether the other
   machine wrote a different file or, with a shared hostname, the same one. A
   second rejection, or any other failure, marks the clone for rebuilding; the
   next flush starts over.
9. Print one receipt line and exit 0: `ledger sync: pushed <n> runs`, or
   `ledger sync: ❌ <reason>` where `<reason>` is a fixed word or phrase
   (`unreachable`, `clone failed`, `push rejected twice`, `another flush is
   running`), never git's own message, which can carry the remote URL. Never
   ledger contents. The flush never exits non-zero, so neither the hook nor
   the command can fail because of it.

`--pull` (before `/co-review-stats`): run `--push`, then fetch, apply the
rewrite check, and `git reset --hard @{u}` so every machine's file is current.
A reset, not a fast-forward: a fast-forward refuses a dirty tree and a
rewritten upstream, and a reset handles both. Print a second receipt line
naming how many host files the clone holds. This always makes one network
call, which is the price of a fresh table.

Failure leaves the local ledger untouched, always: the flush only reads it,
under a shared lock. A shared reader cannot hold up the writer for long: one
flush runs at a time, it holds the lock only while reading the file, and the
kernel releases it if the flush dies. The lock order is one-way (the flush
takes `shared.lock` then `findings.jsonl`, the writer only `findings.jsonl`),
so the two cannot deadlock.

### Redaction: an allowlist, not a denylist

The shared repo is private, but git history is permanent, so a field that
leaks is expensive to take back: a history rewrite, after which every clone
must be discarded rather than pulled (the clone rules above do that). The
flush therefore copies **only** the fields below, and a field added to the
ledger later stays local until someone adds it here on purpose. This matters
more than it looks: the writer copies every key the reconciler returns onto a
finding (`co-review-record.py:123`), so a finding can carry fields nobody
listed.

| Record              | Fields copied                                                                                                                                            |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| run                 | `type`, `schema`, `run_id`, `host`, `ts`, `repo`, `mode`, `diff_lines`, `co_review_version`, `coordinator_model`, `reconciler_model`, `prereqs_ready_at` |
| run → each reviewer | `name`, `disposition`, `model`, `duration_s`, `ready_at`, `ready_disposition`                                                                            |
| finding             | `type`, `run_id`, `host`, `sources`, `human_corroborated`, `verdict`                                                                                     |

Every field `co-review-stats.py` reads is in that table. Left behind, with the
reason:

- **`issue`, `rationale`, `recommended_fix`, `file`, `line`**: code and prose
  from private repos, including work repos. No stats column uses them.
- **Each reviewer's `command` and `reason`**: a custom reviewer's command
  string can carry a token or a path, and the stats use neither.
- **`pr`, `base_sha`, `head_sha`**: they identify a commit in a private repo,
  and the stats use none of them.

`repo` and `host` are the identifying fields kept. `repo` is the only way to
ask whether a reviewer is good on one codebase and bad on another (see the open
question below), and `host` names the file and the run.

### The trial's grading data — `trial/<host>.jsonl`

> **Removed 2026-12-25** ([#2190](https://github.com/bestdan/workflow-skills/issues/2190)).
> The trial ended, so the flush no longer writes `trial/<host>.jsonl`, `--pull`
> no longer counts those files, and `--trial-dir` is gone. The files already in
> the shared repo stay there unchanged, and a clone still holds them. The rest of
> this section, and the "Trial data" test below, describe what wrote them.

Added for [#1831](https://github.com/bestdan/workflow-skills/issues/1831). The
repo-access trial (`scripts/co-review-trial.py`) grades on the host that ran
the review, so its grades stay there: the rows file
`~/.claude/co-review/trial-repo-access.jsonl` (R) and one manifest per grading
at `~/.claude/co-review-trial/gradings/<grading_id>/manifest.json`. The trial's
analysis ([#1833](https://github.com/bestdan/workflow-skills/issues/1833))
needs every host's grades, so the same `--push` also writes this host's R rows
and manifests, redacted, to `trial/<host>.jsonl`, in the same commit as
`ledgers/<host>.jsonl`, which it does not change. `--pull` leaves every host's
`trial/*.jsonl` in the clone at `~/.claude/co-review/shared/trial/`, and its
receipt counts them. `--trial-dir` moves the trial's home for tests.

The firewall is the same: an allowlist, a receipt-only flush, and nothing
inside a review reads the synced files. The file holds two kinds of record,
told apart by `type`, which the flush adds; R rows carry no `type`.

| Record                      | Fields copied                                                                                                                                                                                                                                                                                                                                                                           |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `grade` (one R row)         | `schema`, `trial_version`, `host`, `run_id`, `grading_id`, `packet`, `target`, `dispatch_index`, `status`, `pair_keys`, `source_contexts`, `sources`, `verdict`, `omitted_path`, `base_matches_live`, `diff_no_output`, `recovered`, `graded_at`, `usage_attempt`, `grader_input_tokens`, `grader_output_tokens`, `matcher_input_tokens`, `matcher_output_tokens`, `grader_cli_version` |
| `manifest` (one grading)    | `schema`, `trial_version`, `host`, `run_id`, `grading_id`, `grader_model`, `matcher_model`, `reconciler_model`, `enrolled`, `runs`                                                                                                                                                                                                                                                      |
| manifest → each `enrolled`  | `reviewer`, `label`, `pair_key`                                                                                                                                                                                                                                                                                                                                                         |
| manifest → each `runs` item | `dispatch_index`, `packet`, `target`, `labels`, `labels_with_findings`, `contexts`                                                                                                                                                                                                                                                                                                      |
| each `pair_key`             | `trial_version`, `host`, `run_id`, `reviewer`                                                                                                                                                                                                                                                                                                                                           |

Each field means what `co-review-trial.py`'s docstring says it means in R and
in the manifest ("State records"). A field is absent when R or the manifest
lacks it: `recovered` appears only on a recovery's rows. The flush also checks
each value's shape, because a named key could otherwise carry text:
`source_contexts` and `contexts` keep only `{label: "diff" | "repo" | null}`
entries, `sources`, `diff_no_output`, `labels` and `labels_with_findings` keep
only their string items, `pair_keys` is `{reviewer: pair_key}`, and every other
field must be a JSON scalar. A value of another shape is written as `null`.

Left behind, with the reason:

- **A row's `reason`.** Some reasons embed error text that names repo files:
  an export failure's is `export: <exc>`, and the snapshot exporter's stderr
  says "capture entry <path> has no sha256". The analysis counts grading loss
  from `status` alone. The owner-run `audit` and `recover` read the reason
  from the full local R on the host itself.
- **`issue`, `recommended_fix`, `rationale`, `file`, `line`**: finding text and
  repo paths. `omitted_path` is kept: it is a boolean computed from `file`.
- **Rows with `appendix: true`**, dropped whole rather than stripped. They
  are the swap-only high findings, and every field that makes them one is
  finding text.
- **`seed`, a manifest's `capture`, `created_at`, `base_matches_live`,
  `live_text_differs` and `diff_no_output`, and each run's `sha256`**: the
  analysis does not use them, and `capture` and the packet digest identify repo
  content. The rows carry `base_matches_live` and `diff_no_output`.
- **A row's `grader_models` and `reconciler_model`**: the report groups by the
  manifest's models, one value per grading.
- **A driver skip row's `submit_skip`**, and any field R gains later, until
  someone adds it here on purpose.

**Which records are already pushed.** A manifest is keyed by its
`grading_id`, and is written once. A manifest already pushed is not pushed
again, so one that a host pushed before its plugin knew a field never gains it
(`grader_model`, `matcher_model` and `reconciler_model`, added 2026-12-22), and
the trial report counts its pairs as unknown there. A row cannot be keyed by
its fields: a recovery repeats its original's `grading_id`, `packet`, `target` and
`dispatch_index`, and the run's state is the status of its last row, so order
matters too. A row is therefore keyed by its `grading_id` and its position
among that grading's rows in R, appendix rows not counted. R is append-only
and a recovery is appended after its original, so when the shared file holds
n rows of a grading, they are R's first n, and the flush appends the rest in
R's order. Grading ids are UUIDs, so two machines that share a hostname, and
so a file, do not collide. A torn last line of R is left for the next flush.

**Reading it (#1833).** The union of `trial/*.jsonl` is every host's grades.
Fold it as `accounting.py` folds R: a run is identified by
`(grading_id, packet, target, dispatch_index)` and its state is the `status` of
the last `grade` record with that key, in file order. The `manifest` records
give each grading's enrolled reviewers, labels and per-run contexts. Two kinds
of grading have rows but no manifest: one whose manifest failed to write,
which `grade` records as a note rather than a failure, and the `no-input` rows
the driver writes for a repo half it never graded, under a `grading_id` of
their own.

### The read

`co-review-stats.py` takes `--ledger` more than once, and a directory as a
`--ledger` value means every `*.jsonl` in it, in sorted order. With sync on,
its default becomes the local ledger followed by
`~/.claude/co-review/shared/ledgers/`. The local file comes first, so this
machine's full rows win over its own redacted copies, which the existing
`(host, run_id)` rule then drops. A missing `shared/ledgers/` is not an error:
it is absent on a fresh machine, and a failed `--pull` may have just deleted
the clone, so the stats then read the local file alone, as with sync off. The
empty-ledger message names every path it looked at.

The existing rule needs no change, because each file keeps the one-block
layout: the flush appends whole blocks, in local order, and every shared file
begins with a run record, which resets the drop-after-a-repeat state at the
file boundary. The `seen` set carries across files, so a run that appears in
two files counts once.

The reader stays offline. `/co-review-stats` runs `--pull` first and then the
stats, and a failed flush still shows the table with its receipt line above
it. The flush needs the network and writes `~/.claude/co-review/shared/`,
neither of which the Bash sandbox allows, so the command runs it unsandboxed,
the way `recording.md` already runs the writer, and grants it with its own
`allowed-tools` entry (plus the `rtk` twin the machine's settings need).

### When the flush runs

- **At session end**, from a new `SessionEnd` hook in the plugin, running
  `--push`. With a usable clone and nothing new it makes no network call, so
  running it at the end of every session is cheap.
- **Before `/co-review-stats`**, running `--pull`.
- **By hand**, for a machine that wants to flush now.

**The session-end budget is 1.5 seconds**, and a plugin cannot raise it:
Claude Code kills a `SessionEnd` hook that overruns and discards its output,
and only a `timeout` in the user's own settings (up to 60 s) or
`CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS` extends it. A clone or push often
takes longer. The design survives the kill (steps 3, 4 and 8 make any partial
state harmless), but a killed flush pushes nothing. So the hook does not run
the flush itself: it starts the flush detached and exits at once. Detached
means a new session (`setsid`, or a double fork) with stdin, stdout and stderr
all redirected away from the hook, to `/dev/null` or a log file; Claude Code
refuses a hook whose background child keeps its output open. The flush then
finishes after the session has gone, **if** the harness does not kill the
hook's whole process group or session when it cancels the hook. Its docs do
not say, so this is unverified, and the Tests section carries a manual check
that must pass before the hook ships. If it fails, the fallback is Claude
Code's documented `async: true` hook (see "Decisions").

**A new session is not enough where the host uses systemd scopes.** Such a host
ends a session by killing every process in the scope's cgroup, and `setsid` does
not change a process's cgroup. So the detached flush first asks the systemd user
manager to move it into a transient scope of its own, which ends with the flush
and is killed after 10 minutes at most. The hook waits up to 1 second for the
move, because returning is what lets the host end the session. Where no user
manager answers (macOS, a container), the flush carries on as before.

The hook always exits 0. Its output goes to the debug log, not to any model's
context: Claude Code keeps `SessionEnd` output out of the conversation, shows
stderr to the user only on a non-zero exit, and has no way for this event to
add context.

### `/doctor`

A new check, written as a script that prints one line and never rows. When
`CO_REVIEW_LEDGER_REMOTE` is set, it confirms the clone is a valid repo and
that `git ls-remote` reaches the remote (unsandboxed, like the flush). When it
is unset, it reports sync as off, which is not a warning.

## Risks

- **Two machines with the same hostname** would share one file. Their
  `run_id`s still differ (each carries 4 random hex characters,
  `recording.md`), so nothing is double-counted. But each machine's step 7
  resets the shared file to the pushed copy and appends its own rows, so their
  pushes race. Step 8 retries once, and a loser that loses again pushes its
  rows on the next flush. Rows are delayed, never lost, because the watermark
  is the pushed file. Containers and cloned VMs are where this happens.
  Mitigation in scope: the writer and the flush both honour a `CO_REVIEW_HOST`
  override.
- **The watermark is the pushed file, and that cuts both ways.** Step 7's reset
  discards an unpushed commit, which is safe only while the local ledger still
  holds those rows. A local ledger deleted between a failed push and the next
  flush loses them. And rows removed from the remote come back from any
  machine whose local ledger still has them (see "The clone is disposable").
- **A cloud session's hostname may change every session** (inferred, not
  checked), so each one would add a new file. That is correct, just untidy:
  every file is a valid ledger and the union is unchanged.
- **The firewall now covers a second path.** The shared clone holds every
  machine's scores. The flush prints only its receipt, the hook's output does
  not reach a model, and the clone sits under the existing deny path. A
  session that runs `/co-review-stats` carries the scores in context exactly
  as today, and the same-session rule still applies.
- **A leaked field is permanent** until a history rewrite. The allowlist makes
  a leak something a person did on purpose, and the clone rules mean a rewrite
  cannot be undone by an old clone pushing the leak back.

## Tests

Bats, against a local bare repo as the remote (`file://`, created with
`git init --bare -b main`, since a bare repo whose `HEAD` names a branch that
does not exist clones with no `HEAD` at all), with
`GIT_CONFIG_GLOBAL=/dev/null`:

- Redaction: a run with every field set, plus an unknown field on a finding,
  reaches the shared file with exactly the allowlisted fields.
- A second `--push` with nothing new appends nothing, makes no commit, and
  does not contact the remote (an unreachable remote still says up to date).
- Rows committed but not pushed are pushed by the next `--push`, even with
  nothing new locally.
- A kill after the append, after the commit, and during the clone: the next
  `--push` produces the same shared file as an uninterrupted run.
- A deleted, half-cloned, mid-rebase or rewritten-upstream clone is discarded
  and recloned, and a dirty one is reset; the shared file comes out the same.
- Two sessions on one host: the second waits on the lock, and the shared file
  holds each run once.
- A writer appending during a flush: the flush copies either the whole block
  or none of it.
- A push rejected because another host pushed: fetched, reset, retried, the
  push succeeds, **the clone survives**, and the other host's file is
  untouched. The same with two machines sharing a hostname: both runs end up
  in the file.
- An empty remote: the first `--push` runs steps 3 to 7 with no upstream and
  creates `main` without recloning in a loop; a remote that has `main` but no
  file for this host gives an empty watermark.
- `--pull` right after a `--push` that failed with no clone: the stats still run,
  on the local ledger alone.
- `--pull` on a dirty clone and on a clone whose remote was rewritten: both end
  on the fetched upstream, the rewritten one by recloning.
- A flush that cannot get `shared.lock` within its bound prints
  `another flush is running` and exits 0.
- The receipt is the only output, the exit code is 0 on every failure, and the
  `❌` reason is one of the fixed words, never git's message.
- Manual, on a real Claude Code session: the `SessionEnd` hook returns within
  1.5 s, and the shared repo has the session's rows after it exits.
- Unset remote: `ledger sync: off`, exit 0, no clone made.
- Stats over two hosts' files plus the local ledger: run counts are the sum of
  distinct runs, and this machine's runs count once.
- Trial data: a graded row with finding text and a path, a `missing` row whose
  `reason` names a repo path, an appendix row and a manifest reach
  `trial/<host>.jsonl` with exactly the allowlisted fields, and no appendix
  row; a value of the wrong shape under an allowlisted key is written as
  `null`; a recovered row lands after its original, and a second `--push`
  adds nothing; `--pull` leaves every host's trial file in the clone.

## Decisions

Made by the owner on 2026-10-18.

1. **The shared repo is a new private `bestdan/co-review-ledgers`.** A repo of
   its own, so the flush's resets and reclones never act on anything else.
2. **`repo` is copied as-is.** It names work repos, but the shared repo is
   private to its owner, and copying it keeps `--repo` working on the merged
   data. Rejected: a salted hash (a salt to sync across machines) and dropping
   the field (`--repo` would see only local rows).
3. **The `SessionEnd` hook starts a detached flush**, and ships only after the
   manual check in Tests passes. If the detached flush does not survive the
   hook's cancellation, the fallback is an `async: true` hook, which Claude
   Code documents as running in the background with no timeout, provided
   `SessionEnd` accepts it. Rejected: asking the owner to raise the budget in
   their settings, and flushing only by hand and before `/co-review-stats`.
4. **Cloud sessions are out of scope.** Their rows stay lost, as today. Three
   unverified conditions decide whether they can be saved: the plugin is
   installed there, `CO_REVIEW_LEDGER_REMOTE` reaches the session, and the
   container can push to the shared repo. Checking them is
   [#1048](https://github.com/bestdan/workflow-skills/issues/1048).

## Graduation

- When built, the sync section moves into
  [`2026-07-14-reviewer-quality-score.md`](2026-07-14-reviewer-quality-score.md)
  §2 ("Several machines, one table"), replacing its pointer to #1041.
- The decision to copy `repo` as-is becomes a decision record.
