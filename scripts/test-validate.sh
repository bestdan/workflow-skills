#!/usr/bin/env bash
# test-validate.sh — fixture-based tests for scripts/validate.py's task-file
# checks: missing required fields, expires shape, and the check-5 expired
# computation (expires < today AND status non-terminal), plus the explicit
# task_dir argument that fixes the consumer-repo path bug (validate.py must
# validate the *passed* dir, not always fall back to this plugin's own
# dev_docs/tasks).
#
# Builds fixture task directories under a temp dir (mktemp -d) so nothing
# pollutes the repo, runs validate.py against each, and asserts on its
# plain-text `path: message` output.
#
# Run directly: bash scripts/test-validate.sh

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/validate.py"

# A bare `mktemp -d` ignores $TMPDIR on macOS (see scripts/lint-mktemp.sh), so
# use a $TMPDIR template, falling back to
# repo-local, where a sandboxed git init can't copy its hook templates.
BASE="$(mktemp -d "${TMPDIR:-/tmp}/validate-test.XXXXXX" 2>/dev/null \
  || mktemp -d "$ROOT/.validate-test.XXXXXX")"
trap 'rm -rf "$BASE"' EXIT
# Canonicalize to the physical path (mktemp -d can land under macOS's
# /var -> /private/var symlink) and stop git's upward repo-discovery walk at
# BASE, so a git op inside a fixture dir can never resolve to the caller's
# repo when the mktemp fallback above lands BASE inside this checkout. If the
# cd fails, exit rather than falling through with an empty BASE (which would
# make every later "$BASE/x" resolve to a root-relative /x).
BASE="$(cd "$BASE" && pwd -P)" || exit 2
export GIT_CEILING_DIRECTORIES="$BASE"

# A developer's global/system git config leaks into these fixture repos too:
# core.hooksPath (whose pre-commit hook blocks commits to main, and git init
# names the initial branch main) can silently veto fixture commits, and
# init.templateDir/commit.gpgsign/aliases are other injection routes. Pin the
# config env instead of nulling it, so `git init` still deterministically
# produces branch "main" on stock upstream git. GIT_CONFIG_COUNT/PARAMETERS are
# command-scope env config that outranks GIT_CONFIG_GLOBAL, and GIT_DIR/
# GIT_INDEX_FILE/etc are exported by git into every hook subprocess — so a
# check.sh invoked from a pre-commit hook would otherwise hand fixture `git
# add` calls the caller's repo/index. GIT_AUTHOR_*/GIT_COMMITTER_* outrank the
# gitconfig [user] pin above and are exported into hook and `git rebase -x`
# subprocesses. Unset the lot so no inherited env can redirect a fixture git op
# the same way the ceiling above blocks discovery. This is the explicit list,
# not `unset $(git rev-parse --local-env-vars)`: that dynamic form fails open —
# a missing or broken git yields empty output, the error is swallowed, and
# this line (whose whole purpose is to run before git is trusted) would
# silently grant zero isolation.
unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT \
  GIT_OBJECT_DIRECTORY GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_GRAFT_FILE \
  GIT_INDEX_FILE GIT_NO_REPLACE_OBJECTS GIT_REPLACE_REF_BASE GIT_PREFIX GIT_SHALLOW_FILE \
  GIT_COMMON_DIR GIT_TEMPLATE_DIR \
  GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_AUTHOR_DATE \
  GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL GIT_COMMITTER_DATE
printf '[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n' >"$BASE/gitconfig"
export GIT_CONFIG_GLOBAL="$BASE/gitconfig"
export GIT_CONFIG_SYSTEM=/dev/null

fail=0
pass_count=0
fail_count=0

ok() {
  pass_count=$((pass_count + 1))
  echo "  ✔ $1"
}

bad() {
  fail_count=$((fail_count + 1))
  fail=1
  echo "  ✘ $1" >&2
}

assert_contains() {
  # assert_contains <description> <haystack> <needle>
  if [ "${2#*"$3"}" != "$2" ]; then
    ok "$1"
  else
    bad "$1 (did not find '$3')"
  fi
}

assert_not_contains() {
  # assert_not_contains <description> <haystack> <needle>
  if [ "${2#*"$3"}" = "$2" ]; then
    ok "$1"
  else
    bad "$1 (unexpectedly found '$3')"
  fi
}

write_task() {
  # write_task <path> <frontmatter-body>
  local path="$1" fm="$2"
  mkdir -p "$(dirname "$path")"
  {
    echo "---"
    printf '%s\n' "$fm"
    echo "---"
    echo
    echo "body"
  } >"$path"
}

make_plugin_fixture() {
  # make_plugin_fixture <dir> — the smallest plugin tree validate.py accepts
  # without unrelated errors. Copies validate.py into <dir>/scripts so ROOT
  # (Path(__file__).resolve().parent.parent) resolves to <dir> — this is how
  # the plugin-root-path check (which always runs against ROOT, unlike the
  # task-file checks above) gets exercised against a fixture instead of this
  # plugin's own tree. Callers add a single command md file under
  # <dir>/commands/ and must keep README.md's counts in sync with it.
  local dir="$1"
  mkdir -p "$dir/scripts" "$dir/skills" "$dir/agents" "$dir/dev_docs/tasks" \
    "$dir/commands" "$dir/.claude-plugin"
  cp "$SCRIPT" "$dir/scripts/validate.py"
  if [ -f "$ROOT/scripts/validate.py.lock" ]; then
    cp "$ROOT/scripts/validate.py.lock" "$dir/scripts/validate.py.lock"
  fi
  cat >"$dir/.claude-plugin/plugin.json" <<'JSON'
{
  "name": "fixture-plugin",
  "version": "1.0.0",
  "description": "fixture plugin for validate.py tests"
}
JSON
  cat >"$dir/.claude-plugin/marketplace.json" <<'JSON'
{
  "description": "fixture marketplace",
  "plugins": [
    { "name": "fixture-plugin", "version": "1.0.0", "description": "fixture plugin for validate.py tests" }
  ]
}
JSON
  cat >"$dir/README.md" <<'MD'
This fixture plugin has 0 skills, 1 command, and 0 subagents.
MD
}

