"""#75: a full threads.md is visible, a dropped thread is held, and the file can drain."""

import json
import time
import unittest

from juno.adapters import queues, threadwatch
from juno.core import candidates, staged, threadscan
from tests.support.hooks import HookCase
from tests.support.write import WriteCase
from tests.test_autonomy import Case
from tests.test_extract import ExtractCase

TODAY = time.strftime("%Y-%m-%d")


def threads(count: int, day: str = TODAY, first: str = "") -> str:
    rows = [f"- [t{n}] open question number {n} about things · since {day}" for n in range(count)]
    return "# Threads\n\n" + (first + "\n" if first else "") + "\n".join(rows) + "\n"


def held_item(cid: str, text: str, tag: str = "app") -> candidates.Item:
    return {
        "id": cid, "kind": staged.KIND, "verb": "thread add", "status": "pending", "t": time.time(),
        "fields": {"tag": [tag], "text": text}, "target": tag, "reason_kind": "cap",
        "cap": "file", "anchor": "segment abcd1234", "sid": "s", "seg8": "abcd1234",
    }  # fmt: skip


class CardDrops(ExtractCase):
    def test_a_full_file_counts_cap_and_holds_both_texts(self) -> None:
        self.write("threads.md", threads(30))
        self.start()
        opens = [
            {"tag": "billing-api", "text": "Ask finance about half-cent refunds"},
            {"tag": "billing-api", "text": "Check how refunds round in the monthly report"},
        ]
        row = self.ext(threads={"open": opens})
        self.assertEqual(row["threads"]["dropped_reasons"], {"cap": 2})
        self.assertEqual(row["threads"]["dropped"], 2)
        self.assertEqual(self.sections(row)["threads"], "dropped:cap")
        held = staged.held(queues.pending(self.cfg(), queues.RULES))
        self.assertEqual(
            sorted(i["fields"]["text"] for i in held), sorted(o["text"] for o in opens)
        )
        self.assertEqual({i["cap"] for i in held}, {"file"})

    def test_a_second_open_with_room_is_dropped_as_count(self) -> None:
        self.write("threads.md", threads(3))
        self.start()
        opens = [
            {"tag": "billing-api", "text": "Ask finance about half-cent refunds"},
            {"tag": "billing-api", "text": "Check how refunds round in the monthly report"},
        ]
        row = self.ext(threads={"open": opens})
        self.assertEqual(row["threads"]["dropped_reasons"], {"count": 1})
        self.assertEqual(staged.held(queues.pending(self.cfg(), queues.RULES)), [])


class Queue(unittest.TestCase):
    def test_held_threads_have_their_own_slots_and_skip_near_duplicates(self) -> None:
        queue = [
            {"id": f"r{n}", "kind": staged.KIND, "verb": "note", "status": "pending", "sid": "x"}
            for n in range(staged.PENDING_CAP)
        ]
        one = held_item("r-a", "Ask finance about the half-cent refunds in the March report")
        self.assertEqual(staged.add(queue, one, "s1", 1.0), ("queued", ""))
        again = held_item("r-b", "Ask finance about half-cent refunds in the March report")
        self.assertEqual(staged.add(queue, again, "s2", 1.0), ("known", "r-a"))

    def test_a_held_thread_is_not_offered_but_named_at_start(self) -> None:
        item = {**held_item("r-a", "Ask finance about half-cent refunds"), "auto_failed": True}
        self.assertEqual(staged.nudge([item]), "")
        text = staged.held_nudge(30, 30, [item])
        self.assertIn("threads.md near cap: 30 of 30", text)
        self.assertIn("r-a · [app] Ask finance about half-cent refunds", text)
        self.assertEqual(staged.held_nudge(27, 30, []), "")
        self.assertIn("near cap: 28 of 30", staged.held_nudge(28, 30, []))


class Start(HookCase):
    def context_at_start(self) -> str:
        out = self.hook(
            "session_start", self.payload("SessionStart", source="startup"),
            env={"JUNO_TEST_INTERACTIVE": "1"},
        )  # fmt: skip
        return str((out or {}).get("hookSpecificOutput", {}).get("additionalContext", ""))

    def test_near_cap_line_from_28(self) -> None:
        self.write("threads.md", threads(28))
        self.assertIn("threads.md near cap: 28 of 30", self.context_at_start())

    def test_no_line_below_28(self) -> None:
        self.write("threads.md", threads(27))
        self.assertNotIn("near cap", self.context_at_start())


