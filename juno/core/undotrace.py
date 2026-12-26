"""Where the lines of a write stand after the writes that came later (#124). Pure.

A row of the write log says where its lines stood in the file it changed. An undo needs the place
they have now: every later write moves it, and an undo of another write may put lines back right
where this one left a gap. Which of the two comes first then follows from the text both were cut
out of, so that a line never comes back under another bullet than its own."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from juno.core import itemblock, writegate
from juno.core.writegate import Hunk

Row = Mapping[str, Any]
EMPTY = hashlib.sha256(b"").hexdigest()


@dataclass(frozen=True)
class Place:
    at: int  # the first row of the hunk's lines, or the gap they left
    hit: frozenset[object]  # the ids of the later writes that changed those lines


def deletes(row: Row) -> bool:
    return row.get("after") == EMPTY


def effects(rows: Sequence[Row]) -> list[list[Hunk]]:
    """The hunks of every row. A write that took the file along counts as if it had left the file
    with what it still held (`left`), and the next one as if it had found that."""
    found: list[list[Hunk]] = []
    held: str | None = None
    for row in rows:
        hunks = sorted(writegate.decode(row.get("hunks")), key=lambda h: h.start)
        if held is not None and len(hunks) == 1 and not hunks[0].old:
            hunks = writegate.hunks(held, "\n".join(hunks[0].new) + "\n")
        held = None
        left = row.get("left")
        if deletes(row) and isinstance(left, str):
            whole = [line for h in hunks for line in h.old]
            hunks, held = writegate.hunks("\n".join(whole) + "\n", left), left
        found.append(hunks)
    return found


class Trace:
    def __init__(self, rows: Sequence[Row]) -> None:
        self.rows = rows
        self.hunks = effects(rows)
        self.index = {row.get("id"): i for i, row in enumerate(rows)}
        self.known: dict[int, list[list[Place]]] = {}  # row -> its places after each row since

    def places(self, row: int, until: int) -> list[Place]:
        """Where the hunks of `row` stand just before the row `until`."""
        steps = self.known.setdefault(row, [self.written(row)])
        while len(steps) < until - row:
            by = row + len(steps)
            steps.append([self.moved(row, n, p, by) for n, p in enumerate(steps[-1])])
        return steps[until - row - 1]

    def written(self, row: int) -> list[Place]:
        found, shift = [], 0
        for h in self.hunks[row]:
            found.append(Place(h.start + shift, frozenset()))
            shift += len(h.new) - len(h.old)
        return found

    def moved(self, row: int, n: int, place: Place, by: int) -> Place:
        size = len(self.hunks[row][n].new)
        undone = self.index.get(self.rows[by].get("of"), -1)
        at, hit = place.at, place.hit
        for h in self.hunks[by]:
            end = h.start + len(h.old)
            shift = len(h.new) - len(h.old)
            if undone >= 0 and not h.old and h.start == place.at:
                at += self.offset(row, n, undone, h)
            elif end <= place.at:
                # Lines added right where ours were cut out are a new item: ours end the old one.
                fresh = undone < 0 and not size and not h.old and h.start == place.at
                at += 0 if fresh else shift
            elif h.start < place.at + size or (not size and h.start < place.at):
                hit = hit | {self.rows[by].get("id")}
                if h.start < place.at:
                    at += h.start - place.at
        return Place(at, hit)

    def parent(self, row: int, later: Sequence[Row], now: Sequence[str]) -> Row | None:
        """The later write that stands and took away what the lines of `row` belonged to, or put a
        new item between the two: "  but never on the replica" would come back under another
        bullet. `now`: the lines of the file; blank ones may stand above ours."""
        last = [blanks(now[: p.at]) for p in self.places(row, len(self.rows))]
        for by in (self.index[x.get("id")] for x in later if x.get("verb") != "undo"):
            for mine, place, gap in zip(self.hunks[row], self.places(row, by), last, strict=True):
                first = next((n for n, x in enumerate(mine.old) if x.strip()), -1)
                for h in self.hunks[by] if first >= 0 and not mine.new else []:
                    at = place.at - h.start
                    if not 0 < at <= len(h.old) + gap or (h.old and len(h.new) >= len(h.old)):
                        continue  # not from there, or as many lines as before: they were corrected
                    block = [*h.old, *[""] * gap]
                    if not h.old:  # a new item, and only blank lines between it and ours
                        block, at = [*h.new, *[""] * at], len(h.new) + at
                    block[at:at] = mine.old
                    if itemblock.hangs(block, at + first):
                        return self.rows[by]
        return None

    def offset(self, row: int, n: int, undone: int, h: Hunk) -> int:
        """How many of the lines an undo puts back into this gap stood above our lines."""
        cut = next((k for k, x in enumerate(self.hunks[undone]) if x.old == h.new), None)
        if cut is None or undone == row:
            return len(h.new)
        if undone > row:
            above = self.places(row, undone)[n].at - self.hunks[undone][cut].start
        else:
            mine = self.hunks[row][n]
            gap = self.places(undone, row)[cut].at
            above = len(h.new) if gap <= mine.start else 0
        return min(max(above, 0), len(h.new))


def blanks(lines: Sequence[str]) -> int:
    """How many blank lines these end with."""
    return next((n for n, x in enumerate(reversed(lines)) if x.strip()), len(lines))


def blocker(mine: Sequence[Hunk], places: Sequence[Place], later: Sequence[Row]) -> Row | None:
    """The later write that stands and changed the same lines, or wrote what went again."""
    hit = {x for h, p in zip(mine, places, strict=True) if h.new for x in p.hit}
    heads = {next((x for x in h.old if x.strip()), "") for h in mine if not h.new} - {""}
    for row in later:
        new = {x for h in writegate.decode(row.get("hunks")) for x in h.new}
        if row.get("id") in hit or heads & new:
            return row
    return None


def sharing(mine: Sequence[Hunk], later: Sequence[Row]) -> Row | None:
    """The later write that holds a line of these hunks, for a message."""
    lines = {x for h in mine for x in h.new if x.strip()}
    for row in later:
        if any(lines & {*h.old, *h.new} for h in writegate.decode(row.get("hunks"))):
            return row
    return None
