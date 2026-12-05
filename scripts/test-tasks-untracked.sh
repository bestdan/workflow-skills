#!/usr/bin/env bash
# test-tasks-untracked.sh — fail when a file under dev_docs/tasks/ is tracked.
# Only the handler config, .task-config.yml, is.
#
# .gitignore keeps plan scaffolding and task cards out of `git status`, but
# `git add -f` gets past it. That is how 36 plan files and cards got tracked in
# July 2026 and then sat there for months after their work landed or moved to
# GitHub issues, their `status: new` reading as live work (#1717). A plan is
# in-flight state: when it is done its durable content graduates to a
# top-level dev_docs/<name>.md and the folder is deleted (skills/plan-with-docs).
#
# Run directly: bash scripts/test-tasks-untracked.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2

tracked="$(git ls-files -- dev_docs/tasks)" || exit 2
extra="$(grep -vxF dev_docs/tasks/.task-config.yml <<<"$tracked")"

if [ -n "$extra" ]; then
  echo "test-tasks-untracked: files under dev_docs/tasks/ are tracked, but only .task-config.yml may be:" >&2
  sed 's/^/  /' <<<"$extra" >&2
  echo "  → open an issue for live work, move anything durable into a top-level dev_docs/ file," >&2
  echo "    then: git rm --cached <file>" >&2
  exit 1
fi
echo "test-tasks-untracked: OK"
