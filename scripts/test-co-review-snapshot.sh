#!/usr/bin/env bash
# test-co-review-snapshot.sh — hermetic tests for co-review-snapshot.py.
#
# Wraps scripts/test_co_review_snapshot.py (stdlib unittest, temp git repos,
# no network, no gh) so the capture and replay checks run under the same
# `scripts/test-*.sh` gate as the other hermetic tests.
#
# Run directly: bash scripts/test-co-review-snapshot.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_snapshot.py"
