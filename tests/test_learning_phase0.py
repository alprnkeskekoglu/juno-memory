"""Phase 0 of self-learning: procedures are grounded on what ran, drops are visible in doctor,
and what card runs learned is announced at the next start."""

import time
import unittest

from juno.adapters import learnnotice, writelog
from juno.core import doctor_learning, procverify
from tests.support.cardcase import CardCase

RAN = [("make build", False), ("pytest tests/unit", True), ("pytest tests/unit -x", False)]


class Verdict(unittest.TestCase):
    def test_grounded_on_commands_that_ran(self) -> None:
        steps = ["Run make build", "Run pytest tests/unit -x", "Read the summary"]
        self.assertIsNone(procverify.verdict(steps, RAN, ""))

    def test_the_last_run_decides_a_retried_step(self) -> None:
        self.assertIsNone(procverify.verdict(["make build", "pytest tests/unit"], RAN, ""))
        failing = RAN[:2]
        self.assertEqual(
            procverify.verdict(["make build", "pytest tests/unit"], failing, ""), "failed"
        )

    def test_too_few_grounded_steps(self) -> None:
        steps = ["Run make build", "Check it", "Tell people", "Close the ticket"]
        self.assertEqual(procverify.verdict(steps, RAN, ""), "unanchored")
        self.assertEqual(procverify.verdict(steps[:2], RAN, "", min_grounded=1), None)

    def test_digest_anchoring_still_counts(self) -> None:
        steps = ["Edit config/app.yml", "Reload with kill -HUP 1234"]
        self.assertIsNone(procverify.verdict(steps, [], "touched config/app.yml and pid 1234"))


class Doctor(unittest.TestCase):
    def test_drops_are_counted_and_a_stall_warns(self) -> None:
        now = time.time()
        rows = [
            {
                "t": now - 60,
                "sections": {"card": "ok", "procedures": "dropped:unanchored"},
                "proposed": {"procedures": 1},
                "procedure_dropped_head": "Deploy staging | Restart it",
            }
        ] * 3
        out = doctor_learning.drop_checks(rows, now)
        levels = [c[0] for c in out]
        self.assertIn("WARN", levels)
        self.assertIn("procedures 3 unanchored", out[0][2])
        self.assertIn("Deploy staging", out[-1][2])

    def test_nothing_dropped_passes(self) -> None:
        rows = [{"t": time.time(), "sections": {"procedures": "ok"}}]
        self.assertEqual(doctor_learning.drop_checks(rows, time.time())[0][0], "PASS")


class Notice(CardCase):
    def write(self, verb: str, rel: str, run: str, t: float) -> None:
        writelog.append(
            self.cfg(),
            {"id": writelog.new_id(), "sid": "x", "t": t, "verb": verb, "file": rel,
             "actor": "job:card", "run": run},
        )  # fmt: skip

    def test_first_start_seeds_and_later_runs_are_announced_once(self) -> None:
        cfg = self.cfg()
        self.write("procedure", "procedures/old-flow.md", "card-00000001", time.time() - 100)
        self.assertEqual(learnnotice.notice(cfg), "")
        self.write("procedure", "procedures/deploy-staging.md", "card-0000abcd", time.time() + 1)
        self.write("knowledge", "knowledge/api.md", "card-0000abcd", time.time() + 1)
        self.write("card", "handoffs/x.md", "card-0000abcd", time.time() + 1)
        line = learnnotice.notice(cfg)
        self.assertIn("procedure 1 (deploy-staging)", line)
        self.assertIn("knowledge 1", line)
        self.assertNotIn("old-flow", line)
        self.assertNotIn("card 1", line)
        self.assertIn("juno undo --run card-0000abcd", line)
        self.assertEqual(learnnotice.notice(cfg), "")

    def test_undone_writes_are_not_announced(self) -> None:
        cfg = self.cfg()
        learnnotice.notice(cfg)
        wid = writelog.new_id()
        writelog.append(
            cfg,
            {"id": wid, "sid": "x", "t": time.time() + 1, "verb": "procedure",
             "file": "procedures/a-b.md", "actor": "job:card", "run": "card-1"},
        )  # fmt: skip
        writelog.append(
            cfg, {"id": writelog.new_id(), "verb": "undo", "of": wid, "t": time.time() + 2}
        )
        self.assertEqual(learnnotice.notice(cfg), "")


if __name__ == "__main__":
    unittest.main()
