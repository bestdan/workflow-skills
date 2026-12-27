#!/usr/bin/env bash
# test-co-review-round.sh — hermetic tests for co-review-round.py.
#
# Wraps scripts/test_co_review_round.py (stdlib unittest, no network) so the
# round driver runs under the same `scripts/test-*.sh` gate as the others. Its
# classes share nothing, so they run side by side: one after another they were
# the gate's slowest check.
#
# Run directly: bash scripts/test-co-review-round.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/scripts" || exit 1

# Asked of unittest rather than grepped for, so that no class is left out. The
# largest start first, so that none is left running alone at the end.
classes="$(python3 -c '
import collections, unittest
import test_co_review_round
suites = unittest.defaultTestLoader.loadTestsFromModule(test_co_review_round)
sizes = collections.Counter(type(t).__name__ for suite in suites for t in suite)
print("\n".join(name for name, _ in sizes.most_common()))
')" || exit 1
[ -n "$classes" ] || {
  echo "test-co-review-round: found no tests" >&2
  exit 1
}

# Each class prints in one piece. xargs exits non-zero when any class fails.
# shellcheck disable=SC2016
printf '%s\n' "$classes" | xargs -P 6 -n 1 bash -c '
  out="$(python3 test_co_review_round.py "$1" 2>&1)"
  code=$?
  printf "== %s\n%s\n" "$1" "$out"
  [ "$code" -eq 0 ]
' _
