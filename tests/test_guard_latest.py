"""Consent through the hooks (#119, #133): what the ledger keeps of a prompt and of a question is
enough to tell whether the user's latest word accepts the guard."""

import unittest
from typing import Any

from juno.adapters import guardio, ledgerio
from tests.support.guardcase import GuardCase
from tests.test_guard_replay import ReplayCase


class Latest(ReplayCase, GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.log(*self.failed(6))
        self.guard_id = self.name.removeprefix("pitfall-")
        self.yes, self.no = (
            f"{self.guard_id} \u00b7 Accept the guard",
            f"{self.guard_id} \u00b7 Not now",
        )
        self.count = 0

    def types(self, text: str) -> None:
        self.count += 1
        pid = f"typed-{self.count:04d}"
        self.hook(
            "user_prompt_submit", self.payload("UserPromptSubmit", prompt=text, prompt_id=pid)
        )

    def asks(self, answers: dict[str, str], notes: dict[str, str] | None = None) -> None:
        self.count += 1
        labels = {
            "Enable?": [self.yes, self.no],
            "Push too?": ["Yes", "No, skip it"],
            f"Keep {self.name}?": ["Yes", "No"],
        }
        asked = [
            {"question": q, "options": [{"label": x} for x in labels[q]], "multiSelect": True}
            for q in answers
        ]
        call: dict[str, Any] = {
            "tool_name": "AskUserQuestion", "tool_use_id": f"toolu_{self.count:04d}",
            "tool_input": {"questions": asked},
        }  # fmt: skip
        said = {q: {"notes": note} for q, note in (notes or {}).items()}
        self.hook("pre_tool_use", self.payload("PreToolUse", **call))
        response = {"answers": answers, "annotations": said}
        self.hook("post_tool_use", self.payload("PostToolUse", tool_response=response, **call))

    def accepted(self) -> bool:
        code, _ = self.juno("guard", "accept", self.name)
        if not code:
            self.assertEqual(self.juno("guard", "off", self.name)[0], 0)
        return code == 0

    def test_the_offered_option(self) -> None:
        self.asks({"Enable?": self.yes})
        self.assertTrue(self.accepted())
        self.assertFalse(self.accepted())  # those words served, and `off` came after them
        self.asks({"Enable?": self.no})
        self.assertFalse(self.accepted())

    def test_a_note(self) -> None:
        for note, stays in (("thanks", True), ("after you ran the tests", False)):
            self.asks({"Enable?": self.yes}, {"Enable?": note})
            self.assertEqual(self.accepted(), stays, note)
        self.asks({"Enable?": self.yes}, {"Enable?": "ok\n```\nonly when it is quiet\n```"})
        self.assertFalse(self.accepted())

    def test_an_answer_that_is_only_a_paste(self) -> None:
        self.types(f"accept {self.guard_id}")
        self.asks({"Push too?": "[Pasted text #1 +3 lines]"})
        self.assertTrue(self.accepted())
        self.types(f"accept {self.guard_id}")
        self.asks({"Enable?": "[Pasted text #1 +3 lines]"})
        self.assertFalse(self.accepted())

    def test_two_options_of_one_question(self) -> None:
        for both in (f"{self.yes}, {self.no}", f"{self.no}, {self.yes}"):
            self.asks({"Enable?": both})
            self.assertFalse(self.accepted(), both)
        self.asks({"Enable?": f"I am unsure about, {self.yes}, tell me more"})
        self.assertFalse(self.accepted())

    def test_another_question(self) -> None:
        self.asks({"Enable?": self.yes, "Push too?": "No, skip it"})
        self.assertTrue(self.accepted())
        self.asks({"Enable?": self.yes})
        self.asks({"Push too?": "No, skip it"})
        self.assertTrue(self.accepted())
        self.asks({"Enable?": self.yes})
        self.asks({f"Keep {self.name}?": "No"})
        self.assertFalse(self.accepted())

    def test_a_prompt_with_a_paste(self) -> None:
        self.types(f"accept {self.guard_id}")
        self.assertTrue(self.accepted())
        for more in (
            "```\nonly if the tests pass\n```", "[Pasted text #1 +3 lines]", "ERROR: not this one",
            "<pasted_content id=1>no</pasted_content>",
        ):  # fmt: skip
            self.types(f"accept {self.guard_id}\n{more}")
            self.assertFalse(self.accepted(), more)

    def test_a_command_typed_since(self) -> None:
        self.types(f"accept {self.guard_id}")
        self.types("/compact")
        self.assertFalse(self.accepted())
        self.types(f"accept {self.guard_id}")
        self.types("<command-name>/deploy</command-name>")
        self.assertFalse(self.accepted())
        self.types(f"accept {self.guard_id}")
        self.types("<task-notification>done</task-notification>")  # nobody typed it
        self.assertTrue(self.accepted())

    def test_off_counts_for_a_guard_that_was_never_active(self) -> None:
        self.types(f"accept {self.guard_id}")
        self.assertEqual(self.juno("guard", "off", self.name)[0], 0)
        self.assertFalse(self.accepted())
        self.assertEqual(guardio.load(self.cfg)[self.name]["status"], "off")

    def test_what_is_stored_of_a_question_is_short_and_without_secrets(self) -> None:
        call: dict[str, Any] = {"tool_name": "AskUserQuestion", "tool_use_id": "toolu_x"}
        text = "x" * 9000 + "?"
        options = [{"label": "ghp_" + "a1B2" * 9}, {"label": "two\nlines"}]
        call["tool_input"] = {"questions": [{"question": text, "options": options}]}
        self.hook("pre_tool_use", self.payload("PreToolUse", **call))
        response = {"answers": {text: "two\nlines"}}
        self.hook("post_tool_use", self.payload("PostToolUse", tool_response=response, **call))
        stored, cut, _ = ledgerio.fold(self.cfg, self.sid).asked["toolu_x", 0]
        self.assertLess(len(stored), 2000)
        self.assertNotIn("ghp_", stored)
        self.assertIn("\ntwo lines\n", stored)
        self.assertFalse(cut)


del ReplayCase, GuardCase

if __name__ == "__main__":
    unittest.main()
