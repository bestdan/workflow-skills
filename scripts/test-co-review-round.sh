#!/usr/bin/env bash
# test-co-review-round.sh — hermetic tests for co-review-round.py.
#
# Wraps scripts/test_co_review_round.py (stdlib unittest, no network) so the
# round driver runs under the same `scripts/test-*.sh` gate as the others.
#
# Run directly: bash scripts/test-co-review-round.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_round.py"
