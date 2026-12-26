"""The parts of a knowledge file that mean something alone (#117). Pure.

One physical line may say the opposite of the sentence it belongs to: "Never run it unless the" on
one line and "`--force` flag is on" on the next. So a file is read as units: a bullet with its
continuation lines, a paragraph, each with the fenced code that follows it. A unit knows the unit
it needs to be understood (`parent`): the bullet it is nested in, the paragraph that introduces
its list, the heading above it."""

import re
from dataclasses import dataclass, field
from itertools import accumulate

from juno.core import vaultfmt

BULLET_RE = re.compile(r"([-*+]|\d+[.)])\s+\S")
HEADING_RE = re.compile(r"(#{1,6})\s+\S")
STEP = 2  # the indent a shown line gets per level
CODE = " " * 4


@dataclass
class Unit:
    kind: str  # "head", "bullet" or "text"
    lines: list[str]  # as shown; code lines are indented, fence marks are gone
    rows: list[int]  # where each of them stands in the body
    parent: int = -1
    indent: int = 0
    depth: int = 0
    children: list[int] = field(default_factory=list)


def fences(lines: list[str]) -> list[bool]:
    """`vaultfmt.fence_mask` for lines at any indent; a fence never closed fences nothing."""
    bare = [x.strip() for x in lines]
    mask = vaultfmt.fence_mask(bare)
    marks = [i for i, x in enumerate(bare) if vaultfmt.FENCE_RE.match(x)]
    if len(marks) % 2:
        mask[marks[-1] :] = [False] * (len(mask) - marks[-1])
    return mask


def without_comments(lines: list[str]) -> list[str]:
    """The lines without HTML comments: nobody wrote those to be shown. Fenced ones are code. One
    pass: the hook has 3 s for a file of any size."""
    text = "\n".join(lines)
    if "<!--" not in text:
        return lines
    mask, starts = fences(lines), list(accumulate((len(x) + 1 for x in lines), initial=0))
    out, at, row = [], 0, 0
    while (start := text.find("<!--", at)) >= 0:
        while starts[row + 1] <= start:
            row += 1
        end = start if mask[row] else text.find("-->", start + 4)
        if end < 0:
            break  # never closed
        out.append(text[at:start] + ("<!--" if mask[row] else "\n" * text.count("\n", start, end)))
        at = end + (4 if mask[row] else 3)
    return "".join([*out, text[at:]]).split("\n")


class Reader:
    def __init__(self) -> None:
        self.units: list[Unit] = []
        self.heads: list[tuple[int, int]] = []  # (level, unit)
        self.bullets: list[int] = []  # the open bullets, outermost first
        self.intro = -1  # the paragraph right above the open list
        self.row = 0
        self.blank = True
        self.titled = False

    def add(self, kind: str, line: str, parent: int, indent: int = 0) -> None:
        unit = Unit(kind, [line], [self.row], parent, indent)
        at = len(self.units)
        if parent >= 0:
            above = self.units[parent]
            above.children.append(at)
            nested = kind == "bullet" and above.kind == "bullet"
            unit.depth = above.depth + nested
            if kind == "text" and above.kind == "bullet":
                unit.depth = above.depth + 1
        self.units.append(unit)

    def more(self, unit: Unit, line: str) -> None:
        unit.lines.append(line)
        unit.rows.append(self.row)

    def last(self) -> Unit | None:
        return self.units[-1] if self.units else None

    def head(self) -> int:
        return self.heads[-1][1] if self.heads else -1

    def heading(self, line: str, level: int) -> None:
        self.bullets, self.intro = [], -1
        if level == 1 and not self.titled:
            self.titled = True  # the block's own first line says it
            return
        while self.heads and self.heads[-1][0] >= level:
            self.heads.pop()
        self.add("head", line, self.head())
        self.heads.append((level, len(self.units) - 1))

    def bullet(self, line: str, indent: int) -> None:
        last = self.last()
        if not self.bullets and last and last.kind == "text":
            self.intro = len(self.units) - 1
        while self.bullets and self.units[self.bullets[-1]].indent >= indent:
            self.bullets.pop()
        above = self.intro if self.intro >= 0 else self.head()
        self.add("bullet", line, self.bullets[-1] if self.bullets else above, indent)
        self.bullets.append(len(self.units) - 1)

    def text(self, line: str, indent: int) -> None:
        last = self.last()
        if last and last.kind != "head" and not self.blank:
            self.more(last, line)
            return
        while self.bullets and self.units[self.bullets[-1]].indent >= indent:
            self.bullets.pop()
        if self.bullets:
            self.add("text", line, self.bullets[-1], indent)
            return
        self.intro = -1
        # "Never do this:" and the paragraph after it are read together.
        opens = last and last.kind != "head" and last.lines[-1].endswith(":")
        self.add("text", line, len(self.units) - 1 if opens else self.head())

    def code(self, line: str) -> None:
        last = self.last()
        if last is None or last.kind == "head":
            self.add("text", CODE + line, self.head())
        else:
            self.more(last, CODE + line)


def read(body: list[str]) -> list[Unit]:
    lines = without_comments(body)
    mask, reader, shift = fences(lines), Reader(), 0
    for i, raw in enumerate(lines):
        reader.row = i
        line, indent = raw.strip(), len(raw.expandtabs(4)) - len(raw.expandtabs(4).lstrip())
        if mask[i]:
            if vaultfmt.FENCE_RE.match(line):
                shift = indent
            elif line:
                reader.code(raw.expandtabs(4)[min(shift, indent) :].rstrip())
            reader.blank = False
            continue
        if not line:
            reader.blank = True
            continue
        if line.startswith("Links:"):
            reader.blank = True
            continue
        if found := HEADING_RE.match(line):
            reader.heading(line, len(found[1]))
        elif BULLET_RE.match(line):
            reader.bullet(line, indent)
        else:
            reader.text(line, indent)
        reader.blank = False
    return reader.units


def above(units: list[Unit], at: int) -> list[int]:
    """What a unit needs to be understood, outermost first."""
    found: list[int] = []
    while units[at].parent >= 0:
        at = units[at].parent
        found.insert(0, at)
    return found


def below(units: list[Unit], at: int) -> list[int]:
    """The units that hang on this one, in file order; never those of a heading."""
    if units[at].kind == "head":
        return []
    found: list[int] = []
    for child in units[at].children:
        found += [child, *below(units, child)]
    return found
