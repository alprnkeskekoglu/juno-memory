import json
import os
import time
import unittest
from typing import Any
from unittest import mock

from juno.adapters import (
    cardrun,
    firesio,
    judgeio,
    judgeview,
    learnio,
    reportio,
    topicsio,
    usageio,
)
from juno.adapters.learnkinds import judgements
from juno.cmd import doctor_judge
from juno.core import isoweek, judge, report, reportfmt, routing
from tests.support.cardcase import SID, CardCase, card, with_extract
from tests.support.write import WriteCase

NOW = 1_790_000_000.0
PITFALL = "- {} · triggers: {} · evidence; segment abcd1234 · 2026-01-01\n"
KNOWLEDGE = "---\ntitle: Push facts\ntriggers: zebra push\n---\nThe remote needs a token.\n"
TOPIC = (
    "# Rules: topic:git\ntriggers: zebra push, giraffe\n"
    '- 2026-01-01 · Never force · src: user abcd1234 · "q"\n'
)
COMMAND = "zebra push --force origin x"


def counts(**over: int) -> dict[str, Any]:
    return {"sha": "s", "rel": "r", "shown": 0, "used": 0, "not_relevant": 0, "contradicted": 0} | {
        "sids": {},
        **over,
    }


class Rules(unittest.TestCase):
    def test_twenty_not_relevant_without_a_use_mute(self) -> None:
        self.assertEqual(judge.mute_reason(counts(shown=20, not_relevant=20)), judge.NOT_RELEVANT)
        self.assertEqual(judge.mute_reason(counts(shown=30, not_relevant=19)), "")

    def test_nineteen_not_relevant_and_one_used_do_not_mute(self) -> None:
        self.assertEqual(judge.mute_reason(counts(shown=20, not_relevant=19, used=1)), "")
        self.assertEqual(judge.mute_reason(counts(shown=25, not_relevant=24, used=1)), "")

    def test_four_sessions_all_contradicted_do_not_mute(self) -> None:
        self.assertEqual(judge.mute_reason(counts(shown=4, contradicted=4)), "")

    def test_five_sessions_three_contradicted_one_used_mute(self) -> None:
        entry = counts(shown=5, contradicted=3, used=1)
        self.assertEqual(judge.mute_reason(entry), judge.HARMFUL)
        self.assertEqual(judge.mute_reason(counts(shown=5, contradicted=2, used=2)), "")

    def test_a_shown_item_without_a_judgement_changes_no_counter(self) -> None:
        entry = judge.fresh("s", "r")
        self.assertFalse(judge.note(entry, "s1", "", NOW))
        self.assertEqual((entry["shown"], judge.judged(entry)), (1, 0))

    def test_a_session_counts_once(self) -> None:
        entry = judge.fresh("s", "r")
        self.assertTrue(judge.note(entry, "s1", judge.NOT_RELEVANT, NOW))
        self.assertFalse(judge.note(entry, "s1", judge.USED, NOW))
        self.assertEqual((entry["shown"], entry["used"], entry["not_relevant"]), (1, 0, 1))

    def test_the_judge_is_trusted_from_fifty_labels_at_nine_in_ten(self) -> None:
        def labels(right: int, wrong: int) -> dict[str, dict[str, Any]]:
            said = [judge.NOT_RELEVANT] * right + [judge.USED] * wrong
            return {str(i): {"judge": judge.NOT_RELEVANT, "label": w} for i, w in enumerate(said)}

        self.assertTrue(judge.trusted(labels(45, 5)))
        self.assertFalse(judge.trusted(labels(44, 6)))
        self.assertFalse(judge.trusted(labels(49, 0)))
        others = {f"o{i}": {"judge": judge.USED, "label": judge.USED} for i in range(60)}
        self.assertFalse(judge.trusted(others))

    def test_the_prompt_section_stays_under_its_share_for_any_digest(self) -> None:
        items = [judge.Item(f"pitfall-{i}", "pitfalls.md", "x" * 400, "s") for i in range(40)]
        for size in (0, 2000, 8000, 16000):
            lines = judge.item_lines(items, "d" * size)
            added = len(judge.INSTRUCTION) + len(judge.HEAD) + sum(len(x) + 1 for _, x in lines)
            self.assertLessEqual(len(lines), judge.MAX_ITEMS)
            if lines:
                self.assertLess(added / (judge.PROMPT_FIXED + size + added), 0.1, size)
        self.assertGreaterEqual(len(judge.item_lines(items, "d" * 16000)), 8)


