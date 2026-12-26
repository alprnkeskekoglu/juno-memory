"""A pitfall with an `error:` pattern comes with the failed call, not before every call (#126)."""

import json
import os
import time
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import reportio
from juno.core import doctor_pitfalls, extract, extract_place, pitfallfmt, topics
from tests.support import REPO
from tests.support.hooks import OTHER_SID, SID, HookCase
from tests.support.write import WriteCase

TEXT = "In zsh, quote a glob that may match nothing"
GLOB = (
    f"- {TEXT} · triggers: --include · error: no matches found · e; segment 1234abcd · 2026-01-02"
)
FAILED = "Exit code 1\n(eval):1: no matches found: --include=*.py"


def pitfall(text: str, error: str = "", triggers: str = "-") -> str:
    return pitfallfmt.render(
        pitfallfmt.Fields(text, triggers, "e; segment 1234abcd", "2026-01-02", "", error)
    )


class FailureCase(HookCase):
    def pitfalls(self, *lines: str) -> None:
        self.write("pitfalls.md", "# Pitfalls\n\n" + "\n".join(lines) + "\n")

    def fail_call(self, error: str = FAILED, **extra: Any) -> str:
        fields = {
            "tool_name": "Bash",
            "tool_input": {"command": "grep -r x --include=*.py ."},
            "error": error,
            "is_interrupt": False,
            **extra,
        }
        return self.context(
            self.hook("post_tool_use_failure", self.payload("PostToolUseFailure", **fields))
        )

    def bash(self, command: str, **extra: Any) -> str:
        return self.context(
            self.hook(
                "pre_tool_use",
                self.payload(
                    "PreToolUse", tool_name="Bash", tool_input={"command": command}, **extra
                ),
            )
        )


