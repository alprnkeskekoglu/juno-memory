"""Asking words are not topics: what `juno search` leaves out of a question, and what it keeps
(#122)."""

import json
import os
import unittest

from juno.core import question, search
from tests.support import SandboxCase


class Topic(unittest.TestCase):
    def check(self, preset: str, rows: list[tuple[str, str]]) -> None:
        for text, want in rows:
            with self.subTest(text=text, preset=preset):
                self.assertEqual(question.topic(text, preset), want)

    def test_question_words_leave_and_topic_words_stay(self) -> None:
        for preset in ("tr", "multi"):
            self.check(
                preset,
                [
                    ("taslak dosyası nereye yazılıyor", "taslak dosyası"),
                    ("rapor hangi klasörde duruyor", "rapor klasörde duruyor"),
                    ("yedekler ne kadar süre saklanıyor", "yedekler saklanıyor"),
                    ("faturalarla ilgili notlarımda ne var", "faturalarla ilgili var"),
                    ("ödeme servisi ile ilgili ne yapmıştık", "ödeme servisi"),
                    ("how long do backups live", "backups live"),
                    ("what was the cause of the outage", "cause outage"),
                ],
            )

    def test_a_question_word_that_is_a_topic_here_stays(self) -> None:
        self.check(
            "tr",
            [
                ("çökmenin kök nedeni", "çökmenin kök nedeni"),
                ("kesintinin kök neden analizi", "kesintinin kök neden analizi"),
                ("long tables in print", "long tables print"),
                ("yazılım lisansı", "yazılım lisansı"),
                ("zaman aşımı", "zaman aşımı"),
            ],
        )

    def test_words_that_only_look_like_an_asking_word_stay(self) -> None:
        self.check(
            "tr",
            [
                ("iş akışı", "iş akışı"),
                ("su faturası", "su faturası"),
                ("ön yüz", "ön yüz"),
                ("image size limit", "image size limit"),
                ("o da en iyisi değil şu", "iyisi değil"),
                ("en locale", "en locale"),
                ("IT support hours", "IT support hours"),
                ("durdurma düğmesi", "durdurma düğmesi"),
            ],
        )

    def test_names_paths_and_keys_are_never_asking_words(self) -> None:
        for name in ("docs/how/to.md", "AT-12", "what.is.toml", "https://who.example/are/you"):
            self.assertEqual(question.topic(f"where is {name}", "tr"), name)

    def test_a_standard_or_a_count_is_no_ticket_key(self) -> None:
        for name in ("UTF-8", "ISO-8601", "SHA-256", "RFC-3339", "HTTP-2", "GPT-4"):
            for found in question.scan(f"where is {name} used", "tr"):
                self.assertIsNone(found.span, name)
        self.assertEqual({t.span for t in question.scan("KLM-256", "tr")}, {(0, 7)})

    def test_turkish_words_are_asking_words_in_a_turkish_wording_only(self) -> None:
        for text in ("Kim", "Edirne", "may release", "Kim API review", "Edirne deposu"):
            self.assertEqual(question.topic(text, "tr"), text)
        self.assertEqual(question.topic("what did Kim say about May", "tr"), "Kim say May")
        self.assertEqual(question.topic("toplantıya kim geliyor", "tr"), "toplantıya geliyor")
        self.assertEqual(question.topic("yaptırım maddesi neydi", "tr"), "yaptırım maddesi")

    def test_function_words_alone_are_the_topic(self) -> None:
        self.assertEqual(question.topic("to do", "tr"), "to do")

    def test_question_words_alone_leave_nothing(self) -> None:
        for text in ("neydi", "nasıldı", "ne yapmıştık", "what is it", "nereye"):
            for preset in ("tr", "multi"):
                self.assertEqual(question.topic(text, preset), "", (text, preset))

    def test_turkish_words_are_not_read_under_another_preset(self) -> None:
        self.assertEqual(question.topic("kim report", "none"), "kim report")


