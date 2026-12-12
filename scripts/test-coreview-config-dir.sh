#!/usr/bin/env bash
# test-coreview-config-dir.sh — fixture tests for scripts/coreview-config-dir.sh.
#
# The property under test: the printed dir is the MAIN working tree's
# dev_docs/co-review, from the main tree and from a linked worktree alike —
# never the current worktree's, which never holds the git-ignored config.
# Also covers --ensure-ignored (adds the entry once, keeps the last pattern
# intact when .gitignore lacks a trailing newline, adds no blank line when it
# has one or is absent, leaves a broader ignore alone), a bare repository, a
# directory outside any repository, an unwritable .gitignore, and a bad
# argument.
#
# Run directly: bash scripts/test-coreview-config-dir.sh
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO/scripts/coreview-config-dir.sh"

BASE="$(mktemp -d "${TMPDIR:-/tmp}/test-coreview-config-dir.XXXXXX")"
[ -n "$BASE" ] && [ -d "$BASE" ] || {
  echo "test-coreview-config-dir: could not create a temp dir" >&2
  exit 2
}
trap 'rm -rf "$BASE"' EXIT
# Physical path: git reports /private/var rather than /var under macOS $TMPDIR.
BASE="$(cd "$BASE" && pwd -P)"

# Keep the developer's global git config (hooks, signing) out of the fixtures.
export GIT_CONFIG_GLOBAL="$BASE/gitconfig"
export GIT_CONFIG_NOSYSTEM=1
printf '[user]\n\tname = t\n\temail = t@example.invalid\n' >"$GIT_CONFIG_GLOBAL"
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE

fail=0
ok() { echo "  ✔ $1"; }
bad() {
  fail=1
  echo "  ✘ $1" >&2
}
expect_eq() {
  # expect_eq <description> <expected> <actual>
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$2', got '$3')"; fi
}

MAIN="$BASE/main"
git init -q -b main "$MAIN"
git -C "$MAIN" commit -q --allow-empty -m init
git -C "$MAIN" worktree add -q "$BASE/linked" -b side
mkdir -p "$MAIN/sub/dir"

echo "coreview-config-dir.sh"

out=$(cd "$MAIN" && "$SCRIPT")
expect_eq "main tree prints its own dev_docs/co-review" "$MAIN/dev_docs/co-review" "$out"

out=$(cd "$MAIN/sub/dir" && "$SCRIPT")
expect_eq "a subdirectory still resolves to the main root" "$MAIN/dev_docs/co-review" "$out"

out=$(cd "$BASE/linked" && "$SCRIPT")
expect_eq "a linked worktree resolves to the MAIN tree" "$MAIN/dev_docs/co-review" "$out"

expect_eq "plain run writes no .gitignore" "absent" "$([ -e "$MAIN/.gitignore" ] && echo present || echo absent)"

# --ensure-ignored from the linked worktree writes the MAIN tree's .gitignore,
# starting a fresh line when the existing file lacks a trailing newline.
printf 'node_modules/' >"$MAIN/.gitignore"
out=$(cd "$BASE/linked" && "$SCRIPT" --ensure-ignored)
expect_eq "--ensure-ignored still prints the dir" "$MAIN/dev_docs/co-review" "$out"
expect_eq "--ensure-ignored appends on a fresh line" "node_modules/
dev_docs/co-review/" "$(cat "$MAIN/.gitignore")"
expect_eq "the linked tree's .gitignore is untouched" "absent" "$([ -e "$BASE/linked/.gitignore" ] && echo present || echo absent)"

(cd "$MAIN" && "$SCRIPT" --ensure-ignored >/dev/null)
expect_eq "--ensure-ignored is idempotent" "1" "$(grep -c '^dev_docs/co-review/$' "$MAIN/.gitignore")"

# No .gitignore at all: the file is exactly the entry, with no leading blank
# line. (`$(cat)` strips trailing newlines, so compare a byte count too.)
rm -f "$MAIN/.gitignore"
(cd "$MAIN" && "$SCRIPT" --ensure-ignored >/dev/null)
expect_eq "with no .gitignore it writes exactly the entry" "dev_docs/co-review/" "$(cat "$MAIN/.gitignore")"
expect_eq "with no .gitignore it writes one line" "20" "$(wc -c <"$MAIN/.gitignore" | tr -d ' ')"

# A newline-terminated .gitignore gets the entry on the next line, no blank.
printf 'node_modules/\n' >"$MAIN/.gitignore"
(cd "$MAIN" && "$SCRIPT" --ensure-ignored >/dev/null)
expect_eq "a newline-terminated .gitignore gets no blank line" "node_modules/
dev_docs/co-review/" "$(cat "$MAIN/.gitignore")"

# Ignored by a broader pattern the script did not write: git decides, not a
# search for the literal line, so the file is left alone.
printf 'dev_docs/\n' >"$MAIN/.gitignore"
(cd "$MAIN" && "$SCRIPT" --ensure-ignored >/dev/null)
expect_eq "an already-ignored folder leaves .gitignore unchanged" "dev_docs/" "$(cat "$MAIN/.gitignore")"

# An unwritable .gitignore is exit 3 with empty stdout. Root writes through
# the mode bits, so the case is skipped there.
if [ "$(id -u)" -ne 0 ]; then
  printf 'node_modules/\n' >"$MAIN/.gitignore"
  chmod a-w "$MAIN/.gitignore"
  out=$(cd "$MAIN" && "$SCRIPT" --ensure-ignored 2>/dev/null)
  rc=$?
  chmod u+w "$MAIN/.gitignore"
  expect_eq "an unwritable .gitignore exits 3" "3" "$rc"
  expect_eq "exit 3 prints nothing on stdout" "" "$out"
else
  echo "  - skipped: unwritable .gitignore (running as root)"
fi

git init -q --bare "$BASE/bare.git"
(cd "$BASE/bare.git" && "$SCRIPT" >/dev/null 2>&1)
expect_eq "a bare repository exits 1" "1" "$?"

mkdir -p "$BASE/nogit"
(cd "$BASE/nogit" && GIT_CEILING_DIRECTORIES="$BASE" "$SCRIPT" >/dev/null 2>&1)
expect_eq "outside a repository exits 1" "1" "$?"

(cd "$MAIN" && "$SCRIPT" --bogus >/dev/null 2>&1)
expect_eq "an unknown argument exits 2" "2" "$?"

if [ "$fail" -ne 0 ]; then
  echo "test-coreview-config-dir: FAILED" >&2
  exit 1
fi
echo "test-coreview-config-dir: all passed"
