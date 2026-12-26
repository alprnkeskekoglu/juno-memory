import json
import os
import unittest
from collections import Counter
from collections.abc import Callable
from typing import Any

from juno import config
from juno.core import doubt, evidence
from juno.core.evidence import Run
from tests.support import REPO

Case = dict[str, Any]
Counts = Counter[tuple[str, bool]]  # (set, whether the case should be marked) -> marked


def load() -> dict[str, list[Case]]:
    path = os.path.join(REPO, "tests", "fixtures", "doubt_cases.json")
    with open(path, encoding="utf-8") as handle:
        data: dict[str, list[Case]] = json.load(handle)
        return data


CASES = load()


def newer(case: Case, preset: str) -> bool:
    return doubt.disputes(case["new"], case["old"], preset)


def corrected(case: Case, preset: str) -> bool:
    cues = config.PRESETS[preset]["correction_cues"]
    return doubt.denies(case["prompt"], case["line"], cues, preset)


def unresolved(case: Case, preset: str) -> bool:
    runs = [Run(case["command"], True, case["output"])]
    runs += [Run(later, False, "ok") for later in case["later"]]
    return evidence.unresolved(runs, 0, case["line"], config.PRESETS[preset]["stopwords"])


class Counted(unittest.TestCase):
    """How many labelled lines each rule marks. A good line that is marked is the costly error."""

    def counts(self, kind: str, rule: Callable[[Case, str], bool], preset: str) -> Counts:
        return Counter((c["set"], c["mark"]) for c in CASES[kind] if rule(c, preset))

    def test_newer(self) -> None:
        for preset, own, fresh in (("none", 6, 6), ("tr", 8, 7), ("multi", 8, 7)):
            found = self.counts("newer", newer, preset)
            for name in ("review", "own", "fresh"):
                self.assertEqual(found[(name, False)], 0, (preset, name))  # of 20, 20 and 13
            self.assertGreaterEqual(found[("review", True)], 4, preset)  # of 5
            self.assertEqual(found[("miss", True)], 0, preset)  # reworded: not caught, on purpose
            self.assertGreaterEqual(found[("own", True)], own, preset)  # of 10
            self.assertGreaterEqual(found[("fresh", True)], fresh, preset)  # of 8

    def test_corrected(self) -> None:
        for preset, own, fresh in (("none", 9, 5), ("tr", 11, 6), ("multi", 11, 6)):
            found = self.counts("corrected", corrected, preset)
            self.assertEqual(found[("review", False)], 0, preset)  # of 3
            self.assertEqual(found[("own", False)], 0, preset)  # of 15
            self.assertLessEqual(found[("fresh", False)], 1, preset)  # of 10
            self.assertGreaterEqual(found[("own", True)], own, preset)  # of 11
            self.assertGreaterEqual(found[("fresh", True)], fresh, preset)  # of 6

    def test_unresolved(self) -> None:
        for preset in config.PRESETS:
            found = self.counts("unresolved", unresolved, preset)
            self.assertEqual(found[("review", False)], 1, preset)  # of 8: nothing passed instead
            self.assertEqual(found[("own", False)], 0, preset)  # of 7
            self.assertEqual(found[("fresh", False)], 0, preset)  # of 5
            self.assertEqual(found[("own", True)], 6, preset)  # of 6
            self.assertEqual(found[("fresh", True)], 3, preset)  # of 3


class Rules(unittest.TestCase):
    def test_a_newer_line_disputes_on_a_negation_or_another_number(self) -> None:
        old = "The staging database listens on port 5432 behind the proxy"
        self.assertTrue(doubt.disputes(old.replace("5432", "6543"), old, "none"))
        self.assertTrue(doubt.disputes(old.replace("listens", "never listens"), old, "none"))
        self.assertFalse(doubt.disputes(old + " and the cache", old, "none"))
        self.assertFalse(doubt.disputes("The queue uses port 6543", old, "none"))

    def test_another_qualifier_makes_both_lines_true(self) -> None:
        old = "The staging database listens on port 5432"
        self.assertFalse(
            doubt.disputes("The production database listens on port 5433", old, "none")
        )

    def test_a_number_in_a_name_is_no_claim(self) -> None:
        old = "Migration 0042 adds the index on orders"
        self.assertFalse(doubt.disputes(old.replace("0042", "0043"), old, "none"))

    def test_a_short_verdict_speaks_about_the_next_sentence(self) -> None:
        line = "Push needs a configured remote first"
        said = "That's wrong. The push needs no remote."
        self.assertTrue(doubt.denies(said, line, [], "none"))
        self.assertFalse(doubt.denies("That's wrong. Look at the logs.", line, [], "none"))


if __name__ == "__main__":
    unittest.main()
