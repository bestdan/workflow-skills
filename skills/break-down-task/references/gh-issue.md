# break-down-task on the `gh-issue` handler

The source task is a GitHub issue `#N`. The analysis is the skill's own (shear points, slice budget, confidence gate); only the reads and writes differ. The source becomes a **parent rollup**: it stays open, the components are filed as its **sub-issues**, the issues waiting on it move onto the components, and its own blockers are copied to them. That is the shape `/promote-tasks` already recognises and skips (`commands/handlers/gh-issue-promote.md` step 3a), so the parent never reaches an automation queue as work.

Every script below lives in `${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/`; if that path does not resolve, Glob `**/handlers/assets/<name>`. `<repo>` comes from `task-config-resolve.py repo` (exit `4` → relay its stderr and stop). Writes go through `gh api` POST/PATCH/DELETE, which the local sandbox guard blocks, so run the `--apply` calls unsandboxed.

## 1. Read the source

Run the create-flow auth preflight (`commands/handlers/gh-issue.md` step 1), then:

```bash
gh issue view <N> --repo "<repo>" --json number,title,body,labels,milestone,state
python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-split.py" inspect --repo "<repo>" --issue <N>
```

Then look for components an earlier split filed:

```bash
gh issue list --repo "<repo>" --state open --limit 200 --json number,title,body --search '"Split from #<N>" in:body'
```

Count only hits whose body holds the exact line `Split from #<N>.`; ignore those that merely mention the phrase.

Stop, naming the reason, when `state` is `closed`, when `sub_issues` is above `0`, or when that search counts any hit. With `sub_issues` at `0`, the issue has never been split: a hit means an earlier split filed components and failed before linking them. With `sub_issues` above `0`, the issue is already a parent rollup, the gh-issue counterpart of an epic file, and is never broken down again; a hit that is not among its sub-issues means that earlier split stopped partway, so its edges and the parent's restamp may be missing too. Either way, list the hits for the user rather than filing duplicates. When `inspect` fails on the `sub_issues` read, say that GitHub's sub-issues feature is not available on `<repo>` and stop: this path needs it. Read the body whole as you would a task card. Its `est:` label is the size that triggered this. Entries in `inspect`'s `foreign` are dependencies in another repo: no edge is drawn for them, so name them in the report.

## 2. HIGH confidence: file, link, rewire

Present the breakdown first, as the repo-pr path does. Then, in this order:

1. **File each component in topological order** through `commands/handlers/gh-issue.md` steps 2–5. Each one carries its own `title`, a body with `## Context` (holding the line `Split from #<N>.` on its own, which the search above matches), `## Task` and `## Acceptance Criteria`, and the slice's own `size`. Give step 4's `encode` only `--estimate <size>`, then add the source's `prio:` label (from `inspect`'s `labels`) to the `gh-issue-state.py --labels` write beside `encode`'s output: `encode` takes a symbolic priority, and the source carries only the label. Pass in-breakdown blockers as **issue references** (`#<n>` of a component already filed), so step 2's footer reads `Blocked by: #<n>`. When the source has a milestone, add `--milestone "<title>"` to step 4's `gh issue create`. Record each new number.
2. **Link them as sub-issues of `#N`:**

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/commands/handlers/assets/gh-issue-split.py" link --repo "<repo>" --parent <N> --child <c1> --child <c2> --apply
   ```

   A component in `refused` was not linked. Carry on with steps 3–5, since its edges do not depend on the link, but mark it `not linked as a sub-issue (<reason>)` in step 4's comment and tell the user to link it by hand before closing `#N`.
3. **Draw the blocker edges** in one `gh-issue-deps.py --apply` call, with each edge given as `--edge <blocked>:<blocker>`:
   - every in-breakdown edge;
   - every **root** component (no blocker inside the breakdown) gets an edge to every **open** issue in `inspect`'s `blocked_by`, so no root runs ahead of the source's own blockers;
   - every **open** issue `D` in `inspect`'s `blocking` gets an edge to every **sink** component (nothing inside the breakdown depends on it). Pass `--remove-edge D:<N>` in the same call. The parent may stay open after its children close, and `D` must not wait on it then.

   Anything in `refused` or `skipped` goes in the report.
4. **Take the parent off the ready rung.** Restamp it with `gh-issue-state.py --repo "<repo>" --issue <N> --labels "status:1_needs_refinement,auto:human-review-needed[,<its prio: label>]" --apply`. Leave out its `est:`, because that size belonged to the work that is now split. Then comment the split on it with `gh issue comment`: one line per component, `#<n> <title> (est <size>, blocked by …)`.
5. **Report**: the parent's number and that it is now a rollup, each component with its edges as a small tree, and any refusals. Remind the user to run `/promote-tasks`: the components are born `status:0_untriaged`. Also tell them to close `#N` (`/complete-task`) once the last component lands. Nothing closes a parent automatically.

## 3. LOW confidence: leave it for a human

File nothing. Restamp `#N` with `gh-issue-state.py --repo "<repo>" --issue <N> --labels "status:1_needs_refinement,auto:human-review-needed[,<its prio: label>][,<its est: label>]" --apply`. List its current `prio:` and `est:` labels there, because the write replaces all four managed namespaces. Then comment the partial proposal on it under an `## Open Questions` heading: the candidate slices, where you got stuck, and what a human must decide. Report what blocks a confident split.
