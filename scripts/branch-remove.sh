#!/usr/bin/env bash
# Delete a local branch once a merged PR proves it is spent, or origin is shown
# to hold every commit on it, and clear the [branch "..."] stanza that outlives
# it.
#
#   scripts/branch-remove.sh [--check] [--reason-code] <branch> [root]
#
#   exit 0   deleted (or the branch was already gone and its stanza was cleared)
#   exit 3   kept, with the reason on stderr
#   exit 64  the caller named nothing deletable
#
# `--check` runs the merged-PR gate and stops before the delete: exit 0 means the
# tip landed on the default branch, exit 3 says why not, and exit 64 means there
# is no such branch (an unborn one included). It skips the
# checked-out refusal, because its caller (exit-worktree-guard.sh) asks about the
# branch of the worktree it is about to let go, which is checked out by design.
# `--reason-code` prefixes stderr refusals with a machine-readable `reason=<code>`
# line so callers like exit-worktree-guard.sh dispatch on a closed code set
# instead of scraping English prose.
#
# `root` defaults to the repo containing the cwd; a caller that has already torn
# down a worktree passes its own pinned root, because by then the cwd may be a
# directory that no longer exists.
#
# This is the branch half of teardown standing alone, for the case a worktree
# teardown cannot reach: a branch created, merged and deleted in the main
# checkout, where there is no worktree and so no teardown to hang it off.
#
# It exists because bare `git branch -d` is not a safe delete in a squash-merging
# repo, and fails in the direction that costs work. `-d` proves "merged" two ways
# and both are broken here: the ancestry test calls every squash-merged branch
# unmerged, since the squash builds a new commit the original is no ancestor of,
# so the ONLY test that ever passes is the fallback — does the branch match its
# upstream. That one ignores whether the work landed at all. A branch pushed but
# never merged matches its upstream and is deleted; so is one that merged and
# then took new commits. `-d` reports both as merged.
#
# So the gate here is PR state, and the tip has to match a head some merged PR
# actually merged INTO THE DEFAULT BRANCH — a name is not an identity, and a
# merge into the wrong base is not a merge at all for the purpose of deleting.
# Two exceptions need no PR, because deleting the local ref loses nothing: a tip
# already on origin's default branch, and a tip that origin's own copy of the
# branch holds right now. The second is not "landed", so --check ignores it. See
# the notes on each step below.

set -uo pipefail

say() { printf ' .. %s\n' "$1"; }
warn() { printf ' .. %s\n' "$1" >&2; }
cont() { printf '    %s\n' "$1" >&2; }
err() { printf ' !! %s\n' "$1" >&2; }

check=
reason_code=
while [ $# -gt 0 ]; do
  case "$1" in
    --check)
      check=1
      shift
      ;;
    --reason-code)
      reason_code=1
      shift
      ;;
    --)
      shift
      break
      ;;
    *) break ;;
  esac
done
emit_code() { [ -z "$reason_code" ] || printf 'reason=%s\n' "$1" >&2; }
# Under --check nothing is kept or deleted, and the stderr becomes a deny reason
# a model reads, so the delete advice is left out and the refusal is not "kept".
kept="kept branch"
[ -z "$check" ] || kept="branch"
fix() { [ -n "$check" ] || cont "$1"; }
branch="${1-}"
root="${2-}"

if [ -z "$root" ]; then
  # --git-common-dir, not --git-dir: in a linked worktree the latter is the admin
  # entry under .git/worktrees/<name>/, whose parent is not the repo root.
  common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
  if [ -z "$common" ]; then
    err "not inside a git repository — name one with the second argument"
    exit 64
  fi
  root=$(dirname "$common")
fi

if [ -z "$branch" ]; then
  err "name the branch to delete"
  exit 64
fi

