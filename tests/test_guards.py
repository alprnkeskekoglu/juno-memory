"""An accepted guard denies a wrong command form once (#119)."""

import json
import os
import re
import statistics
import time
import unittest
from unittest import mock

from juno.adapters import agentcalls, guardio, topicsio
from juno.core import guardrecord, guards, trigshape
from juno.handlers import pre_tool_use
from tests.support import patched_environ, slack, timing
from tests.support.guardcase import (
    PATTERN,
    RIGHT,
    TEXT,
    WRONG,
    GuardCase,
    activate,
    pitfall,
)
from tests.support.hooks import OTHER_SID, SID
from tests.support.write import WriteCase


class Deny(GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.pitfalls(pitfall())
        self.name = activate(self.cfg())

    def test_the_wrong_form_is_denied_with_the_lesson(self) -> None:
        reason = self.denied(WRONG)
        self.assertIn(TEXT, reason)
        self.assertIn("identical command", reason)

    def test_the_output_is_the_documented_denial(self) -> None:
        done = self.hook_sub("pre_tool_use", self.payload_for(WRONG))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        out = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(TEXT, out["permissionDecisionReason"])

    def test_the_quoted_form_runs(self) -> None:
        for command in (
            RIGHT,
            "echo '--include=*'",
            'echo "--include=*"',
            "cat > a.sh <<'EOF'\ngrep --include=*.py .\nEOF",
        ):
            self.assertEqual(self.denied(command), "", command)

    def test_the_identical_command_runs_the_second_time(self) -> None:
        self.assertTrue(self.denied(WRONG))
        self.assertEqual(self.denied("  grep  -r x\n--include=*.py ."), "")
        self.assertEqual(self.denied(WRONG), "")
        self.assertTrue(self.denied(WRONG + "/src"))

    def test_the_second_time_counts_per_session_and_per_agent(self) -> None:
        self.assertTrue(self.denied(WRONG))
        self.assertTrue(self.denied(WRONG, agent_id="agent-1"))
        self.assertEqual(self.denied(WRONG, agent_id="agent-1"), "")
        self.assertTrue(self.denied(WRONG, session_id=OTHER_SID))

    def test_a_compact_does_not_forget_the_denied_command(self) -> None:
        self.assertTrue(self.denied(WRONG))
        topicsio.reset(self.cfg(), SID)
        self.assertEqual(self.denied(WRONG), "")

    def test_two_matching_guards_give_one_denial_with_both_lessons(self) -> None:
        self.pitfalls(pitfall(), pitfall("Search with rg, not with grep -r", r"grep\s+-r"))
        activate(self.cfg(), "Search with rg, not with grep -r")
        reason = self.denied(WRONG)
        self.assertIn(TEXT, reason)
        self.assertIn("Search with rg", reason)
        self.assertEqual(self.denied(WRONG), "")

    def test_only_bash_calls_are_checked(self) -> None:
        payload = self.payload_for(WRONG) | {"tool_name": "Grep"}
        self.assertNotIn("deny", str(self.hook("pre_tool_use", payload)))

    def test_a_denied_call_of_a_subagent_leaves_no_call_marker(self) -> None:
        self.assertTrue(self.denied(WRONG, agent_id="agent-1"))
        self.assertFalse(agentcalls.active(self.cfg(), SID))
        self.assertEqual(self.denied(WRONG, agent_id="agent-1"), "")
        self.assertTrue(agentcalls.active(self.cfg(), SID))

    def test_a_denied_call_uses_up_no_injection(self) -> None:
        self.write("knowledge/push.md", "---\ntitle: Grep facts\ntriggers: --include\n---\nOne.\n")
        self.assertTrue(self.denied(WRONG))
        out = self.hook("pre_tool_use", self.payload_for(WRONG))
        self.assertIn("Grep facts", self.context(out))

    def test_the_counts_say_how_often_it_denied_and_was_overruled(self) -> None:
        for _ in range(4):
            self.denied(WRONG)
        record = guardio.load(self.cfg())[self.name]
        self.assertEqual((record["denied"], record["resent"]), (1, 1))

    def test_no_command_text_reaches_the_state(self) -> None:
        self.denied("grep -r plain-marker --include=*.py .")
        for folder, _, names in os.walk(self.sb.state):
            for name in names:
                with open(os.path.join(folder, name), "rb") as handle:
                    self.assertNotIn(b"plain-marker", handle.read(), name)
        with open(guardio.path(self.cfg()), encoding="utf-8") as handle:
            self.assertNotIn("--include", handle.read())
        self.assertEqual(os.stat(guardio.path(self.cfg())).st_mode & 0o777, 0o600)


class NotActive(GuardCase):
    def test_a_candidate_denies_nothing(self) -> None:
        self.pitfalls(pitfall())
        self.assertEqual(self.denied(WRONG), "")

    def test_a_changed_pattern_is_a_candidate_again(self) -> None:
        self.pitfalls(pitfall())
        activate(self.cfg())
        self.pitfalls(pitfall(guard=r"--include=\S*\*"))
        self.assertEqual(self.denied(WRONG), "")
        self.pitfalls(pitfall())
        self.assertTrue(self.denied(WRONG))

    def test_a_pitfall_reworded_by_hand_is_a_candidate_again(self) -> None:
        self.pitfalls(pitfall())
        activate(self.cfg())
        self.pitfalls(pitfall(TEXT + ", also in a loop"))
        self.assertEqual(self.denied(WRONG), "")

    def test_the_same_pattern_on_another_pitfall_is_not_accepted_with_it(self) -> None:
        other = "Another lesson about the same words"
        self.pitfalls(pitfall(), pitfall(other))
        activate(self.cfg())
        self.assertNotIn(other, self.denied(WRONG))

    def test_a_guard_turned_off_denies_nothing(self) -> None:
        self.pitfalls(pitfall())
        activate(self.cfg())
        cfg = self.cfg()
        row = guards.rows(self.read("pitfalls.md"), guardio.load(cfg), "multi")[0]
        guardio.turn_off(cfg, row)
        self.assertEqual(self.denied(WRONG), "")

    def test_private_pitfalls_deny_nothing(self) -> None:
        self.pitfalls(pitfall())
        activate(self.cfg())
        self.write("pitfalls.md", "---\nvisibility: private\n---\n" + pitfall() + "\n")
        self.assertEqual(self.denied(WRONG), "")


class FailOpen(GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.pitfalls(pitfall(), pitfall("Search with rg, not with grep -r", r"grep\s+-r"))
        activate(self.cfg())

    def run_with_stderr(self, target: str, error: Exception) -> tuple[str, str]:
        import contextlib
        import io

        err = io.StringIO()
        with mock.patch(target, side_effect=error), contextlib.redirect_stderr(err):
            return self.denied(WRONG), err.getvalue()

    def test_a_guard_that_raises_lets_the_command_run_and_says_so_once(self) -> None:
        activate(self.cfg(), "Search with rg, not with grep -r")
        reason, err = self.run_with_stderr("juno.adapters.patternrun.found", RuntimeError("x"))
        self.assertEqual(reason, "")
        self.assertEqual(len(err.splitlines()), 1)
        self.assertRegex(
            err, r"^Juno: guard pitfall-[0-9a-f]{8} skipped \(RuntimeError\) and 1 more$"
        )

    def test_an_error_before_the_match_lets_the_command_run_too(self) -> None:
        for target in ("juno.adapters.guardio.load", "juno.adapters.topicsio.claim"):
            reason, err = self.run_with_stderr(target, OSError("no space"))
            self.assertEqual(reason, "")
            self.assertEqual(err, "Juno: guards skipped (OSError); the command runs\n")

    def test_the_rest_of_the_hook_still_works_after_an_error(self) -> None:
        self.write("knowledge/push.md", "---\ntitle: Grep facts\ntriggers: --include\n---\nOne.\n")
        with mock.patch("juno.adapters.guardio.load", side_effect=ValueError):
            with mock.patch("sys.stderr"):
                out = self.hook("pre_tool_use", self.payload_for(WRONG))
        self.assertIn("Grep facts", self.context(out))

    def test_a_slow_pattern_is_stopped_and_the_command_runs(self) -> None:
        cfg = self.cfg()
        entries = topicsio.index(cfg)
        entries[0][6] = "(a+)+b"
        hits, failed = guardio.matching([entries[0]], "a" * 60)
        self.assertEqual(hits, set())
        self.assertIn("TooSlow", failed)

    def test_a_broken_state_file_denies_nothing(self) -> None:
        for text in ("{", "[]", '{"v": 1, "guards": []}', '{"v": 1, "guards": {"a": 3}}'):
            with open(guardio.path(self.cfg()), "w", encoding="utf-8") as handle:
                handle.write(text)
            done = self.hook_sub("pre_tool_use", self.payload_for(WRONG))
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), text)

    def test_a_call_without_a_session_id_runs(self) -> None:
        payload = self.payload_for(WRONG)
        del payload["session_id"]
        self.assertNotIn("deny", str(self.hook("pre_tool_use", payload)))

    def test_odd_tool_input_runs(self) -> None:
        for tool_in in (None, [], {"command": 5}, {}):
            payload = self.payload_for(WRONG) | {"tool_input": tool_in}
            self.assertNotIn("deny", str(self.hook("pre_tool_use", payload)))

    def test_the_state_files_of_guards_are_refused_to_the_edit_tools(self) -> None:
        payload = self.payload(
            "PreToolUse",
            tool_name="Write",
            tool_input={"file_path": guardio.path(self.cfg()), "content": "{}"},
        )
        self.assertIn("deny", str(self.hook("pre_tool_use", payload)))


