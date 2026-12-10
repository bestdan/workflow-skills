#!/usr/bin/env bash
# test-co-review-trial-wiring.sh — co-review's SKILL.md carries the four
# repo-access trial hooks and stays under its line ceiling. Wraps
# scripts/test_co_review_trial_wiring.py (stdlib unittest, reads only the repo).
#
# Run directly: bash scripts/test-co-review-trial-wiring.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/test_co_review_trial_wiring.py"
