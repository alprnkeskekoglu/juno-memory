"""A near-duplicate replaces the line it repeats; one that says the opposite never does."""

import unittest

from juno.core import writegate
from tests.test_empty_files import QUOTE, Base

TAIL = "the batch command during the night, it locks the primary index for hours"
OPPOSITE = (
    ("none", f"Never run {TAIL}", f"Run {TAIL}"),
    ("none", f"Do not run {TAIL}", f"Run {TAIL}"),
    ("none", f"You can run {TAIL}", f"You can't run {TAIL}"),
    ("none", f"Run it only at noon, {TAIL}", f"Run it unless at noon, {TAIL}"),
    ("none", f"Exports are enabled in {TAIL}", f"Exports are disabled in {TAIL}"),
    ("tr", "Gece toplu komutu kuyrukta çalıştırma, dizin durur", "Gece toplu komutu kuyrukta çalıştır, dizin durur"),
    ("tr", "Göç betiği yedekten önce çalıştırılmamalı, kuyruk durur", "Göç betiği yedekten önce çalıştırılmalı, kuyruk durur"),
    ("tr", "Dışa aktarma işi gece yeni kovayı kullanacak, eskisi silinir", "Dışa aktarma işi gece yeni kovayı kullanmayacak, eskisi silinir"),
    ("tr", "Yayın için onay gerekmez, cuma günü de yapılır", "Yayın için onay gerekir, cuma günü de yapılır"),
)  # fmt: skip
SAME = (
    ("none", f"Run {TAIL}", f"Always run {TAIL}"),
    ("none", f"Never run {TAIL}", f"Please never run {TAIL}"),
    ("tr", "Toplu komut her öğeyi günlüğe yazar ve durur", "Toplu komut her öğeyi günlüğüne yazar ve durur"),
)  # fmt: skip


class Near(unittest.TestCase):
    def test_a_negated_or_opposite_line_is_no_duplicate(self) -> None:
        for preset, a, b in OPPOSITE:
            for old, new in ((a, b), (b, a)):
                with self.subTest(old=old, new=new):
                    self.assertIsNone(writegate.duplicate([old], new, preset))
                    self.assertEqual(writegate.duplicate([old, new], new, preset), (1, True))

    def test_a_reworded_line_still_is_one(self) -> None:
        for preset, a, b in SAME:
            for old, new in ((a, b), (b, a)):
                with self.subTest(old=old, new=new):
                    self.assertEqual(writegate.duplicate([old], new, preset), (0, False))


class Verb(Base):
    def test_a_warning_is_not_replaced_by_its_opposite(self) -> None:
        for text in (f"Never run {TAIL}", f"Run {TAIL}"):
            self.ok("knowledge", "add", "--topic", "app-batch", "--evidence", QUOTE, text)
        kept = self.get("knowledge/app-batch.md")
        self.assertIn(f"- Never run {TAIL}", kept)
        self.assertIn(f"- Run {TAIL}", kept)


del Base

if __name__ == "__main__":
    unittest.main()
