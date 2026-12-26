#!/usr/bin/env python3
"""Tests for co_review_verdicts.py, the check on a reconciler's verdicts.

co-review refuses to record verdicts this check rejects, so a rule that stops
firing lets an unsupported "high" through unnoticed.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from co_review_verdicts import validate_verdicts  # noqa: E402

GOOD = {
    "verdict": "high",
    "sources": ["Reviewer A"],
    "file": "src/a.py",
    "line": 1,
    "issue": "boundary is inclusive",
    "recommended_fix": "use <",
    "rationale": "src/a.py:1 uses <=",
    "evidence": "static",
}
RAN = 'argv: ["git","show","HEAD:src/a.py"]\nexit: 0\noutput: <='


def problem(data, **kwargs):
    """What the check says is wrong with `data`, or None when it passes."""
    try:
        validate_verdicts(data, ["Reviewer A"], **kwargs)
    except ValueError as exc:
        return str(exc)
    return None


class VerdictTests(unittest.TestCase):
    def test_each_verdict_needs_the_evidence_it_claims(self):
        command = "verdict 0 needs argv, exit and output for reproduced evidence"
        high = "verdict 0 needs reproduced or static evidence for high"
        unknown = "verdict 0 has missing or invalid evidence"
        cases: tuple[tuple[dict[str, object], object], ...] = (
            ({}, None),
            ({"evidence": "reproduced", "rationale": RAN}, None),
            ({"evidence": "reproduced"}, command),
            (
                {"evidence": "reproduced", "rationale": RAN.replace('"]', '"')},
                command,
            ),
            (
                {
                    "evidence": "reproduced",
                    "rationale": "argv: [oops]\nexit: 0\noutput: <=",
                },
                command,
            ),
            (
                {"evidence": "reproduced", "rationale": "argv: []\nexit: 0\noutput: x"},
                command,
            ),
            (
                {"rationale": "Checked at 12:34"},
                "verdict 0 needs a file:line citation for static evidence",
            ),
            ({"evidence": "hypothesis"}, high),
            ({"evidence": None}, unknown),
            ({"evidence": []}, unknown),
            ({"recommended_fix": " "}, "verdict 0 needs a recommended fix for high"),
            ({"verdict": "medium", "evidence": "hypothesis"}, None),
            (
                {"verdict": "medium", "evidence": "contradicted"},
                "verdict 0 needs a wrong verdict for contradicted evidence",
            ),
            ({"verdict": "wrong", "evidence": "contradicted"}, None),
            ({"verdict": "not-applicable"}, None),
            ({"verdict": "out-of-scope"}, None),
        )
        for change, want in cases:
            with self.subTest(change=change):
                self.assertEqual(problem([dict(GOOD, **change)]), want)
        self.assertEqual(
            problem([GOOD], allowed_evidence=("reproduced",)),
            "verdict 0 has disallowed evidence: static",
        )

    def test_a_malformed_verdict_is_refused(self):
        self.assertIsNone(problem([dict(GOOD, file=None, line=None)]))
        self.assertEqual(problem({"a": 1}), "result is not a JSON array")
        self.assertEqual(problem([GOOD, "x"]), "verdict 1 is not an object")
        self.assertEqual(
            problem([dict(GOOD, rationale=" ")]), "verdict 0 has a bad rationale"
        )
        for sources in (None, [], ["Reviewer Z"], ["codex"], "Reviewer A"):
            with self.subTest(sources=sources):
                self.assertEqual(
                    problem([dict(GOOD, sources=sources)]),
                    "verdict 0 has sources outside the packet",
                )
        self.assertEqual(
            problem([dict(GOOD, verdict="great")]), "verdict 0 has an unknown verdict"
        )
        for field, value in (
            ("issue", None),
            ("recommended_fix", 3),
            ("rationale", []),
            ("file", 3),
            ("line", True),
            ("line", 1.5),
        ):
            missing = {k: v for k, v in GOOD.items() if k != field}
            for bad in (missing, dict(GOOD, **{field: value})):
                with self.subTest(field=field, bad=bad):
                    self.assertEqual(problem([bad]), f"verdict 0 has a bad {field}")

    def test_a_citation_is_a_path_not_a_host_or_a_time(self):
        for citation, valid in (
            ("src/Makefile:12", True),
            ("./Makefile:12", True),
            ("rules.md:12", True),
            ("`docs/Review Rules.md:12`", True),
            ("`./Build Rules:12`", True),
            ("UTC:12", False),
            ("`UTC:12`", False),
            ("localhost:8080", False),
            ("`localhost:8080`", False),
            ("127.0.0.1:8080", False),
            ("https://example.invalid:443", False),
            ("`https://example.invalid:443`", False),
            ("https://example.invalid/src/a.py:12", False),
            ("`see https://example.invalid/src/a.py:12`", False),
        ):
            with self.subTest(citation=citation):
                got = problem([dict(GOOD, rationale=f"See {citation} for it.")])
                self.assertEqual(got is None, valid, got)

    def test_the_command_reports_a_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reconciler.json"
            for label, want in (("Reviewer A", 0), ("Reviewer B", 2)):
                with self.subTest(label=label):
                    path.write_text(json.dumps([GOOD]))
                    got = subprocess.run(
                        [
                            sys.executable,
                            str(ROOT / "scripts" / "co_review_verdicts.py"),
                            str(path),
                            "--label",
                            label,
                        ],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(got.returncode, want, got.stderr)
                    if want:
                        self.assertIn("sources outside the packet", got.stderr)


if __name__ == "__main__":
    unittest.main()
