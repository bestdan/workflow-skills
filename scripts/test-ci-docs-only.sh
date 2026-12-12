#!/usr/bin/env bash
# test-ci-docs-only.sh — fixture-based tests for scripts/ci-docs-only.sh.
#
# Every case commits one change on top of the same base commit in one shared
# `git init` fixture, and asserts the two lines the classifier prints.
# new_case resets the tree to that base first, so no case sees another's
# files. The cases that matter most are the fail-safe ones: an empty diff, an
# unknown ref, a shell file under dev_docs/, and a rename out of scripts/ into
# dev_docs/ must all read as code, because a wrong `true` skips CI.
#
# Run directly: bash scripts/test-ci-docs-only.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/ci-docs-only.sh"

BASE="$(mktemp -d "${TMPDIR:-/tmp}/ci-docs-only-test.XXXXXX")" || {
  echo "test-ci-docs-only: could not create a temp dir" >&2
  exit 2
}
trap 'rm -rf "$BASE"' EXIT
export GIT_CEILING_DIRECTORIES="$BASE"

# Pin the fixture's git config so it cannot inherit the developer's global
# config (a global pre-commit hook refusing commits to main would trip here).
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null

DOCS=$'docs_only=true\nshell_free=true'
CODE=$'docs_only=false\nshell_free=false'
DASH=$'docs_only=false\nshell_free=true'

fail=0
pass_count=0
fail_count=0

ok() {
  pass_count=$((pass_count + 1))
  echo "  ✔ $1"
}

bad() {
  fail_count=$((fail_count + 1))
  fail=1
  echo "  ✘ $1" >&2
}

gitf() {
  git -C "$fixture" -c user.name=t -c user.email=t@example.com "$@"
}

# One repo with one base commit holding a script and a doc, tagged `base`.
fixture="$BASE/repo"
mkdir -p "$fixture/scripts" "$fixture/dev_docs"
git init -q -b main "$fixture"
echo 'echo hi' >"$fixture/scripts/foo.sh"
echo '# doc' >"$fixture/dev_docs/doc.md"
gitf add -A
gitf commit -q -m base
gitf tag base

# new_case: put the tree and HEAD back to the base commit, dropping whatever
# the previous case committed or left untracked, so HEAD^1 is always `base`.
new_case() {
  gitf reset -q --hard base
  gitf clean -qfdx
}

commit_all() {
  gitf add -A
  gitf commit -q --allow-empty -m change
}

# expect <description> <expected line> [base] [head]
expect() {
  local got
  got="$(cd "$fixture" && "$SCRIPT" "${3:-HEAD^1}" "${4:-HEAD}" 2>/dev/null)"
  if [ "$got" = "$2" ]; then
    ok "$1"
  else
    bad "$1 (expected '$2', got '$got')"
  fi
}

new_case
echo more >>"$fixture/dev_docs/doc.md"
echo '{}' >"$fixture/dev_docs/new.json"
commit_all
expect "dev_docs-only change is docs" "$DOCS"

new_case
echo more >>"$fixture/dev_docs/doc.md"
echo more >>"$fixture/scripts/foo.sh"
commit_all
expect "a change outside dev_docs/ is code" "$CODE"

new_case
echo 'echo x' >"$fixture/dev_docs/probe.sh"
commit_all
expect "a shell file under dev_docs/ is code" "$CODE"

new_case
echo '@test x { :; }' >"$fixture/dev_docs/probe.bats"
commit_all
expect "a bats file under dev_docs/ is code" "$CODE"

new_case
gitf mv scripts/foo.sh dev_docs/foo.md
commit_all
expect "a rename out of scripts/ into dev_docs/ is code" "$CODE"

new_case
commit_all
expect "an empty diff is code, not vacuously docs" "$CODE"

new_case
expect "an unknown base ref is code" "$CODE" deadbeef HEAD

new_case
mkdir -p "$fixture/dev_docs_extra"
echo x >"$fixture/dev_docs_extra/a.md"
commit_all
expect "a sibling directory sharing the prefix is code" "$CODE"

new_case
mkdir -p "$fixture/scripts/task-dashboard"
echo x >"$fixture/scripts/task-dashboard/now.py"
echo x >"$fixture/scripts/test_task_dashboard_now.py"
echo more >>"$fixture/dev_docs/doc.md"
commit_all
expect "task-dashboard Python is shell-free but not docs" "$DASH"

new_case
mkdir -p "$fixture/scripts/task-dashboard"
echo 'echo x' >"$fixture/scripts/task-dashboard/run.sh"
commit_all
expect "a shell file under task-dashboard/ is code" "$CODE"

new_case
mkdir -p "$fixture/scripts/task-dashboard"
echo x >"$fixture/scripts/task-dashboard/now.py"
echo x >"$fixture/scripts/helper.py"
commit_all
expect "task-dashboard plus other Python is code" "$CODE"

new_case
mkdir -p "$fixture/scripts/task-dashboard-extra"
echo x >"$fixture/scripts/task-dashboard-extra/a.py"
commit_all
expect "a sibling of task-dashboard/ sharing its prefix is code" "$CODE"

echo "test-ci-docs-only: $pass_count passed, $fail_count failed"
exit "$fail"
