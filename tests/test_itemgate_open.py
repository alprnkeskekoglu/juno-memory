"""The steps of `itemgate` measure and mark; one that fails changes no hook output (#127, #129).
Also the recall block, which both sides of a withholding arm get."""

import os
import unittest
from typing import Any
from unittest import mock

from juno.adapters import armseg, index, itemgate, store, topicsio
from tests.support.hooks import OTHER_SID, SID
from tests.test_effect_arms import Withheld

ASK = "remind me what we decided about the push remote"


class Open(Withheld):
    def log(self) -> list[str]:
        text = store.read_text(os.path.join(self.sb.state, "hook-errors.log"))
        return text.splitlines()

    def test_a_failing_step_leaves_the_output_and_one_log_line(self) -> None:
        plain = self.call()
        self.assertIn("Never force push", plain)
        for number, step in enumerate(("screen", "marks", "note_shown"), 1):
            topicsio.reset(self.cfg, SID)
            with mock.patch.object(itemgate, step, side_effect=KeyError("x")):
                self.assertEqual(self.call(), plain, step)
            self.assertEqual(len(self.log()), number, step)
            self.assertIn(f"itemgate.{step} KeyError", self.log()[-1])

    def test_a_failing_step_inside_the_gate_is_caught_too(self) -> None:
        plain = self.call()
        topicsio.reset(self.cfg, SID)
        with mock.patch.object(itemgate, "off_arm", side_effect=ValueError("x")):
            self.assertEqual(self.call(), plain)

    def test_a_failing_step_at_the_session_start_leaves_the_block(self) -> None:
        plain = topicsio.general_block(self.cfg, SID)
        self.assertIn("Read the whole error first", plain)
        for step in ("general", "general_marks"):
            with mock.patch.object(itemgate, step, side_effect=RuntimeError("x")):
                self.assertEqual(topicsio.general_block(self.cfg, SID), plain, step)
        self.assertEqual(len(self.log()), 2)

    def ask(self, sid: str, text: str = ASK) -> str:
        payload = self.payload("UserPromptSubmit", session_id=sid, prompt=text)
        return self.context(self.hook("user_prompt_submit", payload))

    def recalled(self, sid: str, arm: str) -> bool:
        row: dict[str, Any] = armseg.build(self.cfg, sid, 1.0) or {}
        return bool(row["counters"][arm]["recalled"])

    def test_a_recall_answers_on_the_off_side_and_takes_the_session_out(self) -> None:
        self.arm("pitfalls", 0.0)
        self.arm("knowledge", 0.0)
        for sid in (SID, OTHER_SID):
            self.start(session_id=sid)
        index.sync(self.cfg)
        self.assertIn("Push needs a remote", self.ask(SID))
        self.assertTrue(self.recalled(SID, "pitfalls-value"))
        self.ask(OTHER_SID, "please run the tests")
        self.assertFalse(self.recalled(OTHER_SID, "pitfalls-value"))
        self.assertFalse(self.recalled(OTHER_SID, "knowledge-value"))

    def test_a_failing_recall_note_leaves_the_answer(self) -> None:
        self.arm("pitfalls", 0.0)
        self.start()
        index.sync(self.cfg)
        with mock.patch.object(itemgate, "note_recall", side_effect=KeyError("x")):
            self.assertIn("Push needs a remote", self.ask(SID))


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Only the cases of this module: the base class runs in tests/test_effect_arms.py."""
    return unittest.TestSuite(Open(n) for n in vars(Open) if n.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
