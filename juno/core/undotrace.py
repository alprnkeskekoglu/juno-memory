"""Every line a file had since some write, woven into one order (#124). Pure.

A row of the write log says which lines a write put in and which it took. Put together they give
one order of all the lines there ever were, each with the write that brought it and the one that
took it. An undo switches the lines of its write, so what a file holds follows from the writes that
stand and not from the order of the undos.

A line says something only under its heading, lead-in or bullet (`knowunits.above`). So an undo
leaves every other line under the words it stands under now, and a line that comes back comes back
under the words it had: a heading that a write brought stays for the lines others put below it, and
goes with the last of them. Where that cannot be done, the undo is refused."""

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core import knowunits, writegate
from juno.core.itemblock import Items, width
from juno.core.knowunits import BULLET_RE
from juno.core.writegate import Hunk

Row = Mapping[str, Any]
EMPTY = hashlib.sha256(b"").hexdigest()
BASE = -1  # the "write" of a line that was there before the first row


class Conflict(Exception):
    """`why`, and the id of the later write to undo first ("" when none would help). `by`: the row
    that brought the line in the way, when whether its undo helps is still to be seen."""

    def __init__(self, why: str, first: str = "", by: int = BASE) -> None:
        super().__init__(why)
        self.why, self.first, self.by = why, first, by


def deletes(row: Row) -> bool:
    return row.get("after") == EMPTY


def first_id(row: Row) -> str:
    """The id the user undoes for a row: a linked write goes with its parent."""
    return "" if row.get("verb") == "undo" else str(row.get("link") or row.get("id") or "")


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


def back(lines: list[str], hunks: Sequence[Hunk]) -> tuple[list[str], list[Hunk]]:
    """The lines before a write, and its hunks where they really stood. Somebody may have edited
    the file by hand since: a hunk whose lines are elsewhere is found there, or left out."""
    lines, found, drift, low = list(lines), [], 0, 0
    for h in hunks:
        # h.start counts in the old text, and everything before it is old again already.
        spot = max(low, min(h.start + drift, len(lines)))
        if lines[spot : spot + len(h.new)] != h.new:
            at = writegate.find_run(lines[low:], h.new, spot - low)
            if at is None:
                continue
            spot = low + at
        lines[spot : spot + len(h.new)] = h.old
        found.append(Hunk(spot, h.old, h.new))
        drift, low = spot - h.start, spot + len(h.old)
    return lines, found


def alone(lines: Sequence[str], fence: int, first: int, unit: knowunits.Unit) -> bool:
    """Whether a block of code stands for itself, although it is read with the bullet above it."""
    if first > fence:
        return True
    nested = width(lines[fence]) > unit.indent
    return unit.kind == "bullet" and not nested and not lines[first].rstrip().endswith(":")


