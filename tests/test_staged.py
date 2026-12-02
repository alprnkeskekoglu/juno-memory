"""Refused writes are staged, not lost (spec 5.14), and settled at the next start (12.15)."""

import argparse
import contextlib
import io
import json
import os
import re
import time
from typing import Any
from unittest import mock

from juno import cli, config
from juno.adapters import gate, ledgerio, queues, staging
from juno.cmd import write
from juno.core import candidates, staged
from juno.core.errors import CAP, EVIDENCE, SESSION, Refused
from tests.support import REPO
from tests.support.hooks import SID, HookCase

WORDS = "we decided to keep the nightly export on the old scheduler"
TEXT = "Keep the nightly export on the old scheduler"
SECRET = "AKIAIOSFODNN7EXAMPLE"


class Case(HookCase):
    TICKETS = False

    def cfg(self) -> config.Config:
        return config.load(dict(self.env, CLAUDE_CODE_SESSION_ID=SID))

    def typed(
        self, text: str = "hello there, this is the first typed prompt", pid: str = "pid1"
    ) -> None:
        ledgerio.append(self.cfg(), SID, {"ev": "prompt", "pid": pid, "part": 0, "text": text})

    def verb(self, *argv: str, **env: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), dict(self.env, CLAUDE_CODE_SESSION_ID=SID, **env))
        return code, buffer.getvalue()

    def decide(
        self, topic: str = "t1", text: str = TEXT, evidence: str = "not typed by anyone yet"
    ) -> tuple[int, str]:
        return self.verb("decision", "--topic", topic, "--evidence", evidence, text)

    def items(self) -> list[dict[str, Any]]:
        return [i for i in queues.read(self.cfg(), queues.RULES) if candidates.is_staged(i)]

    def statuses(self) -> dict[str, str]:
        return {str(i["id"]): str(i["status"]) for i in self.items()}

    def start(self, source: str = "startup") -> str:
        return self.context(self.hook("session_start", self.payload("SessionStart", source=source)))

    def writes(self) -> list[dict[str, Any]]:
        path = os.path.join(self.sb.state, "writes.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            return [json.loads(x) for x in handle.read().splitlines()]

    def find(self, prefix: str) -> str:
        out = ""
        for root, _, names in os.walk(self.sb.vault):
            for name in names:
                if name.startswith(prefix):
                    with open(os.path.join(root, name), encoding="utf-8") as handle:
                        out += handle.read()
        return out

    def stage_one(self, topic: str = "t1") -> str:
        self.typed()
        code, out = self.decide(topic)
        self.assertEqual(code, 2, out)
        return str(self.items()[-1]["id"])

    def seed(self, **extra: Any) -> dict[str, Any]:
        item = {
            "id": "r111111",
            "kind": "staged",
            "verb": "decision",
            "fields": {"topic": "t1", "text": TEXT},
            "target": "t1",
            "reason_kind": EVIDENCE,
            "reason": "x",
            "anchor": "user pid1",
            "sid": SID,
            "seg8": SID[:8],
            "t": time.time(),
            "status": "pending",
            **extra,
        }
        queues.update(self.cfg(), queues.RULES, lambda q: q.append(item))
        return item


class Staging(Case):
    def test_ac1_an_unanchored_decision_is_staged_once_without_evidence(self) -> None:
        self.typed()
        code, out = self.decide()
        self.assertEqual(code, 2, out)
        (item,) = self.items()
        self.assertEqual(
            (item["verb"], item["reason_kind"], item["status"]), ("decision", "evidence", "pending")
        )
        self.assertNotIn("evidence", item["fields"])
        self.assertNotIn("not typed by anyone", json.dumps(item))
        self.assertIn(f"staged as {item['id']}", out)
        self.assertIn(
            {"ev": "staged", "id": item["id"]},
            [{k: r.get(k) for k in ("ev", "id")} for r in self.ledger()],
        )

    def test_ac2_a_secret_or_personal_id_stages_nothing_and_is_not_echoed(self) -> None:
        self.typed()
        code, out = self.decide(text=f"Use the key {SECRET} for the export")
        self.assertEqual(code, 2, out)
        self.assertNotIn(SECRET, out)
        self.assertEqual(self.items(), [])

    def test_ac2_staging_itself_scans_every_field(self) -> None:
        self.typed()
        args = argparse.Namespace(
            juno_verb="decision",
            topic="t1",
            text=f"key {SECRET} here",
            link=None,
            supersedes=None,
            evidence="x",
            json=False,
        )
        self.assertEqual(staging.stage(self.cfg(), "decision", args, Refused("x", EVIDENCE)), "")
        self.assertEqual(self.items(), [])

    def test_ac3_a_private_segment_stages_nothing(self) -> None:
        self.typed()
        ledgerio.append(self.cfg(), SID, {"ev": "private"})
        self.assertEqual(self.decide()[0], 2)
        self.assertEqual(self.items(), [])

    def test_ac3_nosave_is_refused_by_the_session_check_and_stages_nothing(self) -> None:
        ledgerio.append(
            self.cfg(), SID, {"ev": "prompt", "pid": "pid1", "part": 0, "text": "x", "nosave": True}
        )
        self.assertEqual(self.decide()[0], 2)
        self.assertEqual(self.items(), [])

    def test_ac4_a_subagent_in_flight_or_a_short_text_stages_nothing(self) -> None:
        self.typed()
        with mock.patch("juno.adapters.agentcalls.active", return_value=True):
            code, out = self.decide()
        self.assertEqual(code, 2)
        self.assertIn("subagent", out)
        self.assertEqual(self.decide(text="tiny")[0], 2)
        self.assertEqual(self.items(), [])

    def test_ac5_a_refusal_without_a_stageable_code_never_stages(self) -> None:
        self.typed()
        for error in (Refused("plain"), Refused("env", SESSION), Refused("cap?", "bogus")):
            args = argparse.Namespace(
                juno_verb="decision",
                json=False,
                topic="t1",
                text=TEXT,
                link=None,
                supersedes=None,
                evidence=WORDS,
            )

            def body(cfg: config.Config, error: Refused = error) -> int:
                raise error

            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(
                    write.execute(args, dict(self.env, CLAUDE_CODE_SESSION_ID=SID), body), 2
                )
            self.assertNotIn("staged", buffer.getvalue())
        self.assertEqual(self.items(), [])

    def test_ac6_repeats_dedupe_and_the_limits_hold(self) -> None:
        self.typed()
        for _ in range(3):
            self.decide()
        self.assertEqual(len(self.items()), 1)
        self.assertIn("already staged as", self.decide()[1])
        self.decide("t2")
        self.decide("t3")
        code, out = self.decide("t4")
        self.assertEqual(code, 2)
        self.assertIn("per-segment limit", out)
        self.assertEqual(len(self.items()), 3)

    def test_ac6_six_pending_items_block_a_seventh(self) -> None:
        self.typed()
        for n in range(6):
            self.seed(id=f"r00000{n}", sid="other", seg8="other")
        code, out = self.decide()
        self.assertEqual(code, 2)
        self.assertIn("not staged", out)
        self.assertEqual(len(self.items()), 6)

    def test_ac7_staged_items_do_not_take_a_rule_slot(self) -> None:
        queue: list[dict[str, Any]] = [
            {"id": f"r00000{n}", "kind": "staged", "status": "pending"} for n in range(6)
        ]
        self.assertEqual(candidates.ordinary_pending(queue), [])
        self.assertEqual(candidates.rules_nudge(queue), "")

    def test_ac8_a_successful_retry_supersedes_the_staged_item(self) -> None:
        cid = self.stage_one()
        self.typed(WORDS, "pid2")
        code, out = self.decide(evidence=WORDS)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.statuses(), {cid: "superseded"})
        self.assertNotIn("Juno staged writes", self.start())

    def test_ac9_expiry_and_a_decided_item_is_not_staged_again(self) -> None:
        now = time.time()
        old = {"id": "r1", "kind": "staged", "status": "pending", "t": now - 8 * 86400}
        fresh = {"id": "r2", "kind": "staged", "status": "pending", "t": now - 6 * 86400}
        rule = {"id": "r3", "status": "pending", "t": now - 8 * 86400}
        kept = {str(i["id"]): i["status"] for i in candidates.prune([old, fresh, rule], now)}
        self.assertEqual(kept, {"r1": "expired", "r2": "pending", "r3": "pending"})
        cid = self.stage_one()
        queues.update(self.cfg(), queues.RULES, lambda q: queues.mark(q, "rejected"))
        self.assertIn("already staged", self.decide()[1])
        self.assertEqual(self.statuses(), {cid: "rejected"})

    def test_a_note_refused_for_the_cap_is_staged_with_a_segment_anchor(self) -> None:
        self.typed()
        with mock.patch("juno.adapters.gate.run_limit", return_value=0):
            code, out = self.verb("note", "A finding about the nightly export that matters")
        self.assertEqual(code, 2, out)
        (item,) = self.items()
        self.assertEqual(
            (item["verb"], item["reason_kind"], item["anchor"]), ("note", CAP, f"segment {SID[:8]}")
        )
        self.assertIn("written automatically", out)


