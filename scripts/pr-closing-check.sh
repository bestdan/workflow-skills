#!/usr/bin/env bash
# pr-closing-check.sh — assert a PR closes exactly the issues it should.
#
# Usage: scripts/pr-closing-check.sh --pr <n> --repo <owner/name> [--expect <ref>]...
#   <ref>  an issue number in --repo (`12`) or `<owner/name>#<n>` for another
#          repository. No --expect means the PR must close nothing at all.
#
#   exit 0  the PR's closingIssuesReferences is exactly the expected set
#   exit 1  it is not; stdout names each unexpected and each missing issue
#   exit 2  usage error; no gh call was made
#   exit 4  the PR could not be read, so there is no verdict
#
# Why: run it after every write of a PR body (`gh pr create`, `gh pr edit
# --body-file`). Two failures read the same from here: a parallel
# worker's body pushed onto the wrong PR, which links that worker's issue, and
# a closing keyword written by accident ("says to close #989"), which GitHub
# links as a closing issue and closes on merge. Both show up as a closing set
# that differs from the task's, and neither is visible in the command that
# wrote the body, which exits 0.
#
# Issues are compared as `<owner>/<name>#<n>`, parsed from each reference's
# URL, so a same-numbered issue in another repository never passes as this one.
#
# GitHub updates closingIssuesReferences some seconds after a body write
# (measured: still the old set straight after `gh pr edit`, the
# new one 20s later). So a mismatch is re-read every $PR_CLOSING_POLL seconds
# (default 5) for up to $PR_CLOSING_WAIT seconds (default 60) before it is
# reported. The lag cuts the other way too: straight after an edit, a stale but
# correct set would pass a crossed body, and straight after `gh pr create` with
# no --expect, a still-empty set would pass a body that closes an issue. So a
# match counts only once $PR_CLOSING_SETTLE seconds (default 25) have passed
# since the first read; a lag longer than that can still pass a stale set.
set -uo pipefail

usage() {
  echo "pr-closing-check: $*" >&2
  echo "usage: pr-closing-check.sh --pr <n> --repo <owner/name> [--expect <n>|<owner/name>#<n>]..." >&2
  exit 2
}

pr=""
repo=""
expected=()
while [ $# -gt 0 ]; do
  case "$1" in
    --pr)
      [ $# -ge 2 ] || usage "--pr needs a value"
      pr="$2"
      shift 2
      ;;
    --repo)
      [ $# -ge 2 ] || usage "--repo needs a value"
      repo="$2"
      shift 2
      ;;
    --expect)
      [ $# -ge 2 ] || usage "--expect needs a value"
      expected+=("$2")
      shift 2
      ;;
    -h | --help)
      sed -n '2,11p' "$0"
      exit 0
      ;;
    *) usage "unknown argument: $1" ;;
  esac
done

case "$pr" in
  '' | *[!0-9]*) usage "--pr must be a PR number" ;;
esac
is_repo() {
  # Exactly two non-empty components of GitHub name characters: <owner>/<name>.
  case "$1" in
    */*/* | /* | */ | *[!A-Za-z0-9._/-]*) return 1 ;;
    */*) return 0 ;;
    *) return 1 ;;
  esac
}
is_repo "$repo" || usage "--repo must be <owner>/<name>"

# Normalise every expected ref to <owner>/<name>#<n>.
want=""
for ref in ${expected[@]+"${expected[@]}"}; do
  case "$ref" in
    *[!0-9]*)
      num="${ref##*#}"
      own="${ref%#*}"
      case "$ref" in *#*) ;; *) usage "--expect '$ref' is neither <n> nor <owner/name>#<n>" ;; esac
      is_repo "$own" || usage "--expect '$ref' is neither <n> nor <owner/name>#<n>"
      case "$num" in '' | *[!0-9]*) usage "--expect '$ref' is neither <n> nor <owner/name>#<n>" ;; esac
      ;;
    '') usage "--expect needs a value" ;;
    *)
      num="$ref"
      own="$repo"
      ;;
  esac
  want="$want$(printf '%s#%s' "$own" "$num" | tr '[:upper:]' '[:lower:]')"$'\n'
done
want="$(printf '%s' "$want" | sed '/^$/d' | sort -u)"

wait_s="${PR_CLOSING_WAIT:-60}"
poll_s="${PR_CLOSING_POLL:-5}"
settle_s="${PR_CLOSING_SETTLE:-25}"
case "$wait_s$poll_s$settle_s" in *[!0-9]*) usage "PR_CLOSING_WAIT, PR_CLOSING_POLL and PR_CLOSING_SETTLE must be whole seconds" ;; esac
[ "$wait_s" -ge "$settle_s" ] || wait_s="$settle_s"

# stdout only: gh writes notices to stderr even on success, and they are not JSON.
errf="$(mktemp "${TMPDIR:-/tmp}/pr-closing-check.XXXXXX")" || exit 4
trap 'rm -f "$errf"' EXIT

read_set() {
  # Sets $have to the PR's closing set, one ref per line; exits 4 if unreadable.
  local raw
  if ! raw="$(gh pr view "$pr" --repo "$repo" --json closingIssuesReferences 2>"$errf")"; then
    echo "pr-closing-check: could not read PR #$pr in $repo: $(cat "$errf")" >&2
    exit 4
  fi
  if [ -z "$raw" ]; then
    echo "pr-closing-check: gh printed nothing for PR #$pr in $repo" >&2
    exit 4
  fi
  # A reference URL is https://github.com/<owner>/<name>/issues/<n>; any other
  # shape is an error, never a silently dropped reference.
  if ! have="$(jq -r '.closingIssuesReferences[].url
      | (capture("^https://[^/]+/(?<o>[^/]+)/(?<r>[^/]+)/issues/(?<n>[0-9]+)$")
        // error("unexpected issue URL: \(.)"))
      | "\(.o)/\(.r)#\(.n)" | ascii_downcase' <<<"$raw" 2>&1)"; then
    echo "pr-closing-check: unreadable closingIssuesReferences on PR #$pr: $have" >&2
    exit 4
  fi
  have="$(printf '%s\n' "$have" | sed '/^$/d' | sort -u)"
}

waited=0
while :; do
  read_set
  if [ "$have" = "$want" ]; then
    # An early match may be the pre-write set; keep reading until it settles.
    if [ "$waited" -ge "$settle_s" ] || [ "$poll_s" -eq 0 ]; then
      echo "PR #$pr closes exactly: ${want:-nothing}" | tr '\n' ' ' | sed 's/ $//'
      echo
      exit 0
    fi
    until_s="$settle_s"
  else
    [ "$waited" -lt "$wait_s" ] && [ "$poll_s" -gt 0 ] || break
    until_s="$wait_s"
  fi
  step="$poll_s"
  [ $((until_s - waited)) -lt "$step" ] && step=$((until_s - waited))
  sleep "$step"
  waited=$((waited + step))
done

extra="$(comm -13 <(printf '%s\n' "$want" | sed '/^$/d') <(printf '%s\n' "$have" | sed '/^$/d'))"
missing="$(comm -23 <(printf '%s\n' "$want" | sed '/^$/d') <(printf '%s\n' "$have" | sed '/^$/d'))"
echo "PR #$pr closes the wrong set of issues:"
for i in $extra; do echo "  unexpected: $i"; done
for i in $missing; do echo "  missing: $i"; done
exit 1
