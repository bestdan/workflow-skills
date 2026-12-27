#!/usr/bin/env bash
# coreview-preflight.sh — run co-review's three pre-flights for one mode and
# say what to do next.
#
# co-review runs preflight-cwd.sh, preflight-freshness.sh and
# preflight-conflict.sh before any reviewer is dispatched. Which arguments
# each takes, and what each verdict means, depends on the mode and on
# --non-interactive. This script owns that table, so the caller makes one call
# and acts on one line.
#
# Usage:
#   scripts/coreview-preflight.sh --mode default --head <headRefName> --base <baseRefName>
#       [--remote <name>] [--head-sha <oid>] [--non-interactive] [--after-route] [--no-handoff]
#   scripts/coreview-preflight.sh --mode local --base <branch> [--non-interactive]
#   scripts/coreview-preflight.sh --mode post --pr <n> --repo <owner/name> [--non-interactive]
#
#   --mode          default (your own PR), local (the working tree), or post
#                   (someone else's PR).
#   --head          the PR's head branch. Required for --mode default.
#   --base          the base branch. Required for default and local.
#   --remote        remote the base lives on, for the conflict check only:
#                   the head and freshness checks stay on origin, where a
#                   fork PR's head lives. Default: origin. --mode default only.
#   --head-sha      the PR's head commit (headRefOid), --mode default only.
#                   Lets a clean detached linked worktree already at that
#                   commit switch onto the head branch in place.
#   --pr, --repo    the PR to ask GitHub about. Required for --mode post.
#   --after-route   this is the re-run from the tree a `route` action entered.
#                   A non-ok verdict stops unless --no-handoff enables
#                   read-only review.
#   --no-handoff    the session cannot move to a different worktree. If the
#                   PR branch is not established here, continue read-only;
#                   with --non-interactive, end the run as a hard error.
#                   --mode default only.
#
# What runs, by mode:
#
#   step        default                      local                     post
#   cwd         preflight-cwd --ref <head>   preflight-cwd             preflight-cwd
#   freshness   --ref <head>                 --ref <base>              skipped
#   conflict    --base <base>                --base <base> --ref HEAD  gh pr view mergeable
#
# `--ref HEAD` under local is required, not cosmetic: preflight-conflict.sh
# defaults --ref to the current branch, which exits 2 on the detached HEAD a
# --local review may be standing on.
#
# The siblings' own lines (CWD:, ROUTE:, FRESHNESS:, CONFLICT:, and MERGEABLE:
# for post) pass through to stdout. The last line is the decision:
#
#   0  PREFLIGHT: action=proceed mode=<m> [warn=<csv>]
#      Continue the run. Record each warn= token in the run summary.
#   0  PREFLIGHT: action=review-read-only mode=default reason=no-handoff
#      Attended only. Review the pinned PR in chat. Defer fixes and
#      checkout checks.
#   1  PREFLIGHT: action=stop mode=<m> reason=<r> log="<text>"
#      Interactive only. Stop and tell the user <text>; for `stale` offer
#      `git pull --ff-only`, for `conflicting` offer to rebase. Never do
#      either yourself.
#   3  PREFLIGHT: action=route mode=default reason=<enter-name|enter-path>
#      The PR's branch is not checked out here. The ROUTE: line above names the
#      EnterWorktree argument. Enter it, then re-run with --after-route.
#   4  PREFLIGHT: action=hard-error mode=<m> reason=<r> log="<text>"
#      --non-interactive only. Log <text> and end the run.
#   2  usage error, or a sibling script's usage error.
#
# The decisions:
#
#   cwd non-ok + --no-handoff: review-read-only when attended, skipping branch
#                       checks that only apply to a writable PR checkout.
#                       Unattended it is a hard error (no-handoff): the
#                       read-only review posts no stamp or status.
#   cwd foreign/absent  default: reach-pr-branch.sh picks the route (with
#                       --no-add under --non-interactive). `here` continues,
#                       `enter-name` routes. `switch-here` (needs --head-sha)
#                       runs `git switch <head>` in this tree, re-checks, and
#                       continues with warn=switched-here, unattended too.
#                       `enter-path` routes when attended and is a hard error
#                       unattended, since entering a path needs an approval.
#                       `none` stops.
#   cwd unknown         default: stops, because step 12 pushes the current
#                       branch and the tree was never established. local and
#                       post warn (cwd-unknown); nothing is pushed there. post
#                       warns the same way outside any git checkout.
#   freshness stale     stops when attended. Unattended it warns (stale): the
#                       auto-pilot caller runs its own freshness gate.
#   freshness unknown   warns (freshness-unknown).
#   conflict            default and local stop; unattended, a hard error.
#   conflict unknown    warns (conflict-unknown).
#   post mergeable      CONFLICTING or DIRTY warns (post-conflicting). UNKNOWN
#                       or a failed gh call is queried once more, then warns
#                       (mergeable-unknown).
#
# Network: the freshness and conflict checks, reach-pr-branch.sh's fetch and
# post's gh call all need it. Run unsandboxed.
#
# COREVIEW_PREFLIGHT_DIR overrides where the sibling scripts are found, and
# COREVIEW_PREFLIGHT_REQUERY_S the wait before post's second query (default
# 5); both exist for the tests.
set -uo pipefail

