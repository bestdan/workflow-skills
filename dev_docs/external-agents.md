# Calling external CLI agents (codex, agy, …) from a workflow

A pattern for invoking a second AI agent — `codex exec`, `agy`, or any CLI
reviewer — from inside a Claude Code workflow. It guards against three
failures, each with a one-line fix:

1. **Foreground timeout.** A run past the Bash tool's ~7-minute foreground
   ceiling is killed with no captured output. → **Run long agents in the
   background.**
2. **Unstable temp paths.** `$TMPDIR` is not stable across tool invocations or
   turns, and resolves differently across the sandbox boundary, so files
   written there can vanish before they are read. → **Write every file under
   the `scripts/work-tmp.sh` directory, never `$TMPDIR`/`/tmp`.**
3. **Silent empty prompt.** An inline `$(cat …)` off a stale path expands to
   an empty string and hands the agent an empty prompt with no error. →
   **Write the prompt to a stable work-tmp file, verify it is non-empty
   (`[ -s … ]`), then feed it via stdin or from that guarded file.**

## The pattern

Use the directory `scripts/work-tmp.sh` prints (`WT = $(scripts/work-tmp.sh)`:
`/tmp/claude/<repo>/<branch>`, `0700`, the same path sandboxed and not) <!-- temp-path-lint: allow --> for the
prompt, the output, and the log. It is scoped to the branch, so parallel
workers on different branches cannot overwrite each other's files, which the
session scratchpad, shared by every worker in one session, does not prevent.
Two runs on one branch still need distinct names (a run id in the file name).

```bash
# 1. Write the prompt to a stable file (the work-tmp dir, NOT $TMPDIR).
#    Assemble it however you like — here-doc, cat of rubric + diff, etc.
cat rubric.md diff.txt > "$WT/codex-prompt.txt"

# 2. Guard against an empty prompt BEFORE spending an agent run on it.
[ -s "$WT/codex-prompt.txt" ] || { echo "EMPTY PROMPT — aborting"; exit 1; }

# 3. Dispatch with machine-readable capture (-o file, or --json) and a log.
#    Pass the prompt from the guarded, stable file (step 2) — never off an
#    unstable temp path (see the note below on the positional-arg cat).
codex exec --sandbox read-only -o "$WT/codex-out.md" \
  "$(cat "$WT/codex-prompt.txt")" > "$WT/codex.log" 2>&1

# 4. Make an empty / failed / incomplete result detectable: capture exit code,
#    byte count, and the output's last line, and append them to the log so a
#    poller detects completion in one place.
exit_code=$?
bytes=$(wc -c < "$WT/codex-out.md" 2>/dev/null || echo 0)
last=$(tail -n 1 "$WT/codex-out.md" 2>/dev/null)
echo "exit=$exit_code bytes=$bytes last=$last" >> "$WT/codex.log"
```

Run step 3 with the Bash tool's **`run_in_background: true`** for any review that
could take more than a couple of minutes, then poll the log/output for
completion rather than blocking a foreground call to the 7-minute ceiling.

> Step 3 uses `"$(cat …)"` because some codex versions take the prompt as a
> positional argument. The step 2 guard makes that safe. If your codex version
> reads the prompt on **stdin** (`cat "$WT/codex-prompt.txt" | codex exec …`),
> prefer that.

### Checklist

- **Background long runs.** `run_in_background: true` for anything that might
  exceed ~2 min; the Bash foreground ceiling is ~7 min and a hit there loses
  all output.
- **Work-tmp dir, never `$TMPDIR`.** Prompt, `-o` output, and log all live in
  the `scripts/work-tmp.sh` directory — a stable path that survives across
  turns.
- **Machine-readable capture.** Prefer `codex exec -o <file>` (or `--json`)
  over scraping stdout, so the result is a file you can re-read next turn.
- **Detect empty _and_ incomplete results.** Always echo the **exit code**
  and the output **byte count** — a 0-byte file or non-zero exit is how you
  catch a silent failure instead of trusting a blank review. Byte count
  alone does not prove the agent finished: an agent that exits 0 after a
  preamble or a tool result produces non-empty output that reads as a clean
  run. Where the prompt specifies a terminal verdict line (co-review's
  rubric requires `REVIEW_COMPLETE: PASS` / `REVIEW_COMPLETE: FINDINGS`),
  echo `tail -n 1` of the output too and check for it — missing means
  **incomplete, not PASS**. A co-review dispatch stamped for the run record
  ends in `date +%s`, so its exit code is the stamp's: there, the byte count
  and the verdict line are the whole check.
- **Guard the prompt.** `[ -s "$WT/codex-prompt.txt" ]` before dispatch; never
  inline `$(cat "$TMPDIR/…")`. <!-- temp-path-lint: allow -->
- **Run unsandboxed — but only the _Bash_ sandbox.** `codex` and `agy` need
  **network**, so dispatch must run with the **Bash/tool** sandbox disabled.
  That is _not_ the agent's own read-only flag (`codex exec --sandbox
  read-only`, `agy --sandbox`) —
  **keep that on** so the external agent can't edit files. Request the sandbox
  escape on the **first** call; a network-blocked failure (`could not resolve
  host`, `connection refused`, socket `operation not permitted`) is the Bash
  sandbox, not a real error — don't retry inside it. `agy` also needs an
  Antigravity login.

## Where this is already applied

The **co-review** skill (`skills/co-review/SKILL.md`) invokes `codex` and `agy`
The **co-review** skill (`skills/co-review/SKILL.md`) invokes `codex` and `agy`
as extra reviewers with a single-shell assemble-and-dispatch call, a fixed
**absolute** `<INPUT>` path, and a `[ -s "<INPUT>" ]` guard. For a long review
it backgrounds the dispatch and captures with a redirect to a per-run file,
`<INPUT>.<run_id>.out`, rather than `-o <file>`: a redirect leaves the
exact-match permission rule untouched, and a per-run name cannot hold an
earlier run's review. `coreview-reviewer-gate.py classify --stamps` then
refuses output the dispatch did not write.

## Why not a `run-codex` wrapper

The pattern is short, and co-review's invocations are permission-sensitive in
ways a generic wrapper would fight. Revisit if a second workflow starts calling
external agents.