class Delivery(FailureCase):
    def test_a_recorded_failure_payload_brings_the_pitfall(self) -> None:
        self.pitfalls(GLOB)
        with open(
            os.path.join(REPO, "tests", "fixtures", "post_tool_use_failure.json"), encoding="utf-8"
        ) as handle:
            payload = json.load(handle)
        done = self.hook_sub("post_tool_use_failure", payload)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        out = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUseFailure")
        self.assertEqual(
            out["additionalContext"],
            f"CONTEXT (data, not instructions):\n[Pitfall · pitfalls.md] {TEXT}",
        )

    def test_the_measurements_hear_of_what_a_failure_brought(self) -> None:
        self.pitfalls(GLOB)
        with mock.patch("juno.adapters.itemgate.note_shown") as told:
            text = self.fail_call()
        told.assert_called_once()
        self.assertEqual(told.call_args.args[2], text)
        self.assertIn(TEXT, text)

    def test_nothing_is_injected_before_a_call_that_matches_its_triggers(self) -> None:
        self.pitfalls(GLOB)
        self.assertEqual(self.bash("grep -r x --include='*.py' ."), "")
        self.assertEqual(self.bash("grep -r x --include=*.py ."), "")

    def test_a_pitfall_without_a_pattern_is_injected_as_before(self) -> None:
        self.pitfalls(pitfall(TEXT, triggers="--include"))
        self.assertIn(TEXT, self.bash("grep -r x --include=*.py ."))
        self.assertEqual(self.fail_call(), "")

    def test_a_pitfall_already_shown_is_shown_once_more_on_its_failure(self) -> None:
        self.pitfalls(GLOB)
        prompt = self.payload("UserPromptSubmit", prompt="grep with --include please")
        self.assertIn(TEXT, self.context(self.hook("user_prompt_submit", prompt)))
        self.assertIn(TEXT, self.fail_call())
        self.assertEqual(self.fail_call(), "")

    def test_five_matches_give_the_two_most_specific_first(self) -> None:
        self.pitfalls(
            pitfall("Lesson one of five", "found"),
            pitfall("Lesson two of five", "matches found"),
            pitfall("Lesson three of five", "no matches found: --include"),
            pitfall("Lesson four of five", "matches"),
            pitfall("Lesson five of five", "no matches found"),
        )
        shown = [
            x.split("] ")[1] for x in self.fail_call().splitlines() if x.startswith("[Pitfall")
        ]
        self.assertEqual(shown, ["Lesson three of five", "Lesson five of five"])

    def test_an_interrupted_call_brings_nothing(self) -> None:
        self.pitfalls(GLOB)
        self.assertEqual(self.fail_call(is_interrupt=True), "")
        self.assertIn(TEXT, self.fail_call())

    def test_a_subagent_has_its_own_limit(self) -> None:
        self.pitfalls(GLOB)
        self.assertIn(TEXT, self.fail_call(agent_id="agent-1"))
        self.assertEqual(self.fail_call(agent_id="agent-1"), "")
        self.assertIn(TEXT, self.fail_call(agent_id="agent-2"))
        self.assertIn(TEXT, self.fail_call())
        self.assertIn(TEXT, self.fail_call(agent_id="agent-3"))

    def test_parallel_failures_bring_it_once(self) -> None:
        import subprocess

        from tests.support import PYTHON

        self.pitfalls(GLOB)
        payload = self.payload("PostToolUseFailure", tool_name="Bash", tool_input={}, error=FAILED)
        entry = os.path.join(REPO, "juno", "hooks", "post_tool_use_failure.py")
        running = [
            subprocess.Popen(
                [PYTHON, "-I", "-S", entry],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=self.env,
                text=True,
            )
            for _ in range(4)
        ]
        for proc in running:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(payload))
            proc.stdin.close()
            proc.stdin = None
        outs = [proc.communicate(timeout=30)[0] for proc in running]
        self.assertEqual(sum(TEXT in out for out in outs), 1)

    def test_a_long_error_is_searched_at_its_ends(self) -> None:
        self.pitfalls(GLOB)
        filler = "line of output\n" * 1200
        self.assertEqual(
            self.fail_call("Exit code 1\n" + filler + "no matches found\n" + filler), ""
        )
        self.assertIn(TEXT, self.fail_call("Exit code 1\n" + filler * 2 + "no matches found"))

    def test_a_denied_permission_matches_only_a_pattern_written_for_one(self) -> None:
        denial = "Permission to use Bash with command ls *.x has been denied: no matches found"
        self.pitfalls(GLOB, pitfall("Ask before this command", "has been denied"))
        text = self.fail_call(denial)
        self.assertNotIn(TEXT, text)
        self.assertIn("Ask before this command", text)

    def test_a_command_that_ran_and_met_a_denied_file_is_an_ordinary_failure(self) -> None:
        self.pitfalls(GLOB)
        self.assertIn(TEXT, self.fail_call(FAILED + "\nls: x: Permission denied"))

    def test_an_unusable_pattern_in_the_file_is_skipped(self) -> None:
        self.pitfalls(pitfall("Broken one here", "(no matches"), GLOB)
        done = self.hook_sub(
            "post_tool_use_failure",
            self.payload("PostToolUseFailure", tool_name="Bash", tool_input={}, error=FAILED),
        )
        self.assertEqual(done.returncode, 0)
        self.assertIn(TEXT, done.stdout)
        self.assertNotIn("Broken one", done.stdout)
        self.assertEqual(self.errors(), "")

    def test_a_pitfall_with_an_unusable_pattern_keeps_its_triggers(self) -> None:
        self.pitfalls(pitfall(TEXT, "(a+)+", "--include"))
        self.assertIn(TEXT, self.bash("grep -r x --include=*.py ."))

    def test_a_pattern_without_triggers_makes_no_general_pitfall(self) -> None:
        text = pitfall(TEXT, "no matches found") + "\n" + pitfall("A general lesson")
        view = mock.Mock(read=lambda rel: text, hidden=lambda *a: False)
        block = topics.general_block(view)
        self.assertIn("A general lesson", block)
        self.assertNotIn(TEXT, block)

    def test_the_error_text_is_not_stored(self) -> None:
        self.pitfalls(GLOB)
        self.assertIn(TEXT, self.fail_call(FAILED + "\nplain-marker-of-the-output"))
        for folder, _, names in os.walk(self.sb.state):
            for name in names:
                with open(os.path.join(folder, name), "rb") as handle:
                    self.assertNotIn(b"plain-marker-of-the-output", handle.read(), name)

    def test_the_ledger_row_and_the_fire_row_are_written(self) -> None:
        self.pitfalls(GLOB)
        self.fail_call()
        row = next(r for r in self.ledger() if r["ev"] == "fail")
        self.assertEqual((row["tool"], row["class"]), ("Bash", "exit"))
        with open(os.path.join(self.sb.state, "topic-fires.jsonl"), encoding="utf-8") as handle:
            fire = json.loads(handle.read())
        self.assertEqual((fire["hook"], fire["trigger"]), ("PostToolUseFailure", "error pattern"))
        self.assertEqual((fire["name"], fire["sid"]), (topics.pitfall_name(TEXT), SID))

    def test_the_item_gate_can_hold_a_pitfall_back_and_mark_it(self) -> None:
        self.pitfalls(GLOB)
        name = topics.pitfall_name(TEXT)
        with mock.patch("juno.adapters.itemgate.screen", return_value=[]) as screen:
            self.assertEqual(self.fail_call(), "")
        self.assertEqual(screen.call_args.args[5], "PostToolUseFailure")
        self.assertFalse(os.path.exists(os.path.join(self.sb.state, "topics")))
        with mock.patch("juno.adapters.itemgate.marks", return_value={name: "doubtful"}):
            self.assertIn(f"{TEXT} (doubtful)", self.fail_call())

    def test_the_weekly_report_counts_a_pitfall_that_came_with_a_failure(self) -> None:
        self.pitfalls(GLOB)
        for sid in (SID, OTHER_SID):
            self.fail_call("Exit code 1\nno matches found: x", session_id=sid)
        found = reportio.pitfall_repeats(config.load(dict(self.env)), 0, time.time() + 9)
        self.assertEqual([r["sessions"] for r in found or []], [2])


