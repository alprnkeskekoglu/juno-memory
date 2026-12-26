"""The block a matched knowledge file injects: its title and the parts that match (#117).

A file may hold every fact about one script, so the first lines say little about the call at hand:
the block shows the units (`core/knowunits`) whose own text holds a trigger that fired. The rarer
that trigger is in the file, the sooner the unit is picked. A unit comes with what it hangs on (a
nested bullet with its parents, a list item with the paragraph and the heading above it), whole or
not at all: the end of "these look harmless .. and must never be used" is what counts. What hangs
on it comes whole too, or is cut at its end with a mark, never at its front; `GAP` stands wherever
the block passes over a part of the file. The
text before the first bullet and a first line that warns are always shown: they speak about every
line below. `BLOCK_CHARS` (or less, when the hook has less room) bounds the block, the units stand
in file order, and a last line says how many lines of the file are not shown: the file is injected
once per segment, so a later call on another line has to read it. When nothing holds a fired
trigger (a word of the title, say), the first `SUMMARY_LINES` units stand in for the file.

A `summary:` still wins over the lines: a person wrote it to be shown in their place."""

import re
from collections.abc import Collection, Mapping
from typing import NamedTuple

from juno.core import fold, knowunits, linekey, trigshape, vaultfmt
from juno.core.inject import neutralize
from juno.core.procblock import short
from juno.core.view import VaultView

SUMMARY_LINES = 2
BLOCK_CHARS = 2000
KNOWLEDGE_CHARS = 2400  # all files of one hook call together
UNIT_CHARS = 600  # one bullet or paragraph
LEAD_CHARS = 400  # the warning or intro at the top of the file
FIRST_CHARS = 600  # the stand-in when nothing matched
MIN_CHARS = 48
NO_LIMIT = 1 << 30
CUT = "… (cut)"
GAP = "…"
WARNING_RE = re.compile(
    r"(stop|warning|caution|danger|never|do not|don\W?t|important|must|attention|"
    r"dur|uyari|dikkat|asla|sakin|onemli)(?![^\W_])"  # as `fold.ascii_fold` writes them
)


def names(trigger: str) -> tuple[str, ...]:
    """A path trigger is also said by its file name: `tools/run.py`, `run.py`."""
    base = trigger.rsplit("/", 1)[-1]
    return (trigger, base) if base != trigger and "." in base else (trigger,)


def says(line: str, trigger: str) -> bool:
    return any(n in line and trigshape.pattern(n).search(line) for n in names(trigger))


def matching(units: list[knowunits.Unit], found: Collection[str]) -> list[int]:
    """The units that hold a fired trigger, best first; a heading speaks for the units below it.
    Triggers are folded with the configured preset, which a view does not know: a line is read
    both ways."""
    texts: list[str] = []
    for unit in units:
        said = "\n".join(x.partition(" · src: ")[0] for x in unit.lines)
        up = texts[unit.parent] if unit.parent >= 0 and units[unit.parent].kind == "head" else ""
        texts.append(f"{fold.fold(said)}\n{fold.fold(said, 'tr')}\n{up}")
    score = [0.0] * len(units)
    for trigger in found:
        hits = [
            i
            for i, text in enumerate(texts)
            if units[i].kind != "head" and trigger and says(text, trigger)
        ]
        for i in hits:
            score[i] += 1 / len(hits)
    return sorted((i for i, s in enumerate(score) if s), key=lambda i: (-score[i], i))


class Block(NamedTuple):
    text: str
    lines: list[str]  # the `linekey.key` of every vault line it shows; none under a `summary:`


def warns(unit: knowunits.Unit) -> bool:
    said = re.sub(r"^[\W_]+", "", unit.lines[0])
    return any(WARNING_RE.match(fold.ascii_fold(said, p)) for p in ("none", "tr"))


