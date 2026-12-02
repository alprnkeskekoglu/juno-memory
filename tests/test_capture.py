import json
import os
import time
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import cardjob, gate, ledgerio
from juno.cmd import doctor_health
from juno.core import ledger
from juno.core.ledger import Segment
from tests.support.cardcase import SEG8, CardCase, card
from tests.support.hooks import SID


def seg(**rules: Any) -> Segment:
    return Segment(SID, ledger.Rules(**rules))


def typed(s: Segment, *texts: str, **extra: Any) -> None:
    for i, text in enumerate(texts):
        s.apply({"ev": "prompt", "pid": f"p{i}", "text": text, **extra})


def tools(s: Segment, count: int) -> None:
    for _ in range(count):
        s.apply({"ev": "tool", "name": "Read"})


def short(s: Segment) -> Segment:
    typed(s, "first", "second")
    tools(s, 3)
    assert not s.worked
    return s


class Signals(unittest.TestCase):
    def test_a_user_verb_write_makes_a_short_segment_meaningful(self) -> None:
        s = short(seg())
        self.assertFalse(s.meaningful)
        s.apply({"ev": "vault_write", "id": "w1", "verb": "decision", "file": "decisions/x.md"})
        self.assertEqual((s.meaningful, s.meaningful_by, s.dirty), (True, "write", True))

    def test_engine_card_and_undo_writes_do_not_count(self) -> None:
        s = short(seg())
        s.apply({"ev": "vault_write", "verb": "profiles", "file": "p.md", "engine": True})
        s.apply({"ev": "vault_write", "verb": "card", "file": "h.md", "card": "h.md"})
        s.apply({"ev": "vault_write", "verb": "undo", "file": "p.md"})
        self.assertEqual((s.meaningful, s.meaningful_by), (False, None))

    def test_records_without_the_engine_field_still_fold(self) -> None:
        s = short(seg())
        s.apply({"ev": "vault_write", "id": "w0", "verb": "note", "file": "n.md"})
        self.assertEqual(s.writes, 1)

    def test_a_decision_cue_in_a_typed_prompt_counts(self) -> None:
        s = seg()
        typed(s, "ok", "from now on use uv")
        s.apply({"ev": "prompt", "pid": "p2", "text": "from now on use uv", "cue": True})
        tools(s, 3)
        self.assertEqual((s.meaningful, s.meaningful_by), (True, "cue"))

    def test_a_synthetic_prompt_with_the_cue_does_not_count(self) -> None:
        s = short(seg())
        s.apply(
            {
                "ev": "prompt",
                "pid": "sy",
                "text": "<task-notification>from now on</task-notification>",
                "cue": True,
            }
        )
        self.assertFalse(s.meaningful)

    def test_removing_a_signal_from_the_list_turns_it_off(self) -> None:
        s = short(seg(signals=("write", "rule", "staged")))
        s.apply({"ev": "prompt", "pid": "p9", "text": "from now on", "cue": True})
        self.assertFalse(s.meaningful)
        self.assertEqual(s.signals_seen(), ["cue"])

    def test_rule_added_and_staged_count(self) -> None:
        for event, name in (("rule_added", "rule"), ("staged", "staged")):
            with self.subTest(event):
                s = short(seg())
                s.apply({"ev": event, "id": "x"})
                self.assertEqual((s.meaningful, s.meaningful_by), (True, name))

    def test_no_typed_turn_is_never_made_meaningful(self) -> None:
        s = seg()
        for event in ("rule_added", "staged", "vault_write"):
            s.apply({"ev": event, "verb": "decision"})
        tools(s, 3)
        self.assertEqual((s.meaningful, s.signals_seen()), (False, []))

    def test_work_alone_has_no_meaningful_by(self) -> None:
        s = seg()
        s.apply({"ev": "tool", "edits": [["r", None]]})
        s.apply({"ev": "staged"})
        typed(s, "x")
        self.assertEqual((s.meaningful, s.meaningful_by), (True, None))

    def test_config_filters_unknown_signals(self) -> None:
        cfg = config.load({"JUNO_CONFIG": "/nonexistent"})
        self.assertEqual(ledgerio.rules_from(cfg).signals, ledger.SIGNALS)
        cfg.values["thresholds"]["meaningful_signals"] = ["cue", "bogus"]
        self.assertEqual(ledgerio.rules_from(cfg).signals, ("cue",))


