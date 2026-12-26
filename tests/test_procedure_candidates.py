"""#131: a new session-end flow is a candidate until an alike one works in another session on
another day. All fixtures are synthetic."""

import argparse
import datetime
import json
import os
import stat
import time
import unittest
from typing import Any
from unittest import mock

from juno.adapters import learnio, learnnotice, ledgerio, proccandio, writelog
from juno.cmd import doctor_skills, undo
from juno.core import doctor_learning, proccandidate, procfmt, procmatch, report, vaultfmt
from juno.core.errors import Refused
from tests.support import procflows
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.hooks import OTHER_SID, SID
from tests.test_writegate_cli import QUOTE, Base

THIRD_SID = "0c4b5a52-64f1-4f0b-9a3e-6d1f0a7e2b11"
DAY = 86400.0
NOON = time.mktime((2026, 11, 2, 12, 0, 0, 0, 0, -1))
SHORT = ["Tag the build", "Run `git tag release/<version>` on main", "Run `git push --tags`"]
SHORT_COMMANDS = ["git tag release/7", "git push --tags"]


class Sessions(CardCase):
    """Whole card runs, each in its own session at a chosen time."""

    def session(
        self,
        sid: str,
        lines: list[str],
        at: float = 0.0,
        text: str = "",
        carded: float | None = None,
        ran: list[str] | None = None,
        again: bool = False,
        rows: list[dict[str, Any]] | None = None,
        **extra: object,
    ) -> dict[str, Any]:
        """`at`: days after NOON that the session worked; `carded`: when its card ran."""
        path = procflows.transcript(self.sb.root, ran or procflows.COMMANDS)
        if rows is not None:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(row) + "\n" for row in rows))
        with mock.patch("time.time", return_value=NOON + at * DAY):
            self.dirty(*([text] if text else []), sid=sid)
            if again:
                self.redirty(sid)  # work after its first card
        flow = procflows.item("board-flow", lines, **extra)
        with mock.patch(
            "time.time", return_value=NOON + (carded if carded is not None else at) * DAY
        ):
            answer = with_extract(card(seg=sid[:8]), {"procedures": [flow]})
            return self.run_card(answer, sid=sid, transcript=path)

    def candidates(self, at: float = 0.0) -> list[dict[str, Any]]:
        return proccandio.load(self.cfg(), NOON + at * DAY)

    def files(self) -> list[str]:
        return sorted(n for n in os.listdir(self.vp("procedures")) if n.endswith(".md"))

    def test_one_session_leaves_a_candidate_and_no_file(self) -> None:
        row = self.session(SID, procflows.NEW_ONE)
        self.assertEqual(self.sections(row)["procedures"], "candidate")
        self.assertEqual(row["procedures"], {"written": [], "dropped": None})
        self.assertEqual(
            row["procedure_candidate"], {"slug": "board-flow", "sessions": 1, "needs": 2}
        )
        self.assertEqual(self.files(), [])
        (item,) = self.candidates()
        self.assertEqual(item["title"], procflows.NEW_ONE[0])
        self.assertEqual(item["skeleton"][:2], ["board.py claim", "board.py fetch"])
        self.assertEqual(list(item["seen"].values()), [[NOON, NOON]])
        self.assertEqual(proccandidate.days(item), ["2026-11-02"])
        raw = json.dumps(item)
        self.assertNotIn(SID, raw)
        self.assertNotIn(SID[:8], raw)

    def test_an_alike_flow_on_another_day_is_written_with_its_own_steps(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        row = self.session(OTHER_SID, procflows.NEW_TWO, at=1)
        self.assertEqual(self.sections(row)["procedures"], "ok")
        self.assertEqual(self.files(), ["board-flow.md"])
        text = self.read("procedures/board-flow.md")
        self.assertIn("title: Submission pass with cost line", text)
        self.assertIn("6. Report cost: `board.py usage <task>`", text)
        self.assertEqual(self.candidates(1), [])

    def asks(self) -> list[str]:
        text = self.read("procedures/board-flow.md")
        return procfmt.asks_of(vaultfmt.parse_frontmatter(text)[0])

    def test_the_phrase_that_started_a_candidate_waits_for_its_promotion(self) -> None:
        """#132 with #131: the words were typed in the first session, the file comes later."""
        first = "ABC-12 bitti, kuyruğu erit"
        self.session(SID, procflows.NEW_ONE, text=first, asks=["kuyruğu erit"])
        self.assertEqual(self.candidates()[0]["asks"], ["kuyruğu erit"])
        self.session(OTHER_SID, procflows.NEW_TWO, at=1, text="sıradaki işi al",
                     asks=["sıradaki işi al", "kuyruğu erit"])  # fmt: skip
        self.assertEqual(self.asks(), ["sıradaki işi al", "kuyruğu erit"])
        self.assertEqual(self.candidates(1), [])

    def test_a_waiting_phrase_is_checked_again_when_the_file_is_written(self) -> None:
        said = "deniz kuyruğunu erit"
        self.session(SID, procflows.NEW_ONE, text=said, asks=[said])
        self.assertEqual(self.candidates()[0]["asks"], [said])
        self.set_config('[privacy]\nnames = ["Deniz"]\n')
        self.session(OTHER_SID, procflows.NEW_TWO, at=1)
        self.assertEqual((self.files(), self.asks()), (["board-flow.md"], []))

    def test_an_item_with_phrases_only_is_no_flow(self) -> None:
        """For a procedure that did not run here, or that does not exist: nothing waits."""
        for n, sid in enumerate((SID, OTHER_SID)):
            self.dirty("kuyruğu erit", sid=sid)
            raw = json.dumps({"procedures": [{"slug": "ghost", "asks": ["kuyruğu erit"]}]})
            _, sections = learnio.apply(self.cfg(), self.seg(sid), raw, "", [])
            self.assertEqual(sections["procedures"], "dropped:asks")
            self.assertEqual((self.candidates(n), self.files()), ([], []))

    def test_two_sessions_on_one_day_do_not_promote(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        row = self.session(OTHER_SID, procflows.NEW_TWO, at=0.2)
        self.assertEqual(self.sections(row)["procedures"], "candidate")
        self.assertEqual(self.files(), [])
        (item,) = self.candidates()
        self.assertEqual(len(item["seen"]), 2)
        self.assertEqual(item["title"], procflows.NEW_TWO[0])  # the newer run's steps
        self.assertEqual(
            self.sections(self.session(THIRD_SID, procflows.NEW_ONE, at=1))["procedures"], "ok"
        )

    def test_one_session_over_two_days_does_not_promote_itself(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        twice = procflows.COMMANDS * 2
        row = self.session(SID, procflows.NEW_ONE, at=1, ran=twice, again=True)
        self.assertEqual(self.sections(row)["procedures"], "candidate")
        self.assertEqual(self.files(), [])

    def test_the_day_is_the_sessions_not_the_card_runs(self) -> None:
        """Both worked on one day; the second card ran the next morning."""
        self.session(SID, procflows.NEW_ONE)
        with mock.patch("time.time", return_value=NOON + 0.9 * DAY):
            self.end(OTHER_SID)
        row = self.session(OTHER_SID, procflows.NEW_TWO, at=0.2, carded=0.9)
        self.assertEqual(self.sections(row)["procedures"], "candidate")

    def test_a_short_flow_needs_a_third_day(self) -> None:
        self.assertEqual(proccandidate.needed(SHORT[1:]), 3)
        for n, sid in enumerate((SID, OTHER_SID)):
            row = self.session(sid, SHORT, at=n, ran=SHORT_COMMANDS)
            self.assertEqual(self.sections(row)["procedures"], "candidate")
        row = self.session(THIRD_SID, SHORT, at=2, ran=SHORT_COMMANDS)
        self.assertEqual(self.sections(row)["procedures"], "ok")

    def test_the_third_session_may_share_a_day_with_the_second(self) -> None:
        """A short flow needs three sessions, on more than one day (#131)."""
        for at in ((0, 0.2, 1), (3, 4, 4.2)):
            got = [proccandidate.repeated(*step, SHORT[1:]) for step in self.steps_of(at)]
            self.assertEqual(got, [False, False, True], at)
        last = self.steps_of((0, 0.1, 0.2))[-1]
        self.assertFalse(proccandidate.repeated(*last, SHORT[1:]))

    def steps_of(self, at: tuple[float, ...]) -> list[tuple[list[Any], str, float]]:
        """What each session finds: the candidates before it, its id and its time."""
        items: list[proccandidate.Item] = []
        out = []
        for n, when in enumerate(at):
            t = NOON + when * DAY
            out.append((items, f"s{n}", t))
            new = proccandidate.item("tag", procmatch.Proc(SHORT), f"s{n}", t)
            items = proccandidate.kept(items, new)
        return out

    def test_a_private_trigger_is_not_kept(self) -> None:
        secret = "ghp_" + "a1B2c3D4e5F6" * 3
        row = self.session(SID, procflows.NEW_ONE, triggers=["board.py", secret])
        self.assertTrue(self.sections(row)["procedures"].startswith("dropped:"))
        self.assertFalse(os.path.exists(proccandio.path(self.cfg())))

    def rows(self, sid: str, at: float, commands: list[str]) -> list[dict[str, Any]]:
        """Transcript rows as Claude Code writes them: with the session and the time."""
        path = procflows.transcript(self.sb.root, commands)
        when = datetime.datetime.fromtimestamp(NOON + at * DAY, datetime.UTC).isoformat()
        with open(path, encoding="utf-8") as handle:
            found = [json.loads(line) for line in handle]
        return [{**row, "sessionId": sid, "timestamp": when} for row in found]

    def test_the_copied_rows_of_a_fork_are_no_second_sighting(self) -> None:
        first = self.rows(SID, 0, procflows.COMMANDS)
        self.session(SID, procflows.NEW_ONE, rows=first)
        row = self.session(OTHER_SID, procflows.NEW_ONE, at=1, rows=first)
        self.assertEqual(self.sections(row)["procedures"], "dropped:copied")
        # one command of the flow again is not the flow
        more = [*first, *self.rows(THIRD_SID, 1, procflows.COMMANDS[:1])]
        row = self.session(THIRD_SID, procflows.NEW_ONE, at=1, rows=more)
        self.assertEqual(self.sections(row)["procedures"], "dropped:copied")
        self.assertEqual(len(self.candidates(1)[0]["seen"]), 1)
        self.assertEqual(self.files(), [])

    def test_a_fork_that_runs_the_flow_again_is_a_sighting(self) -> None:
        first = self.rows(SID, 0, procflows.COMMANDS)
        self.session(SID, procflows.NEW_ONE, rows=first)
        whole = [*first, *self.rows(OTHER_SID, 1, procflows.COMMANDS)]
        row = self.session(OTHER_SID, procflows.NEW_ONE, at=1, rows=whole)
        self.assertEqual(self.sections(row)["procedures"], "ok")

    def test_copied_rows_renamed_to_the_new_session_keep_their_time(self) -> None:
        self.session(SID, procflows.NEW_ONE, rows=self.rows(SID, 0, procflows.COMMANDS))
        renamed = self.rows(OTHER_SID, 0, procflows.COMMANDS)
        row = self.session(OTHER_SID, procflows.NEW_ONE, at=1, rows=renamed)
        self.assertEqual(self.sections(row)["procedures"], "candidate")

    def test_two_sessions_around_midnight_are_one_sitting(self) -> None:
        self.session(SID, procflows.NEW_ONE, at=0.48)  # 23:31
        row = self.session(OTHER_SID, procflows.NEW_TWO, at=0.51)  # 00:14
        self.assertEqual(self.sections(row)["procedures"], "candidate")
        row = self.session(THIRD_SID, procflows.NEW_TWO, at=0.9)  # the next morning
        self.assertEqual(self.sections(row)["procedures"], "ok")

    def test_a_flow_seen_again_in_its_session_lives_from_then(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        twice = procflows.COMMANDS * 2
        self.session(SID, procflows.NEW_ONE, at=44, ran=twice, again=True)
        self.assertEqual(len(self.candidates(44 + 45)), 1)
        self.assertEqual(self.candidates(44 + 46), [])
        row = self.session(OTHER_SID, procflows.NEW_ONE, at=44.2)  # its first run was day 0
        self.assertEqual(self.sections(row)["procedures"], "ok")

    def test_a_late_repeat_starts_over(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        self.assertEqual(len(self.candidates(45)), 1)
        self.assertEqual(self.candidates(46), [])
        row = self.session(OTHER_SID, procflows.NEW_TWO, at=46)
        self.assertEqual(self.sections(row)["procedures"], "candidate")
        self.assertEqual(len(self.candidates(46)), 1)

    def test_nosave_and_private_segments_store_nothing(self) -> None:
        row = self.session(SID, procflows.NEW_ONE, text="[nosave] fix the rounding")
        self.assertEqual(row["error"], "nosave")
        self.assertFalse(os.path.exists(proccandio.path(self.cfg())))
        for event in ("nosave", "private"):
            seg = self.seg(OTHER_SID)
            setattr(seg, event, True)
            raw = json.dumps({"procedures": [procflows.item("x-flow", procflows.NEW_ONE)]})
            ran = [(c, False) for c in procflows.COMMANDS]
            sections = learnio.apply(self.cfg(), seg, raw, "-", [], commands=ran)[1]
            self.assertEqual(sections["procedures"], f"dropped:{event}")
        self.assertFalse(os.path.exists(proccandio.path(self.cfg())))

    def test_a_secret_is_not_kept(self) -> None:
        steps = [*procflows.NEW_ONE, "Run `board.py login --token ghp_" + "a1B2c3D4e5F6" * 3 + "`"]
        row = self.session(SID, steps)
        self.assertEqual(self.sections(row)["procedures"], "dropped:private")
        self.assertFalse(os.path.exists(proccandio.path(self.cfg())))

    def test_an_update_of_a_live_procedure_is_written_at_once(self) -> None:
        self.write("procedures/board-flow.md", procflows.text(procflows.NEW_ONE))
        row = self.session(SID, procflows.NEW_TWO)
        self.assertEqual(self.sections(row)["procedures"], "ok")
        self.assertIn("Submission pass", self.read("procedures/board-flow.md"))
        os.rename(self.vp("procedures/board-flow.md"), self.vp("procedures/other-name.md"))
        row = self.session(OTHER_SID, [*procflows.NEW_TWO[:-1], "Close it: `board.py close <x>`"])
        self.assertEqual(self.sections(row)["procedures"], "ok")
        self.assertEqual(self.files(), ["other-name.md"])

    def test_a_candidate_run_has_nothing_to_undo_or_announce(self) -> None:
        self.assertIsNone(learnnotice.notice(self.cfg()))  # the first start seeds the marker
        row = self.session(SID, procflows.NEW_ONE)
        rows = [r for r in writelog.read(self.cfg()) if r.get("run") == row["run"]]
        self.assertEqual(rows, [])
        with self.assertRaisesRegex(Refused, "no live writes"):
            undo.undo_run(self.cfg(), argparse.Namespace(), self.seg(), row["run"])
        self.assertIsNone(learnnotice.notice(self.cfg()))

    def test_undo_of_the_promotion_removes_the_file(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        row = self.session(OTHER_SID, procflows.NEW_TWO, at=1)
        undo.undo_run(self.cfg(), argparse.Namespace(), self.seg(), row["run"])
        self.assertEqual(self.files(), [])

    def test_a_failed_write_keeps_the_candidate(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        with mock.patch("juno.adapters.learnkinds.procedures.commit", side_effect=Refused("no")):
            row = self.session(OTHER_SID, procflows.NEW_TWO, at=1)
        self.assertEqual(self.sections(row)["procedures"], "dropped:error:Refused")
        self.assertEqual(len(self.candidates(1)), 1)

    def test_an_unwritable_store_never_fails_the_run(self) -> None:
        with mock.patch.object(proccandio, "keep", side_effect=TimeoutError("busy")):
            row = self.session(SID, procflows.NEW_ONE)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(self.sections(row)["procedures"], "dropped:candidate")

    def test_the_candidate_is_in_no_prompt(self) -> None:
        self.session(SID, procflows.NEW_ONE)
        shown = learnio.vault_state(self.cfg(), self.seg()) + "\n".join(
            learnio.instructions(self.cfg(), self.seg())
        )
        self.assertNotIn(procflows.NEW_ONE[0], shown)
        self.assertNotIn("board-flow", shown)


class Store(Base):
    def seed(self, age: int) -> None:
        now = time.time()
        mine = procmatch.Proc(procflows.NEW_ONE)
        item = proccandidate.item("board-flow", mine, "s1", now - age * DAY)
        os.makedirs(self.cfg.state, exist_ok=True)
        with open(proccandio.path(self.cfg), "w", encoding="utf-8") as handle:
            json.dump({"v": 1, "items": [item]}, handle)

    def stored(self) -> list[Any]:
        return proccandio.raw(self.cfg)

    def test_the_weekly_report_drops_a_46_day_old_candidate(self) -> None:
        self.seed(46)
        self.ok("report")
        self.assertEqual(self.stored(), [])
        self.seed(45)
        self.ok("report")
        self.assertEqual(len(self.stored()), 1)

    def test_the_file_is_private_and_a_broken_one_is_empty(self) -> None:
        procflows.seen_before(self.cfg, procflows.item("x-flow", procflows.NEW_ONE))
        path = proccandio.path(self.cfg)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        good = self.stored()[0]
        broken = ["not json", "[]", json.dumps({"items": [1, {}, {**good, "seen": {}},
                  {**good, "seen": {"a": "2026-11-02"}}, {**good, "seen": {"a": [1, 10**12]}}, {**good, "seen": {"a": [time.time() + 9 * DAY] * 2}}, {**good, "seen": {"a": [2, 1]}}, {**good, "steps": [1]}]})]  # fmt: skip
        for text in broken:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertEqual(proccandio.load(self.cfg, time.time()), [], text[:20])
        procflows.seen_before(self.cfg, procflows.item("x-flow", procflows.NEW_ONE))
        self.assertEqual(len(self.stored()), 1)

    def test_other_flows_and_other_repos_stay_apart(self) -> None:
        for repos in (["api"], ["web"]):
            procflows.seen_before(
                self.cfg, procflows.item("x-flow", procflows.NEW_ONE, repos=repos)
            )
        procflows.seen_before(self.cfg, procflows.item("tag", SHORT))
        self.assertEqual(len(self.stored()), 3)

    def test_the_newest_are_kept(self) -> None:
        items: list[proccandidate.Item] = []
        for n in range(proccandidate.KEEP + 3):
            mine = procmatch.Proc([f"Flow {n}", f"Run `tool{n} go`"])
            items = proccandidate.kept(items, proccandidate.item("x", mine, str(n), NOON + n))
        self.assertEqual(len(items), proccandidate.KEEP)
        self.assertEqual(items[-1]["title"], f"Flow {n}")

    def test_the_users_own_write_settles_the_candidate(self) -> None:
        procflows.seen_before(self.cfg, procflows.item("x-flow", procflows.NEW_ONE))
        lines = procflows.NEW_TWO
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p-learn"})
        self.ok("procedure", "--learn", "--slug", "mine", "--title", lines[0], *lines[1:])
        self.assertTrue(self.get("procedures/mine.md"))
        self.assertEqual(self.stored(), [])

    def test_the_plain_verb_writes_at_once(self) -> None:
        lines = procflows.NEW_TWO
        self.ok(
            "procedure", "--slug", "mine", "--title", lines[0], "--evidence", QUOTE, *lines[1:]
        )  # fmt: skip
        self.assertTrue(self.get("procedures/mine.md"))

    def test_the_verb_lists_them_and_doctor_counts_them(self) -> None:
        self.assertIn("no flows wait", self.ok("procedures", "candidates"))
        self.assertEqual(doctor_skills.archive_checks(self.cfg, [], time.time()), [])
        procflows.seen_before(self.cfg, procflows.item("x-flow", procflows.NEW_ONE))
        self.assertIn(procflows.NEW_ONE[0], self.ok("procedures", "candidates"))
        (row,) = json.loads(self.ok("procedures", "candidates", "--json"))
        self.assertEqual((row["slug"], len(row["days"])), ("x-flow", 1))
        (check,) = doctor_skills.archive_checks(self.cfg, [], time.time())
        self.assertIn("juno procedures candidates lists them", check[2])


class Counting(unittest.TestCase):
    def test_a_candidate_is_no_drop_and_no_stall(self) -> None:
        now = time.time()
        row = {
            "t": now,
            "sections": {"procedures": "candidate"},
            "proposed": {"procedures": 1},
        }
        self.assertEqual(doctor_learning.drop_checks([row] * 5, now)[0][0], "PASS")
        mixed = [row] * 5 + [{**row, "sections": {"procedures": "dropped:unanchored"}}]
        self.assertEqual([c[0] for c in doctor_learning.drop_checks(mixed, now)], ["INFO"])
        self.assertEqual(report.section_drops([row]), {"procedures": {"dropped": 0, "runs": 1}})

    def test_a_settled_flow_is_no_reason_to_review_the_prompt(self) -> None:
        for status in ("dropped:covered_by", "dropped:archived_copy"):
            drops = report.section_drops([{"sections": {"procedures": status}}])
            self.assertEqual(drops, {"procedures": {"dropped": 0, "runs": 1}})


if __name__ == "__main__":
    unittest.main()
