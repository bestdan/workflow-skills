#!/usr/bin/env python3
"""Entry point for the reviewer repo-access trial (design:
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md).

Usage:
  co-review-trial.py eligible <reviewer> --repo OWNER/NAME
      --mode {interactive,unattended,post} --reconciler-model M
      [--own-repo] [--selected] [--skipped] [--protocol PATH]
      [--trial-version V]
  co-review-trial.py gate <reviewer> [--trial-version V]
  co-review-trial.py detect [--trial-version V]
  co-review-trial.py reserve --reviewer R --run-id ID --capture-digest SHA256
      --model-id M --model-family F --effort E [--trial-version V]
  co-review-trial.py keygen [--trial-version V]
  co-review-trial.py check-key [--trial-version V]
  co-review-trial.py flush [--detach] [--trial-version V]
  co-review-trial.py store-check [--trial-version V]
  co-review-trial.py launch --pair FILE --capture ID --input FILE --run-dir DIR
      [--trial-version V]
  co-review-trial.py grade --run-dir DIR [--trial-version V]
  co-review-trial.py permissions-check <reviewer> [--trial-version V]
  co-review-trial.py audit [--trial-version V]
  co-review-trial.py amend --reason TEXT [--trial-version V]
  co-review-trial.py recover (--pair HOST/RUN_ID/REVIEWER | --all)
      [--trial-version V]
  co-review-trial.py purge [--trial-version V]
  co-review-trial.py candidates --mode {pr,local} [--repo OWNER/NAME]
      --review-mode {interactive,unattended,post} --reconciler-model M
      --reconciler-available {yes,no} [--reviewer NAME]... [--root DIR]
  co-review-trial.py start --run-id ID --mode {pr,local} --reviewer-diff OUT
      [--input-part FILE]... (--head SHA --raw-diff F | --base SHA)
      --config YML --root DIR --candidate R [--candidate R]
      --reconciler-model M [--trial-version V]
  co-review-trial.py wait-diff --run-id ID --reviewer R [--max-wait S]
  co-review-trial.py submit --run-id ID --sources FILE --findings FILE
      (--reconciler-model M | --reconciler-unknown) [--reconciler-reason R]
      [--diff FILE]
  co-review-trial.py appendix --run-id ID [--max-wait S]

Every subcommand but `store-check` and `detect` prints exactly one JSON line
on stdout and exits 0 for yes/open, 1 for no/closed, and 2 on error (bad
arguments, or an unreadable or malformed protocol or state file), when the
line is `{"error": "<reason>"}`. `reserve` and `flush` also exit 3 and 4, and
`reserve` 5, described below. `store-check` prints one plain /doctor line
instead and exits 0 (PASS) or 1 (WARN); it never exits 2. `detect` prints one
JSON line per reviewer.
`-h` and `--help` are the exception: argparse prints its usage text to stdout
and exits 0, with no JSON line.
`--post` reviews are expressed as `--mode post`; they are never eligible.
`eligible` does not evaluate the gate: the skill calls both.

`eligible`, `gate`, `reserve`, `launch`, `grade`, `start`, `check-key`,
`flush`, `permissions-check`, `audit`, `amend`, `recover` and `purge` read the
protocol --trial-version names, the default's when it is absent,
and keep their state in that version's state root (State records, below);
`keygen` reads no protocol but writes to that root. `store-check` and `detect`
cover every registered version unless --trial-version names one. A version that
is not registered is exit 2 (`store-check`: a WARN). No subcommand takes a
command, a working directory, an environment or a remote URL from its
caller.

- `launch` runs both children of one reserved pair, detached (double fork,
  setsid), and returns at once with {"detached": true, "run_dir"}. FILE holds
  `reserve`'s output line (or its `pair` object); the pair's reviewer selects
  the arm builders in ARM_BUILDERS (co-review-trial/arms.py), and --capture
  names the frozen capture (#1754) the repo child's export is built from.
  --input is the review input the reviewer's ordinary dispatch would have
  assembled (review_prompt.md, the conventions, any requests, the reviewer
  diff), read before detaching: the control child gets it byte for byte and
  the treatment child with the rubric's access clause replaced (arms.py).
  DIR must not exist or be
  empty; it is created 0700. The run itself, the run-dir files (`diff.done`
  is the one a caller waits on) and the timing fields are documented in
  co-review-trial/launcher.py. Child updates go to the outbox, and the
  detached launcher starts `flush --detach` as it exits. Exit 2 when the
  pair is malformed or not this trial's, its `model` is missing or is not
  the one the protocol pins, the reviewer has no arm builder for either
  child, the input does not open with review_prompt.md, or DIR is unusable;
  nothing is launched or recorded then.

- `permissions-check` is what makes the `permissions` gate record hold. It
  passes (exit 0) when the reviewer is enrolled, has both arm builders, and
  co-review's SKILL.md `allowed-tools` carries this script's grant,
  `Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial.py":*)`:
  the launcher runs both arms as its own subprocesses, so that grant is the
  treatment dispatch permission rule (coreview-rule-drift.py --trial reads
  it). It then writes T/permissions/<reviewer>.json and prints {"reviewer",
  "passed", "missing": [...], "settings_rule"}, where `settings_rule` is
  live, unverified, dead or missing: whether a settings rule covers the
  installed script (coreview-rule-drift.py analyze_trial ranks them).
  The check passes on the SKILL.md grant alone. `settings_rule` is reported
  and recorded but never required, and is not among `missing`: the grant
  covers co-review run as its command, and only a model-invoked co-review,
  which no command grant covers, needs the settings rule (measured in
  skills/co-review/references/permissions.md, "A model-invoked skill's grant
  is never applied"). Exit
  1 when any part fails; for an enrolled reviewer that also removes its
  existing record, so an earlier pass cannot keep the gate open. A name the
  protocol does not enroll touches no file.

- `grade` grades one enrolled review off the user's path, in the foreground
  (co-review-trial/grade.py holds the sequence). DIR holds `grade.json`,
  written by the skill (#1768):

      {"trial_version", "run_id", "host", "capture": "<capture id>",
       "live": {"diff": "<text>",
                "sources": [{"label": "Reviewer A", "findings": "<text>"}, ...]},
       "reconciler"?: {"planned": <model>|null, "actual": <model>|null},
       "enrolled": [{"reviewer": "codex", "label": "Reviewer C",
                     "pair_key": {...}, "launch_dir": "<absolute path>"}]}

  `live` is what the live reconciler got, `sources` in position order; the
  skill pastes each enrolled reviewer's `diff.out` into its label verbatim.
  `reconciler` is `submit`'s record, never put into a packet.
  Each `launch_dir` is that pair's `launch` run dir. Exit 2 (nothing graded)
  when the file is malformed, from another trial, names an enrolled label
  that is not a live label, repeats a label or reviewer, has a pair_key that
  is not this review's, has a launch_dir that is not an existing absolute
  path with a readable launch.json object for that pair, or has a capture
  that is not a capture id. It waits for every enrolled child to be
  terminal (bounded by the shared deadline plus a margin), starts the
  grading deadline when the wait ends, then grades the base packet and one
  swap packet per reviewer whose repo child reached a `.done` and left a
  `.out` against a `--purpose grader` export of the capture. One function renders packets,
  and one (arm_section) turns both `diff.out` and `repo.out` into findings
  text. Rows are appended, write-only and under one flock, to
  R = $HOME/.claude/co-review/trial-repo-access.jsonl: one per verdict
  object of a graded run, and one status row per missing, invalid or
  no-input run:

      {"schema": 1, "trial_version", "host", "run_id", "grading_id",
       "seed", "packet": "base"|"swap", "target": <reviewer>|null,
       "dispatch_index": <int>|null, "status":
       "graded"|"missing"|"invalid"|"no-input", "reason"?,
       "stderr_tail": <name>|null, "reply": <name>|null,
       "pair_keys": {reviewer: pair_key}, "source_contexts": {label:
       "diff"|"repo"|null}, "sources", "file", "line", "verdict", "issue",
       "evidence", "recommended_fix", "rationale", "omitted_path", "base_matches_live",
       "live_text_differs": [label]|null,
       "diff_no_output": [label], "graded_at": <iso>|null,
       "usage_attempt", "grader_input_tokens", "grader_output_tokens",
       "matcher_input_tokens", "matcher_output_tokens",
       "grader_cli_version": <x.y.z>|null,
       "grader_models": [<model>]|null,
       "reconciler_model": <model>|null}

  `grader_cli_version` is the `claude` version installed when the grading
  attempt began; the graders and matcher run whatever is installed when
  each starts (protocol cli.claude, version_policy "recorded": not pinned, since it
  updates itself; null when it could not be read). A graded run whose grader returned no verdict objects gets one row with
  every verdict field null, so every dispatched run leaves at least one row.
  `grader_models` is the models that run's own grader reported using (the
  keys of its JSON envelope's `modelUsage`, sorted), not the one asked for;
  null when it reported none, a run that never started included. A row
  without the field predates it. It stays on this host: the sync drops it.
  The model asked for is the grading's, in its manifest's `grader_model`. A
  model the CLI refuses leaves its run `invalid`, with what the CLI said in
  `reason`; no run is ever sent to another model instead.
  `reconciler_model` is the model that produced the live verdicts,
  grade.json's `reconciler.actual`, the same on every row of a grading and
  null when unknown. A row without the field predates it, is a recovery of a
  grading that does, or is a no-input row `submit` wrote. The sync drops it,
  as it drops `grader_models`.
  `stderr_tail` names the run-dir file holding the last 8 KiB of the grader's
  stderr. It is set on an invalid row when the grader emitted stderr and
  grading had a run dir. `reply` names the one holding the first 64 KiB of
  the grader's reply (grade.py's grader_reply), set on an invalid row when
  its envelope held one and grading had a run dir; a row without the field
  predates it. The sync drops both.
  A recovery's rows (`recover`, below) repeat the original's grading_id,
  seed, packet, target, dispatch_index, pair_keys, base_matches_live,
  live_text_differs and diff_no_output, and add `"recovered": true`; a row without the field is
  an original. A run's state is the status of the last row with its
  (grading_id, packet, target, dispatch_index).

  `source_contexts` is the arm each enrolled label carried in that packet
  (null for other sources, and for every label of a no-input run);
  `omitted_path` is co-review-snapshot.py's cites_omitted_path(file), so a
  finding the grader could not check can be left out of live-versus-base
  agreement; `base_matches_live` is false when an enrolled label's
  `diff.out` differs from its live text (graded all the same), trailing
  newlines and one terminal REVIEW_COMPLETE line on either side ignored;
  `live_text_differs` lists, in position order, the enrolled labels whose
  live text is not `diff.out` byte for byte, those endings included (null on
  a recovery of a grading whose manifest predates the field, and never
  synced);
  `diff_no_output` lists, in position order, the enrolled labels whose diff
  child left no `.out` or never reached a `.done`. Each such label carries
  its live findings in every packet, so the base packet stays the live
  packet; a label not listed carried its real `diff.out`, even when that
  holds no findings. The list is the same on every row of a grading and
  empty when every diff child left output. `graded_at` is when the grader
  exited, and null on a missing or no-input row. The usage fields are the
  same on every row one `grade` or `recover` appends: `usage_attempt` is a
  fresh hex id per append, and each count is that attempt's total over its
  started graders, or its matcher calls, input counting cached input, or
  null when any of them reported no usage (grade.py's attempt_usage). A row
  without them predates the fields, its usage unknown. Nothing inside a
  co-review run reads R, `grade` included: it is the trial's half of the ledger
  firewall. Only the owner-run `audit`, `recover` and `purge` read it,
  co-review-stats.py's owner-run trial report (co-review-trial/
  descriptive.py, for the file, line and issue the sync drops), and
  co-review-ledger-sync.py, which pushes it and the grading manifests,
  redacted through an allowlist (no `reason`, finding text, `file`, `line`
  or appendix rows), to trial/<host>.jsonl in the shared ledger repo; the
  record shapes are in dev_docs/designs/2026-10-18-co-review-ledger-sync.md.
  Before any grader starts, `grade` writes the grading record,
  T/gradings/<grading_id>/ (State records, below). Stdout is one line
  {"grading_id", "seed", "order": [{"packet", "target"}], "runs":
  [{"packet", "target", "dispatch_index", "status", "reason"?,
  "stderr_tail"?, "reply"?}],
  "deadline_hit",
  "base_matches_live", "live_text_differs", "diff_no_output",
  "omitted": {"base": n,
  "swap:<reviewer>": n},
  "appendix": null | {"swap_high": {reviewer: [verdict objects graded
  high that name its label]}}, "purge"?, "notes"?}; `appendix` is null when
  the grading deadline hit or the grade was cancelled. Exit 0 when every
  dispatched run graded (a no-input run does not count), 1 when any is
  missing or invalid, 2 on error; a failed append, or an appendix.json
  that cannot be written, is exit 2 with the full line plus "error". An
  exit 2 after grading ran is final: its rows may already be in R, so the
  caller (the `submit` and `appendix` subcommands) must never re-run
  `grade` for that run, which would append a second set under a new
  grading_id. On
  exit 0 the grading's content is purged at once (`purge`, below) and
  "purge" is {"capture": "purged"|"absent"|"shared",
  "packets": "purged"|"absent"} or {"error"}: "shared" means another
  grading's manifest names the same capture, so `grade`, which never reads
  R, leaves it to the owner's `purge` or its expiry.

  The appendix file. The skill (#1768) writes DIR/live-findings.json, the
  live report: a JSON array of {"file": str, "line": int|null, "issue":
  str, "severity": str}. For each reviewer whose swap run graded, its
  `swap_high` verdicts are matched against the live report plus its
  diff-only sibling's findings, which are the base run's verdict objects
  naming its label (for a label in `diff_no_output`, its live findings as
  the base run graded them; none when the base run did not grade). The
  survivors are then matched across reviewers and merged. Matching is a
  same-file prefilter (file stripped, a leading "./" dropped), then one
  `claude -p` call per comparison with any candidate, on the grading's
  matcher (models.matcher when it started, its manifest's `matcher_model`)
  with the prompt co-review-trial/matcher-prompt.md, whose sha256 must
  equal models.matcher_prompt_sha256 (checked before any comparison, so a
  grading that makes no call checks it too); a comparison with no
  candidate makes no call. Each call runs in its own process group, which
  is killed at the grading deadline or on a cancel. The model sees only
  each finding's id, file, line (a digit string read as its number) and
  issue, and answers {"pairs": [[a_id, b_id]]}. Every call is appended to
  DIR/matcher.jsonl as {"grading_id", "call", "purpose": "live:<reviewer>"|
  "cross", "model", "prompt_sha256", "input", "output": <text>|null,
  "error"?}, failed calls included. DIR/appendix.json is then written,
  atomically, before `grade` exits on every path where grading ran (exit
  1, and a failed append, included; not an exit 2 on bad input). When that
  write fails, `grade` exits 2 with "error" naming the file, so no exit 0
  or 1 is ever seen without it. The file is:

      {"grading_id", "findings": [{"file", "line", "issue",
       "recommended_fix", "raised_by": [reviewer]}]}  or
      {"skipped": "cancelled (<SIGNAL>)" | "grading deadline" |
       "live report missing" | "live report invalid" | "matcher not frozen"
       | "matcher failed: <reason>"}

  Each finding is a survivor's verdict fields, once per merged finding,
  `raised_by` sorted. A skip or failure at any step skips the whole
  appendix; the matcher must finish inside the grading deadline, checked
  once more after the last comparison. The appendix rows record what
  appendix.json delivered, and reach R in the same append as the
  grading rows: one row per finding, {"schema", "trial_version", "host",
  "run_id", "grading_id", "seed", "pair_keys", "base_matches_live",
  "live_text_differs", "diff_no_output", "reconciler_model" as on the
  grading rows, "appendix": true, "raised_by",
  "file", "line", "issue", "recommended_fix", "skipped": null}; with no
  finding, one row with "skipped": null and those five fields null; on a
  skip, one row with "skipped": "<reason>" and those five fields null.
  When appendix.json cannot be written (exit 2), the one row is "skipped":
  "appendix.json not written", a reason only R carries.
  Stdout's `appendix.swap_high` is unchanged by any of this.
- `audit` (owner-run) accounts for every pair and grading of this trial. It
  fetches every enrolled reviewer's pairs from the reservation store and
  reads R and T/gradings/, and prints {"trial_version", "clean",
  "non_terminal": [{"pair_key", "child", "disposition", "deadline",
  "past_deadline"}], "aborted": [{"pair_key", "child", "stage", "reason"}],
  "runs": [{"grading_id", "packet", "target",
  "dispatch_index", "status", "reason"?, "recoverable", "lost"?}],
  "ungraded": [{"grading_id", "packet", "target", "dispatch_index",
  "label", "reviewer", "arm"}], "no_input": [{"grading_id", "target",
  "reason"}], "counts": {reviewer: {"diff"|"repo": {"non_terminal",
  "aborted", "missing", "lost", "ungraded", "no_input"}}},
  "unattributed_ungraded", "bad_gradings", "skipped_lines",
  "reconciler_substituted": [{"run_id", "planned", "actual", "reason"?,
  "pair_keys": {reviewer: pair_key}}], "reconciler_changed": [<the same>],
  "unreadable_runs": [run_id],
  "grader_mismatch": [{"grading_id", "packet", "target", "dispatch_index",
  "status", "planned", "actual": [model]}], "grader_unrecorded":
  [{"grading_id", "packet", "target", "dispatch_index", "status"}],
  "model_mismatch": [{"pair_key", "reasons": [message]}],
  "model_unrecorded": [{"pair_key"}],
  "amendments": [{"seq", "date", "reason", "changed"}]|null,
  "unanticipated"?: [{"seq", "date", "reason", "uncovered"}],
  "after_safety_look"?: [{"seq", "date", "reason", "reviewers"}],
  "amendment_log"?: [message],
  "stamp_mismatch"?: [{"pair_key", "reasons": [message]}]}.
  `amendments` lists the amendment log's entries (State records, below), with
  `changed` recomputed; it is null for a single-file protocol, which then has
  none of the four keys after it. `unanticipated` lists each entry that
  changed a leaf, named in `uncovered`, that no prefix in the core's
  amendment_rule.fields covers. The merge refuses such an operations file, so
  this catches only a past entry written by hand; an entry absent from it is
  covered by a prefix, and nothing more is shown. `amendment_log` lists what
  is wrong with the log. `stamp_mismatch` lists each launched pair with a
  child whose `core_sha256`, `ops_sha256` or `plugin_version` is missing or
  differs from its sibling's, whose core is not the current core file, or
  whose operations file is in no log entry (T/outbox/, below, has the
  stamps). Any of the three non-empty makes the audit unclean.
  `after_safety_look` lists each entry dated after the safety look of the
  `reviewers` it names, and never changes `clean` or the exit. A reviewer's
  safety look is the latest `ended_at` among the children of its first 50
  pairs. A terminal child with no `ended_at` never ran (a pair `start`
  abandoned) and is passed over. With fewer pairs, one of those children not
  terminal, or no `ended_at` among them, the reviewer has no safety look and
  is not named.
  `aborted` lists
  each child `start` recorded `abandoned` because its pair was reserved and
  then refused before launch (its data's `aborted_stage`): the slot is
  spent and there is nothing to recover, so it does not make the audit
  unclean. `reconciler_substituted` lists this host's
  runs whose submit recorded a substituted reconciler, with every pair
  `start` reserved for the run, and `reconciler_changed` those that recorded
  a changed one (`submit`, below). Neither changes `clean` or the exit: what
  was graded deviated from the plan, and the grading is sound.
  `unreadable_runs` names run dirs whose submit.json or
  start.json could not be read. `grader_mismatch` lists each run with a row
  whose `grader_models` is anything but its grading's `grader_model` alone,
  a row a later recovery superseded included: `planned` is that model, from
  the grading's manifest, so a logged change of models.grader flags no
  grading started before it. A grading whose manifest has no `grader_model`
  (it predates the field), or that has no readable manifest, is held to the
  protocol's models.grader. A mismatch makes the audit unclean, and no recovery clears it.
  `grader_unrecorded` lists the graded runs with a row that names no model,
  so nothing shows who graded them; it only flags, and never changes `clean`
  or the exit. `model_mismatch` lists each launched pair with a child that
  ran and recorded no `model_id`, `model_family` or `effort` (T/outbox/,
  below), or whose two children ran and recorded different ones; it makes the
  audit unclean. A child that never spawned made no model call and is passed
  over. `model_unrecorded` lists instead each launched pair whose reservation
  has no `model` (it predates the field); it only flags, and never changes
  `clean` or the exit. `runs` holds every run whose state is
  missing or invalid, a manifest's run with no row at all included (its
  reason "no row": the grader died before its append). A run is
  `recoverable` when its manifest, its packet file with the manifest's
  digest and its capture all exist; otherwise `lost` says which is gone,
  and that grade is recorded loss. `ungraded` lists, for each graded run,
  each label in its manifest's labels_with_findings that no verdict row of
  the run names in `sources` (a verdict naming it beside another label is a
  documented duplicate). no-input runs are operational failures, listed
  apart and not loss. Counts go by reviewer and arm: a child by its own
  arm; the base packet counts against every enrolled reviewer's diff arm, a
  swap against its target's repo arm, and an ungraded label against its
  reviewer's arm in that packet (a label of no enrolled reviewer counts
  only in unattributed_ungraded). `skipped_lines` counts lines of R that
  are not a row (a torn last line). Exit 0 when nothing is non-terminal,
  missing, lost or ungraded, every grading dir has a readable manifest,
  `grader_mismatch` is empty, and `unanticipated` and `amendment_log` are
  empty or absent; 1 otherwise, 2 on error, an unset or unreadable store included (the
  reservation store or the capture store).
- `amend` (owner-run) records the operations file as it now stands in the
  amendment log beside it (State records, below), and prints the entry it
  added. Run it in the checkout the change is committed from. With no log it
  takes only `--reason freeze`, and only when the file's sha256 is the core's
  operations.initial_ops_sha256; with a log, `freeze` is refused. Exit 2, with
  the log unchanged, on that, on a protocol that does not load (an edit the
  merge refuses included), a single-file protocol, a blank reason, an
  operations file the last entry already records, or a log that is already
  broken.
- `recover` (owner-run) re-runs, through `grade`'s own path, the missing
  and invalid runs of every grading (`--all`) or of the gradings whose
  pair_keys name one pair, spelled HOST/RUN_ID/REVIEWER (the trial_version
  is the protocol's). Each run is sent its stored packet bytes, checked
  against the manifest's sha256, under the original grading_id and seed,
  against a fresh `--purpose grader` export of the manifest's capture; no
  child is waited on, and the grading deadline applies. The grader is the
  manifest's `grader_model`, even when models.grader has changed since; a
  manifest without one (it predates the field) uses models.grader. A run that is not
  recoverable (as in `audit`) is not run. Prints {"gradings": [ids],
  "runs": [{"grading_id", "packet", "target", "dispatch_index", "status":
  "graded"|"missing"|"invalid"|"lost", "reason"?}], "purged_captures",
  "purged_packets", "bad_gradings", "skipped_lines", "purge_errors"?:
  [{"grading_id", "error"}], "error"?}. A grading dir whose manifest is
  unreadable or malformed is listed in `bad_gradings` and never re-run. A
  graded run that left a label ungraded is recorded loss `recover` cannot
  repair. A grading complete after its recovery is purged as
  by `purge`; a purge failure is listed in `purge_errors` and does not
  change the exit code. Exit 0 when every selected run is
  now graded (nothing to do included), 1 when any is not or was lost, or
  under `--all` when `bad_gradings` is not empty (as in `audit`; `--pair`
  ignores them), 2 on error, a failed append or an unreadable capture store
  included.
- `purge` (owner-run) deletes repo content the trial no longer needs. A
  grading is complete when every dispatched run's state is graded (no-input
  runs do not block). For each complete grading it deletes T/gradings/
  <id>/packets/, and its capture once every grading naming that capture is
  complete, any trial version's gradings counted. It then deletes every
  capture created more than the recovery window ago
  (snapshot_policy.capture_recovery_window_days, else
  co-review-snapshot.py's RETENTION_DAYS; by `created_at`) whatever its
  grades, which turns them into recorded loss, and the packets/ of every
  grading whose capture is gone. A manifest is never deleted: it holds no
  repo content. Captures go through co-review-snapshot.py's own purge
  (`purge_one`, `purge_captures`). Prints {"purged_captures": [{"capture",
  "why": "complete"|"expired"}], "purged_packets": [ids], "kept_captures":
  [{"capture", "why": "grades missing"|"no grading"}],
  "window_days", "bad_gradings", "skipped_lines", "errors"?}. Exit 0, 1 when
  an item could not be purged, 2 on error.
- `gate` and the detached `launch` also run an opportunistic purge: expired
  captures and the packets of gradings whose capture is gone, and nothing
  else. It reads no rows, prints nothing, and any failure is ignored, so it
  never changes their output or exit code.
- `reserve` reserves the pair (trial_version, host, run_id, reviewer) in the
  reservation store (co-review-trial/store.py holds its layout), host being
  $CO_REVIEW_HOST or the hostname. It needs the reviewer enrolled,
  reservation_store.remote set, distinct from $CO_REVIEW_LEDGER_REMOTE (by
  host and path, store.same_remote, so the same repo spelled as another URL
  is refused too), and T/hmac.key matching the key commitment; the key is
  read once, and the bytes checked are the bytes used. --model-id,
  --model-family and --effort are what co-review resolved for the reviewer
  (driver.trial_model()), written into the reservation as `model`. A
  --model-id the protocol's literal pin rules out is exit 2 with the store
  untouched, and so is a retry whose model differs from the stored pair's. It
  prints {"outcome", "pair",
  "slot_order", "deadlines": {"diff", "repo"}, "position", "target"} and exits
  0 for `reserved` or `existing` (a retry of a pair already in the store,
  returned as it stands there: position, slot order and deadlines unchanged,
  child dispositions current), 1 for `refused` (target reached), 3 for
  `unreachable`,
  4 for `contended` (every push lost its race, or another run on this host
  held the store lock), 5 for `verification_pending`, and 2 for any error, a
  fetch or push URL that differs from the store remote included (after
  pushurl and insteadOf/pushInsteadOf rewrites), a push the remote refuses
  for good (a pre-receive hook, a protected branch), a malformed store file,
  and a store lock the filesystem cannot take. `reserve` never queues anything: an unreachable
  store is exit 3 and nothing is written. Before reserving it flushes a
  non-empty outbox inline and ignores that flush's result entirely.
  `verification_pending` is only for a protocol that leaves the reviewer's
  model to co-review: --model-family has no current verification for the
  installed CLI version (verified_version()), so `launch` would refuse the
  pair after its slot was spent. It is checked before the flush and the
  store, neither of which is touched. The line is then {"outcome",
  "reason"}, and a verification run is started exactly when `gate` would
  start one, for the family co-review resolves at that moment.
- `flush` sends the queued child updates (the outbox, below) to the store,
  oldest first, and prints {"outcome": "flushed"|"unreachable"|"contended"|
  "error", "flushed", "rejected", "remaining", "reason"?}. Exit 0 flushed:
  every update queued when the flush listed the outbox was sent or set aside;
  one queued while it ran is not sent, stays queued for the next flush, and
  is counted in `remaining`, the queue depth when the flush returned. Exit 3
  unreachable, 4 contended (another flush holds the outbox lock), 2 error (a
  lock the filesystem cannot take included). `--detach` forks into its own
  session and returns at once with {"detached": true, "log"}; the detached
  flush writes its own result line to T/last-flush.log, and
  {"outcome": "error", "reason"} there when the flush raised or the detach
  failed after its first fork. When the first fork itself fails, the flush
  runs in the foreground instead: it prints the plain `flush` line and exits
  as `flush` does, and writes the same line to T/last-flush.log.
- `store-check` is what makes the `store` gate record hold. For each
  registered version in registry order (or --trial-version's alone) it
  reads that protocol, builds T/store-clone in that version's root for
  reservation_store.remote, runs a live `ls-remote` and writes T/store.json
  there, and prints one line; the default protocol's line is the one below,
  and another version's names it, `co-review trial store (<version>)`. It
  exits 0 only when every line is a PASS. Each line is
  `PASS  co-review trial store — ...` (exit 0: the store is off because the
  remote is unset and the outbox holds nothing, queued or rejected, or the
  remote is reachable, the key matches and the outbox is empty) or
  `WARN  ...` (exit 1, naming each problem; with the remote unset, the
  queued and rejected counts). It never prints the remote URL.
- `detect` starts a re-verification as soon as a new CLI version is seen,
  whether or not the review at hand is eligible. For each registered version
  (or --trial-version's alone) and each reviewer it enrolls, it starts
  co-review-trial-verify.py in the background when every gate record but
  `cli_verification` holds, the installed version has no passing record (or,
  under the keyed layout below, none for the reviewer's isolation binding) and
  maybe_reverify()'s backoff allows it. It never waits for a run. Each line is
  {"reviewer", "installed", "reverify", "reason", "trial_version"}:
  `installed` is the installed version, null when it cannot be read or was
  not asked for (no consent names the reviewer); `reverify` is the version a
  run was just started for, else null; `reason` is `model_unavailable:
  <why>` when co-review resolves no model for the reviewer or the version
  pins another, `resolve error: <why>` when the resolver refused it, the
  error when no record can be keyed or bound (maybe_reverify()), or the
  error when one of the reviewer's state records is unreadable or malformed,
  else null. Exit 0 whether or not a run started. The cheap checks come
  first: the resolver (`agy models`, or `codex debug models` when the
  operator's config sets no effort) and the store probe (`git ls-remote`)
  run only when a run would otherwise start.
- `keygen` writes a new 32-byte T/hmac.key (mode 0600) and prints
  {"commitment": "<sha256 hex>", "path"}; it refuses (2) when a key exists.
- `check-key` prints {"key": "match"|"mismatch"|"absent"|"no-commitment",
  "commitment", "path"} and exits 0 only on a match. `gate` runs the same
  check for its key_commitment record.

## The driver: one subcommand per co-review hook

co-review calls these five and branches on their JSON
(co-review-trial/driver.py holds the logic and T/runs/<run_id>/'s layout).
`wait-diff`, `submit` and `appendix` act for the registered version whose
state root holds runs/<run_id>, with that version's protocol, and for the
default when none does; a run under two roots is exit 2.
Each runs the primitives above as subprocesses, so their exit codes are
exactly the CLI's. Exit 2 is `{"error"}` as everywhere, a failed read or
write of the run state included; 3 is --max-wait
running out first, `{"pending": true}`, with nothing stamped or recorded, so
calling again resumes the wait.

- `candidates` runs `detect` once, for every registered version, and ignores
  its result; then `eligible` (with --own-repo --selected) and, on exit
  0, co-review's model resolver and, when it gives a model this version can
  run, `gate`, for each protocol reviewer. A reviewer not
  named by --reviewer NAME is not selected; NAME=MODEL is read as NAME, and
  its MODEL ignored. Under --mode local with no
  --repo, the repo is origin's OWNER/NAME read in --root; no GitHub origin
  means no candidate. Prints {"mode", "repo", "candidates": [{"reviewer",
  "candidate": bool, "reason", "eligible": <its line>|null, "model":
  {"model_id", "model_family", "effort"}|null, "gate": <its
  line>|null}]}; exit 0 when any is a candidate, else 1. A reviewer with no
  usable model has the reason `model_unavailable: <why>`. A closed gate's is
  `gate closed: <cause>` when `gate`'s `cause` is one of driver.NAMED_CAUSES,
  else `gate closed: <missing records>`. An exit 2 from
  either check is that reviewer's reason, never fatal, and so is the
  resolver's refusal (`resolve error: <why>`). With
  --reconciler-available no, neither check runs and every selected
  reviewer's reason is "planned reconciler <M> unavailable".
  It acts for the registered version whose reconciler rule accepts M
  (protocol_for_reconciler), else the default, whose `eligible` then
  reports reconciler-vendor-mismatch. Both checks run for that version, and
  the line adds its "trial_version", which `start` takes as --trial-version.
  A registry error (a malformed protocol file or an unusable
  reconciler_vendor pattern, or two versions claiming M)
  exits 2 for the whole command, before any reviewer is checked.
- `start` captures once (co-review-snapshot.py `capture`), writes OUT from
  the capture (`diff --json`, written beside OUT and renamed into place),
  then for each --candidate: co-review's model resolver, `reserve` with what
  it gave, the input (review_prompt.md, each
  --input-part in order, then OUT) with the opening stamp, and `launch`.
  --reconciler-model is the planned model, the one `candidates` was given:
  start.json keeps it as `planned_reconciler` for `submit`, and it is not
  checked against the cohort again.
  Prints {"run_id", "trial_dir", "capture": {"capture_id", "digest"}|null,
  "reviewer_diff": {"written", "path", "exit"?, "report"?: diff's line},
  "reviewers": [{"reviewer", "status": "enrolled"|"fallback", "stage"?:
  "capture"|"diff"|"resolve"|"reserve"|"input"|"launch", "reason"?, "reserved",
  "outcome"?: reserve's outcome, "abandoned"?, "pair_key"?, "run_dir"?}]};
  exit 0 when any reviewer is enrolled, else 1. A fallback reviewer is
  dispatched the ordinary way, on its own route. A capture or diff failure
  enrolls nobody and leaves OUT unwritten (the skill writes it the ordinary
  way); an empty diff (exit 3) enrolls nobody either. A reviewer whose model
  does not resolve, or is not the one the version pins, stops at `resolve`
  with a `candidates` reason and no slot taken. `reserved: true` on a
  fallback means the slot is consumed. When its input or its launch was
  refused (a launch exit other than 0 or a timeout, with no launch.json
  written) and reserve reported both children still `reserved`, `start`
  queues both children `abandoned` with data
  {"aborted_stage", "reason", "usage": "zero"} and starts the flush;
  `abandoned` says whether that was queued.
  `audit` lists such a pair under `aborted`. Any other reserved fallback
  stays non-terminal for `audit`. Never mark one yourself.
- `wait-diff` waits for the reviewer's `diff.done` up to
  deadlines.shared_deadline_seconds plus 60s from its opening stamp, then
  appends the closing stamp and, only when the diff child `ran`, runs
  coreview-reviewer-gate.py `classify --stamps`. Prints {"reviewer",
  "disposition": "ran"|"failed"|"timed-out"|"abandoned", "reason",
  "classify": {"disposition", "agent", "verdict"?, "class"?, "reason"?}|null,
  "record": "ran"|"failed"|"timed-out", "ready_at": <closing stamp>,
  "duration_s", "output": <diff.out path>|null}. `output` is set only when
  the child ran and classify said ran; `record` is the run record's
  disposition. Exit 0 when output is set, else 1. A repeat call returns the
  saved result and never stamps again; one whose result failed to save
  reuses the closing stamp it wrote.
- `submit` reads --sources, the reconciler's sources in label order as
  [{"label", "findings", "reviewer"?}] (`reviewer` tags an enrolled
  reviewer's pasted diff.out and is stripped from grade.json), and
  --findings, the reconciler's array. A reviewer is graded only when its
  wait-diff output is set and a source carries its tag. Every launched
  reviewer that is not gets one no-input row in R (the shape of grade's
  no-input rows plus "submit_skip": true), so `audit` lists its ungraded
  repo half under `no_input`. With one or more graded it writes
  grade/grade.json (checked by grade's own parser first) and
  grade/live-findings.json, starts `grade` detached, and records the time
  the live report is shown. Prints {"started", "skipped_line": "➖ skipped —
  <why>"|"➖ none — no reviewer enrolled"|null, "enrolled": [reviewer],
  "not_enrolled": [{"reviewer", "reason"}], "reconciler": {"planned",
  "actual", "substituted", "changed", "reason"?}, "record_error"?,
  "shown_at_error"?}; exit 0 when grade started, 1 when it did not.
  --reconciler-model names the model that produced the live verdicts
  (--reconciler-unknown when no metadata names one, recorded as null);
  `planned` is the model `start` recorded; for a run started before it did,
  the protocol's eligibility.reconciler_model, else null. An unknown model,
  or one the version's reconciler rule rejects, is `substituted`; one the
  rule accepts that is not `planned` is `changed`. Either way the pair keeps
  its slot and is graded as usual, submit.json keeps the record, and `audit`
  lists it. --reconciler-reason says why. When
  `grade` itself cannot be started, that is exit 1 too: the skip line names
  the error and each graded reviewer also gets a no-input row, so `appendix`
  returns at once. A source tagged with a reviewer `start` did not launch is
  exit 2. A second submit for one run is exit 2: grade never runs twice.
  With no reviewer launched it records nothing, so a repeat is the same
  exit 1.
- `appendix` renders the "Repo-access appendix" section. With no reviewer
  enrolled, or submit's skip, it returns at once with no extra time.
  Otherwise it waits for the detached grade to exit, up to
  deadlines.shared_deadline_seconds plus grading_deadline_seconds from
  grade's start, and reads grade/appendix.json. It never starts or re-runs
  grade. Prints {"outcome": "none-enrolled"|"skipped"|"grading-deadline"|
  "grading-failed"|"no-findings"|"findings", "summary", "findings":
  [{"file", "line", "issue", "severity", "recommended_fix", "raised_by"}],
  "extra_time_s"|null, "extra_time", "markdown"}; exit 0. In `markdown`
  each finding's Comment-style label is the literal `<label>`, for the skill
  to fill in.

The protocol defaults to co-review-trial/repo-access-v2.json beside this
script. Its `pinned_files` are repo-relative paths under the plugin root, each
pinned to a sha256 hex digest, or null until the protocol is frozen.

A protocol is one <stem>.json, or is split into files that sit together:

- <stem>.core.json, the scientific commitments. Frozen: a change is a new
  version and a new cohort. This is the file the registry holds.
- <stem>.ops.json, the operational bindings. Amendable under the core's rule.
- <stem>.amendments.jsonl, the log of those amendments (State records,
  below).

load_protocol() merges the operations file into the core and returns the one
dict every caller reads, so a caller cannot tell the two forms apart but by
the pins below. The merge refuses, as an error:

- a core with no operations file, or an operations file with no core beside
  it, or two files whose trial_version differs;
- a leaf (any value but a non-empty object) set by both files;
- an operations leaf no prefix in the core's `amendment_rule.fields` covers.
  A prefix is a dotted path matched by whole keys: `models.grader` covers
  itself and everything under it, never `models.grader_x`. Each maps to
  "recorded", or to "reported_by:<secondary analysis>" when the field can
  affect what is graded or how. `trial_version` needs no prefix; `pinned_files`
  does;
- a core whose `model_requirements` is not a list of exactly
  same_model_and_effort_per_pair, exact_models_recorded, one_grader_per_pair
  and isolation_verified_before_enrollment, or one that sets models.grader,
  models.matcher or reservation_store.remote, which are operations fields;
- `models.reviewers` in either file: co-review chooses the reviewer models.

Each file pins its own `pinned_files`, and no path may be in both. The merged
dict carries them as `pinned_files_core` and `pinned_files_ops`, with their
union as `pinned_files`; the gate's `frozen` record needs both sets to hold,
and an amendment log with nothing wrong with it.

The registry (registry()) is every *.json in co-review-trial/ but the
*.ops.json, keyed by its trial_version: the default first, then the others by
file name. A protocol whose `superseded_by` names its successor is closed and
is not registered: repo-access-v1.json is kept for the record, and
repo-access-v2 took over its store, key and state root
(dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "CLI versions"). A
second file with a registered version is an error, and so is a version that is not
a safe path segment or that names one of T's own entries.
protocol_for_reconciler() finds the version whose reconciler rule accepts a
given model, and two versions claiming one model is an error. The rule is
eligibility.reconciler_vendor, a pattern matched from the start of the model
ID; a version without one takes only its exact eligibility.reconciler_model
(driver.py's reconciler_matches). repo-access-astra-v1 is v2 for reviews gpt-6.3-astra
reconciles, a cohort of its own, with its own key commitment and store
remote.

## State records

This file is the one home of the record layout. Everything lives under
T = $HOME/.claude/co-review-trial/, resolved at call time. T is the default
protocol's state root: its records are the T/ paths below. Every other
registered version keeps the same records under its own root,
T/<trial_version>/, so two protocols never overwrite each other's
verification, permissions, cohorts, key, store or runs. Three things stay
shared at T: T/consent.json (operator consent does not depend on the
protocol), T/gradings/ (each manifest names its trial_version) and the
capture store. Nothing here reads
$HOME/.claude/co-review/ but R, and only the owner-run `audit`, `recover`
and `purge` read that: the trial keeps its records apart so they cannot
distort the historical reviewer scores.

- <stem>.amendments.jsonl — not under T: it sits beside a split protocol's
  two files and is committed with them. Written only by `amend`, append-only,
  one JSON object per line: {"seq", "date": "<iso>", "reason", "ops": <the
  parsed operations file>, "ops_sha256": "<sha256 of that file's bytes>",
  "previous_ops_sha256", "changed": [[key, ...], ...]}. `changed` is the
  sorted key paths of the leaves that differ from the entry before; a path is
  an array because a pinned path has dots in it. It is informational: every
  reader recomputes it. Entry 0 is the file as frozen: `seq` 0, `reason`
  "freeze", `previous_ops_sha256` null, `changed` [], and `ops_sha256` equal
  to the core's operations.initial_ops_sha256, the sha256 of the operations
  file at freeze. `frozen` does not hold while that field is unset.
  amendment_log_problems() is the check `gate` and `audit` share: every line
  is such an object, `seq` has no gap, each `previous_ops_sha256` is the
  entry before's `ops_sha256`, each `changed` is the recomputed one, entry 0
  is the frozen file with `reason` "freeze", and the last entry's hash and `ops` are the operations
  file's. A hash is of bytes, which `ops` does not keep, so an earlier
  entry's `ops` is not checked against its `ops_sha256`.
- T/consent.json — operator consent per provider and repo:
  {"<owner>/<repo>": ["codex", "agy"]}. Malformed is an error. `gate` needs
  the reviewer consented in at least one repo; `eligible` checks the repo
  under review.
- T/cohorts.json — {"<reviewer>": {"status": "open"|"paused"|"closed",
  "enrolled": <int>}}. An absent file or reviewer means the cohort is not
  open; `enrolled` at or past the protocol's
  allocation.target_pairs[reviewer] means it is full.
- T/store.json — written by `store-check`: {"trial_version": ...,
  "remote": "<url>", "reachable": true, "checked_at": "<iso>"}. The `store`
  gate record holds only when `remote` equals the protocol's
  reservation_store.remote, `reachable` is true, T/store-clone exists with that
  remote as its origin (and no pushurl or url.<base>.insteadOf or
  pushInsteadOf rewrite sends its fetch or push elsewhere), and the
  launch-slot key matches its commitment. `gate` also probes the remote
  with git ls-remote so a cached success cannot mask an outage.
- T/hmac.key — the launch-slot key, written by `keygen`. Its commitment
  holds when sha256(key bytes) hex equals the protocol's
  launch_slots.key_commitment.
- T/store-clone/ — a bare, shallow, disposable clone of
  reservation_store.remote, used by `reserve`, `flush` and `store-check`; safe
  to delete (`store-check` rebuilds it).
- T/store.lock — flock that keeps two runs on one host out of the clone at
  once.
- T/outbox/ — child updates waiting for the store, one file each, named
  <ns, 20 digits>-<pid>-<4 hex>.json so name order is queue order. ns is
  time_ns(), raised to one past both the last ns this process named and the
  newest ns still queued (outbox_ns), so a backward clock step cannot sort
  a later update ahead of an earlier one. That order holds within a process
  and after any update already queued; two processes queuing at the same
  moment can tie on ns and fall back to pid order, which is harmless since
  each pair's updates all come from its one launcher process:
  {"pair_key", "child", "disposition", "data", "queued_at"}, mode 0600. Every
  update of a pair that `launch` ran has these in `data`, the same on both
  children: `cli_version`; `core_sha256` and `ops_sha256`, the hashes of the
  protocol files it ran under (a single-file protocol is its own core, with a
  null `ops_sha256`); and `plugin_version`. Once a child's command is built,
  its updates also have `model_id`, `model_family` and `effort` (arms.py),
  which siblings must share. `effort` is the one the child runs at. For agy
  it is the pair's, which the model ID names. For codex it is the pair's when
  the command passes it, else the default codex's catalog gives the model, so
  a codex child's can differ from the reservation's. Written
  by queue_child_update(), which never touches the network. Dot-prefixed files
  are half-written temps and are ignored. `flush` sends them in order and
  deletes each once stored (a repeat is a no-op in the store, so a flush that
  died between send and delete is safe). An unreachable, contended or failing
  store stops the flush with the rest still queued; an update the store
  rejects, or a file that is not a valid update, moves to T/outbox/rejected/
  and does not block the queue.
- T/outbox.lock — flock held while a flush runs, so two flushes never send the
  same file.
- T/last-flush.log — the last `flush --detach` receipt, overwritten each time:
  the flush's result line, or {"outcome": "error", "reason"}.
- T/children/ — the launcher's per-child workspaces, one random 0700
  directory each, removed when the run ends; the directory itself is 0300,
  so a child cannot list it to find its sibling's.
- T/gradings/<grading_id>/manifest.json — the grading record `grade` writes
  before any grader starts, metadata only, kept forever:
  {"schema": 1, "trial_version", "host", "run_id", "grading_id", "seed",
  "capture", "created_at", "base_matches_live", "live_text_differs",
  "diff_no_output", "grader_cli_version", "grader_model",
  "matcher_model": <model>|null, "reconciler_model": <model>|null,
  "enrolled": [{"reviewer", "label", "pair_key"}], "runs":
  [{"dispatch_index", "packet", "target", "sha256", "labels",
  "labels_with_findings", "contexts": {label: "diff"|"repo"|null}}]}.
  `runs` lists the dispatched runs (no-input runs are only in R); `labels`
  is the packet's labels in position order, `labels_with_findings` those
  whose findings section is not "(none)", and `sha256` the packet's bytes.
  `grader_model` and `matcher_model` are models.grader and models.matcher as
  the grading started (null: no matcher set). Every run of the grading uses
  that grader, `recover`'s included. `reconciler_model` is the rows' field of
  that name, for `recover`'s rows. A manifest without them predates them.
  Dirs 0700, files 0600.
- T/gradings/<grading_id>/packets/<dispatch_index>.in — each dispatched
  packet's exact bytes, what `recover` resends. They hold repo content, so
  they are purged with the capture.
- Captures live in co-review-snapshot.py's store
  ($CO_REVIEW_TRIAL_HOME/captures, else T/captures); see that script.
- The per-host CLI verification record, at one of two paths
  (keyed_verification(); record_file()):
  - legacy, a protocol that pins the reviewer's model in
    models.reviewers.<reviewer> (v2, astra-v1):
    T/verification/<reviewer>.json;
  - keyed, one that leaves the model to co-review: two records, and both must
    hold. T/verification/<reviewer>/<cli_version>/structural.json has the
    checks no model can affect, shared by every family on that version, and
    <model_family>.json beside it has the rest, one per family. Effort is not
    part of the key. The version and the family must be safe path segments
    (store.is_segment()) and the family not `structural`, else nothing is
    verified, launched or written.
  Written atomically by co-review-trial-verify.py only when every check it
  holds passes. A check that fails removes the record that holds it: under
  the keyed layout the records of other families and other CLI versions stay.
  {"trial_version": ..., "reviewer": ...,
  "cli_version": "<x.y.z>" (the installed version, parsed as
  installed_version() does), "passed": true, "checks": {"<check>":
  {"passed": true, "detail": {...}}}, "protocol_sha256": "<sha256 of the
  protocol file's bytes>", "checked_at": "<iso>"}, for agy
  "extra_exclusions": ["<repo-relative path>", ...], and for codex on a
  host whose system layer forces hooks on "allowed_managed_hooks":
  ["<command>", ...]. Both keyed records add "binding_sha256"
  (isolation_binding_sha256() as the run started), and "core_sha256" and
  "ops_sha256" (protocol_digests()), and both carry codex's
  "allowed_managed_hooks". Only the family's has "model_id", "model_family"
  and agy's "extra_exclusions". The gate reads only trial_version, reviewer,
  passed, cli_version, agy extra_exclusions, codex allowed_managed_hooks and
  a keyed record's model_family and binding_sha256: a keyed record holds only
  while its binding is the protocol's now, so an amendment that leaves the
  binding alone costs no verifier run. The file digests are provenance, never
  compared. For codex the gate re-reads the system layer
  (codex_managed_hooks()): hooks forced on there run in every arm, so each
  must be on that list, in both keyed records.
  The protocol pins no reviewer CLI version (cli.<reviewer>.version_policy
  "verified"): the `cli_verification` gate record holds when this record
  names the installed version, or under the keyed layout when that version's
  structural record and the one of the family co-review resolves now both
  hold (verified_version()). So there `gate` and `detect`
  each run co-review's resolver, even when a record exists; `launch` reads
  the record of the family reserved with the pair instead. It stamps the
  version on both children's store updates (`data.cli_version`), so the
  analysis can group pairs by it.
- T/verification/<reviewer>.attempt.json — the last verification run:
  {"trial_version", "reviewer", "cli_version", "started_at": <epoch s>,
  "outcome": "passed"|"failed"|"not_run"|"setup_error",
  "finished_at": <epoch s>, "error"?: "<why>"}, under the keyed layout the
  "model_family" it ran, and for codex the "allowed_managed_hooks" the run was
  given. "error" is what a `not_run` or `setup_error` run printed, clipped to
  500 characters; verification_cause() reads it. There is one attempt file per
  reviewer, so under the keyed layout it also has "families" when other
  families ran on that CLI version: {<model_family>: {"cli_version",
  "started_at", "outcome"?, "finished_at"?, "error"?}}, each one's last run
  (other_families()). The attempt's own family is never in it.
  maybe_reverify() (from `gate`, `detect` or `reserve`) writes it without
  `outcome` and `finished_at` when it starts a run, and so does
  co-review-trial-verify.py before its live runs (record_start()); as it ends
  that script writes it whole (record_outcome()), also when the owner ran it
  by hand.
  When that run could not be spawned, what is left is the allow-list and
  "families", or no file when there is neither (drop_claim()).
  `failed` is its exit 1, a check that executed and failed; `not_run` and
  `setup_error` are its exit 2. No `outcome` and a free running lock is a run
  that crashed, or stopped before it knew this folder. "Backoff" in
  maybe_reverify() says when each is retried.
- T/verification/<reviewer>.running.lock — flock the verifier holds for its
  whole run, so a held lock is a run in flight.
- T/verification/<reviewer>.reverify.log — an automatic run's output.
  T/verification/reverify.lock serializes the claim. `gate`'s line
  {"reviewer", "gate", "missing", "cause", "reverify", "trial_version"} names
  in `reverify` the version a run was just started for, else null, and in
  `cause` the one thing that keeps the gate closed (gate_cause(), and
  verification_cause() when only `cli_verification` is missing), null when it
  is open: one of driver.NAMED_CAUSES, or the record's own name.
- T/verification/agy-extra-exclusions.txt, or under the keyed layout
  T/verification/agy/<cli_version>/<model_family>.agy-extra-exclusions.txt —
  the convention files whose planted marker reached an agy arm's output,
  written with agy's record (removed with it): repo-relative paths, one per
  line after a `#` comment line, the format `co-review-snapshot.py export
  --exclude-file` reads. For launch we materialize the verified protocol list
  in the private run dir.
- T/runs/<run_id>/ — the driver's per-run state: start.json, each
  reviewer's pair, stamps, input and launch run dir, its wait-diff result,
  submit.json and the grade/ dir (co-review-trial/driver.py lays it out).
- T/permissions/<reviewer>.json — treatment permission check, written by
  `permissions-check`: {"trial_version": ..., "reviewer": ..., "passed":
  true, "checked_at": "<iso>", "settings_rule":
  "live"|"unverified"|"dead"|"missing"}.

A record carrying a trial_version other than the protocol's counts as
missing, so a stale record from an earlier trial can never open a new one.
"""