class Wiring(CardCase):
    def end(self, **extra: object) -> None:
        self.hook("session_end", self.payload("SessionEnd", reason="other", **extra))

    def short_session(self) -> None:
        self.prompt("ok")
        self.prompt("from now on we use uv for scripts")
        for _ in range(3):
            self.hook(
                "post_tool_use",
                self.payload(
                    "PostToolUse",
                    tool_name="Read",
                    tool_input={"file_path": "/x"},
                    tool_response={},
                ),
            )

    def test_user_prompt_stores_the_cue_only_on_a_match(self) -> None:
        self.short_session()
        flags = [r.get("cue") for r in self.ledger() if r["ev"] == "prompt"]
        self.assertEqual(flags, [None, True])

    def test_the_end_record_and_log_row_name_the_signal(self) -> None:
        self.short_session()
        with mock.patch.object(cardjob, "spawn"):
            self.end()
        end = [r for r in self.ledger() if r["ev"] == "end"][-1]
        self.assertEqual((end["skip"], end["meaningful_by"]), (None, "cue"))
        row = cardjob.read_decisions(self.cfg())[-1]
        self.assertEqual((row["decision"], row["meaningful_by"]), ("launched", "cue"))

    def test_the_gate_flags_engine_writes_in_the_ledger(self) -> None:
        cfg = self.cfg()
        s = self.seg()
        gate.commit(cfg, s, "profiles", "profiles/a.md", "a\n", "e", engine=True)
        gate.commit(cfg, s, "note", "notes/b.md", "b\n", "e")
        writes = [r for r in self.ledger() if r["ev"] == "vault_write"]
        self.assertEqual([r.get("engine") for r in writes], [True, None])

    def test_doctor_counts_segments_only_a_signal_would_turn_meaningful(self) -> None:
        self.assertEqual(doctor_health.signal_checks(self.cfg()), [])
        self.short_session()
        out = doctor_health.signal_checks(self.cfg())
        self.assertEqual(len(out), 1)
        self.assertIn("cue 1", out[0][2])
        self.assertNotIn("(off)", out[0][2])
        self.set_config('[thresholds]\nmeaningful_signals = ["write"]\n')
        self.assertIn("cue 1 (off)", doctor_health.signal_checks(self.cfg())[0][2])

    def test_doctor_is_silent_for_segments_that_work_makes_meaningful(self) -> None:
        self.dirty()
        self.assertEqual(doctor_health.signal_checks(self.cfg()), [])


