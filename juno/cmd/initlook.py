"""The colours of `juno init` in a terminal: the README palette, and the two-line banner.

Colour is 24-bit when COLORTERM says the terminal has it, else the nearest xterm-256 colour.
`initui` uses colour only when `fancy()` is on, so plain output never sees it.
"""

import os
from collections.abc import Mapping

Rgb = tuple[int, int, int]

PALETTE: dict[str, Rgb] = {
    "gold": (0xFF, 0xB4, 0x54),
    "orange": (0xFF, 0x80, 0x29),
    "grey": (0x9E, 0x99, 0x94),
}
CUBE = (0, 95, 135, 175, 215, 255)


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


def banner_lines(version: str, color: bool) -> list[str]:
    """`Juno` in bold gold, then the tagline in grey; `color` False gives the bare text."""
    name, tagline = "Juno", f"memory for Claude Code · {version}"
    if color:
        name = f"\033[1;{code('gold')}m{name}\033[0m"
        tagline = f"\033[{code('grey')}m{tagline}\033[0m"
    return [f"  {name}", f"  {tagline}"]
