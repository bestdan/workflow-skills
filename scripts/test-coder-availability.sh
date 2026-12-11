#!/usr/bin/env bash
# test-coder-availability.sh — hermetic tests for coder-availability.py
# (the probe is a fake script; no network, no real coder CLIs).
#
# Run directly: bash scripts/test-coder-availability.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_coder_availability.py"
