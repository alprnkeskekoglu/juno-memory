"""Near-duplicate rules (#86): the threshold, tuned on both kinds of synthetic pair."""

import unittest

from juno.config import PRESETS
from juno.core import doctor_ruledup, ruledup, rulepolicy
from juno.core.errors import CONFLICT, Refused

LONG = (
    "Always write release notes in plain English (for every release): changes one per line, "
    "ticket key first, version in the title, no marketing words, no emoji."
)
# Rewordings of one instruction: each pair must match.
SAME = (
    (
        "Talk with the user in Turkish everywhere they read it.",
        "Always talk with the user in Turkish, everywhere they read it.",
    ),
    ("Run the formatter before every commit", "Always run the formatter before committing"),
    (
        "Keep pull request descriptions under ten lines",
        "Always keep pull request descriptions under ten lines, please.",
    ),
    ("Use tabs for indentation in shell scripts", "Indent shell scripts with tabs"),
    ("Ask before deleting any branch", "Always ask me before you delete a branch"),
    (
        "Write release notes in plain English: one line per change, the ticket key first, "
        "no marketing words.",
        LONG,
    ),
    ("Write release notes in plain English and apply this in every release.", LONG),
    ("Be terse.", "Be terse!"),
)
# Rules that share a subject or scope word but say different things: none may match.
DIFFERENT = (
    ("Talk with the user in Turkish everywhere they read it.", "Write commits in English"),
    ("Talk with the user in Turkish everywhere they read it.", "Write ticket comments in Turkish"),
    ("Write commits in English", "Write code comments in English"),
    ("Run the formatter before every commit", "Run the tests before every push"),
    (
        "Ask the user before deleting any branch",
        "Ask the user which branch a pull request should target",
    ),
    ("Keep pull request descriptions under ten lines", "Keep commit messages under ten lines"),
    ("Prefer tabs", "Prefer spaces"),
    (
        "Configure the linter per repository",
        "Confirm with the user before pushing to a shared repository",
    ),
    (
        "Exception to the release freeze: hotfixes for open incidents may ship after one review.",
        "Exception to the release freeze: translation-only changes may ship on Fridays.",
    ),
    ("Deploy to dev first", "Deploy to qa first"),
    ("Rule number 1", "Rule number 2"),
    # One swapped word makes another rule.
    ("Run the formatter before every commit", "Run the linter before every commit"),
    ("Deploy the api to dev first", "Deploy the api to qa first"),
    ("Write PR titles in English", "Write PR descriptions in English"),
    ("Write commit messages in English", "Write commit messages in Turkish"),
    # A known miss, kept here so a looser threshold is a choice: a verb swapped for a synonym.
    (
        "Keep pull request descriptions under ten lines",
        "Pull request descriptions must stay under ten lines",
    ),
    (
        "Write release notes in plain English: one line per change.",
        "Write release notes in German for the Berlin team.",
    ),
)
RULE = '- 2026-01-0{} · {} · src: user abcd1234 · "q"'


def rules(*texts: str, pinned: tuple[int, ...] = ()) -> str:
    lines = [
        RULE.format(i, t) + (" · pinned" if i in pinned else "") for i, t in enumerate(texts, 1)
    ]
    return "# Rules: global\n\n" + "\n".join(lines) + "\n"


class Threshold(unittest.TestCase):
    def test_rewordings_match_under_every_preset(self) -> None:
        for preset, lists in PRESETS.items():
            for a, b in SAME:
                with self.subTest(preset=preset, a=a, b=b):
                    self.assertTrue(ruledup.same_rule(a, b, preset, lists["stopwords"]))
                    self.assertTrue(ruledup.same_rule(b, a, preset, lists["stopwords"]))

    def test_rules_sharing_a_word_do_not_match_under_any_preset(self) -> None:
        for preset, lists in PRESETS.items():
            for a, b in DIFFERENT:
                with self.subTest(preset=preset, a=a, b=b):
                    self.assertFalse(ruledup.same_rule(a, b, preset, lists["stopwords"]))
                    self.assertFalse(ruledup.same_rule(b, a, preset, lists["stopwords"]))

    def test_turkish_suffixes_meet_under_the_tr_preset(self) -> None:
        stop = PRESETS["tr"]["stopwords"]
        self.assertTrue(
            ruledup.same_rule(
                "Test raporlarını her zaman paylaş",
                "Test raporları paylaşılsın",
                "tr",
                stop,
            )
        )

    def test_emphasis_only_needs_the_same_polarity(self) -> None:
        stop = PRESETS["none"]["stopwords"]
        a, b = SAME[0]
        self.assertTrue(ruledup.emphasis_only(a, b, "none"))
        self.assertTrue(ruledup.emphasis_only("Be terse.", "Please, be terse!", "none"))
        flipped = ("Always push to main after review", "Never push to main after review")
        self.assertTrue(ruledup.same_rule(*flipped, "none", stop))
        self.assertFalse(ruledup.emphasis_only(*flipped, "none"))
        self.assertFalse(ruledup.emphasis_only(*SAME[1], "none"))


