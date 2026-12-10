#!/usr/bin/env bats
# scripts/exit-worktree-guard.sh — the PreToolUse hook on ExitWorktree. The
# guarantee: `discard_changes: true` on a worktree the create hook made for this
# session is denied, with a reason, unless the tree is clean and its tip is the
# head of a PR merged into the default branch or already on origin's default.
# Every other call passes silently.
#
# `gh` is stubbed. The landed check asks it for merged PRs, so each case sets
# the verdict it needs; the default stub fails, which is the deny path. The
# landed verdicts themselves are branch-remove.sh --check's, and
# test/branch-remove.bats owns them; here one deny and one pass check the wiring.

setup() {
  setup_test
  CREATE="$REPO_ROOT/scripts/worktree-create-hook.sh"
  GUARD="$REPO_ROOT/scripts/exit-worktree-guard.sh"
  HOME="$TEST_TMPDIR/home"
  mkdir -p "$HOME"
  export HOME
  export WORKFLOW_SKILLS_WORKTREE_ROOT="$TEST_TMPDIR/worktrees"
  export WORKFLOW_SKILLS_BRANCH_PREFIX="tester/"

  REPO="$TEST_TMPDIR/myrepo"
  git init -q -b main "$REPO"
  git -C "$REPO" commit -q --allow-empty -m init
  git -C "$REPO" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
  export REPO

  gh_says 1
}
teardown() { teardown_test; }
load test_helper

gh_says() { # exit-code [stdout]
  printf '#!/bin/sh\nprintf %%s "%s"\nexit %s\n' "${2:-}" "$1" >"$BIN_DIR/gh"
  chmod +x "$BIN_DIR/gh"
}

# make_worktree <name> <session> — run the create hook, echo the worktree path.
make_worktree() {
  local dir
  python3 - "$REPO" "$1" "$2" >"$TEST_TMPDIR/create.json" <<'PY'
import json, sys
print(json.dumps({"hook_event_name": "WorktreeCreate", "cwd": sys.argv[1],
                  "name": sys.argv[2], "session_id": sys.argv[3]}))
PY
  dir=$("$CREATE" <"$TEST_TMPDIR/create.json" 2>/dev/null) || return 1
  [ -n "$dir" ] && [ -d "$dir" ] || return 1
  printf '%s\n' "$dir"
}

# run_guard <cwd> <session> <tool_input-json> [tool_name]
run_guard() {
  python3 - "$1" "$2" "$3" "${4:-ExitWorktree}" >"$TEST_TMPDIR/pre.json" <<'PY'
import json, sys
print(json.dumps({"hook_event_name": "PreToolUse", "cwd": sys.argv[1],
                  "session_id": sys.argv[2], "tool_name": sys.argv[4],
                  "tool_input": json.loads(sys.argv[3])}))
PY
  run bash -c 'cd "$1" && exec "$2" <"$3"' _ "$1" "$GUARD" "$TEST_TMPDIR/pre.json"
}

DISCARD='{"action": "remove", "discard_changes": true}'

assert_denied() {
  assert_success
  assert_output --partial '"permissionDecision": "deny"'
}

# ------------------------------------------------------------ silent passes

@test "a remove without the flag is left to the harness" {
  dir=$(make_worktree plain s1)
  touch "$dir/untracked"
  run_guard "$dir" s1 '{"action": "remove"}'
  assert_success
  assert_output ""
}

@test "keep is never touched" {
  dir=$(make_worktree kept s1)
  touch "$dir/untracked"
  run_guard "$dir" s1 '{"action": "keep", "discard_changes": true}'
  assert_success
  assert_output ""
}

@test "another tool's payload is ignored" {
  dir=$(make_worktree other s1)
  touch "$dir/untracked"
  run_guard "$dir" s1 "$DISCARD" Bash
  assert_success
  assert_output ""
}

@test "a worktree another session owns is out of scope" {
  dir=$(make_worktree theirs s1)
  touch "$dir/untracked"
  run_guard "$dir" s2 "$DISCARD"
  assert_success
  assert_output ""
}

@test "the main checkout is out of scope" {
  touch "$REPO/untracked"
  run_guard "$REPO" s1 "$DISCARD"
  assert_success
  assert_output ""
}

@test "a malformed payload passes rather than blocking" {
  dir=$(make_worktree junk s1)
  run bash -c 'cd "$1" && printf "not json" | "$2"' _ "$dir" "$GUARD"
  assert_success
  assert_output ""
}

# ------------------------------------------------------------ the two checks

@test "an untracked file is denied, and the reason counts it" {
  dir=$(make_worktree dirty s1)
  touch "$dir/a" "$dir/b"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "2 uncommitted or untracked path(s)"
}

@test "a git status that fails is a deny, not a pass" {
  dir=$(make_worktree corrupt s1)
  printf 'garbage' >"$(git -C "$dir" rev-parse --path-format=absolute --git-dir)/index"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "git status failed"
}

@test "a detached HEAD is denied with its own reason" {
  dir=$(make_worktree detached s1)
  git -C "$dir" switch -q --detach
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "detached HEAD"
}

