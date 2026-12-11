#!/usr/bin/env bats
#
# coreview-preflight.sh's decision table, with every sibling pre-flight
# stubbed: each stub logs its arguments and prints a set verdict, so these
# cases test which script runs with which arguments and what each verdict
# becomes, not the siblings themselves (their own suites cover those).

setup() {
  setup_test
  SIB="$TEST_TMPDIR/sib"
  mkdir -p "$SIB"
  CALLS="$TEST_TMPDIR/calls"
  : >"$CALLS"
  export SIB CALLS
  export COREVIEW_PREFLIGHT_DIR="$SIB" COREVIEW_PREFLIGHT_REQUERY_S=0
  sib preflight-cwd 0 "CWD: ok ref=feat cwd=/w"
  sib preflight-freshness 0 "FRESHNESS: fresh refs=feat"
  sib preflight-conflict 0 "CONFLICT: clean base=main ref=feat"
  sib reach-pr-branch 0 "ROUTE: here ref=feat"
}
teardown() { teardown_test; }
load test_helper

# sib <name> <rc> <last line> — a stub sibling that logs its arguments.
sib() {
  cat >"$SIB/$1.sh" <<EOF
#!/usr/bin/env bash
echo "$1 \$*" >>"$CALLS"
echo '$3'
exit $2
EOF
  chmod +x "$SIB/$1.sh"
}

preflight() { run "$REPO_ROOT/scripts/coreview-preflight.sh" "$@"; }
default() { preflight --mode default --head feat --base main "$@"; }

@test "default: all clean proceeds, with each sibling given the PR's refs" {
  default
  assert_success
  assert_output --partial 'CWD: ok ref=feat'
  assert_line 'PREFLIGHT: action=proceed mode=default'
  run cat "$CALLS"
  assert_line 'preflight-cwd --ref feat'
  assert_line 'preflight-freshness --ref feat'
  assert_line 'preflight-conflict --base main'
}

@test "local: no cwd ref, freshness on the base, conflict with --ref HEAD" {
  preflight --mode local --base main
  assert_success
  run cat "$CALLS"
  assert_line 'preflight-cwd '
  assert_line 'preflight-freshness --ref main'
  assert_line 'preflight-conflict --base main --ref HEAD'
}

@test "post: skips freshness and asks GitHub about mergeability" {
  printf '#!/usr/bin/env bash\necho "MERGEABLE CLEAN"\n' >"$BIN_DIR/gh"
  chmod +x "$BIN_DIR/gh"
  preflight --mode post --pr 7 --repo o/r
  assert_success
  assert_line 'MERGEABLE: MERGEABLE CLEAN'
  assert_line 'PREFLIGHT: action=proceed mode=post'
  run cat "$CALLS"
  refute_output --partial preflight-freshness
  refute_output --partial preflight-conflict
}

@test "post: a conflicting PR warns and proceeds" {
  printf '#!/usr/bin/env bash\necho "CONFLICTING DIRTY"\n' >"$BIN_DIR/gh"
  chmod +x "$BIN_DIR/gh"
  preflight --mode post --pr 7 --repo o/r --non-interactive
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=post warn=post-conflicting'
}

@test "post: UNKNOWN is queried once more, and a clean answer proceeds" {
  GH_CALLS="$TEST_TMPDIR/gh-calls"
  cat >"$BIN_DIR/gh" <<STUB
#!/usr/bin/env bash
echo x >>"$GH_CALLS"
if [ "\$(wc -l <"$GH_CALLS")" -eq 1 ]; then echo "UNKNOWN UNKNOWN"; else echo "MERGEABLE CLEAN"; fi
STUB
  chmod +x "$BIN_DIR/gh"
  preflight --mode post --pr 7 --repo o/r
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=post'
  [ "$(wc -l <"$GH_CALLS" | tr -d ' ')" = 2 ]
}

@test "post: UNKNOWN twice warns mergeable-unknown" {
  printf '#!/usr/bin/env bash\necho "UNKNOWN UNKNOWN"\n' >"$BIN_DIR/gh"
  chmod +x "$BIN_DIR/gh"
  preflight --mode post --pr 7 --repo o/r
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=post warn=mergeable-unknown'
}

