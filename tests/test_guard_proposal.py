"""The session-end run proposes a guard for an error seen three times (#119)."""

import json
import os
import time
import unittest
from typing import Any
from unittest import mock

from juno.adapters import autosettle, guardio, guardpropose, guardreplayio, ledgerio, queues
from juno.core import candidates, errorkey, guardrecord, guards, pitfallfmt
from juno.core.guardreplay import Call
from tests.support.bashlog import NO_MATCH, bash, save
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.guardcase import PATTERN, TEXT, WRONG, pitfall
from tests.support.hooks import OTHER_SID, SID
from tests.support.write import WriteCase

DAY = 86400
SECRET = "ghp_" + "a1B2" * 9


class ErrorKey(unittest.TestCase):
    def test_the_same_error_with_other_names_has_one_key(self) -> None:
        keys = {
            errorkey.of(f"Exit code 1\n(eval):{n}: no matches found: {glob}")
            for n, glob in ((1, "--include=*.py"), (12, "src/*.ts"))
        }
        self.assertEqual(len(keys), 1)
        self.assertNotEqual(keys, {""})

    def test_other_errors_differ_and_short_ones_have_none(self) -> None:
        self.assertNotEqual(
            errorkey.of("no matches found: x*"), errorkey.of("command not found: x*")
        )
        for text in ("", "Exit code 1", "Exit code 2\n\n", "x: 12", "FAILED"):
            self.assertEqual(errorkey.of(text), "", text)


class Count(CardCase):
    def fail_call(self, error: str = NO_MATCH, sid: str = SID, **extra: Any) -> None:
        self.hook(
            "post_tool_use_failure",
            self.payload(
                "PostToolUseFailure",
                session_id=sid,
                tool_name="Bash",
                tool_input={"command": WRONG},
                error=error,
                **extra,
            ),
        )

    def test_the_hook_stores_a_hash_and_no_text(self) -> None:
        self.fail_call(NO_MATCH + f" {SECRET}")
        path = ledgerio.ledger_path(self.cfg(), SID)
        assert path
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("no matches", text)
        self.assertNotIn(SECRET, text)
        self.assertEqual(sum(self.seg().fail_keys.values()), 1)

    def test_interrupts_and_refusals_are_not_errors_of_a_command(self) -> None:
        self.fail_call("Permission to use Bash has been denied by the user")
        self.fail_call("some words here", is_interrupt=True)
        self.assertEqual(self.seg().fail_keys, {})

    def test_counts_add_up_over_sessions_and_a_second_run_changes_nothing(self) -> None:
        self.fail_call()
        self.fail_call(agent_id="agent-1")
        self.fail_call(sid=OTHER_SID)
        cfg = self.cfg()
        key, now = errorkey.of(NO_MATCH), time.time()
        self.assertEqual(guardpropose.sightings(cfg, self.seg(), now)[key], 2)
        self.assertEqual(guardpropose.sightings(cfg, self.seg(), now)[key], 2)
        self.assertEqual(guardpropose.sightings(cfg, self.seg(OTHER_SID), now)[key], 3)
        with open(guardpropose.path(cfg), encoding="utf-8") as handle:
            self.assertNotIn("matches", handle.read())
        self.assertEqual(os.stat(guardpropose.path(cfg)).st_mode & 0o777, 0o600)
        later = now + 31 * DAY
        self.assertEqual(guardpropose.sightings(cfg, self.seg(OTHER_SID), later)[key], 1)

    def test_a_broken_count_file_starts_again(self) -> None:
        self.fail_call()
        for text in ("{", '{"v": 1, "errors": []}', '{"v": 1, "errors": {"a": {"by": 3}}}'):
            with open(guardpropose.path(self.cfg()), "w", encoding="utf-8") as handle:
                handle.write(text)
            found = guardpropose.sightings(self.cfg(), self.seg(), time.time())
            self.assertEqual(found, {errorkey.of(NO_MATCH): 1})


