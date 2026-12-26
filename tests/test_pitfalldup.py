import itertools
import unittest

from juno.core import dupcand, pitfalldup, topics

# Texts shaped like the two real duplicate pairs from issue #8 (the originals were already
# cleaned out of the vault, so the wording is reconstructed from the issue description).
CLAUDE_ERR = (
    "Input must be provided either through stdin or as a prompt argument when using --print"
)
CLAUDE_A = (
    "claude -p with a variadic --disallowedTools before the prompt swallows the prompt; "
    "pass the prompt first or end the list with --."
)
CLAUDE_B = (
    "Running claude -p with --disallowedTools placed before the prompt eats the prompt "
    "argument; put the prompt before the variadic flag or use --disallowedTools=X."
)
ZSH_A = "zsh expands an unquoted == in 'echo ====' as an equals expansion; quote the separator or use printf."
ZSH_B = (
    "An unquoted echo == separator in zsh fails with equals expansion; quote the separator "
    "or use printf instead."
)
ZSH_ERR = "(eval):1: == not found"

# The five distinct lines that were in the real pitfalls.md next to the pairs.
REAL_OTHERS = [
    "A grep for a function in a guessed path (juno/core/env.py) failed; locate it repo-wide "
    "first, it lives in juno/adapters/env.py.",
    "git worktree remove --force failed on a locked agent worktree; check the lock reason and "
    "use 'remove -f -f' or unlock first before deleting the branch.",
    "A commit was made while the full test suite still had 15 failing tests because the result "
    "was misread; read the full-suite summary before committing. Tests must pin their own slot "
    "times, not read config.toml.",
    "A test hardcoded the cap value 30 and failed after the default changed; grep for the "
    "literal and tie tests to writegate.RUN_MAX before running the suite.",
    "Vault writes stopped at the per-segment cap of 50; check juno cap show early in long "
    "research sessions and raise it with the user's approval before batching writes.",
]


def line(text: str, triggers: str = "x1", evidence: str = "ev one", day: str = "2026-11-01") -> str:
    return f"- {text} · triggers: {triggers} · {evidence}; segment abcd1234 · {day}"


class Near(unittest.TestCase):
    def test_paraphrase_with_shared_words_is_near(self) -> None:
        self.assertTrue(pitfalldup.near_text(ZSH_A, ZSH_B))

    def test_same_error_evidence_is_a_signal(self) -> None:
        self.assertFalse(pitfalldup.near_text(CLAUDE_A, ZSH_A))
        self.assertTrue(pitfalldup.same_error(f"{CLAUDE_ERR}; foo", f"x; {CLAUDE_ERR}"))
        self.assertTrue(pitfalldup.same_error(ZSH_ERR, f"zsh said {ZSH_ERR}"))

    def test_short_or_unrelated_evidence_is_not_error_evidence(self) -> None:
        self.assertFalse(pitfalldup.same_error("src/money.py", "src/money.py"))
        self.assertFalse(pitfalldup.same_error("Ran 1047 tests OK", "Ran 1047 tests OK"))
        self.assertFalse(pitfalldup.same_error(ZSH_ERR, CLAUDE_ERR))

    def test_distinct_real_pitfalls_stay_separate(self) -> None:
        for a, b in itertools.combinations([*REAL_OTHERS, CLAUDE_A, ZSH_A], 2):
            self.assertFalse(pitfalldup.near_text(a, b), (a, b))

    def test_find_by_text_or_evidence(self) -> None:
        lines = ["# Pitfalls", "", line(REAL_OTHERS[0]), line(ZSH_A, evidence=ZSH_ERR)]
        self.assertEqual(dupcand.find(lines, ZSH_B, [], "other ev"), 3)
        reworded = "An unquoted separator is expanded to a command path"
        self.assertFalse(pitfalldup.near_text(ZSH_A, reworded))
        self.assertEqual(dupcand.find(lines, reworded, [], ZSH_ERR), 3)
        self.assertIsNone(dupcand.find(lines, reworded, [], "other ev"))

    def test_the_same_evidence_does_not_join_lessons_with_nothing_in_common(self) -> None:
        other = "Run the deploy script with elevated rights"
        self.assertIsNone(dupcand.find([line(ZSH_A, evidence=ZSH_ERR)], other, [], ZSH_ERR))
        said = "this is the first typed prompt"  # one prompt, or one result, can prove two lessons
        rows = [line("Name the namespace of a pod", "pods", said)]
        self.assertIsNone(dupcand.find(rows, "Print the pod after the start", ["pods"], said))


