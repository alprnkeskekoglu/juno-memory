import unittest

from juno.core import fold, topics, triggerprop


class LooksTurkish(unittest.TestCase):
    def test_english_text_is_not_turkish(self) -> None:
        for text in ("fix the login page", "the plugin is broken", "update the tracker"):
            with self.subTest(text=text):
                self.assertFalse(fold.looks_turkish(text))

    def test_turkish_letters_suffixes_and_function_words(self) -> None:
        for text in ("login sayfası bozuk", "deploy'u kontrol et", "kuyruk ne kadar bekler"):
            with self.subTest(text=text):
                self.assertTrue(fold.looks_turkish(text))


class Stems(unittest.TestCase):
    def test_multi_does_not_stem_english_words(self) -> None:
        for text in ("fix the login page", "the plugin is broken", "update the tracker"):
            with self.subTest(text=text):
                self.assertEqual(topics.search_text(text, "multi"), fold.fold(text, "multi"))

    def test_multi_stems_turkish_text_like_tr(self) -> None:
        text = "deploy'u kontrol et"
        self.assertEqual(topics.search_text(text, "multi"), topics.search_text(text, "tr"))
        self.assertIn("deploy", topics.search_text(text, "multi").splitlines())

    def test_a_short_trigger_does_not_fire_on_a_longer_english_word(self) -> None:
        entries = [["log", "knowledge/log.md", ["log"]]]
        self.assertEqual(topics.matches(entries, "fix the login page", "multi"), [])
        self.assertEqual(topics.matches(entries, "check the log file", "multi"), entries)


class UserForms(unittest.TestCase):
    def test_english_prompt_proposes_no_user_form_under_multi(self) -> None:
        self.assertEqual(
            triggerprop.user_forms("another queue question", "Retry queue", [], "multi", []), []
        )

    def test_turkish_prompt_proposes_user_forms_under_multi(self) -> None:
        said = "kuyruk mesajlari ne kadar bekler"
        self.assertIn("kuyruk", triggerprop.user_forms(said, "Retry queue", [], "multi", []))


if __name__ == "__main__":
    unittest.main()
