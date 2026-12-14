import unittest

from juno import config
from juno.core import fold, topics, triggerprop, voicecollect, voicecues

ENGLISH = (
    "don't break the login page",
    "the user's plugin",
    "I've updated the plugin once",
    "declare a var for the login",
    "look at the ticket",
    "this is not the note I wanted",
    "during the procedure",
    "we decided to keep it",
    "from now on use pnpm",
)


class LooksTurkish(unittest.TestCase):
    def test_english_text_is_not_turkish(self) -> None:
        for text in ("fix the login page", "the plugin is broken", "update the tracker", *ENGLISH):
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

    def test_turkish_prompt_proposes_only_words_the_item_carries_under_multi(self) -> None:
        said = "kuyruk mesajlari broker icin ne kadar bekler"
        got = triggerprop.user_forms(said, "Retry queue broker", [], "multi", [])
        self.assertEqual(got, ["broker"])


def draft(text: str, preset: str) -> bool:
    p = voicecues.PRESETS[preset]
    return voicecollect.draft_request(
        text, preset, p["draft_cues"], p["draft_verbs"], p["draft_targets"], p["standing_cues"]
    )


class EnglishIsUnchanged(unittest.TestCase):
    """Under multi an English prompt reads exactly as under none."""

    def test_cues_drafts_and_stems_match_none(self) -> None:
        for text in ENGLISH:
            for key in ("correction_cues", "decision_cues", "user_cues", "self_cues"):
                with self.subTest(text=text, key=key):
                    self.assertEqual(
                        fold.has_cue(text, config.PRESETS["multi"][key], "multi"),
                        fold.has_cue(text, config.PRESETS["none"][key], "none"),
                    )
            with self.subTest(text=text, check="draft"):
                self.assertEqual(draft(text, "multi"), draft(text, "none"))
            with self.subTest(text=text, check="stems"):
                self.assertEqual(topics.search_text(text, "multi"), fold.fold(text, "multi"))

    def test_turkish_prompts_get_the_turkish_cues(self) -> None:
        self.assertTrue(draft("ona bir mesaj at", "multi"))
        self.assertTrue(fold.has_cue("yine olmadı", config.PRESETS["multi"]["user_cues"], "multi"))


if __name__ == "__main__":
    unittest.main()