from __future__ import annotations

import argparse
import fcntl
import functools
import hashlib
import importlib.util
import json
import os
import plistlib
import pwd
import re
import secrets
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = (
    Path(__file__).resolve().parent / "co-review-trial" / "repo-access-v2.json"
)
# The registry: every protocol file here, the default included (registry()).
PROTOCOL_DIR = DEFAULT_PROTOCOL.parent
MODES = ("interactive", "unattended", "post")
GATE_RECORDS = (
    "consent",
    "store",
    "key_commitment",
    "cli_verification",
    "permissions",
    "frozen",
)
VERSION_RE = re.compile(r"\d+(?:\.\d+)+\S*")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_TIMEOUT_SECONDS = 15
OUTBOX_LOCK_WAIT_SECONDS = 2.0
# Longer than verifying()'s momentary probe of the same lock.
RUNNING_LOCK_WAIT_SECONDS = 2.0
KEY_BYTES = 32
RESERVE_EXIT = {
    "reserved": 0,
    "existing": 0,
    "refused": 1,
    "unreachable": 3,
    "contended": 4,
    "verification_pending": 5,
}
FLUSH_EXIT = {"flushed": 0, "unreachable": 3, "contended": 4, "error": 2}
STORE_CHECK_NAME = "co-review trial store"

