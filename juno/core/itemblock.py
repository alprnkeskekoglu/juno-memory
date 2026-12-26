"""The lines of a Markdown file that belong to one item (#117, #124). Pure.

A write that takes an item takes all of it: "- Run `migrate_all.py` before every release" says the
opposite of itself without its next line, "  but never on the replica", and that line would then
hang on the bullet above. So a bullet goes with its continuation lines, the bullets nested in it
and its fenced code, a sentence with the lines it is wrapped into, and a lead-in with the list or
table it introduces (`knowunits.hangs`). What starts something new stays: a heading, a bold label,
a `Links:` line, a marker comment. A write that adds an item puts it where no lead-in or heading
speaks about it, and never inside another item (`insert`)."""

import re
from collections.abc import Sequence
from functools import cached_property

from juno.core import knowunits, mdscan
from juno.core.knowunits import BOLD_RE, BREAK_RE, BULLET_RE, HEADING_RE

APART = ("Links:", "<!--")
FIELD_RE = re.compile(r"[\w][\w ]{0,30}:\s")
# A line that ends in one of these ends no sentence, whatever the next line begins with.
MORE_RE = re.compile(
    r"(?:,|\b(?:an|the|and|or|but|not|no|never|only|if|unless|until|when|than|as|is|are|be|to|of|"
    r"on|in|at|for|from|with|by|ve|veya|ile|ama|ancak))$",
    re.I,
)
MARKS_RE = re.compile(r"<!--|-->")
MORE = "## More"  # the heading an added line brings when all others speak about something else


def width(line: str) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


def reworded(line: str, text: str) -> str:
    """`text` in the place of `line`: with its indent, and its bullet unless it brings one."""
    own, found = line.lstrip(), BULLET_RE.match(line.strip())
    mark = f"{found[1]} " if found and not BULLET_RE.match(text.lstrip()) else ""
    return line[: len(line) - len(own)] + mark + (text if own == line else text.lstrip())


def is_label(line: str) -> bool:
    found = BOLD_RE.fullmatch(line)
    return found is not None and found[2].rstrip(" :")[-1:] not in tuple(".!?")


def goes_on(above: str, line: str) -> bool:
    """Whether a paragraph's line is the rest of the sentence above it. Lines without a bullet
    may be one statement each (`Owner: a`, `Status: b`)."""
    deeper = width(line) > width(above)
    above, line = above.strip(), line.strip()
    if deeper or MORE_RE.search(above):
        return True
    return above[-1] not in ".!?:;…" and not line[0].isupper() and not FIELD_RE.match(line)


