#!/usr/bin/env bash
# test-co-review-record.sh — hermetic tests for co-review-record.py.
#
# Wraps scripts/test_co_review_record.py (stdlib unittest, no network: the
# ledger is a temp file) so the old-shape byte comparison, the context and
# readiness validation, and co-review-stats.py's render of a mixed ledger run
# under the same `scripts/test-*.sh` gate as the other hermetic tests.
#
# Run directly: bash scripts/test-co-review-record.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_record.py"
