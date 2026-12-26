#!/usr/bin/env bash
# test-co-review-round-counter.sh — hermetic tests for co-review-round-counter.py.
#
# Wraps scripts/test_co_review_round_counter.py (stdlib unittest, no network) so
# the counter runs under the same `scripts/test-*.sh` gate as the others.
#
# Run directly: bash scripts/test-co-review-round-counter.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_round_counter.py"
