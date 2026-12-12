#!/usr/bin/env bash
# test-coreview-reviewer-gate.sh — hermetic tests for coreview-reviewer-gate.py.
#
# Wraps scripts/test_coreview_reviewer_gate.py (stdlib unittest, stub binaries
# on a private PATH, no network) so the gate and the classifier run under the
# same `scripts/test-*.sh` gate as the other hermetic tests.
#
# Run directly: bash scripts/test-coreview-reviewer-gate.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_coreview_reviewer_gate.py"
