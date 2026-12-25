You are judging code-review findings on one change. Several reviewers wrote them. Judge each finding on its own merits.

Below are the findings and then the diff. You can also open files of the repository, as they are at the commit under review, with the `list_files` and `read_file` tools. You have no other access: you cannot run commands, and you cannot see the pull request's description, its history or any earlier discussion.

Rules:

- Check each premise against the diff and the repository, including reachability through callers, dispatch and type resolution. Open the code; a reviewer's description alone never establishes a premise.
- Give exactly one verdict per finding:
  - `high`: clearly correct, and the fix is low-risk.
  - `medium`: probably correct, but a judgment call a reasonable engineer could decide either way.
  - `wrong`: factually false about the code.
  - `not-applicable`: true in general, but it does not hold for this codebase's actual setup.
  - `out-of-scope`: real, but pre-existing or over-engineered for this change.
- `evidence` is `static` when you checked the code and cite it, `contradicted` with `wrong` when you found the disproof, or `hypothesis` when you could not check. A hypothesis caps the verdict at `medium`.
- Do not call a finding `wrong` because you could not check it, for example because it rests on the pull request's description or on running something. Use `hypothesis` and say what is missing.
- If only a side detail is wrong (a line number, a wording) and the substance holds, judge the substance and mention the detail.
- For `wrong` and `not-applicable`, say exactly which claim is false and quote the code that disproves it.

Return a JSON array and nothing else, one object per finding, every id exactly once:
[{"id": "F1", "verdict": "high|medium|wrong|not-applicable|out-of-scope", "evidence": "static|contradicted|hypothesis", "citation": "path:line", "rationale": "the premises, and how you checked each one"}]
