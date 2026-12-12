---
description: Handler procedure read by its dispatching command; not run directly.
disable-model-invocation: true
user-invocable: false
---

# gh-issue handler — /reconcile-tasks flow

Invoked from `/reconcile-tasks [--apply] [--all]` when `handler: gh-issue` is
configured. This is an **audit of the label invariants**, not the state machine
the Linear reconciler runs.

> **Why the two handlers reconcile different things.** Linear's rows exist
> because an issue's column and its PR can disagree — there is a separate
> tracker state to drift. On GitHub there is no review column: the open PR _is_
> `needs_review`, and a merge with `Closes #<n>` closes the issue natively, so
> the PR-versus-state drift Linear rows 1–4 repair has nowhere to live here. See
> `commands/handlers/assets/gh-issue-pr-sync.py`, which keeps the rung following
> the PR as it happens.
>
> What GitHub has instead is a **label** state model, and labels can be edited
> by hand in the web UI. That is the drift this file audits.

## The rule table

Four rows, closed the same way the Linear table is closed — this is not a
starting point. Do not add a fifth row, and do not widen these four.

| # | Detected drift                                                          | Action                                   |
| - | ----------------------------------------------------------------------- | ---------------------------------------- |
| 1 | **open** issue carrying two or more vocabulary `status:` labels         | keep the **highest** rung, drop the rest |
| 2 | **open** issue missing a `status:` or an `auto:` label                  | **flag only** — never assign             |
| 3 | issue **closed** although it was never labelled `status:4_needs_review` | **flag only**                            |
| 4 | issue **closed** still carrying a `status:` or an `auto:` rung          | strip both, keep `prio:`/`est:`          |

The script applies the table, including each row's guard for labels a repo has
not provisioned. Why each row and guard is shaped the way it is lives in
`gh-issue-reconcile.py`'s module docstring; read it before changing a row.

## Steps

1. **Resolve config.** `<repo>` is what
   `python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/task-config-resolve.py" repo`
   prints (if `$CLAUDE_PLUGIN_ROOT` is unset, Glob `**/handlers/assets/task-config-resolve.py`; exit `4` → report its stderr and stop). Read `labels` (the task-loop labels, e.g.
   `[follow-up]`) from the `gh-issue:` block of the task config.

2. **Scope to task-loop issues.** Pass one `--label` per configured label. This
   is not hygiene: every issue in the repo that is _not_ part of the task loop —
   a bug a user filed, a bot's issue — is missing both rungs and never reached
   review, so it is a row-2 **and** a row-3 hit. Unscoped, the report is mostly
   issues that were never wrong.

   **What the scope does not do is vouch for the labels themselves.** It
   separates loop issues from strangers; it says nothing about whether the rung a
   row asks about is provisioned on the repo. Those are independent, and reading
   the scope as covering both is what made row 3 flag every correctly-scoped
   closed issue on an under-provisioned board. The script guards that itself —
   see step 4 — so this is a note about what to conclude from a clean report, not
   a step to perform.

   When `gh-issue.labels` is **empty or unset** there is no marker to scope by.
   **Stop** and report that this audit needs at least one configured label to
   tell loop issues from the rest of the repo — the same rule, for the same
   reason, as `commands/handlers/gh-issue-archive.md` step 2. `--all` is the
   explicit override: it drops the label scope and audits the whole repo, which
   is the right call on a repo whose issues are _all_ task issues.

3. **`--project` is unsupported here.** The gh-issue handler has no project
   dimension yet — milestones are the presumed mapping and that is still an open
   question on the migration plan, so guessing one would scope the audit by
   something nothing writes.

   With `--apply`, **stop**. A request to narrow that produces a write outside
   the narrowing is the one combination worth refusing, and it is the same rule
   step 2 applies to a missing label scope: a scope this handler cannot honour,
   plus a write, acts outside what the user named. Say `--project` is
   unsupported and ask them to re-run without it, or without `--apply`.

   Without `--apply` the run is read-only, so say `--project` is unsupported and
   continue at the default label scope — a report the user did not quite ask for
   costs them nothing, and refusing it would throw away a free answer.

4. **Run the audit.** Dry-run by default; `--apply` repairs rows 1 and 4 and
   nothing else:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-reconcile.py" \
     --repo "<repo>" --label "<label1>" --label "<label2>" [--apply]
   ```

   If `$CLAUDE_PLUGIN_ROOT` is unset and the path doesn't resolve, Glob
   `**/handlers/assets/gh-issue-reconcile.py`.

   The script reads the 50 most recently **created** issues per state — `gh
   issue list` orders by creation date, not by close date, so a long-lived issue
   closed yesterday can sit outside the window and go unaudited by rows 3 and 4.
   If the
   operator asks for a wider window, add `--limit <N>` to the invocation above —
   it is a flag on this script, not on `/reconcile-tasks`, so it never arrives
   as a command argument. Mind the cost: row 3 spends one API call per
   **closed** issue in the window, so the limit is what bounds the run — unless
   `status:4_needs_review` is absent from the repo, in which case row 3 is void,
   skips those reads entirely, and the run costs three base `gh` invocations —
   one `gh label list` and one `gh issue list` per state, before any row-1 or
   row-4 repair under `--apply` adds writes of its own. Row 4 costs nothing to
   detect either way: it reads the labels already on the closed `gh issue list`
   payload. The script makes that `gh label list`
   before any per-issue work to decide the row's fate, and its report opens with
   the repo's provisioning gap and the `gh-label-sync.py` command that closes it.

   Row 1's repair goes through `gh-issue-state.py` — validate, then one full-set
   PATCH — so it carries `follow-up` and every other unmanaged label forward
   rather than deleting them. It does purge a label **inside** the four managed
   namespaces that `labels.yml` does not define (`prio:urgent`, invented by
   hand), which is the point of validate-then-replace — and it names each one it
   purged, because a deletion nobody reports is indistinguishable from a label
   that was never there. If the repaired set would still be illegal (row 1
   drift on an issue that is _also_ missing its `auto:` rung), the script
   **refuses that issue** and reports why. That is row 2's ban holding: it will
   not invent the missing rung to make its own write legal.

5. **Report.** The script's own output is the report — a scope line, then one
   section per row with its findings and, for rows 1 and 4, whether each was
   repaired or refused. A dry run ends with an explicit "nothing changed (dry-run)".
   Fold nothing else in; unlike the Linear flow this file delegates to no other
   command.

## What this handler does NOT do

- **It never closes or reopens an issue.** Row 3 flags; the decision to reopen a
  wrongly-closed issue is the user's, and `gh-issue-state.py --reopen` is how it
  is carried out. Row 4 writes to a **closed** issue, and that is still true of
  it: its PATCH carries labels and no `state`, so the issue stays closed.
- **It never assigns a rung to an issue that has none.** That is row 2, and it
  is a refusal, not a gap.
- **It does not reconcile an issue against its PR.** That is
  `gh-issue-pr-sync.py`, which runs from
  `.github/workflows/gh-issue-pr-sync.yml` on every PR event rather than on a
  sweep.
- **It has no unattended channel yet.** The script shells out to `gh`, which a
  cloud routine does not have. A GitHub Actions runner does — see the
  `permissions: issues: write` note in `gh-issue-pr-sync.py` — so scheduling
  this in a workflow is possible, but no workflow ships one.
