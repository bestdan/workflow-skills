#!/usr/bin/env bash
# test-co-review-route.sh — hermetic tests for co-review-route.py.
#
# Wraps scripts/test_co_review_route.py (stdlib unittest, no network) so the
# route resolver runs under the same `scripts/test-*.sh` gate as the others.
#
# Run directly: bash scripts/test-co-review-route.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_route.py"