_STORE_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_store",
    Path(__file__).resolve().parent / "co-review-trial" / "store.py",
)
assert _STORE_SPEC is not None and _STORE_SPEC.loader is not None
store = importlib.util.module_from_spec(_STORE_SPEC)
_STORE_SPEC.loader.exec_module(store)

_LAUNCHER_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_launcher",
    Path(__file__).resolve().parent / "co-review-trial" / "launcher.py",
)
assert _LAUNCHER_SPEC is not None and _LAUNCHER_SPEC.loader is not None
launcher = importlib.util.module_from_spec(_LAUNCHER_SPEC)
# dataclasses resolve a class's module through sys.modules.
sys.modules[_LAUNCHER_SPEC.name] = launcher
_LAUNCHER_SPEC.loader.exec_module(launcher)

_GRADE_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_grade",
    Path(__file__).resolve().parent / "co-review-trial" / "grade.py",
)
assert _GRADE_SPEC is not None and _GRADE_SPEC.loader is not None
grade = importlib.util.module_from_spec(_GRADE_SPEC)
sys.modules[_GRADE_SPEC.name] = grade
_GRADE_SPEC.loader.exec_module(grade)

_ARMS_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_arms",
    Path(__file__).resolve().parent / "co-review-trial" / "arms.py",
)
assert _ARMS_SPEC is not None and _ARMS_SPEC.loader is not None
arms = importlib.util.module_from_spec(_ARMS_SPEC)
sys.modules[_ARMS_SPEC.name] = arms
_ARMS_SPEC.loader.exec_module(arms)

_ACCOUNTING_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_accounting",
    Path(__file__).resolve().parent / "co-review-trial" / "accounting.py",
)
assert _ACCOUNTING_SPEC is not None and _ACCOUNTING_SPEC.loader is not None
accounting = importlib.util.module_from_spec(_ACCOUNTING_SPEC)
sys.modules[_ACCOUNTING_SPEC.name] = accounting
_ACCOUNTING_SPEC.loader.exec_module(accounting)

_DRIVER_SPEC = importlib.util.spec_from_file_location(
    "co_review_trial_driver",
    Path(__file__).resolve().parent / "co-review-trial" / "driver.py",
)
assert _DRIVER_SPEC is not None and _DRIVER_SPEC.loader is not None
driver = importlib.util.module_from_spec(_DRIVER_SPEC)
sys.modules[_DRIVER_SPEC.name] = driver
_DRIVER_SPEC.loader.exec_module(driver)

# Each enrolled reviewer's arm builders, {"diff": Builder, "repo": Builder}
# (launcher.Builder), from co-review-trial/arms.py (#1766). `launch` refuses
# a reviewer missing either one.
ARM_BUILDERS: Dict[str, Dict[str, Any]] = arms.arm_builders(
    launcher, PLUGIN_ROOT, lambda: active_protocol_path()
)
CAPTURE_ID_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*$")


class TrialError(Exception):
    """Exit 2: bad arguments or unreadable/malformed input."""


class Parser(argparse.ArgumentParser):
    # argparse would print usage to stderr and exit 2 with nothing on stdout;
    # callers parse stdout, so usage errors must still emit the JSON line.
    def error(self, message):
        raise TrialError(message)


def trial_home() -> Path:
    """T: the default protocol's state root, and home of the shared consent."""
    return Path.home() / ".claude" / "co-review-trial"


# --- the protocol registry -------------------------------------------------------

# The version this process acts for, with its protocol file, when it is not
# the default protocol's. main() resets it; activate() and activate_run() set
# it. None keeps every path where it has always been, at T.
_active: Optional[Tuple[str, Path]] = None
VERSION_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# T's own entries, which a version's root T/<trial_version> must never shadow.
RESERVED_ROOT_NAMES = frozenset(
    (
        "captures",
        "children",
        "cohorts.json",
        "consent.json",
        "exports",
        "gradings",
        "hmac.key",
        "last-flush.log",
        "outbox",
        "outbox.lock",
        "permissions",
        "runs",
        "store-clone",
        "store.json",
        "store.lock",
        "verification",
    )
)


def registry() -> Dict[str, Path]:
    """Every registered protocol, trial_version -> file: the default protocol
    first, then each other *.json in PROTOCOL_DIR by name, except an
    operations file, which its core loads (one with no core is an error), and
    one whose
    `superseded_by` names its successor (a closed protocol kept for the
    record). A version other than the default's names a directory under T,
    so it must be a safe path segment and not one of T's own entries; two
    files with one version are an error. A default protocol outside
    PROTOCOL_DIR (a test's stand-in) shadows the file there that carries its
    version."""
    default = load_protocol(DEFAULT_PROTOCOL)["trial_version"]
    out: Dict[str, Path] = {default: DEFAULT_PROTOCOL}
    outside = DEFAULT_PROTOCOL.resolve().parent != PROTOCOL_DIR.resolve()
    for path in sorted(PROTOCOL_DIR.glob("*.json")):
        if path.name.endswith(OPS_SUFFIX):
            core = path.with_name(path.name[: -len(OPS_SUFFIX)] + CORE_SUFFIX)
            if not core.is_file():
                raise TrialError(f"{path}: operations file has no {core.name}")
            continue
        if path.resolve() == DEFAULT_PROTOCOL.resolve():
            continue
        proto = load_protocol(path)
        version = proto["trial_version"]
        if (version == default and outside) or proto.get("superseded_by"):
            continue
        if version in out:
            raise TrialError(
                f"{path}: trial_version {version!r} is already registered by"
                f" {out[version]}"
            )
        if not VERSION_SEGMENT_RE.match(version) or version in RESERVED_ROOT_NAMES:
            raise TrialError(
                f"{path}: trial_version {version!r} cannot name a state root"
            )
        out[version] = path
    return out


def reconciler_matches(proto: Dict[str, Any], model: str) -> bool:
    """driver.reconciler_matches(), with an unusable pattern as a TrialError."""
    try:
        return bool(driver.reconciler_matches(proto, model))
    except ValueError as exc:
        raise TrialError(str(exc)) from exc


def protocol_for_reconciler(model: str) -> Optional[str]:
    """The registered trial_version whose reconciler rule accepts `model`, or
    None. TrialError when more than one does: which cohort a review enrolls
    in must never depend on file order."""
    found = [
        version
        for version, path in registry().items()
        if reconciler_matches(load_protocol(path), model)
    ]
    if len(found) > 1:
        raise TrialError(f"reconciler model {model!r} is claimed by {', '.join(found)}")
    return found[0] if found else None


def version_root(version: str, default: str) -> Path:
    """The state root of `version`, given the default protocol's version."""
    return trial_home() if version == default else trial_home() / version


def activate(version: Optional[str]) -> None:
    """Act for `version` from here on: its protocol and its state root. None,
    or the default protocol's version, is the default. TrialError when the
    version is not registered."""
    global _active
    if version is None:
        _active = None
        return
    protocols = registry()
    if version not in protocols:
        raise TrialError(
            f"trial version {version!r} is not registered"
            f" (registered: {', '.join(protocols)})"
        )
    default = next(iter(protocols))
    _active = None if version == default else (version, protocols[version])


def activate_run(run_id: str) -> None:
    """Act for the version whose state root holds runs/<run_id>, so the
    driver's later hooks find the run `start` made. None holding it leaves
    the default, so the driver reports the missing run as it always has."""
    activate(None)
    if not store.is_segment(run_id):
        return
    protocols = registry()
    default = next(iter(protocols))
    try:
        holders = [
            v
            for v in protocols
            if (version_root(v, default) / "runs" / run_id).is_dir()
        ]
    except OSError as exc:
        raise TrialError(f"run state: {exc}")
    if len(holders) > 1:
        raise TrialError(f"run {run_id!r} exists under {', '.join(holders)}")
    if holders:
        activate(holders[0])


def state_root() -> Path:
    """The active version's state root: T for the default protocol, else
    T/<trial_version>."""
    return trial_home() if _active is None else trial_home() / _active[0]


def active_protocol_path() -> Path:
    return DEFAULT_PROTOCOL if _active is None else _active[1]


def active_protocol() -> Dict[str, Any]:
    return load_protocol(active_protocol_path())


def version_args() -> List[str]:
    """The flag that carries the active version to a child of this script."""
    return [] if _active is None else ["--trial-version", _active[0]]


