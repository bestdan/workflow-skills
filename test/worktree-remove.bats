#!/usr/bin/env bats
# Every gate in scripts/worktree-remove.sh, ported case-for-case from the recipe
# suite it replaces. Its job is that a removal whose protected paths are
# unwritable is refused before anything is deleted — the probe is a pre-flight
# check, not a transaction — and that when one does still die part-way, it says
# whose fault the leftover state is. Each case builds a throwaway repo plus a
# linked worktree, runs the script, and asserts on exit status, what survives on
# disk, and whether the self-inflicted guidance fired.
#
# `gh` is stubbed throughout. The last step asks it whether the branch merged, so
# a real one would reach the network, read whatever auth the developer has, and
# answer about whichever repo it guessed from a fixture that has no remote. The
# default stub fails, which is the keep-the-branch path; the branch cases set the
# verdict they need.

# The fixture repos are built once per file and copied into each test with one
# `cp -R`, which starts far fewer processes than rebuilding them with git.
setup_file() {
  pin_git_env "$BATS_FILE_TMPDIR"
  local fx="$BATS_FILE_TMPDIR/fixtures"
  mkdir -p "$fx"

  # A fixture repo that versions its own agent config, which is what makes the
  # sandbox refuse part of a removal on the real thing.
  git init -q -b main "$fx/repo"
  mkdir -p "$fx/repo/.claude" "$fx/repo/sub"
  echo '{}' >"$fx/repo/.claude/settings.json"
  echo committed >"$fx/repo/file.txt"
  echo committed >"$fx/repo/sub/a.txt"
  git -C "$fx/repo" add -A
  git -C "$fx/repo" commit -qm fixture
  # The branch gate resolves the default branch from origin/HEAD, so the fixture
  # needs one even though it has no remote — symbolic-ref writes the ref without
  # checking that either half exists. test/branch-remove.bats owns the cases
  # where it is missing.
  git -C "$fx/repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main

  # The submodule fixture. Its submodule URL names $fx/upstream, which every
  # test's copy clones from and none writes to.
  git init -q -b main "$fx/upstream"
  echo up >"$fx/upstream/s.txt"
  git -C "$fx/upstream" add -A
  git -C "$fx/upstream" commit -qm upstream
  git init -q -b main "$fx/sup"
  echo top >"$fx/sup/file.txt"
  git -C "$fx/sup" add -A
  git -C "$fx/sup" commit -qm fixture
  git -C "$fx/sup" -c protocol.file.allow=always submodule add -q "$fx/upstream" vendor/s
  git -C "$fx/sup" commit -qm addsub
}

