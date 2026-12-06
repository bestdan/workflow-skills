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
# --body-file`). Two failures read the same from here (#1011): a parallel
# worker's body pushed onto the wrong PR, which links that worker's issue, and
# a closing keyword written by accident ("says to close #989"), which GitHub
# links as a closing issue and closes on merge. Both show up as a closing set
# that differs from the task's, and neither is visible in the command that
# wrote the body, which exits 0.
#
# Issues are compared as `<owner>/<name>#<n>`, parsed from each reference's
# URL, so a same-numbered issue in another repository never passes as this one.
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
      sed -n '2,13p' "$0"
      exit 0
      ;;
    *) usage "unknown argument: $1" ;;
  esac
done

case "$pr" in
  '' | *[!0-9]*) usage "--pr must be a PR number" ;;
esac
case "$repo" in
  */*) ;;
  *) usage "--repo must be <owner>/<name>" ;;
esac

# Normalise every expected ref to <owner>/<name>#<n>.
want=""
for ref in ${expected[@]+"${expected[@]}"}; do
  case "$ref" in
    *[!0-9]*)
      num="${ref##*#}"
      own="${ref%#*}"
      case "$ref" in *#*) ;; *) usage "--expect '$ref' is neither <n> nor <owner/name>#<n>" ;; esac
      case "$own" in */*) ;; *) usage "--expect '$ref' is neither <n> nor <owner/name>#<n>" ;; esac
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

# stdout only: gh writes notices to stderr even on success, and they are not JSON.
errf="$(mktemp "${TMPDIR:-/tmp}/pr-closing-check.XXXXXX")" || exit 4
trap 'rm -f "$errf"' EXIT
if ! raw="$(gh pr view "$pr" --repo "$repo" --json closingIssuesReferences 2>"$errf")"; then
  echo "pr-closing-check: could not read PR #$pr in $repo: $(cat "$errf")" >&2
  exit 4
fi
# A reference URL is https://github.com/<owner>/<name>/issues/<n>.
if ! have="$(jq -r '.closingIssuesReferences[].url
    | capture("^https://[^/]+/(?<o>[^/]+)/(?<r>[^/]+)/issues/(?<n>[0-9]+)$")
    | "\(.o)/\(.r)#\(.n)" | ascii_downcase' <<<"$raw" 2>&1)"; then
  echo "pr-closing-check: unreadable closingIssuesReferences on PR #$pr: $have" >&2
  exit 4
fi
have="$(printf '%s\n' "$have" | sed '/^$/d' | sort -u)"

if [ "$have" = "$want" ]; then
  echo "PR #$pr closes exactly: ${want:-nothing}" | tr '\n' ' ' | sed 's/ $//'
  echo
  exit 0
fi

extra="$(comm -13 <(printf '%s\n' "$want" | sed '/^$/d') <(printf '%s\n' "$have" | sed '/^$/d'))"
missing="$(comm -23 <(printf '%s\n' "$want" | sed '/^$/d') <(printf '%s\n' "$have" | sed '/^$/d'))"
echo "PR #$pr closes the wrong set of issues:"
for i in $extra; do echo "  unexpected: $i"; done
for i in $missing; do echo "  missing: $i"; done
exit 1
