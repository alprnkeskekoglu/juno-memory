"""Exposure (spec 12.15, section 1): a preference counts as shown only when the main session's
reply carries its id and exact text, and the user typed again afterwards."""

from tests.support.hooks import SID
from tests.support.prefscase import QUOTE, RULE, PrefCase

LATER = "ok thanks, carry on please"


class Exposure(PrefCase):
    def setUp(self) -> None:
        super().setUp()
        self.item_ = self.learn()
        self.cid = str(self.item_["id"])
        self.start(sid="b0000000-0000-4000-8000-000000000000")

    def seen(self, sid: str = SID) -> list[dict[str, object]]:
        return [r for r in self.ledger(sid) if r["ev"] == "pref_seen"]

    def test_e1_the_exact_id_and_text_record_a_pref_seen_with_the_sha_and_turn(self) -> None:
        self.stop(f"Noted `{self.cid} · {RULE}` for later.")
        found = self.seen()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["ids"], [self.cid])
        self.assertEqual(found[0]["turn"], 0)
        self.assertEqual(list(found[0]["sha"]), [self.cid])  # type: ignore[call-overload]
        with open(self.sb.state + "/prefs-seen.jsonl", encoding="utf-8") as handle:
            self.assertIn(SID, handle.read())

    def test_e1_the_match_ignores_case_and_spacing(self) -> None:
        self.stop(f"{self.cid.upper()}   ·   {RULE.lower()}")
        self.assertEqual(len(self.seen()), 1)

    def test_e1_the_id_alone_the_text_alone_or_a_paraphrase_do_not_record(self) -> None:
        for message in (
            self.cid,
            RULE,
            "I will answer in English from now on",
            f"{self.cid}: English",
        ):
            self.stop(message)
        self.assertEqual(self.seen(), [])

    def test_e1_a_subagent_a_private_or_a_nosave_segment_do_not_record(self) -> None:
        message = f"`{self.cid} · {RULE}`"
        self.stop(message, agent_id="sub")
        self.assertEqual(self.seen(), [])
        self.rec({"ev": "private"}, sid=SID)
        self.stop(message)
        self.assertEqual(self.seen(), [])
        self.start(sid="b0000000-0000-4000-8000-000000000001")
        self.typed("[nosave] hello", sid="b0000000-0000-4000-8000-000000000001", nosave=True)
        self.stop(message, sid="b0000000-0000-4000-8000-000000000001")
        self.assertEqual(self.seen("b0000000-0000-4000-8000-000000000001"), [])

    def test_e2_the_stamp_needs_a_later_typed_prompt(self) -> None:
        self.start()
        self.stop(f"`{self.cid} · {RULE}`")
        self.start(sid="b0000000-0000-4000-8000-000000000002")
        self.assertNotIn("shown_t", self.state()["prefs"][self.cid])
        self.typed(LATER, pid="pidlater", sid=SID)
        self.start(sid="b0000000-0000-4000-8000-000000000003")
        entry = self.state()["prefs"][self.cid]
        self.assertEqual(entry["shown_sid"], SID)
        self.assertTrue(entry["shown_t"])
        self.assertNotIn("shown", self.prefs_file().split("\n", 3)[-1])

    def test_e2_a_synthetic_prompt_is_not_a_typed_one(self) -> None:
        self.start()
        self.stop(f"`{self.cid} · {RULE}`")
        self.typed("<task-notification>done</task-notification>", pid="pidsyn", sid=SID)
        self.start(sid="b0000000-0000-4000-8000-000000000002")
        self.assertNotIn("shown_t", self.state()["prefs"][self.cid])

    def test_e3_a_reaction_holds_the_preference(self) -> None:
        self.start()
        self.stop(f"`{self.cid} · {RULE}`")
        self.typed("that is wrong, I did not ask to reply in English", pid="pidreact", sid=SID)
        self.start(sid="b0000000-0000-4000-8000-000000000002")
        self.assertEqual(self.state()["prefs"][self.cid]["held"], "reacted")
        self.assertNotIn(f"- {self.cid} (", self.start(sid="b0000000-0000-4000-8000-000000000004"))

    def test_e4_text_beyond_the_stored_excerpt_is_still_found(self) -> None:
        self.start()
        self.stop("filler " * 400 + f"`{self.cid} · {RULE}`")
        self.assertEqual(len(self.seen()), 1)
        stops = [r for r in self.ledger(SID) if r["ev"] == "stop"]
        self.assertNotIn(self.cid, str(stops[-1]["msg"]))

    def test_the_quote_of_the_preference_is_not_needed_in_the_reply(self) -> None:
        self.assertNotIn(QUOTE, f"`{self.cid} · {RULE}`")
