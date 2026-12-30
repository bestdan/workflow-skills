#!/usr/bin/env bash
# test-coreview-dispatch.sh — hermetic tests for coreview-dispatch.py.
#
# Wraps the dispatch, agy roster and codex model suites (stdlib unittest, no network: HOME
# is a temp dir and the reviewer CLIs and gh are fakes) so the reviewer input
# and every built-in reviewer's command run under the `scripts/test-*.sh` gate.
#
# Run directly: bash scripts/test-coreview-dispatch.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/scripts" || exit 1
exec python3 -m unittest test_coreview_dispatch test_agy_roster test_coreview_codex_model
