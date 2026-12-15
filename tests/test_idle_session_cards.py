"""An idle session (no SessionEnd yet) is not an ended one: the stub pass, late runs and handoff
compaction leave it alone, and a stub never stands in for the session's own card
(upstream avenoxai/avenoxbeyin#1406)."""

import json
import os
import time
import unittest
from typing import Any
from unittest import mock

from juno.adapters import cardjob, handoffcompact, ledgerio, stubs
from juno.cmd import cardsettle
from juno.core.ledger import Segment
from tests.support.cardcase import KEY, SEG8, CardCase, card
from tests.support.hooks import OTHER_SID, SID

HOUR = 3600.0
DAY = 24 * HOUR


class Fold(unittest.TestCase):
    def test_stub_record_keeps_dirty_and_names_the_file(self) -> None:
        seg = Segment(SID)
        seg.apply({"ev": "tool", "edits": [["r", None]]})
        self.assertTrue(seg.dirty)
        seg.apply({"ev": "card", "path": "handoffs/r.md", "auto": True, "stub": True})
        self.assertEqual((seg.dirty, seg.stubbed, seg.card_files), (True, True, ["handoffs/r.md"]))
        self.assertFalse(cardjob.needs_stub(seg))

    def test_old_auto_record_without_stub_still_clears_dirty(self) -> None:
        seg = Segment(SID)
        seg.apply({"ev": "tool", "edits": [["r", None]]})
        seg.apply({"ev": "card", "path": "handoffs/r.md", "auto": True})
        self.assertEqual((seg.dirty, seg.stubbed), (False, False))

    def test_real_card_and_new_work_clear_stubbed(self) -> None:
        seg = Segment(SID)
        seg.apply({"ev": "tool", "edits": [["r", None]]})
        seg.apply({"ev": "card", "path": "handoffs/r.md", "auto": True, "stub": True})
        seg.apply({"ev": "prompt", "pid": "p1", "text": "go on"})
        self.assertEqual((seg.stubbed, seg.dirty), (False, True))
        seg.apply({"ev": "card", "path": "handoffs/r.md", "auto": True, "stub": True})
        seg.apply({"ev": "card", "path": "handoffs/r.md", "job": True})
        self.assertEqual((seg.stubbed, seg.dirty), (False, False))

    def test_ended_holds_only_until_the_session_runs_again(self) -> None:
        seg = Segment(SID)
        seg.apply({"ev": "end", "reason": "other"})
        self.assertIsNotNone(seg.ended)
        seg.apply({"ev": "start", "source": "resume"})
        self.assertIsNone(seg.ended)
        seg.apply({"ev": "end", "reason": "other"})
        seg.apply({"ev": "tool", "name": "Bash"})
        self.assertIsNone(seg.ended)


