"""What a file holds after one of its writes is undone (#124). Pure: `cmd/undo.py` gives it the rows
of the write log for that file, oldest first, and writes the answer.

An undo takes back the lines of its own write only (`core/undotrace`), so later writes stay, and
so does a heading of its own that their lines stand under. Two cases need more:
- the write that took the last line took the file along. While it stands, an earlier write is
  undone in what that write left of the file (`left`: front matter and title), so the file comes
  back with its head; the later write can then still be undone, in the file as it is now.
- once every write from some row on is undone, the file is what it was before that row: its exact
  bytes, whatever the order of the undos."""

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core import undotrace, writegate

Row = Mapping[str, Any]
EMPTY = undotrace.EMPTY
TRIES = 30  # later writes a refusal looks at for the one to name
deletes, first_id = undotrace.deletes, undotrace.first_id


Conflict = undotrace.Conflict


def standing(rows: Sequence[Row]) -> list[int]:
    """The rows whose write is not undone; an undo is none."""
    undone = {r.get("of") for r in rows if r.get("verb") == "undo"}
    found = enumerate(rows)
    return [i for i, r in found if r.get("verb") != "undo" and r.get("id") not in undone]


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


def without_loops(rows: Sequence[Row]) -> list[Row]:
    """The rows without those that were undone again and left the file as it was before them."""
    kept: list[Row] = []
    for row in rows:
        kept.append(row)
        if row.get("verb") != "undo":
            continue
        for n in range(len(kept) - 2, 0, -1):
            loop = kept[n:]
            ids = {r.get("id") for r in loop}
            undone = {r.get("of") for r in loop if r.get("verb") == "undo"}
            if undone - ids:
                break
            alone = all(r.get("verb") == "undo" or r.get("id") in undone for r in loop)
            if alone and kept[n - 1].get("after") == row.get("after"):
                del kept[n:]
                break
    return kept


def first_row(rows: Sequence[Row], at: int) -> int:
    """The first row an undo of `rows[at]` has to know: an earlier one is undone, but its undo left
    a heading for the lines below it."""
    index = {r.get("id"): i for i, r in enumerate(rows)}
    first = at
    for row in rows:
        of = index.get(row.get("of"), at) if row.get("verb") == "undo" else at
        if of < first:
            brought = Counter(x for h in writegate.decode(rows[of].get("hunks")) for x in h.new)
            brought -= Counter(x for h in writegate.decode(row.get("hunks")) for x in h.old)
            first = of if any(x.strip() for x in brought) else first
    return first


def check(rows: Sequence[Row], at: int) -> None:
    """What no place in the file can answer."""
    row, later = rows[at], [rows[i] for i in standing(rows) if i > at]
    if anew := next((r for r in later if r.get("created")), None):
        if deletes(row):
            why = "was written again since; the old text would overwrite it"
        else:  # its lines would go under lines they never belonged to
            why = "left the vault and was made anew since"
        raise Conflict(why, first_id(anew))
    if row.get("created") and later:
        raise Conflict("has a later write on the same lines", first_id(later[0]))
    if again := undotrace.written_again(undotrace.effects(rows)[at], later):
        raise Conflict("has a later write on the same lines", first_id(again))


def plan(rows: Sequence[Row], at: int, raw: str) -> str:
    """The text of the file without `rows[at]`; `raw` is the file as it is ("" for none). Raises
    `Conflict`, which names the write to undo first wherever one helps."""
    whole = exact(rows, at, raw)
    if whole is not None:
        return whole
    row = rows[at]
    check(rows, at)
    rows = without_loops(rows)
    at = next(i for i, r in enumerate(rows) if r.get("id") == row.get("id"))
    last = next((rows[i] for i in reversed(standing(rows)) if i > at), None)
    current = raw
    if not raw and last is not None and deletes(last):
        if not isinstance(last.get("left"), str):
            raise Conflict("left the vault with a later write", first_id(last))
        current = str(last["left"])
    first = first_row(rows, at)
    rows, at = rows[first:], at - first
    end = writegate.open_end(current)
    # A row on a file without such characters has no `cut` either: one that has it tells.
    old = all(old_way(r, current) for r in rows)
    lines = writegate.split(current + end, old)
    ends = writegate.line_ends(current + end, lines)
    weaves = [undotrace.Weave(rows, lines, early) for early in (False, True)]
    if at in weaves[0].lost:
        mine, later = undotrace.effects(rows)[at], [rows[i] for i in later_ones(rows, at)]
        shared = undotrace.sharing(mine, later)
        raise Conflict("no longer holds the written lines", first_id(shared) if shared else "")
    why = None
    for weave in weaves:
        own = dict(zip(weave.view(), ends, strict=True))
        try:
            ids = weave.without({at})
        except Conflict as error:
            why = why or error
        else:
            text = "".join(weave.text[i] + own.get(i, "\n") for i in ids)
            return text.removesuffix(end)
    assert why is not None
    raise Conflict(why.why, why.first or helps(rows, at, weaves, why.by))


def later_ones(rows: Sequence[Row], at: int) -> list[int]:
    return [i for i in standing(rows) if i > at]


def helps(rows: Sequence[Row], at: int, weaves: Sequence[undotrace.Weave], hint: int) -> str:
    """The later write after whose undo this one can be undone. Without one among those looked at
    it is the one in the way, or the newest: undone one after the other, they end."""
    later = later_ones(rows, at)[::-1]
    later = [i for i in later if i == hint] + [i for i in later if i != hint]
    for by in later[:TRIES]:
        for weave in weaves:
            try:
                weave.without({by})
                weave.without({at, by})
            except Conflict:
                continue
            return first_id(rows[by])
    return first_id(rows[later[0]]) if later else ""
