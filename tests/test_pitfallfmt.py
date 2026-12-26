import unittest

from juno.core import pitfalldup, pitfallfmt, topics

PLAIN = "- Quote a glob · triggers: --include, zsh · no match; segment 1234abcd · 2026-01-02"
FULL = (
    r"- Quote a glob · triggers: --include · guard: --include=\*\.\w+ · error: no matches found"
    " · no match; segment 1234abcd · 2026-01-02"
)


class LineFormat(unittest.TestCase):
    def test_lines_with_and_without_patterns_round_trip(self) -> None:
        only_error = PLAIN.replace("zsh ·", "zsh · error: no matches found ·")
        only_guard = PLAIN.replace("zsh ·", "zsh · guard: ^grep ·")
        for line in (PLAIN, FULL, only_error, only_guard):
            fields = pitfallfmt.parse(line)
            assert fields is not None, line
            self.assertEqual(pitfallfmt.render(fields), line)

    def test_the_fields_reach_the_parsed_line_and_the_index_entry(self) -> None:
        found = topics.pitfall_line(FULL)
        assert found is not None
        self.assertEqual(found["guard"], r"--include=\*\.\w+")
        self.assertEqual(found["error"], "no matches found")
        self.assertEqual(found["evidence"], "no match; segment 1234abcd")
        self.assertEqual(found["date"], "2026-01-02")
        entry = topics.build_entries([("pitfalls.md", FULL + "\n")])[0]
        self.assertEqual(entry[5:], ["no matches found", r"--include=\*\.\w+"])

    def test_unknown_misplaced_and_empty_fields_are_malformed(self) -> None:
        for middle in (
            "why: x",
            "error: a · guard: b",
            "guard: a · guard: b",
            "guard:",
            "guard: a · error: b · extra",
        ):
            line = PLAIN.replace("zsh ·", f"zsh · {middle} ·")
            self.assertIsNone(pitfallfmt.parse(line), line)
        self.assertIsNone(pitfallfmt.parse("- text · triggers: a"))
        self.assertIsNone(pitfallfmt.parse("text · triggers: a · e · d"))

    def test_a_line_without_triggers_but_with_a_pattern_is_indexed(self) -> None:
        line = "- Quote a glob · triggers: - · error: no matches found · e · 2026-01-02"
        entries = topics.build_entries([("pitfalls.md", line + "\n")])
        self.assertEqual(entries[0][2], [])
        self.assertEqual(topics.matches(entries, "zsh no matches found"), [])
        bare = "- Quote a glob · triggers: - · e · 2026-01-02"
        self.assertEqual(topics.build_entries([("pitfalls.md", bare + "\n")]), [])


class Merge(unittest.TestCase):
    def test_a_new_sighting_keeps_the_patterns(self) -> None:
        row = pitfalldup.merge(FULL, "Quote it", ["grep"], "again", "9999aaaa", "2026-02-02")
        fields = pitfallfmt.parse(row)
        assert fields is not None
        self.assertEqual(fields.guard, r"--include=\*\.\w+")
        self.assertEqual(fields.error, "no matches found")
        self.assertEqual(fields.triggers, "--include, grep")

    def test_a_new_pattern_fills_an_empty_place_only(self) -> None:
        row = pitfalldup.merge(
            PLAIN, "Quote it", [], "again", "9999aaaa", "2026-02-02", guard="g", error="e"
        )
        fields = pitfallfmt.parse(row)
        assert fields is not None
        self.assertEqual((fields.guard, fields.error), ("g", "e"))
        kept = pitfallfmt.parse(
            pitfalldup.merge(FULL, "Quote it", [], "x y", "9999aaaa", "2026-02-02", guard="g")
        )
        assert kept is not None
        self.assertEqual(kept.guard, r"--include=\*\.\w+")


if __name__ == "__main__":
    unittest.main()
