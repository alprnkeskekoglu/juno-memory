"""The steps of `itemgate` measure and mark; one that fails changes no hook output (#127, #129).
Also the recall block, which both sides of a withholding arm get."""

import os
import unittest
from typing import Any
from unittest import mock

from juno.adapters import armseg, guardio, index, itemgate, store, topicsio
from juno.core import guards
from tests.support.guardcase import WRONG, GuardCase, activate
from tests.support.guardcase import pitfall as guarded
from tests.support.hooks import OTHER_SID, SID
from tests.test_effect_arms import Withheld
from tests.test_pitfall_errors import GLOB, FailureCase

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


def errors(state: str) -> list[str]:
    return store.read_text(os.path.join(state, "hook-errors.log")).splitlines()


class FailedCall(FailureCase):
    def test_a_failing_step_leaves_the_pitfall_of_a_failed_call(self) -> None:
        self.pitfalls(GLOB)
        plain = self.fail_call()
        self.assertIn("quote a glob", plain)
        for number, step in enumerate(("screen", "marks", "note_shown"), 1):
            with mock.patch.object(itemgate, step, side_effect=KeyError("x")):
                self.assertEqual(self.fail_call(session_id=f"{number}{SID[1:]}"), plain, step)
            self.assertIn(f"itemgate.{step} KeyError", errors(self.sb.state)[-1])
        self.assertEqual(len(errors(self.sb.state)), 3)


class Reminder(GuardCase):
    def test_a_failing_note_leaves_the_reminder_of_a_guard(self) -> None:
        self.pitfalls(guarded())
        activate(self.cfg())
        for number in range(guards.DENIALS):
            self.assertTrue(self.denied(f"{WRONG}/{number}"))
        plain = guardio.check(self.cfg(), self.payload_for(f"{WRONG}/a")).context
        self.assertTrue(plain)
        with mock.patch.object(itemgate, "note_shown", side_effect=KeyError("x")):
            found = guardio.check(self.cfg(), self.payload_for(f"{WRONG}/b"))
        self.assertEqual((found.denied, found.context), ("", plain))


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Only the cases of this module, not the ones its base classes bring."""
    cases = (Open, FailedCall, Reminder)
    return unittest.TestSuite(c(n) for c in cases for n in vars(c) if n.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
