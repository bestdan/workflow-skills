# Task: why was each code-review finding wrong?

`items.json` holds findings from code reviewers who saw ONLY a diff (no repo
access). An independent grader with full repo access judged each one factually
wrong. `why_wrong` is the grader's reason. `changed_files` lists the files named in
the finding or the reason that were part of the diff (any other file named there
was outside it; "unknown" means the list could not be built). A diff shows only
changed lines and a few lines of context, not whole changed files.

For every item choose the ONE code that best describes what the reviewer would
have needed to avoid the error:

- `R` repo: the disproof is in repository text that the diff probably did not
  show (another file, a caller, a helper, an unshown part of a changed file). A
  reviewer able to open files could have found it by reading.
- `D` diff: the disproof was probably already visible in the diff; the reviewer
  misread or reasoned badly.
- `X` external: the disproof needs something reading repo files does not give:
  running code, tool/library/language behaviour, web facts, git or PR history.
- `U` unclear.

Then, for `R` items only, `obvious`: `y` if a reviewer checking the finding's
own premise would naturally open the right place (the named symbol, the file it
is about, a simple search), `n` if finding it needs a long trace or a lucky look.
Use `-` for other codes.

Judge every item individually by reading it. Do not write a keyword classifier.
Write one line per item, `id<TAB>code<TAB>obvious`, to the output path you were
given. Reply only with the counts per code. Read nothing except this directory,
and do not open `key.json` or another rater's output.
