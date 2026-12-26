"""hit@K counts ranks 1 to K only, any of several expected files is a hit, and a question whose
files are gone is invalid (#121)."""

import json
import os
import unittest
from typing import Any
from unittest import mock

from juno.core import selftest as core
from tests.test_selftest import SelftestCase


def ranked(*paths: str) -> list[dict[str, Any]]:
    return [{"relpath": p, "heading": "", "snippet": f"text of {p}"} for p in paths]


def with_at(rank: int, rel: str = "notes/alpha.md", total: int = 10) -> list[dict[str, Any]]:
    """`total` hits with `rel` at `rank` and other files elsewhere."""
    return ranked(*(rel if n == rank else f"notes/other-{n}.md" for n in range(1, total + 1)))


def question(expect: Any, qid: str = "q1", text: str = "where is it") -> dict[str, Any]:
    return {"id": qid, "question": text, "expect": expect, "control": False, "sentence": None}


class HitAtK(unittest.TestCase):
    def score(self, rank: int, limit: int) -> tuple[int | None, bool, bool]:
        res = core.score(question("notes/alpha.md"), with_at(rank), limit=limit, budget=None)
        return res["rank"], res["hit1"], res["hitk"]

    def test_only_ranks_up_to_the_limit_are_hits_and_the_real_rank_stays(self) -> None:
        for rank, limit, hitk in [
            (1, 5, True), (5, 5, True), (6, 5, False), (7, 5, False),
            (1, 10, True), (5, 10, True), (6, 10, True), (7, 10, True),
        ]:  # fmt: skip
            with self.subTest(rank=rank, limit=limit):
                self.assertEqual(self.score(rank, limit), (rank, rank == 1, hitk))

    def test_limit_one_makes_hit_at_1_and_hit_at_k_equal(self) -> None:
        self.assertEqual(self.score(1, 1), (1, True, True))
        self.assertEqual(self.score(2, 1), (2, False, False))

    def test_a_file_returned_twice_counts_at_its_best_rank(self) -> None:
        hits = ranked("notes/x.md", "notes/alpha.md", "notes/y.md", "notes/alpha.md")
        res = core.score(question("notes/alpha.md"), hits, limit=5, budget=None)
        self.assertEqual((res["rank"], res["hitk"]), (2, True))

    def test_any_of_several_files_is_a_hit_at_the_best_rank(self) -> None:
        both = question(["notes/a.md", "notes/b.md"])
        for order, rank in ((("x", "b", "a"), 2), (("x", "y", "a"), 3), (("b",), 1)):
            hits = ranked(*(f"notes/{name}.md" for name in order))
            res = core.score(both, hits, limit=5, budget=None)
            self.assertEqual((res["rank"], res["hitk"]), (rank, True), order)
        missed = core.score(both, ranked("notes/x.md"), limit=5, budget=None)
        self.assertEqual((missed["rank"], missed["hitk"]), (None, False))

    def test_a_sentence_may_be_in_any_expected_file(self) -> None:
        row = {**question(["notes/a.md", "notes/b.md"]), "sentence": "text of notes/b.md"}
        hits = ranked("notes/a.md", "notes/b.md")
        self.assertEqual(core.score(row, hits, limit=5, budget=None)["sentence"], "found")

    def test_a_question_with_every_file_gone_is_invalid_and_not_counted(self) -> None:
        gone = core.score(
            question(["notes/a.md", "notes/b.md"]), ranked("notes/x.md"),
            limit=5, budget=None, gone=["notes/a.md", "notes/b.md"],
        )  # fmt: skip
        hit = core.score(question("notes/alpha.md"), with_at(1), limit=5, budget=None)
        self.assertTrue(gone["invalid"])
        summary = core.summarize([gone, hit])
        self.assertEqual(
            (summary["questions"], summary["hit_at_k"], summary["missed"], summary["invalid"]),
            (1, 1, 0, 1),
        )

    def test_a_question_with_one_file_left_is_scored_on_it(self) -> None:
        res = core.score(
            question(["notes/a.md", "notes/b.md"]), ranked("notes/x.md", "notes/b.md"),
            limit=5, budget=None, gone=["notes/a.md"],
        )  # fmt: skip
        self.assertEqual((res["invalid"], res["rank"], res["hitk"]), (False, 2, True))
        self.assertEqual(res["gone"], ["notes/a.md"])

    def test_a_row_without_a_usable_expected_file_is_invalid(self) -> None:
        for broken in ([], [7], 7):
            res = core.score(question(broken), ranked("notes/x.md"), limit=5, budget=None)
            self.assertTrue(res["invalid"], broken)


