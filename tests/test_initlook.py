import io
import os
import re
import unittest
from unittest import mock

from juno import __version__
from juno.cmd import init, initlook, initui
from tests.support import SandboxCase

ESC = re.compile(r"\033\[[0-9;]*m")
TRUE = {"COLORTERM": "truecolor"}


def without_colorterm() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "COLORTERM"}


class Banner(unittest.TestCase):
    def test_two_lines_name_then_tagline(self) -> None:
        self.assertEqual(
            initlook.banner_lines("1.3.0", False),
            ["  Juno", "  memory for Claude Code · 1.3.0"],
        )

    def test_name_is_bold_gold_and_tagline_grey(self) -> None:
        with mock.patch.dict(os.environ, TRUE):
            name, tagline = initlook.banner_lines("1.3.0", True)
        self.assertEqual(name, "  \033[1;38;2;255;180;84mJuno\033[0m")
        self.assertEqual(tagline, "  \033[38;2;158;153;148mmemory for Claude Code · 1.3.0\033[0m")
        with mock.patch.dict(os.environ, without_colorterm(), clear=True):
            name, tagline = initlook.banner_lines("1.3.0", True)
        self.assertIn("1;38;5;215m", name)
        self.assertIn("38;5;246m", tagline)

    def test_plain_lines_are_the_coloured_ones_without_codes(self) -> None:
        with mock.patch.dict(os.environ, TRUE):
            colored = initlook.banner_lines("1.3.0", True)
        plain = initlook.banner_lines("1.3.0", False)
        self.assertFalse(any("\033" in line for line in plain))
        self.assertEqual([ESC.sub("", line) for line in colored], plain)


class Colour(unittest.TestCase):
    def test_truecolor_uses_24_bit(self) -> None:
        for value in ("truecolor", "24bit", "TrueColor"):
            with self.subTest(value=value):
                env = {"COLORTERM": value}
                self.assertEqual(initlook.code("gold", env=env), "38;2;255;180;84")
                self.assertEqual(initlook.code("orange", 48, env), "48;2;255;128;41")

    def test_otherwise_the_nearest_xterm_256(self) -> None:
        for env in ({}, {"COLORTERM": "yes"}):
            with self.subTest(env=env):
                self.assertEqual(initlook.code("gold", env=env), "38;5;215")
                self.assertEqual(initlook.code("orange", env=env), "38;5;208")

    def test_nearest_xterm_256_picks_cube_or_grey(self) -> None:
        self.assertEqual(initlook.xterm256((255, 180, 84)), 215)
        self.assertEqual(initlook.xterm256((0, 0, 0)), 16)
        self.assertEqual(initlook.xterm256((158, 153, 148)), 246)
        self.assertEqual(initlook.xterm256((128, 128, 128)), 244)

    def test_the_environment_is_read_at_call_time(self) -> None:
        with mock.patch.dict(os.environ, TRUE):
            self.assertTrue(initlook.code("grey").startswith("38;2;"))
        with mock.patch.dict(os.environ, without_colorterm(), clear=True):
            self.assertTrue(initlook.code("grey").startswith("38;5;"))

    def test_accents_follow_the_palette(self) -> None:
        with mock.patch.dict(os.environ, TRUE):
            self.assertIn("38;2;255;180;84", initui.accent("x"))
            self.assertIn("38;2;158;153;148", initui.dim("x"))
            self.assertIn("38;2;255;128;41", initui.warn("x"))
            self.assertIn("\033[32m✓", initui.ok("Vault"))  # success stays green


class Plain(SandboxCase):
    def test_no_color_and_dumb_terminals_are_plain(self) -> None:
        for env in ({"NO_COLOR": "1"}, {"TERM": "dumb"}):
            with self.subTest(env=env), mock.patch.dict(os.environ, env):
                self.assertFalse(initui.fancy())

    def test_plain_init_prints_no_banner_and_no_escape_codes(self) -> None:
        with (
            mock.patch.dict(os.environ, TRUE),
            mock.patch.object(init, "interactive", return_value=False),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 0, out)
        self.assertNotIn("\033", out)
        self.assertNotIn("memory for Claude Code", out)
        self.assertTrue(out.startswith("interpreter: "))

    def test_fancy_banner_is_drawn_with_a_blank_line_around_it(self) -> None:
        buffer = io.StringIO()
        with (
            mock.patch.dict(os.environ, TRUE),
            mock.patch("sys.stdout", buffer),
        ):
            initui.banner()
            expected = initlook.banner_lines(__version__, True)
        lines = buffer.getvalue().split("\n")
        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1:-2], expected)
        self.assertEqual(lines[-2:], ["", ""])


if __name__ == "__main__":
    unittest.main()
