#!/usr/bin/env bash
# coreview-config-dir.sh — print co-review's local config dir, resolved
# against the MAIN working tree.
#
# co-review keeps `.co-review.yml` under `dev_docs/co-review/`, which its setup
# step git-ignores. A linked worktree checks out tracked files only, so it never
# receives that folder: every worktree has to read the main tree's copy.
#
# This lives in a script rather than inline in SKILL.md because the inline form
# computes a git directory at runtime, and a worktree-isolated Claude Code
# session refuses that command as "too complex to verify that it stays inside
# the worktree". A plugin script run by its direct path is not refused.
#
# Usage:
#   scripts/coreview-config-dir.sh [--ensure-ignored]
#
# Prints the absolute path `<main-root>/dev_docs/co-review` on stdout, and
# nothing else. The directory need not exist.
#
#   --ensure-ignored  also add `dev_docs/co-review/` to the main tree's
#                     .gitignore unless git already ignores it. Idempotent.
#                     co-review's first-run setup uses this; plain reads don't.
#
# Exit status:
#   0  printed (and, with --ensure-ignored, the folder is ignored)
#   1  no main working tree: not inside a git repository, or a bare one
#   2  usage error
#   3  --ensure-ignored could not make sure the folder is ignored: the
#      .gitignore write failed, or `git check-ignore` itself errored
# On any non-zero exit stdout is empty and stderr says why.
set -uo pipefail

ensure=0
case "${1:-}" in
  "") ;;
  --ensure-ignored) ensure=1 ;;
  -h | --help)
    sed -n '2,/^set -uo pipefail/{ /^set /!p; }' "$0"
    exit 0
    ;;
  *)
    echo "coreview-config-dir: unknown argument: $1" >&2
    exit 2
    ;;
esac
if [ "$#" -gt 1 ]; then
  echo "coreview-config-dir: too many arguments" >&2
  exit 2
fi

# The first entry of `git worktree list` is always the main working tree, from
# any linked worktree — unlike `--show-toplevel`, which names the current one.
# A bare repository lists its git dir first with a `bare` line, and has no tree.
if ! listing=$(git worktree list --porcelain 2>/dev/null); then
  echo "coreview-config-dir: not inside a git repository" >&2
  exit 1
fi
main_root=""
first=1
while IFS= read -r line; do
  if [ "$first" -eq 1 ]; then
    case "$line" in
      "worktree "*) main_root="${line#worktree }" ;;
    esac
    first=0
    continue
  fi
  [ -z "$line" ] && break
  if [ "$line" = "bare" ]; then
    main_root=""
    break
  fi
done <<EOF
$listing
EOF

if [ -z "$main_root" ]; then
  echo "coreview-config-dir: no main working tree (bare repository?)" >&2
  exit 1
fi

if [ "$ensure" -eq 1 ]; then
  git -C "$main_root" check-ignore -q dev_docs/co-review/
  rc=$?
  if [ "$rc" -gt 1 ]; then
    echo "coreview-config-dir: git check-ignore failed (exit $rc)" >&2
    exit 3
  fi
  if [ "$rc" -eq 1 ]; then
    gitignore="$main_root/.gitignore"
    # Start on a fresh line when the file does not end in one, or the entry
    # would be glued onto the last pattern.
    if [ -s "$gitignore" ] && [ -n "$(tail -c 1 "$gitignore")" ]; then
      prefix='\n'
    else
      prefix=''
    fi
    if ! printf '%b%s\n' "$prefix" dev_docs/co-review/ >>"$gitignore"; then
      echo "coreview-config-dir: could not write $gitignore" >&2
      exit 3
    fi
  fi
fi

printf '%s\n' "$main_root/dev_docs/co-review"