class Proposal(Count):
    def setUp(self) -> None:
        super().setUp()
        self.write("pitfalls.md", "# Pitfalls\n\n" + pitfall(error="no matches found") + "\n")
        self.root = self.env["JUNO_CLAUDE_PROJECTS"]

    def session(self, count: int, output: str = NO_MATCH, command: str = WRONG) -> str:
        """`count` failed calls in the hook's ledger and in the transcript."""
        lines: list[str] = []
        for n in range(count):
            self.fail_call(output)
            lines += bash(f"{command} dir{n}", output, True, sid=SID)
        return save(self.root, f"p/{SID}.jsonl", lines)

    def end_run(self, transcript: str, data: dict[str, Any] | None = None) -> None:
        self.dirty()
        self.redirty()
        before = len(self.calls)
        row = self.run_card(with_extract(card(), data or {}), transcript=transcript)
        self.assertEqual((row["status"], len(self.calls)), ("ok", before + 1), row)

    def items(self, status: str = "pending") -> list[dict[str, Any]]:
        found = queues.read(self.cfg(), queues.RULES)
        return [i for i in found if candidates.is_guard(i) and i["status"] == status]

    def test_the_third_time_queues_one_proposal_with_the_past_commands(self) -> None:
        self.end_run(self.session(3))
        items = self.items()
        self.assertEqual(len(items), 1)
        self.assertEqual(sorted(items[0]["commands"]), [f"{WRONG} dir{n}" for n in range(3)])
        self.assertEqual((items[0]["failed"], items[0]["succeeded"]), (3, 0))
        self.assertFalse(items[0]["ready"])

    def test_a_transcript_that_reads_differently_from_the_hook_counts_too(self) -> None:
        lines = [x for n in range(3) for x in bash(f"{WRONG} dir{n}", NO_MATCH, True, sid=SID)]
        for _ in range(3):
            self.fail_call("some other words the hook was given")
        self.end_run(save(self.root, f"p/{SID}.jsonl", lines))
        self.assertEqual(len(self.items()), 1)

    def subagent(self, count: int) -> str:
        """Failures of a subagent only: its hook calls and its own transcript."""
        lines: list[str] = []
        for n in range(count):
            self.fail_call(agent_id="agent-1")
            lines += bash(f"{WRONG} dir{n}", NO_MATCH, True, sid=SID, sidechain=True)
        save(self.root, f"p/{SID}/subagents/agent-1.jsonl", lines)
        return save(self.root, f"p/{SID}.jsonl", bash("ls", "a", sid=SID))

    def test_failures_in_subagents_lead_to_a_proposal(self) -> None:
        self.end_run(self.subagent(4))
        self.assertEqual([i["failed"] for i in self.items()], [4])
        self.assertEqual(len(self.items()[0]["commands"]), 4)

    def test_a_key_in_a_failed_command_reaches_no_file_and_no_context(self) -> None:
        body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC"
        key = f"-----BEGIN PRIVATE KEY-----\n{body}\n"
        for command in (f"cat > k <<'E'\n{key}E\n{WRONG}", f"echo '{key}' > k; {WRONG}"):
            self.end_run(self.session(6, command=command))
            self.assertEqual(len(self.items()), 1)
            self.assertNotIn(body, json.dumps(self.items()))
            self.assertNotIn(body, self.calls[-1]["prompt"])
            start = self.payload("SessionStart", source="startup", session_id=OTHER_SID)
            self.assertNotIn(body, json.dumps(self.hook("session_start", start)))

    def test_a_short_secret_in_a_command_reaches_no_file_and_no_context(self) -> None:
        secret = "hunter2"
        command = f"PGPASSWORD={secret} mysql -p{secret}; curl -H 'Cookie: s={secret}' h; {WRONG}"
        self.end_run(self.session(6, command=command))
        self.assertEqual([i["failed"] for i in self.items()], [6])  # matched on the real text
        self.assertNotIn(secret, json.dumps(self.items()))
        start = self.payload("SessionStart", source="startup", session_id=OTHER_SID)
        self.assertNotIn(secret, json.dumps(self.hook("session_start", start)))

    def test_the_line_about_a_repeated_error_hides_a_short_secret(self) -> None:
        self.write("pitfalls.md", pitfall(guard="", error="no matches found") + "\n")
        secret = "hunter2"
        self.end_run(self.session(3, command=f"PGPASSWORD={secret} {WRONG}"))
        prompt = self.calls[-1]["prompt"]
        lines = [x for x in prompt.splitlines() if "· command:" in x]
        self.assertEqual(len(lines), 1)
        self.assertIn("command: PGPASSWORD=[masked]", lines[0])
        self.assertNotIn(secret, prompt)  # nor in the commands, the moments and the flows

    def test_a_partial_reading_alone_does_not_hold_the_proposal_back(self) -> None:
        def stop(cfg: Any, scan: Any, since: float, seconds: float) -> Any:
            for n in range(6):
                yield Call(SID, f"{WRONG} dir{n}", True, NO_MATCH, time.time(), False)
            scan.files, scan.read = 9, 1
            scan.partial = True

        with mock.patch.object(guardreplayio.transcriptscan, "calls", stop):
            self.end_run(self.session(3))
        item = self.items()[0]
        self.assertTrue(item["ready"])
        note = "only 1 of 9 transcripts were read in 15 s, newest first"
        self.assertIn(note, candidates.rules_nudge([item]))
        self.assertIn(note, candidates.guard_lines(item)[0])

    def test_the_model_hears_of_a_repeated_error_no_guard_covers(self) -> None:
        self.write("pitfalls.md", pitfall(guard="", error="no matches found") + "\n")
        self.end_run(self.session(2))
        self.assertNotIn(guardpropose.HINT, self.calls[-1]["prompt"])
        self.end_run(self.session(3), self.learned(guard=PATTERN))
        prompt = self.calls[-1]["prompt"]
        self.assertIn(guardpropose.HINT + "\n- (eval):1: no matches found", prompt)
        self.assertIn(f"command: {WRONG} dir2", prompt)
        self.assertEqual(self.guard_in_file(), [PATTERN])
        self.assertEqual(len(self.items()), 1)
        self.end_run(self.session(3))
        self.assertNotIn(guardpropose.HINT, self.calls[-1]["prompt"])  # a guard covers it now

    def test_the_model_can_guard_a_mistake_only_subagents_made(self) -> None:
        self.write("pitfalls.md", pitfall(guard="", error="no matches found") + "\n")
        self.end_run(self.subagent(3), self.learned(guard=PATTERN))
        self.assertIn(guardpropose.HINT, self.calls[-1]["prompt"])
        self.assertEqual(self.guard_in_file(), [PATTERN])
        self.assertEqual(len(self.items()), 1)

    def test_twice_is_not_enough(self) -> None:
        self.end_run(self.session(2))
        self.assertEqual(self.items(), [])

    def test_a_second_run_refreshes_the_one_item(self) -> None:
        self.end_run(self.session(3))
        self.end_run(self.session(6))
        items = self.items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["failed"], 6)
        self.assertTrue(items[0]["ready"])

    def test_the_commands_are_redacted(self) -> None:
        self.end_run(self.session(3, command=f"TOKEN={SECRET} {WRONG}"))
        self.assertEqual(len(self.items()), 1)
        self.assertNotIn(SECRET, json.dumps(self.items()))

    def test_a_pitfall_without_a_guard_or_that_does_not_match_gives_none(self) -> None:
        for guard in ("", "--exclude=x"):
            self.write("pitfalls.md", pitfall(guard=guard, error="no matches found") + "\n")
            self.end_run(self.session(3))
            self.assertEqual(self.items(), [], guard)

    def test_a_decided_or_turned_off_guard_is_not_proposed_again(self) -> None:
        self.end_run(self.session(3))
        queue = queues.read(self.cfg(), queues.RULES)
        queues.mark([i for i in queue if candidates.is_guard(i)], "rejected")
        queues.write(self.cfg(), queues.RULES, queue)
        self.end_run(self.session(6))
        self.assertEqual(self.items(), [])

    def test_a_rejected_guard_of_a_reworded_pitfall_is_not_proposed_again(self) -> None:
        self.end_run(self.session(3))
        queue = queues.read(self.cfg(), queues.RULES)
        queues.mark([i for i in queue if candidates.is_guard(i)], "rejected")
        queues.write(self.cfg(), queues.RULES, queue)
        self.write("pitfalls.md", pitfall(TEXT + " at all", error="no matches found") + "\n")
        self.end_run(self.session(6))
        self.assertEqual(self.items(), [])

    def test_a_changed_pattern_ends_the_active_time(self) -> None:
        cfg = self.cfg()
        row = guards.rows(self.read("pitfalls.md"), {}, "multi")[0]
        guardio.activate(cfg, row, {}, time.time() - DAY)
        self.end_run(self.session(1))
        self.assertIsNone(guardrecord.windows(guardio.load(cfg)[row.name])[0][1])
        wider = pitfall(guard=r"--include=\S*\*", error="no matches found")
        self.write("pitfalls.md", wider + "\n")
        self.end_run(self.session(1))
        self.assertIsNotNone(guardrecord.windows(guardio.load(cfg)[row.name])[0][1])
        found = guards.rows(self.read("pitfalls.md"), guardio.load(cfg), "multi")[0]
        self.assertEqual(found.status, "candidate")
        self.assertIn("changed after it was accepted", found.why)

    def test_an_active_or_turned_off_guard_is_not_proposed(self) -> None:
        cfg = self.cfg()
        row = guards.rows(self.read("pitfalls.md"), {}, "multi")[0]
        guardio.activate(cfg, row, {})
        self.end_run(self.session(3))
        self.assertEqual(self.items(), [])
        guardio.turn_off(cfg, guards.rows(self.read("pitfalls.md"), guardio.load(cfg), "multi")[0])
        self.end_run(self.session(6))
        self.assertEqual(self.items(), [])

    def test_a_guard_turned_off_and_reworded_is_not_proposed_again(self) -> None:
        cfg = self.cfg()
        row = guards.rows(self.read("pitfalls.md"), {}, "multi")[0]
        guardio.activate(cfg, row, {})
        guardio.turn_off(cfg, row)
        self.write("pitfalls.md", pitfall(TEXT + " at all", error="no matches found") + "\n")
        self.end_run(self.session(6))
        self.assertEqual(self.items(), [])

    def test_a_proposal_whose_pattern_changed_is_gone(self) -> None:
        self.end_run(self.session(3))
        self.write("pitfalls.md", pitfall(guard="--exclude=x") + "\n")
        self.end_run(self.session(0))
        self.assertEqual((len(self.items()), len(self.items("gone"))), (0, 1))

    def test_autonomy_never_settles_it(self) -> None:
        self.end_run(self.session(6))
        item = self.items()[0]
        self.assertEqual(autosettle.rule_kind(item), "guard")
        autosettle.run_pass(self.cfg(), self.seg())
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(guardio.load(self.cfg()), {})

    def test_an_error_in_the_proposal_leaves_the_card(self) -> None:
        with mock.patch.object(guardpropose, "propose", side_effect=ValueError):
            self.end_run(self.session(3))
        self.assertIn("refund rounding", self.handoff())

    def learned(self, **extra: Any) -> dict[str, Any]:
        item = {"text": TEXT, "evidence": "no matches found: --include=*.py", "triggers": []}
        return {"pitfalls": [{**item, **extra}]}

    def guard_in_file(self) -> list[str]:
        rows = [pitfallfmt.parse(x) for x in self.read("pitfalls.md").splitlines() if x[:2] == "- "]
        return [r.guard for r in rows if r]

    def test_the_model_may_give_a_new_pitfall_a_guard(self) -> None:
        self.write("pitfalls.md", "# Pitfalls\n")
        self.end_run(self.session(3), self.learned(guard=PATTERN))
        self.assertEqual(self.guard_in_file(), [PATTERN])
        self.assertEqual(len(self.items()), 1)

    def test_the_model_may_add_a_guard_to_an_existing_pitfall(self) -> None:
        self.write("pitfalls.md", pitfall(guard="", error="no matches found") + "\n")
        self.end_run(self.session(1), self.learned(guard=PATTERN))
        self.assertEqual(self.guard_in_file(), [PATTERN])

    def test_a_guard_that_matches_no_failed_command_is_dropped(self) -> None:
        for raw in ("--exclude=", "(foo", "", None, ["x"], r"'_'"):
            self.write("pitfalls.md", "# Pitfalls\n")
            self.end_run(self.session(1), self.learned(guard=raw))
            self.assertEqual(self.guard_in_file(), [""], raw)


