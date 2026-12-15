"""Several wordings in one `juno search`: merged, each passage once, the empty ones named."""

import json
import unittest
from unittest import mock

from juno.adapters import indexquery
from juno.cmd import search
from tests.test_writegate_cli import Base


def hit(rel: str, heading: str = "h") -> dict[str, object]:
    return {"relpath": rel, "heading": heading}


class Merge(unittest.TestCase):
    def test_wordings_take_turns_and_duplicates_drop(self) -> None:
        a = [hit("a.md"), hit("b.md"), hit("c.md")]
        b = [hit("b.md"), hit("d.md")]
        got = [h["relpath"] for h in search.merge([a, b], 5)]
        self.assertEqual(got, ["a.md", "b.md", "d.md", "c.md"])

    def test_one_wording_keeps_its_limit_and_many_stop_at_12(self) -> None:
        self.assertEqual(len(search.merge([[hit(f"{n}.md") for n in range(9)]], 5)), 5)
        many = [[hit(f"{q}-{n}.md") for n in range(5)] for q in range(4)]
        self.assertEqual(len(search.merge(many, 5)), search.MERGED_MAX)


class Cli(Base):
    def test_one_call_finds_what_each_wording_finds(self) -> None:
        self.put("notes/queue.md", "# Queue\n\nThe retry ceiling is three attempts.\n")
        self.put("notes/budget.md", "# Budget\n\nThe opening budget is ten thousand chars.\n")
        code, out = self.juno("search", "retry ceiling", "opening budget", "zzqxv")
        self.assertEqual(code, 0, out)
        self.assertIn("notes/queue.md", out)
        self.assertIn("notes/budget.md", out)
        self.assertIn('no results for: "zzqxv"', out)

    def test_a_single_wording_prints_as_before(self) -> None:
        self.put("notes/queue.md", "# Queue\n\nThe retry ceiling is three attempts.\n")
        code, out = self.juno("search", "retry ceiling")
        self.assertEqual(code, 0, out)
        self.assertNotIn("no results for", out)
        self.assertTrue(out.startswith("notes/queue.md"))


class GlossaryWording(Base):
    """The glossary's English words for a Turkish wording are one more wording, merged the
    same way (#93)."""

    def setUp(self) -> None:
        super().setUp()
        self.set_config('\n[language]\npreset = "tr"\n')
        self.put("notes/tr.md", "# Not\n\njob alarmını sessize aldık\n")
        self.put("notes/card.md", "# Card\n\nWe silenced the noisy job alert.\n")
        for n in range(4):
            self.put(f"notes/quiet-{n}.md", f"# Quiet {n}\n\nA quiet job, run {n}.\n")

    def results(self, *argv: str) -> list[tuple[str, str]]:
        code, out = self.juno("search", *argv, "--json")
        self.assertEqual(code, 0, out)
        return [(r["relpath"], r["heading"]) for r in json.loads(out)["results"]]

    def test_each_passage_once_and_limit_per_wording(self) -> None:
        for limit in (1, 2, 3):
            with self.subTest(limit=limit):
                got = self.results("job alarmını sessize aldık", "--limit", str(limit))
                self.assertEqual(len(got), len(set(got)))
                self.assertLessEqual(len(got), 2 * limit)
                self.assertEqual(got[0][0], "notes/tr.md")
        self.assertIn("notes/card.md", [r for r, _ in self.results("job alarmını sessize aldık")])

    def test_a_typed_english_wording_is_not_searched_twice(self) -> None:
        with mock.patch.object(indexquery, "search", wraps=indexquery.search) as spy:
            got = self.results("sessize", "silence mute quiet", "--limit", "2")
        self.assertEqual(spy.call_count, 2)
        self.assertEqual(len(got), len(set(got)))


class SynonymWording(Base):
    """The user glossary's synonyms (#105) are one more wording, merged the same way."""

    def setUp(self) -> None:
        super().setUp()
        self.put("glossary.md", "- auth = authentication = login\n")
        self.put("notes/sso.md", "# SSO\n\nThe authentication service renews tokens.\n")
        for n in range(4):
            self.put(f"notes/auth-{n}.md", f"# Auth {n}\n\nThe auth flag {n} is on.\n")

    def results(self, *argv: str) -> list[tuple[str, str]]:
        code, out = self.juno("search", *argv, "--json")
        self.assertEqual(code, 0, out)
        return [(r["relpath"], r["heading"]) for r in json.loads(out)["results"]]

    def test_each_passage_once_and_limit_per_wording(self) -> None:
        for limit in (1, 2, 3):
            with self.subTest(limit=limit):
                got = self.results("auth", "--limit", str(limit))
                self.assertEqual(len(got), len(set(got)))
                self.assertLessEqual(len(got), 2 * limit)
                self.assertTrue(got[0][0].startswith("notes/auth-"), got)
                self.assertIn("notes/sso.md", [r for r, _ in got])

    def test_a_typed_synonym_wording_is_not_searched_twice(self) -> None:
        with mock.patch.object(indexquery, "search", wraps=indexquery.search) as spy:
            got = self.results("auth", "authentication login", "--limit", "2")
        self.assertEqual(spy.call_count, 2)  # each typed wording is the other's synonyms
        self.assertEqual(len(got), len(set(got)))

    def test_synonyms_of_several_wordings_are_all_printed(self) -> None:
        self.put("glossary.md", "- auth = authentication\n- deploy = release\n")
        code, out = self.juno("search", "auth", "deploy")
        self.assertEqual(code, 0, out)
        self.assertIn('(added "authentication" for "auth")', out)
        self.assertIn('(added "release" for "deploy")', out)


if __name__ == "__main__":
    unittest.main()