class Weave:
    """`rows`: the log rows from the first one that matters; `now`: the lines of the file. With
    `early` a line that was added where others were cut out stands before them, else after."""

    def __init__(self, rows: Sequence[Row], now: list[str], early: bool = False) -> None:
        self.rows, self.early = rows, early
        self.index = {row.get("id"): i for i, row in enumerate(rows)}
        self.text: list[str] = []
        self.born: list[int] = []
        self.taker: list[int | None] = []
        self.on: list[bool] = []
        self.root: list[int] = []  # the line a corrected line began as
        self.order: list[int] = []
        self.views: list[list[int]] = []  # the lines of the file before each row
        self.undone: set[int] = set()
        self.lost: set[int] = set()  # rows with lines that are nowhere in the file
        self.weave(now)

    def weave(self, now: list[str]) -> None:
        after, seen = [now], []
        hunks = effects(self.rows)
        for mine in reversed(hunks):
            before, found = back(after[-1], mine)
            after.append(before)
            seen.append(found)
        after.reverse()
        seen.reverse()
        self.order = [self.add(x, BASE) for x in after[0]]
        for at, row in enumerate(self.rows):
            self.views.append(self.view())
            of = self.index.get(row.get("of")) if row.get("verb") == "undo" else None
            if len(seen[at]) < len(hunks[at]):
                self.lost.add(at)
            if of is None or not self.takes(of, after[at + 1]):
                self.write(at, seen[at], of)
            if of is not None:
                self.undone.add(of)

    def add(self, text: str, born: int) -> int:
        at = len(self.text)
        self.text.append(text)
        self.born.append(born)
        self.taker.append(None)
        self.on.append(True)
        self.root.append(at)
        return at

    def view(self) -> list[int]:
        return [i for i in self.order if self.on[i]]

    def takes(self, of: int, after: list[str]) -> bool:
        """Whether the file held what this undo gives; then the lines are switched as it does."""
        try:
            ids = self.without({of})
        except Conflict:
            return False
        if [self.text[i] for i in ids] != after:
            return False
        self.on = [False] * len(self.on)
        for i in ids:
            self.on[i], self.taker[i] = True, None
        return True

    def write(self, at: int, hunks: Sequence[Hunk], of: int | None) -> None:
        view = self.views[at]
        for h in reversed(hunks):
            end = h.start + len(h.old)
            gone = view[h.start : end]
            for i in gone:
                self.on[i] = False
                self.taker[i] = None if of is not None and self.born[i] == of else at
            new = [self.again(x, of) if of is not None else None for x in h.new]
            ids = [self.add(x, at) if i is None else i for x, i in zip(h.new, new, strict=True)]
            if self.early:
                spot = self.order.index(view[h.start - 1]) + 1 if h.start else 0
            else:
                spot = self.order.index(view[end]) if end < len(view) else len(self.order)
            self.order[spot:spot] = ids
            if of is None and len(gone) == len(ids):  # corrected, line by line
                for old, i in zip(gone, ids, strict=True):
                    self.root[i] = self.root[old]
        for i in self.view():
            if of is not None and self.born[i] == of:
                self.born[i] = at  # that undo left it: it is no longer the write's

    def again(self, text: str, of: int) -> int | None:
        """The line with this text that the undone write had taken, out of its place."""
        for i in self.order:
            if self.taker[i] == of and not self.on[i] and self.text[i] == text:
                self.order.remove(i)
                self.on[i], self.taker[i] = True, None
                return i
        return None

    def chains(self, ids: Sequence[int]) -> dict[int, list[list[int]]]:
        """Line -> what it stands under in a file of these lines, outermost first: the lines of
        each heading, lead-in or bullet, and last the first line of its own sentence or table."""
        found = Items([self.text[i].strip("\r\ufeff") for i in ids])
        chains: dict[int, list[list[int]]] = {}
        apart = (*found.scan.comments, *found.scan.fences)
        opened = {row: first for first, end in apart for row in range(first, end)}
        for row, i in enumerate(ids):
            unit, chain = found.by_row.get(row, -1), []
            if unit >= 0:
                own = found.units[unit]
                units = [found.units[n] for n in knowunits.above(found.units, unit)]
                first = found.front + own.rows[0]
                if found.scan.code[row] and alone(found.lines, opened[row], first, own):
                    units, first = [u for u in units if u.kind == "head"], opened[row]
                chain = [[ids[found.front + r] for r in u.rows] for u in units]
                chain.append([ids[first]])
            elif row in opened:
                chain = [[ids[opened[row]]]]
            chains[i] = chain
        return chains

    def said(self, i: int, chain: Sequence[Sequence[int]]) -> tuple[str, ...]:
        above = (self.text[self.root[unit[0]]].strip() for unit in chain[:-1])
        return (*above, self.text[i])

    def begins(self, chain: Sequence[Sequence[int]]) -> str:
        return self.text[self.root[chain[-1][0]]].strip() if chain else ""

    def without(self, writes: set[int]) -> list[int]:
        """The lines of the file once these writes are undone too, or `Conflict`."""
        gone, view = self.undone | writes, self.view()
        chain = self.chains(view)
        keep = {i for i in view if self.born[i] not in gone}
        chain = {i: chain[i] for i in keep}
        for i in self.order:
            taker, blank = self.taker[i], not self.text[i].strip()
            if self.on[i] or taker is None or (blank and self.born[i] in gone):
                continue
            if self.born[i] in writes and taker not in gone:
                raise Conflict("has a later write on the same lines", first_id(self.rows[taker]))
        begun = {i: {self.begins(chain[i])} for i in keep}
        for write in writes:
            was = self.chains(self.views[write])
            for i in was:
                # The head of a table that comes back is the first line of its rows again; a bullet
                # that came back between another and its lines would take those.
                first = was[i][-1][0] if was[i] else i
                if i not in begun or (
                    self.taker[first] == write and not BULLET_RE.match(self.begins(was[i]))
                ):
                    begun.setdefault(i, set()).add(self.begins(was[i]))
                if self.taker[i] == write and not self.on[i] and self.born[i] not in gone:
                    keep.add(i)
                    chain[i] = was[i]
        shown = self.gaps(keep | self.needed(keep, chain, gone), gone)
        ids = [i for i in self.order if i in shown]
        now = self.chains(ids)
        solid = [i for i in keep if self.text[i].strip()]
        want, have = (Counter(self.said(i, c[i]) for i in solid) for c in (chain, now))
        if want != have or any(self.begins(now[i]) not in begun[i] for i in solid):
            moved = (self.born[i] for i in solid if self.said(i, chain[i]) != self.said(i, now[i]))
            raise Conflict(
                "has lines that would stand under other words", by=max(moved, default=-1)
            )
        return ids

    def needed(
        self, keep: set[int], chain: Mapping[int, list[list[int]]], gone: set[int]
    ) -> set[int]:
        """The headings and lead-ins of undone writes that lines of others stand under."""
        found: set[int] = set()
        roots = {self.root[i] for i in keep}
        for line, unit in ((i, unit) for i in keep for unit in chain[i]):
            bullet = BULLET_RE.match(self.text[unit[0]].strip())
            for i in unit[:1] if bullet else unit:  # a lead-in says what it says as a whole
                if self.root[i] in roots or i in found:
                    continue  # it is there, maybe in other words
                taker = self.taker[i]
                if taker is not None and taker not in gone:
                    first = first_id(self.rows[taker])
                    raise Conflict("no longer holds the lines these belong to", first)
                if self.born[i] not in gone or bullet:
                    raise Conflict("has lines that belong to the written ones", by=self.born[line])
                found.add(i)
        return found

    def gaps(self, shown: set[int], gone: set[int]) -> set[int]:
        """`shown` with the blank lines of undone writes that still part two lines: those that
        did not both stand there before."""
        out, above, spare = set(shown), -1, -1
        for i in self.order:
            blank = not self.text[i].strip()
            if i in shown and blank:
                above = -1
            elif i in shown:
                parts = above >= 0 and spare >= 0
                if parts and max(self.born[above], self.born[i]) >= self.born[spare]:
                    out.add(spare)
                above, spare = i, -1
            elif blank and self.born[i] in gone and spare < 0:
                spare = i
        return out


def sharing(mine: Sequence[Hunk], later: Sequence[Row]) -> Row | None:
    """The later write that holds a line of these hunks, for a message."""
    lines = {x for h in mine for x in h.new if x.strip()}
    for row in later:
        if any(lines & {*h.old, *h.new} for h in writegate.decode(row.get("hunks"))):
            return row
    return None


def written_again(mine: Sequence[Hunk], later: Sequence[Row]) -> Row | None:
    """The later write that put in again what these hunks took."""
    heads = {next((x for x in h.old if x.strip()), "") for h in mine if not h.new} - {""}
    for row in later:
        if heads & {x for h in writegate.decode(row.get("hunks")) for x in h.new}:
            return row
    return None
