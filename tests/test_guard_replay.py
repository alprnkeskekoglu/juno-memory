"""A guard is replayed over past commands before it may become active (#128)."""

import hashlib
import io
import json
import os
import re
import time
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import guardio, guardreplayio, transcriptscan
from juno.core import guardconsent, guardreplay, patterns
from tests.support.bashlog import NO_MATCH, bash, save
from tests.support.guardcase import PATTERN, RIGHT, TEXT, WRONG, activate, pitfall
from tests.support.write import WriteCase

DAY = 86400


class ReplayCase(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = os.path.join(self.sb.root, "claude-projects")
        os.makedirs(self.root, exist_ok=True)
        self.env["JUNO_CLAUDE_PROJECTS"] = self.root
        self.put("pitfalls.md", "# Pitfalls\n\n" + pitfall(error="no matches found") + "\n")
        self.name = guardio_row(self.cfg).name

    def log(self, *calls: list[str], name: str = "p/s-1.jsonl", mtime: float | None = None) -> str:
        return save(self.root, name, [line for call in calls for line in call], mtime)

    def failed(self, count: int, start: int = 0, **extra: Any) -> list[list[str]]:
        return [
            bash(f"{WRONG} dir{n}", NO_MATCH, True, **extra) for n in range(start, start + count)
        ]

    def succeeded(self, count: int, **extra: Any) -> list[list[str]]:
        return [bash(f"{WRONG} good{n}", "a.py:1:x", **extra) for n in range(count)]

    def replay(self, *extra: str) -> str:
        code, out = self.juno("guard", "replay", self.name, *extra)
        self.assertEqual(code, 0, out)
        return out

    def number(self, out: str, label: str) -> int:
        found = re.search(rf"^{label}\s+(\d+)", out, re.M)
        assert found, out
        return int(found.group(1))

    def counts(self, out: str) -> tuple[int, int, int, int]:
        return (
            self.number(out, "matched and failed"),
            self.number(out, "matched and succeeded"),
            self.number(out, "same error, not matched"),
            self.number(out, "skipped lines"),
        )


def guardio_row(cfg: config.Config) -> Any:
    from juno.cmd import guard

    return guard.rows(cfg)[0]


class Replay(ReplayCase):
    def test_six_failed_and_no_success_may_become_active(self) -> None:
        self.log(*self.failed(6), bash(RIGHT, "a.py:1:x"), bash("ls", "a"))
        out = self.replay()
        self.assertEqual(self.counts(out), (6, 0, 0, 0))
        self.assertIn("result: may become active (limits: 5 failed, 2% succeeded)", out)

    def test_four_successes_keep_it_a_candidate_and_show_them(self) -> None:
        self.log(*self.failed(6), *self.succeeded(4))
        out = self.replay("--samples")
        self.assertEqual(self.counts(out)[:2], (6, 4))
        self.assertIn("result: stays candidate: 4 of its 10 matches succeeded (40.0%", out)
        self.assertEqual(out.count("good"), 4)

    def test_samples_only_on_request(self) -> None:
        self.log(*self.failed(6), *self.succeeded(1))
        out = self.replay()
        self.assertNotIn("grep", out)
        self.assertIn("--samples", out)

    def test_two_matches_are_too_little_history(self) -> None:
        self.log(*self.failed(2))
        self.assertIn("the history is too small: 2 matches", self.replay())

    def test_an_empty_history(self) -> None:
        self.assertIn("the history is too small: 0 matches", self.replay())

    def test_at_most_five_samples_of_each_group(self) -> None:
        self.log(*self.failed(9), *self.succeeded(9))
        out = self.replay("--samples")
        self.assertEqual((out.count(" dir"), out.count(" good")), (5, 5))

    def test_a_secret_in_a_sample_is_redacted(self) -> None:
        secret = "ghp_" + "a1B2" * 9
        home = os.path.expanduser("~")
        self.log(bash(f"TOKEN={secret} {WRONG} {home}/x me@example.com", NO_MATCH, True))
        out = self.replay("--samples")
        self.assertIn("grep -r x", out)
        for hidden in (secret, home, "me@example.com"):
            self.assertNotIn(hidden, out)

    def test_broken_and_unknown_lines_are_counted_and_passed(self) -> None:
        odd = ['{"type": "assistant", "message"', '{"type": "new-kind"}', "[1]", "", "\x00"]
        self.log(*self.failed(3), odd, *self.failed(3, 3))
        out = self.replay()
        self.assertEqual(self.counts(out), (6, 0, 0, 4))
        self.assertIn("(2 broken, 2 unknown, 0 too long)", out)

    def test_odd_records_of_a_known_kind_do_not_stop_it(self) -> None:
        odd = [
            json.dumps({"type": "user", "message": {"content": content}})
            for content in (None, 5, "text", [None, 3], [{"type": "tool_result"}])
        ]
        odd += [
            json.dumps({"type": "assistant", "message": {"content": [use]}})
            for use in (
                {"type": "tool_use", "name": "Bash"},
                {"type": "tool_use", "name": "Bash", "id": "a", "input": {"command": 5}},
                {"type": "tool_use", "name": "Bash", "id": 5, "input": {"command": "x"}},
            )
        ]
        self.log(odd, *self.failed(6))
        self.assertEqual(self.counts(self.replay())[0], 6)

    def test_the_same_error_that_the_pattern_misses(self) -> None:
        self.log(bash("ls *.nothing", "Exit code 1\n(eval):1: no matches found: *.nothing", True))
        self.assertEqual(self.counts(self.replay())[:3], (0, 0, 1))

    def test_a_pitfall_without_an_error_says_so(self) -> None:
        self.put("pitfalls.md", pitfall() + "\n")
        self.assertRegex(self.replay(), r"same error, not matched - \(the pitfall names no error\)")

    def test_a_loop_counts_once_per_session(self) -> None:
        one = [bash(WRONG, NO_MATCH, True) for _ in range(4)]
        self.log(*one, bash("  " + WRONG.replace(" ", "  "), NO_MATCH, True))
        self.log(bash(WRONG, NO_MATCH, True, sid="s-2"), name="p/s-2.jsonl")
        self.assertEqual(self.counts(self.replay())[0], 2)

    def test_a_resumed_session_that_copied_its_history_counts_once(self) -> None:
        self.log(bash(WRONG, NO_MATCH, True, tid="toolu_same"))
        self.log(bash(WRONG, NO_MATCH, True, tid="toolu_same", sid="s-2"), name="p/s-2.jsonl")
        self.assertEqual(self.counts(self.replay())[0], 1)

    def test_subagent_commands_count_and_are_named(self) -> None:
        self.log(*self.failed(2))
        self.log(*self.failed(3, 2, sidechain=True), name="p/s-1/subagents/agent-a.jsonl")
        out = self.replay()
        self.assertEqual(self.counts(out)[0], 5)
        self.assertEqual(self.number(out, "matched in subagents"), 3)

    def test_refused_and_interrupted_calls_did_not_run(self) -> None:
        texts = (
            "Permission to use Bash has been denied",
            "The user doesn't want to proceed with this tool use.",
            "The user doesn\u2019t want to proceed with this tool use.",
            "PreToolUse:Bash hook error: Juno: not run, a known mistake:\n- lesson",
        )
        self.log(*[bash(f"{WRONG} {n}", text, True) for n, text in enumerate(texts)])
        self.assertEqual(self.counts(self.replay())[:2], (0, 0))

    def test_a_command_that_failed_on_a_permission_did_run(self) -> None:
        self.log(bash(WRONG, "Exit code 1\ngrep: x: Permission denied by the system", True))
        self.assertEqual(self.counts(self.replay())[0], 1)

    def test_a_hidden_exit_code_counts_as_failed_when_the_error_shows(self) -> None:
        self.log(bash(WRONG + " | head", "(eval):1: no matches found: --include=*.py"))
        out = self.replay()
        self.assertEqual(self.counts(out)[:2], (1, 0))
        self.assertIn("1 of them hid the exit code", out)

    def test_a_background_call_tells_nothing(self) -> None:
        self.log(bash(WRONG, "running", run_in_background=True))
        self.assertEqual(self.counts(self.replay())[:2], (0, 0))

    def test_only_the_asked_days_are_read(self) -> None:
        now = time.time()
        old = now - 10 * DAY
        self.log(*self.failed(6, t=old), mtime=old)
        self.log(*self.failed(2, 6, t=old), *self.failed(1, 8), name="p/s-2.jsonl")
        out = self.replay("--days", "5")
        self.assertEqual(self.counts(out)[0], 1)
        self.assertIn(": 1 Bash calls in 1 sessions", out)
        self.assertEqual(self.counts(self.replay("--days", "20"))[0], 9)

    def test_the_time_limit_gives_a_partial_result_that_says_so(self) -> None:
        self.log(*self.failed(6))
        row = guardio_row(self.cfg)
        result = guardreplayio.replay(self.cfg, row, seconds=0)
        out = "\n".join(guardreplayio.lines(result, row.name, False))
        self.assertIn("PARTIAL: the time limit ended the reading after 0 of 1 transcripts", out)
        self.assertIn("result: stays candidate", out)

    def test_the_time_limit_also_ends_a_long_file(self) -> None:
        self.log(*[bash("ls") for _ in range(200)])
        scan = transcriptscan.Scan()
        clock = iter([0.0, 0.0, *[100.0] * 99])
        with mock.patch.object(transcriptscan.time, "monotonic", lambda: next(clock)):
            found = list(transcriptscan.calls(self.cfg, scan, 0, 60))
        self.assertTrue(scan.partial)
        self.assertEqual(len(found), 24)

    def test_a_line_over_the_size_limit_is_passed_over(self) -> None:
        with mock.patch.object(transcriptscan, "LINE_BYTES", 2000):
            self.log(*self.failed(3), bash("ls", "x" * 9000), *self.failed(3, 3))
            out = self.replay()
        self.assertEqual(self.counts(out), (6, 0, 0, 1))
        self.assertIn("1 too long", out)

    def test_a_line_of_the_exact_size_and_a_last_line_without_a_break(self) -> None:
        reader = guardreplay.Reader()
        data = b"a" * 9 + b"\n" + b"b" * 10 + b"\n" + b"c" * 10
        with mock.patch.object(transcriptscan, "LINE_BYTES", 10):
            found = list(transcriptscan.lines_of(io.BytesIO(data), reader))
        self.assertEqual((found, reader.long), ([b"a" * 9 + b"\n"], 2))

    def test_a_link_out_of_the_folder_is_not_read(self) -> None:
        outside = save(self.sb.root, "elsewhere.jsonl", [x for c in self.failed(6) for x in c])
        os.makedirs(os.path.join(self.root, "p"))
        os.symlink(outside, os.path.join(self.root, "p", "s.jsonl"))
        self.assertEqual(self.counts(self.replay())[0], 0)

    def test_nothing_is_executed_and_no_file_changes(self) -> None:
        def tree() -> dict[str, str]:
            found = {}
            for top in (self.sb.vault, self.root):
                for folder, dirs, names in os.walk(top):
                    dirs[:] = [d for d in dirs if d != ".git"]
                    for name in names:
                        path = os.path.join(folder, name)
                        with open(path, "rb") as handle:
                            found[path] = hashlib.sha256(handle.read()).hexdigest()
            return found

        target = os.path.join(self.sb.root, "executed")
        self.log(bash(f"touch {target}; {WRONG}", NO_MATCH, True), *self.failed(6))
        before = tree()
        blocked = AssertionError("a process was started")
        with (
            mock.patch("subprocess.Popen", side_effect=blocked),
            mock.patch("os.system", side_effect=blocked),
        ):
            self.replay("--samples")
        self.assertFalse(os.path.exists(target))
        self.assertEqual(tree(), before)
        self.assertFalse(os.path.exists(guardio.path(self.cfg)))

    def test_history_while_it_was_active_is_left_out(self) -> None:
        now = time.time()
        self.log(
            *self.failed(6, t=now - 5 * DAY),
            *self.failed(3, 6, t=now - DAY),
        )
        activate(self.cfg, TEXT, now - 2 * DAY)
        out = self.replay()
        self.assertEqual(self.counts(out)[0], 6)
        self.assertIn("3 calls while it was active left out", out)
        self.assertIn("result: it is active", out)

    def test_an_invalid_guard_cannot_be_replayed(self) -> None:
        self.put("pitfalls.md", pitfall(guard="(foo") + "\n")
        code, out = self.juno("guard", "replay", self.name)
        self.assertEqual(code, 2)
        self.assertIn("not a valid regular expression", out)


class Accept(ReplayCase):
    def accept(self, *extra: str) -> tuple[int, str]:
        return self.juno("guard", "accept", self.name, *extra)

    def test_it_becomes_active_after_a_good_replay(self) -> None:
        self.log(*self.failed(6))
        self.prompt(f"yes, accept {self.name}", "p-accept")
        code, out = self.accept()
        self.assertEqual(code, 0, out)
        self.assertIn("matched 6 failed and 0 successful", out)
        record = guardio.load(self.cfg)[self.name]
        self.assertEqual(record["status"], "active")
        self.assertEqual(record["replay"], {"failed": 6, "succeeded": 0, "days": 30})
        self.assertIn("already active", self.accept()[1])

    def test_an_answer_the_user_chose_counts_too(self) -> None:
        self.log(*self.failed(6))
        self.answer(f"{self.name} · accept")
        self.assertEqual(self.accept()[0], 0)

    def test_without_the_users_words_it_is_refused(self) -> None:
        self.log(*self.failed(6))
        code, out = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("did not choose", out)
        self.assertEqual(guardio.load(self.cfg), {})

    def test_outside_the_limits_it_is_refused_with_the_numbers(self) -> None:
        self.prompt(f"accept {self.name}", "p-accept")
        self.log(*self.failed(6), *self.succeeded(4))
        code, out = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("matched and failed 6, matched and succeeded 4", out)
        self.assertIn("limits: 5 failed, 2% succeeded", out)
        self.assertEqual(guardio.load(self.cfg), {})

    def test_a_partial_replay_is_not_enough(self) -> None:
        self.log(*self.failed(6))
        self.prompt(f"accept {self.name}", "p-accept")
        with mock.patch.object(guardreplayio.transcriptscan.time, "monotonic") as clock:
            clock.side_effect = [0.0, *[100.0] * 50]
            code, out = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("only 0 of 1 transcripts were read", out)

    def test_the_limits_are_config_values(self) -> None:
        self.set_config("[guards]\nmin_failed = 2\nmax_succeeded_share = 0.5\n")
        self.log(*self.failed(2), *self.succeeded(2))
        out = self.replay()
        self.assertIn("result: may become active (limits: 2 failed, 50% succeeded)", out)

    def test_a_changed_pattern_needs_a_new_replay(self) -> None:
        self.log(*self.failed(6))
        self.prompt(f"accept {self.name}", "p-accept")
        self.accept()
        self.put("pitfalls.md", pitfall(guard=PATTERN + "x", error="no matches found") + "\n")
        self.assertIn(
            "candidate (its pattern changed since it was accepted)", self.juno("guard", "list")[1]
        )
        self.assertEqual(self.accept()[0], 2)

    def test_fewer_days_do_not_hide_the_older_successes(self) -> None:
        self.log(*self.succeeded(4, t=time.time() - 10 * DAY), *self.failed(6))
        self.prompt(f"accept {self.name}", "p-accept")
        for extra in ((), ("--days", "3")):
            code, out = self.accept(*extra)
            self.assertEqual(code, 2, extra)
            self.assertIn("matched and failed 6, matched and succeeded 4", out)
        self.assertEqual(guardio.load(self.cfg), {})
        out = self.replay("--days", "3")
        self.assertIn("`juno guard accept` judges the last 30 days, not 3", out)
        self.assertNotIn("may become active", out)

    def partial(self, *extra: str) -> tuple[int, str]:
        """`accept` with the time limit after the first (newest) of two transcripts."""
        now = time.time()
        self.log(*self.failed(6), name="p/s-1.jsonl", mtime=now)
        old = now - 10 * DAY
        self.log(*self.failed(1, 9, t=old, sid="s-2"), name="p/s-2.jsonl", mtime=old)
        clock = iter([0.0, 0.0, *[100.0] * 50])
        with mock.patch.object(transcriptscan.time, "monotonic", lambda: next(clock)):
            with mock.patch.object(guardreplayio.patternrun, "found", patterns.search):
                return self.accept(*extra)

    def test_a_partial_reading_is_enough_for_the_days_it_covers(self) -> None:
        self.prompt(f"accept {self.name}", "p-accept")
        code, out = self.partial()
        self.assertEqual(code, 2)
        self.assertIn("only 1 of 2 transcripts were read", out)
        self.assertRegex(out, rf"`juno guard accept {self.name} --days (9|10)` is enough")
        self.assertEqual(self.partial("--days", "20")[0], 2)
        code, out = self.partial("--days", "8")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"only 1 of 2 transcripts .*; the last (9|10) days completely")
        self.assertIn(guardio.load(self.cfg)[self.name]["replay"]["days"], (9, 10))

    def refused(self, said: str, answer: bool = False) -> bool:
        self.said = getattr(self, "said", 0) + 1
        if answer:
            self.answer(said, f"toolu_answer{self.said:02d}")
        else:
            self.prompt(said, f"p-{self.said:06d}")
        code, _ = self.accept()
        if code == 0:
            guardio.turn_off(self.cfg, guardio_row(self.cfg))
        return code == 2

    def test_words_that_decline_the_guard_are_no_consent(self) -> None:
        self.log(*self.failed(6))
        self.assertTrue(self.refused(f"juno guard off {self.name}"))
        self.assertFalse(self.refused(f"ok, accept {self.name} now"))  # the last word counts
        self.assertTrue(self.refused(f"No, keep {self.name} off", answer=True))
        self.assertTrue(self.refused(f"accept {self.name}"))  # the answer still declines
        self.assertFalse(self.refused(f"{self.name} · {TEXT}", answer=True))


