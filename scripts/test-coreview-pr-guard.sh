#!/usr/bin/env bash
# test-coreview-pr-guard.sh — hermetic tests for coreview-pr-guard.py.
#
# Wraps scripts/test_coreview_pr_guard.py (stdlib unittest, no network) so the PR
# guard, and the co-review text it is described in, are tested by the gate.
#
# Run directly: bash scripts/test-coreview-pr-guard.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_coreview_pr_guard.py"
