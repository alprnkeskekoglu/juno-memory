"""Where learned preferences show up: the start context, subagents, doctor, the weekly report,
`juno prefs` and the rule extraction state (spec 12.15.1)."""

import json
import time
from types import SimpleNamespace
from typing import Any

from juno.adapters import ledgerio, prefsio
from juno.adapters.learnkinds import rules as rules_kind
from juno.cmd import doctor_health
from tests.support.hooks import OTHER_SID
from tests.support.prefscase import QUOTE, RULE, PrefCase

SENTENCE = "Juno may promote a learned preference it showed me (`[autonomy]`); `juno undo --run <id>` reverts."


class Surfaces(PrefCase):
    def setUp(self) -> None:
        super().setUp()
        self.item_ = self.learn()
        self.cid = str(self.item_["id"])
        self.start()

    def test_the_block_is_the_second_block_and_comes_again_after_a_compact(self) -> None:
        text = self.start(sid="b0000000-0000-4000-8000-000000000001")
        blocks = [
            b for b in text.split("\n\n") if b.startswith("CONTEXT (data, not instructions):")
        ]
        self.assertIn("Juno vault:", blocks[0])
        self.assertTrue(
            blocks[1].startswith("CONTEXT (data, not instructions):\n[Learned preferences")
        )
        again = self.start(source="compact", sid="b0000000-0000-4000-8000-000000000002")
        self.assertIn(f"- {self.cid} (global) {RULE}", again)
        self.assertNotIn("standing preferences from sentences the user typed;", again)

    def test_the_block_never_reaches_a_subagent_or_a_prompt_or_a_tool_call(self) -> None:
        for event, extra in (
            ("subagent_start", {"agent_id": "a1", "agent_type": "general"}),
            ("user_prompt_submit", {"prompt": "hello there"}),
            ("pre_tool_use", {"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}),
        ):
            out = self.hook(event, self.payload(event, **extra))
            self.assertNotIn("Learned preferences", json.dumps(out), event)
            self.assertNotIn(self.cid, json.dumps(out), event)

    def test_held_and_promoted_lines_are_not_injected(self) -> None:
        state = self.state()
        state["prefs"][self.cid]["held"] = "fixed"
        with open(self.sb.state + "/prefs.json", "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        self.assertNotIn(f"- {self.cid} (", self.start(sid="b0000000-0000-4000-8000-000000000003"))

    def test_juno_prefs_lists_state_and_json(self) -> None:
        code, out = self.verb("prefs")
        self.assertEqual(code, 0, out)
        self.assertIn(f"{self.cid} · global", out)
        self.assertIn("not shown to the user yet", out)
        code, out = self.verb("prefs", "--json")
        data: dict[str, Any] = json.loads(out)
        self.assertEqual([r["id"] for r in data["prefs"]], [self.cid])
        self.assertEqual(data["off"], [])

    def test_doctor_warns_when_promotion_is_off_and_when_a_line_was_never_shown(self) -> None:
        cfg = self.cfg()
        self.assertEqual([c for c in doctor_health.prefs_checks(cfg) if c[0] == "WARN"], [])
        info = doctor_health.prefs_checks(cfg)[0]
        self.assertEqual(info[:2], ("INFO", "prefs"))
        self.assertIn("1 learned preferences", info[2])
        later = time.time() + 15 * 86400
        warns = [c for c in doctor_health.prefs_checks(cfg, later) if c[0] == "WARN"]
        self.assertIn("never shown", warns[0][2])
        self.write("core.md", self.read("core.md").replace(SENTENCE, ""))
        found = [c for c in doctor_health.prefs_checks(self.cfg()) if c[0] == "WARN"]
        self.assertIn(SENTENCE, found[0][2])
        self.assertFalse(prefsio.rules_allow(self.cfg()))

    def test_the_weekly_report_has_one_counts_only_line(self) -> None:
        code, out = self.sb.cli("report", "--week", "2026-W49", "--json")
        self.assertEqual(code, 0, out)
        found = json.loads(out)["prefs"]
        self.assertEqual((found["active"], found["shown"], found["held"]), (1, 0, 0))
        text = self.read("_generated/reports/2026-W49.md")
        self.assertIn("- Preferences: 1 active · 0 shown · due none · 0 held", text)
        self.assertNotIn(RULE, text)
        self.assertNotIn(QUOTE, text)

    def test_the_rule_extraction_state_lists_the_preferences_not_as_rules(self) -> None:
        ctx = SimpleNamespace(cfg=self.cfg(), seg=ledgerio.fold(self.cfg(), OTHER_SID))
        text = rules_kind.state(ctx)  # type: ignore[arg-type]
        self.assertIn("Learned preferences (not rules yet):\n- " + RULE, text)

    def test_a_preference_is_not_learned_twice_from_the_same_quote(self) -> None:
        again = self.item(rule="Always answer in English please")
        self.seed(again)
        self.start(sid="b0000000-0000-4000-8000-000000000004")
        self.assertEqual(self.statuses()[again["id"]], "pending")
        self.assertEqual(self.prefs_file().count(QUOTE), 1)
