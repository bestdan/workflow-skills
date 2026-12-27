"""Tests for retry_delay.py."""

import unittest

import retry_delay


class RetryDelayTests(unittest.TestCase):
    def test_doubles_from_one_second_up_to_the_limit(self):
        waits = [retry_delay.delay(n) for n in range(1, 8)]
        self.assertEqual(waits, [1, 2, 4, 8, 16, 30, 30])

    def test_no_attempts(self):
        self.assertEqual(retry_delay.parse_attempts(" "), [])
        self.assertEqual(retry_delay.longest([]), 0)


if __name__ == "__main__":
    unittest.main()