# --- Task-file checks over an explicit task_dir ---------------------------
# One task dir and one run for every card check: each card is reported on its
# own `path: message` line, so the cards cannot mask one another. The run uses
# a plugin fixture's copy of validate.py, whose own dev_docs/tasks holds a card
# of its own, so the same run shows that an explicit dir REPLACES the default
# root rather than adding to it (the consumer-repo path bug).
DIR_P="$BASE/default-root"
make_plugin_fixture "$DIR_P"
printf -- '---\ndescription: fixture command\n---\n\nbody\n' >"$DIR_P/commands/cmd.md"
write_task "$DIR_P/dev_docs/tasks/default-root-card.md" "priority: low
size: 1
status: new
created: 2020-01-01
source_branch: x
related_files: [a.md]
expires: 2099-01-01"

DIR_T="$BASE/explicit-tasks"
write_task "$DIR_T/missing-title.md" "priority: low
size: 1
status: new
created: 2020-01-01
source_branch: x
related_files: [a.md]
expires: 2099-01-01"
write_task "$DIR_T/expired-open.md" "title: Expired and still open
priority: low
size: 1
status: new
created: 2020-01-01
source_branch: x
related_files: [a.md]
expires: 2020-02-01"
write_task "$DIR_T/expired-done.md" "title: Expired but done
priority: low
size: 1
status: done
created: 2020-01-01
source_branch: x
related_files: [a.md]
expires: 2020-02-01"
# An unquoted timestamp parses as a datetime: rejected, not crashed.
write_task "$DIR_T/ts-expires.md" "title: Timestamp expires
priority: low
size: 1
status: new
created: 2020-01-01
source_branch: x
related_files: [a.md]
expires: 2020-02-01T12:00:00"

out_t="$(uv run "$DIR_P/scripts/validate.py" "$DIR_T" 2>&1)"
assert_contains "missing required field is flagged" "$out_t" "missing-title.md: missing required field 'title'"
assert_contains "expired non-terminal card is flagged" "$out_t" "expired-open.md: expired:"
assert_not_contains "expired but done card is not flagged" "$out_t" "expired-done.md: expired:"
assert_contains "unquoted timestamp expires reported as invalid ISO date" "$out_t" "ts-expires.md: expires"
assert_not_contains "explicit dir: does NOT validate the default dev_docs/tasks" "$out_t" \
  "default-root-card.md"

# --- Default (no arg): validates ROOT/dev_docs/tasks ----------------------
# Against the fixture above, never this repo's own tree:
# which cards are checked in here is not something a test may depend on.
out_default="$(uv run "$DIR_P/scripts/validate.py" 2>&1)"
assert_contains "no-arg default validates ROOT/dev_docs/tasks" "$out_default" \
  "dev_docs/tasks/default-root-card.md: missing required field 'title'"

# --- Fixture (d): a clean explicit dir exits 0 ----------------------------
DIR_D="$BASE/consumer-repo-tasks"
write_task "$DIR_D/distinctive-consumer-card.md" "title: Distinctive consumer card
priority: low
size: 1
status: new
created: 2020-01-01
source_branch: x
related_files: [a.md]
expires: 2099-01-01"

out_d="$(uv run "$SCRIPT" "$DIR_D" 2>&1)"
exit_d=$?
assert_contains "explicit dir: this repo's own plugin structural checks still ran" "$out_d" "validate.py"
if [ "$exit_d" -eq 0 ]; then
  ok "explicit dir: clean fixture card exits 0"
else
  bad "explicit dir: clean fixture card should exit 0, got $exit_d"
fi

# --- Fixture (e/h/m): references and shell blocks the checks must pass ------
# One clean plugin, one run. Each command file holds one case; a clean run
# prints no finding at all, so a false positive in any of them shows up as a
# named `commands/<case>.md: line N` line and as a non-zero exit.
#   e.md — a ${CLAUDE_PLUGIN_ROOT}/<path> reference that resolves.
#   h.md — a handler that shells out to a typed file instead of inlining logic.
#   m.md — the dev_docs/ references the check must NOT flag: a real shipped
#          doc, a tree the skill creates in the *consumer's* repo (absent here
#          by design), and a ${CLAUDE_PLUGIN_ROOT}-prefixed path, which belongs
#          to the plugin-root check and must not be reported twice.
DIR_E="$BASE/clean-plugin"
make_plugin_fixture "$DIR_E"
echo "This fixture plugin has 0 skills, 3 commands, and 0 subagents." >"$DIR_E/README.md"
echo "#!/bin/sh" >"$DIR_E/scripts/real-thing.sh"
echo "#!/usr/bin/env python3" >"$DIR_E/scripts/helper.py"
echo "a real shipped doc" >"$DIR_E/dev_docs/real.md"
cat >"$DIR_E/commands/e.md" <<'MD'
---
description: fixture command
---