class Busy(Case):
    def test_a_busy_vault_stages_the_note_and_the_next_start_writes_it(self) -> None:
        from juno.adapters import fs

        real = fs.locked

        def held(path: str, seconds: float = 1.0) -> Any:
            if path.endswith("vault.lock"):
                raise TimeoutError
            return real(path, seconds)

        self.typed()
        with mock.patch.object(fs, "locked", held):
            code, out = self.verb("note", "A finding about the nightly export that matters")
        self.assertEqual(code, 2, out)
        self.assertIn("vault is busy", out)
        (item,) = self.items()
        self.assertEqual(item["reason_kind"], "busy")
        self.start()
        (row,) = self.writes()
        self.assertEqual((row["actor"], row["verb"]), ("auto", "note"))
        self.assertEqual(self.statuses(), {item["id"]: "accepted"})


class Doctor(Case):
    def test_doctor_reports_the_count_and_the_age_of_the_oldest_item(self) -> None:
        from juno.core import doctor_vault as dv

        old = {"id": "r1", "kind": "staged", "t": 1000.0}
        (row,) = dv.staged_checks([old, {**old, "t": 90000.0}], 1000.0 + 3 * 86400)
        self.assertEqual(row[:2], ("INFO", "staged"))
        self.assertIn("2 refused writes staged, oldest 3 days", row[2])
        self.assertEqual(dv.staged_checks([], 0.0), [])