setup() {
  setup_test
  SCRIPT="$REPO_ROOT/scripts/worktree-remove.sh"
  HOME="$TEST_TMPDIR/home"
  mkdir -p "$HOME"
  export HOME

  REPO="$TEST_TMPDIR/repo"
  cp -R "$BATS_FILE_TMPDIR/fixtures/repo" "$REPO"
  # git reports worktree paths resolved, and on macOS $TMPDIR sits under a
  # /tmp -> /private/tmp symlink — so a message naming a checkout is compared
  # against the resolved spelling, not the one mktemp handed back.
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

has_branch() { git -C "${2:-$REPO}" show-ref --quiet --verify "refs/heads/$1"; }
tip_of() { git -C "$REPO" rev-parse "refs/heads/$1"; }

# wt <name> — add a linked worktree on the fixture repo, echo its path
wt() {
  git -C "$REPO" worktree add -q "$TEST_TMPDIR/$1" -b "branch-$1" >/dev/null
  echo "$TEST_TMPDIR/$1"
}

# run_wr <cwd> <args...> — bats' own `run` captures status and output. The cwd
# is an argument because two gates (the inside-the-target refusal, and the main
# checkout's admin probe) only fire from the right vantage point.
run_wr() {
  local cwd="$1"
  shift
  run env HOME="$HOME" bash -c 'cd "$1" && shift && exec "$@"' _ "$cwd" "$SCRIPT" "$@"
}

# --------------------------------------------------------- the pre-flight probes

@test "a worktree whose protected paths cannot be written is refused untouched" {
  # The whole point of the pre-flight probe. `touch` is stubbed to fail because
  # the sandbox denial it stands in for is not reproducible from inside a test.
  target=$(wt probe)
  printf '#!/bin/sh\nexit 1\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "cannot write"
  assert_output --partial "Re-run unsandboxed"
  assert [ -f "$target/file.txt" ]
  assert [ -f "$target/.claude/settings.json" ]
}

@test "a protected path the fixed list never named is still probed, via the tracked files" {
  target=$(wt derived)
  echo '{}' >"$target/.claude/brand-new.json"
  git -C "$target" add .claude/brand-new.json
  git -C "$target" commit -qm "add brand-new"
  printf '#!/bin/sh\ncase "$*" in *brand-new.json*) exit 1;; esac\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/derived/.claude/brand-new.json"
  assert [ -f "$target/file.txt" ]
}

@test "a gitignored file under a protected prefix is probed, since git deletes it silently" {
  target=$(wt ignored)
  echo '{}' >"$target/.claude/local-only.json"
  common=$(git -C "$target" rev-parse --path-format=absolute --git-common-dir)
  mkdir -p "$common/info"
  echo '.claude/local-only.json' >>"$common/info/exclude"
  printf '#!/bin/sh\ncase "$*" in *local-only.json*) exit 1;; esac\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/ignored/.claude/local-only.json"
  assert [ -f "$target/file.txt" ]
}

@test "a file inside a wholly ignored directory is probed, not just the directory" {
  target=$(wt ignoreddir)
  mkdir -p "$target/.claude/cache/sub"
  echo '{}' >"$target/.claude/cache/sub/deep.json"
  common=$(git -C "$target" rev-parse --path-format=absolute --git-common-dir)
  mkdir -p "$common/info"
  echo '.claude/cache/' >>"$common/info/exclude"
  printf '#!/bin/sh\ncase "$*" in *deep.json*) exit 1;; esac\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/ignoreddir/.claude/cache/sub/deep.json"
  assert [ -f "$target/file.txt" ]
}

@test "a tracked symlink is probed as itself, never through to its target" {
  target=$(wt symlinked)
  outside="$TEST_TMPDIR/outside.json"
  echo '{}' >"$outside"
  touch -d '2001-01-01' "$outside" 2>/dev/null || touch -t 200101010000 "$outside"
  before=$(ls -l "$outside")
  ln -s "$outside" "$target/.claude/link.json"
  git -C "$target" add .claude/link.json
  git -C "$target" commit -qm "add link"
  run_wr "$REPO" "$target"
  assert_success
  assert [ "$(ls -l "$outside")" = "$before" ]
}

@test "a dangling tracked symlink is still probed" {
  target=$(wt dangling)
  ln -s "$TEST_TMPDIR/nowhere.json" "$target/.claude/gone.json"
  git -C "$target" add .claude/gone.json
  git -C "$target" commit -qm "add dangling link"
  printf '#!/bin/sh\ncase "$*" in *gone.json*) exit 1;; esac\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/dangling/.claude/gone.json"
  assert [ ! -e "$TEST_TMPDIR/nowhere.json" ]
}

@test "a subdirectory under a protected prefix is probed, not only files inside it" {
  target=$(wt subdir)
  mkdir -p "$target/.claude/custom-dir"
  echo '{}' >"$target/.claude/custom-dir/item.json"
  git -C "$target" add .claude/custom-dir/item.json
  git -C "$target" commit -qm "add custom-dir"
  printf '#!/bin/sh\nfor a in "$@"; do case "$a" in */custom-dir) exit 1;; esac; done\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/subdir/.claude/custom-dir"
  assert [ -f "$target/file.txt" ]
}

@test "a symlinked directory under a protected prefix is never descended into" {
  target=$(wt linkdir)
  outside_dir="$TEST_TMPDIR/outside-dir"
  mkdir -p "$outside_dir"
  echo '{}' >"$outside_dir/secret.json"
  touch -d '2001-01-01' "$outside_dir/secret.json" 2>/dev/null || touch -t 200101010000 "$outside_dir/secret.json"
  before=$(ls -l "$outside_dir/secret.json")
  ln -s "$outside_dir" "$target/.claude/ext"
  git -C "$target" add .claude/ext
  git -C "$target" commit -qm "add dir symlink"
  run_wr "$REPO" "$target"
  assert_success
  assert [ "$(ls -l "$outside_dir/secret.json")" = "$before" ]
}

@test "a non-ASCII file under a protected prefix is probed" {
  target=$(wt unicode)
  echo '{}' >"$target/.claude/café.json"
  git -C "$target" add "$target/.claude/café.json"
  git -C "$target" commit -qm "add unicode"
  printf '#!/bin/sh\ncase "$*" in *café.json*) exit 1;; esac\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/unicode/.claude/café.json"
  assert [ -f "$target/file.txt" ]
}

@test ".claude/.cc-writes is probed even though it is untracked" {
  target=$(wt ccwrites)
  : >"$target/.claude/.cc-writes"
  printf '#!/bin/sh\ncase "$*" in *.cc-writes*) exit 1;; esac\nexec /usr/bin/touch "$@"\n' >"$BIN_DIR/touch"
  chmod +x "$BIN_DIR/touch"
  run_wr "$REPO" "$target"
  rm -f "$BIN_DIR/touch"
  assert_failure
  assert_output --partial "/ccwrites/.claude/.cc-writes"
  assert [ -f "$target/file.txt" ]
}

@test "an unwritable admin dir is refused before the checkout is deleted" {
  # The removal's other half lives in the main checkout. An unwritable admin dir
  # would let the checkout be deleted and leave its .git/worktrees entry
  # stranded, so it is refused up front too — here the denial is real, not
  # stubbed.
  target=$(wt admin)
  chmod 500 "$REPO/.git/worktrees/admin"
  run_wr "$REPO" "$target"
  chmod 700 "$REPO/.git/worktrees/admin"
  assert_failure
  assert_output --partial "cannot write"
  assert [ -f "$target/file.txt" ]
  # The subshell around the probe's redirection is load-bearing: without it the
  # shell prints its own "Permission denied" ahead of the script's message.
  refute_output --partial "Permission denied"
  run git -C "$REPO" worktree list --porcelain
  assert_output --partial "branch-admin"
}

@test "an unwritable admin PARENT is refused too" {
  # Deleting the admin dir needs write permission on its PARENT, so that probe
  # carries its own weight — and the case above can't show it, since the child
  # failing short-circuits first. A mode-500 parent still admits writes to an
  # already-writable child, so only the parent trips.
  target=$(wt adminparent)
  chmod 500 "$REPO/.git/worktrees"
  run_wr "$REPO" "$target"
  chmod 700 "$REPO/.git/worktrees"
  assert_failure
  assert_output --partial "cannot write"
  assert [ -f "$target/file.txt" ]
  refute_output --partial "Permission denied"
}

@test "an unwritable directory nested in the admin tree is refused too" {
  # The admin entry is a tree, not a file: it holds logs/ and refs/. An
  # unwritable directory down there passes a probe that only checks the top, and
  # git then deletes the entire checkout before failing on it — the stranded
  # entry, reached through the probe meant to prevent it. Verified against real
  # git before this case was written.
  target=$(wt adminnested)
  chmod 500 "$REPO/.git/worktrees/adminnested/logs"
  run_wr "$REPO" "$target"
  chmod 700 "$REPO/.git/worktrees/adminnested/logs"
  assert_failure
  assert_output --partial "cannot write"
  assert [ -f "$target/file.txt" ]
  refute_output --partial "Permission denied"
}

@test "the main checkout is refused by git, never by the admin probe" {
  # Pointed at the main checkout there is no admin dir to strand, so the probe
  # must not run there at all — probing would write a scratch file into a tracked
  # working tree that other agents may be staging. An unwritable repo root is
  # what makes the difference observable: unguarded, the probe fails and blames
  # the repo root; guarded, git refuses the main worktree on its own terms.
  # Asserting on leftover files instead would prove nothing — the unguarded probe
  # cleans up after itself. Run from OUTSIDE the repo: with cwd inside it, the
  # cwd guard fires first and this case would pass without ever reaching the
  # admin probe.
  chmod 500 "$REPO"
  run_wr "$TEST_TMPDIR" "$REPO"
  chmod 700 "$REPO"
  assert_failure
  refute_output --partial "cannot write"
}

# ------------------------------------------------------------- the ordinary path

@test "a clean worktree is removed and its admin entry goes with it" {
  target=$(wt clean)
  run_wr "$REPO" "$target"
  assert_success
  assert [ ! -e "$target" ]
  # The entry, not just the directory: a removal that took the checkout and left
  # the .git/worktrees entry behind is the failure this whole script is built
  # around, and it is invisible to a test that only looks at the filesystem.
  run git -C "$REPO" worktree list --porcelain
  assert_success
  refute_output --partial "branch-clean"
}

# ---------------------------------------------------------- whose fault it is

@test "a tree the caller dirtied is refused without blaming the script" {
  # That misdirection is the bug this suite exists for, pointing the other way.
  target=$(wt dirty)
  echo scratch >"$target/untracked.txt"
  run_wr "$REPO" "$target"
  assert_failure
  assert_output --partial "could not remove"
  refute_output --partial "not your work"
}

@test "a removal that died part-way says the leftover is its own doing" {
  # git deletes what it can, takes the admin dir with it, and the leftover
  # reports "not a git repository" rather than listing its deletions.
  target=$(wt partial)
  chmod 500 "$target/sub"
  run_wr "$REPO" "$target"
  chmod 700 "$target/sub"
  assert_failure
  assert_output --partial "could not remove"
  assert_output --partial "not your work"
  assert_output --partial "finish it unsandboxed"
}

@test "a locked worktree fails intact, so the guidance must not fire" {
  # It fails with everything still intact, so the same guidance would be a false
  # accusation in the opposite direction.
  target=$(wt locked)
  git -C "$REPO" worktree lock "$target"
  run_wr "$REPO" "$target"
  git -C "$REPO" worktree unlock "$target"
  assert_failure
  assert_output --partial "could not remove"
  refute_output --partial "not your work"
}

@test "standing inside the target is refused before anything else happens" {
  # A subshell cannot cd the caller out of a directory it just deleted.
  target=$(wt inside)
  run_wr "$target" "$target"
  assert_failure 1
  assert_output --partial "cd out first"
  assert [ -f "$target/file.txt" ]
  # The refusal has to land ahead of every probe, so nothing may have run yet.
  refute_output --partial "cannot write"
}

# ------------------------------------------------------------------ the prune

@test "an already-rm -rf'd worktree is absorbed rather than reported as a failure" {
  target=$(wt stale)
  rm -rf "$target"
  run_wr "$REPO" "$target"
  assert_success
  run git -C "$REPO" worktree list --porcelain
  refute_output --partial "branch-stale"
}

@test "an unrelated stranded entry is pruned by the paired prune" {
  # The case above says nothing about the paired prune, because modern git's
  # `worktree remove` already drops the entry for a missing path all by itself —
  # assert on the entry the removal never touches. A worktree stranded by
  # something ELSE is the only thing the prune can be credited with, so strand
  # one and remove an unrelated worktree.
  git -C "$REPO" worktree add -q "$TEST_TMPDIR/ghost" -b branch-ghost
  rm -rf "$TEST_TMPDIR/ghost"
  target=$(wt bystander)
  run_wr "$REPO" "$target"
  assert_success
  run git -C "$REPO" worktree list --porcelain
  refute_output --partial "branch-ghost"
}

# ------------------------------------------------ the repo comes from the target
# `git worktree remove` resolves the registry from the cwd, so without the root
# pin a run from outside the repo, or from another repo, fails with "not a
# working tree" and leaves the checkout in place. The hook that calls this at
# session exit and a sibling worktree tearing this one down are both that shape.

@test "a worktree is removed from a cwd outside any repository" {
  target=$(wt outside)
  run_wr "$TEST_TMPDIR" "$target"
  assert_success
  assert [ ! -e "$target" ]
  run git -C "$REPO" worktree list --porcelain
  refute_output --partial "branch-outside"
}

@test "a worktree is removed from the checkout of a different repository" {
  git init -q -b main "$TEST_TMPDIR/other"
  git -C "$TEST_TMPDIR/other" commit -q --allow-empty -m other
  target=$(wt crossrepo)
  run_wr "$TEST_TMPDIR/other" "$target"
  assert_success
  assert [ ! -e "$target" ]
  run git -C "$REPO" worktree list --porcelain
  refute_output --partial "branch-crossrepo"
  # The other repo was never touched: its only entry is its own checkout.
  run git -C "$TEST_TMPDIR/other" worktree list --porcelain
  refute_output --partial "crossrepo"
}

@test "an rm -rf'd worktree is absorbed from the checkout of a different repository" {
  # A stale path cannot name its repo, so this run can only find the OTHER
  # repo, and it must fail rather than claim a teardown that never happened.
  git init -q -b main "$TEST_TMPDIR/other"
  git -C "$TEST_TMPDIR/other" commit -q --allow-empty -m other
  target=$(wt stalecross)
  rm -rf "$target"
  run_wr "$TEST_TMPDIR/other" "$target"
  assert_failure
  refute_output --partial "deleted branch"
  # The entry is still there for a run from the right repo to prune.
  run git -C "$REPO" worktree list --porcelain
  assert_output --partial "branch-stalecross"
}

@test "with no repository on either side the run is refused, not reported done" {
  run_wr "$TEST_TMPDIR" "$TEST_TMPDIR/nowhere"
  assert_failure 64
  assert_output --partial "not in a git repository"
}

# --------------------------------------------------------- populated submodules
# `git worktree remove` refuses any worktree with a POPULATED submodule, however
# clean it is: "working trees containing submodules cannot be moved or removed".
# Only --force gets through, and forcing destroys the submodule's objects — a
# linked worktree keeps its submodule gitdir under .git/worktrees/<name>/modules/,
# not the shared .git/modules/, so nothing survives to recover from. The script
# forces only behind two gates; these cases pin both, and the un-populated case
# pins that the refusal is what's detected, not the mere presence of a submodule.
# Every claim here was verified against real git before the cases were written.

mk_sub_fixture() { # sets SUBROOT
  SUBROOT="$TEST_TMPDIR/sup"
  cp -R "$BATS_FILE_TMPDIR/fixtures/sup" "$SUBROOT"
}

# swt <name> <populate|nopopulate> — linked worktree on the submodule fixture
swt() {
  git -C "$SUBROOT" worktree add -q "$TEST_TMPDIR/$1" -b "sub-$1" >/dev/null
  if [ "$2" = populate ]; then
    git -C "$TEST_TMPDIR/$1" -c protocol.file.allow=always submodule update --init -q
  fi
  echo "$TEST_TMPDIR/$1"
}

@test "a forced removal prints one success line, not a warning ahead of the work" {
  mk_sub_fixture
  target=$(swt oneline populate)
  run_wr "$SUBROOT" "$target"
  assert_success
  refute_output --partial "block a plain remove"
  assert_output --partial "removed $target (forced past"
}

@test "an unpopulated submodule is removed normally" {
  # Not the failing case — git removes it, so the script must not treat "repo has
  # submodules" as the trigger.
  mk_sub_fixture
  target=$(swt bare nopopulate)
  run_wr "$SUBROOT" "$target"
  assert_success
  assert [ ! -e "$target" ]
}

@test "a clean populated submodule with no stash is forced, and says why" {
  mk_sub_fixture
  target=$(swt clean populate)
  run_wr "$SUBROOT" "$target"
  assert_success
  assert [ ! -e "$target" ]
  assert_output --partial "forced past populated submodules: tree clean, no submodule stash"
  run git -C "$SUBROOT" worktree list --porcelain
  refute_output --partial "sub-clean"
}

@test "the force also runs in the target's repository, from a cwd outside it" {
  # The forced retry is a second removal, so it needs the same root pin as the
  # first — once the plain attempt is pinned, this is the call that would
  # otherwise fail after both gates had already passed.
  mk_sub_fixture
  target=$(swt outsideforce populate)
  run_wr "$TEST_TMPDIR" "$target"
  assert_success
  assert [ ! -e "$target" ]
  assert_output --partial "forced past populated submodules: tree clean, no submodule stash"
  run git -C "$SUBROOT" worktree list --porcelain
  refute_output --partial "sub-outsideforce"
}

@test "uncommitted work inside a submodule blocks the force" {
  # It surfaces in the SUPERPROJECT as ` M vendor/s`, so the cleanliness gate
  # already covers it — and forcing would delete it.
  mk_sub_fixture
  target=$(swt dirtysub populate)
  echo scratch >"$target/vendor/s/s.txt"
  run_wr "$SUBROOT" "$target"
  assert_failure
  assert [ -f "$target/file.txt" ]
  assert [ -f "$target/vendor/s/s.txt" ]
  assert_output --partial "tree is dirty"
  refute_output --partial "not your work"
}

@test "a stash inside a submodule blocks the force and survives it" {
  # A stash is invisible to `status --porcelain`, so cleanliness alone would wave
  # the force through and lose it. The submodule's gitdir is per-worktree, so
  # this stash is genuinely local to the worktree being removed.
  mk_sub_fixture
  target=$(swt stashsub populate)
  (cd "$target/vendor/s" && echo wip >s.txt && git stash -q)
  run git -C "$target" status --porcelain
  assert_output ""
  run_wr "$SUBROOT" "$target"
  assert_failure
  assert [ -f "$target/file.txt" ]
  assert_output --partial "stash that --force would destroy"
  run git -C "$target/vendor/s" stash list
  refute_output ""
}

@test "a stash inside a NESTED submodule blocks the force too" {
  # Its gitdir lands under the admin dir at
  # .git/worktrees/<name>/modules/<outer>/modules/<inner>, so it dies with the
  # force exactly like a first-level one — and a first-level-only `submodule
  # foreach` never sees it. Reproduced against real git before this case.
  git init -q -b main "$TEST_TMPDIR/leaf"
  echo leaf >"$TEST_TMPDIR/leaf/l.txt"
  git -C "$TEST_TMPDIR/leaf" add -A
  git -C "$TEST_TMPDIR/leaf" commit -qm leaf
  git init -q -b main "$TEST_TMPDIR/mid"
  echo mid >"$TEST_TMPDIR/mid/m.txt"
  git -C "$TEST_TMPDIR/mid" add -A
  git -C "$TEST_TMPDIR/mid" commit -qm mid
  git -C "$TEST_TMPDIR/mid" -c protocol.file.allow=always submodule add -q "$TEST_TMPDIR/leaf" deep
  git -C "$TEST_TMPDIR/mid" commit -qm adddeep

  nestroot="$TEST_TMPDIR/nest"
  git init -q -b main "$nestroot"
  echo top >"$nestroot/file.txt"
  git -C "$nestroot" add -A
  git -C "$nestroot" commit -qm fixture
  git -C "$nestroot" -c protocol.file.allow=always submodule add -q "$TEST_TMPDIR/mid" vendor/m
  git -C "$nestroot" commit -qm addmid

  target="$TEST_TMPDIR/nestwt"
  git -C "$nestroot" worktree add -q "$target" -b sub-nestwt
  git -C "$target" -c protocol.file.allow=always submodule update --init --recursive -q
  (cd "$target/vendor/m/deep" && echo wip >l.txt && git stash -q)
  assert [ -f "$target/vendor/m/deep/l.txt" ]
  run git -C "$target" status --porcelain
  assert_output ""

  run_wr "$nestroot" "$target"
  assert_failure
  assert [ -f "$target/file.txt" ]
  assert_output --partial "stash that --force would destroy"
  run git -C "$target/vendor/m/deep" stash list
  refute_output ""
}

# --------------------------------------------------- the branch half of teardown
# A merged branch is what the removal leaves behind, so the script deletes it —
# but only on PR-state evidence, and never at the cost of the removal itself.
# Every case here asserts exit 0: the checkout is already gone by the time that
# code runs, and a nonzero status would report a finished teardown as one to
# retry. The gate's verdicts are test/branch-remove.bats's; here one deleted and
# one kept case check the wiring, plus the two paths only this script takes.

@test "a branch whose PR merged this tip is deleted along with its stanza" {
  target=$(wt merged)
  git -C "$REPO" config branch.branch-merged.remote origin
  gh_says 0 "$(tip_of branch-merged) main"
  run_wr "$REPO" "$target"
  assert_success
  assert [ ! -e "$target" ]
  refute has_branch branch-merged
  assert_output --partial "deleted branch branch-merged"
  run git -C "$REPO" config --get branch.branch-merged.remote
  assert_failure
}

@test "an unreachable gh keeps the branch and still exits 0 with the worktree gone" {
  # The gate failing is not the same as the gate saying no, but the safe answer
  # is identical. This is the sandboxed and the unauthenticated case both, and it
  # is the one that decides whether this is usable unattended: it must not fail.
  target=$(wt nogh)
  gh_says 1
  run_wr "$REPO" "$target"
  assert_success
  assert [ ! -e "$target" ]
  assert has_branch branch-nogh
  assert_output --partial "could not reach gh"
  refute_output --partial "no merged PR"
}

@test "a detached HEAD never reaches the branch half at all" {
  # gh is primed to say "merged" here, so a script that asked anyway would delete
  # whatever it guessed.
  target=$(wt detached)
  git -C "$target" checkout -q --detach
  gh_says 0 "1 main"
  run_wr "$REPO" "$target"
  assert_success
  assert has_branch branch-detached
  refute_output --partial "branch"
}

@test "an rm -rf'd worktree still gets its branch tidied" {
  # The case this script exists to absorb. No tree is left to read the branch
  # from, but the admin entry still names it until the prune erases it — and this
  # is precisely the case where nobody is coming back to tidy the branch by hand.
  target=$(wt stalewt)
  stale_tip=$(tip_of branch-stalewt)
  rm -rf "$target"
  gh_says 0 "$stale_tip main"
  run_wr "$REPO" "$target"
  assert_success
  refute has_branch branch-stalewt
  assert_output --partial "deleted branch branch-stalewt"
  run git -C "$REPO" worktree list --porcelain
  refute_output --partial "branch-stalewt"
}

# ------------------------------------------------------------ argument handling

@test "an empty path is rejected rather than reported as a clean removal" {
  # Without the guard the removal fails, every later test finds nothing, and the
  # branch half exits 0 — a bogus invocation reported as a finished teardown.
  run_wr "$REPO" ""
  assert_failure 64
  assert_output --partial "name the worktree"
}
