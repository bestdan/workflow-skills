#!/usr/bin/env bash
# test-task-dashboard-epic-graph.sh — hermetic tests for the task-dashboard's
# epic blocking graph model (epic_graph.py): layering, outside stubs, task
# states, cycle breaking, row ordering and layout time at the measured scale.
#
# Wraps scripts/test_task_dashboard_epic_graph.py (stdlib unittest). No acli,
# twg or gh runs. It runs under uv rather than bare python3 because the
# dashboard needs Python 3.11 and the python3 on a stock macOS box may be 3.9.
#
# Run directly: bash scripts/test-task-dashboard-epic-graph.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec uv run --no-project --python ">=3.11" python "$ROOT/scripts/test_task_dashboard_epic_graph.py"
