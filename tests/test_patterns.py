"""What a `guard:` or `error:` pattern of a pitfall may be (#119, #126)."""

import threading
import time
import unittest

from juno.adapters import patternrun
from juno.core import patterns
from tests.support import slack, timing


class Problem(unittest.TestCase):
    def test_usable_patterns_pass(self) -> None:
        for pattern in (
            "no matches found",
            r"--include=\*",
            r"--include=[^'\"\s]*\*",
            r"\bls\b",
            r"git(?:\s+-C\s+\S+)?\s+push",
            r"(?i)zsh: no matches",
            r"(?:foo|bar)+x",
            r"^zsh: .* not found$",
            r"(?:a++)+bc",
        ):
            self.assertIsNone(patterns.problem(pattern), pattern)

    def test_an_invalid_expression_is_named(self) -> None:
        why = patterns.problem("(foo")
        assert why is not None
        self.assertIn("not a valid regular expression", why)
        self.assertIn("unterminated subpattern", why)

    def test_length_separator_control_character_and_link_are_refused(self) -> None:
        for pattern in ("ab", "x" * 201, "foo · bar", "foo\nbar", " foo", "[[:alpha:]]x"):
            self.assertIsNotNone(patterns.problem(pattern), pattern)

    def test_patterns_that_match_nothing_or_everything_are_refused(self) -> None:
        for pattern in ("foo|", "(?:abc)*", "(?=foo)", r"\b\b", r"\w+\s", "...", r"[^x]+"):
            self.assertIsNotNone(patterns.problem(pattern), pattern)

    def test_shapes_that_backtrack_without_end_are_refused(self) -> None:
        for pattern in (
            "(a+)+b",
            r"(\w+\s?)*x",
            "(a|ab)*c",
            "(?:foo|fob|f)*x",
            "(a?){25}a{25}",
            "(?:(?:a?){9}){9}b",
            r"(ab+)\1",
            ".*a.*b.*c.*d",
        ):
            why = patterns.problem(pattern)
            assert why is not None, pattern
            self.assertIn("very long", why, pattern)

    def test_line_problem_names_the_field(self) -> None:
        line = "- t · triggers: a · guard: {} · error: {} · e · 2026-01-02"
        self.assertIsNone(patterns.line_problem(line.format("foo", "bar")))
        self.assertIn("`guard:`", patterns.line_problem(line.format("(foo", "bar")) or "")
        self.assertIn("`error:`", patterns.line_problem(line.format("foo", "(bar")) or "")
        self.assertIsNone(patterns.line_problem("- no pitfall line"))

    def test_literal_characters_measure_how_specific_a_pattern_is(self) -> None:
        self.assertEqual(patterns.literal_chars("no matches found"), 16)
        self.assertEqual(patterns.literal_chars(r"foo\s+.*bar"), 6)
        self.assertEqual(patterns.literal_chars("(?:foo|x)[Ee]nd(?:zz)?"), 4)


class Search(unittest.TestCase):
    def test_a_long_text_is_searched_at_its_start_and_its_end_only(self) -> None:
        filler = "x" * 15000
        self.assertTrue(patterns.search("needle", "needle" + filler * 2))
        self.assertTrue(patterns.search("needle", filler * 2 + "needle"))
        self.assertFalse(patterns.search("needle", filler + "needle" + filler))
        self.assertTrue(patterns.search("needle", "x" * 9000 + "needle" + "x" * 9000))

    def test_the_two_ends_are_not_joined(self) -> None:
        text = "x" * 9996 + "need" + "y" * 5000 + "le" + "x" * 9998
        self.assertFalse(patterns.search("needle", text))

    def test_caret_and_dollar_mean_a_line(self) -> None:
        self.assertTrue(patterns.search("^zsh: no$", "Exit code 1\nzsh: no\nmore"))


class TimeLimit(unittest.TestCase):
    @timing
    def test_a_search_without_end_is_stopped(self) -> None:
        started = time.monotonic()
        with self.assertRaises(patternrun.TooSlow):
            patternrun.found("(a+)+b", "a" * 60)  # refused by `problem`; here as the worst case
        self.assertLess(time.monotonic() - started, slack(1.0))
        self.assertFalse(patternrun.quietly("(a+)+b", "a" * 60))

    def test_a_search_works_off_the_main_thread(self) -> None:
        seen: list[bool] = []
        thread = threading.Thread(target=lambda: seen.append(patternrun.found("foo", "a foo")))
        thread.start()
        thread.join()
        self.assertEqual(seen, [True])


if __name__ == "__main__":
    unittest.main()
