"""One session-key policy for state files and one 8-hex seg8 for cards (upstream
avenoxai/avenoxbeyin#1415)."""

import os
import unittest

from juno import config
from juno.adapters import agentcalls, cardjob, checks, ledgerio, topicsio
from juno.core import cardsettle, privacy, sessionkey, status
from tests.support.hooks import SID, HookCase
from tests.test_card_settle import QUOTE, stub
from tests.test_writegate_cli import Base

BAD = ("local:" + "ab.cd/ef+" * 11)[:100]  # ':' '.' '/' '+' are outside [A-Za-z0-9_-]
LONG_A = "local-" + "a" * 94  # all safe, 100 chars, same first 8 characters as LONG_B
LONG_B = "local-" + "b" * 94


class Keys(unittest.TestCase):
    def test_uuid_and_job_ids_are_unchanged(self) -> None:
        for sid in (SID, "job-stale-weekly-20261216", "s1"):
            self.assertEqual(sessionkey.key(sid), sid)
        self.assertEqual(sessionkey.seg8(SID), SID[:8])

    def test_odd_ids_get_a_stable_safe_idempotent_key(self) -> None:
        for sid in (BAD, LONG_A, "x" * 65, "../../etc/x", "a b"):
            found = sessionkey.key(sid)
            assert found is not None
            self.assertRegex(found, r"^[A-Za-z0-9_-]{1,64}$")
            self.assertEqual(sessionkey.key(found), found)
            self.assertEqual(sessionkey.key(sid), found)
            self.assertEqual(sessionkey.seg8(found), sessionkey.seg8(sid))
        self.assertNotEqual(sessionkey.key("../a"), sessionkey.key("../b"))
        for missing in (None, "", 5):
            self.assertIsNone(sessionkey.key(missing))

    def test_seg8_is_always_eight_lowercase_hex(self) -> None:
        for sid in (SID, BAD, LONG_A, "s1", "job-x", "ABCDEF12-0000-4000-8000-000000000000"):
            seg8 = sessionkey.seg8(sid)
            self.assertTrue(cardsettle.SEG8_RE.match(seg8), seg8)
            self.assertIsNone(privacy.scan(f"src: user 1 · segment {seg8}"))
        self.assertNotEqual(sessionkey.seg8(LONG_A), sessionkey.seg8(LONG_B))

    def test_every_state_path_uses_the_key(self) -> None:
        key = sessionkey.key(BAD)
        self.assertEqual(
            os.path.basename(status.session_status_path("/s", BAD) or ""), f"{key}.json"
        )
        self.assertIsNone(status.session_status_path("/s", ""))


class StateFiles(HookCase):
    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def test_hooks_keep_a_ledger_for_an_odd_id(self) -> None:
        payload = self.payload("UserPromptSubmit", session_id=BAD, prompt="note the token check")
        self.hook("user_prompt_submit", payload)
        cfg = self.cfg()
        self.assertTrue(ledgerio.exists(cfg, BAD))
        self.assertEqual(ledgerio.ledger_ids(cfg), [sessionkey.key(BAD)])
        self.assertEqual(ledgerio.fold(cfg, ledgerio.ledger_ids(cfg)[0]).turns, 1)
        self.assertEqual(ledgerio.fold(cfg, BAD).seg8, sessionkey.seg8(BAD))
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=BAD)
        self.assertIsNone(checks.write_refusal(cfg, env))
        found = cardjob.job_paths(cfg, BAD)
        assert found is not None
        self.assertEqual(os.path.dirname(found[0]), cardjob.cards_dir(cfg))
        marker = topicsio.marker(cfg, BAD, None, "topic-x")
        self.assertTrue(marker and os.path.basename(marker).startswith(f"{sessionkey.key(BAD)}."))

    def test_agent_call_marker_of_an_odd_id_blocks_its_writes(self) -> None:
        cfg = self.cfg()
        payload = {
            "session_id": BAD,
            "agent_id": "agent123",
            "tool_use_id": "toolu_1",
            "tool_name": "Bash",
            "tool_input": {"command": "true"},
        }
        self.assertTrue(agentcalls.mark(cfg, payload))
        self.assertTrue(agentcalls.active(cfg, BAD))
        self.assertFalse(agentcalls.active(cfg, BAD[:-1] + "x"))
        agentcalls.clear(cfg, payload)
        self.assertFalse(agentcalls.active(cfg, BAD))

    def test_session_start_without_an_id_logs_one_hook_error(self) -> None:
        payload = self.payload("SessionStart", source="startup")
        del payload["session_id"]
        self.hook("session_start", payload)
        lines = [x for x in self.errors().splitlines() if "no usable session_id" in x]
        self.assertEqual(len(lines), 1)
        self.hook("session_start", self.payload("SessionStart", source="startup"))
        self.assertEqual(self.errors().count("no usable session_id"), 1)


class Cards(Base):
    LINES = ("Did the export work.", "Next is the deploy.")

    def card_as(self, sid: str, label: str) -> None:
        self.prompt("work on the export for the app", "pid00009", sid)
        ledgerio.append(self.cfg, sid, {"ev": "tool", "name": "Bash", "repos": [["app", None]]})
        code, out = self.juno(
            "card", "--label", label, "--learned", "none", *self.LINES,
            env={"CLAUDE_CODE_SESSION_ID": sid},
        )  # fmt: skip
        self.assertEqual(code, 0, out)

    def test_two_long_ids_with_one_prefix_keep_two_cards(self) -> None:
        self.card_as(LONG_A, "first")
        self.card_as(LONG_B, "second")
        text = self.get("handoffs/app.md")
        for sid, label in ((LONG_A, "first"), (LONG_B, "second")):
            self.assertIn(f"· {label} · {sessionkey.seg8(sid)}\n", text)
        self.assertNotIn(LONG_A[:8], text)

    def test_an_odd_id_writes_its_card(self) -> None:
        self.card_as(BAD, "odd")
        self.assertIn(f"· odd · {sessionkey.seg8(BAD)}\n", self.get("handoffs/app.md"))

    def test_segment_settles_the_stub_of_an_odd_id(self) -> None:
        seg8 = sessionkey.seg8(BAD)
        self.prompt("an older session typed this", "pidold01", BAD)
        self.put("handoffs/app.md", "# Handoffs · app\n\n" + stub(seg=seg8))
        self.ok("card", "dismiss", seg8, "--evidence", QUOTE)
        self.assertNotIn(seg8, self.get("handoffs/app.md"))


if __name__ == "__main__":
    unittest.main()
