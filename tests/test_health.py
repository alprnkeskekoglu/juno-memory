import datetime
import json
import os
import time
import unittest
from unittest import mock

from juno import config
from juno.adapters import cardjob, healthio, ledgerio, noticeack, writelog
from juno.core import health, isoweek
from tests.support.hooks import SID, HookCase

DAY = 86400
NOW = 1_800_000_000.0


def inputs(**over: object) -> health.Inputs:
    base: dict[str, object] = {
        "now": NOW,
        "days": 3,
        "current": "cur",
        "ends": [],
        "runs": [],
        "write_times": [],
        "meaningful": ["a", "b", "c"],
    }
    base.update(over)
    return health.Inputs(**base)  # type: ignore[arg-type]


def end(sid: str, decision: str, reason: str, age: float = 3600) -> dict[str, object]:
    return {"t": NOW - age, "sid": sid, "decision": decision, "reason": reason}


class Silence(unittest.TestCase):
    def test_three_meaningful_ledgers_and_no_output_is_silent(self) -> None:
        found = health.silence(inputs(), 3)
        assert found is not None
        self.assertEqual((found.days, found.sessions), (3, 3))

    def test_one_write_in_the_window_is_not_silent(self) -> None:
        self.assertIsNone(health.silence(inputs(write_times=[NOW - 3600]), 3))
        self.assertIsNotNone(health.silence(inputs(write_times=[NOW - 4 * DAY]), 3))

    def test_ok_run_or_stub_is_output(self) -> None:
        self.assertIsNone(health.silence(inputs(runs=[{"t": NOW - 60, "status": "ok"}]), 3))
        self.assertIsNone(
            health.silence(inputs(ends=[end("a", "stubbed", "stub card written")]), 3)
        )
        self.assertIsNotNone(health.silence(inputs(runs=[{"t": NOW - 60, "status": "failed"}]), 3))

    def test_current_session_and_too_few_sessions_do_not_count(self) -> None:
        self.assertIsNone(health.silence(inputs(meaningful=["a", "b", "cur"]), 3))
        self.assertIsNone(health.silence(inputs(), 4))

    def test_zero_turns_the_check_off(self) -> None:
        self.assertIsNone(health.silence(inputs(), 0))

    def test_not_meaningful_ends_are_not_active_sessions(self) -> None:
        rows = [end(s, "skipped", "not meaningful") for s in "abc"]
        self.assertIsNone(health.silence(inputs(meaningful=[], ends=rows), 3))

    def cause(self, **over: object) -> str:
        found = health.silence(inputs(**over), 3)
        assert found is not None
        return found.cause

    def test_cause_order(self) -> None:
        skipped = [end(s, "skipped", "budget") for s in "abc"] + [end("d", "skipped", "private")]
        self.assertEqual(self.cause(ends=skipped), "every session end skipped (budget)")
        self.assertEqual(self.cause(), "no session end recorded")
        failed = [end("a", "launched", "x"), end("b", "failed", "launch failed: OSError")]
        self.assertEqual(self.cause(ends=failed), "card runs failed")


class Seeded(HookCase):
    TICKETS = False

    def setUp(self) -> None:
        super().setUp()
        # The seeds are sessions with no SessionEnd, fresh enough for the stub pass to leave
        # them alone: with `stub_open_seconds = 0` they count at once instead of after 24 h
        # (OpenIdleSession covers the default).
        self.set_config("[thresholds]\nmeaningful_user_turns = 1\nstub_open_seconds = 0\n")
        self.sb.env["JUNO_REPO_ROOTS"] = self.projects

    def threshold(self, line: str) -> None:
        with open(self.sb.config, encoding="utf-8") as handle:
            text = handle.read()
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(
                text.replace("meaningful_user_turns = 1\n", f"meaningful_user_turns = 1\n{line}\n")
            )

    @property
    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def seed(self, count: int = 3, sid_prefix: str = "sess") -> list[str]:
        sids = [f"{sid_prefix}-{n:04d}" for n in range(count)]
        for sid in sids:
            ledgerio.append(self.cfg, sid, {"ev": "start", "cwd": self.work, "repos": []})
            ledgerio.append(
                self.cfg, sid, {"ev": "prompt", "pid": "p1", "part": 0, "text": "hello"}
            )
        return sids

    def start(self, source: str = "startup") -> str:
        return self.context(self.hook("session_start", self.payload("SessionStart", source=source)))

    def status(self) -> dict[str, object]:
        with open(os.path.join(self.sb.state, "status", SID + ".json"), encoding="utf-8") as h:
            data: dict[str, object] = json.load(h)
        return data


