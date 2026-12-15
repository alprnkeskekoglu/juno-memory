"""One-shot SessionStart notices (avenoxai/avenoxbeyin#1538): a notice is marked done only when it
reached the session and the user typed a prompt after it; until then it comes back at the next
start, at most once a day. The weekly report, stale fixer, learn and health notices share one
helper (`juno.adapters.noticeack`)."""

import json
import os
import time
import unittest
from typing import TYPE_CHECKING
from unittest import mock

from juno import config
from juno.adapters import healthio, learnnotice, reportauto, stalerun, writelog
from juno.core import health
from juno.handlers import session_start
from tests.support.hooks import SID
from tests.support.startcase import CrowdedStart

SECOND = "6b1d0c2e-0000-4000-8000-000000000002"
THIRD = "6b1d0c2e-0000-4000-8000-000000000003"
FOURTH = "6b1d0c2e-0000-4000-8000-000000000004"
if TYPE_CHECKING:
    from juno.adapters import noticeack

SHOWN = "notices-shown.json"  # SHOWN; a literal so the hook tests run on older code


class WeeklyReport(CrowdedStart):
    def setUp(self) -> None:
        super().setUp()
        self.label = self.weekly_report()
        self.line = f"Juno: weekly report {self.label} ready"

    def age_shown(self, hours: float) -> None:
        path = self.state_file(SHOWN)
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        for entry in data.values():
            entry["t"] -= hours * 3600
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def test_shown_is_not_done_until_the_user_types(self) -> None:
        self.assertIn(self.line, self.start(SID))
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE), "")
        self.assertNotIn(self.line, self.start(SECOND))  # same day, no prompt in SID yet
        self.age_shown(25)
        self.assertIn(self.line, self.start(THIRD))  # a day later: shown again
        self.prompt(THIRD, "thanks, what is next on the list")
        self.age_shown(25)
        self.assertNotIn(self.line, self.start(FOURTH))
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE).strip(), self.label)

    def test_a_prompt_in_the_showing_session_confirms_it(self) -> None:
        self.assertIn(self.line, self.start(SID))
        self.prompt(SID, "ok, carry on with the build fix")
        self.age_shown(25)
        self.assertNotIn(self.line, self.start(SECOND))
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE).strip(), self.label)

    def test_a_resumed_session_with_a_prompt_confirms_it(self) -> None:
        self.start(SID)
        self.prompt(SID, "first prompt after the notice")
        self.assertNotIn(self.line, self.start(SID, source="resume"))
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE).strip(), self.label)


class CutNotice(CrowdedStart):
    """core_chars 4400 with the global rules at their cap: RULES took nearly all of the hook cap
    and the old start cut the weekly report line yet wrote its marker."""

    def setUp(self) -> None:
        super().setUp()
        self.crowd(core=6000, rules=9000)
        self.set_config("[caps]\ncore_chars = 4400\n")
        self.label = self.weekly_report()
        self.line = f"Juno: weekly report {self.label} ready: _generated/reports/{self.label}.md"

    def shown(self) -> dict[str, object]:
        text = self.read_state(SHOWN)
        return json.loads(text) if text else {}

    def test_the_marker_waits_for_a_prompt_and_shown_means_in_the_output(self) -> None:
        text = self.start(SID, self.repo)
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE), "")
        self.assertEqual(reportauto.NOTIFIED_FILE in self.shown(), self.line in text)

    def test_a_cut_line_is_not_recorded_and_comes_back(self) -> None:
        from juno.adapters import noticeack

        long = noticeack.Notice(reportauto.NOTIFIED_FILE, self.label, self.line + " x" * 400)
        with mock.patch.object(session_start, "weekly_report_line", return_value=long):
            text = self.start(SID, self.repo)
        self.assertNotIn(long.line, text)
        self.assertIn("Juno segment id", text)
        self.assertEqual(self.shown(), {})
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE), "")
        self.replace_config("core_chars = 4400", "core_chars = 3000\nglobal_rules_chars = 3000")
        self.assertIn(self.line, self.start(SECOND, self.repo))
        self.assertIn(reportauto.NOTIFIED_FILE, self.shown())