class Items:
    """The items of one file or section; `lines` is not changed while it is in use."""

    def __init__(self, lines: Sequence[str]) -> None:
        self.lines = list(lines)
        front = 0
        if self.lines and self.lines[0].rstrip() == "---":
            ends = (i for i in range(1, len(self.lines)) if self.lines[i].rstrip() == "---")
            front = next(ends, -1) + 1
        self.front = front  # the first row after the front matter
        self.scan = mdscan.scan(self.lines)
        self.bare = self.scan.bare

    @cached_property
    def units(self) -> list[knowunits.Unit]:
        return knowunits.read(self.lines[self.front :])

    @cached_property
    def by_row(self) -> dict[int, int]:
        """Row -> the unit that shows it."""
        return {self.front + row: at for at, u in enumerate(self.units) for row in u.rows}

    def bullets(self, start: int = 0, end: int | None = None) -> list[int]:
        """The rows of the live `- ` items at the margin."""
        dead, stop = self.scan.dead, len(self.lines) if end is None else end
        rows = range(max(start, self.front), stop)
        return [i for i in rows if not dead[i] and self.bare[i].startswith("- ")]

    def comment(self, at: int) -> bool:
        """Whether the row is, or begins, inside a comment."""
        inside = any(first < at < end for first, end in self.scan.comments)
        return self.scan.hidden[at] or inside

    def starts(self, at: int, indent: int) -> bool:
        """Whether the line begins something new although no blank line is above it."""
        line = self.lines[at].strip()
        if line.startswith(APART) or is_label(line):
            return True
        if any(rx.match(line) for rx in (BULLET_RE, HEADING_RE)) or BREAK_RE.fullmatch(line):
            return True
        after = next((i for i in range(at + 1, len(self.lines)) if self.bare[i].strip()), at)
        below = self.lines[after]
        opens = after > at and line.endswith(":") and BULLET_RE.match(below.strip())
        return bool(opens) and width(below) <= indent

    def span(self, at: int) -> tuple[int, int]:
        """[start, end) of the item whose first line is `at`; any other line is one alone, but
        the mark of a fence stands for the whole fence."""
        if self.scan.code[at]:
            found = (f for f in self.scan.fences if at in (f[0], f[1] - 1))
            return next(found, (at, at + 1))
        line = self.lines[at].strip()
        if at < self.front or self.comment(at):
            return at, at + 1
        bullet = bool(BULLET_RE.match(line))
        if not bullet and (not line or line.startswith("|") or self.apart(at)):
            return at, at + 1
        if not bullet and self.inside(at):
            return at, at + 1
        return at, self.end_of(at, bullet)

    @cached_property
    def lazy(self) -> list[bool]:
        """Whether the row is in the block of lines a bullet opens, below its first line."""
        out, opened = [False] * len(self.lines), False
        for i in range(self.front, len(self.lines)):
            line = self.bare[i].strip()
            if self.scan.code[i] or not line or self.apart(i):
                opened = False
            elif BULLET_RE.match(line):
                opened = True
            else:
                out[i] = opened
        return out

    def inside(self, at: int) -> bool:
        """Whether the line is the rest of a sentence, or a further line of a bullet."""
        above = at - 1
        if above < self.front or not self.bare[above].strip() or self.scan.code[above]:
            return False
        return self.lazy[at] or (
            not self.apart(above) and goes_on(self.lines[above], self.lines[at])
        )

    def apart(self, at: int) -> bool:
        """A line that is no item: a heading, a label, a break, a `Links:` line, a comment."""
        line = self.lines[at].strip()
        return (
            line.startswith(APART)
            or is_label(line)
            or bool(HEADING_RE.match(line) or BREAK_RE.fullmatch(line))
        )

    def end_of(self, at: int, bullet: bool) -> int:
        indent, end, blank, i = width(self.lines[at]), at + 1, False, at + 1
        fences = dict(self.scan.fences)
        while i < len(self.lines):
            if not self.bare[i].strip() and not self.scan.code[i]:
                blank, i = True, i + 1
                continue
            deeper = bullet and width(self.lines[i]) > indent
            if self.scan.code[i]:
                i = fences[i]
            elif deeper:
                i += 1
            elif blank or not goes_on(self.lines[end - 1], self.lines[i]):
                if blank or not bullet or self.starts(i, indent):
                    break
                i += 1
            elif self.apart(i) or BULLET_RE.match(self.lines[i].strip()):
                break
            else:
                i += 1
            end, blank = i, False
        return self.closed(at, max(end, self.hanging(at, end)))

    def hanging(self, at: int, end: int) -> int:
        """The end of what hangs on the lines up to `end`: the list under a lead-in, a table."""
        unit = self.by_row.get(end - 1, -1)
        here = self.units[unit] if unit >= 0 else None
        if here is None or self.front + here.rows[-1] != end - 1:
            return end  # code, or more statements of the same paragraph
        parts = knowunits.hangs(self.units, unit)
        return max([end, *(self.front + self.units[i].rows[-1] + 1 for i in parts)])

    def closed(self, at: int, end: int) -> int:
        """The end with the fence or comment that the last line opened."""
        for first, stop in (*self.scan.fences, *self.scan.comments):
            if at <= first < end < stop:
                end = stop
        return end

    def names_more(self, at: int) -> bool:
        """Whether lines below stay that would say something else without this one: it is their
        label, or the second line of their lead-in ("Never do these" / "on production:")."""
        unit = self.by_row.get(at, -1)
        if unit < 0 or self.scan.code[at] or self.lines[at].lstrip().startswith("|"):
            return False
        here = self.units[unit]
        named = [self.units[i] for i in here.children]
        if at != self.front + here.rows[0]:
            return here.kind == "text" and self.span(at)[1] == at + 1 and bool(named)
        return any(here.kind == "head" or not knowunits.leads(here, x) for x in named)

    def above(self, at: int) -> list[knowunits.Unit]:
        """What the item at this row stands under, outermost first."""
        unit = self.by_row.get(at, -1)
        return [self.units[i] for i in knowunits.above(self.units, unit)] if unit >= 0 else []


def blocks(text: str) -> list[str]:
    """A section cut into the parts that stand alone, in order, without the blank lines between
    them: an item with all its lines, a fence, a comment, a heading or label with all it names."""
    found = Items(mdscan.rows(text))
    units, out, at = found.units, [], found.front
    heads = [found.front + u.rows[0] for u in units if u.kind == "head" and u.parent < 0]
    touched = dict(found.scan.comments)
    while at < len(found.lines):
        if not found.lines[at].strip():
            at += 1
            continue
        if at in heads:
            end = next((h for h in heads if h > at), len(found.lines))
        else:
            end = max(found.span(at)[1], touched.get(at, 0))
        last = max(i for i in range(at, end) if found.lines[i].strip())
        out.append("\n".join(found.lines[at : last + 1]))
        at = end
    return out


def is_bullet(block: str) -> bool:
    return block.startswith("- ")


def joined(parts: Sequence[str]) -> list[str]:
    """The lines of these blocks, a blank one wherever two of them would run into each other."""
    out: list[str] = []
    for n, part in enumerate(parts):
        close = n and is_bullet(part) and is_bullet(parts[n - 1])
        out += [""] if n and (not close or parts[n - 1].endswith(":")) else []
        out += mdscan.rows(part)
    return out


