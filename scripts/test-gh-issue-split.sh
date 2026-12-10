#!/usr/bin/env bash
# test-gh-issue-split.sh — hermetic tests for gh-issue-split.py's sub-issue links.
#
# Wraps scripts/test_gh_issue_split.py (stdlib unittest, no network: run_gh is
# stubbed) so the database-id payload, add-missing-only linking and the 422
# refusal are exercised by the same `run scripts/test-*.sh` gate as the other
# hermetic tests.
#
# Run directly: bash scripts/test-gh-issue-split.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_gh_issue_split.py"