def leads(units: list[knowunits.Unit]) -> list[int]:
    """What speaks about the whole file: its first unit when that is no plain bullet or heading
    (a bold line may be a label or "**Do not trust this file**"), and every warning before the
    first bullet."""
    first = next((i for i, u in enumerate(units) if u.kind != "head"), 0)
    bullet = next((i for i, u in enumerate(units) if u.kind == "bullet"), len(units))
    top = {i for i, u in enumerate(units[: max(bullet, first + 1)]) if warns(u)}
    top.update(i for i in {0, first} if i < len(units) and speaks(units[i]))
    return sorted(top)


def speaks(unit: knowunits.Unit) -> bool:
    return unit.kind == "text" or bool(knowunits.BOLD_RE.match(unit.lines[0]))


class Shown:
    """The units shown so far."""

    def __init__(
        self, units: list[knowunits.Unit], marks: Mapping[str, str] | None, room: int
    ) -> None:
        self.room = room
        self.units, self.marks = units, marks or {}
        self.shown: dict[int, tuple[int, str, int]] = {}  # unit -> (limit, text, lines shown)
        self.used = 0
        self.too_long: set[int] = set()  # units others hang on, with no room for them any more

    def text(self, at: int, limit: int) -> tuple[int, str, int]:
        """A unit in at most `limit` characters, with the suffixes of its doubtful lines."""
        unit, left = self.units[at], limit
        out: list[str] = []
        for n, line in enumerate(unit.lines):
            hung = knowunits.STEP if n and unit.kind == "bullet" else 0
            pad = " " * (unit.depth * knowunits.STEP + hung)
            mark = self.marks.get(linekey.key(line.strip()))
            tail = f" ({mark})" if mark else ""
            said = pad + neutralize(line)
            left -= len(tail)
            whole = len(said) <= left - (len(CUT) if n + 1 < len(unit.lines) else 0)
            out.append((said if whole else said[: max(left - len(CUT), 0)].rstrip() + CUT) + tail)
            left -= len(said) + 1
            if not whole:
                break
        return limit, "\n".join(out), len(out)

    def put(self, at: int, limit: int, room: int) -> bool:
        if at in self.shown and self.shown[at][0] >= limit:
            return True
        new = self.text(at, limit)
        had = len(self.shown[at][1]) if at in self.shown else -1 - len(GAP) - 1
        cost = len(new[1]) - had  # a new one may have a gap above it
        if self.used + cost > room:
            return False
        self.shown[at] = new
        self.used += cost
        return True

    def parents(self, at: int, room: int) -> bool:
        """Show all a unit hangs on, each to its end; False when there is no room."""
        up = knowunits.above(self.units, at)
        if self.too_long.intersection(up):
            return False
        stop = next((i for i in up if not self.put(i, NO_LIMIT, room)), None)
        if stop is not None and room >= self.room:
            self.too_long.add(stop)
        return stop is None

    def limit(self, at: int) -> int:
        """What others hang on is not cut: its end may be what they need."""
        return NO_LIMIT if own_parts(self.units, at) else UNIT_CHARS

    def whole(self, at: int, room: int) -> bool:
        """Show a unit, all it hangs on and what hangs on it; False and nothing when that is
        more than `room`."""
        before = dict(self.shown), self.used
        family = (at, *own_parts(self.units, at))
        if self.parents(at, room) and all(self.put(i, self.limit(i), room) for i in family):
            return True
        self.shown, self.used = before
        return False

    def front(self, at: int, room: int) -> bool:
        """As much of a unit and of what hangs on it as there is room for, from its front, with a
        mark where it stops. False and nothing when what it hangs on takes the room."""
        before = dict(self.shown), self.used
        fits = self.parents(at, room - MIN_CHARS)
        free = room - self.used - len(GAP) - 2
        parts = own_parts(self.units, at)
        if fits and parts and self.put(at, NO_LIMIT, room - len(CUT)):
            pass
        elif not fits or free < MIN_CHARS or not self.put(at, min(UNIT_CHARS, free), room):
            self.shown, self.used = before
            return False
        else:
            parts = []  # it is cut, so nothing is shown under it
        for i in parts:
            if not self.put(i, self.limit(i), room - len(CUT)):
                last = max(k for k in self.shown if k < i)
                limit, text, lines = self.shown[last]
                self.shown[last] = limit, text.removesuffix(CUT) + CUT, lines
                self.used += len(CUT)
                break
        return True

    def rows(self) -> list[int]:
        """Where the shown lines stand in the body, headings left out."""
        units = [(self.units[i], self.shown[i][2]) for i in sorted(self.shown)]
        return [row for u, count in units if u.kind != "head" for row in u.rows[:count]]

    def lines(self, relpath: str) -> list[str]:
        said: list[str] = []
        last = -1
        for i in sorted(self.shown):
            said += [GAP] if said and i > last + 1 else []
            said.append(self.shown[i][1])
            last = i
        left = sum(len(u.lines) for u in self.units) - sum(x[2] for x in self.shown.values())
        if left:
            return [*said, f"({left} more lines in {relpath})"]
        return [*said, f"(the rest is in {relpath})"] if any(CUT in x for x in said) else said


