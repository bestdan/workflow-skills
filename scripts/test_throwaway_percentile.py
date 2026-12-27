"""Exercise the percentile command through stdin and argv."""

import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("throwaway-percentile.py")


class PercentileTest(unittest.TestCase):
    def test_nearest_rank(self) -> None:
        values = "4\n1\n3\n2\n"
        for percent, expected in [
            ("0", "1.0"),
            ("50", "2.0"),
            ("50.00000000000000000000000000001", "3.0"),
            ("75.5", "4.0"),
            ("100", "4.0"),
        ]:
            with self.subTest(percent=percent):
                result = subprocess.run(
                    [sys.executable, SCRIPT, percent],
                    input=values,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(result.stdout, expected + "\n")

    def test_empty_input(self) -> None:
        for values in ["", " \n\n"]:
            with self.subTest(values=values):
                result = subprocess.run(
                    [sys.executable, SCRIPT, "50"],
                    input=values,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(result.stdout, "none\n")

    def test_invalid_argument_before_reading_stdin(self) -> None:
        for args in [[], ["abc"], ["-1"], ["101"], ["NaN"], ["Infinity"]]:
            with self.subTest(args=args):
                result = subprocess.run(
                    [sys.executable, SCRIPT, *args],
                    input="malformed stdin\n",
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
