"""The look of `juno init` in a terminal: the README banner's palette and its feather.

The feather is pixel art, two pixels per character cell (upper and lower half blocks), so it
stays sharp at any font size. Letters in `FEATHER` and `WORDMARK` name an ink: w the quill
(white), o orange, g gold, c cream, p a gold particle (drawn as a dot). Colour is 24-bit when
COLORTERM says the terminal has it, else the nearest xterm-256 colour; `initui` draws the banner
only when `fancy()` is on, so plain output never sees it.
"""

import os
import re
from collections.abc import Mapping

Rgb = tuple[int, int, int]

PALETTE: dict[str, Rgb] = {
    "gold": (0xFF, 0xB4, 0x54),
    "orange": (0xFF, 0x80, 0x29),
    "cream": (0xF6, 0xEF, 0xE2),
    "grey": (0x9E, 0x99, 0x94),
    "white": (0xFF, 0xFF, 0xFF),
}
INKS = {"w": "white", "o": "orange", "g": "gold", "c": "cream", "p": "gold"}
CUBE = (0, 95, 135, 175, 215, 255)
UPPER, LOWER, FULL, DOT = "▀", "▄", "█", "·"

# A diagonal quill from lower left to upper right, the vane in orange, gold and cream bands.
FEATHER = (
    "                         p               p  ",
    "                                   o        ",
    "                         ccco ogggoooogwwww ",
    "                     o  occcoooogggwwwwg    ",
    "                    ggoooccccoowwwwgooog    ",
    "               goooggggooocwwwwoogggooo     ",
    "               goooogggwwwwcccooogggg       ",
    "            ccgggoowwwwgoooccccooogg        ",
    "         c cccgwwwwoogggoo occcooo         p",
    "        c cwwwwgggooooggg ooc cc            ",
    " p     wwwwccccggggooogg g oo           p   ",
    "   wwww   ccccccgggoooo                     ",
    "www      p   c  c gg o                      ",
    "                                            ",
)
WORDMARK = (
    "  gggg                 ",
    "   gg                  ",
    "   gg gg gg gggg   ggg ",
    "   gg gg gg gg gg gg gg",
    "gg gg gg gg gg gg gg gg",
    " ggg   gggg gg gg  ggg ",
)
MARGIN = 2
WORDMARK_ROW = 2  # the text row the wordmark starts on, beside the feather
GAP = 5


def truecolor(env: Mapping[str, str] | None = None) -> bool:
    found = (os.environ if env is None else env).get("COLORTERM", "")
    return found.strip().lower() in ("truecolor", "24bit")


def xterm256(rgb: Rgb) -> int:
    """The nearest xterm-256 colour: the 6x6x6 cube or the grey ramp, whichever is closer."""

    def level(value: int) -> int:
        return min(range(6), key=lambda i: abs(CUBE[i] - value))

    def distance(other: Rgb) -> int:
        return sum((a - b) ** 2 for a, b in zip(other, rgb, strict=True))

    r, g, b = (level(v) for v in rgb)
    cube = (CUBE[r], CUBE[g], CUBE[b])
    step = min(range(24), key=lambda i: abs(8 + 10 * i - sum(rgb) / 3))
    grey = 8 + 10 * step
    if distance(cube) <= distance((grey, grey, grey)):
        return 16 + 36 * r + 6 * g + b
    return 232 + step


def code(name: str, ground: int = 38, env: Mapping[str, str] | None = None) -> str:
    """The SGR parameters for a palette colour: 38 foreground, 48 background."""
    rgb = PALETTE[name]
    if truecolor(env):
        return f"{ground};2;{rgb[0]};{rgb[1]};{rgb[2]}"
    return f"{ground};5;{xterm256(rgb)}"


Cell = tuple[str, str, str]  # glyph, foreground ink, background ink ("" for none)


def cells(pixels: tuple[str, ...]) -> list[list[Cell]]:
    """Pair pixel rows into character rows of half blocks."""
    out = []
    for top_row in range(0, len(pixels), 2):
        top = pixels[top_row]
        bottom = pixels[top_row + 1] if top_row + 1 < len(pixels) else " " * len(top)
        row: list[Cell] = []
        for up, down in zip(top, bottom.ljust(len(top)), strict=True):
            if "p" in (up, down):
                row.append((DOT, "p", ""))
            elif up != " " and down != " ":
                row.append((FULL, up, "") if up == down else (UPPER, up, down))
            elif up != " ":
                row.append((UPPER, up, ""))
            elif down != " ":
                row.append((LOWER, down, ""))
            else:
                row.append((" ", "", ""))
        out.append(row)
    return out


def draw(row: list[Cell], color: bool) -> str:
    parts = []
    for glyph, fore, back in row:
        if not color or not fore:
            parts.append(glyph)
            continue
        params = code(INKS[fore]) + (";" + code(INKS[back], 48) if back else "")
        parts.append(f"\033[{params}m{glyph}\033[0m")
    return "".join(parts).rstrip()


def banner_lines(version: str, color: bool) -> list[str]:
    """The banner: the wordmark beside the feather, then the tagline. At most 80 columns and
    8 lines (checked by tests); `color` False gives the same glyphs without escape codes."""
    feather = cells(FEATHER)
    mark = cells(WORDMARK)
    left = MARGIN + len(WORDMARK[0]) + GAP
    blank = [(" ", "", "")] * left
    lines = []
    for number, row in enumerate(feather):
        index = number - WORDMARK_ROW
        if 0 <= index < len(mark):
            word = [(" ", "", "")] * MARGIN + mark[index]
            prefix = word + [(" ", "", "")] * (left - len(word))
        else:
            prefix = blank
        lines.append(draw(prefix + row, color))
    tagline = f"memory for Claude Code · {version}"
    shown = f"\033[{code('grey')}m{tagline}\033[0m" if color else tagline
    lines.append(" " * MARGIN + shown)
    return lines


def width(lines: list[str]) -> int:
    """Columns a banner takes on screen (escape codes take none)."""
    return max((len(re.sub(r"\033\[[0-9;]*m", "", line)) for line in lines), default=0)
