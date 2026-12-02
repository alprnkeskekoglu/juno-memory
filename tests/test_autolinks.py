import unittest

from juno.core import autolinks, cardfmt
from tests.support.cardcase import KEY, CardCase, card

PROFILE = ("projects/billing-api", "repo profile")
TICKET = (f"tasks/{KEY}", "ticket file")


class Wanted(unittest.TestCase):
    def test_only_existing_targets_in_order_without_repeats(self) -> None:
        have = {"projects/a.md", f"tasks/{KEY}.md", "handoffs/h.md"}
        found = autolinks.wanted(
            ["a", "a", "gone"], [KEY, "X-1"], ["handoffs/h.md", "x"], have.__contains__
        )
        self.assertEqual(
            found,
            [
                ("projects/a", "repo profile"),
                (f"tasks/{KEY}", "ticket file"),
                ("handoffs/h", "source handoff"),
            ],
        )

    def test_a_name_that_cannot_be_a_link_target_is_skipped(self) -> None:
        self.assertEqual(autolinks.wanted(["a]]b", "c|d"], [], [], lambda rel: True), [])


class MergeFile(unittest.TestCase):
    def test_a_missing_line_is_made_and_a_bare_or_aliased_existing_target_is_not_repeated(
        self,
    ) -> None:
        made = autolinks.merge_file("# T\n\n- fact\n", [PROFILE])
        self.assertEqual(made, "# T\n\n- fact\n\nLinks: [[projects/billing-api]] (repo profile)\n")
        have = "# T\n- fact\n\nLinks: [[billing-api|API]] (the repo profile)\n"
        self.assertEqual(autolinks.merge_file(have, [PROFILE, TICKET]).count("billing-api"), 1)
        self.assertIn(
            f"[[tasks/{KEY}]] (ticket file)", autolinks.merge_file(have, [PROFILE, TICKET])
        )

    def test_a_dash_line_is_replaced_and_an_odd_line_is_left_alone(self) -> None:
        self.assertEqual(
            autolinks.merge_file("- f\n\nLinks: -\n", [PROFILE]),
            "- f\n\nLinks: [[projects/billing-api]] (repo profile)\n",
        )
        odd = "- f\n\nLinks: see [[a]]\n"
        self.assertEqual(autolinks.merge_file(odd, [PROFILE]), odd)


class MergeCard(unittest.TestCase):
    def test_links_go_before_learned_and_merge_with_the_models_links(self) -> None:
        added = autolinks.merge_card(card(), [PROFILE, TICKET])
        self.assertIn(
            f"\nLinks: [[projects/billing-api]] (repo profile), [[tasks/{KEY}]] (ticket file)\nLearned:",
            added,
        )
        decided = card(extra="**Decision:** use cents\n")
        self.assertIn("(repo profile)\n**Decision:**", autolinks.merge_card(decided, [PROFILE]))
        own = card(extra="Links: [[billing-api]] (repo run commands)\n")
        merged = autolinks.merge_card(own, [PROFILE, TICKET])
        self.assertEqual(merged.count("billing-api"), 2)
        self.assertIn("[[billing-api]] (repo run commands), [[tasks/", merged)

    def test_a_card_at_its_line_limit_is_left_alone(self) -> None:
        full = card(body="\n".join(f"line {i}" for i in range(cardfmt.CARD_MAX_LINES - 4)))
        self.assertEqual(autolinks.merge_card(full, [PROFILE]), full)


class CardRun(CardCase):
    def test_session_end_card_links_the_profile_and_ticket_file_that_exist(self) -> None:
        self.write("projects/billing-api.md", "---\nrepo: billing-api\n---\n## Gotchas\n")
        self.write(f"tasks/{KEY}.md", f"---\nkey: {KEY}\n---\n# {KEY}\n")
        self.dirty()
        row = self.run_card(card(extra="Links: [[billing-api]] (repo run commands)\n"))
        text = self.read(row["files"][0])
        self.assertIn(
            f"Links: [[billing-api]] (repo run commands), [[tasks/{KEY}]] (ticket file)\n", text
        )
        self.assertEqual(text.count("[[projects/billing-api]]"), 0)

    def test_nothing_is_linked_when_the_targets_do_not_exist(self) -> None:
        self.dirty()
        row = self.run_card(card())
        self.assertNotIn("Links:", self.read(row["files"][0]))
