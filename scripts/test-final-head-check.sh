#!/usr/bin/env bash
# test-final-head-check.sh — hermetic tests for scripts/final-head-check.py.
#
# Wraps scripts/test_final_head_check.py (stdlib unittest, no network: run_gh
# is replaced by the in-memory comment thread from test_co_review_stamp.py, and
# the ancestry cases use a throwaway git repo) so it runs under the same
# `scripts/test-*.sh` gate as the other hermetic tests.
#
# Run directly: bash scripts/test-final-head-check.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_final_head_check.py"
