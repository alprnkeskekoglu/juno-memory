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
    def test_fits_80_columns_and_8_lines(self) -> None:
        for version in (__version__, "10.20.30.dev4"):
            for color in (True, False):
                with self.subTest(version=version, color=color):
                    lines = initlook.banner_lines(version, color)
                    self.assertLessEqual(len(lines), 8)
                    self.assertLessEqual(initlook.width(lines), 80)
                    self.assertLessEqual(max(len(ESC.sub("", line)) for line in lines), 80)

    def test_has_the_wordmark_the_tagline_and_the_feather(self) -> None:
        lines = initlook.banner_lines("1.3.0", False)
        self.assertEqual(lines[-1].strip(), "memory for Claude Code · 1.3.0")
        art = "\n".join(lines[:-1])
        self.assertGreater(sum(art.count(c) for c in "▀▄█"), 100)
        self.assertIn(initlook.DOT, art)  # particles

    def test_plain_glyphs_are_the_coloured_ones_without_codes(self) -> None:
        with mock.patch.dict(os.environ, TRUE):
            colored = initlook.banner_lines("1.3.0", True)
        plain = initlook.banner_lines("1.3.0", False)
        self.assertFalse(any("\033" in line for line in plain))
        self.assertEqual([ESC.sub("", line) for line in colored], plain)

    def test_pixel_art_is_rectangular_and_uses_known_inks(self) -> None:
        for art in (initlook.FEATHER, initlook.WORDMARK):
            self.assertEqual(len({len(row) for row in art}), 1)
            self.assertLessEqual(set("".join(art)), set(initlook.INKS) | {" "})
        self.assertLessEqual(len(initlook.FEATHER), 16)  # two pixel rows per line: 8 lines

    def test_quill_vane_bands_and_particles_take_their_palette_colours(self) -> None:
        inks = set("".join(initlook.FEATHER)) - {" "}
        self.assertEqual(inks, {"w", "o", "g", "c", "p"})
        self.assertEqual(initlook.INKS["w"], "white")
        self.assertEqual({initlook.INKS[i] for i in "ogc"}, {"orange", "gold", "cream"})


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
        self.assertFalse(any(c in out for c in "▀▄█"))
        self.assertTrue(out.startswith("interpreter: "))

    def test_fancy_banner_is_drawn_with_a_blank_line_around_it(self) -> None:
        buffer = io.StringIO()
        with (
            mock.patch.dict(os.environ, TRUE),
            mock.patch.object(
                initui.shutil, "get_terminal_size", return_value=os.terminal_size((100, 30))
            ),
            mock.patch("sys.stdout", buffer),
        ):
            initui.banner()
            expected = initlook.banner_lines(__version__, True)
        lines = buffer.getvalue().split("\n")
        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1:-2], expected)
        self.assertEqual(lines[-2:], ["", ""])

    def test_a_narrow_terminal_gets_one_line(self) -> None:
        buffer = io.StringIO()
        with (
            mock.patch.object(
                initui.shutil, "get_terminal_size", return_value=os.terminal_size((60, 30))
            ),
            mock.patch("sys.stdout", buffer),
        ):
            initui.banner()
        text = ESC.sub("", buffer.getvalue())
        self.assertEqual(text.strip(), f"Juno · memory for Claude Code · {__version__}")


if __name__ == "__main__":
    unittest.main()