class Tails(unittest.TestCase):
    def left(self, text: str, preset: str = "tr") -> list[str]:
        return search.query_terms(text, preset, skip=question.tails(text, preset)).words

    def test_the_ending_after_an_apostrophe_is_no_word(self) -> None:
        for text, want in [
            ("Security Task'ta", ["Security", "Task"]),
            ("key\u2019e", ["key"]),
            ("cluster'ını cluster'larımızdaki", ["cluster", "cluster"]),
            ("webhook'ların depo'dakiler", ["webhook", "depo"]),
            ("lanternfish'in Kapadokya'da", ["lanternfish", "Kapadokya"]),
            ("VNP-77'nin", ["VNP", "77"]),
            ("the user's card", ["the", "user", "card"]),
            ("don't cache it", ["cache", "it"]),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.left(text), want)

    def test_other_words_with_an_apostrophe_stay_whole(self) -> None:
        self.assertEqual(
            self.left("o'reilly l'una d'artagnan"), ["o", "reilly", "l", "una", "d", "artagnan"]
        )
        self.assertEqual(self.left("'tan' rengi"), ["tan", "rengi"])
        self.assertEqual(self.left("Task'ta", "none"), ["Task", "ta"])


BOARD = (
    "The board has several work item types and each one has a template with its own fields. "
    "Pick the type first, since the template cannot be changed later without losing text. "
)
DECOYS = ("handoffs", "notes", "ideas", "decisions", "tasks", "procedures")


class SearchCase(SandboxCase):
    PRESET = "tr"

    def setUp(self) -> None:
        super().setUp()
        os.makedirs(os.path.dirname(self.sb.config), exist_ok=True)
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(f'[language]\npreset = "{self.PRESET}"\n')
        os.makedirs(self.sb.vault)

    def put(self, rel: str, text: str) -> None:
        path = os.path.join(self.sb.vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def paths(self, *argv: str) -> list[str]:
        code, out = self.sb.cli("search", *argv, "--json")
        self.assertEqual(code, 0)
        return [r["relpath"] for r in json.loads(out)["results"]]


class Questions(SearchCase):
    def setUp(self) -> None:
        super().setUp()
        self.put(
            "knowledge/work-items.md",
            f"# Work items\n\n{BOARD * 2}For a Security Task the technical part goes into the "
            f"details field. {BOARD * 2}\n",
        )
        for n in range(150):  # so that the quoted question words are rare words of this vault
            self.put(f"knowledge/item-{n}.md", f"# Item {n}\n\nPump {n} was oiled on day {n}.\n")
        for folder in DECOYS:
            for n in range(2):
                self.put(
                    f"{folder}/quote-{n}.md",
                    f"# Quote {n}: {folder} nereye yazılıyor\n\nThe user asked where the {folder} "
                    "of this project go.\n",
                )

    def test_the_topic_beats_notes_that_quote_the_question_words(self) -> None:
        found = self.paths("Security Task'ta teknik bölüm nereye yazılıyor")
        self.assertIn("knowledge/work-items.md", found[:5])

    def test_question_words_alone_find_nothing(self) -> None:
        for text in ("nereye", "nereye yazılıyor", "neydi", "what is it"):
            self.assertEqual(self.paths(text), [], text)

    def test_an_asking_word_beside_its_topic_in_a_title_is_searched(self) -> None:
        self.put("notes/hakkinda.md", "# Hakkında sayfası\n\nThe page lists the team.\n")
        for n in range(6):
            self.put(f"ideas/sayfa-{n}.md", f"# Sayfa {n}\n\nsayfası sayfası sayfası {n}\n")
        self.assertEqual(self.paths("hakkında sayfası")[0], "notes/hakkinda.md")
        self.assertEqual(self.paths("hakkında sayfası nerede")[0], "notes/hakkinda.md")

    def test_an_ending_after_an_apostrophe_matches_nothing_and_is_not_listed(self) -> None:
        self.put("notes/tone.md", "# Tone\n\nta ta ta\n")
        out = self.sb.cli("search", "Security Task'ta")[1]
        self.assertIn("knowledge/work-items.md", out)
        self.assertNotIn("notes/tone.md", out)
        self.assertNotIn("unmatched", out)

    def test_question_words_are_not_listed_as_unmatched(self) -> None:
        out = self.sb.cli("search", "Security Task teknik nereye")[1]
        self.assertIn("unmatched: teknik\n", out)


class QuestionsMulti(Questions):
    PRESET = "multi"


if __name__ == "__main__":
    unittest.main()
