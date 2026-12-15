"""#64: a card that quotes a drafted message may say "you" inside the quotes; a card rejected for
second person gets one repair call, keeps its draft head for doctor, and is not relaunched."""

import os
import time
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import cardjob, cardrun, stubs
from juno.core import cardfmt, doctor_runs
from juno.core.textchecks import unquoted
from tests.support.cardcase import KEY, CardCase, card, with_extract
from tests.support.hooks import OTHER_SID, SID
from tests.test_card_run import transcript_line


class Validation(unittest.TestCase):
    def check(self, body: str) -> str:
        text = card(seg="abcd1234", key="ABC-1", body=body)
        return cardfmt.validate_card(text, "abcd1234", "ABC-1", "2026-02-02 10:00")

    def test_quoted_you_passes(self) -> None:
        self.assertIn(
            "happy birthday", self.check('Drafted a message: "happy birthday, you look great"')
        )

    def test_other_quote_shapes_pass(self) -> None:
        self.check("Drafted “thank you for your help” for a colleague.")
        self.check("Ran `echo you` in the shell.")
        self.check("Drafted a note:\n> see you on Monday")

    def test_unquoted_you_still_fails(self) -> None:
        with self.assertRaises(cardfmt.Failed) as caught:
            self.check("you fixed the bug")
        self.assertEqual(str(caught.exception), cardfmt.SECOND_PERSON)

    def test_you_outside_a_quote_on_the_same_line_fails(self) -> None:
        with self.assertRaises(cardfmt.Failed):
            self.check('Drafted "a reply" that you can send.')

    def test_an_apostrophe_is_not_a_quote(self) -> None:
        with self.assertRaises(cardfmt.Failed):
            self.check("The user's fix; you're done.")

    def test_unquoted_keeps_line_structure(self) -> None:
        self.assertEqual(unquoted('a "b" c\n> d\ne'), "a   c\n \ne")


class Repair(CardCase):
    def answers(self, *texts: str, cost: float = 0.05) -> Any:
        queue = list(texts)

        def call(cfg: config.Config, prompt: str, budget: float) -> tuple[str, float]:
            self.calls.append({"prompt": prompt, "budget": budget})
            return queue.pop(0), cost

        return call

    def run_with(self, *texts: str) -> dict[str, Any]:
        cfg = self.cfg()
        cardrun.run_locked(cfg, SID, self.job(), self.answers(*texts))
        return cardjob.read_runs(cfg)[-1]

    def test_one_repair_fixes_the_card(self) -> None:
        self.dirty()
        row = self.run_with(card(body="You fixed the rounding."), card(body="Fixed the rounding."))
        self.assertEqual((row["status"], row["error"]), ("ok", None))
        self.assertEqual(len(self.calls), 2)
        self.assertIn("rejected because", self.calls[1]["prompt"])
        self.assertIn("You fixed the rounding.", self.calls[1]["prompt"])
        self.assertAlmostEqual(self.calls[1]["budget"], 0.25)
        self.assertEqual(row["cost_usd"], 0.1)
        self.assertNotIn("rejected", row)
        self.assertIn("Fixed the rounding.", self.handoff())

    def test_repair_keeps_the_first_extraction(self) -> None:
        self.dirty()
        data = {
            "knowledge": [
                {
                    "file": "projects/billing-api.md",
                    "text": "Money rounding lives in src/money.py",
                    "evidence": "src/money.py",
                }
            ]
        }
        first = with_extract(card(body="You fixed it."), data)
        row = self.run_with(first, card(body="Fixed it."))
        self.assertEqual(row["status"], "ok")
        self.assertEqual(self.sections(row)["knowledge"], "ok")
        self.assertIn("Money rounding", self.read("projects/billing-api.md"))

    def test_a_failed_repair_keeps_the_draft_head_for_doctor(self) -> None:
        self.dirty()
        bad = card(body="You fixed the rounding. " + "x" * 300)
        row = self.run_with(bad, bad)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error"], cardfmt.SECOND_PERSON)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(row["rejected"]), cardfmt.REJECTED_CHARS)
        self.assertTrue(row["rejected"].startswith(f"## 2026-01-01 00:00 · {KEY}"))
        checks = doctor_runs.card_run_checks([row], "end", time.time())
        self.assertIn('rejected draft: "## 2026-01-01', checks[-1][2])

    def test_other_failures_get_no_repair(self) -> None:
        self.dirty()
        row = self.run_with("junk")
        self.assertEqual(row["status"], "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("rejected", row)

    def test_no_repair_without_budget(self) -> None:
        self.dirty()
        cfg = self.cfg()
        job = self.job(max_budget_usd=0.08)
        cardrun.run_locked(cfg, SID, job, self.answers(card(body="You did it.")))
        row = cardjob.read_runs(cfg)[-1]
        self.assertEqual((row["status"], len(self.calls)), ("failed", 1))

    def test_private_draft_is_not_kept(self) -> None:
        self.assertEqual(cardrun.rejected_draft(self.cfg(), "token ghp_" + "a" * 36), "")


class NoRelaunch(CardCase):
    def setUp(self) -> None:
        super().setUp()
        self.dirty()
        self.end()
        self.projects_root = os.path.join(self.sb.root, "projects")
        self.env["JUNO_CLAUDE_PROJECTS"] = self.projects_root
        os.makedirs(os.path.join(self.projects_root, "proj"))
        self.transcript = os.path.join(self.projects_root, "proj", SID + ".jsonl")
        with open(self.transcript, "w", encoding="utf-8") as handle:
            handle.write(transcript_line("assistant", [{"type": "text", "text": "ok"}]) + "\n")
        self.later = time.time() + 7200

    def stub_pass(self) -> Any:
        with mock.patch.object(cardjob, "spawn") as spawn:
            stubs.stub_ended_segments(self.cfg(), OTHER_SID, self.later)
        return spawn

    def test_a_failed_run_whose_extraction_wrote_is_not_relaunched(self) -> None:
        self.assertTrue(self.stub_pass().called)
        data = {
            "knowledge": [
                {
                    "file": "projects/billing-api.md",
                    "text": "Money rounding lives in src/money.py",
                    "evidence": "src/money.py",
                }
            ]
        }
        bad = with_extract(card(body="You fixed it."), data)
        cfg = self.cfg()
        job = cardjob.read_job(cfg, SID)
        cardrun.run_locked(cfg, SID, job, self.model(bad))
        self.assertIn("Money rounding", self.read("projects/billing-api.md"))
        self.assertTrue(cardjob.already_ran(cfg, self.seg()))
        self.assertFalse(self.stub_pass().called)
        self.assertIn("stub", self.handoff())
        self.assertIn("second person", self.handoff())

    def test_new_work_after_the_run_still_counts(self) -> None:
        cfg = self.cfg()
        cardrun.run_locked(cfg, SID, self.job(), self.model("junk"))
        time.sleep(0.01)
        self.prompt("one more thing")
        self.assertFalse(cardjob.already_ran(cfg, self.seg()))


if __name__ == "__main__":
    unittest.main()