# Does a [branch "..."] stanza exist for exactly this branch? Two wrong answers
# to avoid.
#
# A plain prefix match on `config --list --name-only` is ambiguous, because that
# listing flattens a subsection into the key: `branch.foo.bar.remote` — the
# stanza of the branch `foo.bar` — carries the prefix `branch.foo.`, so a guard
# for the branch `foo` matches it. Dots are legal in ref names. What
# disambiguates is that a config KEY name cannot contain a dot, so a line belongs
# to `foo` only when what follows `branch.foo.` has no dot in it. That is an
# exact string test, which is why this is awk and not a regex: a branch name may
# contain regex metacharacters, and escaping them is a second bug waiting to
# happen.
#
# Nor can the removal's own exit code answer it. Unsandboxed, git returns 128
# ("no such section") for a missing one — but it takes the config lock BEFORE
# checking existence, so in a session's own project repo, where the harness
# denies that write, a missing section and a denied removal both return 255.
# Branching on the code there would report "the sandbox denies that write" for a
# branch that simply does not exist — the same invented denial this script exists
# to remove, moved to a different case.
#
# `--local`, because the read has to have the same scope as the write it guards.
# `--remove-section` below writes the repository config; an unscoped listing also
# returns global and system entries, so a global `branch.<name>.*` — for a branch
# with no local ref — sends this down the residue path, the removal exits 128 for
# a section that was never in .git/config, and the script announces a sandbox
# denial that did not happen. That is the invented denial again, one scope over.
# Branch stanzas do not live in `--worktree` scope, so local is the whole of it.
has_stanza() { # branch
  git -C "$root" config --local --list --name-only 2>/dev/null | awk -v p="branch.$1." '
    index($0, p) == 1 && index(substr($0, length(p) + 1), ".") == 0 { found = 1; exit }
    END { exit !found }'
}

if ! git -C "$root" show-ref --quiet --verify "refs/heads/$branch"; then
  # A missing ref whose stanza is still there is not a missing branch — it is the
  # residue this script exists to prevent, left behind by an earlier sandboxed
  # `git branch -d` that took the ref and could not take the stanza. Clearing it
  # is the entire remaining job, so do that rather than reporting nothing to
  # delete and leaving the cruft in place.
  if [ -z "$check" ] && has_stanza "$branch"; then
    if git -C "$root" config --remove-section "branch.$branch" 2>/dev/null; then
      say "branch $branch was already gone — cleared the [branch] stanza it left"
      exit 0
    fi
    emit_code stanza_denied
    warn "branch $branch is already gone, but its [branch] stanza"
    cont "could not be cleared — the sandbox denies that write. Unsandboxed:"
    cont "  git -C $root config --remove-section branch.$branch"
    exit 3
  fi
  emit_code no_branch
  err "no branch named $branch in $root"
  exit 64
fi

