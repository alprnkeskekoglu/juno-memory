"""The parts of a knowledge file that mean something alone (#117). Pure.

One physical line may say the opposite of the sentence it belongs to: "Never run it unless the" on
one line and "`--force` flag is on" on the next. So a file is read as units: a bullet with its
continuation lines, a paragraph, each with the fenced code that follows it. A unit knows the unit
it needs to be understood (`parent`): the bullet it is nested in, the paragraph right above its
list or table, the label or heading it stands under. "**Forbidden regions**" and "Forbidden
regions" name what follows as "## Forbidden regions" does."""

import re
from dataclasses import dataclass, field

from juno.core import fold, mdscan

BULLET_RE = re.compile(r"([-*+]|\d+[.)])\s+\S")
HEADING_RE = re.compile(r"(#{1,6})\s+\S")
BOLD_RE = re.compile(r"(\*\*|__)(?=\S)((?:(?!\1).)+)\1:?")
UNDERLINE_RE = re.compile(r"=+|-{3,}")
BREAK_RE = re.compile(r"-{3,}|\*{3,}|_{3,}")
BOLD = 7  # the level of a bold line, below every heading
LABEL_CHARS = 60
TABLE_CHARS = 600  # the rows of a longer table are units of their own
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
    return mdscan.scan(lines).code


def without_comments(lines: list[str]) -> list[str]:
    """The lines without HTML comments: nobody wrote those to be shown."""
    return mdscan.scan(lines).bare


def label(line: str) -> bool:
    """A short line that ends no sentence: it may name what follows."""
    return len(line) <= LABEL_CHARS and line[-1] not in ".!?;,…" and line[0] not in "|>"


class Reader:
    def __init__(self, title: str) -> None:
        self.title = set(fold.slug(title).split("-")) if title else None
        self.units: list[Unit] = []
        self.heads: list[tuple[int, int]] = []  # (level, unit)
        self.bullets: list[int] = []  # the open bullets, outermost first
        self.intro = -1  # the paragraph right above the open list
        self.label = -1  # the last short line that names what follows
        self.head_row = -1  # the head of the open long table
        self.row = 0
        self.lead = -1  # the bullet that ends in ":" and names the bullets level with it
        self.loose = False  # a blank line stands between it and them, so more may follow
        self.coded = False  # the line above is code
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
        if self.label == len(self.units) - 1:
            self.label = -1  # the start of a sentence
        unit.lines.append(line)
        unit.rows.append(self.row)

    def last(self) -> Unit | None:
        return self.units[-1] if self.units else None

    def head(self) -> int:
        return self.heads[-1][1] if self.heads else -1

    def heading(self, line: str, level: int) -> None:
        self.bullets, self.intro, self.label, self.lead = [], -1, -1, -1
        if level == 1 and not self.titled:
            self.titled = True
            if self.title is None or set(fold.slug(line).split("-")) <= self.title:
                return  # the block's own first line says it
        while self.heads and self.heads[-1][0] >= level:
            self.heads.pop()
        self.add("head", line, self.head())
        self.heads.append((level, len(self.units) - 1))

    def bullet(self, line: str, indent: int) -> None:
        last = self.last()
        if not self.bullets and last and last.kind == "text":
            self.intro = len(self.units) - 1
        if last and last.kind == "bullet" and last.indent == indent and self.opens(last):
            self.lead = len(self.units) - 1  # "- Never run these:" right above "- drop.sh"
            self.loose = self.blank
        elif (self.lead >= 0 and self.units[self.lead].indent > indent) or (
            self.blank and not self.loose
        ):
            self.lead = -1
        while self.bullets and self.units[self.bullets[-1]].indent >= indent:
            if self.bullets[-1] == self.lead:
                break
            self.bullets.pop()
        above = self.intro if self.intro >= 0 else self.head()
        self.add("bullet", line, self.bullets[-1] if self.bullets else above, indent)
        self.bullets.append(len(self.units) - 1)

    def opens(self, unit: Unit) -> bool:
        """Whether its last line says that more follows; a line of code says nothing."""
        return not self.coded and unit.lines[-1].endswith(":")

    def underlined(self, line: str) -> bool:
        """`Forbidden` over a line of dashes is a heading."""
        last = self.last()
        if self.blank or not last or last.kind != "text" or self.label != len(self.units) - 1:
            return False
        self.units.pop()
        if last.parent >= 0:
            self.units[last.parent].children.pop()
        self.heading(last.lines[0], 1 if line[0] == "=" else 2)
        if self.units and self.units[-1].lines[0] == last.lines[0]:
            self.units[-1].rows = last.rows
        return True

    def bold(self, line: str, indent: int) -> bool:
        """A bold line alone is a heading, but a bold sentence is one."""
        last, found = self.last(), BOLD_RE.fullmatch(line)
        inside = self.bullets and indent > self.units[self.bullets[-1]].indent
        starts = self.blank or not last or last.kind != "text"
        if not found or not starts or inside or found[2].rstrip(" :")[-1:] in tuple(".!?"):
            return False
        self.heading(line, BOLD)
        return True

    def table(self, line: str, first: bool) -> None:
        """The head of a long table, or one of its rows."""
        if first:
            self.blank = True
            self.text(line, 0)
            self.head_row = len(self.units) - 1
        else:
            self.add("text", line, self.head_row)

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
        # "Never do this:" and the paragraph after it are read together; so are a table and the
        # paragraph above it.
        opens = last and last.kind != "head" and self.opens(last)
        if last and last.kind == "text" and line[0] == "|" and not last.depth:
            opens = True
        above = self.head() if label(line) or self.label < 0 else self.label
        self.add("text", line, len(self.units) - 1 if opens else above)
        if label(line):
            self.label = len(self.units) - 1

    def code(self, line: str) -> None:
        last = self.last()
        if last is None or last.kind == "head":
            self.add("text", CODE + line, self.head())
        else:
            self.more(last, CODE + line)


