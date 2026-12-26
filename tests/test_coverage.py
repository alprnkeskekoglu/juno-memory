"""Hits rank by the rare words of the question they hold (#122)."""

import unittest

from juno.core import coverage
from tests.test_question import DECOYS, SearchCase


class Plan(unittest.TestCase):
    def units(
        self, text: str, preset: str = "tr", **added: dict[str, list[str]]
    ) -> list[coverage.Unit]:
        return coverage.plan(text, preset, added.get("english", {}), added.get("synonyms", {}))

    def test_topic_words_are_units_and_asking_words_are_not(self) -> None:
        found = self.units("Security Task'ta teknik bölüm nereye yazılıyor")
        self.assertEqual([u.word for u in found], ["Security", "Task", "teknik", "bölüm"])
        self.assertEqual([u.name for u in found], [True, True, False, False])

    def test_a_key_a_path_and_a_url_are_one_unit_each(self) -> None:
        text = "ABC-12 breaks src/render/paginate.py, see https://x.com/jack/1 and config.toml"
        fixed = [(u.word, u.terms) for u in self.units(text) if u.fixed]
        self.assertEqual(
            fixed,
            [
                ("ABC-12", ['"ABC 12"']),
                ("src/render/paginate.py,", ['"src render paginate py"', '"paginate py"']),
                ("https://x.com/jack/1", ['"x com"']),
                ("config.toml", ['"config toml"']),
            ],
        )

    def test_added_words_belong_to_the_word_they_stand_for(self) -> None:
        found = self.units(
            "webhook'ların zaman aşımı hatası",
            english={"zaman aşım": ["timeout"], "hatası": ["error", "bug"]},
            synonyms={"webhook": ["callback url"]},
        )
        self.assertEqual(
            {u.word: u.terms[1:] for u in found},
            {
                "webhook": ['"callback url"'],
                "zaman": ['"timeout"'],
                "aşimi": ['"timeout"'],
                "hatasi": ['"error"', '"bug"'],
            },
        )

    def test_a_guess_counts_half_and_a_fixed_unit_comes_first(self) -> None:
        units = [
            coverage.Unit("a", ['"a"']),
            coverage.Unit("b", ['"b"']),
            coverage.Unit("K-1", ['"K 1"'], fixed=True),
        ]
        weights = [2.0, 2.0, 5.0]
        keys = [
            coverage.rank_key(units, weights, h)
            for h in ({0: 1.0}, {0: 0.5}, {2: 1.0}, {0: 1.0, 1: 1.0})
        ]
        self.assertEqual(sorted(range(4), key=keys.__getitem__, reverse=True), [2, 3, 0, 1])


class Ranking(SearchCase):
    def setUp(self) -> None:
        super().setUp()
        for n in range(150):
            self.put(f"knowledge/item-{n}.md", f"# Item {n}\n\nPump {n} was oiled on day {n}.\n")

    def test_a_rare_word_in_the_text_beats_common_words_in_titles(self) -> None:
        self.put(
            "knowledge/work-items.md",
            "# Work items\n\nEach type has a template with its own fields. " * 6
            + "For a Security Task the technical part goes into the details field.\n",
        )
        for folder in DECOYS:
            for n in range(2):
                self.put(
                    f"{folder}/quote-{n}.md",
                    f"# Task {n}: {folder} nereye yazılıyor\n\nIt went on.\n",
                )
        found = self.paths("Security Task'ta teknik bölüm nereye yazılıyor")
        self.assertEqual(found[0], "knowledge/work-items.md")
        # Neither asked in Turkish nor translated: BM25 alone decides, as for an English query.
        self.assertIn("knowledge/work-items.md", self.paths("Security Task teknik"))

    def test_a_ticket_key_a_path_or_a_name_is_always_a_rare_word(self) -> None:
        self.put(
            "notes/exact.md", "# Exact\n\nSeen in ABC-12, src/render/paginate.py and limits.toml.\n"
        )
        for n in range(8):
            self.put(
                f"ideas/pump-{n}.md",
                f"# Leaky valve {n}\n\nABC-1{n + 3} src render limits leaky valve.\n",
            )
        for name in ("ABC-12", "src/render/paginate.py", "render/paginate.py", "limits.toml"):
            self.assertEqual(self.paths(f"leaky valve {name}")[0], "notes/exact.md", name)

    def test_an_english_note_holding_every_word_stays_first(self) -> None:
        self.put(
            "notes/flush.md", "# Flush order\n\nThe cache is flushed before the index is built.\n"
        )
        self.put("notes/cache.md", "# Cache cache cache\n\ncache cache index notes\n")
        self.assertEqual(self.paths("when is the cache flushed")[0], "notes/flush.md")

    def test_the_words_of_one_translated_word_count_once(self) -> None:
        # "gece" gives nightly and night, "bildirim" notification and push: a note that holds
        # both ideas beats one that holds two words for the same idea.
        self.put(
            "notes/one.md", "# Nightly night\n\nThe nightly night shift report, every night.\n"
        )
        self.put(
            "notes/both.md", "# Quiet hours\n\nNo push goes out in the night to any user at all.\n"
        )
        self.assertEqual(self.paths("gece bildirimleri")[0], "notes/both.md")


if __name__ == "__main__":
    unittest.main()
