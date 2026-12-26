"""The two development sets of #122 stay found: hiding the right note is worse than a weak one.
Never the holdout part (tests/fixtures/search122/README.md)."""

import os
import unittest
from typing import Any

from tests.support import searchbench

SETS = os.path.join(os.path.dirname(__file__), "fixtures", "search122")


class Sets(unittest.TestCase):
    def measure(self, name: str, preset: str, more: bool, recall: bool = False) -> dict[str, Any]:
        notes: dict[str, Any] = {}
        for part in ("notes", "notes2")[: 2 if more else 1]:
            notes |= searchbench.notes_of(searchbench.load(os.path.join(SETS, f"{part}.json")))
        rows = searchbench.questions_of(searchbench.load(os.path.join(SETS, f"{name}.json")), notes)
        limit = 3 if recall else 5
        found: dict[str, Any] = searchbench.measure(
            notes, rows, preset, limit, 0.0, recall, "KLM" if more else ""
        )
        return found

    def test_the_questions_keep_their_notes(self) -> None:
        for name, preset, hits, controls in (
            ("dev", "tr", 23, 8),
            ("dev2", "tr", 69, 6),
            ("dev2", "none", 71, 3),
        ):
            with self.subTest(name=name, preset=preset):
                every = self.measure(name, preset, more=name == "dev2")["summary"]["all"]
                self.assertGreaterEqual(every["hit_at_k"], hits)
                self.assertGreaterEqual(every["controls_passed"], controls)

    def test_no_recall_prompt_loses_its_note(self) -> None:
        every = self.measure("recall2", "tr", more=True, recall=True)["summary"]["all"]
        self.assertEqual(every["hit_at_k"], 22)


if __name__ == "__main__":
    unittest.main()
