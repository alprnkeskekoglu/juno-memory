import unittest

from juno.cmd import decision
from juno.core import backlog, extract_place, owners, vaultfmt, writegate
from juno.core.errors import Refused

FENCED = "```\n## build\n# note\n```\n"


class FenceAwareHeadings(unittest.TestCase):
    def test_section_keeps_the_whole_fenced_block(self) -> None:
        text = f"## How to run\n{FENCED}after\n\n## Next\nz\n"
        self.assertEqual(vaultfmt.section(text, "How to run"), f"{FENCED}after".strip())

    def test_section_ignores_a_fenced_heading_of_the_same_name(self) -> None:
        text = "```\n## Next\nfake\n```\n\n## Next\nreal\n"
        self.assertEqual(vaultfmt.section(text, "Next"), "real")

    def test_add_item_does_not_stop_at_a_fenced_heading(self) -> None:
        text = f"## Gotchas\n- a\n{FENCED}- b\n\n## Other\n- c\n"
        out, how = writegate.add_item(text, "- new thing here", "x", section="Gotchas")
        self.assertEqual(how, "added")
        self.assertLess(out.index("- new thing here"), out.index("## Other"))
        self.assertGreater(out.index("- new thing here"), out.index("- b"))

    def test_add_item_ignores_fenced_bullets_as_items(self) -> None:
        text = "## Gotchas\n```\n- same text\n```\n"
        out, how = writegate.add_item(text, "- same text", "x", section="Gotchas")
        self.assertEqual(how, "added")
        self.assertEqual(out.count("- same text"), 2)

    def test_add_gotcha_stays_in_the_section(self) -> None:
        text = f"## Gotchas\n{FENCED}- a\n\n## Other\nq\n"
        out, _ = extract_place.add_gotcha(text, "- g")
        assert out is not None
        self.assertLess(out.index("- g"), out.index("## Other"))
        self.assertGreater(out.index("- g"), out.index("- a"))

    def test_add_gotcha_ignores_a_fenced_gotchas_heading(self) -> None:
        text = "```\n## Gotchas\n```\n"
        out, _ = extract_place.add_gotcha(text, "- g")
        assert out is not None
        self.assertTrue(out.endswith("\n\n## Gotchas\n- g\n"))

    def test_append_line_stays_in_the_section(self) -> None:
        text = f"## Log\n{FENCED}- a\n\n## Z\nq\n"
        out = backlog.append_line(text, "Log", "- g")
        self.assertLess(out.index("- g"), out.index("## Z"))
        self.assertGreater(out.index("- g"), out.index("- a"))

    def test_section_span_covers_the_fence(self) -> None:
        text = f"## Notes\n{FENCED}tail\n## Z\nq\n"
        start, end = backlog.section_span(text, "Notes")
        self.assertEqual(text[start:end], f"{FENCED}tail\n")

    def test_set_section_lines_replaces_the_whole_section(self) -> None:
        text = f"## Current\n{FENCED}- old\n\n## Z\nq\n"
        out = owners.set_section_lines(text, "Current", ["- new"])
        self.assertNotIn("- old", out)
        self.assertNotIn("## build", out)
        self.assertIn("## Z", out)

    def test_heading_index_skips_fenced_heading(self) -> None:
        lines = ["```", "## Current", "```", "## Current", "x"]
        self.assertEqual(owners.heading_index(lines, "Current"), 3)

    def test_take_line_counts_past_a_fenced_heading(self) -> None:
        text = f"## Current\n- one\n{FENCED}- two\n\n## Z\n- three\n"
        _, old = decision.take_line(text, "Current", 2)
        self.assertEqual(old, "- two")
        with self.assertRaises(Refused):
            decision.take_line(text, "Current", 3)


if __name__ == "__main__":
    unittest.main()
