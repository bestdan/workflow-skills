#!/usr/bin/env bash
# test-check-prose-refs.sh — hermetic tests for check-prose-refs.py.
#
# Wraps scripts/test_check_prose_refs.py (stdlib unittest, no network: the git
# fixtures pin GIT_CONFIG_GLOBAL and the `gh` call is stubbed) so it runs under
# the same `scripts/test-*.sh` gate as the other hermetic tests.
#
# Run directly: bash scripts/test-check-prose-refs.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_check_prose_refs.py"