class Nudge(Case):
    def test_ac10_startup_shows_the_block_and_compact_does_not(self) -> None:
        cid = self.stage_one()
        text = self.start("startup")
        self.assertIn("Juno staged writes (1 pending", text)
        for part in (cid, "decision", "t1", "refused: evidence"):
            self.assertIn(part, text)
        self.assertNotIn("Juno rule candidates", text)
        self.assertNotIn("Juno staged writes", self.start("compact"))

    def test_only_evidence_refused_or_failed_items_are_offered(self) -> None:
        cap = {
            "id": "r2",
            "kind": "staged",
            "verb": "note",
            "reason_kind": CAP,
            "status": "pending",
        }
        failed = {**cap, "id": "r3", "auto_failed": True}
        ev = {**cap, "id": "r4", "reason_kind": EVIDENCE}
        text = staged.nudge([cap, failed, ev])
        self.assertNotIn("r2", text)
        self.assertIn("r3", text)
        self.assertIn("r4", text)
        self.assertLessEqual(len(text), staged.NUDGE_CHARS)


class Accept(Case):
    def test_ac11_an_accepted_item_is_written_with_the_choosing_prompt_as_evidence(self) -> None:
        cid = self.stage_one()
        code, out = self.verb("rule", "accept", cid)
        self.assertEqual(code, 2)
        self.assertIn("did not choose", out)
        self.assertEqual(self.writes(), [])
        self.typed(f"yes, write {cid} please", "pid9")
        code, out = self.verb("rule", "accept", cid)
        self.assertEqual(code, 0, out)
        self.assertRegex(self.find("t1"), rf"{re.escape(TEXT)} \(user pid9, \d{{4}}-\d\d-\d\d\)")
        (row,) = self.writes()
        self.assertTrue(row["evidence"].startswith(f"staged {cid}"))
        self.assertEqual(self.statuses(), {cid: "accepted"})

    def test_ac12_a_staged_evidence_string_is_not_accepted_from_an_argument(self) -> None:
        self.typed("staged r1a2b3c: user pid1 and enough words to count")
        text = "staged r1a2b3c: user pid1 and enough words to count"
        with self.assertRaises(Refused):
            gate.anchor(self.cfg(), ledgerio.fold(self.cfg(), SID), text, user_only=True)
        self.assertEqual(self.decide(evidence=text)[0], 2)
        self.assertEqual(self.writes(), [])

    def test_ac12_only_staging_calls_staged_evidence(self) -> None:
        callers = []
        for base, _, names in os.walk(os.path.join(REPO, "juno")):
            for name in names:
                path = os.path.join(base, name)
                if name.endswith(".py"):
                    with open(path, encoding="utf-8") as handle:
                        if re.search(r"\bstaged_evidence\(", handle.read()):
                            callers.append(os.path.relpath(path, REPO))
        self.assertEqual(sorted(callers), ["juno/adapters/gate.py", "juno/adapters/staging.py"])

    def test_ac13_a_replay_over_the_run_cap_stays_pending_and_a_shape_refusal_fails(self) -> None:
        self.typed("yes write r111111 and r222222 please", "pid9")
        self.seed()
        self.seed(id="r222222", fields={"topic": "t2", "text": "ab"})
        with mock.patch("juno.adapters.gate.run_limit", return_value=0):
            code, out = self.verb("rule", "accept", "r111111", "r222222")
        self.assertEqual(code, 2, out)
        got = {i["id"]: i for i in self.items()}
        self.assertEqual(
            (got["r111111"]["status"], got["r111111"]["reason_kind"]), ("pending", CAP)
        )
        self.assertEqual((got["r222222"]["status"]), "failed")
        self.assertEqual(self.writes(), [])

    def test_a_rejected_item_is_marked_rejected(self) -> None:
        cid = self.stage_one()
        self.assertEqual(self.verb("rule", "reject", cid)[0], 0)
        self.assertEqual(self.statuses(), {cid: "rejected"})


