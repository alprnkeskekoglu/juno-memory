"""The Turkish-to-English glossary as `juno search` uses it (#93): which words are translated,
under which preset, and what stays as typed."""

import unittest
from unittest import mock

from juno.core import glossary


def added(text: str, preset: str = "tr") -> list[str]:
    return [t for terms in glossary.for_search(text, preset).values() for t in terms]


class NewEntries(unittest.TestCase):
    def test_new_entries_map_as_expected(self) -> None:
        for word, english in [
            ("sessiz", "silence"),
            ("sessize", "silence"),
            ("mükerrer", "duplicate"),
            ("izin", "permission"),
            ("izni", "permission"),
            ("temizlik", "cleanup"),
            ("doğrulama", "verification"),
            ("gölge", "shadow"),
        ]:
            with self.subTest(word=word):
                self.assertIn(english, glossary.english_terms(word))
                self.assertIn(english, added(word))

    def test_every_stem_is_long_enough(self) -> None:
        self.assertEqual([s for s in glossary.GLOSSARY if len(s) < glossary.STEM_MIN], [])


class ForSearch(unittest.TestCase):
    def test_turkish_words_map_to_their_english_terms(self) -> None:
        self.assertEqual(
            glossary.for_search("job alarmını sessize aldık", "tr"),
            {"sessize": ["silence", "mute", "quiet"]},
        )
        self.assertEqual(glossary.for_search("dalları temizledik", "tr")["dalları"], ["branch"])

    def test_preset_none_adds_nothing(self) -> None:
        self.assertEqual(glossary.for_search("job alarmını sessize aldık", "none"), {})

    def test_multi_translates_only_text_that_looks_turkish(self) -> None:
        self.assertIn("silence", added("job alarmını sessize aldık", "multi"))
        self.assertEqual(added("sessize aldik", "multi"), [])
        self.assertIn("silence", added("sessize aldik", "tr"))

    def test_english_queries_add_nothing(self) -> None:
        for text in (
            "silence noisy job alert snooze",
            "notification notes notebook notion notarize",
            "silicon rotate rotated rotation panorama yolo",
            "testing models sprint segments sms",
            "the export job did not run",
        ):
            with self.subTest(text=text):
                self.assertEqual(glossary.for_search(text, "tr"), {})

    def test_english_words_in_a_mixed_query_are_not_translated_again(self) -> None:
        got = glossary.for_search("yayın notları silence notification", "tr")
        self.assertEqual(sorted(got), ["notları", "yayın"])

    def test_short_stems_need_a_turkish_ending(self) -> None:
        self.assertEqual(added("notu"), ["note"])
        self.assertEqual(added("dalda"), ["branch"])
        self.assertEqual(added("rotası"), ["route"])
        self.assertEqual(added("rotate"), [])
        self.assertEqual(added("silence"), [])

    def test_a_longer_word_that_goes_on_with_s_is_another_word(self) -> None:
        for word in ("yükselttik", "yüksek", "yolsa"):  # raised, high, if it is a road
            self.assertEqual(added(word), [], word)
        self.assertEqual(added("yükü"), ["payload", "load"])
        self.assertEqual(added("işçisi"), ["worker"])

    def test_stems_under_three_letters_never_expand(self) -> None:
        with mock.patch.dict(glossary.GLOSSARY, {"iş": "job work"}):
            self.assertEqual(glossary.english_terms("işler bitti"), [])
            self.assertEqual(glossary.for_search("işler bitti", "tr"), {})


if __name__ == "__main__":
    unittest.main()