class SessionEnd(CardCase):
    """What the card run asks, accepts and stores."""

    def setUp(self) -> None:
        super().setUp()
        judgements.ASKED.clear()  # another test module may have built a prompt and stopped there
        self.write(
            "pitfalls.md", "# Pitfalls\n\n" + PITFALL.format("Push needs a remote", "--force")
        )
        self.write("knowledge/push.md", KNOWLEDGE)
        self.write("rules/topics/git.md", TOPIC)
        old = time.time() - 3600
        for rel in ("pitfalls.md", "knowledge/push.md", "rules/topics/git.md"):
            os.utime(self.vp(rel), (old, old))

    def fire(self, sid: str = SID, **extra: Any) -> None:
        payload = self.payload(
            "PreToolUse",
            session_id=sid,
            tool_name="Bash",
            tool_input={"command": COMMAND},
            tool_use_id="t1",
            **extra,
        )
        self.hook("pre_tool_use", payload)

    def ids(self) -> dict[str, str]:
        """Item name -> the id the prompt lists it under."""
        return {i.name: judge.short_id(i.name) for i in judgeio.shown(self.cfg(), SID)}

    def answer(self, words: list[str]) -> str:
        found = dict(zip(sorted(self.ids().values()), words, strict=True))
        return with_extract(card(), {judgements.KEY: found})

    def rows(self) -> list[dict[str, Any]]:
        return usageio.read_judgements(self.sb.state)

    def test_three_injected_items_get_one_judgement_each(self) -> None:
        self.dirty()
        self.fire()
        row = self.run_card(self.answer(["used", "not_relevant", "contradicted"]))
        self.assertEqual(self.sections(row)["judgements"], "ok")
        self.assertEqual(
            sorted(r["ev"] for r in self.rows()),
            ["judged_contradicted", "judged_not_relevant", "judged_used"],
        )
        self.assertEqual({r["item"] for r in self.rows()}, set(self.ids()))
        self.assertEqual({r["sid8"] for r in self.rows()}, {SID[:8]})
        prompt = self.calls[0]["prompt"]
        for item_id in self.ids().values():
            self.assertIn(f"{item_id}: ", prompt)
        self.assertIn("The remote needs a token.", prompt)

    def test_an_item_shown_twice_gets_one_judgement_per_session(self) -> None:
        self.dirty()
        self.fire()
        self.run_card(self.answer(["used"] * 3))
        self.hook("session_start", self.payload("SessionStart", source="compact"))
        self.redirty()
        self.fire()
        self.assertEqual(len([r for r in firesio.rows(self.cfg()) if r["sid"] == SID]), 6)
        self.run_card(self.answer(["not_relevant"] * 3))
        self.assertNotIn(judge.HEAD, self.calls[1]["prompt"])
        self.assertEqual([r["ev"] for r in self.rows()], ["judged_used"] * 3)
        for entry in judgeio.counters(self.cfg()).values():
            self.assertEqual((entry["shown"], entry["used"], entry["not_relevant"]), (1, 1, 0))

    def test_unlisted_ids_and_other_words_are_dropped(self) -> None:
        self.dirty()
        self.fire()
        first = min(self.ids().values())
        found = {first: "useful", "nfffff": "used", "x": 3}
        row = self.run_card(with_extract(card(), {judgements.KEY: found}))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.sections(row)["judgements"], "dropped:invalid")

    def test_silence_counts_the_session_but_judges_nothing(self) -> None:
        self.dirty()
        self.fire()
        self.run_card(with_extract(card(), {}))
        self.assertEqual(self.rows(), [])
        found = judgeio.counters(self.cfg())
        self.assertEqual({(e["shown"], judge.judged(e)) for e in found.values()}, {(1, 0)})

    def test_a_session_without_an_end_run_gives_no_judgement(self) -> None:
        self.dirty()
        self.fire()
        self.assertEqual((self.rows(), judgeio.counters(self.cfg())), ([], {}))

    def test_nothing_injected_leaves_the_prompt_unchanged(self) -> None:
        self.dirty()
        self.run_card(with_extract(card(), {}))
        self.assertNotIn(judgements.KEY, self.calls[0]["prompt"])

    def test_a_subagents_items_are_not_judged(self) -> None:
        self.dirty()
        self.fire(agent_id="agent-1")
        self.assertEqual(judgeio.shown(self.cfg(), SID), [])

    def test_the_judge_can_be_turned_off(self) -> None:
        self.set_config("[judge]\nenabled = false\n")
        self.dirty()
        self.fire()
        self.run_card(with_extract(card(), {}))
        self.assertNotIn(judge.HEAD, self.calls[0]["prompt"])
        self.assertEqual(judgeio.counters(self.cfg()), {})

    def test_a_file_changed_after_it_was_shown_is_not_judged(self) -> None:
        self.dirty()
        self.fire()
        later = time.time() + 60
        os.utime(self.vp("knowledge/push.md"), (later, later))
        self.assertNotIn("knowledge-push", self.ids())

    def test_item_text_is_redacted_in_the_prompt(self) -> None:
        token = "ghp_" + "a" * 36
        self.write("knowledge/push.md", KNOWLEDGE.replace("a token", token))
        old = time.time() - 3600
        os.utime(self.vp("knowledge/push.md"), (old, old))
        self.dirty()
        self.fire()
        self.run_card(with_extract(card(), {}))
        self.assertIn(judge.HEAD, self.calls[0]["prompt"])
        self.assertNotIn(token, self.calls[0]["prompt"])

    def test_the_added_prompt_is_under_a_tenth_and_reported_per_run(self) -> None:
        self.write(
            "pitfalls.md",
            "".join(PITFALL.format(f"Lesson {n} " + "word " * 40, "--force") for n in range(3)),
        )
        for n in range(12):
            text = KNOWLEDGE.replace("The remote", f"Remote {n} " + "word " * 60)
            self.write(f"knowledge/push{n}.md", text)
            old = time.time() - 3600
            os.utime(self.vp(f"knowledge/push{n}.md"), (old, old))
        self.dirty()
        self.fire()
        cfg, seg = self.cfg(), self.seg()
        targets = routing.card_targets(seg)
        for size in (6000, 16000):
            digest = "step done\n" * (size // 10)

            args = (seg, targets, digest, "2026-01-01 00:00", False, True)
            whole = len(cardrun.prompt_for(cfg, *args))
            with mock.patch.object(judgements, "listed", return_value=([], [])):
                plain = len(cardrun.prompt_for(cfg, *args))
            self.assertGreater(whole, plain)
            self.assertLess((whole - plain) / whole, 0.1)
            self.assertLess((whole - plain) / plain, 0.1)
        row = self.run_card(with_extract(card(), {}))
        self.assertGreater(row["prompt_chars"], 5000)
        self.assertGreater(row["judgements"]["listed"], 0)
        self.assertLess(row["judgements"]["chars"] / row["prompt_chars"], 0.1)

    def test_a_replayed_extract_without_a_prompt_still_reads_the_list(self) -> None:
        self.dirty()
        self.fire()
        raw = json.dumps({judgements.KEY: {min(self.ids().values()): "used"}})
        learnio.apply(self.cfg(), self.seg(), raw, "", [])
        self.assertEqual([r["ev"] for r in self.rows()], ["judged_used"])


class Weekly(WriteCase):
    """Counters, muting, undo, labels and the reports."""

    def setUp(self) -> None:
        super().setUp()
        self.put("pitfalls.md", "# Pitfalls\n\n" + PITFALL.format("Push needs a remote", "--force"))
        self.put("knowledge/push.md", KNOWLEDGE)
        self.put("rules/topics/git.md", TOPIC)
        self.pitfall = next(n for n in self.names() if n.startswith("pitfall-"))

    def names(self) -> list[str]:
        return [str(e[0]) for e in topicsio.index(self.cfg)]

    def mute_on(self, right: int = 50) -> None:
        self.set_config("[judge]\nmute = true\n")
        judgeio.add_labels(
            self.cfg,
            {
                f"j{i}": {"judge": judge.NOT_RELEVANT, "label": judge.NOT_RELEVANT}
                | ({} if i < right else {"label": judge.USED})
                for i in range(50)
            },
        )

    def judged(self, name: str, *words: str) -> None:
        item = judgeio.items(self.cfg, [name])[name]
        start = judgeio.counters(self.cfg).get(name, {}).get("shown", 0)
        for i, word in enumerate(words):
            sid = f"{start + i:08x}-0000-4000-8000-000000000000"
            answers = {name: word} if word else {}
            judgeio.record(self.cfg, sid, [item], answers, NOW + i)

    def shown(self, sid: str) -> str:
        return topicsio.for_text(self.cfg, sid, None, COMMAND, 9000, execs=frozenset({"zebra"}))

    def run_id(self) -> str:
        found = judgeio.muted(self.cfg)
        return str(next(iter(found.values()))["run"]) if found else ""

    def test_the_weekly_run_mutes_and_undo_restores(self) -> None:
        self.mute_on()
        self.judged(self.pitfall, *["not_relevant"] * 20)
        self.assertIn("Push needs a remote", self.shown("before"))
        before = self.get("pitfalls.md")
        code, out = self.juno("report")
        self.assertEqual(code, 0, out)
        self.assertEqual(set(judgeio.muted(self.cfg)), {self.pitfall})
        self.assertNotIn("Push needs a remote", self.shown("after"))
        self.assertIn("Never force", self.shown("after-2"))
        self.assertEqual(self.get("pitfalls.md"), before)
        run = self.run_id()
        code, out = self.juno("undo", "--run", run)
        self.assertEqual(code, 0, out)
        self.assertIn("1 muted items are shown again", out)
        self.assertIn("Push needs a remote", self.shown("restored"))
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")  # the user's undo stands
        self.assertEqual(self.juno("undo", "--run", run)[0], 2)

    def test_search_still_finds_a_muted_item(self) -> None:
        self.mute_on()
        self.judged("knowledge-push", *["not_relevant"] * 20)
        judgeio.weekly(self.cfg, NOW)
        self.assertNotIn("Push facts", self.shown("s1"))
        code, out = self.juno("search", "remote needs a token")
        self.assertEqual(code, 0, out)
        self.assertIn("knowledge/push.md", out)

    def test_an_item_with_one_use_is_not_muted(self) -> None:
        self.mute_on()
        self.judged(self.pitfall, "used", *["not_relevant"] * 19)
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")

    def test_harmful_items_are_muted_after_five_sessions_and_listed_by_doctor(self) -> None:
        self.mute_on()
        self.judged(self.pitfall, *["contradicted"] * 4)
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")
        self.judged("knowledge-push", *["contradicted"] * 3, "used", "")
        before = self.get("knowledge/push.md")
        self.assertTrue(judgeio.weekly(self.cfg, NOW).startswith(judge.RUN_PREFIX))
        self.assertEqual(set(judgeio.muted(self.cfg)), {"knowledge-push"})
        self.assertEqual(self.get("knowledge/push.md"), before)
        text = "\n".join(d for _, _, d in doctor_judge.checks(self.cfg))
        self.assertIn(
            "muted (harmful; shown in 5 sessions: 1 used, 0 not relevant, 3 contradicted)", text
        )

    def test_an_edit_restarts_the_counters_and_shows_the_item_again(self) -> None:
        self.mute_on()
        self.judged("knowledge-push", *["contradicted"] * 5)
        judgeio.weekly(self.cfg, NOW)
        self.assertNotIn("Push facts", self.shown("s1"))
        self.put("knowledge/push.md", KNOWLEDGE.replace("a token", "a signed token"))
        self.assertIn("a signed token", self.shown("s2"))
        self.judged("knowledge-push", "used")
        entry = judgeio.counters(self.cfg)["knowledge-push"]
        self.assertEqual((entry["shown"], entry["contradicted"]), (1, 0))

    def test_bookkeeping_fields_do_not_restart_the_counters(self) -> None:
        sha = judgeio.items(self.cfg, ["knowledge-push"])["knowledge-push"].sha
        text = KNOWLEDGE.replace("---\nThe", "updated: 2026-02-02\nverified: 2026-02-02\n---\nThe")
        self.put("knowledge/push.md", text + "\nLinks: [[git]] (why)\n")
        self.assertEqual(judgeio.items(self.cfg, ["knowledge-push"])["knowledge-push"].sha, sha)

    def test_a_rule_topic_is_never_muted_only_narrower_triggers_are_proposed(self) -> None:
        self.mute_on()
        self.judged("topic-git", *["not_relevant"] * 25)
        firesio.record(self.cfg, "topic-git", "zebra push", sid="s1")
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")
        self.assertIn("Never force", self.shown("s1"))
        view = judgeview.state(self.cfg, {"topic-git": "zebra push"})
        self.assertEqual((view["muted"], view["due"]), ([], []))
        self.assertIn("triggers: giraffe (without `zebra push`", view["topics"][0]["proposal"])

    def test_a_forged_mute_row_cannot_hide_a_rule_topic(self) -> None:
        self.mute_on()
        item = judgeio.items(self.cfg, ["topic-git"])["topic-git"]
        judgeio.save(self.cfg, judgeio.MUTES_FILE, {"muted": {"topic-git": {"sha": item.sha}}})
        self.assertIn("Never force", self.shown("s1"))

    def test_muting_is_off_by_default_and_only_listed(self) -> None:
        self.judged(self.pitfall, *["not_relevant"] * 20)
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")
        self.assertIn("Push needs a remote", self.shown("s1"))
        text = "\n".join(d for _, _, d in doctor_judge.checks(self.cfg))
        self.assertIn("would be muted (not relevant; shown in 20 sessions", text)

    def test_muting_waits_for_a_judge_precision_of_nine_in_ten(self) -> None:
        self.mute_on(right=44)
        self.judged(self.pitfall, *["not_relevant"] * 20)
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")
        self.assertIn("44 of 50 (0.88)", judge.precision_line(judgeio.labels(self.cfg)))

    def test_mutes_are_lifted_when_the_precision_falls(self) -> None:
        self.mute_on()
        self.judged(self.pitfall, *["not_relevant"] * 20)
        self.assertTrue(judgeio.weekly(self.cfg, NOW))
        worse = {f"k{i}": {"judge": judge.NOT_RELEVANT, "label": judge.USED} for i in range(20)}
        judgeio.add_labels(self.cfg, worse)
        judgeio.weekly(self.cfg, NOW)
        self.assertEqual(judgeio.muted(self.cfg), {})
        self.assertIn("Push needs a remote", self.shown("s1"))

    def test_autonomy_off_mutes_nothing(self) -> None:
        self.mute_on()
        self.set_config("[autonomy]\nauto = false\n")
        self.judged(self.pitfall, *["not_relevant"] * 20)
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")

    def test_the_first_reply_names_the_mute_and_its_undo(self) -> None:
        self.mute_on()
        self.assertIsNone(judgeview.notice(self.cfg))
        self.judged(self.pitfall, *["not_relevant"] * 20)
        run = judgeio.weekly(self.cfg, NOW)
        notice = judgeview.notice(self.cfg)
        assert notice is not None
        self.assertIn(f"`juno undo --run {run}`", notice.line)
        self.assertIn("In your first reply", notice.line)
        judgeio.restore(self.cfg, run)
        self.assertIsNone(judgeview.notice(self.cfg))

    def test_broken_state_files_mute_nothing_and_fail_nothing(self) -> None:
        self.mute_on()
        for name in (judgeio.STATE_FILE, judgeio.MUTES_FILE, judgeio.LABELS_FILE):
            for text in ("{broken", '{"items": {"a": 1}, "muted": [], "labels": 3}', "[]"):
                self.body_file(text, name)
                self.assertIn("Push needs a remote", self.shown(f"s-{name}-{len(text)}"))
        self.assertEqual(judgeio.weekly(self.cfg, NOW), "")
        self.assertEqual(doctor_judge.checks(self.cfg), [])

    def test_a_call_without_a_mute_reads_no_state(self) -> None:
        self.body_file("{broken", judgeio.MUTES_FILE)
        self.assertEqual(judgeio.muted(self.cfg), {})  # the switch is off: not even opened

    def test_judgement_rows_are_no_reads_and_survive_the_prune(self) -> None:
        self.judged("knowledge-push", "used")
        usageio.append(self.sb.state, self.sid, ["knowledge/push.md"], "read")
        self.assertEqual([r["ev"] for r in usageio.read_rows(self.sb.state)], ["read"])
        path = usageio.path(self.sb.state)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"t": 1.0, "sid8": "s", "rel": "a.md", "ev": "read"}) + "\n")
        usageio.prune(self.sb.state, 365, time.time())
        self.assertEqual(len(usageio.read_judgements(self.sb.state)), 1)
        self.assertEqual(len(usageio.read_rows(self.sb.state)), 1)

    def test_the_weekly_report_lists_noise_and_the_lowest_used_share(self) -> None:
        self.judged("knowledge-push", "used", *["not_relevant"] * 5)
        self.judged(self.pitfall, *["not_relevant"] * 6)
        for n in range(4):
            firesio.record(self.cfg, "knowledge-push", "zebra push", sid=f"s{n}")
        firesio.record(self.cfg, self.pitfall, "--force", sid="s1")
        now = time.time()
        label = isoweek.last_week(now + 7 * 86400)
        raw = reportio.collect(self.cfg, label, now, [], {}, [])
        raw["judge"]["runs"] = [{"judgements": {"chars": 900}, "prompt_chars": 18000}]
        lines = reportfmt.render(report.build(raw)).splitlines()
        low = next(i for i, x in enumerate(lines) if x.startswith("- lowest used share"))
        most = next(i for i, x in enumerate(lines) if x.startswith("- most injections"))
        self.assertIn("4 injections, used in 1 of 6: knowledge/push.md", lines[most + 1])
        self.assertIn("1 injections, used in 0 of 6: pitfalls.md", lines[low + 1])
        self.assertIn("5.0% on average", "\n".join(lines))

    def test_labels_need_the_users_own_id_and_give_the_precision(self) -> None:
        self.judged(self.pitfall, "not_relevant", "not_relevant", "used")
        code, out = self.juno("judge", "list", "--json")
        self.assertEqual(code, 0, out)
        rows = json.loads(out)
        self.assertEqual(len(rows), 3)
        self.assertFalse([r for r in rows if "judge" in r or "ev" in r])  # the answer stays hidden
        self.assertNotIn("judged_", out)
        first = rows[0]["id"]
        code, out = self.juno("judge", "label", f"{first}=used")
        self.assertEqual(code, 2)
        self.assertIn("did not label", out)
        self.prompt(f"{first} was used, yes", "pid00002")
        self.assertEqual(self.juno("judge", "label", f"{first}=perhaps")[0], 2)
        code, out = self.juno("judge", "label", f"{first}=used")
        self.assertEqual(code, 0, out)
        self.assertIn("judge precision over 1 labels", out)
        self.assertEqual(len(judgeview.unlabelled(self.cfg, 10)), 2)
        self.assertEqual(self.juno("judge", "status")[0], 0)

    def test_a_contradicted_knowledge_file_goes_to_the_stale_fixers_list(self) -> None:
        self.judged("knowledge-push", "contradicted")
        self.assertEqual(judgeio.contradicted_files(self.cfg), {"knowledge/push.md"})
        judgeio.checked(self.cfg, "knowledge/push.md")
        self.assertEqual(judgeio.contradicted_files(self.cfg), set())
        self.judged("knowledge-push", "contradicted")
        self.put("knowledge/push.md", KNOWLEDGE.replace("a token", "a key"))
        self.assertEqual(judgeio.contradicted_files(self.cfg), set())


if __name__ == "__main__":
    unittest.main()