def read_json(path: Path) -> Optional[Any]:
    """Parsed JSON at `path`, None when absent; TrialError when unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise TrialError(f"{path}: unreadable: {exc}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TrialError(f"{path}: malformed JSON: {exc}")


def read_object(path: Path) -> Optional[Dict[str, Any]]:
    data = read_json(path)
    if data is not None and not isinstance(data, dict):
        raise TrialError(f"{path}: expected a JSON object")
    return data


def get(obj: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


# --- the protocol's files ----------------------------------------------------

CORE_SUFFIX = ".core.json"
OPS_SUFFIX = ".ops.json"
LOG_SUFFIX = ".amendments.jsonl"
MODEL_REQUIREMENTS = (
    "same_model_and_effort_per_pair",
    "exact_models_recorded",
    "one_grader_per_pair",
    "isolation_verified_before_enrollment",
)
# Set by the operations file, so a core that also sets one would freeze it.
OPS_ONLY_FIELDS = (
    ("models", "grader"),
    ("models", "matcher"),
    ("reservation_store", "remote"),
)
AMENDMENT_CLASS_RE = re.compile(r"recorded|reported_by:\S.*")
KeyPath = Tuple[str, ...]


def protocol_files(path: Path) -> Dict[str, Optional[Path]]:
    """The files of the protocol at `path`: {"core", "ops", "log"}. Only a
    <stem>.core.json has the last two; they are named, not checked to exist."""
    if not path.name.endswith(CORE_SUFFIX):
        return {"core": path, "ops": None, "log": None}
    stem = path.name[: -len(CORE_SUFFIX)]
    return {
        "core": path,
        "ops": path.with_name(stem + OPS_SUFFIX),
        "log": path.with_name(stem + LOG_SUFFIX),
    }


def has_path(obj: Any, keys: KeyPath) -> bool:
    """True when `keys` is set, a null included."""
    for key in keys:
        if not isinstance(obj, dict) or key not in obj:
            return False
        obj = obj[key]
    return True


def amendable_prefixes(path: Path, core: Dict[str, Any]) -> List[KeyPath]:
    """The core's amendment_rule.fields as key paths, once its shape holds."""
    fields = get(core, "amendment_rule", "fields")
    if not isinstance(fields, dict):
        raise TrialError(f"{path}: amendment_rule.fields must be an object")
    for name, kind in fields.items():
        if not all(name.split(".")):
            raise TrialError(f"{path}: amendment_rule.fields has a bad path {name!r}")
        if not isinstance(kind, str) or not AMENDMENT_CLASS_RE.fullmatch(kind):
            raise TrialError(
                f'{path}: amendment_rule.fields {name!r} must be "recorded" or'
                ' "reported_by:<secondary analysis>"'
            )
    return accounting.rule_prefixes(fields)


def check_core(path: Path, core: Dict[str, Any]) -> None:
    requirements = core.get("model_requirements")
    if (
        not isinstance(requirements, list)
        or not all(isinstance(r, str) for r in requirements)
        or sorted(requirements) != sorted(MODEL_REQUIREMENTS)
    ):
        raise TrialError(
            f"{path}: model_requirements must be exactly"
            f" {', '.join(MODEL_REQUIREMENTS)}"
        )
    for keys in OPS_ONLY_FIELDS:
        if has_path(core, keys):
            raise TrialError(f"{path}: {'.'.join(keys)} belongs in the operations file")


def merge_ops(
    path: Path, core: Dict[str, Any], ops: Dict[str, Any], at: KeyPath = ()
) -> Dict[str, Any]:
    """`core` with every leaf of `ops` added. TrialError when both set one."""
    out = dict(core)
    for key, value in ops.items():
        if key not in out:
            out[key] = value
        elif all(isinstance(v, dict) and v for v in (out[key], value)):
            out[key] = merge_ops(path, out[key], value, at + (key,))
        else:
            raise TrialError(f"{path}: {'.'.join(at + (key,))} is also set in the core")
    return out


def merge_protocol(
    core_path: Path, core: Dict[str, Any], ops_path: Path
) -> Dict[str, Any]:
    """The core with its operations file merged in. The module docstring has
    the rules; each broken one is a TrialError."""
    ops = read_object(ops_path)
    if ops is None:
        raise TrialError(f"{ops_path}: operations file not found")
    prefixes = amendable_prefixes(core_path, core)
    check_core(core_path, core)
    if ops.get("trial_version") != core.get("trial_version"):
        raise TrialError(
            f"{ops_path}: trial_version {ops.get('trial_version')!r} is not the"
            f" core's {core.get('trial_version')!r}"
        )
    pins = {}
    for path, data in ((core_path, core), (ops_path, ops)):
        if has_path(data, ("models", "reviewers")):
            raise TrialError(
                f"{path}: models.reviewers is co-review's choice, not the trial's"
            )
        pins[path] = data.get("pinned_files", {})
        if not isinstance(pins[path], dict):
            raise TrialError(f"{path}: pinned_files must be an object")
    ops = {k: v for k, v in ops.items() if k != "trial_version"}
    for leaf in accounting.leaves(ops):
        if not accounting.covered(leaf, prefixes):
            raise TrialError(
                f"{ops_path}: {'.'.join(leaf)} is not in the core's"
                " amendment_rule.fields"
            )
    both = sorted(set(pins[core_path]) & set(pins[ops_path]))
    if both:
        raise TrialError(f"{ops_path}: pinned in the core too: {', '.join(both)}")
    bare = {k: v for k, v in core.items() if k != "pinned_files"}
    ops.pop("pinned_files", None)
    return {
        **merge_ops(ops_path, bare, ops),
        "pinned_files": {**pins[core_path], **pins[ops_path]},
        "pinned_files_core": pins[core_path],
        "pinned_files_ops": pins[ops_path],
    }


def load_protocol(path: Path) -> Dict[str, Any]:
    """The protocol at `path` as one dict: the file itself, or for a
    <stem>.core.json, the core merged with its operations file."""
    proto = read_object(path)
    if proto is None:
        raise TrialError(f"{path}: protocol not found")
    ops_path = protocol_files(path)["ops"]
    if ops_path is not None:
        proto = merge_protocol(path, proto, ops_path)
    if not isinstance(proto.get("trial_version"), str):
        raise TrialError(f"{path}: protocol has no trial_version")
    reviewers = proto.get("reviewers")
    if not isinstance(reviewers, list) or not all(
        isinstance(r, str) for r in reviewers
    ):
        raise TrialError(f"{path}: protocol reviewers must be a list of names")
    return proto


# --- the amendment log -------------------------------------------------------


def log_entry(line: bytes) -> Optional[Dict[str, Any]]:
    """One line of the log as an entry; None when it is not one. `seq`,
    `previous_ops_sha256` and `changed` are the chain check's to judge."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if (
        not isinstance(entry, dict)
        or not {"seq", "previous_ops_sha256", "changed"} <= set(entry)
        or accounting._parse_iso(entry.get("date")) is None
        or not isinstance(entry.get("reason"), str)
        or not isinstance(entry.get("ops"), dict)
        or not isinstance(entry.get("ops_sha256"), str)
    ):
        return None
    return entry


def read_amendment_log(path: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The entries of the log at `path`, and why any of it could not be read.
    A line that is not an entry is left out of the entries."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return [], [f"{path.name}: not found"]
    except OSError as exc:
        return [], [f"{path.name}: unreadable: {exc}"]
    entries, problems = [], []
    for number, line in enumerate(data.removesuffix(b"\n").split(b"\n"), 1):
        entry = log_entry(line)
        if entry is None:
            problems.append(f"{path.name}: line {number} is not a log entry")
        else:
            entries.append(entry)
    return entries, problems


def log_chain_problems(
    proto: Dict[str, Any], entries: List[Dict[str, Any]]
) -> List[str]:
    """What is wrong between the entries, and with entry 0."""
    problems = []
    previous: Optional[Dict[str, Any]] = None
    for index, entry in enumerate(entries):
        if type(entry["seq"]) is not int or entry["seq"] != index:
            problems.append(f"entry {index}: seq is {entry['seq']!r}")
        prior_sha = None if previous is None else previous["ops_sha256"]
        if entry["previous_ops_sha256"] != prior_sha:
            problems.append(
                f"entry {index}: previous_ops_sha256 is not the entry before's"
            )
        changed = (
            []
            if previous is None
            else accounting.changed_leaves(previous["ops"], entry["ops"])
        )
        if entry["changed"] != [list(leaf) for leaf in changed]:
            problems.append(f"entry {index}: changed is not what its ops changed")
        previous = entry
    initial = get(proto, "operations", "initial_ops_sha256")
    if initial is None:
        problems.append("the core has no operations.initial_ops_sha256")
    elif entries and entries[0]["ops_sha256"] != initial:
        problems.append("entry 0 is not the core's operations.initial_ops_sha256")
    if entries and entries[0]["reason"] != "freeze":
        problems.append(f"entry 0: reason is {entries[0]['reason']!r}, not 'freeze'")
    return problems


def amendment_log_problems(
    proto: Dict[str, Any], files: Optional[Dict[str, Optional[Path]]]
) -> List[str]:
    """What is wrong with a split protocol's amendment log, `files` being its
    protocol_files(); empty when nothing is. A single-file protocol has none."""
    if "pinned_files_core" not in proto:
        return []
    ops_path, log_path = (files or {}).get("ops"), (files or {}).get("log")
    if ops_path is None or log_path is None:
        return ["the split protocol's files were not named"]
    entries, problems = read_amendment_log(log_path)
    problems += log_chain_problems(proto, entries)
    if entries:
        last = entries[-1]
        if sha256_file(ops_path) != last["ops_sha256"]:
            problems.append(f"{ops_path.name} is not the last entry's: run `amend`")
        elif accounting.canonical(read_object(ops_path)) != accounting.canonical(
            last["ops"]
        ):
            problems.append(f"the last entry's ops is not {ops_path.name}'s content")
    return problems


def load_consent() -> Dict[str, List[str]]:
    path = trial_home() / "consent.json"
    data = read_object(path)
    if data is None:
        return {}
    for repo, reviewers in data.items():
        if not isinstance(reviewers, list) or not all(
            isinstance(r, str) for r in reviewers
        ):
            raise TrialError(f"{path}: {repo!r} must map to a list of reviewer names")
    return data


def current_record(path: Path, proto: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The record at `path` when it belongs to this trial version, else None."""
    record = read_object(path)
    if record is None or record.get("trial_version") != proto["trial_version"]:
        return None
    return record


def run_version(argv: List[str]) -> Optional[str]:
    """The single subprocess seam; tests replace it. None when the CLI is
    absent, fails or hangs. It runs with the children's environment, so agy's
    updater is off and the probe reports the version the children run."""
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=VERSION_TIMEOUT_SECONDS,
            env=arms.child_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout + proc.stderr


def installed_version(argv: Any) -> Optional[str]:
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) for a in argv)
    ):
        return None
    out = run_version(argv)
    if out is None:
        return None
    match = VERSION_RE.search(out)
    return match.group(0) if match else None


def sha256_file(path: Path, strict: bool = False) -> Optional[str]:
    """Hex digest, or None when the file is unreadable. `strict` is for state
    records: only an absent file is None, and any other failure is an error,
    as read_json treats the JSON records."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError as exc:
        if strict:
            raise TrialError(f"{path}: unreadable: {exc}")
        return None


def pins_hold(pins: Any, root: Path) -> bool:
    if not isinstance(pins, dict) or not pins:
        return False
    for rel, digest in pins.items():
        if not isinstance(digest, str) or not SHA256_RE.match(digest):
            return False
        # A pin names a relative path without `..`. Resolution follows
        # symlinks, so the file may live outside the plugin; what the pin
        # guarantees is that its content matches the pinned sha256.
        pure = PurePosixPath(rel)
        if pure.is_absolute() or ".." in pure.parts:
            return False
        if sha256_file(root / pure) != digest:
            return False
    return True


# --- checks ------------------------------------------------------------------


def key_path() -> Path:
    return state_root() / "hmac.key"


def read_key(proto: Dict[str, Any]) -> Tuple[str, Optional[bytes]]:
    """(status, key bytes): status is match | mismatch | absent |
    no-commitment, and the bytes are those the status was computed from,
    read once, so a key swapped on disk afterwards cannot be used under
    this check. The bytes are None unless the key was read. The one home of
    the key check: `gate`, `check-key` and `reserve` all reach it. The key
    is not read when there is no commitment to hold it to; an unreadable key
    is a TrialError."""
    commitment = get(proto, "launch_slots", "key_commitment")
    if commitment is None:
        return "no-commitment", None
    path = key_path()
    try:
        key = path.read_bytes()
    except FileNotFoundError:
        return "absent", None
    except OSError as exc:
        raise TrialError(f"{path}: unreadable: {exc}")
    match = hashlib.sha256(key).hexdigest() == commitment
    return ("match" if match else "mismatch"), key


def key_status(proto: Dict[str, Any]) -> str:
    """read_key's status alone, for the checks that never use the key."""
    return read_key(proto)[0]


def eligibility_reasons(args: argparse.Namespace, proto: Dict[str, Any]) -> List[str]:
    reviewer = args.reviewer
    if reviewer not in proto["reviewers"]:
        # Consent and cohort have no meaning for a reviewer the trial
        # does not enroll, so listing them would only be noise.
        return ["reviewer-not-enrolled"]
    reasons = []
    if args.mode in (get(proto, "eligibility", "excluded_modes") or []):
        reasons.append("post-excluded")
    elif args.mode not in (get(proto, "eligibility", "modes") or []):
        reasons.append("mode-not-eligible")
    if not args.own_repo:
        reasons.append("not-own-repo")
    if not reconciler_matches(proto, args.reconciler_model):
        reasons.append("reconciler-vendor-mismatch")
    if not args.selected:
        reasons.append("not-selected")
    if args.skipped:
        reasons.append("skipped")
    if reviewer not in load_consent().get(args.repo, []):
        reasons.append("no-consent")
    reasons.extend(cohort_reasons(reviewer, proto))
    return reasons


def cohort_reasons(reviewer: str, proto: Dict[str, Any]) -> List[str]:
    path = state_root() / "cohorts.json"
    cohort = get(read_object(path), reviewer)
    if cohort is None:
        return ["cohort-not-open"]
    if not isinstance(cohort, dict):
        raise TrialError(f"{path}: {reviewer!r} must be an object")
    reasons = []
    if cohort.get("status") != "open":
        reasons.append("cohort-not-open")
    enrolled = cohort.get("enrolled")
    target = get(proto, "allocation", "target_pairs", reviewer)
    # `type(...) is int`, not isinstance: bool is an int subclass, so
    # `"enrolled": false` would otherwise count as an empty cohort.
    if type(enrolled) is not int or enrolled < 0 or type(target) is not int:
        # An uncountable cohort cannot be shown to have room left.
        reasons.append("cohort-full")
    elif enrolled >= target:
        reasons.append("cohort-full")
    return reasons


def input_hashes_hold(proto: Dict[str, Any], root: Path) -> bool:
    """Check the rendered inputs as well as the files they come from."""
    try:
        rubric = (root / arms.RUBRIC).read_bytes()
        treatment = arms.treatment_rubric(rubric)
    except (OSError, ValueError):
        return False

    def pointers(diff: str, repo: str) -> Dict[str, str]:
        return {
            "diff": hashlib.sha256(diff.encode()).hexdigest(),
            "repo": hashlib.sha256(repo.encode()).hexdigest(),
        }

    inputs = proto.get("rubrics_and_conventions")
    return (
        get(inputs, "rubric_sha256")
        == {
            "diff": hashlib.sha256(rubric).hexdigest(),
            "repo": hashlib.sha256(treatment).hexdigest(),
        }
        and get(inputs, "pointer_sha256")
        == {
            "codex": pointers(arms.CODEX_POINTER, arms.CODEX_REPO_POINTER),
            "agy": pointers(arms.AGY_POINTER, arms.AGY_REPO_POINTER),
        }
        and pins_hold(
            {
                "scripts/co-review-trial/matcher-prompt.md": get(
                    proto, "models", "matcher_prompt_sha256"
                )
            },
            root,
        )
    )


def agy_exclusions(
    proto: Dict[str, Any], record: Optional[Dict[str, Any]]
) -> Optional[List[str]]:
    paths = get(proto, "snapshot_policy", "agy_extra_exclusions")
    if (
        get(record, "reviewer") != "agy"
        or get(record, "passed") is not True
        or not isinstance(get(record, "cli_version"), str)
        or not isinstance(paths, list)
        or paths != get(record, "extra_exclusions")
    ):
        return None
    if not all(
        isinstance(path, str) and re.fullmatch(r"[a-zA-Z0-9_./-]+", path)
        for path in paths
    ):
        return None
    return paths


MANAGED_TOML = ("managed_config.toml", "requirements.toml")


def codex_system_dir() -> Path:
    """codex's system layer; CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR moves it for tests."""
    return Path(os.environ.get("CO_REVIEW_TRIAL_CODEX_SYSTEM_DIR") or "/etc/codex")


MDM_KEYS = ("config_toml_base64", "requirements_toml_base64")


def codex_mdm_forced() -> List[str]:
    """codex config that macOS MDM forces on this host, which the gate does
    not decode, so each is a blocker. codex reads `config_toml_base64` and
    `requirements_toml_base64` from the `com.openai.codex` domain only when
    MDM forces them, and forced preferences live under /Library/Managed
    Preferences (the device's, then the user's). An unreadable profile, or
    a user the gate cannot resolve, blocks too. Cloud-managed requirements are not checked here.
    CO_REVIEW_TRIAL_MANAGED_PREFS_DIR moves the root for tests."""
    root = Path(
        os.environ.get("CO_REVIEW_TRIAL_MANAGED_PREFS_DIR")
        or "/Library/Managed Preferences"
    )
    out: List[str] = []
    paths = [root / "com.openai.codex.plist"]
    if root.is_dir():
        try:
            # The real uid's account, not $USER: the environment can name
            # another user and send the check to the wrong profile.
            paths.append(
                root / pwd.getpwuid(os.getuid()).pw_name / "com.openai.codex.plist"
            )
        except (KeyError, OSError) as exc:
            out.append(
                "cannot resolve the current user to check user-level "
                f"managed preferences under {root}: {exc}"
            )
    for path in paths:
        if not path.exists():
            continue
        try:
            with path.open("rb") as fh:
                prefs = plistlib.load(fh)
        except (OSError, plistlib.InvalidFileException, ValueError) as exc:
            out.append(f"unreadable: {path}: {exc}")
            continue
        if not isinstance(prefs, dict):
            out.append(f"unreadable: {path}: not a dictionary")
            continue
        out += [f"MDM forces codex {k}: {path}" for k in MDM_KEYS if k in prefs]
    return out


def _hook_handlers(doc: Any) -> List[Dict[str, Any]]:
    """Every handler in a hooks table, `{Event: [{matcher?, hooks: [...]}]}`.
    Raises ValueError on a shape codex would not load, so a reader that
    cannot account for a hook fails closed."""
    if not isinstance(doc, dict):
        raise ValueError("hooks is not a table")
    out: List[Dict[str, Any]] = []
    for event, groups in doc.items():
        if event == "state":  # trust entries, not hooks
            continue
        if not isinstance(groups, list):
            raise ValueError(f"hooks.{event} is not a list")
        for group in groups:
            handlers = get(group, "hooks")
            if not isinstance(handlers, list):
                raise ValueError(f"hooks.{event} has a group with no hooks list")
            for h in handlers:
                if not isinstance(h, dict):
                    raise ValueError(f"hooks.{event} has a non-table handler")
                out.append(h)
    return out