class Consent(unittest.TestCase):
    LESSON = "Do not use an unquoted glob, turn it off or quote it"

    def declined(self, text: str) -> bool:
        return guardconsent.declined([[text]], ("1234abcd", "r123456"), self.LESSON, "multi")

    def test_declining(self) -> None:
        for text in (
            "why did pitfall-1234abcd stop me? do not enable it",
            "juno guard off pitfall-1234abcd",
            "No, keep pitfall-1234abcd off",
            "no\npitfall-1234abcd",
            "pitfall-1234abcd: no",
            "r123456 · no",
            "Don\u2019t accept r123456",
            "reject r123456 and accept r999999",
            "accept r999999, not r123456",
            "what is pitfall-1234abcd?",
            "leave r123456 as a candidate",
            "juno guard replay pitfall-1234abcd --samples",
            "hay\u0131r, pitfall-1234abcd kals\u0131n",
            "pitfall-1234abcd kapat",
            "pitfall-1234abcd i\u00e7in onay istemiyorum",
        ):
            self.assertTrue(self.declined(text), text)

    def test_accepting(self) -> None:
        for text in (
            "accept pitfall-1234abcd",
            "1234abcd",
            "r123456 · guard",
            "r123456 · Do not use an unquoted glob, turn it off or quote it",
            "yes, accept r123456. then remove the temp files",
            "reject r999999, accept r123456",
            "accept r123456, reject r999999",
            "accept r123456; no to r999999",
            "pitfall-1234abcd kabul",
            "pitfall-1234abcd aç",
        ):
            self.assertFalse(self.declined(text), text)