class Merge(unittest.TestCase):
    def test_longer_text_wins_triggers_union_date_and_segment_updated(self) -> None:
        old = line(ZSH_A, "zsh, echo", ZSH_ERR)
        new = pitfalldup.merge(old, ZSH_B, ["echo", "printf"], "other ev", "ffff0000", "2026-11-11")
        found = topics.pitfall_line(new)
        assert found is not None
        self.assertEqual(found["text"], ZSH_B)
        self.assertEqual(found["triggers"], ["zsh", "echo", "printf"])
        self.assertEqual(found["date"], "2026-11-11")
        self.assertIn("segment ffff0000", new)
        self.assertIn("other ev", new)

    def test_shorter_new_text_keeps_the_old_text_and_evidence(self) -> None:
        old = line(ZSH_B, "zsh", ZSH_ERR)
        new = pitfalldup.merge(old, ZSH_A[:60], ["printf"], "other ev", "ffff0000", "2026-11-11")
        found = topics.pitfall_line(new)
        assert found is not None
        self.assertEqual(found["text"], ZSH_B)
        self.assertEqual(found["triggers"], ["zsh", "printf"])
        self.assertIn(ZSH_ERR, new)
        self.assertNotIn("other ev", new)

    def test_dash_triggers_and_cap(self) -> None:
        old = line(ZSH_A, "-", ZSH_ERR)
        new = pitfalldup.merge(old, ZSH_A, [f"t{i}" for i in range(30)], ZSH_ERR, "ffff0000", "d")
        found = topics.pitfall_line(new)
        assert found is not None
        self.assertEqual(len(found["triggers"]), topics.MAX_TRIGGERS)


class Pairs(unittest.TestCase):
    def test_pairs_use_file_line_numbers(self) -> None:
        text = "\n".join(
            [
                "# Pitfalls",
                "",
                line(REAL_OTHERS[0]),
                line(ZSH_A, evidence=ZSH_ERR),
                line(REAL_OTHERS[1]),
                line(CLAUDE_A, evidence=CLAUDE_ERR),
                line(ZSH_B, evidence="other"),
                line(CLAUDE_B, evidence=CLAUDE_ERR),
            ]
        )
        self.assertEqual(pitfalldup.pairs(text), [(4, 7), (6, 8)])

    def test_real_distinct_lines_have_no_pairs(self) -> None:
        text = "\n".join(
            line(t, evidence=f"evidence number {i}") for i, t in enumerate(REAL_OTHERS)
        )
        self.assertEqual(pitfalldup.pairs(text), [])


def shown_lines(rows: list[str], query: str, limit: int) -> str:
    found = dupcand.closest(rows, query, limit)
    return "\n".join(dupcand.prompt_line(name, rows[i]) for name, i in found.items())


class Shown(unittest.TestCase):
    def test_lines_closest_to_the_digest_come_first_without_evidence(self) -> None:
        rows = [
            "# Pitfalls",
            line("The release script needs the staging profile before it uploads artifacts"),
            line("A mocked clock in the billing tests hides the timezone bug at month end"),
            line("The docker build cache keeps a stale lockfile after a dependency bump"),
        ]
        shown = shown_lines(rows, "billing tests failed at month end in the timezone", 400)
        self.assertRegex(shown, r"^- \[p[0-9a-f]{6}\] A mocked clock in the billing tests")
        self.assertNotIn("segment", shown)
        self.assertEqual(shown.count("\n- ") + 1, 3)

    def test_the_limit_keeps_whole_lines(self) -> None:
        rows = [line(f"Pitfall number {n} about a long running deploy step " * 2) for n in range(9)]
        shown = shown_lines(rows, "deploy", 300)
        self.assertLessEqual(len(shown), 300)
        self.assertTrue(all(x.startswith("- ") for x in shown.splitlines()))

    def test_no_lines_gives_nothing(self) -> None:
        self.assertEqual(shown_lines(["# Pitfalls", ""], "anything", 300), "")

    def test_a_line_with_the_segments_error_or_trigger_comes_before_more_shared_words(self) -> None:
        rows = [
            line("The word splitting of a value differs here", "word-split", "ev"),
            line("An unmatched star aborts it", "glob", "zsh: no matches found: --include=*.txt"),
            *[line(f"The build of the report ran in folder number {n}") for n in range(5)],
        ]
        digest = "The build of the report ran\nfailed: zsh: no matches found: --include=*.php"
        self.assertIn("An unmatched star", shown_lines(rows, digest, 400).splitlines()[0])
        self.assertIn("word splitting", shown_lines(rows, "word-split again", 400).splitlines()[0])


if __name__ == "__main__":
    unittest.main()