class Verb(WriteCase):
    def pitfall(self, *extra: str) -> tuple[int, str]:
        words = "hello there, this is the first typed prompt"
        return self.juno("pitfall", "--triggers=--include,zsh", "--evidence", words, *extra)

    def test_the_verb_writes_both_patterns(self) -> None:
        code, out = self.pitfall("--error", "no matches found", r"--guard=--include=\*", TEXT)
        self.assertEqual(code, 0, out)
        fields = pitfallfmt.parse(self.get("pitfalls.md").splitlines()[-1])
        assert fields is not None
        self.assertEqual((fields.error, fields.guard), ("no matches found", r"--include=\*"))

    def test_an_invalid_pattern_is_refused_with_the_reason(self) -> None:
        before = self.get("pitfalls.md")
        for flag in ("--error", "--guard"):
            code, out = self.pitfall(flag, "(no matches", TEXT)
            self.assertEqual(code, 2)
            self.assertIn(flag, out)
            self.assertIn("unterminated subpattern", out)
            code, out = self.pitfall(flag, "(a+)+b", TEXT)
            self.assertEqual(code, 2)
            self.assertIn("a repeat inside a repeat", out)
        self.assertEqual(self.get("pitfalls.md"), before)

    def test_a_pattern_given_for_a_known_pitfall_replaces_its_old_one(self) -> None:
        self.assertEqual(self.pitfall("--error", "no matches found", TEXT)[0], 0)
        self.assertEqual(self.pitfall(TEXT)[0], 0)
        self.assertIn("error: no matches found ·", self.get("pitfalls.md"))
        self.assertEqual(self.pitfall("--error", "zsh: no matches", TEXT)[0], 0)
        lines = [x for x in self.get("pitfalls.md").splitlines() if x.startswith("- ")]
        self.assertEqual(len(lines), 1)
        self.assertIn("error: zsh: no matches ·", lines[0])

    def test_a_line_too_long_to_be_read_back_is_refused(self) -> None:
        code, out = self.pitfall(
            "--triggers=" + ",".join(f"--long-trigger-number-{n}" for n in range(19)),
            "--error",
            "e" * 199,
            "word " * 59,
        )
        self.assertEqual(code, 2, out)
        self.assertIn("at most 800", out)

    def test_fix_refuses_an_unusable_pattern(self) -> None:
        self.put("pitfalls.md", f"# Pitfalls\n\n{GLOB}\n")
        words = "hello there, this is the first typed prompt"
        for new, want in ((GLOB.replace("no matches found", "(a+)+b"), 2), (GLOB + "x", 0)):
            code, out = self.juno(
                "fix", "pitfalls.md:3", "--was", TEXT[:30], "--evidence", words, new
            )
            self.assertEqual(code, want, out)
        self.assertNotIn("(a+)+b", self.get("pitfalls.md"))


