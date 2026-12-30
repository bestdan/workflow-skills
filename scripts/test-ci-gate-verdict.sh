#!/usr/bin/env bash
# test-ci-gate-verdict.sh — tests for scripts/ci-gate-verdict.sh, the script
# behind the required "Deterministic gate" check.
#
# Run directly: bash scripts/test-ci-gate-verdict.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
H=scripts/test-foo.sh
fails=0

# row <want rc> <gate result> <left out> <harness result> <ran>
row() {
  local out rc
  out="$(GATE_RESULT="$2" LEFT_OUT="$3" HARNESS_RESULT="$4" RAN="$5" \
    bash "$ROOT/scripts/ci-gate-verdict.sh" 2>&1)"
  rc=$?
  if [ "$rc" = "$1" ]; then
    echo "ok   gate=$2/$3 harness=$4/$5"
  else
    echo "FAIL gate=$2/$3 harness=$4/$5: rc $rc, want $1: $out"
    fails=$((fails + 1))
  fi
}

row 0 success "$H" success "$H"
row 0 success docs-only success docs-only
# Outputs are set to match here, so only the result can fail the row.
for result in failure cancelled skipped ""; do
  row 1 "$result" "$H" success "$H"
  row 1 success "$H" "$result" "$H"
done
# Both jobs green, but the harness ran in neither.
row 1 success "$H" success docs-only
row 1 success "$H" success ""
row 1 success "" success ""

if [ "$fails" -ne 0 ]; then
  echo "test-ci-gate-verdict: $fails failed"
  exit 1
fi
echo "test-ci-gate-verdict: all passed"
