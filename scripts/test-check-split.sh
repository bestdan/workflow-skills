#!/usr/bin/env bash
# test-check-split.sh — hermetic tests for check.sh's --only and --except, the
# two halves CI runs on separate runners.
#
# Runs a copy of check.sh in a fixture tree where every check is a stub that
# prints its own name, so a full run takes under a second.
#
# Run directly: bash scripts/test-check-split.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/test-check-split.XXXXXX")" || exit 1
trap 'rm -rf "$tmp"' EXIT
export GIT_CEILING_DIRECTORIES="$tmp"

mkdir "$tmp/scripts" "$tmp/bin"
cp "$ROOT/scripts/check.sh" "$tmp/scripts/check.sh"

# stub <path> [exit code]
stub() {
  printf '#!/bin/sh\necho "STUB %s"\nexit %s\n' "$(basename "$1")" "${2:-0}" >"$1"
  chmod +x "$1"
}
for name in dprint claude uv python3 git; do stub "$tmp/bin/$name"; done
for name in dev-docs-layout typecheck lint-python lint-shell lint-temp-paths \
  ensure-bats test-shell test-slow test-other test-tasks-untracked; do
  stub "$tmp/scripts/$name.sh"
done
# shellcheck disable=SC2016
printf '#!/bin/sh\necho "docs_only=$STUB_DOCS_ONLY"\n' >"$tmp/scripts/ci-docs-only.sh"
chmod +x "$tmp/scripts/ci-docs-only.sh"

SLOW=scripts/test-slow.sh
docs=false
ci=true
fails=0

ok() { echo "ok   $1"; }
bad() {
  echo "FAIL $1"
  sed 's/^/     | /' "$tmp/out"
  fails=$((fails + 1))
}

# gate <want rc> <check.sh args…>: leaves the log in $tmp/out and what a job
# would report to later jobs in $tmp/report.
gate() {
  local want="$1" rc
  shift
  label="check.sh $* (docs_only=$docs)"
  : >"$tmp/report"
  env PATH="$tmp/bin:$PATH" GITHUB_ACTIONS="$ci" CI="$ci" GITHUB_OUTPUT="$tmp/report" \
    CHECK_NO_CACHE="" STUB_DOCS_ONLY="$docs" bash "$tmp/scripts/check.sh" "$@" >"$tmp/out" 2>&1
  rc=$?
  if [ "$rc" = "$want" ]; then ok "$label: rc $rc"; else bad "$label: rc $rc, want $want"; fi
}
ran() { if grep -q "STUB $1" "$tmp/out"; then ok "$label: ran $1"; else bad "$label: did not run $1"; fi; }
not_ran() { if grep -q "STUB $1" "$tmp/out"; then bad "$label: ran $1"; else ok "$label: did not run $1"; fi; }
reports() {
  if [ "$(cat "$tmp/report")" = "$1" ]; then ok "$label: reports '$1'"; else bad "$label: reports '$(cat "$tmp/report")', want '$1'"; fi
}

# What `just check` runs: every harness, the slow one included.
gate 0
ran test-slow.sh
reports ""

gate 0 --except "$SLOW" --base HEAD^1
not_ran test-slow.sh
ran test-other.sh
ran test-shell.sh
reports "left_out=$SLOW"
if grep -q "leaving out $SLOW" "$tmp/out"; then ok "$label: says so"; else bad "$label: does not say what it left out"; fi

gate 0 --only "$SLOW" --base HEAD^1
ran test-slow.sh
not_ran test-other.sh
not_ran test-shell.sh
not_ran dprint
reports "ran=$SLOW"

# A dev_docs-only diff skips the harness in both halves, and both say so.
docs=true
gate 0 --except "$SLOW" --base HEAD^1
not_ran test-slow.sh
ran test-tasks-untracked.sh
reports left_out=docs-only
gate 0 --only "$SLOW" --base HEAD^1
not_ran test-slow.sh
reports ran=docs-only
# A wrong name still fails there, where nothing would have run anyway.
gate 2 --except scripts/test-gone.sh --base HEAD^1
gate 2 --only scripts/test-gone.sh --base HEAD^1
reports ""
docs=false

# A renamed harness must not pass as left out here and run there.
gate 2 --except scripts/test-gone.sh
reports ""
gate 2 --only scripts/test-gone.sh
reports ""

# Outside CI, with a cached green full run: the python3 stub answers every cache
# lookup with a hit. A half runs anyway.
ci=""
gate 0
not_ran test-slow.sh
gate 0 --only "$SLOW"
ran test-slow.sh
gate 2 --except scripts/test-gone.sh
ci=true

gate 2 --only "$SLOW" --except "$SLOW"
gate 2 --except "$SLOW" --fast

# A red half reports nothing.
stub "$tmp/scripts/test-slow.sh" 1
gate 1 --only "$SLOW"
reports ""
gate 0 --except "$SLOW"
stub "$tmp/scripts/test-other.sh" 1
gate 1 --except "$SLOW"
reports ""

if ((fails)); then
  echo "test-check-split: $fails failed"
  exit 1
fi
echo "test-check-split: all passed"
