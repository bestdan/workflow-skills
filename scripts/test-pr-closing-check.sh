#!/usr/bin/env bash
# test-pr-closing-check.sh — hermetic tests for scripts/pr-closing-check.sh.
#
# A stub `gh` on PATH prints $PCC_FIXTURE for `gh pr view` (or fails when
# $PCC_FAIL is set) and logs each call to $PCC_CALLS. Nothing touches the
# network. Covers:
#   - the exact set passes; an extra closing issue (a crossed body, or a stray
#     keyword) and a missing one both exit 1 and are named
#   - no --expect means the PR must close nothing
#   - a same-numbered issue in another repository is not this repo's issue
#   - an unreadable PR is no verdict (exit 4), never a pass
#   - usage errors exit 2 before any gh call
#
# Run directly: bash scripts/test-pr-closing-check.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/pr-closing-check.sh"

BASE="$(mktemp -d "${TMPDIR:-/tmp}/pr-closing-check-test.XXXXXX")" || exit 2
trap 'rm -rf "$BASE"' EXIT

fail=0
check() {
  # check <description> <expected exit> <expected stdout substring> -- <args...>
  local desc="$1" want_rc="$2" want_out="$3" out rc
  shift 4
  out="$(PATH="$BASE/bin:$PATH" bash "$SCRIPT" "$@" 2>&1)"
  rc=$?
  if [ "$rc" != "$want_rc" ]; then
    fail=1
    echo "  ✘ $desc (exit $rc, wanted $want_rc): $out" >&2
  elif [ -n "$want_out" ] && ! grep -qF -- "$want_out" <<<"$out"; then
    fail=1
    echo "  ✘ $desc (output lacks '$want_out'): $out" >&2
  else
    echo "  ✔ $desc"
  fi
}

mkdir -p "$BASE/bin"
cat >"$BASE/bin/gh" <<'EOF'
#!/usr/bin/env bash
echo "$*" >>"$PCC_CALLS"
[ -n "${PCC_FAIL:-}" ] && { echo "HTTP 502" >&2; exit 1; }
# A real gh prints notices to stderr on success; they must not reach the parse.
echo "A new release of gh is available: 9.9.9" >&2
# $PCC_FIXTURE.<n>, when present, answers the n-th call: a lagging closing set.
n=$(wc -l <"$PCC_CALLS" | tr -d ' ')
if [ -f "$PCC_FIXTURE.$n" ]; then cat "$PCC_FIXTURE.$n"; else cat "$PCC_FIXTURE"; fi
EOF
chmod +x "$BASE/bin/gh"
export PCC_CALLS="$BASE/calls" PCC_FIXTURE="$BASE/fixture.json"
# No re-reads unless a test asks for them, so a verdict comes at once.
export PR_CLOSING_WAIT=0 PR_CLOSING_POLL=1 PR_CLOSING_SETTLE=0

assert_calls() {
  # assert_calls <expected gh call count> <description>
  local got
  got="$(wc -l <"$PCC_CALLS" | tr -d ' ')"
  if [ "$got" = "$1" ]; then
    echo "  ✔ $2"
  else
    fail=1
    echo "  ✘ $2 ($got calls, wanted $1)" >&2
  fi
}

refs() {
  # refs <url>... — write a closingIssuesReferences fixture
  local first=1
  {
    printf '{"closingIssuesReferences":['
    for u in "$@"; do
      [ "$first" = 1 ] || printf ','
      first=0
      printf '{"number":%s,"url":"%s"}' "${u##*/}" "$u"
    done
    printf ']}\n'
  } >"$PCC_FIXTURE"
}

I=https://github.com/o/r/issues

refs "$I/12"
check "exactly the task's issue passes" 0 "closes exactly: o/r#12" -- --pr 5 --repo o/r --expect 12
check "an owner/name#n expectation is the same issue" 0 "" -- --pr 5 --repo o/r --expect O/R#12

refs "$I/12" "$I/989"
check "a stray closing keyword fails" 1 "unexpected: o/r#989" -- --pr 5 --repo o/r --expect 12

refs "$I/998"
check "a crossed body fails, naming both sides" 1 "missing: o/r#12" -- --pr 5 --repo o/r --expect 12
check "the crossed body's issue is named" 1 "unexpected: o/r#998" -- --pr 5 --repo o/r --expect 12