class Auto(Case):
    def test_a_cap_refused_item_is_written_by_the_next_startup_and_undone_by_its_run(self) -> None:
        self.typed(WORDS)
        with mock.patch("juno.adapters.gate.run_limit", return_value=0):
            code, out = self.decide(evidence=WORDS)
        self.assertEqual(code, 2, out)
        (item,) = self.items()
        self.assertEqual(item["reason_kind"], CAP)
        text = self.start()
        (row,) = self.writes()
        self.assertEqual(
            (row["actor"], row["auto_kind"], row["candidate"]), ("auto", "staged", item["id"])
        )
        self.assertEqual(row["evidence"], f"auto:staged:{item['id']}")
        self.assertRegex(row["run"], r"^auto-[0-9a-f]{8}$")
        self.assertIn(f"juno undo --run {row['run']}", text)
        self.assertNotIn("Juno staged writes", text)
        self.assertEqual(self.statuses(), {item["id"]: "accepted"})
        self.assertRegex(self.find("t1"), rf"{re.escape(TEXT)} \(user pid1, ")
        self.assertEqual(self.verb("undo", "--run", row["run"])[0], 0)
        self.assertNotIn(TEXT, self.find("t1"))

    def test_an_evidence_refused_item_is_never_settled_automatically(self) -> None:
        self.stage_one()
        text = self.start()
        self.assertEqual(self.writes(), [])
        self.assertIn("Juno staged writes", text)

    def test_the_kind_can_be_switched_off(self) -> None:
        self.typed(WORDS)
        with mock.patch("juno.adapters.gate.run_limit", return_value=0):
            self.decide(evidence=WORDS)
        self.set_config('[autonomy]\nkinds = ["triggers"]')
        self.start()
        self.assertEqual(self.writes(), [])
        self.assertEqual(list(self.statuses().values()), ["pending"])

    def test_a_replay_that_fails_a_shape_check_is_marked_failed_and_writes_nothing(self) -> None:
        self.typed()
        self.seed(reason_kind=CAP, fields={"topic": "t1", "text": "ab"})
        self.start()
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.statuses(), {"r111111": "failed"})
