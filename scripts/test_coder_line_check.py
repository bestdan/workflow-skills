"""Exercise coder-line-check.py through its command-line contract."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).with_name("coder-line-check.py")


class CoderLineTest(unittest.TestCase):
    def check(self, body, points="unknown", *flags, status=0):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "body.md"
            if body is not None:
                path.write_bytes(body.encode())
            result = subprocess.run(
                [
                    sys.executable,
                    str(CHECK),
                    "--body-file",
                    str(path),
                    "--points",
                    points,
                    *flags,
                ],
                capture_output=True,
                check=False,
                text=True,
            )
        self.assertEqual(result.returncode, status, result)
        if status == 2:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
        else:
            self.assertEqual(result.stderr, "")
            if status == 1:
                self.assertRegex(result.stdout, r"^CODER_LINE: fail .+\n\Z")
            else:
                value = body.splitlines()[-1].removeprefix("Coder: ")
                self.assertEqual(result.stdout, f"CODER_LINE: ok {value}\n")

    def test_small(self):
        body = "Coder: in place (small)"
        self.check(body, "2")
        self.check(body, "3", status=1)
        self.check(body, status=1)
        self.check(body, "1", "--less-claude", status=1)

    def test_unconditional_reasons(self):
        for reason in ("routed", "unreachable"):
            self.check(f"Coder: in place ({reason})", "unknown", "--less-claude")

    def test_routed_model_and_crlf(self):
        self.check("Summary\r\nCoder: agy:Gemini 4 Neon (High) (cli)\r\n")

    def test_hidden_examples_do_not_count(self):
        self.check(
            "  ````md\n```\nCoder: example:model\n<!--\n````\n"
            "<!--\n~~~\nCoder: example:model\n-->\n"
            "~~~text\nCoder: example:model\n~~~\n"
            "Coder: cao-codex:gpt-6.2-sol (cli)"
        )

    def test_missing_and_duplicate(self):
        self.check("Example Coder: example:model", status=1)
        self.check("Coder: a:b (cli)\nCoder: c:d (cli)", status=1)

    def test_invalid_value(self):
        for value in (
            "in place (easy)",
            ":model (cli)",
            "backend: (cli)",
            "backend:model",
            "agy:Gemini 4 Neon (High)",
        ):
            with self.subTest(value=value):
                self.check(f"Coder: {value}", "0", status=1)

    def test_usage_and_file_errors(self):
        for points in ("-1", "2.5", "many"):
            self.check("Coder: a:b (cli)", points, status=2)
        self.check(None, status=2)


if __name__ == "__main__":
    unittest.main()
