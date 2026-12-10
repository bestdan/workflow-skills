#!/usr/bin/env bash
# Claude Code PreToolUse hook on ExitWorktree: refuse `discard_changes: true` on
# a hook-created worktree unless the tree is clean and its branch has landed —
# a merged PR at its tip, or a tip already on origin's default branch.
#
# Why the flag needs a guard at all. ExitWorktree's remove refuses every
# worktree worktree-create-hook.sh makes with "Could not verify worktree state",
# because a hook-based session records no start commit, so the flag is the only
# way through, and it skips the harness check entirely (#980). Passing it becomes
# a reflex. Behind it, worktree-remove.sh and worktree-remove-hook.sh still
# refuse a dirty tree or unowned checkout, which Claude Code 2.1.300 reports
# only as "could not remove it — kept at <path>" (older versions reported exit-0
# keeps as "removed"). This hook runs the checks the teardown reference asks for
# before the flag, and denies with the reason where the model can read it.
#
# Why here and not in input rewriting: the refusal is the tool's input
# validation, which runs before any PreToolUse hook, so a hook cannot add the
# flag. With the flag already set, validation passes and this hook sees the call.
#
# Scope: only a worktree the create hook stamped for this session. Anything
# else is the harness's own business, and a call without the flag is left to
# the harness check. Every pass is silent; only a deny prints.
#
# The worktree is read from the payload's `cwd`, which in a worktree session is
# the worktree. That holds for WorktreeRemove (verified). For PreToolUse it was
# read from the 2.1.300 binary: the payload's cwd is the session's current
# directory, and the hook fires before ExitWorktree moves the session out.
#
# Covered by test/exit-worktree-guard.bats.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "$0")" && pwd -P)

payload=$(python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
t = d.get("tool_input") or {}
if not isinstance(t, dict):
    t = {}
print(d.get("tool_name") or "")
print(t.get("action") or "")
print("1" if t.get("discard_changes") is True else "")
for k in ("session_id", "cwd"):
    print(str(d.get(k) or "").replace("\n", " "))
')
tool=$(sed -n 1p <<<"$payload")
action=$(sed -n 2p <<<"$payload")
discard=$(sed -n 3p <<<"$payload")
session=$(sed -n 4p <<<"$payload")
cwd=$(sed -n 5p <<<"$payload")

if [[ "$tool" != ExitWorktree || "$action" != remove || -z "$discard" ]]; then
  exit 0
fi

deny() {
  python3 -c '
import json, sys
print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": sys.argv[1],
}}))' "$1"
  exit 0
}

real=$(cd -- "${cwd:-$PWD}" 2>/dev/null && pwd -P) || true
[[ -n "$real" ]] || exit 0
top=$(git -C "$real" rev-parse --show-toplevel 2>/dev/null) || true
gitdir=$(git -C "$real" rev-parse --path-format=absolute --git-dir 2>/dev/null) || true
common=$(git -C "$real" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || true
if [[ -z "$top" || -z "$gitdir" || -z "$common" || "$gitdir" == "$common" ]]; then
  exit 0
fi

# The same stamp worktree-remove-hook.sh gates on. Without it, or with another
# session's id or `shared`, the remove hook keeps the tree anyway.
owner=$(cat -- "$gitdir/claude-session-owner" 2>/dev/null) || true
if [[ -z "$owner" || -z "$session" || "$owner" != "$session" ]]; then
  exit 0
fi

clear="$(printf '%q' "$script_dir/worktree-remove.sh") $(printf '%q' "$top")"
keep="Use ExitWorktree with action \"keep\" instead; a kept worktree costs one $clear later."

# Captured on its own rather than piped: under pipefail a failed status would
# abort the script, and a hook that dies passes the call it was meant to stop.
if ! st=$(git -C "$top" status --porcelain 2>/dev/null); then
  deny "discard_changes refused: git status failed in $top, so its state cannot be verified. $keep"
fi
dirty=$(grep -c . <<<"$st" || true)
if [[ "$dirty" != 0 ]]; then
  deny "discard_changes refused: $top has $dirty uncommitted or untracked path(s), which the removal would refuse and keep. Commit or drop them first. $keep"
fi

branch=$(git -C "$top" symbolic-ref --quiet --short HEAD 2>/dev/null) || true
if [[ -z "$branch" ]]; then
  deny "discard_changes refused: $top is on a detached HEAD, so there is no branch to prove landed. $keep"
fi

root=$(dirname -- "$common")
if ! raw=$("$script_dir/branch-remove.sh" --check --reason-code -- "$branch" "$root" 2>&1 >/dev/null); then
  # The code is the first `reason=` line wherever it falls: the interpreter
  # (a setlocale warning) or an unredirected git call can write ahead of it.
  # Only that one line leaves the prose.
  code=$(awk '/^reason=/ { sub(/^reason=/, ""); print; exit }' <<<"$raw")
  why=$(awk '!done && /^reason=/ { done = 1; next } { print }' <<<"$raw")
  why=$(tr '\n' ' ' <<<"$why" | sed 's/  */ /g; s/^ *//; s/ *$//; s/\.$//')
  case "$code" in
    gh_unreachable)
      next="Keep the worktree, then run $clear where gh can reach GitHub (unsandboxed)."
      ;;
    no_merged_pr)
      next="Push the branch and merge its PR first (an open PR is not enough), or keep."
      ;;
    tip_behind)
      next="Nothing on the tip is unmerged: keep, run $clear, then git branch -D $(printf '%q' "$branch") from the main checkout is safe."
      ;;
    tip_ahead)
      next="Push the extra commits and merge them in a PR, or keep."
      ;;
    tip_diverged | different_commit)
      next="Compare the merged head with the tip, push or merge what is missing, or keep."
      ;;
    unknown_default)
      next="Point origin/HEAD at the default branch (git remote set-head origin -a, unsandboxed, in the main checkout) and retry, or keep."
      ;;
    merged_into_parent)
      next="Wait for the parent PR to land, or keep."
      ;;
    *)
      next="Land the branch's PR on the default branch, or keep."
      ;;
  esac
  deny "discard_changes refused: branch $branch could not be shown to have landed on the default branch. branch-remove.sh --check: $why. Next: $next $keep"
fi
exit 0
