import io
import unittest
from unittest import mock

from juno.cmd import init, initui
from tests.support import SandboxCase


class Plain(unittest.TestCase):
    def test_plain_say_prints_the_message_unchanged(self) -> None:
        with mock.patch.object(initui, "fancy", return_value=False):
            buffer = io.StringIO()
            with mock.patch("sys.stdout", buffer):
                initui.say("vault: created /x/juno-vault")
        self.assertEqual(buffer.getvalue(), "vault: created /x/juno-vault\n")

    def test_plain_ask_returns_the_question(self) -> None:
        with mock.patch.object(initui, "fancy", return_value=False):
            self.assertEqual(initui.ask("Juno style: 1) calm [4]: "), "Juno style: 1) calm [4]: ")

    def test_no_color_turns_fancy_off(self) -> None:
        with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
            self.assertFalse(initui.fancy())


class Render(unittest.TestCase):
    def test_known_lines_become_check_marks(self) -> None:
        cases = {
            "interpreter: /opt/py (3.14)": "Python",
            "vault: created /x/juno-vault": "(new)",
            "settings: merged into /x/settings.json (backup /y)": "settings merged",
            "config: [jira] prefixes = ABC, OPS": "ABC, OPS",
        }
        for plain, part in cases.items():
            with self.subTest(plain=plain):
                line = initui.render(plain) or ""
                self.assertIn("✓", line)
                self.assertIn(part, line)

    def test_lines_the_summary_covers_are_hidden(self) -> None:
        for plain in ("jira: off; later", "status band: run: x"):
            with self.subTest(plain=plain):
                self.assertIsNone(initui.render(plain))

    def test_a_missing_plugin_is_a_warning_with_its_command(self) -> None:
        self.assertIn("run: x", initui.render("plugin: not installed; run: x") or "")

    def test_unknown_lines_pass_through(self) -> None:
        self.assertIn("something new", initui.render("memory import: something new") or "")

    def test_migration_lines(self) -> None:
        older = "vault: schema 11 is older than 12; juno migrate would take these steps:"
        self.assertIn("!", initui.render(older) or "")
        self.assertIn("11 → 12", initui.render("migrate: schema 11 -> 12 (dry run)") or "")
        self.assertIsNone(initui.render("migrate: schema 11 -> 12"))
        done = initui.render("migrate: now at schema 12 (backup /s/backups/migrate-x-v11)") or ""
        self.assertIn("✓", done)
        self.assertIn("✓", initui.render("vault: /x/v migrated to schema 12") or "")
        listed = initui.render("migrate: 2 notes with no body line (juno migrate --notes)") or ""
        self.assertIn("juno migrate --notes", listed)
        self.assertNotIn("migrate:", listed)
        self.assertIsNone(initui.render("migrate: left as is; run later: juno migrate --notes"))

    def test_errors_are_marked(self) -> None:
        self.assertIn("✗", initui.render("Juno: vault refused") or "")

    def test_fancy_ask_keeps_the_question_text_and_moves_the_hint_down(self) -> None:
        with mock.patch.object(initui, "fancy", return_value=True):
            prompt = initui.ask("Do you track your work in Jira? With it, tickets. [y/N] ")
        self.assertIn("Do you track your work in Jira?", prompt)
        self.assertIn("\n", prompt)
        self.assertIn("With it, tickets.", prompt.splitlines()[1])


class PluginInstall(SandboxCase):
    def args(self, settings: str | None) -> object:
        return mock.Mock(claude_settings=settings)

    def test_commands_include_the_marketplace_and_the_band_when_wanted(self) -> None:
        commands = init.plugin_commands(self.sb.settings, True)
        self.assertEqual(commands[0][:4], ["claude", "plugin", "marketplace", "add"])
        self.assertEqual(
            commands[1:],
            [
                ["claude", "plugin", "install", "juno@juno-local"],
                ["claude", "plugin", "install", "juno-ui@juno-local"],
            ],
        )

    def test_never_offered_for_a_settings_file_given_on_the_command_line(self) -> None:
        from juno import config

        cfg = config.load(self.sb.env)
        with (
            mock.patch.object(initui, "fancy", return_value=True),
            mock.patch.object(init, "interactive", return_value=True),
            mock.patch.object(initui, "claude_on_path", return_value=True),
            mock.patch("builtins.input", side_effect=AssertionError("asked")),
            mock.patch.object(initui, "run_claude", side_effect=AssertionError("ran")),
        ):
            pending = init.offer_plugin_install(
                self.args(self.sb.settings), cfg, self.sb.settings, False
            )
        self.assertEqual(len(pending), 2)

    def test_yes_runs_each_command_and_leaves_nothing_pending(self) -> None:
        from juno import config

        cfg = config.load(self.sb.env)
        ran: list[list[str]] = []

        def record(argv: list[str]) -> tuple[bool, str]:
            ran.append(argv)
            return True, ""

        with (
            mock.patch.object(initui, "fancy", return_value=True),
            mock.patch.object(init, "interactive", return_value=True),
            mock.patch.object(init, "default_claude", return_value=True),
            mock.patch.object(initui, "claude_on_path", return_value=True),
            mock.patch.object(initui, "spinner", mock.MagicMock()),
            mock.patch("builtins.input", return_value=""),
            mock.patch.object(initui, "run_claude", side_effect=record),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            pending = init.offer_plugin_install(self.args(None), cfg, self.sb.settings, True)
        self.assertEqual(pending, [])
        self.assertEqual(len(ran), 3)

    def test_a_failure_leaves_the_rest_to_run_by_hand(self) -> None:
        from juno import config

        cfg = config.load(self.sb.env)
        with (
            mock.patch.object(initui, "fancy", return_value=True),
            mock.patch.object(init, "interactive", return_value=True),
            mock.patch.object(init, "default_claude", return_value=True),
            mock.patch.object(initui, "claude_on_path", return_value=True),
            mock.patch.object(initui, "spinner", mock.MagicMock()),
            mock.patch("builtins.input", return_value="y"),
            mock.patch.object(initui, "run_claude", return_value=(False, "boom")),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            pending = init.offer_plugin_install(self.args(None), cfg, self.sb.settings, False)
        self.assertEqual(len(pending), 2)


if __name__ == "__main__":
    unittest.main()
