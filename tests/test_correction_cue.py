import unittest

from juno import config
from juno.core import correctioncue, fold

TEAM = "the team's review prompt always posts a summary comment"


def cue(text: str, preset: str) -> bool:
    return correctioncue.addresses_assistant(
        text, config.PRESETS[preset]["correction_cues"], preset
    )


class Narrowed(unittest.TestCase):
    def test_imperative_and_second_person_fire(self) -> None:
        for preset in ("tr", "multi"):
            for text in (
                "don't open PRs as draft",
                "Do not open PRs as draft",
                "never skip ABC-100 checks",
                "that was wrong, never do that",
                "Always run the linter before you commit",
                "please don't squash the commits",
                "No, you never read the config first",
                "you always forget the changelog",
                "- never push to main",
                "ok, so: don’t use mocks here",
                "stop doing that",
                "I prefer small commits",
                "I'd prefer tabs",
                "I don't want draft PRs",
                "I never want draft PRs",
                "make sure to always run the linter",
                "fix it, but don't touch the tests",
                "fix it and don't touch the tests",
            ):
                with self.subTest(preset=preset, text=text):
                    self.assertTrue(cue(text, preset))

    def test_descriptions_of_others_do_not_fire(self) -> None:
        for preset in ("tr", "multi"):
            for text in (
                TEAM,
                "the bot never retries a failed job",
                "our CI always runs on push and they don't cache",
                "the other team prefers squash merges",
                "I don't know why the deploy is slow",
                "the job runs on push and always posts a summary",
                "the bot builds and never posts",
                "config.always_on is set",
            ):
                with self.subTest(preset=preset, text=text):
                    self.assertFalse(cue(text, preset))

    def test_from_now_on_opens_or_ends_a_clause(self) -> None:
        for text in ("use tabs from now on", "from now on, use tabs", "ok from now on use tabs"):
            with self.subTest(text=text):
                self.assertTrue(cue(text, "multi"))
        self.assertFalse(cue("the team from now on posts weekly summaries", "multi"))

    def test_multi_line_prompt_starts_a_clause_on_each_line(self) -> None:
        text = "the tool posts a summary\nnever post it on my PRs"
        self.assertTrue(cue(text, "multi"))
        self.assertFalse(cue("the tool posts a summary and\nit always runs", "multi"))

    def test_turkish_cues_fire_unless_the_clause_describes_someone(self) -> None:
        for preset in ("tr", "multi"):
            for text in (
                "asla main'e push etme",
                "Her zaman testleri çalıştır",
                "bundan sonra PR'ları draft açma",
                "PR'ları asla draft açma",
                "commit mesajlarını her zaman İngilizce yaz",
                "testleri bundan sonra çalıştır",
                "tamam, her zaman lint çalıştır",
                "sen her zaman aynı hatayı yapıyorsun",
                "ben her zaman pnpm kullanıyorum",
                "takım böyle yapıyor ama sen asla draft açma",
                "hayır, böyle değil",
                "bunu yapma",
                "bunu istemiyorum",
            ):
                with self.subTest(preset=preset, text=text):
                    self.assertTrue(cue(text, preset))
            for text in (
                "takımın review promptu her zaman özet yorum atıyor",
                "bu bot asla tekrar denemiyor",
                "ekip bundan sonra haftalık toplanıyor",
                "ekip her zaman özet attı",
                "bu servis asla yeniden denemez",
                "onlar her zaman squash merge yapıyorlar",
                "Her zamanki gibi derleme yavaş",
            ):
                with self.subTest(preset=preset, text=text):
                    self.assertFalse(cue(text, preset))

    def test_code_spans_do_not_fire(self) -> None:
        for preset in ("tr", "multi"):
            for text in (
                "what does `never` mean in this type signature?",
                "the flag is `--always-make`",
                "the docs show ``don't retry`` as an example",
            ):
                with self.subTest(preset=preset, text=text):
                    self.assertFalse(cue(text, preset))
        self.assertTrue(cue("never use `rm -rf` here", "multi"))

    def test_explicit_list_is_narrowed_too(self) -> None:
        self.assertFalse(correctioncue.addresses_assistant(TEAM, ["always"], "multi"))
        self.assertTrue(correctioncue.addresses_assistant("Always lint", ["always"], "multi"))
        self.assertTrue(correctioncue.addresses_assistant("it is xyz now", ["xyz"], "multi"))


class NoneUnchanged(unittest.TestCase):
    def test_none_matches_exactly_like_has_cue(self) -> None:
        cues = config.PRESETS["none"]["correction_cues"]
        for text in (
            TEAM,
            "don't open PRs as draft",
            "what does `never` mean?",
            "the other team prefers squash merges",
            "run the tests",
            "",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    correctioncue.addresses_assistant(text, cues, "none"),
                    fold.has_cue(text, cues, "none"),
                )
        self.assertTrue(cue(TEAM, "none"))
        self.assertFalse(correctioncue.addresses_assistant("never", [], "none"))


if __name__ == "__main__":
    unittest.main()