@test "default foreign: routes to the worktree EnterWorktree can take by name" {
  sib preflight-cwd 1 "CWD: foreign ref=feat worktree=/wt cwd=/w"
  sib reach-pr-branch 0 "ROUTE: enter-name name=feat ref=feat"
  default
  assert_failure 3
  assert_line 'ROUTE: enter-name name=feat ref=feat'
  assert_line 'PREFLIGHT: action=route mode=default reason=enter-name'
  run cat "$CALLS"
  refute_output --partial preflight-freshness
}

@test "default foreign: unattended passes --no-add and hard-errors on enter-path" {
  sib preflight-cwd 1 "CWD: foreign ref=feat worktree=/wt cwd=/w"
  sib reach-pr-branch 0 'ROUTE: enter-path path="/elsewhere/my feat" ref=feat'
  default --non-interactive
  assert_failure 4
  assert_line 'PREFLIGHT: action=hard-error mode=default reason=route-enter-path log="foreign: feat is checked out at /elsewhere/my feat; re-run /co-review from there"'
  run cat "$CALLS"
  assert_line 'reach-pr-branch --ref feat --no-add'
}

@test "default foreign: attended enter-path is a route" {
  sib preflight-cwd 1 "CWD: foreign ref=feat worktree=/wt cwd=/w"
  sib reach-pr-branch 0 'ROUTE: enter-path path="/elsewhere/feat" ref=feat'
  default
  assert_failure 3
  assert_line 'PREFLIGHT: action=route mode=default reason=enter-path'
}

@test "default Codex session rooted on main reviews with or without an existing PR worktree" {
  unset COREVIEW_PREFLIGHT_DIR
  local repo="$TEST_TMPDIR/repo" topic="$TEST_TMPDIR/pr-worktree"
  git init "$repo"
  cd "$repo"
  printf 'from main\n' >source.txt
  git add source.txt
  git commit -m base
  local base
  base="$(git rev-parse HEAD)"

  default --no-handoff
  assert_success
  assert_output --partial 'CWD: absent ref=feat'
  assert_line 'PREFLIGHT: action=review-read-only mode=default reason=no-handoff'
  refute_output --partial 'ROUTE:'
  run git worktree list
  assert_output --partial '[main]'
  refute_output --partial '[feat]'

  git worktree add -b feat "$topic"
  printf 'from pinned PR head\n' >"$topic/source.txt"
  git -C "$topic" commit -am 'pinned change'
  local head
  head="$(git -C "$topic" rev-parse HEAD)"
  printf 'from later PR worktree edit\n' >"$topic/source.txt"

  default --no-handoff --head-sha "$head"
  assert_success
  assert_output --partial 'CWD: foreign ref=feat'
  assert_line 'PREFLIGHT: action=review-read-only mode=default reason=no-handoff'
  refute_output --partial 'ROUTE:'
  refute_output --partial 'FRESHNESS:'
  refute_output --partial 'CONFLICT:'

  local raw="$TEST_TMPDIR/pinned.diff" store="$TEST_TMPDIR/captures"
  git diff "$base...$head" >"$raw"
  local capture
  capture="$(python3 "$REPO_ROOT/scripts/co-review-snapshot.py" --store "$store" capture --mode pr --head "$head" --raw-diff "$raw")"
  local path
  path="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["path"])' "$capture")"
  assert_files_equal "$path/raw.diff" "$raw"
  run cat "$path/files/source.txt"
  assert_output 'from pinned PR head'
  run git branch --show-current
  assert_output main
  run git status --porcelain
  assert_output ''
  run cat "$topic/source.txt"
  assert_output 'from later PR worktree edit'
}

@test "no handoff does not disable normal checks when already on the PR branch" {
  default --no-handoff
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=default'
  run cat "$CALLS"
  assert_line 'preflight-freshness --ref feat'
  assert_line 'preflight-conflict --base main'
}