class Speed(GuardCase):
    @timing
    def test_fifty_guards_take_under_ten_milliseconds(self) -> None:
        lines = [
            pitfall(f"Lesson number {n} about a wrong form", rf"(?:^|\s)tool-{n}\s+--flag=\S*\*")
            for n in range(50)
        ]
        self.pitfalls(*lines)
        for n in range(50):
            activate(self.cfg(), f"Lesson number {n} about a wrong form")
        cfg = self.cfg()
        command = "cd src && " + "grep -r 'some words' --include='*.py' . | sort -u ; " * 10
        payload = self.payload_for(command)
        with patched_environ(self.env):
            pre_tool_use.ask_guards(cfg, payload)  # the imports are not guard work
            samples = []
            for _ in range(21):
                re.purge()  # each hook is a new process and compiles every pattern
                trigshape._patterns.clear()
                started = time.perf_counter()
                self.assertEqual(pre_tool_use.ask_guards(cfg, payload), (None, ""))
                samples.append((time.perf_counter() - started) * 1000)
        self.assertLess(statistics.median(samples), slack(10.0))

    def test_without_an_accepted_guard_nothing_is_loaded(self) -> None:
        self.pitfalls(pitfall())
        with mock.patch("juno.adapters.guardio.check") as check:
            self.denied(WRONG)
        check.assert_not_called()