class CheckCaps(unittest.TestCase):
    """The repro of the issue, through `rulepolicy.check_caps` as `rule add` calls it."""

    STOP = PRESETS["none"]["stopwords"]

    def caps(self, text: str, rule: str, skip: int = 0) -> bool:
        return rulepolicy.check_caps(
            "global", "rules/global.md", text, 40, 5000, rule, "none", self.STOP, skip
        )

    def test_near_duplicate_is_refused_with_its_number_and_line(self) -> None:
        text = rules("Answer briefly", SAME[0][0])
        with self.assertRaises(ruledup.NearDuplicate) as caught:
            self.caps(text, SAME[0][1])
        self.assertEqual(caught.exception.code, CONFLICT)
        message = str(caught.exception)
        self.assertIn("rule 2 of rules/global.md (line 4)", message)
        self.assertIn('juno rule change --scope global --quote "<your words>" 2', message)
        self.assertIn("juno rule pin --scope global", message)

    def test_no_pin_hint_for_a_pinned_rule_or_a_real_rewording(self) -> None:
        with self.assertRaises(Refused) as caught:
            self.caps(rules(SAME[0][0], pinned=(1,)), SAME[0][1])
        self.assertNotIn("rule pin", str(caught.exception))
        with self.assertRaises(Refused) as caught:
            self.caps(rules(SAME[1][0]), SAME[1][1])
        self.assertIn("rule change", str(caught.exception))
        self.assertNotIn("rule pin", str(caught.exception))

    def test_exact_duplicate_and_unrelated_rule_are_unchanged(self) -> None:
        text = rules(SAME[0][0])
        self.assertTrue(self.caps(text, SAME[0][0]))
        self.assertFalse(self.caps(text, "Write commits in English"))

    def test_skip_leaves_the_changed_rule_out(self) -> None:
        text = rules(SAME[0][0], "Write commits in English")
        self.assertFalse(self.caps(text, SAME[0][1], skip=1))
        with self.assertRaises(ruledup.NearDuplicate):
            self.caps(text, SAME[0][1], skip=2)

    def test_a_full_file_refuses_the_near_duplicate_first(self) -> None:
        text = rules(SAME[0][0])
        with self.assertRaises(ruledup.NearDuplicate):
            rulepolicy.check_caps(
                "global", "rules/global.md", text, 1, 5000, SAME[0][1], "none", self.STOP
            )


class Doctor(unittest.TestCase):
    STOP = PRESETS["none"]["stopwords"]

    def test_lists_each_pair_once_per_file(self) -> None:
        files = {
            "global.md": rules(SAME[0][0], "Answer briefly", SAME[0][1]),
            "repos/alpha.md": rules(*SAME[1]),
            "topics/release.md": rules(SAME[6][0], SAME[6][1], SAME[5][0]),
        }
        [(level, name, detail)] = doctor_ruledup.duplicate_checks(files, "none", self.STOP)
        self.assertEqual((level, name), ("WARN", "rules duplicates"))
        self.assertIn("5 pairs", detail)
        self.assertIn("global 1 ~ 3", detail)
        self.assertIn("repo:alpha 1 ~ 2", detail)
        self.assertIn("topic:release 1 ~ 2", detail)
        self.assertIn("juno rule remove --scope <scope>", detail)

    def test_rules_in_different_files_are_not_compared(self) -> None:
        files = {"global.md": rules(SAME[0][0]), "repos/alpha.md": rules(SAME[0][1])}
        self.assertEqual(doctor_ruledup.duplicate_checks(files, "none", self.STOP), [])

    def test_no_pairs_says_nothing(self) -> None:
        files = {"global.md": rules(*(b for _, b in DIFFERENT[:4]))}
        self.assertEqual(doctor_ruledup.duplicate_checks(files, "none", self.STOP), [])


class Reversal(unittest.TestCase):
    """A rule that says the opposite of another is the same rule to `same_rule` (emphasis words
    such as `always` and `never` are dropped), so the refusal names it a reversal (#1182)."""

    STOP = PRESETS["none"]["stopwords"]
    PAIRS = (
        ("Always open PRs as draft.", "Never open PRs as draft."),
        ("Do run the formatter before every commit", "Don't run the formatter before every commit"),
        ("Run the tests before every push", "Do not run the tests before every push"),
        ("Open pull requests: always as draft.", "Open pull requests: never as draft."),
    )

    def test_opposite_polarity_reverses(self) -> None:
        for a, b in self.PAIRS:
            self.assertTrue(ruledup.same_rule(a, b, "none", self.STOP), (a, b))
            self.assertTrue(ruledup.reverses(a, b, "none", self.STOP), (a, b))
            self.assertTrue(ruledup.reverses(b, a, "none", self.STOP), (b, a))

    def test_same_polarity_and_other_rules_do_not(self) -> None:
        for a, b in SAME:
            self.assertFalse(ruledup.reverses(a, b, "none", self.STOP), (a, b))
        self.assertFalse(ruledup.reverses("Never use tabs", "Prefer spaces", "none", self.STOP))

    def test_refusal_names_the_reversal(self) -> None:
        with self.assertRaises(ruledup.NearDuplicate) as caught:
            rulepolicy.check_caps(
                "global", "rules/global.md", rules("Always open PRs as draft."), 80, 5000,
                "Never open PRs as draft.", "none", self.STOP,
            )  # fmt: skip
        message = str(caught.exception)
        self.assertTrue(caught.exception.near.reverses)
        self.assertIn("reverses rule 1 of rules/global.md (line 3)", message)
        self.assertIn('"Always open PRs as draft."', message)
        self.assertNotIn("nearly the same", message)
        self.assertIn('`juno rule change --scope global --quote "<your words>" 1', message)
        self.assertNotIn("rule pin", message)


if __name__ == "__main__":
    unittest.main()