Run `${CLAUDE_PLUGIN_ROOT}/scripts/real-thing.sh` to do the thing.
MD
cat >"$DIR_E/commands/h.md" <<'MD'
---
description: fixture command
---

Call the helper instead of inlining the loop:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/helper.py" --repo "<repo>"
```
MD
cat >"$DIR_E/commands/m.md" <<'MD'
---
description: fixture command
---

Read dev_docs/real.md, or [the same doc by relative link](../dev_docs/real.md).

A link may carry a title, which is not part of the path:
[the same doc, titled](../dev_docs/real.md "details").

Cards live in dev_docs/tasks/<slug>.md and config in
dev_docs/tasks/.task-config.yml; the ledger is dev_docs/co-review/ and the
tutorial walks dev_docs/research/onboarding/decisions.md. None of those exist
in this repo, and none of them should be flagged. A placeholder in a relative
link is skipped too: [a card](../dev_docs/tasks/<slug>.md).

The plugin-root form is owned by the other check: ${CLAUDE_PLUGIN_ROOT}/dev_docs/real.md
MD

out_e="$(uv run "$DIR_E/scripts/validate.py" 2>&1)"
rc_e=$?
assert_not_contains "resolving plugin-root and dev_docs references are not flagged" "$out_e" \
  "does not exist"
assert_not_contains "a handler that shells out to a typed file is clean" "$out_e" \
  "control-flow statements"
assert_not_contains "consumer-repo dev_docs tree is not flagged" "$out_e" "dev_docs/tasks"
assert_not_contains "resolving relative dev_docs link is clean" "$out_e" "does not resolve"
if [ "$rc_e" -eq 0 ]; then
  ok "clean references and shell blocks: exits 0"
else
  bad "clean references and shell blocks: should exit 0, got $rc_e"
fi

# --- Fixture (f): stale ${CLAUDE_PLUGIN_ROOT}/<path> reference is flagged ---
# Also covers the three no-false-positive cases: a bare (unprefixed) script
# path, a placeholder with <angle-bracket> segments under a parent that does
# not exist, and a valid reference immediately followed by a sentence-ending
# period.
DIR_F="$BASE/plugin-root-fail"
make_plugin_fixture "$DIR_F"
echo "#!/bin/sh" >"$DIR_F/scripts/real-thing.sh"
cat >"$DIR_F/commands/cmd.md" <<'MD'
---
description: fixture command
---

Missing script: `${CLAUDE_PLUGIN_ROOT}/scripts/does-not-exist.sh`.

Bare reference (not flagged): scripts/something-absent.sh

Placeholder (not flagged): `${CLAUDE_PLUGIN_ROOT}/nonexistent/<name>.sh`

End of sentence (not flagged): see ${CLAUDE_PLUGIN_ROOT}/scripts/real-thing.sh.
MD

out_f="$(uv run "$DIR_F/scripts/validate.py" 2>&1)"
rc_f=$?
assert_contains "stale plugin-root reference names the file and line" "$out_f" \
  "cmd.md: line 5: \${CLAUDE_PLUGIN_ROOT}/scripts/does-not-exist.sh does not exist"
if [ "$rc_f" -eq 1 ]; then
  ok "stale plugin-root reference: exits 1"
else
  bad "stale plugin-root reference: should exit 1, got $rc_f"
fi
assert_not_contains "bare (unprefixed) script reference is not flagged" "$out_f" \
  "something-absent.sh does not exist"
# The placeholder sits under a parent that does NOT exist in the fixture, so a
# regex that truncated the match at "<" would report `nonexistent/` here. An
# assertion on the full "<name>.sh does not exist" string would pass whatever
# the code did, since that string can never be emitted.
assert_not_contains "placeholder under a missing parent is not flagged" "$out_f" \
  "nonexistent"
assert_not_contains "end-of-sentence reference is not flagged" "$out_f" \
  "real-thing.sh does not exist"

# --- Fixture (f2): bare commands/handlers/ path in a command body -----------
# A prefixed path and a **/ Glob fallback pass; a bare path inside a handler
# file is not checked, since handler files are never substituted.
DIR_F2="$BASE/bare-handler-path"
make_plugin_fixture "$DIR_F2"
mkdir -p "$DIR_F2/commands/handlers"
cat >"$DIR_F2/commands/handlers/real.md" <<'MD'
Bare inside a handler (not flagged): commands/handlers/other.md
MD
cat >"$DIR_F2/commands/cmd.md" <<'MD'
---
description: fixture command
---

Read `commands/handlers/real.md`.

Prefixed (not flagged): `${CLAUDE_PLUGIN_ROOT}/commands/handlers/real.md`

Glob (not flagged): `**/commands/handlers/real.md`

Unbraced (not flagged): "$CLAUDE_PLUGIN_ROOT/commands/handlers/real.md"
MD
mkdir -p "$DIR_F2/skills/x"
cat >"$DIR_F2/skills/x/SKILL.md" <<'MD'
---
name: x
description: fixture skill
---

Read `commands/handlers/real.md`.
MD

out_f2="$(uv run "$DIR_F2/scripts/validate.py" 2>&1)"
rc_f2=$?
assert_contains "bare handler path in a command body is flagged" "$out_f2" \
  "cmd.md: line 5: names commands/handlers/... by a bare relative path"
assert_not_contains "prefixed and Glob handler paths are not flagged" "$out_f2" \
  "cmd.md: line 7"
assert_not_contains "Glob handler path is not flagged" "$out_f2" "cmd.md: line 9"
assert_not_contains "unbraced prefix is not flagged" "$out_f2" "cmd.md: line 11"
assert_contains "bare handler path in a skill body is flagged" "$out_f2" \
  "skills/x/SKILL.md: line 6: names commands/handlers/... by a bare relative path"
assert_not_contains "bare path in a handler file is not flagged" "$out_f2" \
  "handlers/real.md"
if [ "$rc_f2" -eq 1 ]; then
  ok "bare handler path: exits 1"
else
  bad "bare handler path: should exit 1, got $rc_f2"
fi

# --- Fixture (g): a fenced shell block carrying real logic is flagged ------
# Also covers the two shapes that must NOT be flagged: a guarded one-liner
# (one control-flow statement is still legible inline), and a prose "prompt
# payload" wearing a bash fence, which is where an unanchored keyword match
# produces false positives — repo-pr-execute.md scores 11 hits that way with
# zero lines of shell in it.
DIR_G="$BASE/shell-logic-fail"
make_plugin_fixture "$DIR_G"
cat >"$DIR_G/commands/cmd.md" <<'MD'
---
description: fixture command
---

Guarded one-liner (not flagged):

```bash
if [ -z "$REPO" ]; then REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner); fi
```

A prompt payload (not flagged — English, not shell):

```bash
claude --remote "Read the task file.
if the acceptance criteria are unclear, ask.
for each file you touch, run the tests.
while the gate is red, keep going."
```

Real logic (flagged):

```bash
CURSOR=""
while :; do
  RESP=$(gh api graphql -f query="$Q" -F cursor="$CURSOR")
  for n in $(echo "$RESP" | jq -r '.data[]'); do
    echo "$n"
  done
  CURSOR=$(echo "$RESP" | jq -r '.pageInfo.endCursor')
