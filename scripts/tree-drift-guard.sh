#!/usr/bin/env bash
# Snapshot co-review's worktree state and print changed-file evidence.
# verify exits 0 for unchanged, 1 for drift, and 2 for invalid input or errors.
# Keep the snapshot outside the worktree (or in an ignored directory).
set -uo pipefail

die() {
  printf 'tree-drift-guard: %s\n' "$*" >&2
  exit 2
}

[[ $# == 2 && ($1 == snapshot || $1 == verify) && -n $2 ]] \
  || die "usage: tree-drift-guard.sh snapshot|verify <file>"
mode=$1
snapshot=$2
case "$snapshot" in
  /*) ;;
  *) snapshot="./$snapshot" ;;
esac

git_read() {
  git --no-optional-locks "$@"
}

diff_read() {
  git_read diff --no-ext-diff --no-textconv --no-color --no-relative --ignore-submodules=none "$@"
}

root=$(git_read rev-parse --show-toplevel) || die "cannot locate worktree"
head=$(git_read rev-parse --verify HEAD) || die "cannot read HEAD"
status=$(git_read status --porcelain --untracked-files=all --ignore-submodules=none) \
  || die "cannot read porcelain status"
staged=$(diff_read --cached --binary | git_read hash-object --stdin) \
  || die "cannot fingerprint staged changes"
unstaged=$(diff_read --binary | git_read hash-object --stdin) \
  || die "cannot fingerprint unstaged changes"
# An unmerged binary can have an identical combined diff after its bytes change.
# The diff against HEAD uses an ordinary binary patch for that worktree file.
against_head=$(diff_read --binary HEAD | git_read hash-object --stdin) \
  || die "cannot fingerprint worktree changes against HEAD"
fingerprint=$(printf '%s\0' "$root" "$head" "$status" "$staged" "$unstaged" "$against_head" \
  | git_read hash-object --stdin) || die "cannot fingerprint worktree"

if [[ $mode == verify ]]; then
  [[ -f $snapshot && -r $snapshot ]] || die "cannot read snapshot: $snapshot"
  saved=$(cat "$snapshot") || die "cannot read snapshot: $snapshot"
  [[ $saved =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]] || die "invalid snapshot: $snapshot"
  if [[ $saved != "$fingerprint" ]]; then
    printf 'tree-drift-guard: worktree changed\n'
    exit 1
  fi
  printf 'tree-drift-guard: worktree unchanged\n'
  exit 0
fi

staged_stat=$(diff_read --cached --stat) || die "cannot read staged diff stat"
unstaged_stat=$(diff_read --stat) || die "cannot read unstaged diff stat"
[[ ! -d $snapshot ]] || die "snapshot path is a directory: $snapshot"
temp=$(mktemp "${snapshot}.XXXXXX") || die "cannot create snapshot: $snapshot"
trap 'rm -f "$temp"' EXIT
printf '%s\n' "$fingerprint" >"$temp" || die "cannot write snapshot: $snapshot"
mv -f "$temp" "$snapshot" || die "cannot publish snapshot: $snapshot"
printf 'Porcelain status\n%s\nStaged diff stat\n%s\nUnstaged diff stat\n%s\n' \
  "$status" "$staged_stat" "$unstaged_stat"