DIR="${COREVIEW_PREFLIGHT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
REQUERY_S="${COREVIEW_PREFLIGHT_REQUERY_S:-5}"

mode=""
head=""
base=""
remote=""
head_sha=""
pr=""
repo=""
ni=0
after_route=0
no_handoff=0

usage() {
  echo "coreview-preflight: $*" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --mode | --head | --base | --remote | --head-sha | --pr | --repo)
      [ $# -ge 2 ] || usage "$1 needs a value"
      case "$1" in
        --mode) mode="$2" ;;
        --head) head="$2" ;;
        --base) base="$2" ;;
        --remote) remote="$2" ;;
        --head-sha) head_sha="$2" ;;
        --pr) pr="$2" ;;
        --repo) repo="$2" ;;
      esac
      shift 2
      ;;
    --non-interactive)
      ni=1
      shift
      ;;
    --after-route)
      after_route=1
      shift
      ;;
    --no-handoff)
      no_handoff=1
      shift
      ;;
    *) usage "unknown argument: $1" ;;
  esac
done

case "$mode" in
  default)
    [ -n "$head" ] || usage "--mode default needs --head"
    [ -n "$base" ] || usage "--mode default needs --base"
    ;;
  local) [ -n "$base" ] || usage "--mode local needs --base" ;;
  post)
    [ -n "$pr" ] || usage "--mode post needs --pr"
    [ -n "$repo" ] || usage "--mode post needs --repo"
    ;;
  *) usage "--mode must be default, local or post" ;;
esac
if [ -n "$remote" ] && [ "$mode" != default ]; then
  usage "--remote is for --mode default only"
fi

if [ -n "$head_sha" ] && [ "$mode" != default ]; then
  usage "--head-sha is for --mode default only"
fi

if [ "$no_handoff" = 1 ] && [ "$mode" != default ]; then
  usage "--no-handoff is for --mode default only"
fi

warns=""
add_warn() { warns="${warns:+$warns,}$1"; }

# finish <action> [reason] [log] — print the decision line and exit.
finish() {
  local line="PREFLIGHT: action=$1 mode=$mode"
  [ -n "${2:-}" ] && line="$line reason=$2"
  [ -n "$warns" ] && line="$line warn=$warns"
  # Escape \ and " so a quoted path or an odd branch name cannot end log=
  # early.
  [ -n "${3:-}" ] && line="$line log=\"$(printf '%s' "$3" | sed 's/\\/\\\\/g; s/"/\\"/g')\""
  echo "$line"
  case "$1" in
    proceed | review-read-only) exit 0 ;;
    stop) exit 1 ;;
    route) exit 3 ;;
    *) exit 4 ;;
  esac
}

# blocked <reason> <log> — a stop when attended, a hard error unattended.
blocked() {
  if [ "$ni" = 1 ]; then finish hard-error "$1" "$2"; fi
  finish stop "$1" "$2"
}

# step <cmd...> — run a sibling, pass its stdout through, and keep its exit
# status in $rc and its last stdout line in $last.
step() {
  local out
  out="$("$@")"
  rc=$?
  [ -n "$out" ] && printf '%s\n' "$out"
  last="$(printf '%s\n' "$out" | tail -n 1)"
}

sibling_failed() {
  echo "coreview-preflight: $1 exited $rc" >&2
  exit 2
}

# --- working directory ------------------------------------------------------
if [ "$mode" = default ]; then
  step "$DIR/preflight-cwd.sh" --ref "$head"
else
  step "$DIR/preflight-cwd.sh"
