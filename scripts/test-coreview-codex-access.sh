#!/usr/bin/env bash
# test-coreview-codex-access.sh — hermetic tests for coreview-codex-access.py.
#
# HOME is a temp dir, codex is a fake that drives the real confined reader, and
# nothing reaches the network.
#
# Run directly: bash scripts/test-coreview-codex-access.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/scripts" || exit 1
exec python3 -m unittest test_coreview_codex_access
