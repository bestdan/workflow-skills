#!/usr/bin/env bats
# Every gate in scripts/branch-remove.sh, ported case-for-case from the recipe
# suite it replaces. Its job is that a branch is deleted only on PR evidence that
# the commit it points at NOW actually merged, or on proof that origin holds it,
# and that every refusal says which
# gate ruled rather than exiting 0 the way bare `git branch -d` does.
#
# `gh` is stubbed throughout. The gate asks it whether the branch merged, so a
# real one would reach the network and answer about whichever repo it guessed
# from a fixture that has no remote. The default stub fails, which is the
# keep-the-branch path; each case sets the verdict it needs.

setup() {
  setup_test
  SCRIPT="$REPO_ROOT/scripts/branch-remove.sh"
  # Captured before a git stub can exist in BIN_DIR, so a stub can pass through
  # to the real binary rather than recursing into itself.
  REAL_GIT="$(command -v git)"
  HOME="$TEST_TMPDIR/home"
  mkdir -p "$HOME"
  export HOME REAL_GIT

  REPO="$TEST_TMPDIR/repo"
  git init -q -b main "$REPO"
  echo committed >"$REPO/file.txt"
  git -C "$REPO" add -A
  git -C "$REPO" commit -qm fixture
  # The script resolves the default branch from origin/HEAD, so the fixture needs
  # one even though it has no remote — symbolic-ref writes the ref without
  # checking that either half exists, which is what lets a remote-less fixture
  # answer the question at all. The `default` cases below delete it again to
  # reach the fallback.
  git -C "$REPO" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
  # git reports worktree paths resolved, and on macOS $TMPDIR sits under a
  # /tmp -> /private/tmp symlink — so a message naming a checkout is compared
  # against the resolved spelling, not the one mktemp handed back. Without this
  # the checked-out cases fail on a Mac and pass in CI.
  REPO_REAL="$(cd "$REPO" && pwd -P)"
  export REPO REPO_REAL

  gh_says 1
}
teardown() { teardown_test; }
load test_helper

gh_says() { # exit-code [stdout]
  printf '#!/bin/sh\nprintf %%s "%s"\nexit %s\n' "${2:-}" "$1" >"$BIN_DIR/gh"
  chmod +x "$BIN_DIR/gh"
}

# `gh repo view` gets its own body; everything else gets the merged-PR lines.
# Only the two default-branch-fallback cases need this.
gh_dispatch() { # repo-view-body merged-lines
  cat >"$BIN_DIR/gh" <<STUB
#!/bin/sh
case "\$1 \$2" in
  "repo view") $1 ;;
  *) printf %s "$2" ;;
esac
STUB
  chmod +x "$BIN_DIR/gh"
}

has_branch() { git -C "$REPO" show-ref --quiet --verify "refs/heads/$1"; }
tip_of() { git -C "$REPO" rev-parse "refs/heads/$1"; }
# A branch that exists only as a ref — no worktree, no checkout. That is the
# whole point: this is the shape a worktree teardown has no way to be handed.
mkbranch() { git -C "$REPO" branch "$1" main; }

# run_br <cwd> <args...> — bats' own `run` captures status and output.
run_br() {
  local cwd="$1"
  shift
  run env HOME="$HOME" bash -c 'cd "$1" && shift && exec "$@"' _ "$cwd" "$SCRIPT" "$@"
}

# ------------------------------------------------------------ the ordinary path

@test "a branch whose PR merged into the default is deleted" {
  mkbranch merged
  git -C "$REPO" config branch.merged.remote origin
  gh_says 0 "$(tip_of merged) main"
  run_br "$REPO" merged
  assert_success
  refute has_branch merged
  assert_output --partial "deleted branch merged"
  run git -C "$REPO" config --get-regexp '^branch\.merged\.'
  assert_failure
}

# ------------------------------------------------------------------- the gates

@test "a branch whose tip is not its merged PR's head is kept" {
  mkbranch tipmoved
  gh_says 0 "0000000000000000000000000000000000000000 main"
  run_br "$REPO" tipmoved
  assert_failure 3
  assert has_branch tipmoved
  assert_output --partial "different commit than this tip"
  assert_output --partial "rebased or updated elsewhere"
  assert_output --partial "merged head(s): 0000000000000000000000000000000000000000"
  assert_output --partial "this tip:       $(tip_of tipmoved)"
  refute_output --partial "deleted branch"
}

