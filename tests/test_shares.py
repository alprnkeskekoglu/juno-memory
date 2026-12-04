import unittest

from juno.core import selfmodel, shares
from tests.support.hooks import HookCase
from tests.test_arms import put_arm
from tests.test_events import PROFILE
from tests.test_selfmodel import line

RULE = '- 2026-01-01 · {} · src: user abcd1234 · "q"\n'


class Split(unittest.TestCase):
    def test_room_splits_evenly_and_never_beyond_a_want(self) -> None:
        self.assertEqual(shares.split(100, {"a": 80, "b": 80}), {"a": 50, "b": 50})
        self.assertEqual(shares.split(100, {"a": 10, "b": 200}), {"a": 10, "b": 90})

    def test_a_block_with_enough_passes_its_share_on(self) -> None:
        got = shares.split(90, {"a": 5, "b": 40, "c": 100})
        self.assertEqual(got, {"a": 5, "b": 40, "c": 45})

    def test_more_room_than_wanted_leaves_the_rest(self) -> None:
        self.assertEqual(shares.split(500, {"a": 30, "b": 0}), {"a": 30, "b": 0})

    def test_no_room_or_no_want_grants_nothing(self) -> None:
        self.assertEqual(shares.split(0, {"a": 30}), {"a": 0})
        self.assertEqual(shares.split(-5, {"a": 30}), {"a": 0})
        self.assertEqual(shares.split(10, {}), {})

    def test_odd_room_is_used_to_the_last_character(self) -> None:
        got = shares.split(7, {"a": 10, "b": 10})
        self.assertEqual(sum(got.values()), 7)
        self.assertLessEqual(abs(got["a"] - got["b"]), 1)


def self_lines(count: int) -> str:
    body = "".join(
        line(f"Observation {n} about how reviews go " + "x" * 120, f"2026-11-{n % 28 + 1:02d}")
        + "\n"
        for n in range(count)
    )
    return "# Values\n\n" + body


class StartRoom(HookCase):
    def setUp(self) -> None:
        super().setUp()
        put_arm(self.sb.state, "self")
        self.write("self/values.md", self_lines(30))

    def block(self, text: str) -> str:
        return text[text.index(selfmodel.HEADER) :].split("\n\n")[0]

    def start(self, cwd: str | None = None) -> str:
        payload = self.payload("SessionStart", source="startup", **({"cwd": cwd} if cwd else {}))
        return self.context(self.hook("session_start", payload))

    def test_spare_room_grows_the_self_block_past_its_usual_size(self) -> None:
        text = self.start()
        block = self.block(text)
        self.assertGreater(len(block), 1200)
        self.assertLessEqual(len(block), 2400)
        self.assertGreater(block.count("\n- "), 12)
        self.assertLessEqual(block.count("\n- "), 24)
        self.assertLessEqual(len(text), 9500)

    def test_a_crowded_start_keeps_the_usual_size_and_every_rule(self) -> None:
        self.write("core.md", "# Core\n\n" + "Follow the memory protocol. " * 140 + "\n")
        self.write("rules/global.md", "".join(RULE.format(f"rule {n} " * 30) for n in range(18)))
        text = self.start()
        self.assertLessEqual(len(self.block(text)), 1200)
        self.assertIn("rule 17 rule 17", text)
        self.assertLessEqual(len(text), 9500)

    def test_stretch_at_the_usual_size_turns_it_off(self) -> None:
        self.set_config("[self]\nstretch_chars = 1200\n")
        block = self.block(self.start())
        self.assertLessEqual(len(block), 1200)
        self.assertLessEqual(block.count("\n- "), 12)

    def test_a_pack_that_fits_comes_before_the_stretch(self) -> None:
        self.write("projects/alpha.md", PROFILE)
        repo = self.make_repo("alpha", "main")
        text = self.start(repo)
        self.assertIn("=== Juno pack: repo alpha ===", text)
        self.assertIn("alpha gotcha one", text)
        self.assertGreater(len(self.block(text)), 1200)
        self.assertLessEqual(len(text), 9500)

    def test_a_deferred_pack_still_follows_and_the_room_goes_to_the_self_block(self) -> None:
        gotchas = "".join(
            f"- Step {n} needs the cache warmed before the suite runs\n" for n in range(80)
        )
        self.write("projects/alpha.md", PROFILE.replace("- alpha gotcha one\n", gotchas))
        self.write("core.md", "# Core\n\n" + "Follow the memory protocol. " * 50 + "\n")
        self.write("rules/global.md", "".join(RULE.format(f"rule {n} " * 30) for n in range(12)))
        repo = self.make_repo("alpha", "main")
        text = self.start(repo)
        self.assertIn("Its full pack follows with the next prompt.", text)
        self.assertNotIn("=== Juno pack: repo alpha ===", text)
        self.assertGreater(len(self.block(text)), 1200)
        self.assertLessEqual(len(text), 9500)
        modes = [(e["key"], e["mode"]) for e in self.ledger() if e["ev"] == "pack"]
        self.assertEqual(modes, [("repo:alpha", "pointer")])


class OverviewRoom(HookCase):
    def test_the_overview_grows_into_spare_room(self) -> None:
        for n in range(30):
            self.write(
                f"tasks/ABC-{200 + n}.md",
                f"---\ntitle: Open task number {n} with a long enough title\nstatus: open\n---\n",
            )
        self.set_config("[caps]\noverview_chars = 400\n")
        payload = self.payload("SessionStart", cwd=self.projects, source="startup")
        text = self.context(self.hook("session_start", payload))
        overview = text[text.index("=== Juno overview") :]
        self.assertGreater(len(overview), 400)
        self.assertIn("ABC-229", overview)
        self.assertLessEqual(len(text), 9500)


if __name__ == "__main__":
    unittest.main()
