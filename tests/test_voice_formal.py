import os
import unittest
from typing import Any

from juno.core import voicemeasure
from tests.test_voice import TOOL, VoiceCase

SECTIONED = (
    "## Background\nThe export job stops at the first empty row.\n\n"
    "## Steps\n- open the export page\n- pick the sample table\n- start the export\n\n"
    "## Expected\n- every row is written\n- the job ends with a **summary**\n"
    "- the log shows the row count\n\nImpact: exports of long tables are cut short\n"
)
MARKUP = ("bullets", "headers", "bold spans", "Label: lines")


def samples(texts: list[str], reg: str, by: str = "user") -> list[dict[str, Any]]:
    return [{"reg": reg, "by": by, "text": t, "t": float(i)} for i, t in enumerate(texts)]


def check_line(context: str) -> str:
    return next((x for x in context.splitlines() if x.startswith("Juno voice check")), "")


class FormalNotReady(VoiceCase):
    """#90: no ready formal profile means no baseline for markup, so markup is not flagged."""

    def profile(self, texts: list[str], reg: str, by: str = "user") -> voicemeasure.Profile:
        return voicemeasure.build(samples(texts, reg, by), reg, 15, None)

    def test_formal_not_ready_skips_bullets_headers_bold_and_label_lines(self) -> None:
        profile = self.profile(["The change is merged."], "formal", "edited")
        self.assertEqual((profile.n, profile.ready), (1, False))
        found = voicemeasure.check(SECTIONED, profile)
        for word in MARKUP:
            self.assertFalse([f for f in found if word in f], (word, found))

    def test_formal_not_ready_still_runs_the_checks_that_need_no_baseline(self) -> None:
        profile = self.profile(["The change is merged."], "formal", "edited")
        found = voicemeasure.check(SECTIONED + "Done \U0001f389 — shipped\n", profile)
        self.assertIn("1 emoji", found)
        self.assertIn("1 em dashes, arrows or separators", found)
        self.assertNotIn("6 bullets", found)

    def test_casual_not_ready_still_flags_bullets(self) -> None:
        profile = self.profile(["yo merged"], "voice")
        self.assertFalse(profile.ready)
        found = voicemeasure.check("- aaa\n- bbb\n- ccc", profile)
        self.assertIn("3 bullets", found)
        found = voicemeasure.check(SECTIONED, profile)
        self.assertIn("6 bullets", found)
        self.assertIn("3 headers", found)

    def test_no_profile_keeps_the_markup_checks(self) -> None:
        found = voicemeasure.check(SECTIONED, None)
        self.assertIn("6 bullets", found)
        self.assertIn("3 headers", found)
        self.assertIn("1 bold spans", found)
        self.assertIn("1 Label: lines", found)

    def test_formal_ready_with_bullets_is_unchanged(self) -> None:
        texts = [f"The change {i} is merged.\n- tests pass\n- docs updated" for i in range(15)]
        profile = self.profile(texts, "formal")
        self.assertTrue(profile.ready)
        assert profile.measures is not None
        self.assertGreaterEqual(profile.measures.bullets, 0.3)
        found = voicemeasure.check(SECTIONED, profile)
        self.assertFalse([f for f in found if "bullets" in f], found)
        self.assertIn("3 headers", found)
        self.assertIn("1 Label: lines", found)

    def issue_body(self) -> str:
        path = os.path.join(self.sb.root, "issue.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(SECTIONED)
        return path

    def pre(self, tool: str, tool_in: dict[str, Any]) -> str:
        out = self.hook(
            "pre_tool_use", self.payload("pre_tool_use", tool_name=tool, tool_input=tool_in)
        )
        return self.context(out)

    def test_issue_create_with_a_sectioned_body_gets_no_voice_check(self) -> None:
        self.seed(["The change is merged."], "formal", by="edited")
        self.prompt("hello there")
        cmd = f"gh issue create --title t --body-file {self.issue_body()}"
        out = self.pre("Bash", {"command": cmd})
        self.assertIn("Register: formal", out)
        self.assertEqual(check_line(out), "")

    def test_pr_comment_stays_voice_and_its_markup_is_flagged(self) -> None:
        self.seed(["The change is merged."], "formal", by="edited")
        self.prompt("hello there")
        cmd = f"gh pr comment 5 --body-file {self.issue_body()}"
        line = check_line(self.pre("Bash", {"command": cmd}))
        self.assertIn("register voice", line)
        self.assertIn("6 bullets", line)
        self.assertIn("3 headers", line)

    def test_a_voice_cue_on_a_formal_target_still_flags_markup(self) -> None:
        self.prompt("write a comment for this issue, in my voice")
        line = check_line(self.pre("mcp__tracker__add_comment", {"body": SECTIONED}))
        self.assertIn("register voice", line)
        self.assertIn("6 bullets", line)

    def test_a_formal_cue_on_a_chat_target_skips_markup(self) -> None:
        self.assertIn("Register: formal", self.prompt("write a message to him about it, formal"))
        self.assertEqual(check_line(self.pre(TOOL, {"text": SECTIONED})), "")


if __name__ == "__main__":
    unittest.main()