class RunHitAtK(SelftestCase):
    def test_the_summary_counts_a_rank_7_answer_only_when_the_limit_reaches_it(self) -> None:
        self.add("first one", "--expect", "notes/alpha.md")
        self.add("seventh one", "--expect", "notes/alpha.md")

        def fake(cfg: Any, db: str, query: str, limit: int) -> list[dict[str, Any]]:
            return with_at(1 if query == "first one" else 7)

        with mock.patch("juno.adapters.selftestio.search", fake):
            out = self.st("run", "--limit", "5")[1]
            self.assertIn("hit@1 1/2  hit@5 1/2", out)
            self.assertIn("#7", out)
            report = self.run_json("--limit", "5")
            self.assertEqual([r["rank"] for r in report["results"]], [1, 7])
            self.assertEqual([r["hitk"] for r in report["results"]], [True, False])
            self.assertEqual(report["results"][1]["returned"], 10)
            self.assertIn("hit@10 2/2", self.st("run", "--limit", "10")[1])


class SeveralFiles(SelftestCase):
    def test_add_takes_expect_several_times_and_keeps_one_as_a_string(self) -> None:
        row = self.add("zebra", "--expect", "notes/beta.md", "--expect", "notes/alpha.md")
        self.assertEqual(row["expect"], ["notes/beta.md", "notes/alpha.md"])
        self.assertFalse(row["control"])
        same = self.add(
            "zebra", "--expect", "notes/alpha.md", "--expect", self.vp("notes/alpha.md")
        )
        self.assertEqual(same["expect"], "notes/alpha.md")
        self.assertIn("-> notes/beta.md, notes/alpha.md", self.st("list")[1])
        listed = json.loads(self.st("list", "--json")[1])["questions"]
        self.assertEqual(listed[0]["expect"], ["notes/beta.md", "notes/alpha.md"])
        res = self.run_json()["results"][0]
        self.assertEqual((res["rank"], res["hitk"]), (1, True))

    def test_one_bad_file_among_several_saves_nothing(self) -> None:
        code, out = self.st("add", "q", "--expect", "notes/alpha.md", "--expect", "notes/no.md")
        self.assertEqual(code, 2)
        self.assertIn("notes/no.md", out)
        self.assertEqual(self.state_text(), "")

    def test_a_question_whose_file_is_gone_is_invalid_not_a_miss(self) -> None:
        self.add("zebra migration", "--expect", "notes/alpha.md")
        self.add("gardening tomatoes", "--expect", "notes/beta.md")
        os.remove(self.vp("notes/beta.md"))
        report = self.run_json()
        self.assertEqual([r["invalid"] for r in report["results"]], [False, True])
        summary = report["summary"]
        self.assertEqual((summary["questions"], summary["missed"], summary["invalid"]), (1, 0, 1))
        out = self.st("run")[1]
        self.assertIn("invalid", out)
        self.assertIn("gone: notes/beta.md", out)
        self.assertIn("hit@5 1/1", out)
        self.assertIn("invalid: 1, not counted", out)

    def test_one_of_two_files_gone_is_named_and_the_question_still_counts(self) -> None:
        self.add("zebra migration", "--expect", "notes/beta.md", "--expect", "notes/alpha.md")
        os.remove(self.vp("notes/beta.md"))
        res = self.run_json()["results"][0]
        self.assertEqual((res["invalid"], res["rank"]), (False, 1))
        self.assertEqual(res["gone"], ["notes/beta.md"])
        out = self.st("run")[1]
        self.assertIn("gone: notes/beta.md", out)
        self.assertIn("hit@5 1/1", out)
