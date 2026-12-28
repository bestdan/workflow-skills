#!/usr/bin/env bash
# test-co-review-test-review.sh — hermetic tests for co-review-test-review.py.
#
# Wraps scripts/test_co_review_test_review.py (stdlib unittest, no network). The
# stages of a test review are tested with the driver, in test_co_review_round.py.
#
# Run directly: bash scripts/test-co-review-test-review.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_test_review.py"
