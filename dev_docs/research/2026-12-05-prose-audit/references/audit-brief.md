# Prose-to-enforcement audit — shared brief

Repo: this repository at the audit commit
(a Claude Code plugin; the product is markdown prompt text in skills/, commands/,
commands/handlers/, agents/). READ-ONLY task: do not edit any repo file.

Goal: classify the agent-facing prose in your assigned files so we can replace
as much as possible with executable code, lints, types and tests, and delete
prose that does not earn its context window.

Read first: dev_docs/finding-prose-that-should-be-code.md (the house rubric,
incl. its "Do not re-propose" list — honour it) and the "Logic goes in a typed
file" section of CONTRIBUTING.md.

## Classes (one per claim/paragraph/section)

- R Restates code or types. The prose re-describes what a script, schema,
  flag set, exit-code table or another doc already states (e.g. a hand-walk
  of what `foo.py` does, a copy of a table that lives elsewhere, a list of
  a script's flags that `--help` prints). Proposed action: delete, replace
  with a one-line pointer. You MUST name the file:line it restates.
- E Mechanically enforceable. A rule whose violation a script could detect:
  path/name conventions, required sections, forbidden wording, cross-file
  sync (two copies of one table/list), counts, "must call X before Y" that
  a hook could gate, frontmatter shape, links that must resolve. Proposed
  action: a check (validate.py rule, lint script, test, hook) + delete the
  prose (or shrink it to one line naming the check). Give the concrete
  detection predicate.
- J Irreducible judgment — routing, scope assessment, inference over ambiguous
  input, tone. Keep only if concise; flag J prose that is verbose
  (could be ≥50% shorter) separately as J-verbose.
- H History/incident narrative ("this broke on 2026-09-02 because…") inside
  RUNTIME text (skills/commands/handlers/agents). Usually belongs in a dated
  dev_docs record or the git log, not in every invocation's context.
  Proposed action: move/delete, keep at most the one-line rule.

## What the gate ALREADY enforces (do not propose these again)

`just check` = scripts/check.sh runs: dprint check; `claude plugin validate
--strict`; scripts/validate.py (frontmatter shape, name == dir, description
≤1024 chars, SKILL.md body ≤500 lines, plugin.json/marketplace.json version
sync, README "N skills, M commands, K subagent" count, every
`${CLAUDE_PLUGIN_ROOT}/...` path exists, dev_docs/ refs and ../dev_docs links in
runtime text resolve, a FORBIDDEN_WORDING table of per-path regexes,
`workflow-skills:<name>` pointers resolve, fenced shell blocks with ≥2 control
-flow openers+terminator or ≥3 pipes fail, task-card frontmatter);
scripts/dev-docs-layout.sh; typecheck.sh; lint-python.sh; lint-shell.sh
(shfmt/shellcheck/bash -n); lint-temp-paths.sh; lint-bash4.sh; lint-mktemp.sh;
lint-pipefail.sh; copilot-instructions drift; every scripts/test-*.sh and bats
under test/. Before claiming "nothing checks X", `rg` scripts/, test/,
commands/handlers/assets/ and validate.py for the CONCEPT (not just a name), and
record that you did — absence claims are the most common error.

## Output

Write your full result to the output file named in your task (markdown). It
must contain:

1. A per-file table: path | bytes | %R | %E | %J | %H (rough % of the file's
   bytes; estimates are fine, say so) | one-line verdict.
2. Findings list, each:
   `[R|E|H|J-verbose] path:line-range (~bytes) — claim summary. Evidence: what
   it restates / detection predicate / why. Existing coverage checked: <rg you
   ran>. Action: <delete | pointer | new check named X then delete | move to
   dated record>.  Confidence: high/med/low.`
3. Your TOP 5 candidates for conversion to a check (E) ranked by the rubric in
   finding-prose-that-should-be-code.md (prior defect > determinism >
   call-site count > hot path > size), each with a concrete implementation
   sketch (which file, ~how many lines, the predicate) and exactly which prose
   it lets us delete.
4. Total bytes you'd delete (R+H) and shrink (J-verbose) in your area.

Your final reply to me: ≤300 words — the totals, the top 5 E candidates in one
line each, and the output file path. Do not paste the full report into the
reply.