@test "a tip behind its merged head says BEHIND" {
  mkbranch behind
  git -C "$REPO" commit -q --allow-empty -m extra
  git -C "$REPO" branch ahead_head main
  gh_says 0 "$(tip_of ahead_head) main"
  run_br "$REPO" behind
  assert_failure 3
  assert has_branch behind
  assert_output --partial "BEHIND merged head $(tip_of ahead_head)"
  refute_output --partial "AHEAD"
}

@test "a tip ahead of its merged head says AHEAD and counts the commits" {
  git -C "$REPO" branch aheadbase main
  git -C "$REPO" checkout -q -b aheadtip main
  git -C "$REPO" commit -q --allow-empty -m one
  git -C "$REPO" commit -q --allow-empty -m two
  git -C "$REPO" checkout -q main
  gh_says 0 "$(tip_of aheadbase) main"
  run_br "$REPO" aheadtip
  assert_failure 3
  assert_output --partial "AHEAD of merged head $(tip_of aheadbase) by 2 commit(s)"
}

@test "a tip on a sibling of its merged head says DIVERGED" {
  git -C "$REPO" checkout -q -b divtip main
  git -C "$REPO" commit -q --allow-empty -m mine
  git -C "$REPO" checkout -q -b divhead main
  git -C "$REPO" commit -q --allow-empty -m theirs
  git -C "$REPO" checkout -q main
  gh_says 0 "$(tip_of divhead) main"
  run_br "$REPO" divtip
  assert_failure 3
  assert_output --partial "this tip and merged head $(tip_of divhead) have DIVERGED"
}

@test "a merged head that is not local adds no direction line" {
  mkbranch absenthead
  gh_says 0 "0000000000000000000000000000000000000000 main"
  run_br "$REPO" absenthead
  assert_failure 3
  refute_output --partial "BEHIND"
  refute_output --partial "AHEAD"
  refute_output --partial "DIVERGED"
}

@test "multiple merged heads pick BEHIND over an earlier DIVERGED head regardless of order" {
  git -C "$REPO" checkout -q -b multi-tip main
  git -C "$REPO" commit -q --allow-empty -m shared
  git -C "$REPO" checkout -q -b multi-ahead multi-tip
  git -C "$REPO" commit -q --allow-empty -m merged-later
  git -C "$REPO" checkout -q -b multi-div main
  git -C "$REPO" commit -q --allow-empty -m unrelated
  git -C "$REPO" checkout -q main
  gh_says 0 "$(printf '%s main\n%s main\n' "$(tip_of multi-div)" "$(tip_of multi-ahead)")"
  run_br "$REPO" multi-tip
  assert_failure 3
  assert_output --partial "BEHIND merged head $(tip_of multi-ahead)"
  refute_output --partial "DIVERGED"
}

@test "multiple merged ancestor heads report the closest AHEAD distance" {
  git -C "$REPO" branch old-head main
  git -C "$REPO" checkout -q -b close-head main
  git -C "$REPO" commit -q --allow-empty -m one
  git -C "$REPO" commit -q --allow-empty -m two
  git -C "$REPO" checkout -q -b ahead-multi close-head
  git -C "$REPO" commit -q --allow-empty -m three
  git -C "$REPO" checkout -q main
  gh_says 0 "$(printf '%s main\n%s main\n' "$(tip_of old-head)" "$(tip_of close-head)")"
  run_br "$REPO" ahead-multi
  assert_failure 3
  assert_output --partial "AHEAD of merged head $(tip_of close-head) by 1 commit(s)"
}

@test "--check --reason-code emits a machine-readable reason prefix on refusal" {
  mkbranch unmerged
  gh_says 0 ""
  run "$SCRIPT" --check --reason-code unmerged "$REPO"
  assert_failure 3
  assert_line --index 0 "reason=no_merged_pr"
  # Plain --check omits the prefix so existing callers see only prose.
  run "$SCRIPT" --check unmerged "$REPO"
  assert_failure 3
  refute_output --partial "reason="
}

