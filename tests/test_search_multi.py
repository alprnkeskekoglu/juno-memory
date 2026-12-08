"""Several wordings in one `juno search`: merged, each passage once, the empty ones named."""

import unittest

from juno.cmd import search
from tests.test_writegate_cli import Base


def hit(rel: str, heading: str = "h") -> dict[str, object]:
    return {"relpath": rel, "heading": heading}


class Merge(unittest.TestCase):
    def test_wordings_take_turns_and_duplicates_drop(self) -> None:
        a = [hit("a.md"), hit("b.md"), hit("c.md")]
        b = [hit("b.md"), hit("d.md")]
        got = [h["relpath"] for h in search.merge([a, b], 5)]
        self.assertEqual(got, ["a.md", "b.md", "d.md", "c.md"])

    def test_one_wording_keeps_its_limit_and_many_stop_at_12(self) -> None:
        self.assertEqual(len(search.merge([[hit(f"{n}.md") for n in range(9)]], 5)), 5)
        many = [[hit(f"{q}-{n}.md") for n in range(5)] for q in range(4)]
        self.assertEqual(len(search.merge(many, 5)), search.MERGED_MAX)


class Cli(Base):
    def test_one_call_finds_what_each_wording_finds(self) -> None:
        self.put("notes/queue.md", "# Queue\n\nThe retry ceiling is three attempts.\n")
        self.put("notes/budget.md", "# Budget\n\nThe opening budget is ten thousand chars.\n")
        code, out = self.juno("search", "retry ceiling", "opening budget", "zzqxv")
        self.assertEqual(code, 0, out)
        self.assertIn("notes/queue.md", out)
        self.assertIn("notes/budget.md", out)
        self.assertIn('no results for: "zzqxv"', out)

    def test_a_single_wording_prints_as_before(self) -> None:
        self.put("notes/queue.md", "# Queue\n\nThe retry ceiling is three attempts.\n")
        code, out = self.juno("search", "retry ceiling")
        self.assertEqual(code, 0, out)
        self.assertNotIn("no results for", out)
        self.assertTrue(out.startswith("notes/queue.md"))


if __name__ == "__main__":
    unittest.main()
