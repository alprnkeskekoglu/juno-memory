import os
import unittest
from unittest import mock

from juno import config
from juno.cmd import init
from tests.support import SandboxCase

QUESTION = "Which language do you write to Claude in?"


class Locale(unittest.TestCase):
    def test_turkish_locale_suggests_tr(self) -> None:
        self.assertEqual(init.locale_preset({"LANG": "tr_TR.UTF-8"}), "tr")

    def test_lc_all_wins_over_lang(self) -> None:
        self.assertEqual(init.locale_preset({"LC_ALL": "en_US.UTF-8", "LANG": "tr_TR"}), "none")

    def test_no_locale_is_none(self) -> None:
        self.assertEqual(init.locale_preset({}), "none")


class Offer(SandboxCase):
    def init(
        self, answer: str | None, tty: bool = True, lang: str = "en_US.UTF-8"
    ) -> tuple[int, str, list[str]]:
        asked: list[str] = []

        def fake_input(question: str) -> str:
            asked.append(question)
            if QUESTION not in question:
                return "n"
            if answer is None:
                raise EOFError
            return answer

        self.sb.env["LANG"] = lang
        with (
            mock.patch.object(init, "interactive", return_value=tty),
            mock.patch("builtins.input", fake_input),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args())
        return code, out, [q for q in asked if QUESTION in q]

    def preset(self) -> str:
        return config.load(self.sb.env).get_str("language", "preset")

    def test_choosing_turkish_writes_the_preset(self) -> None:
        code, out, asked = self.init("2")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.preset(), "tr")

    def test_empty_answer_takes_the_locale_default(self) -> None:
        self.init("", lang="tr_TR.UTF-8")
        self.assertEqual(self.preset(), "tr")

    def test_empty_answer_with_an_english_locale_stays_english(self) -> None:
        _, out, asked = self.init("")
        self.assertIn("[1]", asked[0])
        self.assertEqual(self.preset(), "none")
        self.assertIn("language: English", out)

    def test_eof_and_invalid_answers_leave_it_alone(self) -> None:
        for answer in (None, "9"):
            with self.subTest(answer=answer):
                marker = os.path.join(self.sb.state, init.LANGUAGE_MARKER)
                if os.path.exists(marker):
                    os.remove(marker)
                self.init(answer)
                self.assertEqual(self.preset(), "none")

    def test_asked_once(self) -> None:
        self.init("1")
        _, _, asked = self.init("2")
        self.assertEqual(asked, [])
        self.assertEqual(self.preset(), "none")

    def test_non_interactive_asks_nothing_and_hints_the_locale(self) -> None:
        _, out, asked = self.init("2", tty=False, lang="tr_TR.UTF-8")
        self.assertEqual(asked, [])
        self.assertIn('locale suggests preset = "tr"', out)
        self.assertEqual(self.preset(), "none")

    def test_a_preset_already_set_is_not_asked(self) -> None:
        os.makedirs(os.path.dirname(self.sb.config), exist_ok=True)
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write('\n[language]\npreset = "tr"\n')
        _, out, asked = self.init("1")
        self.assertEqual(asked, [])
        self.assertIn("language: Turkish (tr)", out)


if __name__ == "__main__":
    unittest.main()
