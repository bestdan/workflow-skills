# Generated files — kept out of the reviewers' input

Lockfiles, codegen and snapshots are often most of a diff and none of what a
reviewer is there to read. Sent in full, they crowd out the change, and a
reviewer with a fixed prompt budget fails outright: a 59-package `uv.lock`
bump pushed `copilot` to 406,816 tokens against a 200,000 limit. So the
reviewers get each generated file as a one-line stub, and you, the main agent,
check those files yourself.

## Write the reviewer diff once, before the first dispatch

In step 5, before any reviewer is dispatched, fetch the diff once and write
the reviewers' copy of it. `<RAW>` and `<REVIEWER-DIFF>` are
`$HOME/.claude/co-review-input/co-review-diff.<run_id>.raw` and
`…/co-review-diff.<run_id>.reviewer`, beside the reviewers' own `<INPUT>`
files, with `<run_id>` minted as
[`recording.md`](recording.md#timing-every-reviewer) says; `<config>` and
`<checkout>` are what [`complexity.md`](complexity.md) passes to
`pr-complexity.py`. It takes two Bash calls. Run the first unsandboxed, since
`gh` needs the network:

```bash
gh pr diff <n> --repo <owner>/<name> > "<RAW>"
```

Then, only if that exited 0:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coreview-reviewer-diff.py" --config "<config>" --root "<checkout>" --json --out "<REVIEWER-DIFF>" < "<RAW>"
```

Keep them apart. In a linked worktree `<config>` is in the main checkout, and
the plugin's `guard-foreign-worktree.py` hook refuses a command that writes a
file and feeds it to an interpreter on stdin, counting every path in it as a
write. Joined with `&&`, the main checkout's `.co-review.yml` reads as a
write there, and the call is denied.

Type the script's path as SKILL.md renders `${CLAUDE_PLUGIN_ROOT}`: the
variable is substituted there, not in this file.

- **`--local`:** swap `gh pr diff …` for
  `git diff --src-prefix=a/ --dst-prefix=b/ <merge-base>`, with the merge-base
  from its own call as [`complexity.md`](complexity.md) does it, and pass each
  untracked file as `--untracked <path>`. The untracked files then reach the
  reviewers through `<REVIEWER-DIFF>` too, under the same rule, so no reviewer chain
  appends them separately.
- **`--post`:** drop `--root`. The checkout's `.gitattributes` is not the
  PR's, so only the path and header rules apply, as in the complexity score.
- **Read-only fallback:** skip the `gh pr diff` call. Step 3 already wrote
  `<RAW>` from the pinned compare diff, and its capture's `raw.diff` holds the
  same bytes, so run only the Python call, still reading `<RAW>`, and
  drop `--root`: the checkout is not the PR's head. See
  [the pinned review inputs](reaching-the-prs-branch.md#pin-the-review-inputs-step-3).

The rule for what counts as generated is `pr-complexity.py`'s, loaded from that
file, so the score and the reviewer input never disagree: its default path
exclusions, the `complexity.exclude` list in `.co-review.yml`,
`linguist-generated` in `.gitattributes`, and the `@generated` /
`DO NOT EDIT` header markers. A repo whose snapshot or codegen is not caught
marks it `linguist-generated`; that also collapses it in GitHub's own diff
view.

**If either call exits non-zero, dispatch no reviewer.** After a failed diff
command, do not run the script, so no `<REVIEWER-DIFF>` is
written. Exit `3` is the case where the diff command succeeded but printed
nothing; the script then removes any `<REVIEWER-DIFF>` at that path. Record every local reviewer as ➖ skipped — `reviewer diff not
written: <stderr line>`, and carry on with your own review. Never fatal.

Each reviewer chain then `cat`s `<REVIEWER-DIFF>` into its `<INPUT>` after the rubric,
the conventions and any requests, as its file under [`../reviewers/`](../reviewers/)
shows. `<REVIEWER-DIFF>` carries the run id, so another run cannot overwrite it, and it
sits under `$HOME`, which names the same file on both sides of the sandbox
boundary.

## What the reviewers see

Each omitted file's whole section becomes one line:

```
[co-review] generated file omitted: uv.lock (+956 / -887; sha256 of its diff 96af…; head blob 401ae6794)
```

The rubric tells them what the line means. They still see that the file
changed and by how much, so a lockfile moving in a change that claims to
touch nothing still stands out to them.

## What you check instead

The `--json` output lists every omitted file, with its counts, the sha256 of
the exact section withheld and its head blob id. Use it three ways:

- **Summary:** the reviewer line in section 1 gains a `generated` field, in
  the shape [`output-template.md`](output-template.md) gives.
- **Evidence record:** copy the `omitted` array, unchanged, into the record's
  `generated_omitted` key ([`stamping.md`](stamping.md#the-evidence-record)),
  so the round is tied to the exact bytes nobody else read. Omit the key when
  the array is empty.
- **Your own review:** read each omitted section in `<RAW>` for its shape,
  not line by line. Flag what a regeneration would not produce: a new package
  source, index or registry URL, a dependency no manifest change in the diff
  explains, a hand edit in a file that says `DO NOT EDIT`. A finding about a
  generated file is yours alone, so it goes to the reconciler like any other.
  Under `--local`, a file passed with `--untracked` is not in `<RAW>`; read it
  from the working tree at that path.

A repo-configured command that checks a file against its source, such as
`uv lock --check`, is a planned follow-up, not part of this step.