class SessionStartNotice(Seeded):
    LINE = "Juno: no memory written in 3 days across 3 sessions"

    def test_one_line_once_per_cause_per_week(self) -> None:
        self.seed()
        first = self.start()
        lines = [x for x in first.splitlines() if x.startswith(self.LINE)]
        self.assertEqual(len(lines), 1)
        self.assertIn("(no session end recorded); see juno doctor", lines[0])
        self.assertLessEqual(len(lines[0]), 300)
        self.assertNotIn(self.LINE, self.start())

    def test_compact_never_adds_it(self) -> None:
        self.seed()
        self.assertNotIn(self.LINE, self.start("compact"))
        self.assertIn(self.LINE, self.start())

    def test_next_week_same_cause_shows_again_and_other_cause_shows_at_once(self) -> None:
        self.seed()
        self.assertIn(self.LINE, self.start())
        shown = os.path.join(self.sb.state, noticeack.FILE)

        def confirm_as(token: str) -> None:  # as if an earlier line was confirmed (`noticeack`)
            with open(shown, "w", encoding="utf-8") as handle:
                handle.write("{}")
            with open(os.path.join(self.sb.state, "health-notified"), "w") as handle:
                handle.write(token + "\n")

        week = isoweek.week_label(datetime.date.today())
        confirm_as("no session end recorded:1999-W01")
        self.assertIn(self.LINE, self.start())
        confirm_as("some other cause:" + week)
        self.assertIn(self.LINE, self.start())
        confirm_as("no session end recorded:" + week)
        self.assertNotIn(self.LINE, self.start())

    def test_off_means_no_line_no_field_no_warn(self) -> None:
        self.threshold("silent_sessions = 0")
        self.seed()
        self.assertNotIn("no memory written", self.start())
        self.assertNotIn("silent", self.status())
        self.assertIsNone(healthio.silence(self.cfg))

    def test_fresh_cache_folds_no_ledger_for_the_check(self) -> None:
        self.seed()
        self.start()
        folded: list[str] = []
        real = ledgerio.fold

        def spy(cfg: config.Config, sid: object):  # type: ignore[no-untyped-def]
            folded.append(str(sid))
            return real(cfg, sid)

        with mock.patch.object(ledgerio, "fold", spy):
            self.start("startup")
        self.assertEqual([s for s in folded if s.startswith("sess-")], [])

    def test_cache_is_recomputed_after_six_hours(self) -> None:
        self.seed()
        self.start()
        path = os.path.join(self.sb.state, "health.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["t"] = time.time() - 7 * 3600
        data["finding"] = None
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        self.assertIsNotNone(healthio.cached(self.cfg, SID))

    def test_status_record_carries_silent_only_while_silent(self) -> None:
        self.assertNotIn("silent", (self.start(), self.status())[1])
        self.seed()
        os.unlink(os.path.join(self.sb.state, "health.json"))
        self.start()
        self.assertEqual(self.status()["silent"], {"days": 3, "cause": "no session end recorded"})

    def test_a_write_clears_it(self) -> None:
        self.seed()
        writelog.append(
            self.cfg, {"t": time.time(), "id": "w-00000001", "verb": "note", "sid": "x"}
        )
        self.assertNotIn(self.LINE, self.start())
        self.assertNotIn("silent", self.status())

    def test_automatic_and_stale_fixer_writes_do_not_clear_it(self) -> None:
        self.seed()
        for i, actor in enumerate(("auto", "job:stale-weekly")):
            writelog.append(
                self.cfg,
                {
                    "t": time.time(),
                    "id": f"w-0000000{i}",
                    "verb": "note",
                    "sid": "x",
                    "actor": actor,
                },
            )
        self.assertIn(self.LINE, self.start())
        self.assertIn("silent", self.status())


class OpenIdleSession(HookCase):
    """Sessions still open in other terminals (no `end` yet) owe no card for
    `stub_open_seconds`, so they do not make the pipeline look silent until then."""

    TICKETS = False

    def setUp(self) -> None:
        super().setUp()
        self.set_config("[thresholds]\nmeaningful_user_turns = 1\n")
        self.cfg = config.load(dict(self.env))
        self.sids = [f"open-{n:04d}" for n in range(3)]
        for sid in self.sids:
            ledgerio.append(self.cfg, sid, {"ev": "start", "cwd": self.work, "repos": []})
            ledgerio.append(
                self.cfg, sid, {"ev": "prompt", "pid": "p1", "part": 0, "text": "hello"}
            )

    def test_open_sessions_count_only_after_stub_open_seconds(self) -> None:
        now = time.time()
        self.assertIsNone(healthio.silence(self.cfg, SID, now + 2 * 3600))
        self.assertEqual(healthio.inputs(self.cfg, SID, now + 2 * 3600).meaningful, [])
        found = healthio.silence(self.cfg, SID, now + DAY + 3600)
        assert found is not None
        self.assertEqual((found.sessions, found.cause), (3, "no session end recorded"))

    def test_ended_session_counts_at_once(self) -> None:
        for sid in self.sids:
            ledgerio.append(self.cfg, sid, {"ev": "end", "reason": "other", "skip": "deadline"})
        found = healthio.silence(self.cfg, SID, time.time() + 600)
        assert found is not None
        self.assertEqual(found.sessions, 3)

    def test_open_idle_sessions_add_no_line_at_session_start(self) -> None:
        out = self.hook("session_start", self.payload("SessionStart", source="startup"))
        self.assertNotIn("no memory written", self.context(out))


class DoctorLine(Seeded):
    def doctor(self) -> dict[str, tuple[str, str]]:
        code, out = self.sb.cli("doctor", *self.sb.install_args(), "--json")
        self.assertIn(code, (0, 1), out)
        return {c["name"]: (c["status"], c["detail"]) for c in json.loads(out)["checks"]}

    def test_warn_with_counts_and_cause_then_pass_with_output(self) -> None:
        self.seed()
        status, detail = self.doctor()["pipeline"]
        self.assertEqual(status, "WARN")
        self.assertIn(
            "3 days: no memory written across 3 sessions (no session end recorded)", detail
        )
        self.assertIn("0 card runs, 0 stubs, 0 writes, 0 refusals", detail)
        _, out = self.sb.cli("doctor", *self.sb.install_args())
        self.assertIn("WARN pipeline: ", out)
        cardjob.log_decision(self.cfg, "sess-0000", "end", "launched", "x")
        row = {"t": time.time(), "sid": "sess-0000", "status": "ok"}
        os.makedirs(cardjob.cards_dir(self.cfg), exist_ok=True)
        with open(os.path.join(cardjob.cards_dir(self.cfg), "runs.jsonl"), "w") as handle:
            handle.write(json.dumps(row) + "\n")
        status, detail = self.doctor()["pipeline"]
        self.assertEqual(status, "PASS")
        self.assertIn("3 sessions, 1 card runs", detail)

    def test_off_prints_no_warn(self) -> None:
        self.threshold("silent_sessions = 0")
        self.seed()
        self.assertEqual(self.doctor()["pipeline"][0], "INFO")


if __name__ == "__main__":
    unittest.main()