@test "no handoff unattended: a foreign or unknown tree is a hard error, not a read-only review" {
  # A read-only review posts no stamp or status, so an unattended caller
  # (deliver-task) would hand off a PR nobody reviewed. It must end the run.
  sib preflight-cwd 1 "CWD: foreign ref=feat worktree=/wt cwd=/w"
  default --non-interactive --no-handoff
  assert_failure 4
  assert_line --partial 'PREFLIGHT: action=hard-error mode=default reason=no-handoff'
  refute_output --partial 'review-read-only'
  run cat "$CALLS"
  refute_line --partial 'reach-pr-branch'

  sib preflight-cwd 3 "CWD: unknown ref=feat cwd=/w"
  default --non-interactive --no-handoff
  assert_failure 4
  assert_line --partial 'PREFLIGHT: action=hard-error mode=default reason=no-handoff'
}

@test "no handoff unattended: already on the PR branch proceeds" {
  default --non-interactive --no-handoff
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=default'
}

@test "no handoff attended: an unknown tree reviews read-only" {
  sib preflight-cwd 3 "CWD: unknown ref=feat cwd=/w"
  default --no-handoff
  assert_success
  assert_line 'PREFLIGHT: action=review-read-only mode=default reason=no-handoff'
}

@test "no handoff after a route: a non-ok tree reviews read-only without routing again" {
  sib preflight-cwd 1 "CWD: foreign ref=feat worktree=/wt cwd=/w"
  default --after-route --no-handoff
  assert_success
  assert_line 'PREFLIGHT: action=review-read-only mode=default reason=no-handoff'
  run cat "$CALLS"
  refute_line --partial 'reach-pr-branch'
}

@test "--no-handoff with --mode local is a usage error" {
  preflight --mode local --base main --no-handoff
  assert_failure 2
  assert_output --partial '--no-handoff is for --mode default only'
}

@test "default absent unattended: needs-path is a hard error naming the path" {
  sib preflight-cwd 1 "CWD: absent ref=feat cwd=/w head=main"
  sib reach-pr-branch 1 'ROUTE: none reason=needs-path path="/wt/feat" ref=feat'
  default --non-interactive
  assert_failure 4
  assert_output --partial 'log="absent: feat needs a worktree at /wt/feat; re-run /co-review attended"'
}

@test "--after-route: a tree that is still not on the branch stops" {
  sib preflight-cwd 1 "CWD: foreign ref=feat worktree=/wt cwd=/w"
  default --after-route
  assert_failure 1
  assert_output --partial 'reason=cwd-not-reached'
  run cat "$CALLS"
  refute_output --partial reach-pr-branch
}

@test "cwd unknown: stops in default, warns under local" {
  sib preflight-cwd 3 "CWD: unknown reason=worktree-list-failed"
  default --non-interactive
  assert_failure 4
  assert_output --partial 'reason=cwd-unknown'
  preflight --mode local --base main
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=local warn=cwd-unknown'
}

@test "stale: stops attended, warns unattended" {
  sib preflight-freshness 1 'FRESHNESS: stale refs=feat hint="git fetch origin"'
  default
  assert_failure 1
  assert_output --partial 'action=stop mode=default reason=stale'
  default --non-interactive
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=default warn=stale'
}

@test "conflict: stops attended, hard error unattended, and names the base" {
  sib preflight-conflict 1 'CONFLICT: conflicting base=main ref=feat paths=f.txt hint="git rebase main"'
  default
  assert_failure 1
  assert_output --partial 'reason=conflicting log="conflicting: rebase onto main, then re-run /co-review"'
  default --non-interactive
  assert_failure 4
}

@test "unknown freshness and conflict verdicts warn and proceed" {
  sib preflight-freshness 3 "FRESHNESS: unknown reason=ls-remote-failed"
  sib preflight-conflict 3 "CONFLICT: unknown reason=fetch-failed"
  default
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=default warn=freshness-unknown,conflict-unknown'
}

@test "--remote reaches only the conflict check; the head stays on origin" {
  sib preflight-cwd 1 "CWD: absent ref=feat cwd=/w head=main"
  default --remote upstream
  run cat "$CALLS"
  assert_line 'reach-pr-branch --ref feat'
  assert_line 'preflight-freshness --ref feat'
  assert_line 'preflight-conflict --base main --remote upstream'
}