@test "a clean tree whose branch never merged is denied with the gate's reason" {
  dir=$(make_worktree unmerged s1)
  git -C "$dir" commit -q --allow-empty -m work
  gh_says 0 ""
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "tester/unmerged could not be shown to have landed"
  assert_output --partial "no merged PR has it as head"
  assert_output --partial "Next: Push the branch and merge its PR first"
}

@test "an unreachable gh names keeping and the manual removal" {
  dir=$(make_worktree offline s1)
  # The guard prints git's toplevel, which resolves macOS's /var -> /private/var.
  top=$(cd "$dir" && pwd -P)
  gh_says 1
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "could not reach"
  assert_output --partial "Next: Keep the worktree, then run $REPO_ROOT/scripts/worktree-remove.sh $top where gh can reach GitHub (unsandboxed)."
  refute_output --partial "reason="
}

@test "stderr ahead of the reason code still picks the tailored advice" {
  dir=$(make_worktree noisy s1)
  gh_says 1
  real_git=$(command -v git)
  # A git that writes a warning on the `worktree list` branch-remove.sh runs,
  # unredirected, before it emits its reason code.
  printf '#!/bin/sh\ncase "$*" in *"worktree list"*) echo "warning: noise" >&2 ;; esac\nexec %s "$@"\n' "$real_git" >"$BIN_DIR/git"
  chmod +x "$BIN_DIR/git"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  # The noise must reach the guard, or this case is the plain unreachable one.
  assert_output --partial "branch-remove.sh --check: warning: noise"
  assert_output --partial "Next: Keep the worktree, then run"
  refute_output --partial "reason="
}

@test "a tip behind its merged head says nothing is lost" {
  dir=$(make_worktree behindtip s1)
  top=$(cd "$dir" && pwd -P)
  git -C "$REPO" commit -q --allow-empty -m later
  gh_says 0 "$(git -C "$REPO" rev-parse main) main"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "Next: Nothing on the tip is unmerged: keep, run $REPO_ROOT/scripts/worktree-remove.sh $top"
  refute_output --partial "reason="
}

@test "the BEHIND advice quotes a branch name the shell would split" {
  # The create hook only makes plain names; a hand rename is how a branch with
  # shell metacharacters reaches a stamped worktree.
  dir=$(make_worktree oddname s1)
  git -C "$dir" branch -m 'tester/odd(1)'
  git -C "$REPO" commit -q --allow-empty -m later
  gh_says 0 "$(git -C "$REPO" rev-parse main) main"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial 'git branch -D tester/odd\\(1\\)'
}

@test "a tip ahead of its merged head says to push and merge the extra commits" {
  dir=$(make_worktree aheadtip s1)
  base=$(git -C "$dir" rev-parse HEAD)
  git -C "$dir" commit -q --allow-empty -m extra
  gh_says 0 "$base main"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "Next: Push the extra commits"
}

@test "a diverged tip falls back to comparing by hand" {
  dir=$(make_worktree divtip s1)
  git -C "$dir" commit -q --allow-empty -m mine
  git -C "$REPO" commit -q --allow-empty -m theirs
  gh_says 0 "$(git -C "$REPO" rev-parse main) main"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "have DIVERGED"
  assert_output --partial "Next: Compare the merged head with the tip"
}

@test "a merged head that is not local falls back to comparing by hand" {
  dir=$(make_worktree farhead s1)
  git -C "$dir" commit -q --allow-empty -m work
  gh_says 0 "0000000000000000000000000000000000000001 main"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "Next: Compare the merged head with the tip"
}

@test "a tip merged into a parent branch says to wait for the parent" {
  dir=$(make_worktree stacked s1)
  gh_says 0 "$(git -C "$dir" rev-parse HEAD) feature/parent"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "Next: Wait for the parent PR to land"
}

@test "an unknown default branch says to set origin/HEAD, not to wait for a parent" {
  dir=$(make_worktree nodefault s1)
  git -C "$REPO" symbolic-ref --delete refs/remotes/origin/HEAD
  git -C "$dir" commit -q --allow-empty -m work
  printf '#!/bin/sh\ncase "$*" in *"repo view"*) exit 1;; esac\nprintf %%s "0000000000000000000000000000000000000000 main"\n' >"$BIN_DIR/gh"
  chmod +x "$BIN_DIR/gh"
  run_guard "$dir" s1 "$DISCARD"
  assert_denied
  assert_output --partial "Next: Point origin/HEAD at the default branch"
  refute_output --partial "Wait for the parent PR"
}

@test "a clean tree whose tip merged into the default passes silently" {
  dir=$(make_worktree landed s1)
  tip=$(git -C "$dir" rev-parse HEAD)
  gh_says 0 "$tip main"
  run_guard "$dir" s1 "$DISCARD"
  assert_success
  assert_output ""
  # The check must not delete anything: the branch is the remove hook's call.
  git -C "$REPO" show-ref --quiet --verify refs/heads/tester/landed
}
