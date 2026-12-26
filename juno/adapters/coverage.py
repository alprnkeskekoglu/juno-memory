"""Which units of a wording (`core/coverage.py`) the passages of the index hold (#122)."""

import contextlib
import sqlite3
from collections.abc import Iterator, Sequence
from typing import Any

from juno.adapters import index
from juno.core import coverage as core
from juno.core import fold, search

NO_KEYS = "{title heading body} : "
TITLES = "{title heading} : "


class Reader:
    """Asks the index about units. What a term matches is kept, since the wordings of one search
    share their units: pass the same `kept` to every reader of that search."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        keys_weight: float,
        kept: dict[str, frozenset[int]] | None = None,
    ) -> None:
        self.conn = conn
        self.keys_weight = keys_weight
        self.kept = {} if kept is None else kept

    def holding(self, terms: Sequence[str]) -> frozenset[int]:
        """The rowids of the passages that hold one of the terms."""
        if not terms:
            return frozenset()
        match = search.any_of(list(terms))
        match = match if self.keys_weight > 0 else f"{NO_KEYS}({match})"
        if match not in self.kept:
            sql = "SELECT rowid FROM passages WHERE passages MATCH ?"
            self.kept[match] = frozenset(r[0] for r in self.conn.execute(sql, [match]))
        return self.kept[match]

    def weights(self, units: Sequence[core.Unit]) -> list[float]:
        total = self.conn.execute("SELECT count(*) FROM passages_docsize").fetchone()[0]
        return [
            core.rarity(
                total, 0 if u.fixed else len(self.holding(u.terms) | self.holding(u.guesses))
            )
            for u in units
        ]

    def held(self, units: Sequence[core.Unit], rowids: Sequence[int]) -> dict[int, float]:
        """The units one of these passages holds, by position."""
        out: dict[int, float] = {}
        for n, unit in enumerate(units):
            if not self.holding(unit.terms).isdisjoint(rowids):
                out[n] = 1.0
            elif not self.holding(unit.guesses).isdisjoint(rowids):
                out[n] = core.GUESS
        return out

    def ranked(self, units: Sequence[core.Unit], rows: list[Any]) -> list[Any]:
        """Rows (rowid first) by the rare units they hold; equal ones keep their order."""
        if len(rows) < 2 or len(units) < 2:
            return rows
        values = self.weights(units)
        return sorted(
            rows, key=lambda r: core.rank_key(units, values, self.held(units, [r[0]])), reverse=True
        )

    def passages_of(self, hit: dict[str, Any]) -> list[int]:
        """The rowids of a hit: the passages of its file under its heading."""
        sql = (
            "SELECT p.rowid FROM files f JOIN passages p ON p.rowid "
            f"BETWEEN f.id * {search.STRIDE} AND f.id * {search.STRIDE} + {search.STRIDE - 1} "
            "WHERE f.relpath = ? AND p.heading = ?"
        )
        return [r[0] for r in self.conn.execute(sql, (hit["relpath"], hit["heading"]))]

    def ranked_hits(
        self, units: Sequence[core.Unit], hits: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """The merged hits of all wordings in one order: ticket files, then the units held."""
        if len(hits) < 2 or len(units) < 2:
            return hits
        values = self.weights(units)
        found = [self.held(units, self.passages_of(h)) for h in hits]
        keys = [
            (h["score"] == search.TICKET_SCORE, core.rank_key(units, values, own))
            for h, own in zip(hits, found, strict=True)
        ]
        return [hits[at] for at in sorted(range(len(hits)), key=keys.__getitem__, reverse=True)]

    def in_titles(self, phrase: str, rowids: Sequence[int]) -> bool:
        sql = (
            "SELECT 1 FROM passages WHERE passages MATCH ? "
            f"AND rowid IN ({', '.join('?' * len(rowids))}) LIMIT 1"
        )
        return self.conn.execute(sql, [f"{TITLES}{phrase}", *rowids]).fetchone() is not None

    def by_name(self, text: str, preset: str, rowids: Sequence[int]) -> bool:
        """Whether the wording names one of these passages: two neighbouring topic words stand
        together in its title or heading, or its whole title stands in the wording."""
        if any(self.in_titles(p, rowids) for p in core.topic_pairs(text, preset)):
            return True
        marks = ", ".join("?" * len(rowids))
        sql = f"SELECT title, heading FROM passages WHERE rowid IN ({marks})"
        return any(
            core.named_in(text, name, preset)
            for row in self.conn.execute(sql, list(rowids))
            for name in core.title_parts(*row)
        )

    def unsure(
        self, units: Sequence[core.Unit], held: core.Held, rowids: Sequence[int], text: str
    ) -> set[int]:
        """The words of a Turkish question an English note may hold under another name: when a
        glossary led to the note, those the vault has nowhere as typed. Never a name, and none
        when the note was only found by its own words: a note that quotes Turkish has them all."""
        led = any(
            value == 1.0 and self.holding(units[n].terms[:1]).isdisjoint(rowids)
            for n, value in held.items()
        )
        if not led or not fold.looks_turkish(text):
            return set()
        return {n for n, u in enumerate(units) if not u.name and not self.holding(u.terms[:1])}

    def answers(
        self, units: Sequence[core.Unit], hits: Sequence[dict[str, Any]], text: str, preset: str
    ) -> bool:
        """Whether the best of these hits is about the question at all. A hit that holds a ticket
        key, path, dotted name or URL of the wording, or that the wording names, always is, and so
        is any hit of a wording with fewer than JUDGED_FROM topic words."""
        if core.size(units) < core.JUDGED_FROM or any(
            h["score"] == search.TICKET_SCORE for h in hits
        ):
            return True
        rowids = [self.passages_of(h) for h in hits]
        found = [self.held(units, ids) for ids in rowids]
        if any(units[n].fixed for held in found for n in held):
            return True
        if any(
            core.share(units, held, self.unsure(units, held, ids, text)) > core.ENOUGH
            for ids, held in zip(rowids, found, strict=True)
        ):
            return True
        return self.by_name(text, preset, [r for ids in rowids for r in ids])


@contextlib.contextmanager
def reading(db: str, keys_weight: float, kept: dict[str, frozenset[int]]) -> Iterator[Reader]:
    with contextlib.closing(index.open_readonly(db)) as conn:
        yield Reader(conn, keys_weight, kept)