class Drain(WriteCase):
    def test_a_full_file_proposes_the_three_oldest_and_skips_kept(self) -> None:
        old = "- [app] the oldest question of them all here · since 2026-12-01"
        self.put("threads.md", threads(29, first=old))
        kept = {"id": candidates.thread_id(old), "line": old, "status": "kept", "t": 1.0}
        kept["decided_t"] = time.time()
        self.seed_queue(queues.THREADS, [kept])
        threadwatch.scan(self.cfg)
        code, out = self.juno("thread", "pending", "--json")
        self.assertEqual(code, 0, out)
        lines = [i["line"] for i in json.loads(out)]
        rest = [x for x in threads(29).splitlines() if x.startswith("- ")]
        self.assertEqual(sorted(lines), sorted(rest[:3]))
        self.assertNotIn(old, lines)

    def test_same_ticket_and_check_merge(self) -> None:
        first = "Confirm that ABC-12 AC5 passes on staging after the deploy"
        self.put("threads.md", f"# Threads\n\n- [ABC-12] {first} · since 2026-12-10\n")
        code, out = self.juno(
            "thread", "add", "--tag", "ABC-12", "Verify AC5 of ABC-12 once the release job ran"
        )
        self.assertEqual(code, 0, out)
        rows = [x for x in self.get("threads.md").splitlines() if x.startswith("- ")]
        self.assertEqual(
            rows, ["- [ABC-12] Verify AC5 of ABC-12 once the release job ran · since 2026-12-10"]
        )
        old = f"- [ABC-12] {first} · since 2026-12-10"
        self.assertIn(f"now in the archive:\n  {old}", out)
        month = time.strftime("%Y-%m")
        self.assertIn(f"{old} · replaced ", self.get(f"archive/decayed/forgotten-{month}.md"))

    def test_a_ticket_tag_counts_as_the_key(self) -> None:
        first = "Confirm that AC5 passes on staging after the deploy"
        self.put("threads.md", f"# Threads\n\n- [ABC-12] {first} · since 2026-12-10\n")
        code, out = self.juno("thread", "add", "--tag", "ABC-12", "Verify AC5 once the job ran")
        self.assertEqual(code, 0, out)
        rows = [x for x in self.get("threads.md").splitlines() if x.startswith("- ")]
        self.assertEqual(rows, ["- [ABC-12] Verify AC5 once the job ran · since 2026-12-10"])

    def test_same_ticket_other_check_stays_apart(self) -> None:
        self.assertFalse(threadscan.same_check("ABC-12 AC5 on staging", "ABC-12 AC6 on staging"))
        self.assertFalse(threadscan.same_check("ABC-12 rollout", "ABC-12 rollback plan"))
        self.assertTrue(threadscan.same_check("ABC-12 AC 5 open", "check AC5 for ABC-12"))
        self.assertFalse(threadscan.same_check("ABC-12 AC5 and AC6 open", "check AC5 for ABC-12"))


class SessionDrain(Case):
    def threads_md(self) -> str:
        return self.read("threads.md")

    def test_a_full_file_candidate_is_asked_never_closed_by_itself(self) -> None:
        self.write("threads.md", threads(30))
        line = threads(30).splitlines()[2]
        signal = f"{threadscan.FULL_SIGNAL} (30 of 30): an oldest thread"
        self.seed(queues.THREADS, {**self.thread_item(line), "signals": [signal]})
        context = self.start()
        self.assertIn(line, self.threads_md())
        self.assertEqual(self.statuses(queues.THREADS)[candidates.thread_id(line)], "pending")
        self.assertIn("thread close candidates", context)

    def test_a_held_thread_waits_and_is_written_once_a_slot_frees(self) -> None:
        self.write("threads.md", threads(30))
        text = "Ask finance about half-cent refunds in the report"
        self.seed(queues.RULES, held_item("rabc123", text))
        context = self.start()
        self.assertNotIn(text, self.threads_md())
        self.assertEqual(self.statuses(queues.RULES)["rabc123"], "pending")
        self.assertIn("threads.md near cap: 30 of 30", context)
        self.assertIn(text, context)
        self.assertNotIn("Juno staged writes", context)  # never put to the approval question
        self.write("threads.md", threads(29))  # the user closed one
        self.start()
        self.assertIn(f"- [app] {text} · since", self.threads_md())
        self.assertEqual(self.statuses(queues.RULES)["rabc123"], "accepted")


if __name__ == "__main__":
    unittest.main()