@test "a tip matching no default-base head says none merged into the default" {
  mkbranch otherbase
  gh_says 0 "0000000000000000000000000000000000000000 feature/parent"
  run_br "$REPO" otherbase
  assert_failure 3
  assert has_branch otherbase
  assert_output --partial "merged head(s): none into main"
}

@test "a branch with no merged PR is kept, and the message names that gate" {
  mkbranch unmerged
  gh_says 0 ""
  run_br "$REPO" unmerged
  assert_failure 3
  assert has_branch unmerged
  assert_output --partial "no merged PR"
  refute_output --partial "could not reach gh"
}

@test "an unreachable gh is kept without claiming a verdict" {
  mkbranch nogh
  gh_says 1
  run_br "$REPO" nogh
  assert_failure 3
  assert has_branch nogh
  assert_output --partial "could not reach gh"
  refute_output --partial "no merged PR"
}

# --------------------------------------------------------------- the base gate

@test "a PR merged into a parent feature branch keeps the branch and names the parent" {
  mkbranch stacked
  gh_says 0 "$(tip_of stacked) feature/parent"
  run_br "$REPO" stacked
  assert_failure 3
  assert has_branch stacked
  assert_output --partial "merged into feature/parent"
  assert_output --partial "main (per origin/HEAD)"
  refute_output --partial "different commit than this tip"
}

# Under --check the stderr becomes exit-worktree-guard's deny reason, which a
# model reads, so the refusals that would advise a delete leave it out.
@test "--check with gh unreachable refuses without the delete advice" {
  mkbranch noghcheck
  gh_says 1
  run_br "$REPO" --check noghcheck
  assert_failure 3
  assert_output --partial "could not reach gh"
  refute_output --partial "branch -D"
  refute_output --partial "kept branch"
}

@test "--check on a PR merged into a parent refuses without the delete advice" {
  mkbranch stackedcheck
  gh_says 0 "$(tip_of stackedcheck) feature/parent"
  run_br "$REPO" --check stackedcheck
  assert_failure 3
  assert_output --partial "merged into feature/parent"
  refute_output --partial "branch -D"
  refute_output --partial "kept branch"
}

@test "a parent-base PR at the tip plus an older default-base PR still keeps the branch" {
  # The case that passes under a naive two-test implementation: gating on the
  # base separately from the OID membership lets one test find the default-base
  # PR and the other find the tip, and they are not the same PR. The OID set has
  # to be built from default-base PRs alone, which is what this pins.
  mkbranch stackmixed
  gh_says 0 "$(tip_of stackmixed) feature/parent
0000000000000000000000000000000000000000 main"
  run_br "$REPO" stackmixed
  assert_failure 3
  assert has_branch stackmixed
  assert_output --partial "merged into feature/parent"
}

@test "with no origin/HEAD the default comes from gh and the branch is deleted" {
  git -C "$REPO" symbolic-ref --delete refs/remotes/origin/HEAD
  mkbranch nodefault
  gh_dispatch 'printf %s main' "$(tip_of nodefault) main"
  run_br "$REPO" nodefault
  assert_success
  refute has_branch nodefault
}

@test "with neither source for the default the branch is kept and the repair named" {
  git -C "$REPO" symbolic-ref --delete refs/remotes/origin/HEAD
  mkbranch nodefaultgone
  gh_dispatch 'exit 1' "$(tip_of nodefaultgone) main"
  run_br "$REPO" nodefaultgone
  assert_failure 3
  assert has_branch nodefaultgone
  assert_output --partial "which branch is the"
  assert_output --partial "remote set-head origin -a"
}

# ------------------------------------------- already on the remote default branch

# The fixture has no remote, so origin/main exists only where a case writes it.
# Every other case relies on its absence: mkbranch starts each branch at main,
# so with origin/main pointing there they would all take this path.
on_origin_main() { git -C "$REPO" update-ref refs/remotes/origin/main "${1:-main}"; }