def merged(own: Sequence[str], *others: Sequence[str]) -> list[str]:
    """The blocks of `own` and then those of the others it does not have. A bullet goes behind the
    last plain one, so that no lead-in or heading of `own` speaks about it."""
    out = list(dict.fromkeys(own))
    for block in (b for other in others for b in other):
        if block in out:
            continue
        last = max((i for i, x in enumerate(out) if is_bullet(x)), default=-1)
        out.insert(last + 1 if is_bullet(block) else len(out), block)
    return out


def span(lines: Sequence[str], at: int) -> tuple[int, int]:
    return Items(lines).span(at)


def hangs(lines: Sequence[str], at: int) -> bool:
    """Whether the line says something only together with a line above it."""
    found = Items(lines)
    unit = found.by_row.get(at, -1)
    if found.comment(at) or found.above(at) or unit < 0:
        return True
    first = found.front + found.units[unit].rows[0]
    return first != at or any(found.span(i)[1] > at for i in range(at))


def take(lines: Sequence[str], at: int) -> tuple[int, int, str, list[str]]:
    """What a `forget` of this line takes: [start, end), the text that goes and what stays in its
    place. In a comment that is the text of the one line, never a comment mark."""
    found = Items(lines)
    start, end = found.span(at)
    if not found.comment(at) or found.scan.code[at]:
        return start, end, "\n".join(lines[start:end]), []
    marks = MARKS_RE.findall(lines[at])
    gone = MARKS_RE.sub("", lines[at]).rstrip() if marks else lines[at]
    return at, at + 1, gone, [" ".join(marks)] if marks else []


def turned(lines: Sequence[str], start: int, end: int, stay: Sequence[str] = ()) -> tuple[int, str]:
    """(row, the words) of the first line that would stand under other words once
    `lines[start:end]` is only `stay`; (-1, "") for none. The table after "Never do this:" and its
    only bullet would become what must never be done."""
    old, new = Items(lines), Items([*lines[:start], *stay, *lines[end:]])
    shift = end - start - len(stay)

    def place(found: Items, row: int, back: int) -> list[int]:
        """The rows of what the line at `row` stands under, itself last, as `lines` counts."""
        at = found.by_row[row]
        rows = [
            found.units[i].rows[0] + found.front for i in (*knowunits.above(found.units, at), at)
        ]
        return [r if r < start else r + back for r in rows]

    for row in sorted(new.by_row):
        was = row if row < start else row + shift
        if row in range(start, start + len(stay)) or was not in old.by_row:
            continue
        now = place(new, row, shift)
        if now != place(old, was, 0) and now[:-1]:
            above = [r for r in now if r != was]
            return was, lines[above[-1]].strip() if above else ""
    return -1, ""


def stamped(block: str, tail: str) -> str:
    """The archive entry of an item: `tail` ends its first line. The archive is a list, so what is
    no bullet at the margin becomes one: it would hang on the entry above, or name the next."""
    lines = block.split("\n")
    pad = lines[0][: len(lines[0]) - len(lines[0].lstrip())]
    lines = [x.removeprefix(pad) for x in lines]
    if mdscan.scan(lines).code[0]:
        lines[0] = "\n" + lines[0]
    elif not BULLET_RE.match(lines[0]):
        lines = ["- " + lines[0], *(f"  {x}" if x.strip() else x for x in lines[1:])]
    return "\n".join([lines[0] + tail, *lines[1:]])


def free(found: Items) -> list[int]:
    """The rows of the live bullets that stand under nothing: no heading, no lead-in."""
    return [i for i in found.bullets() if all(plain(u) for u in found.above(i))]


def insert(
    lines: list[str],
    new: Sequence[str],
    start: int = 0,
    end: int | None = None,
    flat: bool = False,
) -> int:
    """Put an item into `lines[start:end]` (a section without its heading, or a file) and return
    its row. It goes after the last whole item that stands under nothing; a list under a heading
    or a lead-in ("Never do this:") is about something else, so without a free item the new one
    comes first in a section and brings its own heading in a file that opens with text. In a
    `flat` file (pitfalls, inbox, self) every bullet speaks for itself: it goes after the last."""
    stop = len(lines) if end is None else end
    found = Items(lines[start:stop])
    while stop > start and not lines[stop - 1].strip():
        stop -= 1
    if rows := found.bullets() if flat else free(found):
        at = start + found.span(rows[-1])[1]
        # "- Never run these:" would take the new one for its list.
        opens = not flat and found.lines[at - start - 1].rstrip().endswith(":")
        block = ["", *new] if opens else list(new)
    elif end is not None:
        at = start
        block = ["", *new, *([""] if start < stop and lines[start].strip() else [])]
    else:
        content = [i for i in range(found.front, stop) if lines[i].strip()]
        if content and lines[content[0]].startswith("# "):
            content = content[1:]
        if not content or flat:
            at, block = stop, list(new)
        elif found.apart(content[0]):
            at, block = content[0], [*new, ""]
        else:
            at, block = stop, ["", MORE, "", *new]
    lines[at:at] = block
    return at + block.index(new[0])


def plain(unit: knowunits.Unit) -> bool:
    """Whether the unit says nothing about what stands under it: Juno's heading, a block of code."""
    return unit.lines == [MORE] or unit.lines[0].startswith(knowunits.CODE)