# A checked-out branch cannot be deleted, and in the main checkout that is the
# likely mistake by a wide margin: asking to delete the branch you are standing
# on. git refuses on its own, but that refusal would surface below as "the delete
# did not take", which reads as a permission or sandbox problem rather than the
# simple thing it is. Checked ahead of the gh lookup so a doomed delete costs no
# network call.
held=$(git -C "$root" worktree list --porcelain | awk -v b="branch refs/heads/$branch" '
  /^worktree / { path = substr($0, 10) }
  $0 == b { print path; exit }')
if [ -n "$held" ] && [ -z "$check" ]; then
  emit_code checked_out
  warn "kept branch $branch — it is checked out at $held,"
  cont "so nothing can delete it. Switch away, or remove that worktree, first."
  exit 3
fi

# The end of every path that proves the branch spent: report under --check, else
# delete and clear the stanza. `$1` finishes "landed — …", `$2` finishes
# "deleted branch <b> — …", so each proof names itself in both messages.
finish() { # check-reason delete-reason
  if [ -n "$check" ]; then
    say "branch $branch landed — $1"
    exit 0
  fi

  # Trust the ref, not the exit status. The two disagree in the direction that
  # matters: a sandboxed delete removes refs/heads/<branch> and still returns 0
  # after failing to lock .git/config (see the stanza note below), so a 0 here
  # does not prove the branch is gone. A refusal is the honest case — it exits
  # nonzero and leaves the ref — so asking whether the ref survived answers both,
  # and is the only question that answers the first.
  git -C "$root" branch -D -- "$branch" >/dev/null 2>&1
  if git -C "$root" show-ref --quiet --verify "refs/heads/$branch"; then
    emit_code delete_failed
    warn "kept branch $branch — $2, but the delete"
    cont "did not take:"
    cont "  git -C $root branch -D $branch"
    exit 3
  fi
  say "deleted branch $branch — $2"

  # Repair code for one condition, and it looks dead until you know which. `git
  # branch -D` removes the [branch "..."] stanza itself, so with a writable
  # config there is nothing here to do and the check below finds nothing. The
  # exception is the sandbox: deleting the stanza needs a .git/config lock, the
  # harness denies exactly that write, and git downgrades the failure to a
  # warning and still exits 0 — leaving the ref gone and the stanza behind. That
  # is the state this clears, and the whole reason bare `git branch -d`
  # accumulates residue.
  #
  # The deny is anchored on the session's own project repo, not on every
  # .git/config, so against some other repo the write simply goes through. Hence
  # attempted rather than assumed to fail. When it does fail, say so and move on:
  # a stale stanza is inert cruft whose only effect is that a future branch of
  # the same name inherits its upstream, which is not worth failing a completed
  # delete over or asking for an unsandboxed re-run.
  #
  # has_stanza, not a prefix match and not the removal's exit code — see the
  # note on it above.
  if has_stanza "$branch" \
    && ! git -C "$root" config --remove-section "branch.$branch" 2>/dev/null; then
    warn "left [branch \"$branch\"] in .git/config — the sandbox denies"
    cont "that write. Harmless; clear it unsandboxed if you like:"
    cont "  git -C $root config --remove-section branch.$branch"
  fi
  exit 0
}

# Which branch is the default: origin/HEAD first because it is local and free.
# The ref is written at clone time and never refreshed, so it can name a branch
# that is no longer the default. The unsafe case is a default SWITCHED to another
# live branch: the stale name still matches PRs merged into it, so the PR gate
# below can delete a branch whose work never reached the current default. Nothing
# local detects that — asking gh on every delete would, at the cost of a second
# network call. Hence the refusals below name the SOURCE of the default, not just
# the name, so a wrong answer is diagnosable from the message.
#
# A RENAMED default is deliberately not characterised here. Which way it falls
# depends on whether GitHub rewrites baseRefName on already-merged PRs at rename
# time — match and the gate deletes, mismatch and it refuses everything,
# silently. GitHub documents retargeting OPEN pull requests and says nothing
# about merged ones, so that is unverified. Do not write an outcome here without
# testing it first.
tip=$(git -C "$root" rev-parse --verify --quiet "refs/heads/$branch")
default_src="origin/HEAD"
default=$(git -C "$root" symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null)
default=${default#origin/}

# A tip already on the remote default branch carries no commit the default
# lacks, so deleting it cannot lose work, and no PR is needed to prove that. It
# is the normal end of a scratch worktree: a branch made from main that never
# took a commit, and so never had a PR to find (#1035). Ancestry is trusted here
# only in this direction. The squash-merge problem in the header is ancestry
# calling a landed branch UNMERGED; a tip that IS an ancestor of the default is
# on it, whatever the merge style.
#
# The remote-tracking ref, not the local default: a local main can hold commits
# that were never pushed, and "on main" should mean the work is somewhere a
# deleted worktree cannot take with it. A stale remote-tracking ref only errs
# toward keeping.
if [ -n "$default" ] && [ -n "$tip" ] \
  && git -C "$root" merge-base --is-ancestor "$tip" "refs/remotes/origin/$default" 2>/dev/null; then
  finish "its tip is already on origin/$default" "its tip is already on origin/$default"
fi

# Does origin's copy of this branch hold the tip right now? If so the local ref
# is a spare copy, whatever the PR's state: the usual case is the branch a review
# fetched from someone else's open PR.
#
# This is not the upstream match the header warns about. `-d` compares against
# the remote-tracking ref, which still matches after the branch is deleted on
# origin, and then the local ref may be the last copy. This asks origin itself.
# It also claims less: the work is safe there, not that it landed.
#
# ls-remote matches its pattern against the tail of a ref name, so the exact name
# is picked out of the answer. When origin has moved past the tip, its commit is
# usually not local and ancestry has no answer, so the objects are fetched; the
# refspec names no destination and the empty refmap ignores any configured one (a
# mirror maps onto local branches), so no ref moves. Every failure (no network,
# no remote, a rewritten branch) falls through to the PR gate.
pushed=
origin_holds_tip() { # sets `pushed` to how the tip compares
  local ref="refs/heads/$branch" sha
  export GIT_TERMINAL_PROMPT=0
  sha=$(git -C "$root" ls-remote origin "$ref" 2>/dev/null </dev/null \
    | awk -v r="$ref" '$2 == r { print $1 }') || return 1
  [ -n "$sha" ] || return 1
  if [ "$sha" = "$tip" ]; then
    pushed="identical to origin, nothing unpushed"
    return 0
  fi
  if ! git -C "$root" cat-file -e "$sha^{commit}" 2>/dev/null; then
    git -C "$root" fetch --quiet --no-tags --no-recurse-submodules --refmap= \
      origin "$ref" >/dev/null 2>&1 </dev/null || return 1
  fi
  git -C "$root" merge-base --is-ancestor "$tip" "$sha" 2>/dev/null || return 1
  pushed="behind origin, nothing unpushed"
}

# Not under --check, which answers "did this land" for callers that would act on
# a yes; an open PR's branch is on origin and has not landed.
if [ -z "$check" ] && [ -n "$tip" ] && origin_holds_tip; then
  finish "" "$pushed"
fi

# Merge state comes from the PR, never from ancestry, for the reason in the
# header: a squash-merging repo makes `--is-ancestor` call every merged branch
# unmerged. That is also why the delete is -D and not -d — -d answers the
# question this gate exists to replace, and answers it wrongly.
#
# The lookup needs the network, and it is allowed to fail. Sandboxed there is no
# network at all; unattended there may be no gh auth; either way the answer is the
# same as "not merged" — keep the branch. A kept branch costs one `git branch -D`
# later, while a wrongly deleted one costs the work.
#
# Ask for head commits rather than a count, because a name is not an identity. A
# merged PR proves that *some* commit under this branch name landed; it says
# nothing about the commit the name points at now. Reuse the name for new work,
# or push more commits after the merge, and a count still reads "merged" while -D
# throws the new commits away. Comparing the tip against the OIDs merged PRs
# actually merged closes that, and costs nothing in the normal case: a
# squash-merge builds a new commit on the base and never touches the head ref, so
# the local tip still equals what the PR merged.
#
# `baseRefName` rides along on the same call, because `--state merged` does not
# filter by base: a stacked PR merged into its PARENT satisfies the state gate
# exactly like one merged into the default branch, and the tip test cannot
# separate them — a stacked PR's head OID is the branch tip, so it passes. The
# split has to happen here rather than server-side with `--base`, which gh does
# support: that would collapse "merged into a parent" into "no merged PR" and
# hand the stacked case a message about the wrong gate.
merged=$(cd "$root" 2>/dev/null && gh pr list --head "$branch" --state merged --json headRefOid,baseRefName --jq '.[] | "\(.headRefOid) \(.baseRefName)"' 2>/dev/null)
gh_rc=$?
# rc alone decides reachability. With this --jq an empty result is a legitimate
# answer — no merged PR — so folding emptiness into the failure test, as a
# `length` query could, would report a definite "not merged" as a gh that could
# not be reached.
if [ "$gh_rc" -ne 0 ]; then
  emit_code gh_unreachable
  warn "$kept $branch — could not reach gh to check whether it"
  cont "merged (no network sandboxed, or no auth)."
  fix "Delete it yourself once you know:"
  fix "  git -C $root branch -D $branch"
  exit 3
fi
if [ -z "$merged" ]; then
  emit_code no_merged_pr
  warn "$kept $branch — no merged PR has it as head"
  exit 3
fi

# The gh fallback for the default is only asked once there is something to
# compare it against, so the ordinary unmerged path never pays for it. This takes
# a `root` and is documented against any repo, so it cannot assume `main` — and
# the pr-list call above already proved the network is up, so the fallback is
# worth taking only when origin/HEAD is missing, never in preference to it.
if [ -z "$default" ]; then
  default_src="gh repo view"
  default=$(cd "$root" 2>/dev/null && gh repo view --json defaultBranchRef --jq .defaultBranchRef.name 2>/dev/null)
fi
if [ -z "$default" ]; then
  emit_code unknown_default
  warn "$kept $branch — could not tell which branch is the"
  cont "default, and without it a PR merged into a parent branch reads the same as one"
  cont "merged into the default. Point the ref at it and retry:"
  cont "  git -C $root remote set-head origin -a"
  exit 3
fi

# Membership, not "the newest PR" — that avoids depending on gh's ordering, and
# answers the reused-name case correctly: delete only if the tip is exactly a
# head some merged PR merged. The set is built from default-base PRs alone rather
# than gating on the base separately, because two separate tests both pass on a
# branch that has a parent-base PR at its current tip AND an older default-base
# PR — each test finds its own PR, and neither is the same PR.
#
# Here-strings rather than `printf | …`: this script sets pipefail, which the
# `sh` recipe it was ported from did not. A reader that exits early — `grep -q`
# on a match, or an awk with `exit` — kills the writer with SIGPIPE, and pipefail
# then turns a SUCCESSFUL match into status 141, which reads as "not found".
oids=$(awk -v d="$default" '$2 == d { print $1 }' <<<"$merged")
if ! grep -Fqx "$tip" <<<"$oids"; then
  # A merged PR whose head is this exact tip, merged somewhere other than the
  # default, is the stacked case and gets its own message: the branch really did
  # merge, so "merged at a different commit" would be a lie, and the parent has to be named
  # because it is what the caller has to wait on. Nothing here can tell whether
  # the parent has since landed — a squash rebuilds the child's commit again on
  # the way in, so the child's merged OID is never an ancestor of the default
  # branch no matter how the stack resolves. There is no check to reach for; the
  # wait is the answer.
  parent=$(awk -v d="$default" -v t="$tip" '$2 != d && $1 == t { print $2; exit }' <<<"$merged")
  if [ -n "$parent" ]; then
    emit_code merged_into_parent
    warn "$kept $branch — its PR merged into $parent, not"
    cont "$default (per $default_src), so the work has not reached $default."
    fix "Once $parent lands:"
    fix "  git -C $root branch -D $branch"
    exit 3
  fi
  # The tip differs from every head a default-base PR merged, and this gate
  # cannot tell which way: commits added after the merge, a PR rebased or pushed
  # to from elsewhere (the local copy then predates what merged), or a reused
  # name. The merged OID is often not local, so no ancestry test settles it here.
  # Name the shapes rather than guess one; the reader is deciding whether -D is safe.
  # Print both OIDs so that decision needs no second gh call: a merged head that
  # is local and an ancestor of the tip makes `git log <head>..<tip>` list
  # exactly what -D would discard, and one that is not local points at the
  # other two shapes.
  # Direction, when any merged head is local to ask about. Check every local
  # OID rather than stopping at the first, so gh's PR ordering never hides a
  # stricter match when a branch name had more than one merged PR:
  #   1. BEHIND any merged head: every commit on it is already in that PR.
  #   2. AHEAD of merged head(s): pick the closest ancestor (fewest unmerged commits).
  #   3. DIVERGED from a local merged head.
  #   4. No merged head is local: no direction line.
  dir_code="different_commit"
  direction=""
  behind_oid=""
  ahead_oid=""
  ahead_min=""
  diverged_oid=""
  for oid in $oids; do
    git -C "$root" cat-file -e "$oid^{commit}" 2>/dev/null || continue
    if git -C "$root" merge-base --is-ancestor "$tip" "$oid" 2>/dev/null; then
      behind_oid="$oid"
      break
    elif git -C "$root" merge-base --is-ancestor "$oid" "$tip" 2>/dev/null; then
      n=$(git -C "$root" rev-list --count "$oid..$tip" 2>/dev/null)
      if [ -z "$ahead_oid" ] || { [ -n "$n" ] && { [ -z "$ahead_min" ] || [ "$n" -lt "$ahead_min" ]; }; }; then
        ahead_oid="$oid"
        ahead_min="$n"
      fi
    elif [ -z "$diverged_oid" ]; then
      diverged_oid="$oid"
    fi
  done
  if [ -n "$behind_oid" ]; then
    dir_code="tip_behind"
    direction="this tip is BEHIND merged head $behind_oid: every commit on it is already in that PR"
  elif [ -n "$ahead_oid" ]; then
    dir_code="tip_ahead"
    direction="this tip is AHEAD of merged head $ahead_oid by ${ahead_min:-some} commit(s) no PR merged"
  elif [ -n "$diverged_oid" ]; then
    dir_code="tip_diverged"
    direction="this tip and merged head $diverged_oid have DIVERGED"
  fi
  merged_heads=$(paste -sd' ' - <<<"$oids")
  merged_heads=${merged_heads:-none into $default}
  emit_code "$dir_code"
  warn "$kept $branch — a PR with this name merged, but at a"
  cont "different commit than this tip: the branch gained commits after the merge,"
  cont "the PR was rebased or updated elsewhere, or the name was reused. Either way"
  cont "-D could discard commits no PR merged."
  cont "  merged head(s): $merged_heads"
  cont "  this tip:       $tip"
  [ -z "$direction" ] || cont "  $direction"
  fix "Check, then:"
  fix "  git -C $root branch -D $branch"
  exit 3
fi

finish "its tip is the head of a PR merged into $default" "its PR merged"
