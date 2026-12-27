#!/usr/bin/env bash
# Run the offline coder line tests under the scripts/test-*.sh gate.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_coder_line_check.py"
