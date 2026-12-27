# Generated files — kept out of the reviewers' input

Lockfiles, codegen and snapshots are often most of a diff and none of what a
reviewer is there to read. Sent in full, they crowd out the change, and a
reviewer with a fixed prompt budget fails outright: a 59-package `uv.lock`
bump pushed `copilot` to 406,816 tokens against a 200,000 limit. So the
reviewers get each generated file as a one-line stub, and you, the main agent,
check those files yourself.

## Write the reviewer diff once, before the first dispatch

Step 5's `coreview-dispatch.py input` writes it, before any reviewer is
dispatched: it fetches the diff to `<RAW>`
(`$HOME/.claude/co-review-input/co-review-diff.<run_id>.raw`), runs
`coreview-reviewer-diff.py` over it with the `--config` and `--root` it was
given, and writes `<REVIEWER-DIFF>` (`…/co-review-diff.<run_id>.reviewer`),
which goes into the reviewer input after the rubric, the conventions and any
requests. Its JSON names both paths and carries the `omitted` list. Under
`--local` the diff is against the merge-base, and each untracked file is
passed as `--untracked`, so it reaches the reviewers under the same rule.

The rule for what counts as generated is `pr-complexity.py`'s, loaded from that
file, so the score and the reviewer input never disagree: its default path
exclusions, the `complexity.exclude` list in `.co-review.yml`,
`linguist-generated` in `.gitattributes`, and the `@generated` /
`DO NOT EDIT` header markers. A repo whose snapshot or codegen is not caught
marks it `linguist-generated`; that also collapses it in GitHub's own diff
view.

**If `input` exits non-zero, dispatch no reviewer.** Exit `3` is a diff that
was fetched but empty; exit `4` is a diff or head that could not be read. No
input file is left either way. Record every local reviewer as ➖ skipped —
`reviewer diff not written: <stderr line>`, and carry on with your own
review. Never fatal.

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
  Under `--local`, the `raw` that `prepare` saved holds untracked files too. By
  hand, a file passed with `--untracked` is not in `<RAW>`; read it from the
  working tree at that path.

A repo-configured command that checks a file against its source, such as
`uv lock --check`, is a planned follow-up, not part of this step.
