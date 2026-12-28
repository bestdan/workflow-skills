#!/usr/bin/env bats

setup() { setup_test; }
teardown() { teardown_test; }
load test_helper

# A candidate with no effort or speed is dispatched with whatever the launcher
# runs at: child threads that inherited high effort and fast mode used up a
# week of Codex quota (2026-12-28).
@test "every routing-table candidate names an effort and normal speed" {
  matrix="$REPO_ROOT/skills/select-coder/matrix.md"
  rows="$(sed -n '/^## Routing table/,/^## Models by backend/p' "$matrix" | grep '^| `')"
  specs="$(grep -oE '`(codex|opus|agy):[^`]+`[^(|]*(\([^)]*\))?' <<<"$rows")"

  # 8 labels with candidates: 7 rows of three, and verification-sensitive with two.
  [ "$(wc -l <<<"$specs" | tr -d ' ')" -eq 23 ]
  run grep -vE '\((low|medium|high|xhigh|max), normal\)$' <<<"$specs"
  assert_output ''
}