def codex_managed_hooks() -> Dict[str, Any]:
    """What codex's system layer does to hooks on this host.

    `forced_on`: managed_config.toml or requirements.toml pins
    `[features] hooks = true`, which overrides the trial home's `hooks =
    false`. `commands`: every system-layer command hook (hooks.json and the
    inline `[hooks]` of the system TOML files), sorted and unique. `other`:
    handlers that are not command hooks, which no allow-list entry can name.
    `unreadable`: system files that exist but could not be read or parsed.
    `managed_unreadable`: the subset of those that could force hooks on, so
    whether hooks are forced is unknown. The system config.toml cannot force
    them: the trial home's user-layer `hooks = false` outranks it."""
    root = codex_system_dir()
    forced = False
    handlers: List[Dict[str, Any]] = []
    unreadable: List[str] = []
    managed_unreadable: List[str] = []
    try:
        import tomllib  # type: ignore[import-not-found]
    except ImportError:
        tomllib = None  # type: ignore[assignment]
    for name in ("config.toml", *MANAGED_TOML):
        path = root / name
        if not path.exists():
            continue
        try:
            if tomllib is None:
                raise ValueError("tomllib unavailable (Python 3.11+ needed)")
            cfg = tomllib.loads(path.read_text(encoding="utf-8"))
            pin = get(cfg, "features", "hooks")
            if name in MANAGED_TOML and pin is not None and not isinstance(pin, bool):
                raise ValueError("features.hooks is not a boolean")
            if name in MANAGED_TOML and pin is True:
                forced = True
            if "hooks" in cfg:
                handlers += _hook_handlers(cfg["hooks"])
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            unreadable.append(f"{path}: {exc}")
            if name in MANAGED_TOML:
                managed_unreadable.append(f"{path}: {exc}")
    path = root / "hooks.json"
    if path.exists():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("hooks.json is not an object")
            # codex defaults an absent `hooks` key to no hooks.
            handlers += _hook_handlers(doc.get("hooks", {}))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            unreadable.append(f"{path}: {exc}")
    commands = sorted(
        {
            h["command"]
            for h in handlers
            if h.get("type") == "command" and isinstance(h.get("command"), str)
        }
    )
    other = [
        json.dumps(h, sort_keys=True)
        for h in handlers
        if not (h.get("type") == "command" and isinstance(h.get("command"), str))
    ]
    return {
        "forced_on": forced,
        "commands": commands,
        "other": other,
        "unreadable": unreadable,
        "managed_unreadable": managed_unreadable,
    }


def managed_hooks_blockers(allowed: Any) -> List[str]:
    """Why codex's system hooks keep the trial closed on this host, given the
    operator's allow-list (a list of command strings, matched exactly); empty
    when they do not. Hooks that are not forced on never run in an arm, whose
    home sets `hooks = false`, so they need no allow-list. A managed file
    that cannot be read leaves that unknown, so it blocks either way.
    `allowed` that is not a list means no verification ran with hooks
    forced on, which is the only run that shows codex skipping the arms'
    untrusted hooks, so a forced host blocks on that too. Config that MDM
    forces on codex is not decoded, so it blocks either way."""
    mdm = codex_mdm_forced()
    if mdm:
        return mdm
    m = codex_managed_hooks()
    if m["managed_unreadable"]:
        return [f"unreadable: {u}" for u in m["managed_unreadable"]]
    if not m["forced_on"]:
        return []
    if not isinstance(allowed, list):
        return [
            "hooks are forced on but the verification ran without them; "
            "re-run co-review-trial-verify.py --reviewer codex"
        ]
    ok = set(allowed)
    return (
        [f"unreadable: {u}" for u in m["unreadable"]]
        + [f"not a command hook: {o}" for o in m["other"]]
        + [f"not allow-listed: {c}" for c in m["commands"] if c not in ok]
    )


def keyed_verification(proto: Dict[str, Any], reviewer: str) -> bool:
    """Whether `reviewer`'s verification records are keyed by CLI version and
    model family: the protocol pins no model for it, so co-review's choice can
    change under a record. Under a pin the verifier refuses any other model,
    and there is one record per reviewer."""
    return get(proto, "models", "reviewers", reviewer) is None


def keyed_record_file(reviewer: str, cli_version: Any, model_family: Any) -> Path:
    """The keyed record's path. TrialError when the version or the family is
    not a safe path segment: an agy model ID can hold a `/`, and a pair's
    family comes from a file. TrialError too for a family that would name the
    shared structural record, in any letter case: some file systems fold it."""
    shared = keyed_structural_file(reviewer, cli_version)
    if not store.is_segment(model_family) or model_family.casefold() == shared.stem:
        raise TrialError(
            f"{reviewer}: model family {model_family!r} cannot key a record"
        )
    return shared.with_name(f"{model_family}.json")


def keyed_structural_file(reviewer: str, cli_version: Any) -> Path:
    """The record every family on that CLI version shares. TrialError when the
    version is not a safe path segment."""
    if not store.is_segment(cli_version):
        raise TrialError(f"{reviewer}: CLI version {cli_version!r} cannot key a record")
    return state_root() / "verification" / reviewer / cli_version / "structural.json"


def keyed_structural_record(
    reviewer: str, proto: Dict[str, Any], cli_version: Any
) -> Optional[Dict[str, Any]]:
    """The shared structural record, or None when it is absent or unreadable:
    a run then makes every check and replaces it. TrialError only when the
    version cannot key one."""
    path = keyed_structural_file(reviewer, cli_version)
    try:
        return current_record(path, proto)
    except TrialError:
        return None


def keyed_record_holds(
    record: Optional[Dict[str, Any]],
    reviewer: str,
    cli_version: str,
    binding: str,
    family: Optional[str] = None,
) -> bool:
    """Whether a keyed record passed for this CLI version under this isolation
    binding, and for `family` when given (the structural record names none).
    When it does not, a verifier run is what fixes it."""
    return (
        get(record, "passed") is True
        and get(record, "reviewer") == reviewer
        and get(record, "cli_version") == cli_version
        and get(record, "binding_sha256") == binding
        and (family is None or get(record, "model_family") == family)
    )


def record_file(
    reviewer: str, proto: Dict[str, Any], cli_version: Any, model_family: Any
) -> Path:
    """The verification record for that version and family, which only a keyed
    protocol's path depends on (keyed_verification())."""
    if keyed_verification(proto, reviewer):
        return keyed_record_file(reviewer, cli_version, model_family)
    return state_root() / "verification" / f"{reviewer}.json"


def verified_version(
    reviewer: str, proto: Dict[str, Any], family: Optional[str] = None
) -> Optional[str]:
    """The installed CLI version, when this host's passing verification record
    is for that version, else None. The protocol pins no CLI version
    (cli.<reviewer>.version_policy is "verified"): whatever is installed may
    enroll once co-review-trial-verify.py has passed on it, so an update
    closes the gate until the new version passes. Under a keyed protocol
    (keyed_verification()) that version's structural record and `family`'s
    must both hold for the reviewer's isolation binding now; otherwise
    `family` is ignored."""
    if get(proto, "cli", reviewer, "version_policy") != "verified":
        return None
    if keyed_verification(proto, reviewer):
        return _keyed_verified_version(reviewer, proto, family)
    record = current_record(record_file(reviewer, proto, None, None), proto)
    version = get(record, "cli_version")
    if (
        get(record, "reviewer") != reviewer
        or get(record, "passed") is not True
        or not isinstance(version, str)
        or (reviewer == "agy" and agy_exclusions(proto, record) is None)
        # Hooks forced on by codex's system layer run in every arm; only
        # the ones the verification allow-listed may, and a change there
        # since then closes the gate.
        or (
            reviewer == "codex"
            and bool(managed_hooks_blockers(get(record, "allowed_managed_hooks")))
        )
    ):
        return None
    # Last: the CLI is only invoked once the record holds.
    installed = installed_version(get(proto, "cli", reviewer, "version_command"))
    return installed if installed == version else None


def _keyed_verified_version(
    reviewer: str, proto: Dict[str, Any], family: Optional[str]
) -> Optional[str]:
    """verified_version() under a keyed protocol. A binding or a key that
    cannot be computed is None."""
    try:
        binding = isolation_binding_sha256(proto, reviewer)
        # The version is part of the records' path.
        installed = installed_version(get(proto, "cli", reviewer, "version_command"))
        path = record_file(reviewer, proto, installed, family)
        structural = keyed_structural_record(reviewer, proto, installed)
    except TrialError:
        return None
    assert installed is not None  # None keys no record
    record = current_record(path, proto)
    if not (
        keyed_record_holds(structural, reviewer, installed, binding)
        and keyed_record_holds(record, reviewer, installed, binding, family)
    ):
        return None
    if reviewer == "agy" and agy_exclusions(proto, record) is None:
        return None
    # As in verified_version(), for the list each record was made with.
    if reviewer == "codex" and any(
        managed_hooks_blockers(get(r, "allowed_managed_hooks"))
        for r in (structural, record)
    ):
        return None
    return installed


ISOLATION_PINS = (
    "scripts/co-review-trial-verify.py",
    "scripts/co-review-trial/arms.py",
)


def isolation_binding_sha256(proto: Dict[str, Any], reviewer: str) -> str:
    """What a keyed verification record is reused on (keyed_record_holds()), so
    that an amendment that leaves it alone needs no new verifier run. It
    covers the reviewer's `cli` entry, the snapshot policy, the verifier's and
    arms.py's pinned hashes, and the command each arm runs, whose flags
    coreview-dispatch.py (an operations file) sets. The model and the effort
    are placeholders in those commands: a record is keyed apart by CLI version
    and model family. Other core code a run depends on, such as the codex home's
    builder, is not covered, since changing it takes a new trial version.
    TrialError when the protocol lacks one of these: a hash over a gap would
    match another gap."""
    binding = {
        "cli": get(proto, "cli", reviewer),
        "snapshot_policy": proto.get("snapshot_policy"),
        **{rel: get(proto, "pinned_files", rel) for rel in ISOLATION_PINS},
    }
    gaps = sorted(name for name, value in binding.items() if not value)
    if gaps:
        raise TrialError(f"{reviewer}: the protocol has no {', '.join(gaps)}")
    # command_template() reads codex's, which load_protocol() does not check.
    invocations = get(proto, "cli", reviewer, "invocations")
    if (
        not isinstance(invocations, dict)
        or not invocations
        or not all(
            isinstance(argv, list) and all(isinstance(a, str) for a in argv)
            for argv in invocations.values()
        )
    ):
        raise TrialError(
            f"{reviewer}: the protocol's cli.{reviewer}.invocations must be a "
            "non-empty object of string lists"
        )
    try:
        binding["commands"] = arms.command_template(reviewer, proto)
    except ValueError as exc:
        raise TrialError(f"{reviewer}: {exc}") from exc
    text = json.dumps(binding, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def store_available(remote: str) -> bool:
    try:
        gs = store.GitStore(state_root(), remote)
        return bool(gs.origin_ok() and gs.ls_remote())
    except (store.StoreError, OSError):
        return False


def gate_checks(
    reviewer: str,
    proto: Dict[str, Any],
    root: Path,
    files: Optional[Dict[str, Optional[Path]]] = None,
) -> Dict[str, Callable[[], Any]]:
    """Each gate record's check, run when called: `gate` calls them all,
    `detect` only as many as it needs. Two are no gate record: `store_record`,
    the local half of `store`, for a caller that is not ready to go to the
    network; and `resolved`, what co-review's resolver answered, asked once:
    (the model family, None) or (None, resolve_failure()). `files` is the
    protocol's protocol_files(); without it a split protocol is never
    `frozen`."""
    t = state_root()

    @functools.lru_cache(maxsize=None)
    def key_matches() -> bool:  # one read, for both records that need it
        return key_status(proto) == "match"

    def consent() -> bool:
        return any(reviewer in r for r in load_consent().values())

    def store_record() -> bool:
        record = current_record(t / "store.json", proto)
        remote = get(proto, "reservation_store", "remote")
        return (
            record is not None
            and isinstance(remote, str)
            and bool(remote)
            and record.get("remote") == remote
            and record.get("reachable") is True
            and key_matches()
        )

    def store() -> bool:
        remote = get(proto, "reservation_store", "remote")
        return store_record() and store_available(remote)

    def permissions() -> bool:
        record = current_record(t / "permissions" / f"{reviewer}.json", proto)
        return (
            record is not None
            and record.get("reviewer") == reviewer
            and record.get("passed") is True
        )

    @functools.lru_cache(maxsize=None)
    def resolved() -> Tuple[Optional[str], Optional[str]]:
        try:
            return driver.trial_model(reviewer, proto)["model_family"], None
        except (driver.ModelUnavailable, driver.ResolveRefused) as exc:
            return None, driver.resolve_failure(exc)

    def cli_verification() -> bool:
        family = None
        if keyed_verification(proto, reviewer):
            family, failure = resolved()
            if failure is not None:
                return False
        return verified_version(reviewer, proto, family) is not None

    def frozen() -> bool:
        holds = (
            proto.get("frozen") is True
            and pins_hold(proto.get("pinned_files"), root)
            and input_hashes_hold(proto, root)
        )
        if "pinned_files_core" in proto:
            # Each side on its own: the union would hide a side that pins
            # nothing.
            holds = (
                holds
                and pins_hold(proto["pinned_files_core"], root)
                and pins_hold(proto.get("pinned_files_ops"), root)
                and not amendment_log_problems(proto, files)
            )
        return holds

    return {
        "consent": consent,
        "store": store,
        "store_record": store_record,
        "resolved": resolved,
        "key_commitment": key_matches,
        "cli_verification": cli_verification,
        "permissions": permissions,
        "frozen": frozen,
    }


def missing_records(checks: Dict[str, Callable[[], Any]]) -> List[str]:
    """The gate records that do not hold, of gate_checks()'s."""
    return [name for name in GATE_RECORDS if not checks[name]()]


def gate_missing(
    reviewer: str,
    proto: Dict[str, Any],
    root: Path,
    *,
    files: Optional[Dict[str, Optional[Path]]] = None,
) -> List[str]:
    """The gate records that do not hold (gate_checks())."""
    return missing_records(gate_checks(reviewer, proto, root, files))


# --- commands ----------------------------------------------------------------


def cmd_eligible(args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[^/\s]+/[^/\s]+", args.repo):
        raise TrialError("--repo must be OWNER/NAME")
    proto = active_protocol() if args.protocol is None else load_protocol(args.protocol)
    reasons = eligibility_reasons(args, proto)
    emit(
        {
            "reviewer": args.reviewer,
            "eligible": "no" if reasons else "yes",
            "reasons": reasons,
        }
    )
    return 1 if reasons else 0


def missing_and_reverify(
    reviewer: str, proto: Dict[str, Any]
) -> Tuple[List[str], Optional[str], Optional[str]]:
    """The gate records that do not hold, the version a verification run was
    just started for, else None, and `gate`'s `cause`. A run starts only when
    the version is all that keeps the gate closed: with another record missing
    it would spend quota on a reviewer that still could not enroll."""
    files = protocol_files(active_protocol_path())
    checks = gate_checks(reviewer, proto, PLUGIN_ROOT, files)
    missing = missing_records(checks)
    if missing != ["cli_verification"]:
        return missing, None, gate_cause(missing)
    installed = reverifiable_version(reviewer, proto)
    reverify, reason = maybe_reverify(reviewer, proto, installed)
    if reverify is not None:
        return missing, reverify, "verification_pending"
    family = None
    failures = [reason]
    if keyed_verification(proto, reviewer):
        # Already asked by the check: this makes no other call. maybe_reverify()
        # asked again only when a run could be due.
        family, failure = checks["resolved"]()
        failures.append(failure)
    cause = verification_cause(
        reviewer, proto, installed, family, [f for f in failures if f is not None]
    )
    return missing, None, cause


def gate_cause(missing: List[str]) -> Optional[str]:
    """The one name for why the gate is closed, by precedence; None when it is
    open. A bad key also closes `store`, so it comes first of the two. The
    others go by their own names, but `cli_verification`, whose cause is
    verification_cause()'s and only matters once no other record is missing:
    `gate` starts no run before that."""
    if "consent" in missing:
        return "consent_missing"
    if "key_commitment" in missing:
        return "key_mismatch"
    own_name = ("store", "permissions", "frozen")
    return next((name for name in own_name if name in missing), None)


def verification_cause(
    reviewer: str,
    proto: Dict[str, Any],
    installed: Optional[str],
    family: Optional[str],
    failures: List[str],
) -> str:
    """Why `cli_verification` alone keeps the gate closed when `gate` started
    no run, the first that applies:

    - `model_unavailable`: the resolver has no model this version can run
      (`failures`, what it and maybe_reverify() gave as the reason);
    - `cli_verification`: no run can start as things are;
    - `verification_pending`: a run is in flight;
    - `isolation_failed`: the record passed and is current, so agy's
      exclusions or codex's hooks close the gate, or this key's last run
      failed;
    - by the `error` of this key's last run, `model_unavailable`, or
      `cli_verification` when someone has to read it;
    - `verification_pending`: anything else, which heals by itself.

    "This key" is `installed` and, under a keyed protocol, `family`. The files
    are read in reverify_due()'s order, the lock first, so that a malformed one
    is an error only where it already was."""
    if any(f.startswith(MODEL_UNAVAILABLE_TEXTS) for f in failures):
        return "model_unavailable"
    # A key or a binding is asked for again because a run in flight stops
    # maybe_reverify() before it looks.
    if (
        installed is None
        or failures
        or key_problem(reviewer, proto, installed, family) is not None
    ):
        return "cli_verification"
    try:
        if verifying(reviewer):
            return "verification_pending"
    except OSError:  # reverify_due() starts no run on it either
        return "cli_verification"
    if record_passed(reviewer, proto, installed, family):
        return "isolation_failed"
    run = last_run(reviewer, proto, installed, family)
    outcome, error = get(run, "outcome"), get(run, "error")
    if outcome == "failed":
        return "isolation_failed"
    if outcome not in ("setup_error", "not_run"):
        return "verification_pending"
    if not isinstance(error, str):  # an attempt from before errors were kept
        error = ""
    if any(text in error for text in MODEL_UNAVAILABLE_TEXTS):
        return "model_unavailable"
    if outcome == "not_run" and (not error or error.startswith(quota_error(reviewer))):
        return "verification_pending"
    return "cli_verification"


def cmd_gate(args: argparse.Namespace) -> int:
    proto = active_protocol()
    if args.reviewer not in proto["reviewers"]:
        raise TrialError(
            f"reviewer {args.reviewer!r} is not enrolled in {proto['trial_version']}"
        )
    missing, reverify, cause = missing_and_reverify(args.reviewer, proto)
    opportunistic_purge(proto)
    emit(
        {
            "reviewer": args.reviewer,
            "gate": "closed" if missing else "open",
            "missing": missing,
            "cause": cause,
            "reverify": reverify,
            "trial_version": proto["trial_version"],
        }
    )
    return 1 if missing else 0


def detect_reviewer(reviewer: str, proto: Dict[str, Any]) -> Dict[str, Any]:
    """`detect`'s line for one reviewer of the active version."""
    checks = gate_checks(
        reviewer, proto, PLUGIN_ROOT, protocol_files(active_protocol_path())
    )
    installed = reverify = reason = None
    if checks["consent"]():
        installed = reverifiable_version(reviewer, proto)
    # The other local records, before maybe_reverify() asks a CLI and the store.
    if (
        installed is not None
        and reverify_due(reviewer, proto, installed)
        and all(checks[n]() for n in ("store_record", "permissions", "frozen"))
    ):
        reverify, reason = maybe_reverify(reviewer, proto, installed, checks["store"])
    return {
        "reviewer": reviewer,
        "installed": installed,
        "reverify": reverify,
        "reason": reason,
        "trial_version": proto["trial_version"],
    }


def cmd_detect(args: argparse.Namespace) -> int:
    versions = list(registry()) if args.trial_version is None else [args.trial_version]
    for version in versions:
        activate(version)
        proto = active_protocol()
        for reviewer in proto["reviewers"]:
            try:
                line = detect_reviewer(reviewer, proto)
            except TrialError as exc:  # its records; the others still count
                line = {
                    "reviewer": reviewer,
                    "installed": None,
                    "reverify": None,
                    "reason": str(exc),
                    "trial_version": version,
                }
            emit(line)
    activate(None)
    return 0


def cmd_keygen(args: argparse.Namespace) -> int:
    path = key_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TrialError(f"{path.parent}: cannot create: {exc}")
    key = secrets.token_bytes(KEY_BYTES)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise TrialError(f"{path}: a key already exists; refusing to replace it")
    except OSError as exc:
        raise TrialError(f"{path}: cannot create: {exc}")
    # A partial key would block every later keygen (O_EXCL), so a failed or
    # short write removes the file it created.
    try:
        os.fchmod(fd, 0o600)
        written = os.write(fd, key)
        if written != KEY_BYTES:
            raise OSError(f"short write ({written} of {KEY_BYTES} bytes)")
    except OSError as exc:
        os.close(fd)
        try:
            path.unlink()
        except OSError:
            pass
        raise TrialError(f"{path}: cannot write: {exc}")
    os.close(fd)
    emit({"commitment": hashlib.sha256(key).hexdigest(), "path": str(path)})
    return 0


def cmd_check_key(args: argparse.Namespace) -> int:
    proto = active_protocol()
    status = key_status(proto)
    emit(
        {
            "key": status,
            "commitment": get(proto, "launch_slots", "key_commitment"),
            "path": str(key_path()),
        }
    )
    return 0 if status == "match" else 1


# --- the outbox ----------------------------------------------------------------


def outbox_dir() -> Path:
    return state_root() / "outbox"


def outbox_files() -> List[Path]:
    """Queued update files, oldest first; dotfiles and rejected/ are not queued."""
    box = outbox_dir()
    try:
        names = sorted(
            n for n in os.listdir(box) if n.endswith(".json") and not n.startswith(".")
        )
    except OSError:
        return []
    return [box / n for n in names if (box / n).is_file()]


def outbox_depth() -> int:
    return len(outbox_files())


def rejected_depth() -> int:
    try:
        names = os.listdir(outbox_dir() / "rejected")
    except OSError:
        return 0
    return sum(1 for n in names if n.endswith(".json"))


def validate_update(
    pair_key: Any, child: Any, disposition: Any, data: Any
) -> Dict[str, str]:
    """The pair key as the store sees it; TrialError on any bad field."""
    try:
        fields = ("trial_version", "host", "run_id", "reviewer")
        if not isinstance(pair_key, dict) or set(pair_key) != set(fields):
            raise store.StoreError(f"pair_key needs exactly {', '.join(fields)}")
        pk = store.make_pair_key(**pair_key)
        if child not in store.CHILDREN:
            raise store.StoreError(f"child must be one of {', '.join(store.CHILDREN)}")
        if disposition not in store.RANK:
            raise store.StoreError(f"unknown disposition {disposition!r}")
        store.check_data(data)
    except store.StoreError as exc:
        raise TrialError(str(exc))
    return pk


OUTBOX_NAME_RE = re.compile(r"^(\d{20})-")
OUTBOX_NS_MAX = 10**20 - 1
# The last timestamp this process put in an outbox name.
_last_outbox_ns = 0


def outbox_ns() -> int:
    """The timestamp for the next outbox name: the wall clock, raised to one
    past the last name this process used and one past the newest name still
    queued, so a backward clock step never sorts a later update first. Only
    queued names matter to queue order, so the floor needs no other record.
    Two processes reading the floor at once can tie; that order does not
    matter, because each pair's updates come from one process."""
    global _last_outbox_ns
    floor = _last_outbox_ns
    for path in outbox_files():
        found = OUTBOX_NAME_RE.match(path.name)
        if found:
            floor = max(floor, int(found.group(1)))
    _last_outbox_ns = min(max(time.time_ns(), floor + 1), OUTBOX_NS_MAX)
    return _last_outbox_ns


def queue_child_update(
    pair_key: Dict[str, str],
    child: str,
    disposition: str,
    data: Optional[Dict[str, Any]] = None,
) -> Path:
    """Queue one child update for the store without touching the network. The
    launcher calls this, so a store outage can never fail a review."""
    pk = validate_update(pair_key, child, disposition, data)
    record = {
        "pair_key": pk,
        "child": child,
        "disposition": disposition,
        "data": data or {},
        "queued_at": store.iso(store.utcnow()),
    }
    box = outbox_dir()
    name = f"{outbox_ns():020d}-{os.getpid()}-{secrets.token_hex(2)}.json"
    tmp = box / f".{name}.tmp"
    try:
        box.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        # Atomic, so a flush never reads half a file.
        os.replace(tmp, box / name)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise TrialError(f"{box}: cannot queue: {exc}")
    return box / name


def load_queued(path: Path) -> Optional[Dict[str, Any]]:
    """The queued update, or None when the file is not a valid one."""
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rec, dict):
            return None
        validate_update(
            rec.get("pair_key"),
            rec.get("child"),
            rec.get("disposition"),
            rec.get("data"),
        )
    except (OSError, ValueError, TrialError):
        return None
    return rec


def dead_letter(path: Path) -> None:
    dest = outbox_dir() / "rejected"
    dest.mkdir(parents=True, exist_ok=True)
    os.replace(path, dest / path.name)


def lock_outbox() -> Optional[Any]:
    """The held outbox lock, or None when another flush keeps it past a short
    wait. flush reports an OSError here as `error`."""
    root = state_root()
    root.mkdir(parents=True, exist_ok=True)
    return lock_within(root / "outbox.lock", OUTBOX_LOCK_WAIT_SECONDS)


def lock_within(path: Path, seconds: float) -> Optional[Any]:
    """`path`, open and exclusively flocked, or None when another process
    keeps the lock past `seconds`. Only a held lock is waited on: any other
    OSError (a filesystem without flock) is raised at once."""
    fh = path.open("a")
    deadline = time.monotonic() + seconds
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(0.05)
        except OSError:
            fh.close()
            raise


def flush_outbox() -> Dict[str, Any]:
    """Send the queue to the store in order. It stops at the first update the
    store cannot take now, so a later one never overtakes it."""
    result: Dict[str, Any] = {"flushed": 0, "rejected": 0, "remaining": outbox_depth()}
    try:
        lock = lock_outbox()
        if lock is None:
            return dict(result, outcome="contended")
        with lock:
            return _flush_locked(result)
    except (TrialError, store.StoreError, OSError) as exc:
        result["remaining"] = outbox_depth()
        return dict(result, outcome="error", reason=str(exc))


def _flush_locked(result: Dict[str, Any]) -> Dict[str, Any]:
    proto = active_protocol()
    remote = get(proto, "reservation_store", "remote")
    if not isinstance(remote, str) or not remote:
        raise TrialError("the protocol has no reservation_store.remote")
    gs = store.GitStore(state_root(), remote)
    for path in outbox_files():
        rec = load_queued(path)
        if rec is None:
            dead_letter(path)
            result["rejected"] += 1
            continue
        out = gs.update_child(
            rec["pair_key"], rec["child"], rec["disposition"], rec.get("data") or None
        )
        outcome = out.get("outcome")
        if outcome in ("updated", "noop"):
            path.unlink(missing_ok=True)
            result["flushed"] += 1
        elif outcome == "rejected":
            dead_letter(path)
            result["rejected"] += 1
        else:
            result["remaining"] = outbox_depth()
            if outcome not in ("unreachable", "contended"):
                outcome = "error"
            extra = {"reason": out["reason"]} if out.get("reason") else {}
            return dict(result, outcome=outcome, **extra)
    result["remaining"] = outbox_depth()
    return dict(result, outcome="flushed")


def detach(on_fail: Optional[Callable[[BaseException], None]] = None) -> str:
    """Fork into a new session: "detached" in the detached process, "parent"
    in the caller, "inline" when the first fork fails. A new session keeps a
    kill of the caller's process group from reaching the detached work, and
    it holds none of the caller's descriptors. When a step after the first
    fork fails (setsid, the second fork, the redirect), the caller still
    sees "parent" and nothing runs detached; `on_fail` is called with the
    exception first, best effort, so the failure can leave a record."""
    sys.stdout.flush()
    try:
        pid = os.fork()
        if pid:
            # The first child only calls setsid and forks again; waiting for
            # it leaves no window where the flush is still in our group.
            os.waitpid(pid, 0)
            return "parent"
    except OSError:
        return "inline"
    try:
        os.setsid()
        if os.fork():
            os._exit(0)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        return "detached"
    except BaseException as exc:
        try:
            if on_fail is not None:
                on_fail(exc)
        finally:
            os._exit(0)


def write_receipt(log: Path, result: Dict[str, Any]) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    tmp = log.with_name(f".{log.name}.{os.getpid()}")
    tmp.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8")
    os.replace(tmp, log)


def write_receipt_safely(log: Path, result: Dict[str, Any]) -> None:
    """write_receipt that never raises: when `result` cannot be written, an
    error receipt naming why is tried instead, and then nothing."""
    try:
        write_receipt(log, result)
    except Exception as exc:
        try:
            write_receipt(log, {"outcome": "error", "reason": f"receipt: {exc}"})
        except Exception:
            pass


def error_receipt(why: str, exc: BaseException) -> Dict[str, Any]:
    return {"outcome": "error", "reason": f"{why}: {type(exc).__name__}: {exc}"}


def cmd_flush(args: argparse.Namespace) -> int:
    log = state_root() / "last-flush.log"
    if not args.detach:
        result = flush_outbox()
        emit(result)
        return FLUSH_EXIT.get(result["outcome"], 2)

    def detach_failed(exc: BaseException) -> None:
        write_receipt_safely(log, error_receipt("detach failed", exc))

    role = detach(on_fail=detach_failed)
    if role == "parent":
        emit({"detached": True, "log": str(log)})
        return 0
    if role == "detached":
        try:
            try:
                result = flush_outbox()
            except BaseException as exc:
                result = error_receipt("flush failed", exc)
            write_receipt_safely(log, result)
        finally:
            os._exit(0)
    # "inline": no fork, so the flush runs here and is reported as a plain
    # flush, its receipt written as well.
    result = flush_outbox()
    write_receipt_safely(log, result)
    emit(result)
    return FLUSH_EXIT.get(result["outcome"], 2)


# --- store-check -----------------------------------------------------------------


def write_store_record(proto: Dict[str, Any], remote: str, reachable: bool) -> None:
    root = state_root()
    root.mkdir(parents=True, exist_ok=True)
    record = {
        "trial_version": proto["trial_version"],
        "remote": remote,
        "reachable": reachable,
        "checked_at": store.iso(store.utcnow()),
    }
    tmp = root / f".store.json.{os.getpid()}"
    tmp.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, root / "store.json")


