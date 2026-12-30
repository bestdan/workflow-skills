# Testing

What the suites are, and — the part that surprises people — **which of them
actually run on a given host**. The gate does not execute the same set of
assertions everywhere: on the same commit, CI's macOS and Linux jobs report
different pass and skip counts, and some assertions never run at all on Linux.
Counts are not comparable across hosts, and CI runs both because neither is
enough on its own.

Read this when you're interpreting a skip, wondering why CI was green and your
laptop wasn't, or adding a test that depends on the host. The dev loop and the
gate are in [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## The suites

| Suite                                | Shape                            |
| ------------------------------------ | -------------------------------- |
| `test/*.bats`                        | Bats, one file per subject       |
| `scripts/test-spawn-orchestrator.sh` | Hand-rolled asserts, single file |
| `scripts/test-*.sh` (the rest)       | Hand-rolled, per-subject         |

Sizes change with most PRs, so this table gives none. To count the Bats cases
per file, run `rg -c '^@test' test/*.bats`.

`scripts/test-shell.sh` runs the Bats files and the orchestrator suite;
`scripts/check.sh` runs everything. The `test/*.bats` files are ordinary tracked
sources — it is the Bats **runner and helper libraries** (`bats-core`,
`bats-assert`, `bats-file`, `bats-support`) that live in git submodules under
`test/vendor/`. A fresh `git worktree add` starts those submodules unpopulated;
`scripts/ensure-bats.sh` recovers that automatically.

## What runs where

Draft PRs defer CI until marked ready: a draft's checks show as skipped, which
means they have not run, not that they passed. New pushes supersede earlier runs
on the same PR. `main` requires `Deterministic gate`, `Host-sensitive suites
(macOS)` and `co-review`, but GitHub counts a skipped check as passed, so wait
for CI to run on the latest revision before merging.

**CI covers two hosts** (`.github/workflows/ci.yml`):

| Job                               | Runner          | Entrypoint                                                                    |
| --------------------------------- | --------------- | ----------------------------------------------------------------------------- |
| `Gate, all but the split harness` | `ubuntu-latest` | `scripts/check.sh --except <harness>`                                         |
| `Gate, split harness`             | `ubuntu-latest` | `scripts/check.sh --only <harness>`                                           |
| `Deterministic gate`              | `ubuntu-latest` | `scripts/ci-gate-verdict.sh`: both jobs above passed and cover the whole gate |
| `Host-sensitive suites (macOS)`   | `macos-latest`  | `scripts/test-shell.sh`, `SO_TEST_REQUIRE_SEATBELT=1`                         |

The first three are one full gate, split so the slowest harness has its own
runner ([why, and what keeps the halves honest](gate-performance.md#two-runners-in-ci)).

The macOS job is skipped on a PR whose diff `test-shell.sh` cannot reach: a
`Classify changed files` job runs `scripts/ci-docs-only.sh` first, and only
when every changed file is on its allowlist (`dev_docs/` and the
`scripts/task-dashboard/` tree, no shell files) does it report
`shell_free=true`. The script's header says what a path must satisfy to join
that list. The job always runs on a push to `main`, and on any ready PR the
classifier cannot positively call shell-free.

Every job that runs tests carries `timeout-minutes`, so a hung check fails the
run instead of holding it for GitHub's six-hour default. On SIGINT or SIGTERM,
`check.sh` names every check still running and prints its output so far. The
runner signals only the step's own process, not its children, so the gate steps
`exec` `check.sh` to make it that process.

The macOS job runs the host-dependent layer only — the Bats files and the
orchestrator suite. Everything else in `check.sh` (dprint, `validate.py`,
typecheck, the python suites) is host-independent, so running it twice would buy
nothing but a toolchain install.

That job exists because the seatbelt behavioral layer is macOS-only: on
`ubuntu-latest` it reports `14 skipped` on every run. The macOS job runs it
under the strict flag, so green means zero seatbelt assertions were skipped.

| Assertion group                            | macOS (usable seatbelt) | macOS (nested sandbox)  | Linux             |
| ------------------------------------------ | ----------------------- | ----------------------- | ----------------- |
| Seatbelt behavioral (33 skip sites)        | **runs**                | ≥14 skipped             | ≥14 skipped       |
| `confinement smoke rejects non-macOS`      | skipped                 | skipped                 | **runs**          |
| `zip`/`unzip` round-trips (3)              | runs if installed       | runs if installed       | runs if installed |
| Host-fixture blocks (13: `plutil`, git, …) | runs if fixture present | runs if fixture present | several skip      |
| Everything else                            | runs                    | runs                    | runs              |

Both CI jobs are columns in that table — the ubuntu one is "Linux", the macOS one
is "macOS (usable seatbelt)", confirmed by probe rather than assumed (see
[Forcing full coverage](#forcing-full-coverage)).

Three consequences:

- **Linux is not a subset of macOS coverage.** One test runs _only_ where
  `sandbox-exec` is absent (below), so full coverage is the union of at least
  two hosts.
- **Never compare counts or timings across platforms**, including CI's two
  jobs: they execute different assertion sets.
- **A skipped assertion on your laptop may still be covered.** The macOS job
  runs the seatbelt layer on the PR.

## The Bash 3.2 floor is checked by the macOS job, and nowhere else

`AGENTS.md` requires shell here to run under Bash 3.2 — no associative arrays, no
`declare -A`. The ubuntu job runs Bash 5, so the macOS job is the only place that
requirement meets an interpreter that can enforce it.

It does so by name rather than by luck. The job invokes
`/bin/bash scripts/test-shell.sh` — but naming the interpreter once is not
enough, because **every bare `bash` below that point re-resolves through
`PATH`** and silently discards the pin. So it is carried down by hand, at each
hop, as `"$BASH"` (a shell's own path, so it propagates without an export):

```
/bin/bash → test-shell.sh → test-spawn-orchestrator.sh → its parts
```

A dropped hop is invisible: the pin still _looks_ applied while the assertions
run on something else. So the chain is checked rather than trusted.
`SO_TEST_REQUIRE_BASH3=1`, set beside
`SO_TEST_REQUIRE_SEATBELT` on the macOS job, makes `test-shell.sh` and the
shared part prelude assert `BASH_VERSINFO[0]` is 3 and fail loudly if it isn't.
Because the assertion lives in the prelude, it covers parts that don't exist
yet — add one with a bare `bash` and the job tells you.

It's opt-in because the floor is a property of that job, not of a
contributor's laptop: a Linux developer's Bash 5 must not fail the suite.

The pin only reaches what this job invokes: anything that resolves an interpreter
through `PATH` on its own — bats spawning the `#!/usr/bin/env bash` scripts a
`.bats` file exercises, most obviously — is still riding the image's ordering.

The other silent failure is Apple shipping a newer `/bin/bash`, which would
leave the pin aimed at something that is no longer the floor. The suite
assertions can't see that — to them a 5.x interpreter looks the same whether the
pin broke or the pin's target moved — so a separate CI guard step checks
`/bin/bash` itself and fails with an explicit message. Two checks, two
questions: the guard asks _is `/bin/bash` still the floor_, the suites ask _did
the floor reach me_.

None of this catches a bash-ism in code no test executes — execution only
checks the lines a test reaches. That is what the construct grep in
[`scripts/lint-shell.sh`](../scripts/lint-shell.sh) is for: it bans
`declare -A` (in any option-word spelling — `declare -Ar`, `local -r -A`),
`mapfile`/`readarray`, `coproc`, `${var,,}`/`${var^^}`, `&>>`, `|&`, and both
`;&` and `;;&` by pattern, over every line of every shell file, on the ubuntu
job, with no dependence on any host's `PATH`.

The two halves fail in opposite directions, which is why both exist. Execution
is exact but partial: it catches semantics a pattern can't see (empty-array
`"${arr[@]}"` under `set -u` before 4.4) and only where a test runs. The grep
is total but approximate: every line, but only the constructs someone thought
to list, and only where they are written literally. **A green lint is not a
portability proof.**

Two things to know before editing it. Prose _about_ a banned construct doesn't
fail the lint — matches are re-tested against a comment-stripped copy of the
line — and a line whose **trailing comment** is `# bash4-lint: allow` is skipped
outright. The pattern table is its own first user, since a table of patterns for
banned constructs necessarily contains those constructs. Use the marker for text
that mentions a construct, never to keep one.

The marker is anchored to end-of-line so a line that merely _discussed_ the
marker cannot hide a real violation sharing that line. The `-H` on the `grep`
keeps the awk pass's `file:line:code` fields aligned on a single-file scan (the
common case under `--fast`); without it a violation becomes a silent pass.

Both are pinned by `test/lint-bash4.bats`, which is why the check lives in its
own `scripts/lint-bash4.sh` taking **files as arguments**: a check that finds
its own inputs can only be tested by planting a fixture in the repo working
tree. If you extend the pattern table, add the case there; the suite runs the
real script over fixtures in a temp dir, and its last test runs it over this
repo's own shell files.

And don't mistake the neighbouring `bash -n` for this check: it parses with
whatever bash runs the lint, which on the ubuntu job is Bash 5, and Bash 5
accepts every construct listed above. It rejects them only on a developer's
Mac — the machines that need the check least.

## The seatbelt probe has three states, not two

`scripts/test-spawn-orchestrator.sh` sets `SEATBELT_OK` by _using_
`sandbox-exec`, not by looking for it:

```sh
SEATBELT_OK=0
if command -v sandbox-exec >/dev/null 2>&1; then
  printf '(version 1)\n(allow default)\n' >"$BASE/seatbelt-probe.sb"
  if sandbox-exec -f "$BASE/seatbelt-probe.sb" /usr/bin/true >/dev/null 2>&1; then
    SEATBELT_OK=1
  fi
fi
```

Presence of the binary does not prove it can apply a profile. Inside a **nested
sandbox** — this suite run under `sandbox-exec`, or under an agent harness that
already sandboxes it — `sandbox_apply` is refused with `Operation not
permitted` before the profile's own rules are ever consulted.

That distinction is load-bearing, because gating on presence alone fails in two
directions at once:

- assertions that need a profile to **succeed** fail outright; and, worse,
- assertions written as _"if `sandbox-exec` denies X, ok"_ **pass for entirely
  the wrong reason** — a refused `sandbox_apply` _is_ a denial, so the assert
  reports ok on evidence it never gathered.

The second is a false pass, which is why the probe exists: it converts both
failure modes into a loud skip. So a skip here means "this did not run", never
"this was checked and was fine".

Two of the three states are skips, and they report distinguishable messages (the
third simply runs the assertions, so it announces nothing):

```
sandbox-exec present but cannot apply a profile here, nested sandbox
sandbox-exec not available on this host, non-macOS
```

Both are skips, and both leave `SEATBELT_OK=0`, so the layer is equally
unexercised either way. Only the reason differs — read the reason, not the
count.

## The inverted test

`test/utilities.bats` → `confinement smoke rejects non-macOS environments`:

```sh
command -v sandbox-exec >/dev/null && skip "requires a host without sandbox-exec"
```

This is the one assertion that skips **on macOS** and runs **on Linux**. It
exists to prove the confinement guard rejects a host it cannot protect, which
can only be observed where `sandbox-exec` genuinely is missing. Don't "fix" it
to run everywhere — stubbing `sandbox-exec` to make it run on a Mac would test
the stub, not the guard. (`test/smoke-confinement.bats` deliberately _does_
stub it, for a different assertion where the guard exits long before
`sandbox-exec` is reached.)

## Counted skips vs. bare-echo skips

The orchestrator suite distinguishes two kinds, and the distinction is
deliberate:

- **Counted** — `skipped "..."` (33 call sites) increments `skip`. This counter
  means exactly one thing: _seatbelt-behavioral assertions that did not run_.
  Not all 33 fire in a given run — several sit inside blocks with further
  conditions — but `SEATBELT_OK=0` forces at least 14, which is why an
  unseatbelted host reports `14 skipped` rather than `33`.
- **Bare echo** — `echo "skip - ..."` (13 sites: `plutil` ×2, seven git-absent
  blocks, and one each for Homebrew Cellar, `python3`, `shasum`, and
  `ps -o lstart`) does **not** increment it.

Keep new skips on the correct side. Folding a host-fixture skip into the counter
would break `SO_TEST_REQUIRE_SEATBELT` on a Mac whose seatbelt coverage is in
fact complete: the Homebrew Cellar check, for instance, skips whenever
`/opt/homebrew/Cellar` is absent, which says nothing at all about whether the
seatbelt layer ran.

(The suite's comment says the _git_-absent skips fire on every Linux runner.
They don't: each is guarded by `command -v git`, and `ubuntu-latest` ships git.)

## Forcing full coverage

```sh
SO_TEST_REQUIRE_SEATBELT=1 scripts/test-spawn-orchestrator.sh
```

Fails the run if **any** seatbelt assertion was skipped. A zero skip count is
the only thing that means full **seatbelt** coverage — it says nothing about the
host-fixture or inverted-test skips above. **CI sets this** on the macOS job,
where `macos-latest` can apply a profile. Run it by hand on a macOS host,
outside any nesting sandbox, when you have changed confinement/seatbelt
behavior and want the layer exercised before pushing.

Before you debug a red macOS job: the flag gates on the skip **count**, and a
few counted sites sit inside blocks that also need a host fixture (`launchctl`,
`plutil`, a distinct fixture binary). A runner image that drops one fails this
job for a reason unrelated to seatbelt, so read the skip reasons before
assuming a regression.

Without the flag the suite still announces the gap on exit rather than burying
it:

```
NOTE: 14 seatbelt-behavioral tests were SKIPPED — sandbox-exec cannot apply a
      profile here (nested sandbox). Run this suite unsandboxed for full coverage.
```

## Tests that measure themselves against the wall clock

A separate hazard, but it lands here because it presents as platform variance:
a handful of assertions bound their **success** path by elapsed time, so they
flip under CPU contention rather than because anything broke.

The symptom is a failure that reproduces under `scripts/check.sh` and never in
isolation — in `test/await-pr-review.bats`, `AWAIT_REVIEW: timeout` with `gh`
called once. That suite now uses `LAND_TIMEOUT`, a hang bound rather than a
duration; its timeout-asserting cases keep a small budget, since delay can only
slow those, never fake a pass.

The rule that generalizes: **a test's success path must never have to win a race
against the clock.** That is not the same as banning timeouts on success paths —
`LAND_TIMEOUT=60` is one, and it is correct. The distinction is what the number
means. A deadline that a healthy run misses by three orders of magnitude is a
_hang backstop_: it bounds how long a broken script can wedge the suite, and no
amount of load reaches it. A deadline a loaded machine can plausibly exhaust is a
_duration expectation_, and it makes the test a coin flip.

So: keep success-path budgets far above any plausible runtime, and keep them
bounded so a genuine regression fails rather than hangs. Reserve _small_ budgets
for assertions whose expected outcome is itself a timeout.

Where the code under test reads time only through `date` and `sleep`, better
still remove the dependence entirely: `test/claude-auto-resume.bats` stubs both
with a file-backed fake clock (`install_fake_clock`), so its waits end at once
instead of racing a real one. That does not reach bash's `SECONDS`, a real
`timeout` around a child process, or a deadline inside another binary.

Before adding concurrency anywhere in the gate, grep for `sleep`, `SECONDS`,
`--timeout`, and polling loops in the suites it touches, and read
[`gate-performance.md`](gate-performance.md).

Temporary probe line.
