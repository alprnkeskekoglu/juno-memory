"""What keeps a guard from standing in the way: its status, its denials and its time (#119)."""

import json
import re
import time
import unittest
from unittest import mock

from juno.adapters import failio, guardio, patternrun
from tests.support.guardcase import PATTERN, TEXT, WRONG, GuardCase, activate, pitfall
from tests.support.hooks import OTHER_SID
from tests.support.write import WriteCase

OTHER = "A lesson about something else entirely"
THIRD = "Yet one more unrelated sentence here"
WIDER = r"--include=\S*\*"


class Status(WriteCase, GuardCase):
    """Whatever can deny is listed as active, and `guard off` with the listed id stops it."""

    def setUp(self) -> None:
        super().setUp()
        self.calls = 0

    def file(self, *lines: str) -> None:
        self.put("pitfalls.md", "# Pitfalls\n\n" + "\n".join(lines) + "\n")

    def denies(self) -> bool:
        self.calls += 1
        return bool(self.denied(f"{WRONG} call{self.calls}", session_id=f"s-{self.calls}"))

    def active(self) -> list[str]:
        out = json.loads(self.juno("guard", "list", "--json")[1])["guards"]
        return [g["id"] for g in out if g["status"] == "active"]

    def holds(self, expected: bool, case: str) -> None:
        listed = self.active()
        self.assertEqual((self.denies(), bool(listed)), (expected, expected), case)
        for name in listed:
            code, out = self.juno("guard", "off", name)
            self.assertEqual(code, 0, out)
            self.assertIn("is off", out)
        self.assertEqual((self.denies(), self.active()), (False, []), case)

    def test_whatever_denies_is_listed_and_can_be_turned_off(self) -> None:
        mine, other = pitfall(), pitfall(OTHER)
        cases: dict[str, tuple[tuple[str, ...], tuple[str, ...], bool]] = {
            "unchanged": ((mine,), (mine,), True),
            "the other one beside it": ((mine, other), (mine, other), True),
            "lost its guard": ((mine, other), (pitfall(guard=""), other), False),
            "deleted": ((mine, other), (other,), False),
            "changed its pattern": ((mine, other), (pitfall(guard=WIDER), other), False),
            "reworded": ((mine,), (pitfall(TEXT + " at all"),), True),
            "reworded, other one beside": (
                (mine, other),
                (pitfall(TEXT + " at all"), other),
                False,
            ),
            "split in two": ((mine,), (pitfall(THIRD), other), False),
            "reworded, others without it": (
                (mine, pitfall(OTHER, "")),
                (pitfall(TEXT + " at all"), pitfall(OTHER, "")),
                True,
            ),
            "the whole file gone": ((mine,), (), False),
        }
        for case, (before, after, expected) in cases.items():
            with self.subTest(case):
                self.file(*before)
                activate(self.cfg)
                self.assertTrue(self.denies())
                self.file(*after)
                self.holds(expected, case)

    def test_a_pattern_that_came_beside_it_later_does_not_inherit(self) -> None:
        self.file(pitfall())
        activate(self.cfg)
        self.prompt("In zsh the unquoted glob failed again just now", "p-000001")
        code, out = self.juno(
            "pitfall", f"--guard={PATTERN}", "--evidence", "In zsh the unquoted glob failed again",
            OTHER,
        )  # fmt: skip
        self.assertEqual(code, 0, out)
        rows = self.get("pitfalls.md").splitlines()
        self.file(*[row for row in rows if OTHER in row])
        self.holds(False, "added later")


class Denials(GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.pitfalls(pitfall())
        self.name = activate(self.cfg())

    def changing(self, count: int, **extra: str) -> list[bool]:
        return [bool(self.denied(f"{WRONG} > out-{time.time_ns()}", **extra)) for _ in range(count)]

    def test_a_command_that_changes_each_time_is_denied_three_times(self) -> None:
        self.assertEqual(self.changing(6), [True] * 3 + [False] * 3)
        self.assertEqual(self.changing(1, agent_id="agent-1"), [True])
        self.assertEqual(self.changing(1, session_id=OTHER_SID), [True])

    def test_after_that_the_lesson_comes_with_the_command_and_is_counted(self) -> None:
        self.changing(3)
        out = self.hook("pre_tool_use", self.payload_for(WRONG))
        self.assertIn(TEXT, self.context(out))
        self.assertIn("already denied 3 times", self.context(out))
        again = self.hook("pre_tool_use", self.payload_for(WRONG))
        self.assertIn(TEXT, self.context(again))
        record = guardio.load(self.cfg())[self.name]
        self.assertEqual((record["denied"], record["resent"], record["passed"]), (3, 0, 2))

    def test_another_guard_still_denies(self) -> None:
        self.changing(3)
        self.pitfalls(pitfall(), pitfall(OTHER, r"grep\s+-r"))
        activate(self.cfg(), OTHER)
        self.assertEqual(self.changing(4), [True] * 3 + [False])


class Shown(WriteCase):
    def test_list_and_measure_name_the_commands_that_ran(self) -> None:
        self.put("pitfalls.md", pitfall(error="no matches found") + "\n")
        name = activate(self.cfg)
        guardio.count(self.cfg, [name], "passed")
        self.assertIn("ran after 3 denials 1", self.juno("guard", "list")[1])
        self.assertIn("ran after 3 denials: 1", self.juno("guard", "measure", name)[1])


class Time(GuardCase):
    """All patterns of one hook call share one limit."""

    def slow(self, pattern: str, text: str, seconds: float = 0.1) -> bool:
        self.now += seconds
        self.asked += 1
        raise patternrun.TooSlow

    def setUp(self) -> None:
        super().setUp()
        self.now, self.asked = 0.0, 0
        for target, value in (("found", self.slow), ("time.monotonic", lambda: self.now)):
            patch = mock.patch(f"juno.adapters.patternrun.{target}", value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_forty_slow_error_patterns(self) -> None:
        texts = [f"Lesson number {n} about words" for n in range(40)]
        self.pitfalls(*[pitfall(t, "", error=f"some words {n}") for n, t in enumerate(texts)])
        self.assertEqual(failio.matching(self.cfg(), "Exit code 1\nx", False), [])
        self.assertLessEqual(self.asked, 6)
        log = self.errors().splitlines()
        self.assertEqual(len(log), 1)
        self.assertIn("40 error patterns not checked in time", log[0])

    def test_forty_slow_guards_let_the_command_run_and_say_so_once(self) -> None:
        texts = [f"Lesson number {n} about words" for n in range(40)]
        self.pitfalls(*[pitfall(t, f"--flag{n}=x") for n, t in enumerate(texts)])
        for text in texts:
            activate(self.cfg(), text)
        with mock.patch("sys.stderr") as err:
            self.assertEqual(self.denied("tool --flag39=x"), "")
        self.assertLessEqual(self.asked, 6)
        said = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertRegex(said, r"^Juno: guard pitfall-\w{8} skipped \(TooSlow\) and 39 more\n$")
        self.assertEqual(len(re.findall("and 39 more", self.errors())), 1)


if __name__ == "__main__":
    unittest.main()
