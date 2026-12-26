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

    def test_one_shared_word_is_a_coincidence_and_two_are_a_subject(self) -> None:
        units = [unit(w) for w in "abcdefg"]
        for held, want in (
            ({0: 1.0}, False),
            ({0: 1.0, 1: 0.5}, False),  # a typo fix or a stem is a guess
            ({0: 1.0, 1: 1.0}, True),
        ):
            self.assertEqual(coverage.answers(units, held, ()), want, held)
        self.assertTrue(coverage.answers(units[:3], {0: 1.0}, ()))  # a third of a short one
        self.assertFalse(coverage.answers(units[:4], {0: 1.0}, ()))
        self.assertTrue(coverage.answers([*units, unit("ABC-12", fixed=True)], {7: 1.0}, ()))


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
            "cheap flight to Lisbon for the spring break",
            "Kapadokya'da hangi otelde kalacaktık",
        ):
            self.assertEqual(self.paths(text), [], text)

    def test_two_words_in_common_are_shown(self) -> None:
        # Not about the trip, but nothing tells this note from the right one of another question:
        # hiding a right note is worse than showing a weak one.
        found = self.paths("flight times to Lisbon for the spring trip")
        self.assertIn("notes/times.md", found)

    def test_what_was_held_back_is_named_and_listed_only_on_request(self) -> None:
        text = "ev yapımı pizza hamuru tarifi"
        notice = "(1 weak match held back: too few of the words asked; --weak lists them)\n"
        self.assertEqual(self.sb.cli("search", text)[1], "no results\n" + notice)
        out = self.sb.cli("search", text, "--weak")[1]
        self.assertTrue(out.startswith("no results\n1 weak match, "), out)
        self.assertIn("\n  notes/demo.md · Demo day · ", out)
        self.assertEqual((self.raw(text)["weak"], self.raw(text)["results"]), (1, []))
        self.assertNotIn("weak_matches", self.raw(text))
        (listed,) = self.raw(text, "--weak")["weak_matches"]  # type: ignore[misc]
        self.assertEqual(listed["relpath"], "notes/demo.md")
        self.assertEqual(self.paths("ev yapımı"), ["notes/demo.md"])
        self.assertNotIn("weak", self.raw("retry policy", "--weak"))
        self.assertEqual(self.sb.cli("search", "zzqx", "--weak")[1], "no results\n")

    def test_a_weak_match_is_named_beside_the_hits_of_another_wording(self) -> None:
        argv = ("ev yapımı pizza hamuru tarifi", "retry policy")
        out = self.sb.cli("search", *argv)[1]
        self.assertIn("knowledge/retry.md · Retry policy", out)
        self.assertIn('no results for: "ev yapımı pizza hamuru tarifi"\n(1 weak match held', out)
        self.assertIn("\n  notes/demo.md · Demo day · ", self.sb.cli("search", *argv, "--weak")[1])
        self.assertEqual(self.raw(*argv)["weak"], 1)

    def test_a_weak_match_another_wording_returns_is_not_listed_twice(self) -> None:
        self.assertNotIn("weak", self.raw("ev yapımı pizza hamuru tarifi", "demo day"))

    def test_a_wording_whose_asking_words_are_unknown_is_never_cut(self) -> None:
        for text in (
            "wie lange dauert der spring Urlaub in Lissabon",
            "cuando termina el viaje spring a Lisboa",
            "spring zeppelin umbrella giraffe volcano",  # a list of keywords
        ):
            self.assertIn("notes/trip.md", self.paths(text), text)

    def test_a_short_verb_does_not_bring_words_that_only_start_like_it(self) -> None:
        self.put("notes/verify.md", "# Verify\n\nVerify the vertical verdict of the veri tables.\n")
        self.put("notes/gave.md", "# Quote\n\nUser: verdi.\n")
        found = self.paths("zeplin veriyor")
        self.assertIn("notes/gave.md", found)
        self.assertNotIn("notes/verify.md", found)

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
        found = self.paths("cheap flight to Lisbon for the spring break", "retry policy")
        self.assertEqual(found, ["knowledge/retry.md"])
        text = "where is the zeppelin times umbrella giraffe"
        out = self.sb.cli("search", text, "retry policy")[1]
        self.assertIn(f'no results for: "{text}"', out)


class AnswersMulti(Answers):
    PRESET = "multi"


if __name__ == "__main__":
    unittest.main()