refs
check "no --expect passes on a PR closing nothing" 0 "closes exactly: nothing" -- --pr 5 --repo o/r
refs "$I/3"
check "no --expect fails on a PR closing anything" 1 "unexpected: o/r#3" -- --pr 5 --repo o/r

refs "https://github.com/other/repo/issues/12"
check "a same-numbered issue elsewhere is not this one" 1 "unexpected: other/repo#12" -- --pr 5 --repo o/r --expect 12
check "a cross-repo expectation matches it" 0 "" -- --pr 5 --repo o/r --expect other/repo#12

# GitHub updates the set seconds after a body write: the first read is stale.
refs "$I/12"
printf '{"closingIssuesReferences":[]}\n' >"$PCC_FIXTURE.1"
: >"$PCC_CALLS"
PR_CLOSING_WAIT=2 check "a lagging set is re-read until it matches" 0 "closes exactly: o/r#12" -- --pr 5 --repo o/r --expect 12
assert_calls 2 "it stops re-reading once the set matches"
rm -f "$PCC_FIXTURE.1"
refs "$I/998"
: >"$PCC_CALLS"
PR_CLOSING_WAIT=2 check "a mismatch that outlasts the wait fails" 1 "unexpected: o/r#998" -- --pr 5 --repo o/r --expect 12
assert_calls 3 "it re-reads for the whole wait, and no longer"

# The other side of the lag: the first read still shows the correct pre-edit
# set, and the crossed body's issue appears a second later.
refs "$I/12" "$I/998"
printf '{"closingIssuesReferences":[{"number":12,"url":"%s/12"}]}\n' "$I" >"$PCC_FIXTURE.1"
: >"$PCC_CALLS"
PR_CLOSING_SETTLE=2 check "a stale match inside the settle window does not pass" 1 "unexpected: o/r#998" -- --pr 5 --repo o/r --expect 12
rm -f "$PCC_FIXTURE.1"
refs "$I/12"
: >"$PCC_CALLS"
PR_CLOSING_SETTLE=2 check "a match that holds through the settle window passes" 0 "closes exactly: o/r#12" -- --pr 5 --repo o/r --expect 12
assert_calls 3 "it reads until the settle window ends, and no longer"

PCC_FAIL=1 check "an unreadable PR is no verdict" 4 "could not read PR #5" -- --pr 5 --repo o/r --expect 12
printf 'not json\n' >"$PCC_FIXTURE"
check "an unparseable payload is no verdict" 4 "unreadable" -- --pr 5 --repo o/r --expect 12
refs "https://github.com/o/r/pull/7"
check "a reference that is not an issue URL is no verdict" 4 "unexpected issue URL" -- --pr 5 --repo o/r
: >"$PCC_FIXTURE"
check "empty gh output is no verdict" 4 "printed nothing" -- --pr 5 --repo o/r

: >"$PCC_CALLS"
check "--help prints the usage through the exit codes" 0 "exit 4" -- --help
help_out="$(bash "$SCRIPT" --help 2>&1)"
if grep -qF "Why:" <<<"$help_out"; then
  fail=1
  echo "  ✘ --help runs past the exit codes into the Why: paragraph" >&2
else
  echo "  ✔ --help stops at the exit codes"
fi
check "a missing --pr is a usage error" 2 "" -- --repo o/r
check "a non-numeric --pr is a usage error" 2 "" -- --pr abc --repo o/r
check "a bare --repo name is a usage error" 2 "" -- --pr 5 --repo r
check "a three-part --repo is a usage error" 2 "" -- --pr 5 --repo o/r/x
check "a doubled # in --expect is a usage error" 2 "" -- --pr 5 --repo o/r --expect o/r#1#2
check "an empty --repo owner is a usage error" 2 "" -- --pr 5 --repo /r
check "a three-part --expect owner is a usage error" 2 "" -- --pr 5 --repo o/r --expect a/b/c#5
check "a malformed --expect is a usage error" 2 "" -- --pr 5 --repo o/r --expect r#12
check "a non-numeric --expect is a usage error" 2 "" -- --pr 5 --repo o/r --expect o/r#x
if [ -s "$PCC_CALLS" ]; then
  fail=1
  echo "  ✘ usage errors made a gh call" >&2
else
  echo "  ✔ usage errors make no gh call"
fi

if [ "$fail" -ne 0 ]; then
  echo "test-pr-closing-check: FAIL" >&2
  exit 1
fi
echo "test-pr-closing-check: all passed"
