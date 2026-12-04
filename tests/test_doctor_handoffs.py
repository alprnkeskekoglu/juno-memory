import unittest

from juno.core import doctor_handoffs as dh

EMPTY = "# Handoffs · alpha\n"
CARD = "# Handoffs · beta\n\n## 2026-01-01 10:00 · - · work · abcd1234\nDid it.\n"


class EmptyHandoffs(unittest.TestCase):
    def test_only_unlinked_empty_files_are_removable(self) -> None:
        files = {"alpha.md": EMPTY, "beta.md": CARD, "gamma.md": "# Handoffs · gamma\n\n"}
        linked = dh.link_targets(["see [[gamma|the gamma work]] and [[handoffs/zeta.md]]"])
        self.assertEqual(dh.removable(files, linked), ["alpha.md"])
        self.assertEqual(dh.removable({"zeta.md": EMPTY}, linked), [])

    def test_check_names_the_command(self) -> None:
        self.assertEqual(dh.empty_handoff_checks({"beta.md": CARD}, set()), [])
        status, name, text = dh.empty_handoff_checks({"alpha.md": EMPTY}, set())[0]
        self.assertEqual((status, name), ("WARN", "handoffs"))
        self.assertIn("juno migrate --cards", text)


if __name__ == "__main__":
    unittest.main()