def long_tables(lines: list[str], mask: list[bool]) -> dict[int, int]:
    """Row -> its place in a table over `TABLE_CHARS`."""
    found: dict[int, int] = {}
    start = 0
    for i in range(len(lines) + 1):
        if i < len(lines) and lines[i].startswith("|") and not mask[i]:
            continue
        if sum(len(x) for x in lines[start:i]) > TABLE_CHARS:
            found.update((row, row - start) for row in range(start, i))
        start = i + 1
    return found


def read(body: list[str], title: str = "") -> list[Unit]:
    """`title`: what the block says before the units; a `# ` heading that says more is kept."""
    found_in = mdscan.scan(body)
    lines, mask, reader, shift = found_in.bare, found_in.code, Reader(title), 0
    marks = {row for first, end in found_in.fences for row in (first, end - 1)}
    tables = long_tables(lines, mask)
    for i, raw in enumerate(lines):
        reader.row = i
        line, indent = raw.strip(), len(raw.expandtabs(4)) - len(raw.expandtabs(4).lstrip())
        if mask[i]:
            if i in marks:
                shift = indent
            elif line:
                reader.code(raw.expandtabs(4)[min(shift, indent) :].rstrip())
            reader.blank, reader.coded = False, True
            continue
        if not line:
            reader.blank = True
            continue
        if line.startswith("Links:"):
            reader.blank = True
            continue
        if i in tables and tables[i] != 1:
            reader.table(line, tables[i] == 0)
        elif UNDERLINE_RE.fullmatch(line) and reader.underlined(line):
            pass
        elif BREAK_RE.fullmatch(line):
            reader.blank = True
            continue
        elif reader.bold(line, indent):
            pass
        elif found := HEADING_RE.match(line):
            reader.heading(line, len(found[1]))
        elif BULLET_RE.match(line):
            reader.bullet(line, indent)
        else:
            reader.text(line, indent)
        reader.blank = reader.coded = False
    return reader.units


def above(units: list[Unit], at: int) -> list[int]:
    """What a unit needs to be understood, outermost first."""
    found: list[int] = []
    while units[at].parent >= 0:
        at = units[at].parent
        found.append(at)
    return found[::-1]


def below(units: list[Unit], at: int) -> list[int]:
    """The units that hang on this one, in file order; never those of a heading."""
    if units[at].kind == "head":
        return []
    found: list[int] = []
    todo = units[at].children[::-1]
    while todo:
        found.append(child := todo.pop())
        todo += units[child].children[::-1]
    return found


def hangs(units: list[Unit], at: int) -> list[int]:
    """The units that make no sense once this one is gone, in file order: what is nested in a
    bullet, the list or table a paragraph introduces, the paragraph after "..:". A short line
    that only names the paragraphs after it (`label`) is their heading, not a part of them."""
    found: list[int] = []
    todo = [at]
    while todo:
        unit = units[here := todo.pop()]
        found.append(here)
        todo += [c for c in unit.children[::-1] if leads(unit, units[c])]
    return found[1:]


def leads(unit: Unit, child: Unit) -> bool:
    """Whether the child is a part of what the unit says. A bullet's always are."""
    if unit.kind != "text":
        return unit.kind == "bullet"
    if child.kind == "bullet":
        return unit.lines[-1][:1] != "|"  # a table introduces nothing
    return unit.lines[-1].endswith(":") or child.lines[0][:1] == "|"
