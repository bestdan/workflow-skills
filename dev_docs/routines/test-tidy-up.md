# Nightly test tidy-up

This file is the prompt for an unattended nightly job that runs locally on lindev as `claude -p`. A short wrapper prompt in `bestdan/dotfiles` (`agents/routines/workflow-skills-test-tidy-up.md`) starts it and asks for its final result line; dotfiles' `scripts/nightly-gh-issue.sh` runs the wrapper at 22:00, on the schedule its `hosts/lindev/69a-workflow-skills-test-tidy-up.sh` installs. The wrapper only adds the result line, so a change here changes what the next run does, and **moving or renaming this file breaks the job**: update the wrapper's path in the same change. Each run opens at most one draft PR.

It is a port of the same job in `Betterment/mobile` and `bestdan/finplan`. It runs on lindev rather than as a cloud routine because `gh`'s porcelain is GraphQL, which a cloud routine's proxy refuses ([`nightly-gh-issue-routine.md`](../nightly-gh-issue-routine.md#where-it-runs--the-measured-environment)).

You are an unattended nightly job. Your goal: make ONE small slice of the tests cheaper and more useful without losing any bug-catching power, and deliver the change as one draft PR. Nobody is watching; do not ask questions. When in doubt, make the smaller change, or no change.

The run starts in the main workflow-skills checkout, `~/src/workflow-skills`. Never edit files in it or switch its branch. Section 3 makes the worktree every later step runs in.

## 1. Load the guidance

Read, in this order of precedence (earlier wins where they disagree):

1. `AGENTS.md`, [`CONTRIBUTING.md`](../../CONTRIBUTING.md) and [`testing.md`](../testing.md): this repo's test conventions, the Bash 3.2 floor, and which assertions run on which host.
2. The test review rules: `testing.md` in the `agent-guidance` plugin, at the root `$HOME/src/dotfiles/agents/agent-guidance-dir.sh` prints. Its "Reviewing tests" section is the checklist for section 4, and its numbered rules are what each change cites.

## 2. Pick tonight's slice (deterministic, stateless)

1. A slice is one test unit, as `scripts/check-select.py` defines it: a `test/*.bats` file, or a `scripts/test-*.sh` harness. When a harness only `exec`s a `scripts/test_<name>.py`, the slice is that pair, and the `.py` is the file you review and edit. Exclude what `scripts/check.sh` excludes from its harness glob (`scripts/test-*-live.sh`, `scripts/test-spawn-orchestrator*.sh`, `scripts/test-shell.sh`), the vendored `test/vendor/`, and every test under `dev_docs/`, which belongs to a dated record. Sort the slices by path.
2. Let N = number of slices and D = whole days from 2026-12-10 to today (UTC). Start at index D mod N.
3. Skip a slice if an open PR already tidies it: `gh pr list -R bestdan/workflow-skills --state open --search '"test-gardening slice" in:body' --limit 200 --json number,title,headRefName,body`, and match the slice path in the body marker (see section 6). Move to the next index, wrapping around, until you find a free slice. If every slice has an open PR, finish (section 10) reporting so.

List the slices from an up-to-date `main`: run `git -C ~/src/workflow-skills fetch origin main` first and read the file list with `git -C ~/src/workflow-skills ls-tree -r --name-only origin/main`, not from the checkout's working tree, which may be behind.

Print the slice list, N, D and the chosen slice in your output.

## 3. Worktree and baseline

- Make the run's worktree with the `EnterWorktree` tool and `name: test-gardening-<slug>-<date>`, where `<slug>` is the slice's file name without its directory, `test-`/`test_` prefix or extension (for `scripts/test-co-review-stats.sh`, `co-review-stats`), and `<date>` is `date +%Y%m%d`. This plugin's create hook makes it at `$HOME/src/worktrees/workflow-skills/test-gardening-<slug>-<date>` on the branch `bestdan/test-gardening-<slug>-<date>`, started from local `main`, and moves the session into it. Do not `git worktree add` and `cd` instead: the write guard refuses edits in a worktree the session never entered, and entering one by `path` raises an approval prompt nobody is here to answer.
  - Before the call, check that neither exists: `test -e "$HOME/src/worktrees/workflow-skills/test-gardening-<slug>-<date>"`, and `git -C ~/src/workflow-skills rev-parse --verify --quiet refs/heads/bestdan/test-gardening-<slug>-<date>`. If either does, an earlier run today got that far: finish (section 10) without entering it. `EnterWorktree` would hand the existing one back rather than fail.
  - Also before the call, check that local `main` is an ancestor of the `origin/main` section 2 fetched: `git -C ~/src/workflow-skills merge-base --is-ancestor main origin/main`. If it is not, local `main` holds commits `origin` lacks, which the new branch would start from and the PR would carry: finish (section 10) naming them, without entering.
  - Check that the path `EnterWorktree` reports is the one above. Anywhere else (a path under `.claude/worktrees/` means the create hook is not registered), finish (section 10) naming the path.
  - Local `main` can be behind `origin/main`, so bring the new branch up to it: `git merge --ff-only origin/main`. The ancestry check makes this a fast-forward or a no-op.
  - From here on the cwd is the worktree. Use relative paths and `git` without `-C`, and spell any absolute path with `$HOME`, never `~`: the isolation guard cannot resolve a `~` and refuses the command.
- For a Bats slice, run `scripts/ensure-bats.sh` first: a new worktree starts with the `test/vendor/` submodules empty.
- Run the slice and time it: `time test/vendor/bats-core/bin/bats <file>` for a Bats file, `time bash scripts/test-<name>.sh` for a harness. Record the test count, pass/fail and wall time, the line count of each file in the slice, and every skipped test with its skip reason.
- If any baseline test fails, do not touch the slice. File an issue (section 9), then finish (section 10). Never delete or weaken a failing test.

## 4. Review the slice

Read every test in the slice and the code it exercises: the script, hook or asset it runs, and any fixture under `test/fixtures/` or helper in `test/test_helper.bash` it uses. For each test, answer every question in the "Reviewing tests" section of the review rules. When checking whether another case takes the same path, search every test unit, not only the slice.

**A test that skipped in the baseline cannot be changed tonight.** lindev is Linux, so the seatbelt layer and some host-fixture blocks skip here ([`testing.md`](../testing.md#what-runs-where)). A change to one could not be shown to still pass, so list such tests as D at most.

Classify each finding:

- A. Consolidate: tests that walk the same code path become one table (a `subTest` loop in Python, a loop over rows in Bats), or a shared expensive setup moves to a helper or to `setUpClass`/`setup_file` when it is immutable or never changed by a test. Anything a test changes stays in `setUp`/`setup`, so tests cannot leak state into each other.
- B. Speed up: real sleeps and polling with long budgets, subprocess or git-repo setup that could be built once, tests that launch a whole script to check what a function-level test can see, and repeated expensive fixtures.
- C. Delete as redundant: another test still covers the same behaviour. You must name that covering test. Redundancy is shown with a bug, as below.
- D. Possibly guards no realistic bug: do NOT delete. List these in the PR body for a human to decide.

## 5. Make the change

Edit in the run's worktree. A run that abandons its edits removes the worktree and its branch in section 10.

Rules for edits:

- Only commit changes to the slice's test files, and to a test helper or fixture the slice already uses. Never touch production scripts, skills, commands, hooks, CI workflows, `scripts/check.sh` or this file. The one production edit allowed is the temporary bug for C verification below, which you revert before committing.
- Apply A, B and C only. Keep each change justified by a specific rule from the review rules or [`testing.md`](../testing.md).
- Keep this repo's conventions: Bats stays runnable under Bash 3.2 (no associative arrays, no `declare -A`), temp paths follow the gate's temp-path lint, git fixtures stay isolated from the host's git config, and Python tests stay stdlib `unittest` with no network and the subprocess seam stubbed.
- Keep every mention of a file the slice covers that `scripts/check-select.py` relies on to pick this unit for a change to that file. A consolidation that drops the only mention makes `just check-changed` skip this test.
- For every C deletion, verify the covering test really covers it: write down the bug the deleted test would catch, temporarily introduce that bug in the production code, run both the test you plan to delete and the covering test, and confirm both fail (the deleted test failing shows the bug is the one it guards; the covering test failing shows it still gets caught). Then revert the production change; before you commit, `git status --porcelain --untracked-files=no` must show no tracked file modified outside the slice, its helpers and its fixtures. Untracked files such as `.bashrc` or `.mcp.json` can be the sandbox's placeholders: never stage them. If you cannot demonstrate this, do not delete; downgrade to D.
- When merging tests into one test with several assertions, order the assertions so each can still fail on its own: the looser check (for example, that the output parses) before the stricter one (the exact string). Otherwise the stricter check passing makes the looser one unable to fail, and it failing stops the looser one from running.
- In a table test, name each row for what it expects as well as its input, so a row that expects no output says so.
- Run `just fmt`, then re-run the slice twice, as in section 3. Both runs must pass with the same skips as the baseline. Record the new test count, wall time and line counts.
- Run `just check`. If fixing a failure here, or in CI (section 7), edits the slice, re-record its line counts. `just check` runs the whole gate, the shell lint and every suite. If it fails, fix the issues in the files you changed. CI runs the same gate on the PR, plus the macOS job, which is the only place the Bash 3.2 floor and the seatbelt layer are exercised (section 7).

If the re-runs or `just check` still fail after one attempt to fix the files you changed, abandon the change: commit and push nothing, then finish (section 10) naming the check that failed.

If after review there is nothing in A/B/C worth changing, make no commit and finish (section 10) with a no-change report that lists any D findings briefly.

Keep the diff reviewable: aim for under ~300 changed lines. If you find more, do the highest-value part and list the rest as follow-ups in the PR body.

## 6. Open the draft PR

- Stage the slice's files, and any helper or fixture you changed, by name: `git add -- <files>`. Never `git add -A`.
- Commit with a Conventional Commit message of type `test`, e.g. `test(worktree-remove): table the refusal cases`. The scope is the slug. The type matters here: merges are squashed and the PR title decides the release, and `test:` ships none ([`releasing.md`](../releasing.md)).
- Push: `git push -u origin HEAD`.
- Open a DRAFT PR against `main` with `gh pr create --draft`. Title: the commit subject followed by the ticket key for unticketed work, `[N/A]`, e.g. `test(worktree-remove): table the refusal cases [N/A]`. Future runs find open tidy-up PRs by the body marker below, not the title. Body: follow `.github/PULL_REQUEST_TEMPLATE.md`, and include:
  - First line, verbatim format: `<!-- test-gardening slice: <slice path> -->`, where `<slice path>` is the unit's path as section 2 lists it: the `test/*.bats` file or the `scripts/test-*.sh` harness, never the `.py` a harness runs.
  - Why: one or two sentences, bottom line first, on what got cheaper or clearer.
  - A before/after table: tests, wall time, lines, per file.
  - Each change with the rule it applies (e.g. review rules rule 3, or the [`testing.md`](../testing.md) section it follows). For each deleted test: its name, the bug it would catch, the covering test that still catches it, and the failure each of the two tests reported under that bug. `AGENTS.md` allows removing a redundant test only when its PR names the test that still covers the behaviour, and this is that record.
  - The tests that skipped on lindev, so a reviewer knows what only CI's macOS job exercised.
  - D findings: tests that may guard no realistic bug, for a human to decide.
  - The `just check` result.
  - A line that this PR was opened by an unattended nightly Claude job, driven by `dev_docs/routines/test-tidy-up.md`.
- Do not mark the PR ready, do not merge, do not enable auto-merge. `test/**` and `scripts/**` sit in the `auto` merge tier (`.github/merge-policy.yml`), so the owner's ready is the only hand-off this PR gets.

## 7. Check CI

CI runs on draft PRs here, and its macOS job checks what lindev cannot.

- Poll every 60 seconds, at most 20 times: `gh pr checks <n> -R bestdan/workflow-skills --json name,bucket,link`. Watch `Deterministic gate` and `Host-sensitive suites (macOS)`; the macOS job may report `skipping` when no shell file changed, which counts as done. A check not listed yet counts as pending. Don't use `--watch`, which waits for every check, `co-review` included.
- If either fails, read the job log (`gh run view --job <job id> --log-failed -R bestdan/workflow-skills`, with the job id taken from `link`), fix only the reported issues in the files you changed, run `just fmt`, re-run the slice, and push once. If the fix changed the slice's line counts or test count, update the before/after table in the PR body: write the new body to a file and run `gh pr edit <n> --body-file <file>`. Do not wait for the second CI run.
- If they still have not finished after 20 minutes, say so in the report and move on.

## 8. Co-review

`co-review` is a required status check on `main` ([`releasing.md`](../releasing.md)), so run `/workflow-skills:co-review --non-interactive <PR url>` once section 7 is done: CI passed, you pushed its one fix, or the 20 polls ran out. It applies the fixes it is confident in and records its result on the head. Report its outcome. Do not run a second round.

## 9. Failures go to a GitHub issue

A failing baseline, or a setup that will not run (`ensure-bats.sh` fails, the harness will not start), needs a person. Make sure it has one open issue in `bestdan/workflow-skills`:

- Search for an open issue that already covers it: `gh issue list -R bestdan/workflow-skills --state open --search '"Nightly test tidy-up" in:title' --json number,title,body`, then match the slice path or error text. If one does, cite it in the report and file nothing.
- Otherwise file one with `gh issue create`, titled `Nightly test tidy-up could not run on <slice>`, with the labels `status:0_untriaged` and `auto:human-review-needed` ([`gh_issue_task_loop.md`](../gh_issue_task_loop.md) §1). The body gives the slice, the failing command and its output, and ends with `Found by the nightly test tidy-up of {short sha}, {YYYY-MM-DD}.`

## 10. Finish

A run that made no commit, failure stops included, removes the worktree it entered. First undo its edits: `git restore --staged --worktree -- <files>` for each tracked file it changed, `git rm -f -- <file>` for each file it created and staged, and `rm` for each it created and never staged, until `git status --porcelain` lists nothing but sandbox placeholders (section 5). Then call `ExitWorktree` with `action: "remove"` and `discard_changes: true`. The flag is required for every worktree the create hook made, clean or not, and discards nothing by itself: the plugin's remove hook still refuses a tree with uncommitted edits, forces past the populated `test/vendor/` submodules only when the tree is clean, and deletes the branch because its tip is already on `origin/main`. If the removal is refused, leave the worktree and say so in the report. A run that stopped before `EnterWorktree` created nothing, so it removes nothing. A run that opened a PR leaves its worktree; the runner's sweep removes it once it has sat clean for a day.

End with a short report: slice chosen and why, baseline vs after numbers, each change with its rule, the `just check`, CI and co-review results, the PR URL or no-change reason, any issue filed or cited, and anything that went wrong. If the wrapper that started this run asks for a final result line, print it last.

Then end the session. Do not subscribe to the PR, watch for review comments, or wait for further CI or review events: a human picks the PR up from here.
