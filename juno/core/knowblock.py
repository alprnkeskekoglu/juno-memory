"""The block a matched knowledge file injects: its title and the parts that match (#117).

A file may hold every fact about one script, so the first lines say little about the call at hand:
the block shows the units (`core/knowunits`) whose own text holds a trigger that fired. The rarer
that trigger is in the file, the sooner the unit is picked. A unit comes with what it hangs on (a
nested bullet with its parents, a list item with the paragraph and the heading above it) and with
what hangs on it, whole or not at all: the end of "these look harmless .. and must never be used"
is what counts, so nothing is ever cut. A nested bullet brings the rest of its bullet. `GAP` stands
wherever the block passes over a part of the file. The text before the first bullet and a first
line that warns are always shown: they speak about every line below, so without room for them the
block shows no line. `BLOCK_CHARS` (or less, when the hook has less room)
bounds the block, the units stand in file order, and a last line says how many lines of the file are
not shown: the file is injected once per segment, so a later call on another line has to read it.
When nothing holds a fired trigger (a word of the title, say), the first `SUMMARY_LINES` units stand
in for the file, and when no unit fits, the block names the file to read (`Block.missed`).

A `summary:` still wins over the lines: a person wrote it to be shown in their place."""

import re
from collections.abc import Collection, Mapping
from typing import NamedTuple

from juno.core import fold, knowunits, linekey, mdscan, trigshape, vaultfmt
from juno.core.inject import neutralize
from juno.core.procblock import short
from juno.core.view import VaultView

SUMMARY_LINES = 2
BLOCK_CHARS = 2000
KNOWLEDGE_CHARS = 2400  # all files of one hook call together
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
    missed: bool = False  # it had no room for the lines it is about, and says so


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
        self.shown: dict[int, str] = {}
        self.used = 0
        size = [sum(map(len, u.lines)) + len(u.lines) for u in units]
        self.chain = list(size)  # at least the room a unit needs with all it hangs on
        for i, unit in enumerate(units):
            self.chain[i] += self.chain[unit.parent] if unit.parent >= 0 else 0
        self.tree = list(size)  # and with all that hangs on it, itself included
        for i in reversed(range(len(units))):
            if (up := units[i].parent) >= 0 and units[up].kind == "bullet":
                self.tree[up] += self.tree[i]

    def text(self, at: int) -> str:
        """All of a unit, with the suffixes of its doubtful lines."""
        unit = self.units[at]
        out: list[str] = []
        for n, line in enumerate(unit.lines):
            hung = knowunits.STEP if n and unit.kind == "bullet" else 0
            mark = self.marks.get(linekey.key(line.strip()))
            tail = f" ({mark})" if mark else ""
            out.append(" " * (unit.depth * knowunits.STEP + hung) + neutralize(line) + tail)
        return "\n".join(out)

    def whole(self, at: int, room: int) -> bool:
        """Show a unit, all it hangs on and all that hangs on it; False and nothing when that is
        more than `room`."""
        own = self.tree[at] if self.units[at].kind == "bullet" else 0
        if max(self.chain[at], own) > room:
            return False
        family = [*knowunits.above(self.units, at), at, *own_parts(self.units, at)]
        new = {i: self.text(i) for i in family if i not in self.shown}
        cost = sum(len(x) + 1 + len(GAP) + 1 for x in new.values())  # each may have a gap above
        if self.used + cost > room:
            return False
        self.shown.update(new)
        self.used += cost
        return True

    def item(self, at: int, room: int) -> bool:
        """`whole` for the bullet a nested unit belongs to: its other lines may say "but never"."""
        up = [i for i in (*knowunits.above(self.units, at), at) if self.units[i].kind == "bullet"]
        return self.whole(up[0] if up else at, room)

    def rows(self) -> list[int]:
        """Where the shown lines stand in the body, headings left out."""
        units = [self.units[i] for i in sorted(self.shown)]
        return [row for u in units if u.kind != "head" for row in u.rows]

    def lines(self, relpath: str, missed: bool) -> list[str]:
        said: list[str] = []
        last = -1
        for i in sorted(self.shown):
            said += [GAP] if said and i > last + 1 else []
            said.append(self.shown[i])
            last = i
        if missed:
            return [*said, f"(no room for the lines that match; read {relpath})"]
        left = sum(len(u.lines) for i, u in enumerate(self.units) if i not in self.shown)
        return [*said, f"({left} more lines in {relpath})"] if left else said


def own_parts(units: list[knowunits.Unit], at: int) -> list[int]:
    """What hangs on a bullet; the paragraph a paragraph introduces, but not its list or all that
    stands under a label: that may be the file."""
    if units[at].kind == "bullet":
        return knowunits.below(units, at)
    found: list[int] = []
    while at + 1 in units[at].children and units[at + 1].kind == "text":
        found.append(at := at + 1)
    return found


def picked(
    lines: list[str],
    found: Collection[str],
    relpath: str,
    room: int,
    marks: Mapping[str, str] | None,
    title: str = "",
) -> tuple[list[str], list[int], bool]:
    """What the block says after its title, the indices of the lines it shows, and whether it had
    no room for any it is about. `lines`: the body of the file as it stands, blank lines and
    indents included."""
    units = knowunits.read(lines, title)
    room = min(BLOCK_CHARS, room) - len(f"(no room for the lines that match; read {relpath})") - 1
    block = Shown(units, marks, room)
    if not all(block.whole(i, room) for i in leads(units)):
        return Shown(units, marks, room).lines(relpath, True), [], True
    ranked = matching(units, found)
    picks = [i for i in ranked if i in block.shown or block.item(i, room)]
    for i in (i for i in picks if units[i].kind == "text"):  # the rest of what it introduces
        for child in units[i].children:
            if not block.whole(child, room):
                break
    if not ranked:
        said = [i for i, u in enumerate(units) if u.kind != "head"][:SUMMARY_LINES]
        picks = [i for i in said if i in block.shown or block.whole(i, room)]
    missed = bool(units) and not picks
    return block.lines(relpath, missed), block.rows(), missed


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
    lines = mdscan.rows(body)
    title = str(fields.get("title") or "").strip()
    if not title:
        title = next((ln.strip()[2:].strip() for ln in lines if ln.strip().startswith("# ")), "")
    title = title or relpath.rsplit("/", 1)[-1][:-3]
    head = f"[Knowledge · {relpath}{view.stale_mark(relpath)}] {neutralize(short(title))}"
    summary = fields.get("summary")
    if isinstance(summary, str) and summary.strip():
        said = " ".join(neutralize(summary).split())
        missed = len(said) > min(BLOCK_CHARS, budget - len(head) - 1)
        text = f"(its summary is long; read {relpath})" if missed else said
        return Block(f"{head}\n{text}", [], missed)
    texts, rows, missed = picked(lines, found, relpath, budget - len(head) - 1, marks, title)
    return Block("\n".join([head, *texts]), [linekey.key(lines[i].strip()) for i in rows], missed)


def knowledge_block(
    view: VaultView,
    relpath: str,
    found: Collection[str] = (),
    marks: Mapping[str, str] | None = None,
    *,
    budget: int = KNOWLEDGE_CHARS,
) -> str:
    return block(view, relpath, found, marks, budget=budget).text
