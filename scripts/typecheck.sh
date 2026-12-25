#!/usr/bin/env bash
# Static type gate for this repo's Python.
#
# Runs from scripts/check.sh, so CI and `just check` cannot drift. mypy is
# fetched by `uvx` at a pinned version rather than added to mise.toml: uv is
# already installed by both CI (.github/workflows/ci.yml) and the uv-run
# shebangs on scripts/validate.py and scripts/plan-graph.py, and mise has no
# first-party mypy backend, so uvx is the one route that adds no new
# installer. The version is pinned for the same reason mise.toml pins dprint:
# a type checker whose diagnostics move between releases turns a green gate
# red on a day nobody touched the code.
#
# FIVE TIERS, split by WHO RUNS THE FILE — a file's tier follows the interpreter
# it must survive, not the directory it sits in. Two files under scripts/ are
# consumer code; see the comments on the arrays below.
#
#   strict    scripts/research-spike.py — annotated end to end, so --strict
#             costs nothing to hold.
#   consumer  Executed as bare `python3` on someone else's machine. Pinned to
#             --python-version 3.9; that pin is the point.
#   dev       Only this repo's contributors and CI run these. Pinned to 3.11
#             rather than left to whatever interpreter uvx resolved.
#   uv-runtime  scripts/task-dashboard/*.py — runtime code run on the user's
#             machine through `uv run --no-project --python ">=3.11"`, so the
#             floor is 3.11, not the 3.9 macOS ships; uv may run a newer
#             interpreter, and the tier checks against the floor. Distinct
#             from `dev`, which only contributors and CI run. A tier of its own
#             was chosen over widening `dev`: the executor differs, and a later
#             change to either floor should not have to untangle the two.
#   tests     scripts/test_*.py, with --disable-error-code=attr-defined and
#             nothing else disabled — they stub seams on importlib-loaded
#             modules, which mypy sees only as ModuleType.
#
# Every tier but `strict` runs --check-untyped-defs. Without it mypy reads only
# signatures, and since almost nothing here annotates one it reads no function
# BODY at all — which is how the tier covering every consumer-executed file came
# to be checking nothing.
#
# All five tiers always run and the exit code is their OR, so one failing never
# hides another's findings. scripts/tier-coverage.py holds the arrays below to a
# partition of every .py file, EXCLUDED_FROM_TYPECHECK included.
#
# WHY mypy rather than pyright or `ty`, why the floor is 3.9, and what would
# legitimately change either answer — with the measurements behind each:
# dev_docs/decisions/2026-09-04-python-type-checking.md

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

# uvx installs the tool under ~/.local/share/uv/tools by default, which a
# command sandbox that grants the uv *cache* is not obliged to grant — and
# there the whole gate fails at this stage with "Could not create temporary
# file … Operation not permitted", a red gate for a reason unrelated to the
# code. Pointed at the cache dir instead, so one warm (network-permitting) run
# leaves every later sandboxed `just check` green. Set here rather than in CI
# config so the two cannot drift, which is the same reason this script exists.
export UV_TOOL_DIR="${UV_TOOL_DIR:-${UV_CACHE_DIR:-$HOME/.cache/uv}/tools}"

MYPY_VERSION="1.18.2"
# Stub-only package for the `import yaml` in the default-tier scripts. Without
# it mypy reports `import-untyped` on all three and checks none of their yaml
# usage. Pinned as tightly as mypy itself: stubs are an input to the analysis,
# so a floating stub release can change diagnostics and turn CI red with no
# repository change — the exact drift the pin above exists to stop.
STUBS="types-PyYAML==6.0.12.20260724"

STRICT_FILES=(scripts/research-spike.py)

