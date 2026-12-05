#!/usr/bin/env bash
# test-reconciler-mirror.sh — the reconciler judging rules in agents/ and
# skills/co-review/SKILL.md step 8 must match. Wraps
# scripts/test_reconciler_mirror.py (stdlib unittest, reads only the repo).
#
# Run directly: bash scripts/test-reconciler-mirror.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_reconciler_mirror.py"