@test "a branch with no commits past origin's default is deleted without asking gh" {
  # gh stays at its failing default: the proof is ancestry alone, so a scratch
  # branch that never had a PR is still spent (#1035).
  on_origin_main
  mkbranch scratch
  run_br "$REPO" scratch
  assert_success
  refute has_branch scratch
  assert_output --partial "deleted branch scratch — its tip is already on origin/main"
  refute_output --partial "could not reach gh"
}

@test "--check reports a branch already on origin's default as landed, and keeps it" {
  on_origin_main
  mkbranch scratchcheck
  run_br "$REPO" --check scratchcheck
  assert_success
  assert has_branch scratchcheck
  assert_output --partial "landed — its tip is already on origin/main"
}

@test "a commit not on origin's default still needs a merged PR" {
  on_origin_main
  git -C "$REPO" switch -q -c ahead main
  git -C "$REPO" commit -q --allow-empty -m work
  git -C "$REPO" switch -q main
  gh_says 0 ""
  run_br "$REPO" ahead
  assert_failure 3
  assert has_branch ahead
  assert_output --partial "no merged PR"
}

@test "a tip on the local default but not origin's is not proof" {
  # Local main can hold commits that were never pushed. A branch at its tip is on
  # main, but not anywhere a deleted worktree cannot take with it.
  on_origin_main
  git -C "$REPO" commit -q --allow-empty -m unpushed
  mkbranch localonly
  gh_says 0 ""
  run_br "$REPO" localonly
  assert_failure 3
  assert has_branch localonly
  assert_output --partial "no merged PR"
}

@test "a checked-out branch already on origin's default is still refused" {
  on_origin_main
  mkbranch heldscratch
  git -C "$REPO" worktree add -q "$TEST_TMPDIR/heldscratch" heldscratch
  run_br "$REPO" heldscratch
  assert_failure 3
  assert has_branch heldscratch
  assert_output --partial "checked out at"
}

# ------------------------------------------------- origin holds the same commits

# A real remote, because the gate asks origin itself. `theirs` stands in for the
# teammate whose open PR a review fetched. gh answers "no merged PR" throughout.
with_origin() { # branch
  git init -q --bare "$TEST_TMPDIR/origin.git"
  git -C "$REPO" remote add origin "$TEST_TMPDIR/origin.git"
  git -C "$REPO" switch -q -c "$1" main
  git -C "$REPO" commit -q --allow-empty -m work
  git -C "$REPO" switch -q main
  git -C "$REPO" push -q origin main "$1"
  gh_says 0 ""
}
theirs() { # branch git-args...
  git clone -q -b "$1" "$TEST_TMPDIR/origin.git" "$TEST_TMPDIR/theirs"
  git -C "$TEST_TMPDIR/theirs" "${@:2}"
  git -C "$TEST_TMPDIR/theirs" push -q --force origin "$1"
}

@test "a branch identical to origin's is deleted with no merged PR, but --check does not call it landed" {
  with_origin fetched
  run_br "$REPO" --check --reason-code fetched
  assert_failure 3
  assert_line "reason=no_merged_pr"
  assert has_branch fetched

  run_br "$REPO" fetched
  assert_success
  refute has_branch fetched
  assert_output --partial "deleted branch fetched — identical to origin, nothing unpushed"
}

@test "a branch origin has moved past is deleted, though the new commit was not local" {
  with_origin behindorigin
  theirs behindorigin commit -q --allow-empty -m more
  run_br "$REPO" behindorigin
  assert_success
  refute has_branch behindorigin
  assert_output --partial "behind origin, nothing unpushed"
}

@test "a branch with a commit origin lacks is kept" {
  with_origin unpushed
  git -C "$REPO" switch -q unpushed
  git -C "$REPO" commit -q --allow-empty -m local-only
  git -C "$REPO" switch -q main
  run_br "$REPO" unpushed
  assert_failure 3
  assert has_branch unpushed
  assert_output --partial "no merged PR"
}

@test "a branch origin rewrote is kept, since origin no longer holds its commit" {
  with_origin rewritten
  theirs rewritten commit -q --amend --allow-empty -m reworded
  run_br "$REPO" rewritten
  assert_failure 3
  assert has_branch rewritten
}