def store_check_line(name: str = STORE_CHECK_NAME) -> str:
    """The active version's /doctor line, under `name`."""
    proto = active_protocol()
    remote = get(proto, "reservation_store", "remote")
    if not isinstance(remote, str) or not remote:
        queued, rejected = outbox_depth(), rejected_depth()
        if queued or rejected:
            # Updates queued for a store that is now switched off are never
            # sent; that is worth a look, not a quiet PASS.
            return (
                f"WARN  {name} — off (reservation_store.remote unset),"
                f" but the outbox holds {queued} queued, {rejected} rejected"
            )
        return f"PASS  {name} — off (reservation_store.remote unset)"
    problems = []
    reachable = False
    if is_ledger_remote(remote):
        problems.append(
            "reservation_store.remote is the co-review ledger remote; it must be distinct"
        )
    else:
        gs = store.GitStore(state_root(), remote)
        gs.ensure_clone()
        reachable = gs.ls_remote()
        if not reachable:
            problems.append(
                "remote unreachable (check network and access to reservation_store.remote)"
            )
        elif not gs.origin_ok():
            # gate checks this too, so a PASS here must mean the record holds.
            problems.append(
                "T/store-clone fetches or pushes elsewhere (remote.origin.pushurl"
                " differs, or a url.<base>.insteadOf or pushInsteadOf rewrite"
                " applies); fix that config, or remove T/store-clone and re-run"
                " store-check"
            )
    write_store_record(proto, remote, reachable)
    key = key_status(proto)
    if key != "match":
        # keygen refuses while a key exists, so only absent/no-commitment get it.
        hint = {
            "absent": "copy the key matching launch_slots.key_commitment to"
            " T/hmac.key (0600), or run keygen and update the commitment",
            "mismatch": "replace T/hmac.key with the key matching"
            " launch_slots.key_commitment",
            "no-commitment": "run keygen and set launch_slots.key_commitment",
        }.get(key, "run co-review-trial.py check-key")
        problems.append(f"launch-slot key: {key} ({hint})")
    queued, rejected = outbox_depth(), rejected_depth()
    outbox = f"outbox {queued} queued"
    if rejected:
        outbox += f", {rejected} rejected"
    if queued and reachable:
        problems.append(f"{outbox} (run co-review-trial.py flush)")
    elif problems or rejected:
        problems.append(outbox)
    if problems:
        return f"WARN  {name} — " + "; ".join(problems)
    return f"PASS  {name} — remote reachable, key matches, {outbox}"


def cmd_store_check(args: argparse.Namespace) -> int:
    # The one subcommand that prints /doctor lines, not JSON, and never exits
    # 2: every failure is a WARN naming its reason. One line per registered
    # version, or for --trial-version alone; the default's line is unnamed,
    # so with one protocol registered the output is the one line it was.
    try:
        protocols = registry()
        default = next(iter(protocols))
        versions = list(protocols)
        if args.trial_version is not None:
            activate(args.trial_version)
            versions = [args.trial_version]
    except (TrialError, OSError) as exc:
        print(f"WARN  {STORE_CHECK_NAME} — {exc}")
        return 1
    lines = []
    for version in versions:
        name = (
            STORE_CHECK_NAME
            if version == default
            else f"{STORE_CHECK_NAME} ({version})"
        )
        try:
            activate(version)
            line = store_check_line(name)
        except (TrialError, store.StoreError, OSError) as exc:
            line = f"WARN  {name} — {exc}"
        lines.append(line)
    activate(None)
    for line in lines:
        print(line)
    return 0 if all(line.startswith("PASS") for line in lines) else 1


def is_ledger_remote(remote: str) -> bool:
    """True when `remote` names the same repo as $CO_REVIEW_LEDGER_REMOTE
    (store.same_remote: host and path, so a URL spelled another way still
    counts). The one home of that check: `reserve` and `store-check`."""
    return store.same_remote(remote, os.environ.get("CO_REVIEW_LEDGER_REMOTE"))


def resolve_host() -> str:
    return os.environ.get("CO_REVIEW_HOST") or socket.gethostname()


def check_pair_model(
    reviewer: str, proto: Dict[str, Any], model: Any
) -> Dict[str, str]:
    """The pair's `model`, complete and one the protocol can dispatch. A
    string check: the resolver already ran, in driver.trial_model()."""
    try:
        checked = store.check_model(model)
    except store.StoreError as exc:
        raise TrialError(str(exc))
    problem = driver.legacy_pin_problem(proto, reviewer, checked["model_id"])
    if problem:
        raise TrialError(f"model_unavailable: {problem}")
    return checked


def cmd_reserve(args: argparse.Namespace) -> int:
    proto = active_protocol()
    reviewer = args.reviewer
    if reviewer not in proto["reviewers"]:
        raise TrialError(
            f"reviewer {reviewer!r} is not enrolled in {proto['trial_version']}"
        )
    if not store.is_segment(args.run_id):
        raise TrialError("--run-id must match [A-Za-z0-9._-]+")
    if not SHA256_RE.match(args.capture_digest):
        raise TrialError("--capture-digest must be sha256 hex")
    remote = get(proto, "reservation_store", "remote")
    if not isinstance(remote, str) or not remote:
        raise TrialError("the protocol has no reservation_store.remote")
    # Runs read the trial store, and no run may read the findings ledger.
    if is_ledger_remote(remote):
        raise TrialError("reservation_store.remote is the co-review ledger remote")
    status, key = read_key(proto)
    if status != "match" or key is None:
        raise TrialError(f"launch-slot key: {status}; run keygen or check-key")
    model = check_pair_model(
        reviewer,
        proto,
        {
            "model_id": args.model_id,
            "model_family": args.model_family,
            "effort": args.effort,
        },
    )
    # `gate` checked the family co-review resolved then, in another process.
    # `launch` checks this one again, but only once the slot is spent.
    family = model["model_family"]
    if (
        keyed_verification(proto, reviewer)
        and verified_version(reviewer, proto, family) is None
    ):
        missing_and_reverify(reviewer, proto)
        outcome = "verification_pending"
        emit(
            {
                "outcome": outcome,
                "reason": f"{reviewer} {family}: not verified for the installed"
                " CLI version",
            }
        )
        return RESERVE_EXIT[outcome]
    target = get(proto, "allocation", "target_pairs", reviewer)
    deadline = get(proto, "deadlines", "shared_deadline_seconds")
    if outbox_depth():
        # Catch up on queued updates first. A flush problem must never change
        # this reserve's outcome, so nothing from it is read or raised.
        try:
            flush_outbox()
        except Exception:
            pass
    try:
        pk = store.make_pair_key(
            proto["trial_version"], resolve_host(), args.run_id, reviewer
        )
    except store.StoreError as exc:
        raise TrialError(str(exc))
    # An uncaught OSError would exit 1, which this command reserves for
    # `refused`, so a filesystem failure under the state root is an error.
    try:
        result = store.GitStore(state_root(), remote).reserve(
            pk, target, args.capture_digest, deadline, key, model
        )
    except OSError as exc:
        raise TrialError(f"reservation store: {exc}")
    outcome = result["outcome"]
    if outcome not in RESERVE_EXIT:
        raise TrialError(result.get("reason") or f"store outcome {outcome}")
    pair = result.get("pair")
    emit(
        {
            "outcome": outcome,
            "pair": pair,
            "slot_order": pair["slot_order"] if pair else None,
            "deadlines": (
                {c: pair["children"][c]["deadline"] for c in store.CHILDREN}
                if pair
                else None
            ),
            "position": pair["position"] if pair else None,
            "target": target,
        }
    )
    return RESERVE_EXIT[outcome]


# --- launch ------------------------------------------------------------------


def load_pair(path: Path, proto: Dict[str, Any]) -> Dict[str, Any]:
    """The reservation in FILE, checked enough to launch: a pair of this
    trial, an enrolled reviewer, a slot order over both children and a
    deadline for each."""
    data = read_object(path)
    if data is None:
        raise TrialError(f"{path}: not found")
    pair = data.get("pair", data)
    if not isinstance(pair, dict):
        raise TrialError(f"{path}: no pair object")
    pk = pair.get("pair_key")
    fields = ("trial_version", "host", "run_id", "reviewer")
    if not isinstance(pk, dict) or set(pk) != set(fields):
        raise TrialError(f"{path}: pair_key needs exactly {', '.join(fields)}")
    try:
        store.make_pair_key(**pk)
    except store.StoreError as exc:
        raise TrialError(f"{path}: {exc}")
    if pk["trial_version"] != proto["trial_version"]:
        raise TrialError(f"{path}: pair is not from {proto['trial_version']}")
    if pk["reviewer"] not in proto["reviewers"]:
        raise TrialError(f"{path}: reviewer {pk['reviewer']!r} is not enrolled")
    order = pair.get("slot_order")
    if (
        not isinstance(order, list)
        or not all(isinstance(x, str) for x in order)
        or sorted(order) != sorted(store.CHILDREN)
    ):
        raise TrialError(f"{path}: slot_order must order {', '.join(store.CHILDREN)}")
    children = pair.get("children")
    for c in store.CHILDREN:
        deadline = get(children, c, "deadline")
        try:
            launcher.parse_deadline(deadline)
        except launcher.SetupError:
            raise TrialError(f"{path}: child {c} has no readable deadline")
        # A retried reserve returns the pair as `existing`, with whatever
        # dispositions the store holds. Launching it again would spend two
        # runs whose updates the store then rejects as moving backwards.
        disposition = get(children, c, "disposition")
        if disposition != "reserved":
            raise TrialError(
                f"{path}: child {c} is {disposition!r}, not 'reserved';"
                " this pair has already launched"
            )
    return pair


def make_run_dir(path: Path) -> Path:
    path = path.absolute()
    try:
        path.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        try:
            used = not path.is_dir() or path.is_symlink() or any(path.iterdir())
        except OSError as exc:
            raise TrialError(f"{path}: unusable run dir: {exc}")
        if used:
            raise TrialError(f"{path}: run dir must not exist or be empty")
    except OSError as exc:
        raise TrialError(f"{path}: cannot create: {exc}")
    try:
        os.chmod(path, 0o700)
    except OSError as exc:
        raise TrialError(f"{path}: unusable run dir: {exc}")
    return path


# maybe_reverify()'s two backoffs, by what the last run showed.
REVERIFY_RETRY_SECONDS = 24 * 3600
REVERIFY_NOT_RUN_SECONDS = 15 * 60
# How an attempt's `error` says the model is unavailable: driver.py's
# resolve_failure() and arms.py's codex catalog check, then arms.py's agy
# roster check. A builder's text sits inside not_run_error()'s sentence.
MODEL_UNAVAILABLE_TEXTS = ("model_unavailable: ", "agy model unavailable: ")


def quota_error(reviewer: str, detail: str = "") -> str:
    """The verifier's `error` for an exhausted quota, or how it starts."""
    return f"{reviewer} quota exhausted: {detail}"


def reverifiable_version(reviewer: str, proto: Dict[str, Any]) -> Optional[str]:
    """The installed CLI version, or None when it cannot be read or the
    protocol's version_policy leaves nothing to verify."""
    if get(proto, "cli", reviewer, "version_policy") != "verified":
        return None
    return installed_version(get(proto, "cli", reviewer, "version_command"))


def attempt_file(reviewer: str) -> Path:
    return state_root() / "verification" / f"{reviewer}.attempt.json"


def running_lock_file(reviewer: str) -> Path:
    return state_root() / "verification" / f"{reviewer}.running.lock"


def hold_running_lock(reviewer: str) -> Optional[Any]:
    """The verifier's hold on its running lock; closing it releases it. None
    when another run has it."""
    path = running_lock_file(reviewer)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return lock_within(path, RUNNING_LOCK_WAIT_SECONDS)