class Candidates(CrowdedStart):
    """Each module only offers its line; nothing is marked until the helper confirms it."""

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def test_weekly_report(self) -> None:
        from juno.adapters import noticeack

        label = self.weekly_report()
        with mock.patch("subprocess.Popen"):
            first = reportauto.tick(self.cfg())
            again = reportauto.tick(self.cfg())
        self.assertIsNotNone(first)
        assert first is not None
        self.assertEqual(first, again)
        self.assertEqual(first.marker, reportauto.NOTIFIED_FILE)
        self.assertEqual(first.key, label)
        self.assertEqual(self.read_state(reportauto.NOTIFIED_FILE), "")
        noticeack.confirm(self.cfg(), first)
        with mock.patch("subprocess.Popen"):
            self.assertIsNone(reportauto.tick(self.cfg()))

    def test_learn_notice(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        self.assertIsNone(learnnotice.notice(cfg))  # the first start seeds the marker
        writelog.append(
            cfg,
            {"id": writelog.new_id(), "sid": "x", "t": time.time() + 1, "verb": "knowledge",
             "file": "knowledge/api.md", "actor": "job:card", "run": "card-0000abcd"},
        )  # fmt: skip
        first = learnnotice.notice(cfg)
        assert first is not None
        self.assertEqual(learnnotice.notice(cfg), first)
        self.assertEqual(first.marker, learnnotice.NOTIFIED_FILE)
        self.assertIn("juno undo --run card-0000abcd", first.line)
        noticeack.confirm(cfg, first)
        self.assertIsNone(learnnotice.notice(cfg))

    def test_stale_fixer(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        row = {"t": time.time(), "run": "stale-1", "status": "ok", "fixed": 1, "archived": 0,
               "unsure": 0, "day": "2026-12-01", "writes": []}  # fmt: skip
        with mock.patch.object(stalerun, "last_row", return_value=row):
            first = stalerun.notice(cfg)
            assert first is not None
            self.assertEqual(stalerun.notice(cfg), first)
            self.assertEqual(first.marker, stalerun.NOTIFIED_FILE)
            self.assertEqual(self.read_state(stalerun.NOTIFIED_FILE), "")
            noticeack.confirm(cfg, first)
            self.assertIsNone(stalerun.notice(cfg))

    def test_health(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        found = health.Finding(days=3, sessions=5, cause="no card written")
        with mock.patch.object(healthio, "cached", return_value=found):
            first = healthio.notice(cfg, SID)
            assert first is not None
            self.assertEqual(healthio.notice(cfg, SID), first)
            self.assertEqual(first.marker, healthio.NOTIFIED_FILE)
            self.assertEqual(self.read_state(healthio.NOTIFIED_FILE), "")
            noticeack.confirm(cfg, first)
            self.assertIsNone(healthio.notice(cfg, SID))


class Helper(CrowdedStart):
    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def notice(self, key: str = "k1") -> noticeack.Notice:
        from juno.adapters import noticeack

        return noticeack.Notice("test-notified", key, f"Juno: test notice {key}")

    def test_only_lines_in_the_output_are_recorded(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        kept, cut = self.notice("a"), self.notice("b")
        noticeack.record_shown(cfg, SID, 0, [kept, cut], "x\n" + kept.line + "\ny", 1000.0)
        data = json.loads(self.read_state(SHOWN))
        self.assertEqual(list(data), ["test-notified"])
        self.assertEqual(data["test-notified"]["key"], "a")

    def test_offer_waits_a_day_for_the_same_key_and_not_for_a_new_one(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        noticeack.record_shown(cfg, SID, 0, [self.notice()], self.notice().line, 1000.0)
        self.assertIsNone(noticeack.offer(cfg, self.notice(), 1000.0 + 3600))
        self.assertEqual(noticeack.offer(cfg, self.notice(), 1000.0 + 86400), self.notice())
        self.assertEqual(noticeack.offer(cfg, self.notice("k2"), 1001.0), self.notice("k2"))

    def test_settle_confirms_after_a_typed_prompt_only(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        self.start(SID)
        noticeack.record_shown(cfg, SID, 0, [self.notice()], self.notice().line, time.time())
        noticeack.settle(cfg)
        self.assertEqual(self.read_state("test-notified"), "")
        self.prompt(SID, "a real prompt typed by the user")
        noticeack.settle(cfg)
        self.assertEqual(self.read_state("test-notified").strip(), "k1")
        self.assertNotIn("test-notified", json.loads(self.read_state(SHOWN)))

    def test_a_missing_ledger_is_not_a_confirmation(self) -> None:
        from juno.adapters import noticeack

        cfg = self.cfg()
        noticeack.record_shown(cfg, SID, 0, [self.notice()], self.notice().line, time.time())
        noticeack.settle(cfg)
        self.assertEqual(self.read_state("test-notified"), "")
        self.assertTrue(os.path.exists(self.state_file(SHOWN)))


if __name__ == "__main__":
    unittest.main()
