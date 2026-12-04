import unittest

from juno.core import doctor_language as dl


class OwnText(unittest.TestCase):
    def test_quotes_evidence_and_metadata_are_not_own_text(self) -> None:
        cases = [
            '- 2026-11-03 · Keep cost down · src: user ab12 · "maliyeti artırmak yok"',
            "- A run dies when a session closes · triggers: backfill · Haklısın · 2026-11-20",
            "- Coverage is 90 on the upload step (user: 80 yapalım testleri).",
            "- Confirmed by Ayşe Gül Çelik on Slack.",
            "# Handoffs: kahve-makinesi-ayarlari",
            "- The repo's runners and the user's chart don't need it.",
            "- See https://example.test/a(b) and `bu bir kod`.",
        ]
        for line in cases:
            with self.subTest(line=line):
                self.assertEqual(dl.not_english({"x.md": line + "\n"}), [])

    def test_turkish_prose_outside_quotes_is_found(self) -> None:
        text = "---\ntitle: t\n---\n- eski raporlara gerek yok bakmaya (user x)\n"
        self.assertEqual(dl.not_english({"tasks/A-1.md": text}), ["tasks/A-1.md:4"])

    def test_mixed_rule_body_is_found(self) -> None:
        line = "- 2026-11-03 · Never assume, tahminle iş yapma: verify · src: user a"
        self.assertEqual(dl.not_english({"rules/global.md": line}), ["rules/global.md:1"])

    def test_front_matter_code_fences_and_card_headings_are_skipped(self) -> None:
        text = (
            "---\ntitle: bu bir başlık\n---\n"
            "## 2026-12-04 02:11 · - · kurulum ve dil · 9c353231\n"
            "```\nbu kod değil\n```\n"
        )
        self.assertEqual(dl.not_english({"handoffs/x.md": text}), [])


class VoiceFile(unittest.TestCase):
    def test_voice_examples_stay_in_the_users_language(self) -> None:
        text = "# Voice\n\nExamples (verbatim, the user's own):\n- tamam bunu yarın bakarız\n"
        self.assertEqual(dl.not_english({"self/voice.md": text}), [])
        self.assertEqual(dl.not_english({"self/values.md": text}), ["self/values.md:4"])


class Check(unittest.TestCase):
    def test_pass_and_warn(self) -> None:
        self.assertEqual(dl.language_checks({"a.md": "- all English here\n"})[0][0], "PASS")
        files = {f"n{i}.md": "- bu satır Türkçe yazıldı\n" for i in range(7)}
        status, name, text = dl.language_checks(files)[0]
        self.assertEqual((status, name), ("WARN", "language"))
        self.assertIn("7 lines", text)
        self.assertIn("and 2 more", text)
        self.assertIn("juno rule", text)


if __name__ == "__main__":
    unittest.main()
