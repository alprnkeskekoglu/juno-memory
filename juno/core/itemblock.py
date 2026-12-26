"""The lines of a Markdown file that belong to one item (#117, #124). Pure.

A write that takes an item takes all of it: "- Run `migrate_all.py` before every release" says the
opposite of itself without its next line, "  but never on the replica", and that line would then
hang on the bullet above. So a bullet goes with its continuation lines, the bullets nested in it
and its fenced code, and a sentence with the lines it is wrapped into. What starts something new
stays: a heading, a bold label, a line that introduces the list below it, a `Links:` line, a marker
comment."""

import re

from juno.core import vaultfmt
from juno.core.knowunits import BOLD_RE, BREAK_RE, BULLET_RE, HEADING_RE, fences

APART = ("Links:", "<!--")
FIELD_RE = re.compile(r"[\w][\w ]{0,30}:(\s|$)")


def width(line: str) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


def is_label(line: str) -> bool:
    found = BOLD_RE.fullmatch(line)
    return found is not None and found[2].rstrip(" :")[-1:] not in tuple(".!?")


def starts(lines: list[str], at: int, indent: int) -> bool:
    """Whether the line begins something new although no blank line is above it."""
    line = lines[at].strip()
    if line.startswith(APART) or is_label(line):
        return True
    if any(rx.match(line) for rx in (BULLET_RE, HEADING_RE)) or BREAK_RE.fullmatch(line):
        return True
    below = next((x for x in lines[at + 1 :] if x.strip()), "")
    opens = line.endswith(":") and BULLET_RE.match(below.strip())
    return bool(opens) and width(below) <= indent


def goes_on(above: str, line: str) -> bool:
    """Whether a paragraph's line is the rest of the sentence above it. Lines without a bullet
    may be one statement each (`Owner: a`, `Status: b`)."""
    above, line = above.strip(), line.strip()
    return above[-1] not in ".!?:;…" and not line[0].isupper() and not FIELD_RE.match(line)


def span(lines: list[str], at: int) -> tuple[int, int]:
    """[start, end) of the item whose first line is `at`; any other line is one alone, but the
    mark of a fence stands for the whole fence."""
    mask = fences(lines)
    if mask[at]:
        marks = [i for i, x in enumerate(lines) if mask[i] and vaultfmt.FENCE_RE.match(x.strip())]
        pair = marks.index(at) // 2 * 2 if at in marks else -1
        return (marks[pair], marks[pair + 1] + 1) if pair >= 0 else (at, at + 1)
    line = lines[at].strip()
    front = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 0)
    if lines[0].rstrip() == "---" and at <= front:
        return at, at + 1
    bullet = bool(BULLET_RE.match(line))
    if not bullet and (not line or line.startswith("|") or starts(lines, at, 0)):
        return at, at + 1
    if not bullet and at and lines[at - 1].strip() and not mask[at - 1]:
        if not starts(lines, at - 1, 0):
            return at, at + 1  # inside a paragraph
        if BULLET_RE.match(lines[at - 1].strip()):
            return at, at + 1  # the second line of a bullet
    return at, end_of(lines, mask, at, bullet)


def end_of(lines: list[str], mask: list[bool], at: int, bullet: bool) -> int:
    indent, end, blank, i = width(lines[at]), at + 1, False, at + 1
    while i < len(lines):
        if not lines[i].strip():
            blank, i = True, i + 1
            continue
        deeper = bullet and width(lines[i]) > indent
        if mask[i]:
            i += 1
            while not vaultfmt.FENCE_RE.match(lines[i].strip()):
                i += 1
        elif (not deeper and (blank or starts(lines, i, indent))) or (
            not bullet and not goes_on(lines[end - 1], lines[i])
        ):
            break
        i += 1
        end, blank = i, False
    return end


def stamped(block: str, tail: str) -> str:
    """The archive entry of an item: `tail` ends its first line, the others stand as they were."""
    first, rest = block.partition("\n")[::2]
    return f"{first}{tail}\n{rest}" if rest else first + tail