@test "attended ROUTE: none stops and names the reason" {
  sib preflight-cwd 1 "CWD: absent ref=feat cwd=/w head=main"
  sib reach-pr-branch 1 "ROUTE: none reason=fetch-failed ref=feat"
  default
  assert_failure 1
  assert_line 'PREFLIGHT: action=stop mode=default reason=route-none log="absent: no route to feat (fetch-failed)"'
}

@test "an unrecognised ROUTE line is a sibling failure" {
  sib preflight-cwd 1 "CWD: absent ref=feat cwd=/w head=main"
  sib reach-pr-branch 2 "reach-pr-branch: usage"
  default
  assert_failure 2
}

@test "a double quote in the log text is escaped" {
  sib preflight-cwd 1 'CWD: foreign ref=fe"at worktree=/wt cwd=/w'
  preflight --mode default --head 'fe"at' --base main --after-route
  assert_failure 1
  assert_line 'PREFLIGHT: action=stop mode=default reason=cwd-not-reached log="foreign: the tree entered is still not on fe\"at"'
}

@test "a backslash in the log text is escaped" {
  sib preflight-cwd 1 'CWD: foreign ref=fe\at worktree=/wt cwd=/w'
  preflight --mode default --head 'fe\at' --base main --after-route
  assert_failure 1
  assert_line 'PREFLIGHT: action=stop mode=default reason=cwd-not-reached log="foreign: the tree entered is still not on fe\\at"'
}

@test "usage errors exit 2" {
  preflight --mode default --base main
  assert_failure 2
  preflight --mode nope
  assert_failure 2
  preflight --mode post --pr 1
  assert_failure 2
  preflight --mode local --base main --remote upstream
  assert_failure 2
}

# A preflight-cwd stub that says `absent` on its first call, then <line>/<rc>.
cwd_then() { # <rc> <line>
  rm -f "$TEST_TMPDIR/cwd-n"
  cat >"$SIB/preflight-cwd.sh" <<EOF
#!/usr/bin/env bash
echo "preflight-cwd \$*" >>"$CALLS"
if [ -e "$TEST_TMPDIR/cwd-n" ]; then
  echo '$2'
  exit $1
fi
: >"$TEST_TMPDIR/cwd-n"
echo 'CWD: absent ref=feat cwd=/w head=main'
exit 1
EOF
  chmod +x "$SIB/preflight-cwd.sh"
}

git_stub() { # <rc>
  make_stub git "echo \"git \$*\" >>\"$CALLS\"" "exit $1"
}

@test "--head-sha is passed to reach-pr-branch as --commit" {
  sib preflight-cwd 1 "CWD: absent ref=feat cwd=/w head=main"
  default --head-sha abc123
  run cat "$CALLS"
  assert_line 'reach-pr-branch --ref feat --commit abc123'
}

@test "switch-here switches in place, re-checks, and proceeds with warn=switched-here" {
  cwd_then 0 "CWD: ok ref=feat cwd=/w"
  sib reach-pr-branch 0 "ROUTE: switch-here ref=feat"
  git_stub 0
  default --head-sha abc123 --non-interactive
  assert_success
  assert_line 'PREFLIGHT: action=proceed mode=default warn=switched-here'
  run cat "$CALLS"
  assert_line 'git switch feat'
  assert_line 'preflight-freshness --ref feat'
}

@test "switch-here with a failing git switch is a hard error unattended" {
  cwd_then 0 "CWD: ok ref=feat cwd=/w"
  sib reach-pr-branch 0 "ROUTE: switch-here ref=feat"
  git_stub 1
  default --head-sha abc123 --non-interactive
  assert_failure 4
  assert_output --partial 'reason=route-none'
  assert_output --partial 'git switch feat failed in this tree'
}

@test "switch-here whose re-check is still not ok is cwd-not-reached" {
  cwd_then 1 "CWD: absent ref=feat cwd=/w head=main"
  sib reach-pr-branch 0 "ROUTE: switch-here ref=feat"
  git_stub 0
  default --head-sha abc123
  assert_failure 1
  assert_output --partial 'reason=cwd-not-reached'
  assert_output --partial 'switched, but the tree is still not on feat'
}

@test "--head-sha with --mode local is a usage error" {
  preflight --mode local --base main --head-sha abc123
  assert_failure 2
  assert_output --partial '--head-sha is for --mode default only'
}