@test "a fetch refspec that mirrors onto local branches does not move the branch" {
  with_origin mirrored
  theirs mirrored commit -q --amend --allow-empty -m reworded
  git -C "$REPO" config remote.origin.fetch '+refs/heads/*:refs/heads/*'
  local before
  before=$(tip_of mirrored)
  run_br "$REPO" mirrored
  assert_failure 3
  assert_equal "$(tip_of mirrored)" "$before"
}

@test "a branch deleted on origin is kept, though origin/<branch> still matches" {
  with_origin gone
  git -C "$TEST_TMPDIR/origin.git" update-ref -d refs/heads/gone
  assert_equal "$(git -C "$REPO" rev-parse refs/remotes/origin/gone)" "$(tip_of gone)"
  run_br "$REPO" gone
  assert_failure 3
  assert has_branch gone
}

# ------------------------------------------------------------------ checked out

@test "a branch checked out in a linked worktree is kept, naming the checkout" {
  mkbranch heldhere
  git -C "$REPO" worktree add -q "$TEST_TMPDIR/held" heldhere
  heldwt_real="$(cd "$TEST_TMPDIR/held" && pwd -P)"
  gh_says 0 "$(tip_of heldhere) main"
  run_br "$REPO" heldhere
  assert_failure 3
  assert has_branch heldhere
  assert_output --partial "checked out at $heldwt_real"
  refute_output --partial "did not take"
}

@test "the branch you are standing on is kept, naming the main checkout" {
  gh_says 0 "$(tip_of main) main"
  run_br "$REPO" main
  assert_failure 3
  assert has_branch main
  assert_output --partial "checked out at $REPO_REAL"
}

# ------------------------------------------------------------ argument handling

@test "a name that is not a branch is rejected, not reported as a gate refusal" {
  run_br "$REPO" no-such-branch
  assert_failure 64
  assert_output --partial "no branch named no-such-branch"
  refute_output --partial "kept branch"
}

@test "a missing ref whose stanza survives has the stanza cleared" {
  git -C "$REPO" config branch.orphanstanza.remote origin
  run_br "$REPO" orphanstanza
  assert_success
  assert_output --partial "already gone"
  run git -C "$REPO" config --get-regexp '^branch\.orphanstanza\.'
  assert_failure
}

@test "a dotted sibling stanza is not mistaken for the branch's own" {
  # Dots are legal in ref names, and `config --list --name-only` flattens a
  # subsection into the key — so the stanza of `sib.dotted` prints as
  # `branch.sib.dotted.remote`, carrying the prefix `branch.sib.` that a text
  # guard for the branch `sib` would match.
  git -C "$REPO" config branch.sib.dotted.remote origin
  run_br "$REPO" sib
  assert_failure 64
  refute_output --partial "denies that write"
  refute_output --partial "cleared"
  run git -C "$REPO" config --get branch.sib.dotted.remote
  assert_success
}

@test "a global stanza for a branch with no local ref is not mistaken for residue" {
  # The read has to be scoped like the write it guards. An unscoped listing also
  # returns global entries, so this stanza would send a branch that does not
  # exist down the residue path and produce a sandbox denial that never happened
  # — exit 3 where the honest answer is 64.
  printf '[branch "globalonly"]\n\tremote = origin\n' >>"$GIT_CONFIG_GLOBAL"
  run_br "$REPO" globalonly
  assert_failure 64
  assert_output --partial "no branch named globalonly"
  refute_output --partial "denies that write"
}

@test "a missing branch is rejected as missing even when the config cannot be written" {
  # git takes the config lock BEFORE checking whether a section exists, so under
  # a denial a missing section and a denied removal are the same exit code (255).
  # Anything reading that code reports "the sandbox denies that write" for a
  # branch that simply does not exist. This pins the existence check ahead of the
  # removal attempt.
  cat >"$BIN_DIR/git" <<STUB
#!/bin/sh
case " \$* " in
  *" --remove-section "*)
    echo "error: could not lock config file .git/config" >&2
    exit 255 ;;
