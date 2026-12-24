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

## Am I enrolling?

Run step 4's `candidates` with the reconciler you plan. The planned
reconciler's model picks the protocol (`protocol_for_reconciler`), by each
one's `eligibility.reconciler_vendor` pattern: v3, the default, takes any
`claude-` model and astra-v2 any `gpt-` model. A model no protocol
accepts gets the default. The line's `trial_version` names the one picked. A
[rehearsal](#rehearsal) is never picked this way.
The trial takes each reviewer's model from co-review's own resolver, so no
command names one. The commands below are for a PR review; under `--local`, use
`--mode local` and drop `--repo`.

```bash
# Claude-reconciled: trial_version repo-access-v3
<TRIAL> candidates --mode pr --repo <owner>/<name> --review-mode interactive --reconciler-model claude-opus-5-5 --reconciler-available yes --reviewer codex --reviewer agy --root "<checkout>"
# GPT-reconciled: trial_version repo-access-astra-v2
<TRIAL> candidates --mode pr --repo <owner>/<name> --review-mode interactive --reconciler-model gpt-6.3-astra --reconciler-available yes --reviewer codex --reviewer agy --root "<checkout>"
```

This check is not read-only. It first runs `detect`, which looks for a new CLI
version under every registered protocol but a rehearsal, whether or not this
review is eligible. For each reviewer whose other gate records all hold and whose
installed version has no passing, current record, `detect` starts a detached
verification run, which makes live CLI calls. `gate` does the same for the
reviewer it checks, and `reverify` in its line names the version it started.
Neither waits for the run: until it passes, that reviewer is not a candidate
and is dispatched the ordinary way.

How the last run for the installed version ended decides when another starts:

- **A check executed and failed:** 24 hours after that run finished.
- **The checks did not run** (an exhausted quota, a setup error) **or the run
  crashed:** at the next check, once 15 minutes have passed.

Nothing starts while a run is in flight, or for a reviewer whose model is
unavailable: `detect`'s `reason` says why.

A T3-routed review runs the same command, since `candidates` has no route
flag ([the route does not decide enrollment](#invariants)). A reconciler
model no protocol's rule accepts stays on the default protocol and adds
`reconciler-vendor-mismatch`.
On a host with no trial state, every selected reviewer reports
`not eligible: no-consent, cohort-not-open`, and with a mismatched reconciler
`not eligible: reconciler-vendor-mismatch, no-consent, cohort-not-open`.

Each `candidates[].reason`, the host state behind it, and the fix. `T` is
`$HOME/.claude/co-review-trial/`, and `T/<trial_version>/` for
any version but the default, except `consent.json`, which every version reads
from `$HOME/.claude/co-review-trial/`. Every fix under `T` is the owner's, and
an agent edits nothing there by hand. `detect` and `gate` can write there:
when either starts a verification run, it records the attempt under that
version's `verification/`, and the run adds how it ended.

| `reason`                                   | Host state                                                                                                                                                                                                                            | Fix                                                                                                                                                                                                                  |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `eligible, gate open`                      | a candidate (exit 0)                                                                                                                                                                                                                  | none: go on to step 5                                                                                                                                                                                                |
| `not selected`                             | no `--reviewer` named it                                                                                                                                                                                                              | none: the trial enrolls only selected reviewers                                                                                                                                                                      |
| `no GitHub origin`                         | `--mode local` and `--root` has no GitHub `origin`                                                                                                                                                                                    | none: such a review never enrolls                                                                                                                                                                                    |
| `planned reconciler <M> unavailable`       | `--reconciler-available no`; nothing else is checked                                                                                                                                                                                  | none this round                                                                                                                                                                                                      |
| `not eligible: reconciler-vendor-mismatch` | no registered protocol's reconciler rule accepts `<M>`                                                                                                                                                                                | plan a reconciler one of them accepts, today any `claude-` or `gpt-` model, or accept the round unenrolled                                                                                                           |
| `not eligible: no-consent`                 | `T/consent.json`, shared by every version, absent, or its `<owner>/<name>` list lacks it. `gate closed: consent_missing` is the same file naming the reviewer under no repo; `eligible` runs first, so this row is the one you see    | owner adds the reviewer under the repo, e.g. `{"<owner>/<name>": ["codex", "agy"]}`                                                                                                                                  |
| `not eligible: cohort-not-open`            | the version's `cohorts.json` is absent, lacks the reviewer, or its `status` is not `open`                                                                                                                                             | owner opens the cohort: `{"<reviewer>": {"status": "open", "enrolled": <n>}}`                                                                                                                                        |
| `not eligible: cohort-full`                | `enrolled` is at or past the protocol's `allocation.target_pairs`, or is not an integer                                                                                                                                               | none: that cohort is done                                                                                                                                                                                            |
| `not eligible: post-excluded`              | `--review-mode post`                                                                                                                                                                                                                  | none: `--post` reviews never enroll                                                                                                                                                                                  |
| `model_unavailable: …`                     | co-review's resolver returned no model                                                                                                                                                                                                | read `coreview-dispatch.py resolve <reviewer>`                                                                                                                                                                       |
| `gate closed: store`                       | the version's `store.json` is absent, stale or unreachable                                                                                                                                                                            | owner runs `/doctor`, whose `store-check` rewrites it                                                                                                                                                                |
| `gate closed: key_mismatch`                | the version's `hmac.key` is absent or its sha256 is not the protocol's `key_commitment`                                                                                                                                               | owner installs the committed key; `check-key` reports `match`. A fresh `keygen` never does. A host that ran v2 [moves its state first](#moving-a-host-from-v2-to-v3)                                                 |
| `gate closed: verification_pending`        | no passing, current record for the installed CLI version yet ([which records](#verification-records)), and nothing to act on: a run is in flight or was just started, none has run, or the last one crashed or hit an exhausted quota | wait: a later `detect` or `gate` starts the next run (see above)                                                                                                                                                     |
| `gate closed: isolation_failed`            | one of three: the last run ended `failed`; the record passed but the protocol does not accept agy's derived exclusions; or it passed but codex's system layer now forces on a hook it does not allow                                  | owner acts, [by case](#isolation_failed)                                                                                                                                                                             |
| `gate closed: model_unavailable`           | the resolver gave `gate` no model this version can run, or the last run ended because the model was not in the CLI's roster or catalog                                                                                                | as for `model_unavailable: …` above; the attempt's `error` names the model. It can stay up to 15 minutes after the model is back                                                                                     |
| `gate closed: cli_verification`            | no run can start as things are (the CLI's version cannot be read, its records cannot be keyed, or the resolver refuses the reviewer), or the last run could not be set up or its CLI did not run, e.g. a missing codex login          | owner fixes what `error` in `verification/<reviewer>.attempt.json` says (`<reviewer>.reverify.log` beside it has it in full); when no run could start, `detect`'s line says why: a null `installed`, or its `reason` |
| `gate closed: permissions`                 | no passing `permissions/<reviewer>.json`                                                                                                                                                                                              | owner runs `permissions-check <reviewer>` with that `--trial-version`                                                                                                                                                |
| `gate closed: frozen`                      | the installed plugin's pinned files or inputs differ from the protocol's hashes                                                                                                                                                       | install a release whose pins match; a pinned-file edit closes the gate                                                                                                                                               |
| `gate closed: frozen`                      | a split protocol's ops file differs from its log's last entry, or the log is broken                                                                                                                                                   | owner runs `amend` for a changed ops file; `audit`'s `amendment_log` says what is wrong                                                                                                                              |
| `eligible error: …`, `gate error: …`       | a malformed state or protocol file (that check exited 2)                                                                                                                                                                              | read the error; never fatal to the review                                                                                                                                                                            |
| `resolve error: …`                         | the resolver refuses this reviewer, which it never does for codex or agy                                                                                                                                                              | report it as a bug; never fatal to the review                                                                                                                                                                        |

A `gate closed` reason names one cause, or the records that are missing when
no cause above fits them: `gate closed: store, frozen`. The model is resolved
only once `eligible` passes, and `gate` runs only once it resolves, so a
`gate closed` line means consent, an open cohort and a usable model were in
place a moment before. A host with all three, and none of the other records,
reports `gate closed: key_mismatch`: fix that, and the next one shows.

### Verification records

`structural.json` and
`<model_family>.json` (the family co-review resolves) in
`verification/<reviewer>/<cli_version>/` must both pass and be current for the
reviewer's isolation binding. The owner can also run
`co-review-trial-verify.py` by hand.

After a run that could not be set up or did not run, `gate` retries every 15
minutes, and the one `gate` that starts the retry reads
`verification_pending`. So a reason that alternates with `cli_verification`
still needs the owner.

### `isolation_failed`

- **The last run failed:** read its log, `verification/<reviewer>.reverify.log`
  for an automatic run. It is not always a leak: `failed` also covers an error
  in the harness and a CLI that changed version mid-run.
- **The protocol does not accept agy's exclusions:** the verifier found agy
  following an instruction file that is not on the protocol's
  `snapshot_policy.agy_extra_exclusions`. The gate starts no new run for it, and
  adding a file to the list takes a new protocol version.
- **A new codex hook:** once the owner has checked that it only records
  activity, they run `co-review-trial-verify.py --reviewer codex` with
  `--allow-managed-hook '<command>'` for every system hook, and with
  `--trial-version` for any version but the default.

### Moving a host from v2 to v3

The default version keeps its state at `T` itself, so v3 looks where v2's files
are. The owner does this on every host that has v2 state, **before v3's key goes
there**. astra-v2 has a root of its own, `T/repo-access-astra-v2/`, and needs no
move.

1. Let every running v2 and astra-v1 review finish, its `appendix` included,
   before updating the plugin: the new version registers neither, so it cannot
   finish one. Then, still before updating, check that `T/outbox/` and
   `T/repo-access-astra-v1/outbox/` are empty. If one is not, run the installed
   `co-review-trial.py flush`, with `--trial-version repo-access-astra-v1` for
   the second. Once v2 is retired, v3 sends what is left in the first, and
   nothing sends the second.
2. Rename v2's two files, once, before v3's key exists, and never again after:
   on a host with no `hmac.key.repo-access-v2`, a repeat would move v3's own key
   aside. **Never delete or overwrite the old key**: it is the key for v1's data
   too.

   ```bash
   T="$HOME/.claude/co-review-trial"
   mv -n "$T/hmac.key" "$T/hmac.key.repo-access-v2"
   mv -n "$T/cohorts.json" "$T/cohorts.json.repo-access-v2"
   ```

3. Leave everything else. Verification, permission and store records name their
   version, so v2's count as missing for v3, and `consent.json`, `gradings/` and
   `captures/` are shared.

Until step 2, v3 reads v2's `cohorts.json` as its own, because the file names no
version: `eligible` can say yes. Nothing enrolls, because v2's key does not match
v3's commitment: the reason is `gate closed: key_mismatch`, and `reserve` and
`keygen` refuse too. The key is all that stops it. With v3's key installed and
v2's `cohorts.json` still there, an open v2 cohort opens v3's.

### Rehearsal

A rehearsal runs one full pair per reviewer on each enrolling host before the
real core is frozen
([why](../../../dev_docs/designs/2026-12-18-trial-reviewer-model-rule.md#rehearsal-before-the-freeze)).
Its protocol has `"rehearsal": true`, so nothing uses it unless a command names
its `trial_version`. **Pass `--trial-version <rehearsal>` only when the user
asked for a rehearsal by that name.** One whose protocol has `superseded_by`, as
the two that ran before v3 and astra-v2 do, is over and is not registered, so its
`trial_version` is refused. The report below still reads its files.

The protocol is a copy of its cohort's files that differs only in:

- `trial_version`, and `"rehearsal": true` in the core;
- `reservation_store.remote`, a test store of its own;
- `launch_slots.key_commitment`, for a key of its own;
- the core's `operations.initial_ops_sha256`, with its own amendment log;
- `allocation.target_pairs`: for each reviewer, at least the number of
  enrolling hosts, because the store counts pairs across all of them.

**To run one,** the user asks for a co-review as a rehearsal of `<rehearsal>`,
its `trial_version`. Add `--trial-version <rehearsal>` to step 4's
`candidates`. Everything after is unchanged: `candidates` prints that
`trial_version`, `start` takes it, and the later steps find the run. A planned
reconciler the rehearsal does not accept is `reconciler-vendor-mismatch`; no
other version is tried.

**Consent comes first.** A rehearsal enrolls real reviews, under the same
consent as the live trial. The owner lists both reviewers under the repo the
rehearsal review runs in, in `T/consent.json`, which every version shares.
Without that each is `not eligible: no-consent`. `T` is
`$HOME/.claude/co-review-trial/`.

**Host setup, all the owner's.** Scripts named without `<TRIAL>` are in the
plugin's `scripts/`. A review never runs these steps, except that its `gate` or
`reserve` can start step 9's verifier in the background.

1. `gh repo create bestdan/<test-store> --private`, as the owner: the bot
   cannot create repos.
2. In the browser, at
   `https://github.com/bestdan/<test-store>/settings/access`, invite
   `bestdan-bot` with Write.
3. On one host only, from a checkout whose rehearsal files have no commitment
   yet, run
   `python3 scripts/co-review-trial.py keygen --trial-version <rehearsal>`.
   Put the commitment it prints in the rehearsal's core. A second `keygen`
   makes a key that does not match.
4. In that same checkout, run
   `python3 scripts/co-review-trial.py amend --reason freeze --trial-version <rehearsal>`.
   It starts the amendment log, `<stem>.amendments.jsonl`, beside the
   rehearsal's files. Commit the log together with the commitment: without it
   the gate's `frozen` record is missing. Once a release carries both, copy
   `T/<rehearsal>/hmac.key` (mode 0600) to every other enrolling host.

Then on each host, on that release:

5. `<TRIAL> check-key --trial-version <rehearsal>` prints `"key": "match"`.
6. `<TRIAL> store-check --trial-version <rehearsal>` writes the store record.
7. `<TRIAL> permissions-check <reviewer> --trial-version <rehearsal>`, once per
   reviewer.
8. Write `T/<rehearsal>/cohorts.json`:
   `{"codex": {"status": "open", "enrolled": 0}, "agy": {"status": "open", "enrolled": 0}}`.
9. `co-review-trial-verify.py --reviewer <reviewer> --trial-version <rehearsal>`,
   once per reviewer. It makes live CLI runs and spends quota.

For `gate closed: store`, the owner runs step 6 again, not `/doctor`, which
leaves a rehearsal out.

**To read the result,** the owner runs
`<TRIAL> audit --trial-version <rehearsal>` and the report:

```bash
co-review-stats.py --trial repo-access --protocol <the default protocol's file> --protocol <the rehearsal's file>
```

The default's file must come first. The report reads the first `--protocol` as
the default cohort, whose state is at `T` itself, so a rehearsal's file given
alone would replace the live cohort's `T/store-clone` with the test store's.

**To end it,** the owner sets each reviewer's `status` to `closed` in
`T/<rehearsal>/cohorts.json` on every host.

## Step 5: `start`, then `wait-diff`

After the pre-flight gates and `coreview-dispatch.py input`, run `start`.
A candidate on a host-managed route runs its CLI pre-flight gate too, as on
the CLI route; one that fails it dispatches on its route. Then:
`candidates`' `trial_version` as `--trial-version`, the planned model it was
given as `--reconciler-model`, one `--candidate` per candidate whose gate
passed, `input`'s `reviewer_diff` as `<REVIEWER-DIFF>`, its `--config`,
`--root` and, in PR mode, its `raw` as `<RAW>`, and one `--input-part` per
`conventions.files` path, in order, then any `<REQUESTS>`. Input parts
apply to every candidate: when candidates' requests differ, enroll one.
When no candidate passed its pre-flight gate, skip `start`.

```bash
<TRIAL> start --run-id <run_id> --mode <pr|local> --reviewer-diff "<REVIEWER-DIFF>" [--input-part "<CONVENTIONS path>"]... [--input-part "<REQUESTS>"] (--head <headRefOid> --raw-diff "<RAW>" | --base <merge-base>) --config "<config>" --root "<checkout>" --trial-version <trial_version> --reconciler-model <planned model> --candidate <reviewer> [--candidate <reviewer>]...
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
  A fallback with `reserved: false` consumed no slot. Its reason `reserve
  verification_pending` means the reviewer's model family is not verified for
  the installed CLI version; a later review enrolls it once a verification run
  has passed. One with `reserved: true` did consume its slot: when its input
  or launch was refused and both children were still `reserved`, `start`
  recorded the pair `abandoned` (`abandoned: true`) and `audit` lists it under
  `aborted`.
- When the host refuses the `start` call itself, nothing is reserved:
  dispatch every candidate ordinarily. In a Codex session, the
  [`permissions.md`](permissions.md#repo-access-trial-in-codex) rule takes
  it out of Auto-review.

Start every ordinary dispatch, then wait on each enrolled reviewer:

```bash
<TRIAL> wait-diff --run-id <run_id> --reviewer <reviewer> --max-wait 540
```

Record its `duration_s`, `ready_at` (when the reviewer finished, however late
you looked), `ready_disposition` (from `record`) and
`context: "diff"`. Exit 0 → `output` is the reviewer's output, with paths into
its own directories already repo-relative; the untouched text is in
`diff.raw` beside it, which names the arm, so never read or paste that one.
Exit 1 → note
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
is; leave it out of every other source. A reviewer whose `wait-diff` gave no
`output` has no source and no label here: never add an empty one, which `submit` refuses (exit 2). It
still has its repo child graded, and lists it under `diff_failed`. Pass the
full diff the reconciler
got as `--diff`: without it, `submit` reads the stubbed `<REVIEWER-DIFF>`.
`--findings` is the findings file the recorder wrote,
`<record-dir>/<run_id>.findings.json`; `<record-dir>` is
`$HOME/.claude/co-review-input/record` unless `--dir` moved it.
Pass the model the run's `reconciler` decision recorded
([recording](recording.md#the-coordinator-and-the-reconciler)) as
`--reconciler-model`, or `--reconciler-unknown` when it recorded none. When
the reconciler that ran is not the one planned at step 4, add
`--reconciler-reason "<why the plan failed>"`. A model the cohort's rule
accepts is then recorded as `changed`. One the rule rejects, or an unknown
one, is `substituted`. The pair is still graded; `audit` lists both.

```bash
<TRIAL> submit --run-id <run_id> --sources <sources.json> --findings "<record-dir>/<run_id>.findings.json" --diff "<the diff file the reconciler got>" --reconciler-model <model>
```

The detached grade asks a grader whose answer fails validation to correct it
once, as step 8 does the live reconciler. Whatever `submit` exits, `appendix` reports the outcome; never run `submit` twice.

## After step 12: `appendix`

```bash
<TRIAL> appendix --run-id <run_id> --max-wait 540
```

Print its `markdown` (on exit 2, the section is `➖ skipped — <error>`),
replacing each `<label>` per `SKILL.md`'s **Comment style** as for a high
finding: `issue` for a defect, `suggestion` for an improvement. Keep its
**Not graded** line: it names each reviewer whose repo review has no grade, so
nothing is known of that one's extra findings. These are
judgment calls, never applied by this round: interactively, put each to the
user in turn, as step 9 does; under `--non-interactive`, record each as a
deferred judgment call in the run summary. An accepted fix goes in a
separate follow-up commit, after the round's commit and evidence record.
