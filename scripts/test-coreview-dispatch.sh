#!/usr/bin/env bash
# test-coreview-dispatch.sh — hermetic tests for coreview-dispatch.py.
#
# Wraps scripts/test_coreview_dispatch.py (stdlib unittest, no network: HOME
# is a temp dir and the reviewer CLIs and gh are fakes) so the reviewer input
# and every built-in reviewer's command run under the `scripts/test-*.sh` gate.
#
# Run directly: bash scripts/test-coreview-dispatch.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_coreview_dispatch.py"
