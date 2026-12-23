#!/usr/bin/env bash
# test-co-review-trial.sh — hermetic tests for co-review-trial.py.
#
# Wraps scripts/test_co_review_trial.py (stdlib unittest, no network: HOME is a
# temp dir and the CLI version probe is replaced by a seam, and one case runs
# the script as a subprocess) so eligibility, the enrollment gate and the
# shipped protocol run under the same `scripts/test-*.sh` gate as the other
# hermetic tests. Also runs scripts/test_co_review_trial_store.py, the
# reservation store's tests against a local bare repo, and
# scripts/test_co_review_trial_launch.py, the pair launcher's tests with fake
# CLIs, scripts/test_co_review_trial_grade.py, the grading runner's tests
# with a fake grader, scripts/test_co_review_trial_arms.py, the codex and
# agy arm builders, permissions-check and the drift check's --trial mode,
# scripts/test_co_review_trial_verify.py, the CLI verification harness's
# judges, record and an end-to-end run against fake codex and agy,
# scripts/test_co_review_trial_race_check.py, the store race check's judges
# and a run against a local bare repo, and
# scripts/test_co_review_trial_accounting.py, the audit, recover and purge
# tests built on that fake grader,
# scripts/test_co_review_trial_driver.py, the driver subcommands (candidates,
# start, wait-diff, submit, appendix) against stubbed children and a fake
# store, scripts/test_co_review_trial_analysis.py, the trial statistics in
# co-review-trial/analysis.py, scripts/test_co_review_trial_records.py,
# the per-pair records co-review-trial/records.py builds from the store and
# the synced trial files, and co-review-stats.py --trial's report, and
# scripts/test_co_review_trial_waits.py, the wait replay in
# co-review-trial/waits.py, scripts/test_co_review_trial_sensitivity.py,
# the secondary outcomes and robustness checks in
# co-review-trial/sensitivity.py, and
# scripts/test_co_review_trial_descriptive.py, the grader noise and overlap of
# high findings in co-review-trial/descriptive.py, and
# scripts/test_co_review_trial_registry.py, the protocol registry and each
# version's own state root, and scripts/test_co_review_trial_protocol.py, the
# protocol loader and the core and operations files it merges, and
# scripts/test_co_review_trial_e2e.py, which follows one review from its
# children's output through the launcher, the grading and the sync to the
# report's counts and decisions.
#
# Run directly: bash scripts/test-co-review-trial.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
rc=0
python3 "$ROOT/scripts/test_co_review_trial.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_store.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_launch.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_grade.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_arms.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_verify.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_race_check.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_accounting.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_driver.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_analysis.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_records.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_waits.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_sensitivity.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_descriptive.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_registry.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_protocol.py" || rc=1
python3 "$ROOT/scripts/test_co_review_trial_e2e.py" || rc=1
exit "$rc"
