Symbols: ✅ pass / ran / done · 🟡 pass with suggestions · ⛔ blocking · ⚠️ done with a warning · ❌ failed · ⏱️ timed out · ➖ skipped / none / not applicable · ❓ needs your answer · ☐ check to run · 🔁 another round

### Complexity: <score> / 100 (<small | medium | large | very-large>) | ### Complexity: unavailable — <reason>

<the Reviewable: line, verbatim from pr-complexity.py>

## Overview

<✅ **pass** | 🟡 **pass with suggestions** | ⛔ **blocking**> — <N> fixes · <N> skipped · <N> calls · <N> checks
<one line explaining the verdict on the reviewed change. Judge the pinned head and include deferred blockers in the read-only fallback. Account for planned auto-fixes in editable reviews>

**Scope:** <✅ **one unit** — <why it holds together>[; <large | very-large> but one unit — <why>] | 🟡 **split recommended** — <why> | 🟡 **too big** — <score> / 100, <N> reviewable lines across <N> files[; <N> lines of prose beside code]>
<only when split or too big: - <piece>: <files/globs> (<N> lines) — <one-line description>, in landing order>
<only when too big: the split prompt, a fenced block>
**Coverage:** <✅ **full** — every reviewable file read line by line | full — <paths> · skim — <paths> · none — <paths>>

<reviewer> <✅ ran | ❌ failed | ⏱️ timed out | ➖ skipped — reason> · … · conventions <✅ attached | ➖ not attached — reason> · generated <➖ none | <N> omitted from reviewer input — <path> (+<a> / -<d>), …> · ledger <✅ <receipt> | ❌ not recorded — reason> · stamp <✅ <receipt> | ⚠️ <receipt> — warning | ❌ not written — reason | ➖ not applicable — `--local`>

## Findings & verification

**Will fix (<N>)**

- ✅ <label> (<decoration>): <subject> — `<file:line>`

**Skipped (<N>)**

- ➖ <label> [(<decoration>)]: <subject> — <wrong | not-applicable | out-of-scope>: <reason>

**Decided without asking (<N>)**

- <<✅ fix | ➖ skip> <label>: <subject> — <consultant <N>%: "<crux>" | low-stakes> | ➖ none>

**Checks (<N>)**

- <☐ `<command or action>` · <where it runs> · pass = <what a pass looks like> · runs: <you | me> · <pre-merge | post-release> | ➖ none needed — <why>>

## Calls for you to make

<❓ <i> of <N> — <the highest-priority call as a single question>? (y/n) | ➖ none>

## Next round

**Fix commit:** <`sha` · status <✅ carried to `sha` | ➖ not carried — reason | ❌ not carried — reason> | ➖ none — nothing was applied | ➖ not applicable — `--post` changes no files>
**Recommendation:** <🔁 **another round** | ✅ **no further round** | ➖ **not applicable**> — <the reason, grounded in what the fixes changed: an interface or contract, a reconciler-authored fix, collateral edits, a test never shown to fail, or the round-over-round yield that says the review has converged>

## Repo-access appendix

<➖ none — no reviewer enrolled | ➖ skipped — <reason> | ➖ none — no extra findings | ➖ incomplete — the swaps that graded add nothing | ➖ unknown — no reviewer's swap graded | <N> judgment calls, never fixes:>
<only with findings: - ❓ <label>: <issue> — `<file:line, or file when line is null>` · raised by <reviewers> · fix: <recommended_fix>>
<only when a swap did not grade: **Not graded, extra findings unknown:** <reviewer> (<why>)[; <reviewer> (<why>)]>
<only when `grade` was started: **Extra time:** <N>s after the live report, apart from its latency>
