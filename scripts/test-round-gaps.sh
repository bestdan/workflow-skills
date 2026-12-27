#!/usr/bin/env bash
set -eu
exec python3 "$(dirname "$0")/test_round_gaps.py"
