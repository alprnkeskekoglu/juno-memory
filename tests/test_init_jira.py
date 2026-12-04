import os
import tomllib
import unittest
from unittest import mock

from juno import config
from juno.cmd import init
from juno.core import tomlio
from tests.support import SandboxCase

QUESTION = "Do you track your work in Jira?"


class Prefixes(unittest.TestCase):
    def test_parse_upper_cases_dedupes_and_reports_bad(self) -> None:
        good, bad = init.parse_prefixes(" abc, OPS-  abc 1x, n")
        self.assertEqual(good, ["ABC", "OPS"])
        self.assertEqual(bad, ["1x", "n"])

    def test_set_table_str_adds_and_replaces(self) -> None:
        text = tomlio.set_table_str("", "jira", "base_url", "https://a.example")
        text = tomlio.set_table_str(text + "[x]\ny = 1\n", "jira", "base_url", "https://b.example")
        data = tomllib.loads(text)
        self.assertEqual(data["jira"]["base_url"], "https://b.example")
        self.assertEqual(data["x"]["y"], 1)


class Offer(SandboxCase):
    def init(self, answers: dict[str, str], tty: bool = True) -> tuple[int, str, list[str]]:
        asked: list[str] = []

        def fake_input(question: str) -> str:
            asked.append(question)
            for start, value in answers.items():
                if start in question:
                    return value
            return "n"

        with (
            mock.patch.object(init, "interactive", return_value=tty),
            mock.patch("builtins.input", fake_input),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args())
        return code, out, asked

    def jira(self) -> dict:
        cfg = config.load(self.sb.env)
        return {
            "prefixes": cfg.get_list("jira", "prefixes"),
            "base_url": cfg.get_str("jira", "base_url"),
        }

    def test_yes_writes_prefixes_and_base_url(self) -> None:
        code, out, _ = self.init(
            {QUESTION: "y", "prefixes": "abc, ops", "base URL": "https://acme.atlassian.net/"}
        )
        self.assertEqual(code, 0, out)
        expected = {"prefixes": ["ABC", "OPS"], "base_url": "https://acme.atlassian.net"}
        self.assertEqual(self.jira(), expected)
        self.assertIn("[jira] prefixes = ABC, OPS", out)

    def test_no_leaves_jira_off_and_is_asked_once(self) -> None:
        _, out, asked = self.init({QUESTION: "n"})
        self.assertEqual(sum(QUESTION in q for q in asked), 1)
        self.assertEqual(self.jira()["prefixes"], [])
        self.assertIn("jira: off", out)
        _, _, asked = self.init({QUESTION: "y"})
        self.assertEqual(sum(QUESTION in q for q in asked), 0)

    def test_yes_without_prefix_stays_off(self) -> None:
        _, out, _ = self.init({QUESTION: "y", "prefixes": "", "base URL": ""})
        self.assertEqual(self.jira()["prefixes"], [])
        self.assertIn("no prefix given", out)

    def test_non_interactive_asks_nothing(self) -> None:
        _, out, asked = self.init({}, tty=False)
        self.assertFalse(any(QUESTION in q for q in asked))
        self.assertIn("jira: off", out)


class TicketFolder(SandboxCase):
    def vault(self) -> str:
        return config.load(self.sb.env).vault

    def test_without_jira_the_vault_has_no_tasks_folder(self) -> None:
        with mock.patch.object(init, "interactive", return_value=False):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isdir(os.path.join(self.vault(), "handoffs")))
        self.assertFalse(os.path.exists(os.path.join(self.vault(), "tasks")))

    def test_with_jira_the_vault_gets_the_tasks_folder(self) -> None:
        os.makedirs(os.path.dirname(self.sb.config), exist_ok=True)
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write('\n[jira]\nprefixes = ["ABC"]\n')
        with mock.patch.object(init, "interactive", return_value=False):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isdir(os.path.join(self.vault(), "tasks")))


if __name__ == "__main__":
    unittest.main()
