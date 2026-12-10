#!/usr/bin/env bash
# Claude Code WorktreeRemove hook: tear a hook-created worktree down through
# scripts/worktree-remove.sh, so the lifecycle worktree-create-hook.sh opens
# closes without a prompt.
#
# What this hook can and cannot reach. The harness dispatches WorktreeRemove
# from exactly three places: the ExitWorktree tool, the interactive exit
# dialog, and a forced background-job delete. A `claude -p` session that exits
# while still inside a worktree fires SessionEnd and nothing else, and both of
# the harness's own sweeps skip a hook-created worktree by construction — one
# only scans .claude/worktrees/, the other returns early when the worktree is
# hook-based. So this hook closes the interactive and explicit-exit paths; it
# does NOT close unattended accumulation, which needs a sweeper. Verified
# against Claude Code 2.1.260 by probing the hook and reading the shipped
# binary; see bestdan/dotfiles#677.
#
# The payload carries `worktree_path` plus the common fields; there is no
# `reason` field, whatever the public docs say. Every keep below exits 1, which
# the hooks reference defines as a failed removal when the directory survives,
# and which Claude Code 2.1.300 reports as "could not remove it — kept at
# <path>". An exit-0 keep read as "Exited and removed" (observed 2.1.260 and
# for exit 0 since), so the exit code is the only signal the caller gets; every
# keep also prints its reason, and keep() below decides whether the manual
# clear-up command follows it.
#
# ExitWorktree's remove cannot check a hook-supplied worktree before
# dispatching: a hook-based session records no start commit, so it refuses with
# "Could not verify worktree state" until the caller passes
# discard_changes: true, which skips the check. On both paths
# worktree-remove.sh's own dirty refusal is the gate: the interactive exit
# dialog counts uncommitted files and warns before the user picks remove, but
# does not block it. See skills/worktree-teardown/SKILL.md.
#
# Hooks run unsandboxed — `gh` is authenticated and api.github.com is
# reachable from here — so worktree-remove.sh's merged-PR branch gate and its
# write probes all work. That gate keeps the branch unless a merged PR's head
# is the branch's current tip, which at session exit it usually is not: the
# worktree goes, the work does not.
#
# Covered by test/worktree-remove-hook.bats.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "$0")" && pwd -P)

say() { printf 'worktree-remove: %s\n' "$1" >&2; }

# A keep is a failure to the harness, not a success: the hooks reference says
# "any non-zero exit code makes worktree removal fail if the directory still
# exists afterward" (https://code.claude.com/docs/en/hooks, WorktreeRemove), and
# only a non-zero exit lets ExitWorktree report "could not remove it" instead of
# "removed". The reason comes first, then how to clear the tree by hand, in
# one of three forms. A tree this session owns gets the worktree-remove.sh
# command. A tree another session may hold (no stamp, no session_id, a
# different or `shared` owner) gets the same command with a warning to wait
# until no other session is using it, since that removal is what the
# ownership gate refuses to do on its own. A path this hook never created
# (root unresolved, outside the root, not a linked worktree) gets no command.
#   keep <reason> [own|others|none]   (default none: no command unless a caller
#   has established whose tree it is)
keep() {
  local clear
  say "$1"
  case "${2:-none}" in
    own)
      clear="$(printf '%q' "$script_dir/worktree-remove.sh") $(printf '%q' "$path")"
      say "the worktree was NOT removed. To clear it, run from outside it: $clear"
      ;;
    others)
      clear="$(printf '%q' "$script_dir/worktree-remove.sh") $(printf '%q' "$path")"
      say "the worktree was NOT removed. Clear it only once no other session is using it: $clear"
      ;;
    *) say "the worktree was NOT removed." ;;
  esac
  exit 1
}