class PreCompact(CardCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_config('[handoff]\nprecompact = "run"\n')
        self.spawn = mock.patch.object(cardjob, "spawn").start()
        self.addCleanup(mock.patch.stopall)
        self.path = os.path.join(self.sb.root, "claude-projects", "p", SID + ".jsonl")
        os.makedirs(os.path.dirname(self.path))
        self.transcript([])

    def transcript(self, entries: list[dict[str, Any]], mode: str = "w") -> int:
        with open(self.path, mode, encoding="utf-8") as handle:
            handle.write("".join(json.dumps(e) + "\n" for e in entries))
        return os.path.getsize(self.path)

    def compact(self, **extra: Any) -> dict[str, Any] | None:
        fields: dict[str, Any] = {"transcript_path": self.path, "trigger": "auto"}
        return self.hook("pre_compact", self.payload("PreCompact", **fields, **extra))

    def end(self) -> None:
        self.hook("session_end", self.payload("SessionEnd", reason="other"))

    def decisions(self) -> list[tuple[str, str, str]]:
        return [
            (r["source"], r["decision"], r["reason"]) for r in cardjob.read_decisions(self.cfg())
        ]

    def records(self, ev: str) -> list[dict[str, Any]]:
        return [r for r in self.ledger() if r["ev"] == ev]

    def test_a_meaningful_dirty_segment_gets_one_compact_card_job(self) -> None:
        self.dirty()
        size = os.path.getsize(self.path)
        self.assertIsNone(self.compact())
        self.spawn.assert_called_once()
        (rec,) = self.records("compact")
        self.assertEqual((rec["trigger"], rec["offset"]), ("auto", size))
        self.assertEqual(self.records("end"), [])
        self.assertEqual(cardjob.read_job(self.cfg(), SID)["reason"], "compact")
        self.assertEqual(self.decisions(), [("compact", "launched", "auto")])

    def test_it_returns_nothing_on_stdout(self) -> None:
        proc = self.hook_sub("pre_compact", self.payload("PreCompact", trigger="manual"))
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))

    def test_skips_are_logged_with_the_compact_source(self) -> None:
        cases = {
            "subagent": lambda: self.compact(agent_id="a1"),
            "not meaningful": lambda: self.compact(),
        }
        for reason, run in cases.items():
            with self.subTest(reason):
                run()
                self.spawn.assert_not_called()
                self.assertEqual(self.decisions()[-1], ("compact", "skipped", reason))
        self.dirty()
        for reason, mark in (("nosave", None), ("private", {"ev": "private", "why": "x"})):
            with self.subTest(reason):
                if mark:
                    ledgerio.append(self.cfg(), SID, mark)
                else:
                    self.prompt("[nosave] keep this out")
                self.compact()
                self.spawn.assert_not_called()
                self.assertEqual(self.decisions()[-1], ("compact", "skipped", reason))
        self.assertEqual(self.records("end"), [])

    def test_the_deadline_and_a_missing_transcript_skip(self) -> None:
        self.dirty()
        cfg = self.cfg()
        payload = self.payload("PreCompact", transcript_path=self.path, trigger="auto")
        self.assertEqual(
            cardjob.on_compact(cfg, payload, started=time.monotonic() - 1.5), "deadline"
        )
        self.assertEqual(
            cardjob.on_compact(cfg, self.payload("PreCompact"), started=time.monotonic()),
            "no transcript",
        )
        self.spawn.assert_not_called()
        self.assertEqual(self.records("compact")[-1]["trigger"], "unknown")
        self.assertNotIn("offset", self.records("compact")[-1])

    def test_mode_off_records_the_compact_record_only(self) -> None:
        with open(self.sb.config, encoding="utf-8") as handle:
            text = handle.read().replace('precompact = "run"', 'precompact = "off"')
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(text)
        self.assertEqual(self.cfg().get_str("handoff", "precompact"), "off")
        self.dirty()
        self.compact()
        self.spawn.assert_not_called()
        self.assertEqual(len(self.records("compact")), 1)
        self.assertEqual(self.decisions(), [])
        self.assertEqual(
            config.load({"JUNO_CONFIG": "/nonexistent"}).get("handoff", "precompact"), "off"
        )

    def test_a_later_session_end_skips_until_work_follows_the_compaction_card(self) -> None:
        self.dirty()
        self.compact()
        self.run_card(card(), reason="compact")
        self.assertEqual(self.records("card")[-1]["reason"], "compact")
        self.spawn.reset_mock()
        self.end()
        self.assertEqual(self.records("end")[-1]["skip"], "card current")
        self.spawn.assert_not_called()
        self.edit()
        self.end()
        self.spawn.assert_called_once()
        self.run_card(card(body="Fixed it; PR opened.\nNext: merge."))
        self.assertEqual(self.handoff().count(f" · {SEG8}\n"), 1)

    def test_two_typed_turns_or_a_boundary_reopen_the_segment(self) -> None:
        self.dirty()
        self.compact()
        self.run_card(card(), reason="compact")
        self.assertFalse(self.seg().dirty)
        self.prompt("one more thing")
        self.assertFalse(self.seg().dirty)
        self.prompt("and another")
        self.assertTrue(self.seg().dirty)
        s = self.seg()
        s.apply({"ev": "card", "path": "handoffs/x.md", "reason": "compact"})
        s.apply({"ev": "tool", "name": "Bash", "boundary": "commit"})
        self.assertTrue(s.dirty)

    def test_the_second_run_digest_reads_only_past_the_recorded_offset(self) -> None:
        def entry(kind: str, **item: Any) -> dict[str, Any]:
            return {"type": kind, "message": {"content": [item]}}

        def work(tag: str) -> list[dict[str, Any]]:
            command = {"command": f"echo {tag}"}
            return [
                entry("assistant", type="tool_use", id=tag, name="Bash", input=command),
                entry("user", type="tool_result", tool_use_id=tag, content=tag),
                entry(
                    "assistant",
                    type="tool_use",
                    id=tag + "e",
                    name="Edit",
                    input={"file_path": f"/{tag}.py"},
                ),
            ]

        before, after = work("early"), work("late")
        self.transcript(before)
        self.dirty()
        self.compact()
        self.run_card(card(), reason="compact", transcript=self.path)
        self.assertIn("echo early", self.calls[-1]["prompt"])
        self.assertIn("/early.py", self.calls[-1]["prompt"])
        self.transcript(after, "a")
        self.edit()
        self.run_card(card(), transcript=self.path)
        prompt = self.calls[-1]["prompt"]
        self.assertIn("echo late", prompt)
        self.assertIn("/late.py", prompt)
        self.assertNotIn("echo early", prompt)
        self.assertNotIn("/early.py", prompt)

    def test_an_offset_past_the_file_reads_the_whole_window(self) -> None:
        from juno.adapters import cardrun

        size = self.transcript([{"type": "user", "message": {"content": "hi"}}])
        self.assertEqual(len(cardrun.transcript_lines(self.path, size + 100)), 1)
        self.assertEqual(cardrun.transcript_lines(self.path, size), [])


if __name__ == "__main__":
    unittest.main()
