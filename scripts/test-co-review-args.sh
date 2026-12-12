#!/usr/bin/env bash
# test-co-review-args.sh — hermetic tests for co-review-args.py.
#
# Wraps scripts/test_co_review_args.py (stdlib unittest, no network) so the
# invocation resolver runs under the same `scripts/test-*.sh` gate as the others.
#
# Run directly: bash scripts/test-co-review-args.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_args.py"