def own_parts(units: list[knowunits.Unit], at: int) -> list[int]:
    """What hangs on a bullet; the paragraph a paragraph introduces, but not its list or all that
    stands under a label: that may be the file."""
    if units[at].kind == "bullet":
        return knowunits.below(units, at)
    after = at + 1
    if after not in units[at].children or units[after].kind != "text":
        return []
    return [after, *own_parts(units, after)]


def picked(
    lines: list[str],
    found: Collection[str],
    relpath: str,
    room: int,
    marks: Mapping[str, str] | None,
    title: str = "",
) -> tuple[list[str], list[int]]:
    """What the block says after its title, and the indices of the lines it shows. `lines`: the
    body of the file as it stands, blank lines and indents included."""
    units = knowunits.read(lines, title)
    room = min(BLOCK_CHARS, room) - len(f"(1000 more lines in {relpath})") - 1
    block = Shown(units, marks, room)
    for i in leads(units):
        lead = max(min(LEAD_CHARS, room // 3), MIN_CHARS + len(GAP) + 2)
        block.front(i, min(block.used + lead, room)) or block.front(i, room)
    ranked = matching(units, found)
    picks: list[int] = []
    for i in ranked:
        if block.whole(i, room) or (not picks and block.front(i, room)):
            picks.append(i)
    for i in (i for i in picks if units[i].kind == "text"):  # the rest of what it introduces
        for child in knowunits.below(units, i):
            if not block.whole(child, room):
                break
    if not ranked:
        said = [i for i, u in enumerate(units) if u.kind != "head"]
        for i in said[:SUMMARY_LINES]:
            if i not in block.shown:
                block.front(i, min(room, FIRST_CHARS)) or block.front(i, room)
    return block.lines(relpath), block.rows()


def block(
    view: VaultView,
    relpath: str,
    found: Collection[str] = (),
    marks: Mapping[str, str] | None = None,
    *,
    budget: int = KNOWLEDGE_CHARS,
) -> Block:
    """`found`: the triggers that matched the call; `marks`: line key (`core/linekey`) -> the
    suffix of a doubtful line; `budget`: the characters the hook has left."""
    text = view.read(relpath)
    if view.hidden(relpath, text):
        return Block("", [])
    fields, body = vaultfmt.parse_frontmatter(text)
    lines = body.splitlines()
    title = str(fields.get("title") or "").strip()
    if not title:
        title = next((ln.strip()[2:].strip() for ln in lines if ln.strip().startswith("# ")), "")
    title = title or relpath.rsplit("/", 1)[-1][:-3]
    head = f"[Knowledge · {relpath}{view.stale_mark(relpath)}] {neutralize(short(title))}"
    summary = fields.get("summary")
    if isinstance(summary, str) and summary.strip():
        said, shown = [neutralize(short(summary))], []
    else:
        said, rows = picked(lines, found, relpath, budget - len(head) - 1, marks, title)
        shown = [linekey.key(lines[i].strip()) for i in rows]
    return Block("\n".join([head, *said]), shown)


def knowledge_block(
    view: VaultView,
    relpath: str,
    found: Collection[str] = (),
    marks: Mapping[str, str] | None = None,
    *,
    budget: int = KNOWLEDGE_CHARS,
) -> str:
    return block(view, relpath, found, marks, budget=budget).text