# The consumer floor. These are executed as bare `python3` on OTHER people's
# machines, so the Python they may use is whatever those machines have — the
# oldest version this project intends to support. That was a claim in prose and
# nothing enforced it, which is exactly the drift this repo writes checks for.
# --python-version 3.9 enforces it: verified to reject `isinstance(v, int | str)`
# (legal 3.9 SYNTAX, TypeError at 3.9 RUNTIME) and `X | Y` annotations without
# `from __future__ import annotations`. Raise this number only by deciding to
# drop support, never to make a diagnostic go away.
# Membership is decided by WHO EXECUTES THE FILE, not by where it sits. Thirteen of
# these live under scripts/ and are still consumer code: server.py is launched
# as bare `python3` by skills/local-review/SKILL.md and README.md,
# coreview-rule-drift.py is invoked through ${CLAUDE_PLUGIN_ROOT} by
# skills/co-review/SKILL.md and commands/doctor.md, diff-anchor-check.py is
# invoked the same way by skills/co-review/SKILL.md step 12,
# coreview-reviewer-gate.py the same way by skills/co-review/SKILL.md step 5,
# with coreview_classify.py, its output classifier, which grade.py also loads,
# and grok-telemetry-gate.py, which that script runs for the grok gate,
# coreview-codex-access.py, which runs codex in a repo opted in to repo access,
# from the command line coreview-dispatch.py prints,
# co-review-record.py is the reviewer-ledger write /co-review invokes the
# same way, co-review-record-inputs.py, which builds that write's inputs and
# loads it, the same way, coreview-input-lock.py the same way by
# skills/co-review/SKILL.md and its agy/grok reviewer files,
# co-review-ledger-sync.py the same way by commands/co-review-stats.md and
# commands/doctor.md, co-review-stamp.py the same way by
# skills/co-review/references/stamping.md, co-review-status.py the same way by
# skills/co-review/references/status.md, co-review-carry.py the same way by
# the same file, co-review-route.py the same way by
# skills/co-review/references/routes.md, co-review-args.py the same way by
# skills/co-review/SKILL.md steps 1 and 4, co-review-trial.py, the
# repo-access trial's entry point, the same way by
# skills/co-review/SKILL.md and its references/repo-access-trial.md (with the
# launcher, grade.py, arms.py, accounting.py, driver.py and operations.py it
# loads),
# co-review-stats.py loads co-review-trial/analysis.py, the trial's
# statistics, co-review-trial/records.py, its per-pair records, and
# co-review-trial/waits.py, its wait replay, co-review-trial/costs.py, its
# cost outcomes, co-review-trial/sensitivity.py, its secondary outcomes
# and robustness checks, and co-review-trial/descriptive.py, its grader noise
# and overlap of high findings, the same way,
# co-review-trial-verify.py, its CLI verification harness, which the owner
# runs as bare python3 on each host, co-review-trial-race-check.py, its
# store race check, which the owner runs the same way,
# co-review-snapshot.py, the trial's frozen reviewed input, the same way by
# the trial driver,
# co-review-snapshot-reader.py, the only file tool a trial reviewer gets, by
# the trial launcher and, through the MCP config it writes, by codex,
# final-head-check.py, which loads co-review-evidence.py, the same way by
# skills/deliver-task/SKILL.md step 7,
# pr-complexity.py the same way by
# skills/co-review/references/complexity.md, coreview-reviewer-diff.py, which
# loads pr-complexity.py, the same way by skills/co-review/SKILL.md step 5,
# land-pr.py, the lander, which runs
# from the installed plugin, and merge-tier.py and co-review-evidence.py, which
# it loads from there, merge-audit.py, the weekly audit, and review-queue.py,
# the owner's queue, and revert-landing.py, which /revert-landing runs,
# all load land-pr.py the same way, tier-forecast.py,
# which /promote-tasks runs from the installed plugin and which loads
# merge-tier.py from there,
# and worktree-teardown-reminder.py, guard-foreign-worktree.py,
# guard-pinned-branch.py and guard-enter-by-path.py are run by the harness
# itself — hooks/hooks.json registers them on PostToolUse and PreToolUse, so
# they execute on every installed machine. bash_command.py is the parser the
# two Bash guards import, so it runs wherever they do.
CONSUMER_FILES=(
  commands/handlers/assets/*.py
  scripts/local-review/server.py
  scripts/coreview-rule-drift.py
  scripts/diff-anchor-check.py
  scripts/grok-telemetry-gate.py
  scripts/agy_roster.py
  scripts/coreview-reviewer-gate.py
  scripts/coreview_classify.py
  scripts/coreview-pr-guard.py
  scripts/co-review-record.py
  scripts/co_review_verdicts.py
  scripts/co-review-record-inputs.py
  scripts/co-review-names.py
  scripts/co-review-stamp.py
  scripts/co-review-evidence.py
  scripts/co-review-status.py
  scripts/co-review-carry.py
  scripts/final-head-check.py
  scripts/co-review-trial.py
  scripts/co-review-trial-verify.py
  scripts/co-review-trial-race-check.py
  scripts/co-review-trial/store.py
  scripts/co-review-trial/launcher.py
  scripts/co-review-trial/grade.py
  scripts/co-review-trial/arms.py
  scripts/co-review-trial/accounting.py
  scripts/co-review-trial/driver.py
  scripts/co-review-trial/operations.py
  scripts/co-review-trial/analysis.py
  scripts/co-review-trial/records.py
  scripts/co-review-trial/waits.py
  scripts/co-review-trial/costs.py
  scripts/co-review-trial/sensitivity.py
  scripts/co-review-trial/descriptive.py
  scripts/co-review-snapshot.py
  scripts/co-review-snapshot-reader.py
  scripts/co-review-route.py
  scripts/co-review-args.py
  scripts/agent_host.py
  scripts/agent_host_t3.py
  scripts/pr-complexity.py
  scripts/coreview-reviewer-diff.py
  scripts/merge-tier.py
  scripts/land-pr.py
  scripts/merge-audit.py
  scripts/review-queue.py
  scripts/revert-landing.py
  scripts/tier-forecast.py
  scripts/coreview-input-lock.py
  scripts/coreview-dispatch.py
  scripts/coreview-codex-access.py
  scripts/co-review-stats.py
  scripts/co-review-ledger-sync.py
  scripts/worktree-teardown-reminder.py
  scripts/guard-foreign-worktree.py
  scripts/guard-pinned-branch.py
  scripts/guard-enter-by-path.py
  scripts/session-state-hook.py
  scripts/bash_command.py
)
CONSUMER_PYTHON=3.9

# Dev-only: these run under the contributor's or CI's interpreter, never a
# consumer's, so they are pinned to the floor validate.py already declares in
# its uv script header (requires-python >=3.11). Pinned rather than left to
# default, which would follow whatever interpreter uvx happened to resolve and
# make diagnostics differ between a laptop and CI.
DEV_FILES=(
  evals/ablation/ablate.py
  evals/ablation/co-review-slim/check_probes.py
  scripts/build-copilot-instructions.py
  scripts/bump-version.py
  scripts/check-cache.py
  scripts/check-prose-refs.py
  scripts/check-select.py
  scripts/check-timings.py
  scripts/eval-triage.py
  scripts/plan-graph.py
  scripts/task-scan.py
  scripts/tier-coverage.py
  scripts/validate.py
)
DEV_PYTHON=3.11

# Runtime code that ships to users but runs under uv's >=3.11, not bare python3.
# See the uv-runtime entry in the header. Pinned to the floor the run command
# accepts, so code that passes is valid on the oldest interpreter a user can get.
UV_RUNTIME_FILES=(scripts/task-dashboard/*.py)
UV_RUNTIME_PYTHON=3.11

# Globbed rather than listed: a new scripts/test_*.py is covered the day it
# lands. Being absent from a hand-maintained list is precisely why none of these
# files was checked at all until recently.
TEST_FILES=(scripts/test_*.py)

# Deliberately unchecked. Not a suppression list — scripts/tier-coverage.py
# requires the arrays above plus this one to account for every tracked .py file,
# so anything here is a visible decision rather than an omission.
#
# skills/analysis-pipeline/example/*.py: teaching examples shipped inside a
# skill, not entrypoints. The one diagnostic there (a `min(key=...)` overload)
# would be silenced by making the example worse at the job it exists for.
#
# dev_docs/{research,decisions}/*/references/*.py: a record's own artifacts. The
# dev_docs layout puts a probe script in the record that cites it precisely so
# nobody has to keep it working, and typechecking it would be keeping it working
# — a mypy release would turn a green gate red over evidence frozen months
# earlier. They are run by path when someone reproduces a record, and they break
# then or not at all. Both directories hold records under that one layout rule,
# and a record bundle is legal in either, so the reason covers both.
# shellcheck disable=SC2034  # read by scripts/tier-coverage.py, which parses
# this file's arrays as text; bash itself never expands this one.
EXCLUDED_FROM_TYPECHECK=(
  skills/analysis-pipeline/example/*.py
  dev_docs/research/*/references/*.py
  dev_docs/decisions/*/references/*.py
)

rc=0

# Before any mypy run: a tier list that has drifted from the tracked files makes
# every result below an answer to the wrong question.
echo "→ tier coverage"
python3 "$ROOT/scripts/tier-coverage.py" || rc=1

echo "→ mypy --strict (py${DEV_PYTHON}): ${STRICT_FILES[*]}"
uvx --with "$STUBS" "mypy@${MYPY_VERSION}" --strict \
  --python-version "$DEV_PYTHON" "${STRICT_FILES[@]}" || rc=1

echo "→ mypy --check-untyped-defs (py${CONSUMER_PYTHON}, consumer floor): ${CONSUMER_FILES[*]}"
uvx --with "$STUBS" "mypy@${MYPY_VERSION}" --check-untyped-defs \
  --python-version "$CONSUMER_PYTHON" "${CONSUMER_FILES[@]}" || rc=1

echo "→ mypy --check-untyped-defs (py${DEV_PYTHON}): ${DEV_FILES[*]}"
uvx --with "$STUBS" "mypy@${MYPY_VERSION}" --check-untyped-defs \
  --python-version "$DEV_PYTHON" "${DEV_FILES[@]}" || rc=1

# MYPYPATH: dashboard.py imports its siblings (`import db`) through a runtime
# sys.path insert, because the hyphenated directory is not a package. mypy
# cannot see that, so it is given the directory as a search root instead.
echo "→ mypy --check-untyped-defs (py${UV_RUNTIME_PYTHON}, uv-runtime): ${UV_RUNTIME_FILES[*]}"
MYPYPATH=scripts/task-dashboard uvx --with "$STUBS" "mypy@${MYPY_VERSION}" --check-untyped-defs \
  --python-version "$UV_RUNTIME_PYTHON" "${UV_RUNTIME_FILES[@]}" || rc=1

# attr-defined is disabled here and nowhere else. These files stub seams on
# modules loaded through importlib (`rollups.run_gh = fake`), which mypy sees
# only as ModuleType — 48 findings on that one idiom, versus 3 real ones once it
# is off. A misspelled attribute in a test crashes the test, so the code buys
# nothing here and would cost 48 ignore comments.
echo "→ mypy --check-untyped-defs (py${DEV_PYTHON}, no attr-defined): ${TEST_FILES[*]}"
uvx --with "$STUBS" "mypy@${MYPY_VERSION}" --check-untyped-defs \
  --python-version "$DEV_PYTHON" --disable-error-code=attr-defined \
  "${TEST_FILES[@]}" || rc=1

if [[ "$rc" == 0 ]]; then
  echo "typecheck: OK"
else
  echo "typecheck: FAIL" >&2
fi
exit "$rc"
