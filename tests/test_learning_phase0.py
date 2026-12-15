"""Phase 0 of self-learning: procedures are grounded on what ran, drops are visible in doctor,
and what card runs learned is announced at the next start."""

import os
import time
import unittest

from juno.adapters import learnnotice, noticeack, writelog
from juno.cmd import doctor_vault
from juno.core import doctor_learning, procfmt, procids, procverify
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


RUN = "RUN-202601010000"
RUN_STEPS = (f"Open the report for {RUN}", f"Close the report for {RUN}")


class RunIds(unittest.TestCase):
    """#92: grounding gives the same verdict before and after an id becomes a placeholder."""

    def test_the_verdict_is_the_literal_steps_verdict(self) -> None:
        opened = [(f"report open {RUN}", False), (f"report close {RUN}", False)]
        for ran in (opened, [opened[0], (opened[1][0], True)], [("report open RUN-1", False)]):
            steps, ids = procids.generalised(list(RUN_STEPS))
            self.assertEqual(
                steps, ["Open the report for <run-id>", "Close the report for <run-id>"]
            )
            back = [procids.restore(s, ids) for s in steps]
            self.assertEqual(
                procverify.verdict(back, ran, ""), procverify.verdict(list(RUN_STEPS), ran, "")
            )
        # why the placeholders are put back: alone they name nothing that ran
        self.assertEqual(procverify.verdict(steps, opened, ""), "unanchored")
        self.assertIsNone(procverify.verdict(list(RUN_STEPS), opened, ""))


class Doctor(unittest.TestCase):
    def test_repeated_literal_ids_are_named_without_the_id(self) -> None:
        out = doctor_learning.literal_id_checks({"nightly": ["<run-id>"], "release": ["<ticket>"]})
        self.assertEqual([c[:2] for c in out], [("INFO", "procedures")])
        self.assertIn(
            "procedures/nightly.md (<run-id>); procedures/release.md (<ticket>)", out[0][2]
        )
        self.assertEqual(doctor_learning.literal_id_checks({}), [])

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


class DoctorVault(CardCase):
    def put(self, slug: str, steps: list[str], extra: str = "") -> None:
        text = procfmt.procedure_text("Run a nightly flow", "2026-01-01", "abcd1234", steps, [], [])
        os.makedirs(self.vp("procedures"), exist_ok=True)
        with open(self.vp(f"procedures/{slug}.md"), "w", encoding="utf-8") as handle:
            handle.write(text.replace("---\n", f"---\n{extra}", 1) if extra else text)

    def test_only_procedures_repeating_a_literal_id_are_flagged(self) -> None:
        run = "RUN-202601010000"
        self.put("nightly", [f"tool start {run}", f"tool check {run}", f"tool finish {run}"])
        self.put("clean", ["tool start <run-id>", "tool finish <run-id>"])
        self.put("once", [f"tool start {run}", "python3 scripts/once.py"])
        self.put("shelved", [f"tool start {run}", f"tool finish {run}"], "status: archived\n")
        (check,) = doctor_vault.literal_id_checks(self.cfg())
        self.assertIn("procedures/nightly.md (<run-id>)", check[2])
        for other in ("clean", "once", "shelved", run):
            self.assertNotIn(other, check[2])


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
        self.assertIsNone(learnnotice.notice(cfg))
        self.write("procedure", "procedures/deploy-staging.md", "card-0000abcd", time.time() + 1)
        self.write("knowledge", "knowledge/api.md", "card-0000abcd", time.time() + 1)
        self.write("card", "handoffs/x.md", "card-0000abcd", time.time() + 1)
        notice = learnnotice.notice(cfg)
        assert notice is not None
        line = notice.line
        self.assertIn("procedure 1 (deploy-staging)", line)
        self.assertIn("knowledge 1", line)
        self.assertNotIn("old-flow", line)
        self.assertNotIn("card 1", line)
        self.assertIn("juno undo --run card-0000abcd", line)
        self.assertEqual(learnnotice.notice(cfg), notice)  # offered until confirmed
        noticeack.confirm(cfg, notice)
        self.assertIsNone(learnnotice.notice(cfg))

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
        self.assertIsNone(learnnotice.notice(cfg))


if __name__ == "__main__":
    unittest.main()