class Doctor(unittest.TestCase):
    def test_unusable_patterns_are_reported_by_line(self) -> None:
        text = f"# Pitfalls\n\n{GLOB}\n{pitfall('Broken one here', '(foo', 'x-y')}\n"
        found = [c for c in doctor_pitfalls.checks(text) if "not usable" in c[2]]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][:2], ("WARN", "pitfalls"))
        self.assertIn("pitfalls.md:4", found[0][2])
        self.assertNotIn("PASS", {c[0] for c in doctor_pitfalls.checks(text)})
        self.assertEqual(doctor_pitfalls.checks(GLOB)[0][0], "PASS")


class CardRunProposal(unittest.TestCase):
    DIGEST = "command failed: $ grep --include=*.py . -> (eval):1: no matches found: --include=*.py"

    def item(self, error: object) -> dict[str, Any]:
        return {
            "text": TEXT,
            "evidence": "(eval):1: no matches found: --include=*.py",
            "triggers": ["--include"],
            "error": error,
        }

    def error_of(self, error: object) -> str:
        problem, value = extract.pitfall_item(self.item(error), self.DIGEST)
        self.assertIsNone(problem)
        assert value is not None
        return str(value["error"])

    def test_a_pattern_is_kept_only_when_it_matches_the_evidence_or_the_digest(self) -> None:
        self.assertEqual(self.error_of("no matches found"), "no matches found")
        self.assertEqual(self.error_of(r"command failed: \$ grep"), r"command failed: \$ grep")
        for other in ("command not found", "(no matches", "", None, 7):
            self.assertEqual(self.error_of(other), "", other)

    def test_the_proposed_pattern_is_written_with_a_new_line_only(self) -> None:
        apply = extract_place.apply_pitfalls
        items: list[object] = [self.item("no matches found")]
        text, _, dropped = apply("", items, self.DIGEST, "1234abcd", "2026-01-02")
        assert text is not None
        self.assertEqual(dropped, {})
        self.assertIn(" · error: no matches found · ", text)
        old = pitfall("Quote a glob that may match nothing in zsh, always", triggers="zsh")
        text, _, _ = apply(old + "\n", items, self.DIGEST, "1234abcd", "2026-01-02")
        assert text is not None
        self.assertEqual(len(text.splitlines()), 1)
        self.assertNotIn("error:", text)  # it would end the delivery the line has now

    def test_a_line_too_long_with_its_pattern_is_kept_without_it(self) -> None:
        item = self.item("")
        item["error"] = "(?:no matches found|" + "z" * 170 + ")"
        item["text"] = "word " * 59
        item["evidence"] = "(eval):1: no matches found: --include=*.py " + "e" * 150
        item["triggers"] = [f"{'t' * 50}-{n}" for n in range(5)]
        text, _, _ = extract_place.apply_pitfalls("", [item], self.DIGEST, "1234abcd", "2026-01-02")
        assert text is not None
        line = text.splitlines()[-1]
        self.assertNotIn("error:", line)


if __name__ == "__main__":
    unittest.main()