fi
if [ "$no_handoff" = 1 ] && { [ "$rc" = 1 ] || [ "$rc" = 3 ]; }; then
  # Unattended, a read-only review fixes nothing and posts no stamp or status,
  # so a caller would take a finished run for a reviewed PR. End it instead.
  if [ "$ni" = 1 ]; then
    finish hard-error no-handoff "$head is not checked out in this session's tree and it cannot move to one; re-run /co-review attended or from the PR's worktree"
  fi
  finish review-read-only no-handoff
fi
case "$rc" in
  0) ;;
  1)
    verdict="$(printf '%s\n' "$last" | sed -n 's/^CWD: \([a-z]*\).*/\1/p')"
    if [ "$after_route" = 1 ]; then
      blocked cwd-not-reached "$verdict: the tree entered is still not on $head"
    fi
    no_add=""
    [ "$ni" = 1 ] && no_add=1
    step "$DIR/reach-pr-branch.sh" --ref "$head" ${no_add:+--no-add} ${head_sha:+--commit "$head_sha"}
    # reach-pr-branch.sh quotes the path; drop the quotes for the log text.
    path="$(printf '%s\n' "$last" | sed -n 's/.* path="\{0,1\}\(.*[^"]\)"\{0,1\} ref=.*/\1/p')"
    case "$last" in
      "ROUTE: here "*) ;;
      "ROUTE: switch-here "*)
        if ! git switch "$head" >&2; then
          blocked route-none "$verdict: git switch $head failed in this tree"
        fi
        step "$DIR/preflight-cwd.sh" --ref "$head"
        if [ "$rc" != 0 ]; then
          blocked cwd-not-reached "$verdict: switched, but the tree is still not on $head"
        fi
        add_warn switched-here
        ;;
      "ROUTE: enter-name "*) finish route enter-name ;;
      "ROUTE: enter-path "*)
        if [ "$ni" = 1 ]; then
          finish hard-error route-enter-path \
            "$verdict: $head is checked out at $path; re-run /co-review from there"
        fi
        finish route enter-path
        ;;
      "ROUTE: none reason=needs-path "*)
        blocked route-none "$verdict: $head needs a worktree at $path; re-run /co-review attended"
        ;;
      "ROUTE: none "*)
        blocked route-none "$verdict: no route to $head ($(printf '%s\n' "$last" | sed -n 's/.*reason=\([^ ]*\).*/\1/p'))"
        ;;
      *) sibling_failed reach-pr-branch.sh ;;
    esac
    ;;
  3)
    if [ "$mode" = default ]; then
      blocked cwd-unknown "unknown: could not establish the working tree"
    fi
    add_warn cwd-unknown
    ;;
  *)
    # Post mode reads nothing from the tree, so it may start outside a checkout.
    if [ "$mode" != post ]; then sibling_failed preflight-cwd.sh; fi
    add_warn cwd-unknown
    ;;
esac

# --- freshness --------------------------------------------------------------
if [ "$mode" != post ]; then
  ref="$head"
  [ "$mode" = local ] && ref="$base"
  step "$DIR/preflight-freshness.sh" --ref "$ref"
  case "$rc" in
    0) ;;
    1)
      if [ "$ni" = 1 ]; then
        add_warn stale
      else
        finish stop stale "stale: $ref is behind its remote; update it (git pull --ff-only), then re-run /co-review"
      fi
      ;;
    3) add_warn freshness-unknown ;;
    *) sibling_failed preflight-freshness.sh ;;
  esac
fi

# --- conflict ---------------------------------------------------------------
if [ "$mode" = post ]; then
  mergeable() {
    gh pr view "$pr" --repo "$repo" --json mergeable,mergeStateStatus \
      --jq '.mergeable + " " + .mergeStateStatus' 2>/dev/null
  }
  state="$(mergeable)" || state=""
  case "$state" in
    "" | UNKNOWN*)
      sleep "$REQUERY_S"
      state="$(mergeable)" || state=""
      ;;
  esac
  echo "MERGEABLE: ${state:-gh-failed}"
  case "$state" in
    CONFLICTING* | *" DIRTY") add_warn post-conflicting ;;
    MERGEABLE*) ;;
    *) add_warn mergeable-unknown ;;
  esac
else
  if [ "$mode" = local ]; then
    step "$DIR/preflight-conflict.sh" --base "$base" --ref HEAD
  else
    step "$DIR/preflight-conflict.sh" --base "$base" ${remote:+--remote "$remote"}
  fi
  case "$rc" in
    0) ;;
    1) blocked conflicting "conflicting: rebase onto $base, then re-run /co-review" ;;
    3) add_warn conflict-unknown ;;
    *) sibling_failed preflight-conflict.sh ;;
  esac
fi

finish proceed
