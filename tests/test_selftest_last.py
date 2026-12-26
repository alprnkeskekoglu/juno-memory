"""`juno selftest run` against the stored result of the run before (#121)."""

import json
import os
import stat
from typing import Any
from unittest import mock

from juno.core import selftest as core
from tests.support.hooks import SID
from tests.test_selftest import BETA, SelftestCase
from tests.test_selftest_hits import question, with_at


class LastRun(SelftestCase):
    """`run` against the stored result of the run before."""

    def setUp(self) -> None:
        super().setUp()
        self.ranks: dict[str, int] = {}
        self.add("one", "--expect", "notes/alpha.md")
        self.add("two", "--expect", "notes/alpha.md")
        self.last = os.path.join(self.sb.state, "selftest-last.json")

    def ask(self, ranks: dict[str, int], *argv: str, env: dict[str, str] | None = None) -> Any:
        """One `run --json` where the search answers each question at the given rank (0: a miss;
        a control returns that many notes)."""

        def fake(cfg: Any, db: str, query: str, limit: int) -> list[dict[str, Any]]:
            rank = ranks.get(query, 1)
            return with_at(rank) if rank or query != "ctl" else []

        with mock.patch("juno.adapters.selftestio.search", fake):
            code, out = self.st("run", "--json", *argv, env=env)
            self.assertEqual(code, 0, out)
            return json.loads(out)["last_run"]

    def ask_text(self, ranks: dict[str, int], *argv: str) -> str:
        def fake(cfg: Any, db: str, query: str, limit: int) -> list[dict[str, Any]]:
            return with_at(ranks.get(query, 1))

        with mock.patch("juno.adapters.selftestio.search", fake):
            return self.st("run", *argv)[1]

    def test_the_first_run_lists_nothing_and_says_why(self) -> None:
        last = self.ask({"one": 7})
        self.assertEqual((last["regressed"], last["compared"]), ([], 0))
        self.assertIn("first run", last["reason"])

    def test_a_question_that_fell_out_of_rank_k_is_listed_with_both_ranks(self) -> None:
        self.ask({"one": 2, "two": 3})
        last = self.ask({"one": 7, "two": 5})
        self.assertEqual(last["compared"], 2)
        self.assertIsNone(last["reason"])
        self.assertEqual(
            last["regressed"],
            [{"id": "q1", "question": "one", "control": False, "rank_before": 2, "rank_after": 7}],
        )

    def test_the_text_shows_both_ranks_and_a_miss(self) -> None:
        self.assertIn("not compared: first run", self.ask_text({"one": 2, "two": 3}))
        out = self.ask_text({"one": 7, "two": 11})
        self.assertIn("regressed since the last run", out)
        self.assertIn("q1  #2 -> #7  one", out)
        self.assertIn("q2  #3 -> miss  two", out)
        self.assertIn("no regression since the last run", self.ask_text({"one": 7, "two": 11}))

    def test_a_question_already_outside_rank_k_is_no_regression(self) -> None:
        self.ask({"one": 6})
        self.assertEqual(self.ask({"one": 9})["regressed"], [])

    def test_another_limit_is_not_compared_and_says_why(self) -> None:
        self.ask({"one": 2})
        last = self.ask({"one": 0}, "--limit", "3")
        self.assertEqual((last["regressed"], last["compared"]), ([], 0))
        self.assertIn("--limit 5", last["reason"])
        self.assertIn("not compared: the last run used --limit 3", self.ask_text({}))

    def test_a_result_of_another_scoring_or_a_broken_file_is_not_compared(self) -> None:
        self.ask({"one": 2})
        with open(self.last, encoding="utf-8") as handle:
            stored = json.load(handle)
        del stored["scoring"]
        for text, why in ((json.dumps(stored), "counted differently"), ("{broken", "readable"),
                          ("[]", "readable")):  # fmt: skip
            with open(self.last, "w", encoding="utf-8") as handle:
                handle.write(text)
            last = self.ask({"one": 0})
            self.assertEqual((last["regressed"], last["compared"]), ([], 0), text)
            self.assertIn(why, last["reason"])

    def test_broken_rows_of_a_stored_run_are_skipped(self) -> None:
        self.ask({"one": 2, "two": 2})
        with open(self.last, encoding="utf-8") as handle:
            stored = json.load(handle)
        stored["results"]["q1"] = "x"
        stored["results"]["q2"]["rank"] = "2"
        with open(self.last, "w", encoding="utf-8") as handle:
            json.dump(stored, handle)
        last = self.ask({"one": 0, "two": 0})
        self.assertEqual((last["regressed"], last["compared"]), ([], 0))

    def test_edited_and_new_questions_are_named_and_removed_ones_ignored(self) -> None:
        self.add("three", "--expect", "notes/alpha.md")
        self.ask({})
        path = os.path.join(self.sb.state, "selftest.json")
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        state["questions"][0]["question"] = "one, reworded"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        self.assertEqual(self.st("remove", "q3")[0], 0)
        self.add("four", "--expect", "notes/alpha.md")
        ranks = {"one, reworded": 0, "two": 0, "four": 0}
        last = self.ask(ranks)
        self.assertEqual([r["id"] for r in last["regressed"]], ["q2"])
        self.assertEqual(last["compared"], 1)
        self.assertEqual(
            last["not_compared"], [{"id": "q1", "why": "edited"}, {"id": "q4", "why": "new"}]
        )

    def test_only_edited_questions_say_so_in_the_text(self) -> None:
        self.ask_text({})
        path = os.path.join(self.sb.state, "selftest.json")
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        for row in state["questions"]:
            row["expect"] = "notes/beta.md"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        out = self.ask_text({})
        self.assertIn("not compared: q1 (edited), q2 (edited)", out)
        self.assertNotIn("no regression", out)

    def test_the_order_of_expected_files_is_no_edit(self) -> None:
        a = question(["notes/a.md", "notes/b.md"])
        b = question(["notes/b.md", "notes/a.md"])
        self.assertEqual(core.fingerprint(a), core.fingerprint(b))
        self.assertEqual(
            core.fingerprint(question("notes/a.md")), core.fingerprint(question(["notes/a.md"]))
        )

    def test_an_invalid_question_is_never_a_regression(self) -> None:
        self.add("three", "--expect", "notes/beta.md")
        self.ask({})
        os.remove(self.vp("notes/beta.md"))
        last = self.ask({})
        self.assertEqual(last["regressed"], [])
        self.assertEqual(last["not_compared"], [{"id": "q3", "why": "invalid"}])
        self.put("notes/beta.md", BETA)
        last = self.ask({"three": 0})
        self.assertEqual(last["regressed"], [])
        self.assertEqual(last["not_compared"], [{"id": "q3", "why": "invalid in the last run"}])

    def test_a_control_that_now_returns_a_note_is_listed(self) -> None:
        self.add("ctl", "--control")
        self.ask({"ctl": 0})
        last = self.ask({"ctl": 1})
        self.assertEqual(
            last["regressed"],
            [
                {
                    "id": "q3",
                    "question": "ctl",
                    "control": True,
                    "rank_before": None,
                    "rank_after": None,
                }
            ],
        )
        self.ask({"ctl": 0})
        self.assertIn("q3  PASS -> FAIL  ctl", self.ask_text({}))

    def test_the_file_is_private_and_holds_no_question_text(self) -> None:
        self.add("a very recognisable wording", "--expect", "notes/alpha.md")
        self.ask({})
        self.assertEqual(stat.S_IMODE(os.stat(self.last).st_mode), 0o600)
        with open(self.last, encoding="utf-8") as handle:
            self.assertNotIn("recognisable", handle.read())

    def test_agent_and_nosave_runs_compare_but_store_nothing(self) -> None:
        self.ask({"one": 2})
        with open(self.last, encoding="utf-8") as handle:
            before = handle.read()
        self.hook("user_prompt_submit", self.payload("user_prompt_submit", prompt="hi [nosave]"))
        for env in ({"CLAUDE_CODE_AGENT_ID": "a1"}, {"CLAUDE_CODE_SESSION_ID": SID}):
            last = self.ask({"one": 7}, env=env)
            self.assertEqual([r["id"] for r in last["regressed"]], ["q1"])
            self.assertFalse(last["stored"])
            with open(self.last, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), before)
        self.assertTrue(self.ask({"one": 7})["stored"])

    def test_a_failed_save_does_not_fail_the_run(self) -> None:
        with mock.patch("juno.adapters.selftestio.save_last", side_effect=OSError("disk full")):
            self.assertFalse(self.ask({})["stored"])
            self.assertIn("this run was not stored", self.ask_text({}))

    def test_no_questions_stores_nothing(self) -> None:
        self.st("remove", "q1")
        self.st("remove", "q2")
        self.assertEqual(self.st("run"), (0, "no questions\n"))
        self.assertFalse(os.path.exists(self.last))