class Verb(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.put(
            "pitfalls.md",
            "# Pitfalls\n\n"
            + "\n".join(
                (
                    pitfall(),
                    pitfall("A pattern that does not compile", "(foo"),
                    pitfall("One the user has not accepted", "foo --bar"),
                    pitfall("A pitfall without a guard", ""),
                )
            )
            + "\n",
        )
        self.name = activate(self.cfg)

    def test_list_names_the_active_and_the_invalid_guard(self) -> None:
        code, out = self.juno("guard", "list")
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], rf"^{self.name} · active since \d{{4}}-\d\d-\d\d, denied 0")
        self.assertIn("invalid (it is not a valid regular expression", lines[1])
        self.assertIn("candidate (not accepted yet)", lines[2])

    def test_list_as_json(self) -> None:
        _, out = self.juno("guard", "list", "--json")
        found = json.loads(out)["guards"]
        self.assertEqual([g["status"] for g in found], ["active", "invalid", "candidate"])
        self.assertEqual(found[0]["guard"], PATTERN)

    def test_list_without_guards(self) -> None:
        self.put("pitfalls.md", "# Pitfalls\n")
        self.assertEqual(self.juno("guard", "list"), (0, "Juno: no pitfall has a guard.\n"))

    def test_off_makes_it_a_candidate(self) -> None:
        code, out = self.juno("guard", "off", self.name[len("pitfall-") :])
        self.assertEqual(code, 0, out)
        self.assertIn("candidate (turned off)", self.juno("guard", "list")[1])
        self.assertIn("not active", self.juno("guard", "off", self.name)[1])

    def test_an_unknown_id_is_refused(self) -> None:
        for raw in ("nonsense", "pitfall-00000000"):
            self.assertEqual(self.juno("guard", "off", raw)[0], 2)

    def test_the_active_windows_are_kept(self) -> None:
        self.juno("guard", "off", self.name)
        activate(self.cfg)
        found = guardrecord.windows(guardio.load(self.cfg)[self.name])
        self.assertEqual(len(found), 2)
        self.assertIsNotNone(found[0][1])
        self.assertIsNone(found[1][1])


if __name__ == "__main__":
    unittest.main()