class Idle(CardCase):
    def setUp(self) -> None:
        super().setUp()
        for i in range(6):
            self.dirty(f"refactor the cache layer step {i}")
        self.spawn = mock.patch.object(cardjob, "spawn")

    def age(self, seconds: float, sid: str = SID) -> None:
        path = ledgerio.ledger_path(self.cfg(), sid) or ""
        stamp = time.time() - seconds
        os.utime(path, (stamp, stamp))

    def start_other(self) -> str:
        out = self.hook("session_start", self.payload("SessionStart", session_id=OTHER_SID))
        return self.context(out)

    def stub_pass(self, at: float) -> Any:
        with self.spawn:
            return stubs.stub_ended_segments(self.cfg(), OTHER_SID, time.time() + at)

    def end_session(self) -> str | None:
        with self.spawn as spawned:
            got = cardjob.on_session_end(
                self.cfg(), self.payload("SessionEnd", reason="other"), time.monotonic()
            )
        self.assertEqual(spawned.called, got is None)
        return got

    def decisions(self, source: str) -> list[dict[str, Any]]:
        return [r for r in cardjob.read_decisions(self.cfg()) if r["source"] == source]

    def test_idle_hour_gets_no_stub_and_its_end_writes_the_real_card(self) -> None:
        self.age(HOUR)
        self.assertNotIn("previous segment", self.start_other())
        self.assertEqual(self.handoff(), "")
        self.assertTrue(self.seg().dirty)
        for i in range(3):
            self.dirty(f"now also update the readme {i}")
        self.assertIsNone(self.end_session())
        self.assertEqual(self.decisions("end")[-1]["decision"], "launched")
        self.assertEqual(self.run_card(card())["status"], "ok")
        self.assertIn("refund rounding", self.handoff())

    def test_idle_hour_gets_no_late_run_either(self) -> None:
        projects = os.path.join(self.sb.root, "claude-projects", "proj")
        os.makedirs(projects)
        with open(os.path.join(projects, SID + ".jsonl"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "assistant", "message": {"content": "ok"}}) + "\n")
        self.assertIsNone(self.stub_pass(HOUR))
        self.assertEqual(cardjob.read_job(self.cfg(), SID), {})
        self.assertEqual(self.decisions("late"), [])

    def test_ended_segment_is_still_stubbed_after_half_an_hour(self) -> None:
        self.end()
        found = self.stub_pass(HOUR)
        self.assertIsNotNone(found)
        self.assertIn("Segment ended without a card", self.handoff())

    def test_reminder_mode_end_lets_the_stub_pass_card_it(self) -> None:
        self.set_config('[handoff]\nmode = "reminder"\n')
        self.hook("session_end", self.payload("SessionEnd", reason="other"))
        self.assertIsNotNone(self.stub_pass(HOUR))
        self.assertIn(f"· stub · {SEG8}", self.handoff())

    def test_day_quiet_session_is_stubbed_as_quiet_then_its_end_replaces_the_stub(self) -> None:
        self.age(DAY + HOUR)
        line = [x for x in self.start_other().splitlines() if "previous segment" in x]
        self.assertEqual(len(line), 1)
        self.assertIn(f"previous segment {SEG8} went quiet without a current card", line[0])
        self.assertIn("Segment went quiet without a card; Juno wrote this stub", self.handoff())
        seg = self.seg()
        self.assertEqual((seg.dirty, seg.stubbed), (True, True))
        self.dirty("back after a day, finish the cache work")
        self.assertIsNone(self.end_session())
        self.assertEqual(self.run_card(card())["status"], "ok")
        text = self.handoff()
        self.assertEqual(text.count(SEG8), 1)
        self.assertNotIn("auto: true", text)
        self.assertIn("refund rounding", text)

    def test_stubbed_segment_is_stubbed_and_announced_once(self) -> None:
        self.assertIsNotNone(self.stub_pass(DAY + HOUR))
        self.assertIsNone(self.stub_pass(DAY + 2 * HOUR))
        self.assertEqual([r["decision"] for r in self.decisions("stub")], ["stubbed"])
        self.assertEqual(self.decisions("late"), [])
        self.assertEqual(self.handoff().count(f"· stub · {SEG8}"), 1)

    def test_settling_a_stub_is_not_busy_while_a_transcript_exists(self) -> None:
        self.assertIsNotNone(self.stub_pass(DAY + HOUR))
        projects = os.path.join(self.sb.root, "claude-projects", "proj")
        os.makedirs(projects)
        with open(os.path.join(projects, SID + ".jsonl"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "assistant", "message": {"content": "ok"}}) + "\n")
        self.prompt("a new session asks about the stub", OTHER_SID)
        cardsettle.check_segment(self.cfg(), self.seg(OTHER_SID), SEG8)

    def test_the_most_recently_active_stubbed_segment_is_announced(self) -> None:
        third = "c0ffee00-0000-4000-8000-000000000003"
        self.end()
        time.sleep(0.01)
        for i in range(6):
            self.dirty(f"later work on the other repo {i}", third)
        self.end(third)
        with mock.patch.object(ledgerio, "ledger_ids", return_value=[third, SID]):
            found = self.stub_pass(HOUR)
        assert found is not None
        self.assertEqual(found[0].sid, third)


def heading(seg8: str, hhmm: str) -> str:
    return (
        f"## 2026-01-01 {hhmm} · {KEY} · work · {seg8}\nRepos: -\nTickets: -\nDid.\nLearned: none\n"
    )


class Compaction(CardCase):
    def setUp(self) -> None:
        super().setUp()
        self.dirty()
        self.prompt("another session writes a card", OTHER_SID)

    def fill(self) -> None:
        cards = [heading(SEG8, "00:00")]
        cards += [heading(f"c0ffee{i:02d}", f"01:{i:02d}") for i in range(handoffcompact.MAX_CARDS)]
        self.write(f"handoffs/{KEY}.md", f"# Handoffs · {KEY}\n\n" + "\n".join(cards))

    def compact(self) -> dict[str, Any]:
        cfg = self.cfg()
        return handoffcompact.after_card(cfg, self.seg(OTHER_SID), [f"handoffs/{KEY}.md"])

    def test_open_segment_card_is_kept_and_the_next_oldest_moves(self) -> None:
        self.fill()
        result = self.compact()
        self.assertEqual(result["moved"], {f"handoffs/{KEY}.md": 1})
        text = self.handoff()
        self.assertIn(f"· {SEG8}", text)
        self.assertNotIn("c0ffee00", text)

    def test_ended_segment_card_is_archived(self) -> None:
        self.end()
        self.fill()
        self.compact()
        self.assertNotIn(f"· {SEG8}", self.handoff())
        self.assertIn("c0ffee00", self.handoff())

    def test_resumed_segment_is_open_again(self) -> None:
        self.end()
        ledgerio.append(self.cfg(), SID, {"ev": "start", "source": "resume"})
        self.fill()
        self.compact()
        self.assertIn(f"· {SEG8}", self.handoff())

    def test_a_day_quiet_segment_card_is_archived(self) -> None:
        path = ledgerio.ledger_path(self.cfg(), SID) or ""
        stamp = time.time() - DAY - HOUR
        os.utime(path, (stamp, stamp))
        self.fill()
        self.compact()
        self.assertNotIn(f"· {SEG8}", self.handoff())


if __name__ == "__main__":
    unittest.main()