esac
exec "$REAL_GIT" "\$@"
STUB
  chmod +x "$BIN_DIR/git"
  run_br "$REPO" ghost-branch
  rm -f "$BIN_DIR/git"
  assert_failure 64
  refute_output --partial "denies that write"
  assert_output --partial "no branch named ghost-branch"
}

@test "an empty name is rejected rather than falling through into the gate" {
  run_br "$REPO" ""
  assert_failure 64
  assert_output --partial "name the branch"
}

@test "outside a repo with no root argument there is nothing to resolve" {
  run_br "$TEST_TMPDIR" some-branch
  assert_failure 64
  assert_output --partial "not inside a git repository"
}

# --------------------------------------------------- the root it resolves itself

@test "run from a linked worktree, the root comes from --git-common-dir" {
  # --git-dir there is the admin entry under .git/worktrees/<name>/, whose parent
  # is .git/worktrees — not a repo, so the branch lookup would miss and this
  # would exit 64. That is what makes this case detect the difference rather than
  # merely exercise it.
  mkbranch fromwt
  git -C "$REPO" worktree add -q "$TEST_TMPDIR/vantage" -b vantage-branch
  gh_says 0 "$(tip_of fromwt) main"
  run_br "$TEST_TMPDIR/vantage" fromwt
  assert_success
  refute has_branch fromwt
  refute_output --partial "no branch named"
}

@test "an explicit root wins over the cwd" {
  # What a worktree teardown depends on: by the time it calls, the directory it
  # was invoked from may not exist any more.
  mkbranch byroot
  gh_says 0 "$(tip_of byroot) main"
  run_br "$TEST_TMPDIR" byroot "$REPO"
  assert_success
  refute has_branch byroot
}

# ------------------------------- the delete is judged by the ref, not the status

@test "a delete that did not take is reported as kept, not as deleted" {
  # A sandboxed delete removes the ref and STILL returns 0 after failing to lock
  # .git/config, so git's status cannot be trusted in the direction that matters.
  # An unwritable refs/heads is the inverse — a delete that did not take — and
  # only asking whether the ref survived catches both.
  mkbranch stuckref
  gh_says 0 "$(tip_of stuckref) main"
  chmod 500 "$REPO/.git/refs/heads"
  run_br "$REPO" stuckref
  chmod 700 "$REPO/.git/refs/heads"
  assert_failure 3
  assert has_branch stuckref
  refute_output --partial "deleted branch"
  assert_output --partial "did not take"
}

# --------------------------------------------------- the residue it was filed over

@test "a denied stanza write still reports the delete as done, naming the residue" {
  # Reaching this path takes a stub, for two compounding reasons. First, `git
  # branch -D` clears the stanza ITSELF as part of the delete — so against a
  # writable fixture the cleanup finds nothing left to do and never runs. It is
  # repair code for one condition only: a delete whose ref half succeeded and
  # whose config half was denied. Second, no chmod produces that condition. Mode
  # 400 on .git/config does not block the write at all, because git builds
  # config.lock and renames it over the target, so only the directory's write bit
  # counts; mode 500 on .git does block it, but also blocks `branch -D`
  # (packed-refs.lock lives in the same directory), landing the case on the "did
  # not take" path instead. So the stub reconstructs the post-condition directly.
  mkbranch stanza
  git -C "$REPO" config branch.stanza.remote origin
  gh_says 0 "$(tip_of stanza) main"
  cat >"$BIN_DIR/git" <<STUB
#!/bin/sh
case " \$* " in
  *" branch -D "*)
    "$REAL_GIT" "\$@"; rc=\$?
    "$REAL_GIT" -C "$REPO" config branch.stanza.remote origin
    exit \$rc ;;
  *" --remove-section "*)
    echo "error: could not lock config file .git/config" >&2
    exit 255 ;;
esac
exec "$REAL_GIT" "\$@"
STUB
  chmod +x "$BIN_DIR/git"
  run_br "$REPO" stanza
  rm -f "$BIN_DIR/git"
  assert_success
  refute has_branch stanza
  assert_output --partial "deleted branch stanza"
  assert_output --partial "left [branch \"stanza\"]"
  run git -C "$REPO" config --get branch.stanza.remote
  assert_success
}
