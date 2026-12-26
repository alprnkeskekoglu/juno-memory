"""A question the vault does not cover returns nothing, and a real match is never hidden (#122)."""

import json
import unittest

from juno.core import coverage
from tests.test_question import SearchCase


def unit(word: str, **more: bool) -> coverage.Unit:
    return coverage.Unit(word, [f'"{word}"'], **more)  # type: ignore[arg-type]


class Share(unittest.TestCase):
    def test_a_missing_word_counts_whole_and_a_guess_half(self) -> None:
        units = [unit(w) for w in "abcd"]
        self.assertEqual(coverage.share(units, {0: 1.0}, ()), 0.25)
        self.assertEqual(coverage.share(units, {0: 1.0, 1: 0.5}, ()), 0.375)

    def test_a_missing_word_that_may_have_another_name_counts_a_third(self) -> None:
        units = [unit(w) for w in "abcd"]
        self.assertAlmostEqual(coverage.share(units, {0: 1.0}, {1, 2, 3}), 0.5)

    def test_a_hyphenated_word_counts_once(self) -> None:
        units = coverage.plan("channel-demo zeppelin e-posta", "tr", {}, {})
        self.assertEqual([u.part for u in units], [0.5, 0.5, 1.0, 0.5, 0.5])
        self.assertEqual(coverage.size(units), 3)
        self.assertAlmostEqual(coverage.share(units, {2: 1.0}, ()), 1 / 3)

    def test_a_name_is_found_word_by_word(self) -> None:
        self.assertTrue(coverage.named_in("what about the Retry policy here", "retry policy", "tr"))
        self.assertFalse(coverage.named_in("retry the policy", "Retry policy", "tr"))
        self.assertFalse(coverage.named_in("retry policy", "Retry", "tr"))


class Answers(SearchCase):
    def setUp(self) -> None:
        super().setUp()
        self.put("notes/demo.md", '# Demo day\n\nUser: "ev yapımı bir ekran değil bu".\n')
        self.put("notes/trip.md", "# Spring retrospective\n\nThe team liked the spring release.\n")
        self.put("notes/times.md", "# Load times\n\nLoad times fell in the spring.\n")
        self.put("knowledge/stock.md", "# Stock count\n\nThe count runs at night in ABC-12.\n")
        self.put("knowledge/retry.md", "# Retry policy\n\nThree tries, then the job stops.\n")
        self.put("knowledge/tool.md", "# Tool\n\nSet in conf/limits.toml and src/a/count.py.\n")

    def raw(self, *argv: str) -> dict[str, object]:
        found: dict[str, object] = json.loads(self.sb.cli("search", *argv, "--json")[1])
        return found

    def test_a_question_about_nothing_in_the_vault_returns_nothing(self) -> None:
        for text in (
            "ev yapımı pizza hamuru tarifi",
            "flight times to Lisbon for the spring trip",
            "Kapadokya'da hangi otelde kalacaktık",
        ):
            self.assertEqual(self.paths(text), [], text)

    def test_the_output_says_that_weak_matches_were_held_back(self) -> None:
        text = "ev yapımı pizza hamuru tarifi"
        self.assertEqual(
            self.sb.cli("search", text)[1],
            "no results\n(1 note holds only a few of these words; "
            "ask with fewer words to see more)\n",
        )
        self.assertEqual(self.raw(text)["weak"], 1)
        self.assertEqual(self.paths("ev yapımı"), ["notes/demo.md"])
        self.assertNotIn("weak", self.raw("retry policy"))
        self.assertEqual(self.sb.cli("search", "zzqx")[1], "no results\n")

    def test_one_or_two_topic_words_always_return_their_match(self) -> None:
        self.assertEqual(self.paths("retry"), ["knowledge/retry.md"])
        self.assertEqual(self.paths("where is the stock"), ["knowledge/stock.md"])
        self.assertEqual(self.paths("stock zeppelin"), ["knowledge/stock.md"])

    def test_a_key_path_name_or_title_is_never_hidden(self) -> None:
        rest = "zeppelin umbrella giraffe volcano marmalade"
        for exact, rel in (
            ("ABC-12", "knowledge/stock.md"),
            ("conf/limits.toml", "knowledge/tool.md"),
            ("limits.toml", "knowledge/tool.md"),
            ("src/a/count.py", "knowledge/tool.md"),
            ("retry policy", "knowledge/retry.md"),
            ("spring retrospective", "notes/trip.md"),
        ):
            self.assertIn(rel, self.paths(f"{rest} {exact}"), exact)

    def test_a_translated_word_and_a_user_synonym_count_as_matched(self) -> None:
        self.put("knowledge/night.md", "# Quiet hours\n\nNo push goes out in the night.\n")
        self.assertIn(
            "knowledge/night.md", self.paths("gece gelen bildirimler niye susmuyor, çalıyor")
        )
        text = "carpet sweeping robot schedule"
        self.assertEqual(self.paths(text), [])
        self.put("glossary.md", "- carpet = stock\n- sweeping = count\n")
        self.assertIn("knowledge/stock.md", self.paths(text))

    def test_each_wording_is_judged_on_its_own(self) -> None:
        found = self.paths("flight times to Lisbon for the spring trip", "retry policy")
        self.assertEqual(found, ["knowledge/retry.md"])
        out = self.sb.cli("search", "best zeppelin times umbrella", "retry policy")[1]
        self.assertIn('no results for: "best zeppelin times umbrella"', out)


class AnswersMulti(Answers):
    PRESET = "multi"


if __name__ == "__main__":
    unittest.main()