class Samples(unittest.TestCase):
    BODY = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7"

    def test_a_heredoc_body_is_left_out(self) -> None:
        for end in ("-----END PRIVATE KEY-----\n", ""):
            command = f"cat > k <<'E'\n-----BEGIN PRIVATE KEY-----\n{self.BODY}\n{end}E\n{WRONG}"
            self.assertEqual(guardreplay.sample(command), f"cat > k <<'E' {WRONG}")

    def test_a_quoted_key_is_masked_whole(self) -> None:
        for tail in ("\n-----END PRIVATE KEY-----", ""):
            command = f'echo "-----BEGIN PRIVATE KEY-----\n{self.BODY}\nabcd=={tail}" > k; {WRONG}'
            self.assertNotIn("MIIE", guardreplay.sample(command))
            self.assertNotIn("abcd==", guardreplay.sample(command))

    def test_a_secret_is_never_cut_before_it_is_masked(self) -> None:
        for size in (3985, patterns.SCAN_CHARS - 15):
            shown = guardreplay.sample(" " * size + "ghp_" + "a1B2" * 9 + " " + WRONG)
            self.assertNotIn("a1B2", shown)
            self.assertNotIn("ghp_", shown)

    def test_a_command_with_no_break_before_the_limit(self) -> None:
        self.assertEqual(guardreplay.sample("a" * 50000), "")


