"""Which sentences change the triggers of a rule topic: a rule without its trigger is never shown."""

import unittest

from juno.core import fold, triggerorder
from tests.test_empty_files import TYPED, Base, topic

OLD = ["deploy", "kubectl", "billing-api"]
DROP = (
    "only keep deploy and kubectl as triggers",
    "Set the triggers to: `deploy`, kubectl (Recommended)",
    "remove billing-api from the triggers",
    "ok, then drop billing-api from the deploy rule's triggers",
    "take billing-api out of the triggers",
    "we should remove billing-api from the triggers",
    "set the triggers to: deploy, kubectl",
    "for the deploy rule, set the triggers to deploy, kubectl",
    "make deploy and kubectl the only triggers",
    "the triggers should be deploy and kubectl",
    "billing-api tetikleyicisini kaldır lütfen",
    "billing-api'yi tetikleyicilerden çıkaralım",
    "bu kuralın tetikleyicileri sadece deploy ve kubectl olsun",
)
KEEP = (
    "the triggers should be more than deploy and kubectl",
    "make sure deploy and kubectl stay in the triggers",
    "make sure the triggers contain deploy and kubectl",
    "remove billing-api from the triggers is a bad idea",
    "remove billing-api from the triggers of the other rule",
    "remove billing-api from the triggers of topic payments",
    "remove billing-api from the triggers later",
    "remove billing-api from the triggers and the rule disappears",
    "remove billing-api from the triggers. Just kidding",
    "drop the billing-api trigger from the database",
    "you want to remove billing-api from the triggers",
    "set the triggers to deploy, kubectl and everything else we had",
    "set the triggers to deploy, kubectl, billing-api",
    "replace the triggers deploy and kubectl",
    "he said: remove billing-api from the triggers",
    "tetikleyiciler deploy ve kubectl disinda olsun",
    "deploy ve kubectl tetikleyicileri de olsun",
    "veritabanındaki billing-api tetikleyicisini sil",
    "billing-api tetikleyicisini kaldır dedi",
    "do not remove billing-api from the triggers of that rule",
    "don\u2019t drop the billing-api trigger",
    "never set the triggers to: deploy, kubectl",
    "why does the billing-api trigger exist?",
    "why does the billing-api trigger exist",
    "should we set the triggers to: deploy, kubectl?",
    "can you remove the billing-api trigger?",
    "Set the triggers to: deploy, kubectl. No wait, leave them",
    "keep billing-api in the triggers of the rule",
    "add billing-api to the triggers",
    "drop kubectl from the triggers but not billing-api",
    "it was a mistake to remove the billing-api trigger",
    "if we remove the billing-api trigger the rule dies",
    "the agent wanted to drop the billing-api trigger, undo that",
    "remove the rule about the billing-api trigger",
    "leave the billing-api trigger alone, remove the rule",
    "the triggers are deploy and kubectl today",
    "the business rule for billing-api invoices is wrong in code",
    "write a database trigger that fills the billing-api table",
    "billing-api kelimesini tetikleyicilerden çıkarma sakın",
    "billing-api tetikleyicisini kaldırmayalım",
    "billing-api tetikleyicili kuralı kaldır",
    "tetikleyicilerden billing-api çıkarılsın mı",
    "tetikleyiciler deploy, kubectl olmasın lütfen dokunma",
    "billing-api tetikleyicisi neden var, kural ne zaman geldi",
)
MORE = (
    "add zz-y to the triggers",
    "the rule should also fire on zz-y",
    "bu kural zz-y yazınca da gelsin",
)
NO_MORE = (
    "make the zz-y rule stricter",
    "add a rule that says zz-y is slow",
    "add zz-y to the rules of the firewall",
    "zz-y kuralı kalsın",
    "set the triggers to: zz-y",
    "does the pipeline rule cover the zz-y server",
    "the rule broke zz-y",
    "don't add zz-y to the rule",
    "kurala zz-y ekleme",
)


class Orders(unittest.TestCase):
    def check(self, said: tuple[str, ...], new: list[str], want: bool) -> None:
        for text in said:
            with self.subTest(text=text):
                folded = fold.fold(text, "tr")
                got = triggerorder.orders(folded, folded, OLD, new)
                self.assertEqual(got, want)

    def test_an_order_is_taken_and_nothing_else(self) -> None:
        self.check(DROP, OLD[:2], True)
        self.check(KEEP, OLD[:2], False)
        self.check(MORE, [*OLD, "zz-y"], True)
        self.check(NO_MORE, [*OLD, "zz-y"], False)

    def test_the_option_a_refusal_names_is_always_an_order(self) -> None:
        for new in (["deploy"], ["set", "the triggers", "to"], ["a b", "x/y.sh", "--force"], OLD):
            for old in (OLD, [], ["to", "the"]):
                said = fold.fold(triggerorder.option(new), "tr")
                self.assertTrue(triggerorder.orders(said, said, old, new), (old, new))
                self.assertFalse(triggerorder.orders(said, said, old, [*new, "more"]))

    def test_one_order_may_drop_and_add(self) -> None:
        new = [*OLD[:2], "zz-y"]
        for want, text in (
            (True, "drop billing-api from the triggers and add zz-y"),
            (True, "billing-api tetikleyicisini çıkar, zz-y ekle"),
            (False, "add billing-api to the zz-y trigger"),
        ):
            self.check((text,), new, want)

    def test_a_quote_is_read_with_the_sentence_around_it(self) -> None:
        quote = "set the triggers to: deploy, kubectl"
        for text in (f"do not {quote}", f"{quote} if the tests pass", f"asked: should we {quote}?"):
            self.assertFalse(triggerorder.orders(text, quote, OLD, OLD[:2]), text)
        self.assertTrue(triggerorder.orders(f"why? {quote}.", quote, OLD, OLD[:2]))

    def test_the_topic_may_be_named_and_another_may_not(self) -> None:
        for want, text in (
            (True, "add the zz-y trigger to the typed topic"),
            (True, "add zz-y to the triggers of topic typed"),
            (True, "for the typed rule, add zz-y to the triggers"),
            (False, "add the zz-y trigger to the other topic"),
            (False, "add zz-y to the typed topic"),
        ):
            got = triggerorder.orders(text, text, OLD, [*OLD, "zz-y"], name="typed")
            self.assertEqual(got, want, text)


class Verb(Base):
    def test_a_generic_trigger_the_user_keeps_is_kept(self) -> None:
        self.put(TYPED, topic("typed", "deploy, kubectl"))
        words = "Set the triggers to: deploy, kubectl, billing-api, commit"
        self.answer(words)
        new = "deploy, kubectl, billing-api, commit"
        out = self.ok("rule", "triggers", "--scope", "topic:typed", "--set", new, "--quote", words)
        self.assertIn("triggers: deploy, kubectl, billing-api\n", self.get(TYPED))
        self.assertIn("dropped trigger commit", out)
        self.assertNotIn("deploy,", out.partition(" on the stoplist")[0])

    def test_a_negated_quote_changes_nothing(self) -> None:
        self.put(TYPED, topic("typed", "kubectl, billing-api"))
        words = "do not remove billing-api from the triggers of that rule"
        self.prompt(words, "pid00002")
        code, out = self.juno(
            "rule", "triggers", "--scope", "topic:typed", "--set", "kubectl", "--quote", words
        )
        self.assertEqual(code, 2, out)
        self.assertIn("Set the triggers to: kubectl", out)
        self.assertEqual(self.get(TYPED), topic("typed", "kubectl, billing-api"))


del Base

if __name__ == "__main__":
    unittest.main()
