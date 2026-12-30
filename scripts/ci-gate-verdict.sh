#!/usr/bin/env bash
# ci-gate-verdict.sh — did CI's two gate jobs pass, and do they add up to the
# whole gate?
#
# The `verdict` job in .github/workflows/ci.yml runs this under the required
# check name. It reads four variables from that job's `needs`:
#
#   GATE_RESULT      result of the job that ran `check.sh --except <check>`
#   LEFT_OUT         the check that job left out, as check.sh reported it
#   HARNESS_RESULT   result of the job that ran `check.sh --only <check>`
#   RAN              the check that job ran, as check.sh reported it
#
# Passes only when both results are exactly `success` (so not `failure`,
# `cancelled`, `skipped` or empty) and the check left out is the check that ran.
# check.sh reports a name only after a green run, so an empty one never passes.
set -uo pipefail

gate="${GATE_RESULT:-}" left_out="${LEFT_OUT:-}"
harness="${HARNESS_RESULT:-}" ran="${RAN:-}"

echo "all but the split harness: ${gate:-no result}, left out ${left_out:-(nothing reported)}"
echo "split harness:             ${harness:-no result}, ran ${ran:-(nothing reported)}"

fail=0
if [ "$gate" != success ] || [ "$harness" != success ]; then
  echo "::error::a gate job did not succeed; its own log says why"
  fail=1
elif [ -z "$left_out" ] || [ "$left_out" != "$ran" ]; then
  echo "::error::the check one job left out is not the check the other ran, so part of the gate did not run"
  fail=1
fi
exit "$fail"