# One pass over the payload, same shape as the create hook's reader.
payload=$(python3 -c '
import json, sys
d = json.load(sys.stdin)
for k in ("worktree_path", "session_id"):
    v = d.get(k) or ""
    print(str(v).replace("\n", " "))
')
path=$(sed -n 1p <<<"$payload")
session=$(sed -n 2p <<<"$payload")

if [[ -z "$path" ]]; then
  say 'payload carried no worktree_path'
  exit 1
fi

# Already gone — the job is done, and saying so as a failure would report a
# finished teardown as one to retry.
real=$(cd -- "$path" 2>/dev/null && pwd -P) || true
if [[ -z "$real" ]]; then
  exit 0
fi

# --- ownership gates -------------------------------------------------------
# This hook is configured plugin-wide, so it is handed every worktree the
# harness removes, including ones created by hand or by some other tool. Each
# gate below answers "did worktree-create-hook.sh make this, for this session?"
# and a no keeps the worktree. A kept worktree costs one
# `scripts/worktree-remove.sh` later; a wrongly removed one costs the checkout.

# The same resolver the create hook used, run from the worktree so a repo-local
# config is read from the repo this worktree belongs to.
configured=$(cd -- "$real" && "$script_dir/worktree-config.sh" root) || {
  keep "keeping $path — the worktree root could not be resolved" none
}
parent=$(cd -- "$configured" 2>/dev/null && pwd -P) || true
if [[ -z "$parent" || "$real" != "$parent"/*/* ]]; then
  keep "keeping $path — not under $configured/<repo>/, so this hook did not create it" none
fi

gitdir=$(git -C "$real" rev-parse --path-format=absolute --git-dir 2>/dev/null) || true
common=$(git -C "$real" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || true
if [[ -z "$gitdir" || -z "$common" || "$gitdir" == "$common" ]]; then
  keep "keeping $path — not a linked worktree" none
fi

# --- ownership gate --------------------------------------------------------
# Check ownership BEFORE the prefix/branch gates so the three phases are
# monotonic: unmanaged paths (above) get no removal command, trees another
# session may hold (here) are always refused on ownership with the
# wait-for-other-sessions wording, and the branch/prefix gates below only ever
# run on a worktree this session is proven to own.
#
# The collision this closes: worktree-create-hook.sh deliberately hands an
# existing worktree back rather than refusing a re-used name, so two sessions
# can share one checkout, and one session's exit would delete the other's live
# working tree. The create hook stamps a session id only on the worktree it
# actually created; a hand-back to a different session rewrites the marker to
# the sticky `shared`, which matches nothing here, and a hand-back of an
# unmarked worktree leaves it unmarked. So the three keeps below cover every
# shared tree, and a worktree predating this scheme is kept as well.
owner_file="$gitdir/claude-session-owner"
owner=$(cat -- "$owner_file" 2>/dev/null) || true
if [[ -z "$owner" ]]; then
  keep "keeping $path — no session owner recorded, so it predates this hook" others
fi
# Ownership is the gate on a destructive operation, so an unidentifiable
# session is a refusal, not a pass. A payload with no session_id would
# otherwise skip the comparison and tear down a worktree a live session owns.
if [[ -z "$session" ]]; then
  keep "keeping $path — payload carried no session_id, so ownership cannot be checked" others
fi
if [[ "$owner" != "$session" ]]; then
  keep "keeping $path — owned by session $owner, not $session" others
fi

# --- owned-worktree invariants ---------------------------------------------
# This session is the sole owner; offering the manual clear command on a keep
# here is safe. worktree-create-hook.sh names the directory and the branch
# together — a branch that no longer matches means someone re-pointed the
# checkout, and this hook has no business guessing what they meant.
prefix=$(cd -- "$real" && "$script_dir/worktree-config.sh" prefix) || {
  keep "keeping $path — the branch prefix could not be resolved" own
}
expected="$prefix$(basename -- "$real")"
branch=$(git -C "$real" symbolic-ref --quiet --short HEAD 2>/dev/null) || true
if [[ "$branch" != "$expected" ]]; then
  keep "keeping $path — on ${branch:-a detached HEAD}, not $expected" own
fi

# --- teardown --------------------------------------------------------------
# worktree-remove.sh refuses to remove the worktree its caller is standing in,
# and this hook's own cwd IS the worktree (verified: the probe logged PWD as
# the target). So run it from the main checkout.
root=$(dirname -- "$common")
cd -- "$root"
exec "$script_dir/worktree-remove.sh" "$real"
