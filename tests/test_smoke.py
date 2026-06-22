"""Smoke test: the package imports and exposes a version.

This exists so `python3 -m unittest` is green from the very first commit —
the verification harness works before any real logic lands.
"""
import unittest

import reforge


class SmokeTest(unittest.TestCase):
    def test_version_is_a_string(self):
        self.assertIsInstance(reforge.__version__, str)
        self.assertRegex(reforge.__version__, r"^\d+\.\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
