#!/usr/bin/env bash
# test-co-review-snapshot-reader.sh — hermetic tests for
# co-review-snapshot-reader.py.
#
# Wraps scripts/test_co_review_snapshot_reader.py (stdlib unittest, temp
# directories, no network, no codex) so the confinement, protocol and
# codex-home checks run under the same `scripts/test-*.sh` gate as the other
# hermetic tests.
#
# Run directly: bash scripts/test-co-review-snapshot-reader.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_snapshot_reader.py"
