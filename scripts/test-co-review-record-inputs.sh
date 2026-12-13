#!/usr/bin/env bash
# test-co-review-record-inputs.sh — hermetic tests for co-review-record-inputs.py.
#
# Wraps scripts/test_co_review_record_inputs.py (stdlib unittest, no network:
# state, outputs and the ledger are temp paths), so the built inputs are fed to
# the real co-review-record.py --check under the same `scripts/test-*.sh` gate
# as the other hermetic tests.
#
# Run directly: bash scripts/test-co-review-record-inputs.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_record_inputs.py"
