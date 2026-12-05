#!/usr/bin/env bash
# test-purely-verify.sh — tests for purely-verify.py.
#
# Wraps scripts/test_purely_verify.py (stdlib unittest, no network: each case
# builds a git fixture in a temp directory) so it runs under the same
# `scripts/test-*.sh` gate as the other hermetic tests.
#
# Run directly: bash scripts/test-purely-verify.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_purely_verify.py"