done
```

A single multi-line construct (not flagged — one opener):

```bash
if [ -z "$REPO" ]; then
  REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
fi
```
MD

out_g="$(uv run "$DIR_G/scripts/validate.py" 2>&1)"
rc_g=$?
assert_contains "shell logic block names the file, line and count" "$out_g" \
  "cmd.md: line 22: fenced shell block carries 2 control-flow statements"
assert_contains "shell logic block points at the fix" "$out_g" \
  "move the logic to a typed file"
if [ "$rc_g" -eq 1 ]; then
  ok "fenced shell logic: exits 1"
else
  bad "fenced shell logic: should exit 1, got $rc_g"
fi
# Line 7 is the one-liner's block, line 13 the prompt payload's. Asserting on
# the line numbers is what distinguishes "the right block was flagged" from
# "something was flagged" — a check that flagged all three would still satisfy
# the assertions above.
assert_not_contains "guarded one-liner is not flagged" "$out_g" "cmd.md: line 7"
assert_not_contains "prose prompt payload is not flagged" "$out_g" "cmd.md: line 13"
# The threshold's own boundary: ONE multi-line construct (1 opener + 1 bare
# terminator) must pass. Without this case the `> SHELL_OPENER_MAX` half of the
# predicate is untested — the other three blocks are all decided by the
# terminator clause alone, so dropping the opener threshold left the suite green
# (verified by mutation).
assert_not_contains "a single multi-line construct is not flagged" "$out_g" "cmd.md: line 35"

# --- Fixture (g2): a pipeline with no control flow is flagged ---------------
# A pipeline with no control flow: no if/for/while, so fixture (g)'s opener count
# sees nothing, yet the block shipped four defects. Each benign block below is
# one of the shapes a raw `|` count flags in the real tree — pipes inside a
# quoted jq or regex string, a `<a|b|c>` placeholder, a `|| true` fallback — and
# the 2-pipe block is the threshold's own boundary.
DIR_G2="$BASE/shell-pipeline-fail"
make_plugin_fixture "$DIR_G2"
cat >"$DIR_G2/commands/cmd.md" <<'MD'
---
description: fixture command
---

```bash
refs=$(git ls-remote --heads origin) || exit 1
echo "$refs" | grep "task-<n>$" | cut -f2 | sed 's|refs/heads/||'
```

```bash
gh pr list --json headRefName --jq '[.[] | .headRefName | select(. != "") | ascii_downcase]'
python3 helper.py encode --priority <urgent|high|medium|low|none> --exclude 'hold|block|wait'
gh label create task-claim 2>/dev/null || true # a | b | c in a comment
```

```bash
gh issue list --json number | jq -r '.[].number' | sort -n
```

```bash
n=$(gh issue view 1 --json number | jq .number) || exit 1
```

```bash
claude --remote "Pipe the list | filter it | sort it | and report.
|| exit is prose here too."
```

```bash
jq . <in.json | sort | uniq | head >out.txt
```

```bash
cat <<'EOF'
| a | b |
| c | d |
EOF
```

```bash
x=$(a | b) || return 1
```

```bash
n=$((1 << 2))
a | b | c | d
```

```bash
echo "x <<EOF" # <<EOF
a | b | c | d
```

```bash
gh pr list --json number | jq . || true
```

```bash
refs="$(git ls-remote | grep x | cut -f2 | sed 's|a|b|')"
```

```bash
gh pr list |# a | b | c
```

```bash
cat <<-XX
	| a | b | c |
	XX