def verifying(reviewer: str) -> bool:
    """Is a verification run in flight (its running lock held)?"""
    try:
        with open(running_lock_file(reviewer)) as fh:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def record_outcome(
    reviewer: str,
    proto: Dict[str, Any],
    outcome: str,
    cli_version: Optional[str],
    started_at: float,
    allowed_hooks: Optional[List[str]] = None,
    model_family: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    """Write how a verification run ended to the attempt record, before the
    run releases its running lock. A run that never read the CLI version or
    never resolved a model (None) keeps the one its claim names, and one that
    recorded no allow-list of its own (None) keeps the attempt's, which may be
    the only copy. `model_family` and the other families' runs
    (other_families()) are written under a keyed protocol only. `error` is why
    it did not complete, when it did not."""
    ended = {"outcome": outcome, "finished_at": time.time()}
    if error is not None:
        ended["error"] = error
    _write_attempt(
        reviewer, proto, cli_version, started_at, allowed_hooks, model_family, ended
    )


def record_start(
    reviewer: str,
    proto: Dict[str, Any],
    cli_version: str,
    started_at: float,
    allowed_hooks: Optional[List[str]] = None,
    model_family: Optional[str] = None,
) -> None:
    """Write the attempt record of a run that has not ended, in place of the
    same family's earlier run. `allowed_hooks` and `model_family` are as in
    record_outcome()."""
    _write_attempt(
        reviewer, proto, cli_version, started_at, allowed_hooks, model_family, {}
    )


def _write_attempt(
    reviewer: str,
    proto: Dict[str, Any],
    cli_version: Optional[str],
    started_at: float,
    allowed_hooks: Optional[List[str]],
    model_family: Optional[str],
    ended: Dict[str, Any],
) -> None:
    path = attempt_file(reviewer)
    try:
        last = current_record(path, proto)
    except TrialError:
        last = None
    attempt: Dict[str, Any] = {
        "trial_version": proto["trial_version"],
        "reviewer": reviewer,
        "cli_version": cli_version or get(last, "cli_version"),
        "started_at": started_at,
        **ended,
    }
    if keyed_verification(proto, reviewer):
        # Without the claim's family the backoff would match no family, and
        # every `gate` would start another run.
        family = model_family or get(last, "model_family")
        attempt["model_family"] = family
        families = other_families(last, family, attempt["cli_version"])
        if families:
            attempt["families"] = families
    hooks = _hook_list(
        get(last, "allowed_managed_hooks") if allowed_hooks is None else allowed_hooks
    )
    if hooks:
        attempt["allowed_managed_hooks"] = hooks
    launcher.write_atomic(path, json.dumps(attempt) + "\n")


def _family_run(run: Any) -> Optional[Dict[str, Any]]:
    """`run`'s own fields as an entry of `families`; None when malformed."""

    def is_time(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    if not isinstance(get(run, "cli_version"), str) or not is_time(
        get(run, "started_at")
    ):
        return None
    entry = {k: run[k] for k in ("cli_version", "started_at")}
    if run.get("outcome") is not None:
        if not isinstance(run["outcome"], str) or not is_time(run.get("finished_at")):
            return None
        entry.update({k: run[k] for k in ("outcome", "finished_at")})
        if isinstance(run.get("error"), str):
            entry["error"] = run["error"]
    return entry


def other_families(
    last: Optional[Dict[str, Any]], family: Optional[str], cli_version: Optional[str]
) -> Dict[str, Any]:
    """The `families` of an attempt about to replace `last` with a run of
    `family` on `cli_version`: every other family's last run on that version,
    so its backoff outlives this run. A malformed entry is dropped. With no
    family or no version to write, `last`'s as they are. Every writer of the
    attempt goes through here."""
    previous = get(last, "families")
    if not isinstance(previous, dict):
        previous = {}
    if family is None or cli_version is None:
        return previous
    runs = dict(previous)
    own = get(last, "model_family")
    if isinstance(own, str) and get(last, "cli_version") is not None:
        runs[own] = last
    entries = {name: _family_run(run) for name, run in runs.items() if name != family}
    return {
        name: entry
        for name, entry in entries.items()
        if entry is not None and entry["cli_version"] == cli_version
    }


def record_passed(
    reviewer: str, proto: Dict[str, Any], installed: str, family: Optional[str]
) -> Optional[bool]:
    """Whether a passing, current record exists for this key: `installed`, and
    under a keyed protocol `family` and the isolation binding now, in both
    records (keyed_record_holds()). When it does and the gate is still closed,
    agy's exclusions or codex's hook blockers close it, which are not asked
    here. None when the binding cannot be computed; TrialError when the key is
    no safe path."""
    record = current_record(record_file(reviewer, proto, installed, family), proto)
    if not keyed_verification(proto, reviewer):
        return get(record, "cli_version") == installed and get(record, "passed") is True
    try:
        binding = isolation_binding_sha256(proto, reviewer)
    except TrialError:
        return None
    structural = keyed_structural_record(reviewer, proto, installed)
    return keyed_record_holds(
        structural, reviewer, installed, binding
    ) and keyed_record_holds(record, reviewer, installed, binding, family)


def last_run(
    reviewer: str, proto: Dict[str, Any], installed: str, family: Optional[str]
) -> Optional[Dict[str, Any]]:
    """The last run for this key, `installed` and under a keyed protocol
    `family`: the attempt's own when it was this key's, else `family`'s entry
    in `families`. None when there is none."""
    attempt = current_record(attempt_file(reviewer), proto)
    runs = [attempt]
    if keyed_verification(proto, reviewer):
        if get(attempt, "model_family") != family:
            runs = []
        if family is not None:
            runs.append(get(attempt, "families", family))
    return next((r for r in runs if get(r, "cli_version") == installed), None)


def key_problem(
    reviewer: str, proto: Dict[str, Any], installed: str, family: Optional[str]
) -> Optional[str]:
    """Why no verification can be recorded under this key, else None: it is no
    safe path, or a keyed protocol's isolation binding cannot be computed."""
    try:
        record_file(reviewer, proto, installed, family)
        if keyed_verification(proto, reviewer):
            isolation_binding_sha256(proto, reviewer)
    except TrialError as exc:
        return str(exc)
    return None


def reverify_due(
    reviewer: str,
    proto: Dict[str, Any],
    installed: str,
    family: Optional[str] = None,
) -> bool:
    """Whether the records allow a run for `installed` now (maybe_reverify()'s
    backoff). False when its passing record already names that version: the
    gate is then closed for another reason, which re-verifying would not
    fix. Reads files only.

    record_passed() says what that takes under a keyed protocol. agy's
    exclusions and codex's hook blockers are such other reasons. So is a
    binding that cannot be computed, which gives False. A backoff counts only
    when it is `family`'s (last_run()). Without a family, before the model is
    resolved, only a run in flight says no. TrialError when the key is no safe path."""
    # The lock first: a verifier writes its record and outcome before it lets
    # go, so once the lock is free both reads below see them.
    try:
        if verifying(reviewer):
            return False
    except OSError:
        return False
    keyed = keyed_verification(proto, reviewer)
    if keyed and family is None:
        return True

    passed = record_passed(reviewer, proto, installed, family)
    if passed is None or passed:
        return False
    run = last_run(reviewer, proto, installed, family)
    if run is None:
        return True
    outcome = get(run, "outcome")
    if outcome == "passed" and not keyed:
        return True  # its record is gone
    since = get(run, "started_at" if outcome is None else "finished_at")
    wait = REVERIFY_RETRY_SECONDS if outcome == "failed" else REVERIFY_NOT_RUN_SECONDS
    return not isinstance(since, (int, float)) or time.time() - since >= wait


def maybe_reverify(
    reviewer: str,
    proto: Dict[str, Any],
    installed: Optional[str],
    store_holds: Optional[Callable[[], bool]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Start co-review-trial-verify.py, detached, for the installed version
    (reverifiable_version()) when this host has no passing record for it: the
    step that lets a CLI update re-open the gate. The caller has checked
    every other gate record but the one `store_holds` checks, which runs last
    because it goes to the network. Returns the version a run was started
    for, else None, and `detect`'s reason when the reviewer's model is why
    not: a verification of a model the protocol cannot run could only end
    `not_run`. So could one whose key or isolation binding cannot be computed.

    Under a keyed protocol "for it" means for the installed version, the
    family co-review resolves now and the isolation binding now
    (reverify_due()), so the model is resolved before the records are read.
    Each family has its own backoff, whatever other families run in between
    (other_families()).

    Backoff, from the attempt record of a run for the installed version:
    - a run in flight, of any version: nothing starts;
    - it `failed`: nothing until REVERIFY_RETRY_SECONDS after it finished;
    - it ended `not_run` or `setup_error`: REVERIFY_NOT_RUN_SECONDS after it
      finished, so a CLI out of quota is not re-run on every review;
    - it `passed` but its record is not current: at once, or under a keyed
      protocol REVERIFY_NOT_RUN_SECONDS after it finished, so two plugin
      versions with different isolation bindings, each reading the other's
      record as stale, do not start a run on every review;
    - it has no outcome: REVERIFY_NOT_RUN_SECONDS after it started. It
      crashed, or it was started a moment ago and does not hold its lock yet.

    The claim is made under T/verification/reverify.lock, so two reviews at
    once start one run.

    For codex the run gets the operator's earlier allow-list
    (carried_managed_hooks()): without it, a host whose system layer forces
    hooks on refuses every automatic run. The attempt keeps a copy, since a
    failed run removes the record it came from."""
    if installed is None or not reverify_due(reviewer, proto, installed):
        return None, None
    try:
        model = driver.trial_model(reviewer, proto)
    except (driver.ModelUnavailable, driver.ResolveRefused) as exc:
        return None, driver.resolve_failure(exc)
    family = None
    if keyed_verification(proto, reviewer):
        family = model["model_family"]
    problem = key_problem(reviewer, proto, installed, family)
    if problem is not None:  # the verifier would refuse it too
        return None, problem
    record_path = record_file(reviewer, proto, installed, family)
    # The first call knew no family, so a keyed protocol's records are unread.
    if family is not None and not reverify_due(reviewer, proto, installed, family):
        return None, None
    if store_holds is not None and not store_holds():
        return None, None
    attempt_path = attempt_file(reviewer)
    vdir = attempt_path.parent
    try:
        vdir.mkdir(parents=True, exist_ok=True)
        with open(vdir / "reverify.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Again under the lock: another review may have claimed it since.
            if not reverify_due(reviewer, proto, installed, family):
                return None, None
            structural = None
            if family is not None:
                structural = keyed_structural_record(reviewer, proto, installed)
            last = current_record(attempt_path, proto)
            hooks = carried_managed_hooks(
                reviewer, current_record(record_path, proto), last, structural
            )
            claim: Dict[str, Any] = {
                "trial_version": proto["trial_version"],
                "reviewer": reviewer,
                "cli_version": installed,
                "started_at": time.time(),
            }
            if family is not None:
                claim["model_family"] = family
                families = other_families(last, family, installed)
                if families:
                    claim["families"] = families
            if hooks:
                claim["allowed_managed_hooks"] = hooks
            launcher.write_atomic(attempt_path, json.dumps(claim) + "\n")
        try:
            spawn_reverify(reviewer, vdir / f"{reviewer}.reverify.log", hooks)
        except OSError:
            drop_claim(attempt_path, claim)
            raise
    except OSError:
        return None, None
    return installed, None


def drop_claim(attempt_path: Path, claim: Dict[str, Any]) -> None:
    """Withdraw a claim whose run did not start, so the next caller tries
    again instead of waiting out REVERIFY_NOT_RUN_SECONDS. The rewritten
    attempt names no run: only the allow-list, which may be its only copy, and
    the other families' runs, whose backoff still holds. With neither, or when
    the write fails, the attempt is removed."""
    kept = {k: claim[k] for k in ("allowed_managed_hooks", "families") if k in claim}
    if kept:
        who = {k: claim[k] for k in ("trial_version", "reviewer")}
        try:
            launcher.write_atomic(attempt_path, json.dumps({**who, **kept}) + "\n")
            return
        except OSError:
            pass
    attempt_path.unlink(missing_ok=True)


def carried_managed_hooks(
    reviewer: str,
    record: Optional[Any],
    attempt: Optional[Any],
    structural: Optional[Any] = None,
) -> List[str]:
    """The codex system hooks to pass to an automatic re-verification: the
    operator's allow-list from this trial version's last passing record (under
    a keyed protocol, the version's `structural` one, then the key's own), or
    from the last attempt when no record carries one (a failed run removed it,
    or the key is new).
    A record's list decides even when empty, so a hook the operator dropped
    is not revived from an older attempt. When the system layer forces hooks
    on, only entries that are still system hooks are kept: the verifier
    refuses a stale entry, and filtering can only narrow the operator's
    approval. Empty for agy. Commands match exactly, so a hook added or
    changed since still blocks the run."""
    if reviewer != "codex":
        return []
    holders = [
        r
        for r in (structural, record)
        if isinstance(r, dict) and "allowed_managed_hooks" in r
    ]
    hooks = _hook_list(get(holders[0] if holders else attempt, "allowed_managed_hooks"))
    managed = codex_managed_hooks()
    if managed["forced_on"]:
        hooks = [h for h in hooks if h in managed["commands"]]
    return hooks


def _hook_list(value: Any) -> List[str]:
    """`value` as a sorted, unique list of commands; empty unless it is a
    list of non-empty strings."""
    if isinstance(value, list) and all(isinstance(h, str) and h for h in value):
        return sorted(set(value))
    return []


def spawn_reverify(reviewer: str, log: Path, allowed_hooks: List[str]) -> None:
    """The seam tests replace: co-review-trial-verify.py for `reviewer`, in
    its own session, its output kept in `log` (overwritten each run), with
    one --allow-managed-hook per command in `allowed_hooks`."""
    verify = Path(__file__).resolve().parent / "co-review-trial-verify.py"
    allow = [a for h in allowed_hooks for a in ("--allow-managed-hook", h)]
    with open(log, "w") as out:
        subprocess.Popen(
            [
                sys.executable,
                str(verify),
                "--reviewer",
                reviewer,
                *allow,
                *version_args(),
            ],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=arms.child_env(),
        )


def abandon_pair(pair_key: Dict[str, Any], stage: str, reason: str) -> None:
    """Queue both children of a reserved pair that never launched as
    `abandoned`, then start the flush. `aborted_stage` is what `audit` lists
    it by; usage is zero because no child was spawned, as the launcher
    records for a child that never spawned."""
    data: Dict[str, Any] = {
        "aborted_stage": stage,
        "reason": launcher.clip(reason),
        "usage": "zero",
    }
    data.update({k: 0 for k in launcher.USAGE_COUNTS})
    for child in store.CHILDREN:
        queue_child_update(pair_key, child, "abandoned", data)
    spawn_detached_flush()


def spawn_detached_flush() -> None:
    """Start `flush --detach`; it returns at once and the flush runs on."""
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "flush",
            "--detach",
            *version_args(),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )


def complete_builders(reviewer: str) -> Dict[str, Any]:
    """The reviewer's builders, refused unless both children have one: a
    partial entry would launch one arm and leave its sibling `failed`."""
    builders = ARM_BUILDERS.get(reviewer)
    if not builders:
        raise TrialError(f"no arm builders for {reviewer}")
    if (
        not isinstance(builders, dict)
        or set(builders) != set(store.CHILDREN)
        or not all(callable(builders[c]) for c in store.CHILDREN)
    ):
        raise TrialError(
            f"{reviewer} needs an arm builder for each of "
            f"{', '.join(store.CHILDREN)}, and only those"
        )
    return builders


def read_review_input(path: Path) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise TrialError(f"{path}: unreadable review input: {exc}")
    try:
        arms.check_review_input(data, PLUGIN_ROOT)
    except (arms.InputError, OSError, UnicodeDecodeError) as exc:
        raise TrialError(f"{path}: {exc}")
    return data


def protocol_digests(path: Path) -> Dict[str, Optional[str]]:
    """The sha256 of the core and operations files of the protocol at `path`,
    `ops_sha256` None when it has no operations file."""

    def digest(path: Path) -> str:
        found = sha256_file(path, strict=True)
        if found is None:
            raise TrialError(f"{path}: not found")
        return found

    files = protocol_files(path)
    assert files["core"] is not None
    return {
        "core_sha256": digest(files["core"]),
        "ops_sha256": None if files["ops"] is None else digest(files["ops"]),
    }


def launch_stamps() -> Dict[str, Optional[str]]:
    """What both children of a pair record about the protocol and the plugin
    they ran under."""
    digests = protocol_digests(active_protocol_path())
    manifest = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
    version = get(read_object(manifest), "version")
    if not isinstance(version, str) or not version:
        raise TrialError(f"{manifest}: no version")
    return {**digests, "plugin_version": version}


def cmd_launch(args: argparse.Namespace) -> int:
    proto = active_protocol()
    stamps = launch_stamps()
    pair = load_pair(args.pair, proto)
    reviewer = pair["pair_key"]["reviewer"]
    builders = complete_builders(reviewer)
    # Reserved with the pair: a fresh resolve could name another family.
    family = check_pair_model(reviewer, proto, pair.get("model"))["model_family"]
    if not CAPTURE_ID_RE.match(args.capture):
        raise TrialError("--capture must be a capture id")
    review_input = read_review_input(args.input)
    lease_seconds = get(proto, "snapshot_policy", "export_lease_seconds")
    if type(lease_seconds) is not int or lease_seconds <= 0:
        raise TrialError("the protocol has no snapshot_policy.export_lease_seconds")
    run_dir = make_run_dir(args.run_dir)
    # Create the workspace root before detaching: past the fork a failure
    # here would leave no launch.json and no .done for the caller to read.
    workspaces = state_root() / "children"
    try:
        launcher.private_workspace_root(workspaces)
    except OSError as exc:
        raise TrialError(f"{workspaces}: unusable workspace root: {exc}")
    # The version both children run, read once here: the gate opened on it,
    # and an update since then would launch a version nobody verified.
    cli_version = verified_version(reviewer, proto, family=family)
    if cli_version is None:
        raise TrialError(f"{reviewer}: the installed CLI version is not verified")
    exclude_file = None
    if reviewer == "agy":
        record = current_record(
            record_file(reviewer, proto, cli_version, family), proto
        )
        paths = agy_exclusions(proto, record)
        if paths is None:
            raise TrialError("agy exclusions do not match verification")
        exclude_file = run_dir / "agy-extra-exclusions.txt"
        launcher.write_atomic(exclude_file, "".join(path + "\n" for path in paths))
    exporter = launcher.SnapshotExporter(
        args.capture, lease_seconds, exclude_file=exclude_file
    )
    role = detach()
    if role == "parent":
        emit({"detached": True, "run_dir": str(run_dir)})
        return 0
    if role == "inline":
        # The first fork failed. Running the pair here would hold the caller
        # for both children's whole run, past the diff child's .done it waits
        # on; refuse instead, so the caller dispatches its reviewers ordinarily.
        raise TrialError("cannot detach the launcher: fork failed")
    try:
        launcher.run_pair(
            pair,
            run_dir,
            builders,
            queue_child_update,
            spawn_detached_flush,
            workspaces,
            exporter=exporter,
            review_input=review_input,
            store_data={"cli_version": cli_version, **stamps},
        )
        opportunistic_purge(proto)
    finally:
        # Only the detached process reaches here: never return into main().
        os._exit(0)


# --- permissions-check ---------------------------------------------------------


def load_drift() -> Any:
    """coreview-rule-drift.py, loaded on use: its trial analysis is the one
    home of the grant check."""
    spec = importlib.util.spec_from_file_location(
        "coreview_rule_drift",
        Path(__file__).resolve().parent / "coreview-rule-drift.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def permissions_dir() -> Path:
    return state_root() / "permissions"


def cmd_permissions_check(args: argparse.Namespace) -> int:
    proto = active_protocol()
    reviewer = args.reviewer
    missing: List[str] = []
    if reviewer not in proto["reviewers"]:
        missing.append("enrolled")
    try:
        complete_builders(reviewer)
    except TrialError:
        missing.append("arm_builders")
    drift = load_drift()
    try:
        allow_rules, _ = drift.load_allow_rules(drift.default_settings_paths())
    except SystemExit:
        raise TrialError("a settings file is unreadable; run coreview-rule-drift.py")
    trial = drift.analyze_trial(PLUGIN_ROOT, allow_rules)
    if not trial["skill_grant"]:
        missing.append("skill_grant")
    settings_rule = trial["settings_rule"]
    passed = not missing
    # Only an enrolled reviewer names a file: the protocol's list is trusted,
    # and the argument is not, so `../x` never reaches the path.
    enrolled = reviewer in proto["reviewers"]
    path = permissions_dir() / f"{reviewer}.json" if enrolled else None
    if not passed and path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise TrialError(f"{path}: cannot remove the earlier record: {exc}")
    if passed and path is not None:
        record = {
            "trial_version": proto["trial_version"],
            "reviewer": reviewer,
            "passed": True,
            "checked_at": store.iso(store.utcnow()),
            "settings_rule": settings_rule,
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            launcher.write_atomic(path, json.dumps(record) + "\n")
        except OSError as exc:
            raise TrialError(f"{path}: cannot write: {exc}")
    emit(
        {
            "reviewer": reviewer,
            "passed": passed,
            "missing": missing,
            "settings_rule": settings_rule,
        }
    )
    return 0 if passed else 1


# --- grade -------------------------------------------------------------------


def load_grade_input(run_dir: Path, proto: Dict[str, Any]) -> Any:
    data = read_json(run_dir / "grade.json")
    if data is None:
        raise TrialError(f"{run_dir / 'grade.json'}: not found")
    try:
        return grade.parse_input(data, proto, CAPTURE_ID_RE, store.make_pair_key)
    except grade.GradeError as exc:
        raise TrialError(str(exc))


def cmd_grade(args: argparse.Namespace) -> int:
    proto = active_protocol()
    inp = load_grade_input(args.run_dir.absolute(), proto)
    lease_seconds = get(proto, "snapshot_policy", "export_lease_seconds")
    if type(lease_seconds) is not int or lease_seconds <= 0:
        raise TrialError("the protocol has no snapshot_policy.export_lease_seconds")
    exporter = launcher.SnapshotExporter(inp.capture, lease_seconds, purpose="grader")
    try:
        result, code = grade.run_grading(
            inp, proto, exporter, PLUGIN_ROOT, run_dir=args.run_dir.absolute()
        )
    except grade.GradeError as exc:
        raise TrialError(str(exc))
    emit(result)
    return code


# --- audit, recover, purge (owner-run) -----------------------------------------


def now_s() -> float:
    """The clock purge and audit read; tests replace it."""
    return time.time()


def opportunistic_purge(proto: Dict[str, Any]) -> None:
    """Purge expired captures and their gradings' packets. Run by `gate` and
    `launch`; it reads no rows, prints nothing, and no failure of it may
    change their output or exit code."""
    try:
        accounting.purge_expired(
            grade.gradings_root(),
            grade.captures_store(),
            now_s(),
            accounting.window_days(proto),
        )
    except Exception:
        pass


def load_accounts(proto: Dict[str, Any]) -> Any:
    """The folded rows file and the grading manifests; TrialError when the
    rows file cannot be read."""
    path = grade.rows_path()
    try:
        rows, skipped = accounting.read_rows(path)
    except OSError as exc:
        raise TrialError(f"{path}: unreadable: {exc}")
    folded = accounting.fold_rows(rows, proto["trial_version"], skipped)
    try:
        manifests, bad = grade.read_manifests(grade.gradings_root())
    except OSError as exc:
        raise TrialError(f"{grade.gradings_root()}: unreadable: {exc}")
    return folded, manifests, bad


def store_pairs(proto: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Every pair of this trial, by reviewer, from a live fetch of the store.
    TrialError when the store is unset or cannot be read: an audit must never
    report clean on a store it could not see."""
    remote = get(proto, "reservation_store", "remote")
    if not isinstance(remote, str) or not remote:
        raise TrialError("the protocol has no reservation_store.remote")
    gs = store.GitStore(state_root(), remote)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for reviewer in proto["reviewers"]:
        try:
            out[reviewer] = store.list_pairs(
                gs.events(proto["trial_version"], reviewer)
            )
        except (store.StoreError, OSError) as exc:
            raise TrialError(f"reservation store ({reviewer}): {exc}")
    return out


def accounting_call(fn: Any, *args: Any) -> Any:
    """`audit`, `recover` or `purge`, with a store it cannot read as exit 2:
    uncaught, an OSError is a traceback and exit 1, which reads as "loss
    outstanding" rather than "could not look"."""
    try:
        return fn(*args)
    except OSError as exc:
        raise TrialError(f"store unreadable: {exc}")


def cmd_audit(args: argparse.Namespace) -> int:
    proto = active_protocol()
    pairs = store_pairs(proto)
    folded, manifests, bad = load_accounts(proto)
    result, code = accounting_call(
        accounting.audit,
        proto,
        pairs,
        folded,
        manifests,
        bad,
        grade.gradings_root(),
        grade.captures_store(),
        now_s(),
        store.TERMINAL,
    )
    try:
        result.update(accounting.reconciler_flags(state_root() / "runs"))
    except OSError as exc:
        raise TrialError(f"run state: {exc}")
    result.update(accounting.model_checks(pairs))
    failing = ["model_mismatch"]
    files = protocol_files(active_protocol_path())
    entries = [] if files["log"] is None else read_amendment_log(files["log"])[0]
    result.update(accounting.amendment_checks(proto, entries, pairs, store.TERMINAL))
    if files["log"] is not None:
        result["amendment_log"] = amendment_log_problems(proto, files)
        assert files["core"] is not None
        core_sha256 = sha256_file(files["core"], strict=True)
        result.update(accounting.stamp_checks(proto, entries, pairs, core_sha256))
        failing += ["unanticipated", "amendment_log", "stamp_mismatch"]
    if any(result[key] for key in failing):
        result["clean"] = False
        code = max(code, 1)
    emit(result)
    return code


def cmd_amend(args: argparse.Namespace) -> int:
    # First, so an edit the merge refuses is never logged.
    proto = active_protocol()
    files = protocol_files(active_protocol_path())
    ops_path, log_path = files["ops"], files["log"]
    if ops_path is None or log_path is None:
        raise TrialError(
            f"{proto['trial_version']} is a single file: it has no operations"
            " file to amend"
        )
    reason = args.reason.strip()
    if not reason:
        raise TrialError("--reason is empty")
    try:
        data = ops_path.read_bytes()
        log = log_path.read_bytes() if log_path.exists() else None
        ops = json.loads(data)
    except (OSError, ValueError) as exc:
        raise TrialError(f"{ops_path.parent}: unreadable: {exc}")
    digest = hashlib.sha256(data).hexdigest()
    last: Optional[Dict[str, Any]] = None
    if log is None:
        if reason != "freeze":
            raise TrialError(f"{log_path}: not found; start it with --reason freeze")
        if digest != get(proto, "operations", "initial_ops_sha256"):
            raise TrialError(
                f"{ops_path}: not the core's operations.initial_ops_sha256"
            )
    else:
        entries, problems = read_amendment_log(log_path)
        problems += log_chain_problems(proto, entries)
        if problems:
            raise TrialError(f"{log_path}: broken: {'; '.join(problems)}")
        last = entries[-1]
        if reason == "freeze":
            raise TrialError(f"{log_path}: already frozen; give the change's reason")
        if digest == last["ops_sha256"]:
            raise TrialError(f"{ops_path}: unchanged since the log's last entry")
    entry = {
        "seq": 0 if last is None else last["seq"] + 1,
        "date": store.iso(datetime.fromtimestamp(now_s(), timezone.utc)),
        "reason": reason,
        "ops": ops,
        "ops_sha256": digest,
        "previous_ops_sha256": None if last is None else last["ops_sha256"],
        "changed": []
        if last is None
        else [list(leaf) for leaf in accounting.changed_leaves(last["ops"], ops)],
    }
    head = log or b""
    if head and not head.endswith(b"\n"):
        head += b"\n"
    try:
        launcher.write_atomic_bytes(
            log_path, head + json.dumps(entry).encode("utf-8") + b"\n"
        )
    except OSError as exc:
        raise TrialError(f"{log_path}: cannot write: {exc}")
    emit(entry)
    return 0


def cmd_recover(args: argparse.Namespace) -> int:
    proto = active_protocol()
    pair = None
    if args.pair is not None:
        try:
            host, run_id, reviewer = accounting.parse_pair(args.pair)
            store.make_pair_key(proto["trial_version"], host, run_id, reviewer)
        except (ValueError, store.StoreError) as exc:
            raise TrialError(str(exc))
        pair = (host, run_id, reviewer)
    lease_seconds = get(proto, "snapshot_policy", "export_lease_seconds")
    if type(lease_seconds) is not int or lease_seconds <= 0:
        raise TrialError("the protocol has no snapshot_policy.export_lease_seconds")
    folded, manifests, bad = load_accounts(proto)

    def recover_fn(manifest, packets, indices, capture):
        exporter = launcher.SnapshotExporter(capture, lease_seconds, purpose="grader")
        try:
            return grade.recover_grading(
                manifest,
                packets,
                indices,
                proto,
                exporter,
                PLUGIN_ROOT,
                # Looked up per call, so tests can swap the grader in.
                builder=grade.default_grader_command,
            )
        except grade.GradeError as exc:
            return {"runs": [], "error": str(exc)}, 2

    def reread():
        return load_accounts(proto)[0]

    result, code = accounting_call(
        accounting.recover,
        proto,
        folded,
        manifests,
        grade.gradings_root(),
        grade.captures_store(),
        pair,
        recover_fn,
        reread,
        bad,
    )
    emit(result)
    return code


def cmd_purge(args: argparse.Namespace) -> int:
    proto = active_protocol()
    folded, manifests, bad = load_accounts(proto)
    result, code = accounting_call(
        accounting.purge,
        proto,
        folded,
        manifests,
        bad,
        grade.gradings_root(),
        grade.captures_store(),
        now_s(),
    )
    emit(result)
    return code


# --- the driver: candidates, start, wait-diff, submit, appendix ------------------


def check_grade_input(packet: Any) -> None:
    """`grade`'s own input check, run before submit starts it."""
    proto = active_protocol()
    try:
        grade.parse_input(packet, proto, CAPTURE_ID_RE, store.make_pair_key)
    except grade.GradeError as exc:
        raise driver.DriverError(f"grade.json: {exc}")


def driver_env() -> Any:
    """The driver's Env: this script, its sibling scripts and the active
    version's protocol, whose flag every child of the driver inherits.
    Tests replace `run`, `now`, `sleep` and `spawn_grade`."""
    script = Path(__file__).resolve()
    flags = tuple(version_args())
    return driver.Env(
        trial=script,
        snapshot=script.parent / "co-review-snapshot.py",
        gate=script.parent / "coreview-reviewer-gate.py",
        review_prompt=PLUGIN_ROOT / "skills" / "co-review" / "review_prompt.md",
        state_root=state_root(),
        rows_path=grade.rows_path(),
        proto=active_protocol(),
        host=resolve_host(),
        capture_re=CAPTURE_ID_RE,
        sha_re=SHA256_RE,
        is_segment=store.is_segment,
        check_grade_input=check_grade_input,
        append_rows=grade.append_rows,
        spawn_grade=lambda d: driver.spawn_grade_process(
            sys.executable, script, d, *flags
        ),
        abandon=abandon_pair,
        version_args=flags,
    )


def make_env() -> Any:
    """The seam tests replace to stub children, the clock and the spawn."""
    return driver_env()


def run_driver(fn: Any, *args: Any) -> int:
    try:
        result, code = fn(make_env(), *args)
    except driver.DriverError as exc:
        raise TrialError(str(exc))
    except OSError as exc:
        # Uncaught it is a traceback and exit 1, which every driver
        # subcommand reserves for "did not run" or "did not start".
        raise TrialError(f"run state: {exc}")
    emit(result)
    return int(code)


def parse_reviewers(items: List[str]) -> List[str]:
    """The selected names. co-review's SKILL.md still passes NAME=MODEL; the
    trial resolves the model itself, so MODEL is dropped."""
    out: List[str] = []
    for item in items:
        name = item.partition("=")[0]
        if not name:
            raise TrialError(f"--reviewer {item!r}: expected NAME")
        if name in out:
            raise TrialError(f"--reviewer {name} is repeated")
        out.append(name)
    return out


def cmd_candidates(args: argparse.Namespace) -> int:
    if args.repo is not None and not re.fullmatch(r"[^/\s]+/[^/\s]+", args.repo):
        raise TrialError("--repo must be OWNER/NAME")
    # The planned reconciler picks the cohort; an unclaimed model stays on
    # the default, where `eligible` reports reconciler-vendor-mismatch.
    activate(protocol_for_reconciler(args.reconciler_model))
    return run_driver(
        driver.candidates,
        args.mode,
        args.repo,
        args.review_mode,
        args.reconciler_model,
        args.reconciler_available == "yes",
        parse_reviewers(args.reviewer),
        args.root,
    )


def cmd_start(args: argparse.Namespace) -> int:
    return run_driver(
        driver.start,
        args.run_id,
        args.mode,
        args.reviewer_diff,
        list(args.input_part),
        args.head,
        args.raw_diff,
        args.base,
        args.config,
        args.root,
        list(args.candidate),
        args.reconciler_model,
    )


def cmd_wait_diff(args: argparse.Namespace) -> int:
    activate_run(args.run_id)
    return run_driver(driver.wait_diff, args.run_id, args.reviewer, args.max_wait)


def cmd_submit(args: argparse.Namespace) -> int:
    activate_run(args.run_id)
    return run_driver(
        driver.submit,
        args.run_id,
        args.sources,
        args.findings,
        args.diff,
        None if args.reconciler_unknown else args.reconciler_model,
        args.reconciler_reason,
    )


def cmd_appendix(args: argparse.Namespace) -> int:
    activate_run(args.run_id)
    return run_driver(driver.appendix, args.run_id, args.max_wait)


def emit(obj: Dict[str, Any]) -> None:
    print(json.dumps(obj, separators=(",", ":")))


def add_trial_version(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--trial-version",
        help="a registered trial_version (default: the default protocol's)",
    )


def build_parser() -> Parser:
    parser = Parser(prog="co-review-trial.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", parser_class=Parser)
    sub.required = True

    p = sub.add_parser(
        "eligible", help="is this review eligible to enroll this reviewer"
    )
    p.add_argument("reviewer")
    p.add_argument(
        "--protocol", type=Path, help="default: the active version's protocol"
    )
    p.add_argument("--repo", required=True, help="OWNER/NAME")
    p.add_argument("--mode", required=True, choices=MODES)
    p.add_argument("--reconciler-model", required=True)
    p.add_argument("--own-repo", action="store_true")
    p.add_argument("--selected", action="store_true")
    p.add_argument(
        "--skipped", action="store_true", help="skip known before enrollment"
    )
    add_trial_version(p)
    p.set_defaults(func=cmd_eligible)

    p = sub.add_parser(
        "gate",
        help="are all of this reviewer's pre-enrollment gates present",
        description=(
            "Report whether all of this reviewer's pre-enrollment gates are"
            " present. When cli_verification is the only missing record, it"
            " may also start the verifier for the installed CLI version in"
            " the background, as `detect` does. `cause` names the one thing"
            " that keeps the gate closed: consent_missing, key_mismatch,"
            " model_unavailable, verification_pending, isolation_failed, or a"
            " record's own name."
        ),
    )
    p.add_argument("reviewer")
    add_trial_version(p)
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser(
        "detect",
        help="start the verifier for a new CLI version; a line per reviewer",
        description=(
            "For every registered version and reviewer whose other gate records"
            " hold, start the verifier in the background when the installed CLI"
            " version has no passing record. A version that failed waits a day,"
            " and one whose checks did not run waits 15 minutes."
        ),
    )
    add_trial_version(p)
    p.set_defaults(func=cmd_detect)

    p = sub.add_parser("reserve", help="reserve a pair in the reservation store")
    p.add_argument("--reviewer", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--capture-digest", required=True)
    p.add_argument("--model-id", required=True, help="as co-review resolved it")
    p.add_argument("--model-family", required=True)
    p.add_argument("--effort", required=True)
    add_trial_version(p)
    p.set_defaults(func=cmd_reserve)

    p = sub.add_parser("flush", help="send queued child updates to the store")
    p.add_argument("--detach", action="store_true")
    add_trial_version(p)
    p.set_defaults(func=cmd_flush)

    p = sub.add_parser(
        "store-check", help="check the store; a /doctor line per version"
    )
    add_trial_version(p)
    p.set_defaults(func=cmd_store_check)

    p = sub.add_parser("launch", help="run both children of a reserved pair")
    p.add_argument("--pair", required=True, type=Path, help="reserve's output")
    p.add_argument("--capture", required=True, help="the frozen capture id")
    p.add_argument(
        "--input", required=True, type=Path, help="the assembled review input"
    )
    p.add_argument("--run-dir", required=True, type=Path)
    add_trial_version(p)
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser(
        "permissions-check", help="check the trial grant; write the gate record"
    )
    p.add_argument("reviewer")
    add_trial_version(p)
    p.set_defaults(func=cmd_permissions_check)

    p = sub.add_parser("grade", help="grade an enrolled review's packets")
    p.add_argument("--run-dir", required=True, type=Path, help="holds grade.json")
    add_trial_version(p)
    p.set_defaults(func=cmd_grade)

    p = sub.add_parser("audit", help="list unfinished children and grades")
    add_trial_version(p)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("amend", help="log the operations file's current content")
    p.add_argument(
        "--reason", required=True, help='why it changed; "freeze" starts the log'
    )
    add_trial_version(p)
    p.set_defaults(func=cmd_amend)

    p = sub.add_parser("recover", help="re-run missing grading runs")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--pair", help="<host>/<run_id>/<reviewer>")
    which.add_argument("--all", action="store_true")
    add_trial_version(p)
    p.set_defaults(func=cmd_recover)

    p = sub.add_parser("purge", help="purge graded and expired captures")
    add_trial_version(p)
    p.set_defaults(func=cmd_purge)

    p = sub.add_parser("keygen", help="write a new launch-slot key")
    add_trial_version(p)
    p.set_defaults(func=cmd_keygen)

    p = sub.add_parser("check-key", help="does the launch-slot key match")
    add_trial_version(p)
    p.set_defaults(func=cmd_check_key)

    p = sub.add_parser("candidates", help="eligible and gate for codex and agy")
    p.add_argument("--mode", required=True, choices=("pr", "local"))
    p.add_argument("--repo", help="OWNER/NAME; under --mode local, origin's")
    p.add_argument("--review-mode", required=True, choices=MODES)
    p.add_argument(
        "--reconciler-model",
        required=True,
        help="the planned reconciler's model, even when it is the coordinator's",
    )
    p.add_argument(
        "--reconciler-available",
        required=True,
        choices=("yes", "no"),
        help="whether the planned reconciler's path can run now",
    )
    p.add_argument(
        "--reviewer",
        action="append",
        default=[],
        help="NAME of each selected reviewer; NAME=MODEL is read as NAME",
    )
    p.add_argument("--root", type=Path, default=Path("."), help="the checkout")
    p.set_defaults(func=cmd_candidates)

    p = sub.add_parser("start", help="capture, reserve, assemble and launch")
    p.add_argument("--run-id", required=True)
    p.add_argument("--mode", required=True, choices=("pr", "local"))
    p.add_argument("--reviewer-diff", required=True, type=Path)
    p.add_argument("--input-part", action="append", default=[], type=Path)
    p.add_argument("--head")
    p.add_argument("--raw-diff", type=Path)
    p.add_argument("--base")
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--candidate", action="append", default=[])
    p.add_argument(
        "--reconciler-model",
        required=True,
        help="the planned reconciler's model, as given to candidates",
    )
    add_trial_version(p)
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("wait-diff", help="wait for diff.done and classify it")
    p.add_argument("--run-id", required=True)
    p.add_argument("--reviewer", required=True)
    p.add_argument("--max-wait", type=float)
    p.set_defaults(func=cmd_wait_diff)

    p = sub.add_parser("submit", help="write the live packet and start grade")
    p.add_argument("--run-id", required=True)
    p.add_argument("--sources", required=True, type=Path)
    p.add_argument("--findings", required=True, type=Path)
    p.add_argument("--diff", type=Path, help="default: start's reviewer diff")
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--reconciler-model", help="the model that reconciled")
    who.add_argument("--reconciler-unknown", action="store_true")
    p.add_argument("--reconciler-reason", help="why it differs from the plan")
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("appendix", help="wait for grade and render the appendix")
    p.add_argument("--run-id", required=True)
    p.add_argument("--max-wait", type=float)
    p.set_defaults(func=cmd_appendix)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    activate(None)
    try:
        args = build_parser().parse_args(argv)
        version = getattr(args, "trial_version", None)
        # store-check activates each version itself: it must never exit 2.
        if version is not None and args.func is not cmd_store_check:
            activate(version)
        return int(args.func(args))
    except TrialError as exc:
        emit({"error": str(exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