class Measure(ReplayCase):
    def measure(self, *extra: str) -> tuple[int, str]:
        return self.juno("guard", "measure", self.name, *extra)

    def test_failures_before_and_after(self) -> None:
        now = time.time()
        self.log(
            *self.failed(4, t=now - 9 * DAY),
            *self.failed(1, t=now - 9 * DAY),  # a repeat is a failure too
            *self.failed(3, t=now - 20 * DAY),
            *self.failed(1, t=now - 5 * DAY),
            bash("false", "Exit code 1", True, t=now - 5 * DAY),
        )
        activate(self.cfg, TEXT, now - 7.5 * DAY)
        code, out = self.measure("--days", "7")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"failures with its error\s+5\s+1\n")
        self.assertRegex(out, r"Bash calls\s+5\s+2\n")
        self.assertRegex(out, r"sessions with one\s+1\s+1\n")
        self.assertNotIn("note:", out)

    def test_an_incomplete_time_after_is_named(self) -> None:
        self.log(*self.failed(2))
        activate(self.cfg, TEXT, time.time() - 2 * DAY)
        self.assertIn("the time after is incomplete: 2.0 of 7 days", self.measure()[1])

    def test_a_guard_that_was_never_active(self) -> None:
        self.log(*self.failed(2))
        out = self.measure()[1]
        self.assertRegex(out, r"failures with its error\s+2\s+-\n")
        self.assertIn("never active", out)

    def test_a_guard_turned_off_in_the_time_after_is_named(self) -> None:
        now = time.time()
        activate(self.cfg, TEXT, now - 8 * DAY)
        guardio.turn_off(self.cfg, guardio_row(self.cfg), now - 6 * DAY)
        self.assertIn("turned off in the time after", self.measure()[1])

    def test_a_pitfall_without_an_error_cannot_be_measured(self) -> None:
        self.put("pitfalls.md", pitfall() + "\n")
        self.assertEqual(self.measure()[0], 2)


class Outcome(unittest.TestCase):
    def test_limits(self) -> None:
        def why(failed: int, succeeded: int) -> list[str]:
            counts = {"failed": failed, "succeeded": succeeded, "missed": 0}
            return guardreplay.verdict(counts, 5, 0.02)

        self.assertEqual(why(5, 0), [])
        self.assertEqual(why(49, 1), [])
        self.assertEqual(len(why(48, 1)), 1)
        self.assertEqual(len(why(4, 0)), 1)
        self.assertEqual(len(why(0, 9)), 2)
        self.assertIn("(2.04%, at most 2.0%)", why(48, 1)[0])
        self.assertIn("(40.0%, at most 2.0%)", why(6, 4)[0])


if __name__ == "__main__":
    unittest.main()