a | b | c | d
```

```bash
cat <<XX
a | b | c | d
```
MD

out_g2="$(uv run "$DIR_G2/scripts/validate.py" 2>&1)"
rc_g2=$?
assert_contains "a 3-pipe block is flagged by line, with its count" "$out_g2" \
  "cmd.md: line 5: fenced shell block carries 3 pipes (max 2)"
assert_contains "a pipe plus an exit guard is flagged" "$out_g2" \
  "cmd.md: line 20: fenced shell block pipes a result and handles an exit status"
if [ "$rc_g2" -eq 1 ]; then
  ok "fenced shell pipeline: exits 1"
else
  bad "fenced shell pipeline: should exit 1, got $rc_g2"
fi
assert_not_contains "quoted, placeholder and fallback pipes are not flagged" "$out_g2" \
  "cmd.md: line 10"
assert_not_contains "a 2-pipe pipeline is not flagged" "$out_g2" "cmd.md: line 16"
assert_not_contains "pipes inside a prompt payload are not flagged" "$out_g2" \
  "cmd.md: line 24"
assert_contains "pipes between a redirect pair are still counted" "$out_g2" \
  "cmd.md: line 29: fenced shell block carries 3 pipes"
assert_not_contains "pipes in a heredoc body are not flagged" "$out_g2" \
  "cmd.md: line 33"
assert_contains "a pipe plus a return guard is flagged" "$out_g2" \
  "cmd.md: line 40: fenced shell block pipes a result and handles an exit status"
assert_contains "a shift is not a heredoc that hides later pipes" "$out_g2" \
  "cmd.md: line 44: fenced shell block carries 3 pipes"
assert_contains "a quoted or commented <<EOF is not a heredoc" "$out_g2" \
  "cmd.md: line 49: fenced shell block carries 3 pipes"
assert_not_contains "a pipe with a || true fallback is not flagged" "$out_g2" \
  "cmd.md: line 54"
assert_contains "pipes in a double-quoted \$(...) are counted" "$out_g2" \
  "cmd.md: line 58: fenced shell block carries 3 pipes"
assert_not_contains "a comment right after a pipe is not counted" "$out_g2" \
  "cmd.md: line 62"
assert_contains "a <<- heredoc ends at its tab-indented terminator" "$out_g2" \
  "cmd.md: line 66: fenced shell block carries 3 pipes"
assert_contains "an unterminated heredoc keeps its lines" "$out_g2" \
  "cmd.md: line 73: fenced shell block carries 3 pipes"

# --- crush reviewer asset drift ---------------------------------------
# CRUSH_MD/CRUSH_ASSET in validate.py are fixed ROOT-relative paths (they
# check the real files, not a parameterized target), so exercising them needs
# a fixture with a real skills/co-review/SKILL.md present — otherwise the
# fixture's own skill-directory and README-count checks fire as unrelated
# noise on top of whatever this section is testing. One fixture serves every
# case below: the asset is the same in all of them, and each case rewrites the
# whole of crush.md before its run, so no case sees another's prose.
DIR_CR="$BASE/crush-roster"
make_plugin_fixture "$DIR_CR"
mkdir -p "$DIR_CR/skills/co-review/reviewers/assets"
cat >"$DIR_CR/skills/co-review/SKILL.md" <<'MD'
---
description: fixture co-review skill
---

body
MD
cat >"$DIR_CR/commands/cmd.md" <<'MD'
---
description: fixture command
---

body
MD
echo "This fixture plugin has 1 skill, 1 command, and 0 subagents." >"$DIR_CR/README.md"
cat >"$DIR_CR/skills/co-review/reviewers/assets/crush-readonly.json" <<'JSON'
{
  "$schema": "https://charm.land/crush.json",
  "options": {
    "disabled_tools": ["agent", "bash", "lsp_foo", "lsp_bar"]
  }
}
JSON

# The version gate's pin lives in the gate script, always v0.92.0 here.
echo 'CRUSH_VERSION = "crush version v0.92.0"' >"$DIR_CR/scripts/coreview-reviewer-gate.py"

# write_crush_md <roster link tag> <tool count> <second tool name> — the
# version gate is always v0.92.0 and the asset always disables agent, bash and
# two lsp_* tools, so the consistent prose is: v0.92.0 4 bash.
write_crush_md() {
  cat >"$DIR_CR/skills/co-review/reviewers/crush.md" <<MD
Re-check the roster in [config.go](https://github.com/charmbracelet/crush/blob/$1/internal/config/config.go).

The list the asset was built against ($2 tools, unchanged from v0.91.0 — notes) is \`agent\`, \`$3\`, \`lsp_*\` (2). The asset disables all of them.
MD
}

# --- Fixture (i): consistent prose/asset is clean -------------------------
write_crush_md v0.92.0 4 bash
out_i="$(uv run "$DIR_CR/scripts/validate.py" 2>&1)"
rc_i=$?
assert_not_contains "crush roster: consistent prose/asset is clean" "$out_i" "crush.md:"
if [ "$rc_i" -eq 0 ]; then
  ok "crush roster: consistent prose/asset exits 0"
else
  bad "crush roster: consistent prose/asset should exit 0, got $rc_i"
fi

# --- Fixture (j): version gate vs. roster link mismatch is flagged --------
write_crush_md v0.91.0 4 bash
out_j="$(uv run "$DIR_CR/scripts/validate.py" 2>&1)"
assert_contains "crush roster: version gate/link mismatch is flagged" "$out_j" \
  "CRUSH_VERSION 'v0.92.0' in scripts/coreview-reviewer-gate.py != roster link tag 'v0.91.0'"

# --- Fixture (k): roster tool-count mismatch is flagged --------------------
write_crush_md v0.92.0 5 bash
out_k="$(uv run "$DIR_CR/scripts/validate.py" 2>&1)"
assert_contains "crush roster: tool-count mismatch is flagged" "$out_k" \
  "roster prose claims 5 tools but"

# --- Fixture (l): a missing/wrong tool name is flagged ---------------------
write_crush_md v0.92.0 4 write
out_l="$(uv run "$DIR_CR/scripts/validate.py" 2>&1)"
assert_contains "crush roster: name mismatch names the asset-only tool" "$out_l" "'bash'"
assert_contains "crush roster: name mismatch names the prose-only tool" "$out_l" "'write'"

# --- Fixture (n): dangling dev_docs/ references are flagged ---------------
DIR_N="$BASE/dev-docs-refs-fail"
make_plugin_fixture "$DIR_N"
echo "a real shipped doc" >"$DIR_N/dev_docs/real.md"
# The over-deep link below resolves to "$BASE/dev_docs/real.md" — outside the
# fixture's ROOT. Create it, so the wrong-depth case is caught by the
# containment test rather than by that path merely being absent: without
# containment this file makes the link exist, and the assertion fails.
mkdir -p "$BASE/dev_docs"
echo "a doc OUTSIDE the fixture root" >"$BASE/dev_docs/real.md"
cat >"$DIR_N/commands/cmd.md" <<'MD'
---
description: fixture command
---

Read dev_docs/gone.md for the details.

Or follow [a dangling link](../dev_docs/also-gone.md).

This link names a file that does exist, but with one "../" too many, so it
resolves outside the repo: [wrong depth](../../dev_docs/real.md).
MD
out_n="$(uv run "$DIR_N/scripts/validate.py" 2>&1)"
rc_n=$?
assert_contains "dangling dev_docs reference is flagged" "$out_n" \
  "dev_docs/gone.md does not exist"
assert_contains "dangling relative dev_docs link is flagged" "$out_n" \
  "relative link ../dev_docs/also-gone.md does not resolve"
assert_contains "relative link with the wrong depth is flagged" "$out_n" \
  "relative link ../../dev_docs/real.md does not resolve"
if [ "$rc_n" -eq 1 ]; then
  ok "dangling dev_docs references: exits 1"
else
  bad "dangling dev_docs references: should exit 1, got $rc_n"
fi
# The outside-root target is (n)'s alone; don't leave it for a later fixture.
rm -rf "$BASE/dev_docs"

# --- Fixture (o): forbidden wording and a dangling component pointer -------
# One run for both checks. The fixture ships two of the four paths the
# time-of-day pin scans, so it also shows that a scanned path which is gone
# while its siblings remain is an error rather than a pin retired in silence.
# Every earlier plugin fixture ships none of the scanned paths and exits 0,
# which is the quiet case.
DIR_O="$BASE/forbidden-wording"
make_plugin_fixture "$DIR_O"
mkdir -p "$DIR_O/skills/auto-pilot/references"
cat >"$DIR_O/skills/auto-pilot/SKILL.md" <<'MD'
---
name: auto-pilot
description: fixture skill
---

The run is unattended. Overnighting is not a framing word.
MD
echo "The user wakes to a report." >"$DIR_O/skills/auto-pilot/references/extra.md"
cat >"$DIR_O/commands/auto-pilot.md" <<'MD'
---
description: fixture command
---

Load the `workflow-skills:auto-pilot` skill.
MD
echo 'print("load the workflow-skills:no-such-skill skill")' >"$DIR_O/scripts/pointer.py"
echo "This fixture plugin has 1 skill, 1 command, and 0 subagents." >"$DIR_O/README.md"
out_o="$(uv run "$DIR_O/scripts/validate.py" 2>&1)"
rc_o=$?
assert_contains "forbidden wording in a file under a scanned directory is flagged" "$out_o" \
  "skills/auto-pilot/references/extra.md: line 1: 'user wakes to' is time-of-day framing"
assert_not_contains "a word that only contains a forbidden one is not flagged" "$out_o" \
  "skills/auto-pilot/SKILL.md: line"
assert_contains "a scanned path missing beside its siblings is flagged" "$out_o" \
  "dev_docs/auto-pilot.md: is scanned for forbidden wording but does not exist"
assert_contains "a pointer naming no component is flagged" "$out_o" \
  "scripts/pointer.py: line 1: workflow-skills:no-such-skill names no skill, command or agent"
assert_not_contains "a pointer naming a shipped skill is not flagged" "$out_o" \
  "workflow-skills:auto-pilot names no"
if [ "$rc_o" -eq 1 ]; then
  ok "forbidden wording and dangling pointer: exits 1"
else
  bad "forbidden wording and dangling pointer: should exit 1, got $rc_o"
fi

# --- Fixture (q): capability matrix vs handler files, unpinned git fixtures --
# One run for both checks. The matrix claims linear archives (file present,
# clean), linear reoptimizes (file absent, flagged) and jira does not archive
# (file present, flagged). One test pins GIT_CONFIG_GLOBAL itself, one loads a
# pinning helper and calls it, one loads it without calling it, one only
# mentions the variable, and one does neither.
DIR_Q="$BASE/matrix-and-fixtures"
make_plugin_fixture "$DIR_Q"
mkdir -p "$DIR_Q/commands/handlers" "$DIR_Q/test"
cat >"$DIR_Q/commands/task-config.md" <<'MD'
---
description: fixture command
---

## Handler capability matrix

| Verb (command)                             | `jira` | `linear` |
| ------------------------------------------ | ------ | -------- |
| archive (`/archive-tasks`)                 | no     | yes      |
| reoptimize (`/reoptimize-tasks`)           | no     | yes      |
| reconcile (`/reconcile-tasks`)             | no     | no       |
| garden (`/garden-backlog`)                 | no     | no       |
| sweep for complete (`/sweep-for-complete`) | n/a    | no       |

## Steps
MD
echo "x" >"$DIR_Q/commands/handlers/linear-archive.md"
echo "x" >"$DIR_Q/commands/handlers/jira-archive.md"
printf 'export GIT_CONFIG_GLOBAL=/dev/null\ngit init -q "$d"\n' >"$DIR_Q/scripts/test-pinned.sh"
printf 'helper() { export GIT_CONFIG_GLOBAL="$1/gitconfig"; }\n' >"$DIR_Q/test/test_helper.bash"
printf 'load test_helper\n@test "x" { helper "$d"; git -C "$d" init -q; }\n' >"$DIR_Q/test/loads-helper.bats"
printf 'load test_helper\n@test "x" { git -C "$d" init -q; }\n' >"$DIR_Q/test/loads-no-call.bats"
printf 'git init -q "$d"\n' >"$DIR_Q/scripts/test-unpinned.sh"
printf '# GIT_CONFIG_GLOBAL is not set here\ngit -c init.defaultBranch=main init -q "$d"\n' >"$DIR_Q/scripts/test-mention-only.sh"
printf '# GIT_CONFIG_GLOBAL=/dev/null\n[ "${GIT_CONFIG_GLOBAL:-}" ] && git init -q "$d" # GIT_CONFIG_GLOBAL=/dev/null\n' >"$DIR_Q/scripts/test-comment-pin.sh"
printf 'setup_env() {\n  d=${TMPDIR}\n  export GIT_CONFIG_GLOBAL=/dev/null\n}\nwrap() {\n  setup_env\n}\n' >"$DIR_Q/test/wrap_helper.bash"
printf 'load wrap_helper\n@test "x" { wrap; git init -q "$d"; }\n' >"$DIR_Q/test/calls-wrapper.bats"
printf 'load wrap_helper\n@test "x" { git init -q "$d"; }\n' >"$DIR_Q/test/wrapper-no-call.bats"
printf 'env = {"GIT_CONFIG_GLOBAL": "/dev/null"}\nrun(["git", "-C", d, "init"], env=env)\n' >"$DIR_Q/scripts/test_pinned_py.py"
printf 'run(["git", "-C", d, "init"])\n' >"$DIR_Q/scripts/test_unpinned_py.py"
out_q="$(uv run "$DIR_Q/scripts/validate.py" 2>&1)"
rc_q=$?
assert_contains "a supported verb with no handler file is flagged" "$out_q" \
  "\`linear\` reoptimize is 'yes' but commands/handlers/linear-reoptimize.md does not exist"
assert_contains "an unsupported verb with a handler file is flagged" "$out_q" \
  "\`jira\` archive is 'no' but commands/handlers/jira-archive.md exists"
assert_not_contains "a supported verb with its file is clean" "$out_q" "\`linear\` archive"
assert_contains "a test running git init unpinned is flagged" "$out_q" \
  "scripts/test-unpinned.sh: runs \`git init\` without pinning GIT_CONFIG_GLOBAL"
assert_not_contains "a test that pins itself is clean" "$out_q" "test-pinned.sh"
assert_not_contains "a test that loads a pinning helper and calls it is clean" "$out_q" "loads-helper.bats"
assert_contains "a test that loads a pinning helper but never calls it is flagged" "$out_q" \
  "test/loads-no-call.bats: runs \`git init\` without pinning GIT_CONFIG_GLOBAL"
assert_contains "a test that only mentions the variable, with git -c ... init, is flagged" "$out_q" \
  "scripts/test-mention-only.sh: runs \`git init\` without pinning GIT_CONFIG_GLOBAL"
assert_contains "a commented pin and a read of the variable are flagged" "$out_q" \
  "scripts/test-comment-pin.sh: runs \`git init\` without pinning GIT_CONFIG_GLOBAL"
assert_not_contains "a test that calls a helper's wrapper of the pin is clean" "$out_q" "calls-wrapper.bats"
assert_contains "a helper whose pin follows a \${…} line still needs its call" "$out_q" \
  "test/wrapper-no-call.bats: runs \`git init\` without pinning GIT_CONFIG_GLOBAL"
assert_not_contains "a Python test pinning through an env dict is clean" "$out_q" "test_pinned_py.py"
assert_contains "a Python list-form git init unpinned is flagged" "$out_q" \
  "scripts/test_unpinned_py.py: runs \`git init\` without pinning GIT_CONFIG_GLOBAL"
if [ "$rc_q" -eq 1 ]; then
  ok "matrix drift and unpinned fixture: exits 1"
else
  bad "matrix drift and unpinned fixture: should exit 1, got $rc_q"
fi

# --- Fixture (r): co-review allow-rule pointer vs its blockquote ------------
# good.md quotes its pointer exactly; bad.md quotes it with backticks the rule
# lacks; a `<NEUTRAL>`-style placeholder argument is never compared.
DIR_R="$BASE/reviewer-pointers"
make_plugin_fixture "$DIR_R"
mkdir -p "$DIR_R/skills/co-review/reviewers"
cat >"$DIR_R/skills/co-review/reviewers/good.md" <<'MD'
> Read the file at <INPUT> and review it.

"Bash(good -p \"Read the file at <INPUT> and review it.\")"
"Bash(other -p \"<NEUTRAL>\")"
MD
cat >"$DIR_R/skills/co-review/reviewers/bad.md" <<'MD'
> Review the file at `<INPUT>` only.

"Bash(bad -p \"Review the file at <INPUT> only.\")"
MD
cat >"$DIR_R/commands/c.md" <<'MD'
---
description: fixture command
---

Run `python3 commands/handlers/assets/thing.py --x`.
MD
echo "This fixture plugin has 1 skill, 2 commands, and 0 subagents." >"$DIR_R/README.md"
out_r="$(uv run "$DIR_R/scripts/validate.py" 2>&1)"
assert_contains "a bare plugin-asset invocation is flagged" "$out_r" \
  "commands/c.md: line 5: runs a plugin asset by a bare path"
assert_contains "an allow-rule pointer that differs from its quote is flagged" "$out_r" \
  "reviewers/bad.md: line 3: allow-rule pointer matches no blockquoted pointer"
assert_not_contains "an identical pointer and a placeholder argument are clean" "$out_r" \
  "reviewers/good.md"

# --- co-review byte budget --------------------------------------------
# skills/co-review/SKILL.md is capped by CO_REVIEW_MAX_BYTES (whole file,
# UTF-8, frontmatter included), and the 500-line body cap is only a warning
# for it. The fixture is built to the real budget read from validate.py, so
# these cases test the number the gate enforces, not a stand-in.
budget="$(sed -nE 's/^CO_REVIEW_MAX_BYTES = ([0-9]+)$/\1/p' "$SCRIPT")"
if [ -z "$budget" ]; then
  bad "byte budget: CO_REVIEW_MAX_BYTES not found in validate.py"
else
  DIR_BB="$BASE/byte-budget"
  make_plugin_fixture "$DIR_BB"
  mkdir -p "$DIR_BB/skills/co-review"
  cat >"$DIR_BB/commands/cmd.md" <<'MD'
---
description: fixture command
---

body
MD
  echo "This fixture plugin has 1 skill, 1 command, and 0 subagents." >"$DIR_BB/README.md"
  # write_co_review <bytes> — a SKILL.md of exactly <bytes> bytes whose body
  # is over 500 lines, padded with multi-byte characters so the check must
  # count bytes rather than characters.
  write_co_review() {
    python3 - "$DIR_BB/skills/co-review/SKILL.md" "$1" <<'PY'
import sys
path, size = sys.argv[1], int(sys.argv[2])
text = "---\ndescription: fixture co-review skill\n---\n\n" + "line\n" * 600
fill = size - len(text.encode())
text += "é" * (fill // 2) + "x" * (fill % 2)
data = text.encode()
assert len(data) == size, (len(data), size)
open(path, "wb").write(data)
PY
  }

  write_co_review "$budget"
  out_bb="$(uv run "$DIR_BB/scripts/validate.py" 2>&1)"
  rc_bb=$?
  assert_not_contains "byte budget: exactly at the budget passes" "$out_bb" "bytes, over its budget"
  assert_contains "byte budget: the line cap is advisory for co-review" "$out_bb" \
    "⚠ skills/co-review/SKILL.md: body is 601 lines (over 500; advisory"
  if [ "$rc_bb" -eq 0 ]; then
    ok "byte budget: exactly at the budget exits 0"
  else
    bad "byte budget: exactly at the budget should exit 0, got $rc_bb: $out_bb"
  fi

  write_co_review "$((budget + 1))"
  out_bb1="$(uv run "$DIR_BB/scripts/validate.py" 2>&1)"
  rc_bb1=$?
  assert_contains "byte budget: one byte over fails" "$out_bb1" \
    "skills/co-review/SKILL.md: is $((budget + 1)) bytes, over its budget of $budget"
  assert_contains "byte budget: the failure says to delete restatement first" "$out_bb1" \
    "Delete text that restates a rule stated elsewhere first"
  if [ "$rc_bb1" -eq 1 ]; then
    ok "byte budget: one byte over exits 1"
  else
    bad "byte budget: one byte over should exit 1, got $rc_bb1"
  fi

  # Every other skill keeps the hard line cap.
  write_co_review "$budget"
  mkdir -p "$DIR_BB/skills/other"
  {
    printf -- '---\ndescription: fixture skill\n---\n\n'
    for _ in $(seq 1 600); do echo line; done
  } >"$DIR_BB/skills/other/SKILL.md"
  echo "This fixture plugin has 2 skills, 1 command, and 0 subagents." >"$DIR_BB/README.md"
  out_bb2="$(uv run "$DIR_BB/scripts/validate.py" 2>&1)"
  assert_contains "byte budget: other skills keep the hard line cap" "$out_bb2" \
    "✘ skills/other/SKILL.md: body is 601 lines (max 500)"
fi

echo
echo "test-validate: $pass_count passed, $fail_count failed"
[ "$fail" -eq 0 ] || exit 1
echo "test-validate: OK"
