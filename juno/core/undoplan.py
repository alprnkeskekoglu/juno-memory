"""What a file holds after one of its writes is undone (#124). Pure: `cmd/undo.py` gives it the rows
of the write log for that file, oldest first, and writes the answer.

An undo takes back the lines of its own write only, where they stand by now (`core/undotrace`), so
later writes stay. Two cases need more:
- the write that took the last line took the file along. While it stands, an earlier write is
  undone in what that write left of the file (`left`: front matter and title), so the file comes
  back with its head; the later write can then still be undone, in the file as it is now.
- once every write from some row on is undone, the file is what it was before that row: its exact
  bytes, whatever the order of the undos."""

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core import mdscan, undotrace, writegate

Row = Mapping[str, Any]
EMPTY = undotrace.EMPTY
deletes = undotrace.deletes


class Conflict(Exception):
    """`why`, and the id of the later write to undo first ("" when none would help)."""

    def __init__(self, why: str, first: str = "") -> None:
        super().__init__(why)
        self.why, self.first = why, first


def net_effects(after: Sequence[Row]) -> list[Row]:
    """The later rows that still show: no undone write, and no undo of one of them."""
    ids = {r.get("id") for r in after}
    undone = {r.get("of") for r in after}
    return [
        r
        for r in after
        if r.get("id") not in undone and not (r.get("verb") == "undo" and r.get("of") in ids)
    ]


def old_way(row: Row, text: str) -> bool:
    """A row from before lines were cut at "\\n" only (`mdscan.rows`), and a text it matters for."""
    return not row.get("cut") and writegate.odd(text)


def text_before(row: Row, text: str) -> str | None:
    """The file before `row`, given the text the row left; None when that is not this text."""
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != row.get("after"):
        return None
    if isinstance(row.get("before"), str):
        return str(row["before"])
    lines = writegate.split(text, old_way(row, text))
    for h in sorted(writegate.decode(row.get("hunks")), key=lambda x: x.start):
        # h.start counts in the old text, and everything before it is old again already.
        if lines[h.start : h.start + len(h.new)] != h.new:
            return None
        lines[h.start : h.start + len(h.new)] = h.old
    end = "" if text and not text.endswith("\n") else "\n"
    whole = "\n".join(lines) + end if lines else ""
    return whole.removesuffix(str(row.get("open_end") or ""))


def start_of_undone(rows: Sequence[Row], at: int) -> int | None:
    """The last row at or before `at` from which on nothing stands once `rows[at]` is undone."""
    undone = {r.get("of") for r in rows if r.get("verb") == "undo"} | {rows[at].get("id")}
    open_undos: set[object] = set()
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        if row.get("verb") == "undo":
            open_undos.add(row.get("of"))
        elif row.get("id") in undone:
            open_undos.discard(row.get("id"))
        else:
            return None
        if i <= at and not open_undos:
            return i
    return None


def exact(rows: Sequence[Row], at: int, raw: str) -> str | None:
    first = start_of_undone(rows, at)
    text: str | None = raw
    for row in reversed(rows[first:] if first is not None else []):
        text = text_before(row, text) if text is not None else None
    return text if first is not None else None


def holds(text: str, head: str) -> bool:
    """Whether every line of `head` is still in `text`, in order."""
    lines = iter(mdscan.rows(text))
    return all(any(x == y for y in lines) for x in mdscan.rows(head) if x.strip())


def first_id(row: Row) -> str:
    """The id the user undoes for a row: a linked write goes with its parent."""
    return "" if row.get("verb") == "undo" else str(row.get("link") or row.get("id") or "")


def plan(rows: Sequence[Row], at: int, raw: str) -> str:
    """The text of the file without `rows[at]`; `raw` is the file as it is ("" for none). Raises
    `Conflict`."""
    whole = exact(rows, at, raw)
    if whole is not None:
        return whole
    row, current = rows[at], raw
    mine = undotrace.effects(rows)[at]
    later = net_effects(rows[at + 1 :])
    if deletes(row) and raw:
        head = row.get("left")
        # An undo of an earlier write brought this very file back; anything else is a new file.
        back = bool(later) and later[0].get("verb") == "undo"
        if not (isinstance(head, str) and back and holds(current, head)):
            raise Conflict("was written again since; the old text would overwrite it")
    elif not raw and later and deletes(later[-1]):
        head = later[-1].get("left")
        if not isinstance(head, str):
            raise Conflict("left the vault with a later write", first_id(later[-1]))
        current = head
    left = max((i for i, r in enumerate(later) if deletes(r)), default=len(later))
    if raw and left + 1 < len(later) and later[left + 1].get("verb") != "undo":
        # Its lines would go into another file of that name, under lines they never belonged to.
        raise Conflict("left the vault and was made anew since", first_id(later[left + 1]))
    trace = undotrace.Trace(rows)
    if parent := trace.parent(at, later, mdscan.rows(current)):
        raise Conflict("no longer holds the lines these belong to", first_id(parent))
    places = trace.places(at, len(rows))
    again = later[0] if row.get("created") and later else None
    if stop := again or undotrace.blocker(mine, places, later):
        raise Conflict("has a later write on the same lines", first_id(stop))
    new = writegate.revert(current, mine, [p.at for p in places], old_way(row, current))
    if new is None:
        shared = undotrace.sharing(mine, later)
        if shared:
            raise Conflict("has a later write on the same lines", first_id(shared))
        raise Conflict("no longer holds the written lines")
    return new
