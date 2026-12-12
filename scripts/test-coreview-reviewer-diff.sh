#!/usr/bin/env bash
# test-coreview-reviewer-diff.sh — hermetic tests for coreview-reviewer-diff.py.
#
# Wraps scripts/test_coreview_reviewer_diff.py (stdlib unittest, no network) so
# the generated-file stubbing runs under the same `scripts/test-*.sh` gate as
# the other hermetic tests.
#
# Run directly: bash scripts/test-coreview-reviewer-diff.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_coreview_reviewer_diff.py"
