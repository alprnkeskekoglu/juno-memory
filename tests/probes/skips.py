import unittest


class Probe(unittest.TestCase):
    def test_runs(self) -> None:
        pass

    def test_skips(self) -> None:
        self.skipTest("tool not installed")
