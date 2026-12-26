"""The search measure of #122 counts what `juno search` returns, per language."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from typing import Any
from unittest import mock

from tests.support import searchbench

LONG = (
    "The nightly importer writes each parcel once. A second pass compares the totals with the "
    "ledger and stops when they differ by more than one percent, so a broken feed never reaches "
    "the warehouse tables."
)
NOTES = {
    "notes": [
        {"path": "notes/kite.md", "text": "# Kite\n\nKites need a steady wind.\n"},
        {"path": "notes/kavun.md", "text": "# Kavun\n\nkavun fidesi ve sulama notu\n"},
        {"path": "knowledge/feed.md", "text": f"# Feed\n\n{LONG}\n", "facts": ["koli aktarma"]},
    ]
}
QUESTIONS = {
    "questions": [
        {"id": "a", "lang": "en", "question": "steady wind", "expect": "notes/kite.md"},
        {"id": "b", "lang": "tr", "question": "kavun sulama", "expect": ["notes/kavun.md"]},
        {"id": "c", "lang": "tr", "question": "koli", "expect": "knowledge/feed.md"},
        {"id": "d", "lang": "en", "question": "xylophone", "control": True},
        {"id": "e", "lang": "tr", "question": "kavun", "control": True},
    ]
}


class Measure(unittest.TestCase):
    def main(self, *flags: str, questions: Any = QUESTIONS) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for name, data in (("notes.json", NOTES), ("questions.json", questions)):
                paths.append(os.path.join(folder, name))
                with open(paths[-1], "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = searchbench.main([*paths, *flags])
        return code, out.getvalue()

    def test_totals_per_language_without_any_question(self) -> None:
        code, out = self.main("--keys-weight", "2")
        self.assertEqual(code, 0, out)
        self.assertIn("en   hit@1 1/1  hit@5 1/1  controls passed 1/1", out)
        self.assertIn("tr   hit@1 2/2  hit@5 2/2  controls passed 0/1", out)
        self.assertIn("all  hit@1 3/3  hit@5 3/3  controls passed 1/2", out)
        self.assertNotIn("kavun", out)
        self.assertNotIn("results", json.loads(self.main("--json")[1]))

    def test_detail_names_the_failed_control_and_what_it_got(self) -> None:
        out = self.main("--detail")[1]
        self.assertIn("FAIL  kavun", out)
        self.assertIn("got: notes/kavun.md", out)

    def test_fact_keys_count_only_with_a_weight_and_the_default_is_junos(self) -> None:
        out = self.main()[1]
        self.assertIn("keys weight 0", out)
        self.assertIn("tr   hit@1 1/2", out)

    def test_a_rank_past_the_limit_is_no_hit(self) -> None:
        hits = [{"relpath": f"notes/{n}.md", "snippet": ""} for n in range(6)]
        hits.append({"relpath": "notes/kite.md", "snippet": ""})
        only = {"questions": QUESTIONS["questions"][:1]}
        with mock.patch.object(searchbench, "ask", return_value=hits):
            self.assertIn("hit@5 0/1", self.main(questions=only)[1])

    def test_the_recall_block_can_be_measured(self) -> None:
        out = self.main("--recall", "--detail")[1]
        self.assertIn("en   hit@1 1/1  hit@5 1/1  controls passed 1/1", out)
        self.assertIn("got: notes/kavun.md", out)

    def test_a_question_may_start_with_a_dash(self) -> None:
        only = [{"lang": "en", "question": "--steady wind", "expect": "notes/kite.md"}]
        self.assertIn("hit@1 1/1", self.main(questions=only)[1])

    def test_a_mistake_in_the_set_is_refused(self) -> None:
        for row in (
            {"lang": "tr", "question": "q", "expect": "notes/none.md"},
            {"lang": "tr", "question": "q"},
            {"lang": "tr", "question": "q", "expect": "notes/kite.md", "control": True},
            {"question": "q", "expect": "notes/kite.md"},
        ):
            code, out = self.main(questions=[row])
            self.assertEqual(code, 2, row)
            self.assertIn("bad set", out)


if __name__ == "__main__":
    unittest.main()