class Settle(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = os.path.join(self.sb.root, "claude-projects")
        self.env["JUNO_CLAUDE_PROJECTS"] = self.root
        self.put("pitfalls.md", pitfall(error="no matches found") + "\n")
        self.row = guards.rows(self.get("pitfalls.md"), {}, "multi")[0]
        self.log(6)
        self.queue()

    def log(self, count: int) -> None:
        lines = [x for n in range(count) for x in bash(f"{WRONG} dir{n}", NO_MATCH, True)]
        save(self.root, "p/s-1.jsonl", lines)

    def queue(self) -> None:
        seg = ledgerio.fold(self.cfg, self.sid)
        item = guardpropose.item_of(self.cfg, seg, self.row, [], time.time())
        self.cid = item["id"]
        queues.write(self.cfg, queues.RULES, [item])

    def test_pending_lists_the_past_commands(self) -> None:
        out = self.juno("rule", "pending")[1]
        self.assertIn(f"{self.cid} · guard of {self.row.name}", out)
        self.assertIn(f"  $ {WRONG} dir0", out)
        self.assertIn("matched 6 failed and 0 successful", out)

    def test_accept_needs_the_users_choice_and_turns_the_guard_on(self) -> None:
        code, out = self.juno("rule", "accept", self.cid)
        self.assertEqual(code, 2)
        self.assertIn(f"one option being `{self.cid} \u00b7 Accept the guard`", out)
        self.answer(f"{self.cid} · Accept the guard")
        code, out = self.juno("rule", "accept", self.cid)
        self.assertEqual(code, 0, out)
        self.assertEqual(guardio.load(self.cfg)[self.row.name]["status"], "active")
        self.assertEqual(queues.pending(self.cfg, queues.RULES), [])

    def test_accept_replays_again_and_refuses_outside_the_limits(self) -> None:
        self.answer(f"{self.cid} · Accept the guard")
        self.log(2)
        code, out = self.juno("rule", "accept", self.cid)
        self.assertEqual(code, 2)
        self.assertIn("the history is too small", out)
        self.assertEqual(guardio.load(self.cfg), {})
        self.assertEqual(len(queues.pending(self.cfg, queues.RULES)), 1)

    def test_a_guard_that_changed_since_is_refused(self) -> None:
        self.answer(f"{self.cid} · Accept the guard")
        self.put("pitfalls.md", pitfall(guard=PATTERN + "p", error="no matches found") + "\n")
        self.assertEqual(self.juno("rule", "accept", self.cid)[0], 2)
        self.assertEqual(guardio.load(self.cfg), {})

    def test_reject_keeps_it_a_candidate(self) -> None:
        self.answer(f"{self.cid} · Accept the guard")
        self.assertEqual(self.juno("rule", "reject", self.cid)[0], 0)
        self.assertEqual(queues.pending(self.cfg, queues.RULES), [])
        with open(queues.path(self.cfg, queues.RULES), encoding="utf-8") as handle:
            self.assertNotIn("dir0", handle.read())  # a decided item keeps no command
        self.assertEqual(guardio.load(self.cfg), {})

    def test_accepting_by_pitfall_id_settles_the_item(self) -> None:
        self.answer(f"accept {self.row.name}")
        self.assertEqual(self.juno("guard", "accept", self.row.name)[0], 0)
        self.assertEqual(queues.pending(self.cfg, queues.RULES), [])

    def test_the_start_nudge_asks_only_for_a_ready_one(self) -> None:
        items = queues.pending(self.cfg, queues.RULES)
        said = candidates.rules_nudge(items)
        self.assertIn(self.cid, said)
        self.assertIn("dir0", said)
        self.assertEqual(candidates.rules_nudge([{**items[0], "ready": False}]), "")
        self.assertEqual(candidates.ordinary_pending(items), [])


if __name__ == "__main__":
    unittest.main()
