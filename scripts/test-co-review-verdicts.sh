#!/usr/bin/env bash
# test-co-review-verdicts.sh — which reconciler verdicts a co-review accepts.
# Wraps scripts/test_co_review_verdicts.py (stdlib unittest, no network).
#
# Run directly: bash scripts/test-co-review-verdicts.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_verdicts.py"
