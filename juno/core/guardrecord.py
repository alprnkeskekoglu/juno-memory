"""What happens to an accepted guard's record when pitfalls.md changes (#119).

A record counts only for the lesson and the pattern the user accepted, both kept as hashes. When a
Juno verb rewords or merges that line, the record goes along with it, because the write itself
shows which line became which. A change nobody can follow, such as an edit by hand, ends the
acceptance: asking again is cheaper than denying for a lesson the user never saw."""

import copy
from collections.abc import Sequence
from typing import Any

from juno.core import guards

Records = dict[str, guards.Record]


STAMPS = 1e11  # seconds; a later time is no time


def clean(record: guards.Record) -> guards.Record:
    """The record without the values that have a wrong type, so that a file changed by hand or by
    half a write makes a guard inactive, never `juno guard` or the hook fail."""
    out = dict(record)
    for key in ("status", "sha", "text"):
        if not isinstance(out.get(key), str):
            out.pop(key, None)
    if not is_time(out.get("t")):
        out.pop("t", None)
    if not isinstance(out.get("windows"), list):
        out.pop("windows", None)
    for key in ("denied", "resent", "passed"):
        if not isinstance(out.get(key), int) or isinstance(out[key], bool):
            out.pop(key, None)
    return out


def is_time(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < STAMPS


def windows(record: guards.Record) -> list[tuple[float, float | None]]:
    """The times the guard was active, the last one open while it still is."""
    found: list[tuple[float, float | None]] = []
    for item in record.get("windows") or []:
        if isinstance(item, list) and len(item) == 2 and is_time(item[0]):
            end = item[1] if is_time(item[1]) else None
            found.append((float(item[0]), end))
    return found


def closed(record: guards.Record, now: float) -> list[list[float]]:
    return [[start, now if end is None else end] for start, end in windows(record)]


def end(record: guards.Record, now: float) -> None:
    record.update(status=guards.CANDIDATE, windows=closed(record, now))


def settle(records: Records, lines: Sequence[guards.Line], now: float) -> Records:
    """The records after an active one that no line holds any more has ended."""
    out = copy.deepcopy(records)
    for name, record in out.items():
        if record.get("status") == guards.ACTIVE and not any(
            line.name == name and guards.accepted(record, line) for line in lines
        ):
            end(record, now)
    return out


def carry(
    records: Records, before: Sequence[guards.Line], after: Sequence[guards.Line], now: float
) -> Records:
    """The records after one write of Juno: each goes with its line to the line's new name."""
    out = settle(records, before, now)
    held = {(line.text, line.pattern) for line in after}
    gone = [x for x in before if x.pattern and x.name in out and (x.text, x.pattern) not in held]
    fresh = [x for x in after if (x.text, x.pattern) not in {(y.text, y.pattern) for y in before}]
    known, left = {x.name for x in before}, {x.name for x in after}
    moves: dict[str, tuple[tuple[bool, bool], dict[str, Any], str]] = {}
    for old in gone:
        new = successor(old, fresh, known, left)
        if new is None:
            continue
        record = copy.deepcopy(out[old.name])
        if record.get("text") == guards.sha(old.text) and new.pattern == old.pattern:
            record["text"] = guards.sha(new.text)
        rank = (new.pattern == old.pattern, record.get("status") == guards.ACTIVE)
        if new.name not in moves or rank > moves[new.name][0]:
            moves[new.name] = (rank, record, old.name)
    for _, _, name in moves.values():
        out.pop(name, None)
    for name, (_, record, _) in moves.items():
        out[name] = record
    return settle(out, after, now)


def successor(
    old: guards.Line, fresh: Sequence[guards.Line], known: set[str], left: set[str]
) -> guards.Line | None:
    """The line a changed one became: the only new line with its pattern, else the only new line.
    A line that stood there before is another lesson and takes nothing over."""
    if old.name in left:  # the same lesson, written a little differently or with another pattern
        return next((x for x in fresh if x.name == old.name and x.pattern == old.pattern), None)
    others = [x for x in fresh if x.name not in known]
    same = [x for x in others if x.pattern == old.pattern]
    if len(same) == 1:
        return same[0]
    return others[0] if len(others) == 1 and others[0].pattern else None
