#!/usr/bin/env bash
# test-co-review-trial.sh — hermetic tests for co-review-trial.py.
#
# Wraps scripts/test_co_review_trial.py (stdlib unittest, no network: HOME is a
# temp dir and the CLI version probe is replaced by a seam, and one case runs
# the script as a subprocess) so eligibility, the enrollment gate and the
# shipped protocol run under the same `scripts/test-*.sh` gate as the other
# hermetic tests.
#
# Run directly: bash scripts/test-co-review-trial.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_trial.py"
