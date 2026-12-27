"""Exercise round-gaps through its command-line interface."""

import subprocess
import sys
import unittest
from pathlib import Path


def report(data: str) -> subprocess.CompletedProcess[str]:
    script = Path(__file__).with_name("round-gaps.py")
    return subprocess.run(
        [sys.executable, script], input=data, capture_output=True, text=True
    )


class RoundGapsTest(unittest.TestCase):
    def test_report(self) -> None:
        for data, expected in (
            ("", "rounds=0 median_gap_s=none longest_gap_s=none"),
            ("\n8\n", "rounds=1 median_gap_s=none longest_gap_s=none"),
            ("8\n1\n3\n", "rounds=3 median_gap_s=3.5 longest_gap_s=5"),
            ("7\n3\n\n7\n0\n", "rounds=4 median_gap_s=3 longest_gap_s=4"),
        ):
            with self.subTest(data=data):
                result = report(data)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected + "\n")
                self.assertEqual(result.stderr, "")

    def test_malformed_input(self) -> None:
        result = report("5\n\nbad\n")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "round-gaps: line 3 is not an integer: bad\n")


if __name__ == "__main__":
    unittest.main()
