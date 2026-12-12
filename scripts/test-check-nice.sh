#!/usr/bin/env bash
# test-check-nice.sh — hermetic tests for CHECK_NICE handling in check.sh.
#
# Every row stops before the gate's fan-out: invalid values exit 2 during
# validation, and valid ones reach the re-exec, where a stub `nice` first on
# PATH records its arguments and exits instead of running the gate again.
# CHECK_NICED is unset because the gate running this test exports it, and a
# row that inherited it would skip the re-exec and run the whole gate nested.
#
# Run directly: bash scripts/test-check-nice.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/test-check-nice.XXXXXX")" || exit 1
trap 'rm -rf "$tmp"' EXIT

mkdir "$tmp/bin"
cat >"$tmp/bin/nice" <<'EOF'
#!/bin/sh
echo "STUB-NICE $1 $2"
exit 42
EOF
chmod +x "$tmp/bin/nice"

fails=0

run_row() {
  # run_row <CHECK_NICE> <expected rc> <expected stdout|-> <expected stderr substring|->
  local value="$1" want_rc="$2" want_out="$3" want_err="$4" rc out err
  out="$(env -u CHECK_NICED CHECK_NICE="$value" PATH="$tmp/bin:$PATH" \
    bash "$ROOT/scripts/check.sh" 2>"$tmp/err")"
  rc=$?
  err="$(cat "$tmp/err")"
  if [[ "$rc" != "$want_rc" ]]; then
    echo "FAIL CHECK_NICE=$value: rc $rc, want $want_rc (stderr: $err)"
    fails=$((fails + 1))
    return
  fi
  if [[ "$want_out" != - && "$out" != "$want_out" ]]; then
    echo "FAIL CHECK_NICE=$value: stdout '$out', want '$want_out'"
    fails=$((fails + 1))
    return
  fi
  if [[ "$want_err" == - && -n "$err" ]]; then
    echo "FAIL CHECK_NICE=$value: unexpected stderr: $err"
    fails=$((fails + 1))
    return
  fi
  if [[ "$want_err" != - && "$err" != *"$want_err"* ]]; then
    echo "FAIL CHECK_NICE=$value: stderr '$err', want it to contain '$want_err'"
    fails=$((fails + 1))
    return
  fi
  echo "ok   CHECK_NICE=$value"
}

run_row abc 2 - "CHECK_NICE must be an integer from 0 to 19"
run_row 20 2 - "CHECK_NICE must be an integer from 0 to 19"
run_row 19 42 "STUB-NICE -n 19" -
# Regression: a leading zero was read as octal, so 08 raised a bash
# arithmetic error instead of being compared as decimal.
run_row 08 42 "STUB-NICE -n 08" -

if ((fails)); then
  echo "test-check-nice: $fails failed"
  exit 1
fi
echo "test-check-nice: all passed"
