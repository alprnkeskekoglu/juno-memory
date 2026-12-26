"""What happens to an accepted guard's record when pitfalls.md changes (#119).

A record counts only for the lesson and the pattern the user accepted, both kept as hashes. When
either changes, by a Juno verb, a merge, the session-end run or by hand, the acceptance ends:
asking again is cheaper than denying for a lesson the user never saw. New triggers, evidence or a
new date change neither."""

import copy
from collections.abc import Sequence

from juno.core import guards

Records = dict[str, guards.Record]

BACK = "back"  # ended by a write of Juno: an undo may bring it back
STAMPS = 1e11  # seconds; a later time is no time


def clean(record: guards.Record) -> guards.Record:
    """The known values of a record that have the right type, so that a file changed by hand or by
    half a write makes a guard inactive, never `juno guard` or the hook fail."""
    out: guards.Record = {}
    for key, value in record.items():
        if (
            (key in ("status", "sha", "text") and isinstance(value, str))
            or (key in ("t", "used") and is_time(value))
            or (key in ("denied", "resent", "passed") and is_count(value))
            or (key == BACK and value is True)
        ):
            out[key] = value
        elif key == "windows" and isinstance(value, list):
            out[key] = [list(span) for span in spans(value)]
        elif key == "replay" and isinstance(value, dict):
            out[key] = {k: v for k, v in value.items() if is_count(v)}
    return out


def is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_time(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < STAMPS


def spans(value: list[object]) -> list[tuple[float, float | None]]:
    found: list[tuple[float, float | None]] = []
    for item in value:
        if isinstance(item, list) and len(item) == 2 and is_time(item[0]):
            found.append((float(item[0]), item[1] if is_time(item[1]) else None))
    return found


def windows(record: guards.Record) -> list[tuple[float, float | None]]:
    """The times the guard was active, the last one open while it still is."""
    value = record.get("windows")
    return spans(value) if isinstance(value, list) else []


def closed(record: guards.Record, now: float) -> list[list[float]]:
    return [[start, now if end is None else end] for start, end in windows(record)]


def settle(
    records: Records, lines: Sequence[guards.Line], now: float, written: bool = False
) -> Records:
    """The records after each active one whose lesson and pattern no line holds any more has ended.
    `written`: by a write of Juno, which `juno undo` may take back."""
    out = copy.deepcopy(records)
    for name, record in out.items():
        if record.get("status") == guards.ACTIVE and not any(
            line.name == name and guards.accepted(record, line) for line in lines
        ):
            record.update(status=guards.CANDIDATE, windows=closed(record, now))
            if written:
                record[BACK] = True
    return out


def after_write(
    records: Records,
    before: Sequence[guards.Line],
    after: Sequence[guards.Line],
    now: float,
    undo: bool = False,
) -> Records:
    """The records after one write of Juno. An undo that brings back exactly the lesson and the
    pattern the user accepted makes the guard active again, unless `off` was used since."""
    out = settle(settle(records, before, now), after, now, written=True)
    stood = {(line.text, line.pattern) for line in before}
    for line in after if undo else ():
        record = out.get(line.name, {})
        fresh = (line.text, line.pattern) not in stood
        if fresh and guards.same(record, line) and record.pop(BACK, False):
            record.update(status=guards.ACTIVE, windows=[*closed(record, now), [now, None]])
    return out


def off(records: Records, row: guards.Row, now: float) -> None:
    """End the guard, and let no later undo bring this or another one back. One that never was
    active is noted too: words said before do not accept it any more."""
    for record in records.values():
        record.pop(BACK, None)
    new = {"sha": guards.sha(row.pattern), "text": guards.sha(row.text)}
    record = records.setdefault(row.name, new)
    record.update(status=guards.OFF, windows=closed(record, now), used=now)


def active_times(records: Records, name: str, sha: str) -> list[tuple[float, float | None]]:
    """When this guard was active, also with another wording of its lesson."""
    return [
        span
        for key, record in records.items()
        if key == name or record.get("sha") == sha
        for span in windows(record)
    ]


def notes(
    old: Records, new: Records, before: Sequence[guards.Line], after: Sequence[guards.Line]
) -> list[str]:
    """What a write did to the guards, for the output of its verb."""
    stood = {(line.text, line.pattern) for line in before}
    fresh = [x for x in after if x.pattern and (x.text, x.pattern) not in stood]
    out = []
    for name, record in old.items():
        was, now = record.get("status"), new[name].get("status")
        if was == guards.ACTIVE and now != guards.ACTIVE:
            mine = [
                x for x in fresh if x.name == name or guards.sha(x.pattern) == record.get("sha")
            ]
            left = mine or fresh
            how = (
                f"`juno guard accept {left[0].name}` makes it active again once the user accepts it"
                if len(left) == 1
                else "`juno guard list` shows what is left"
            )
            out.append(
                f"the guard of {name} is no longer active, because the user accepted it for the "
                f"lesson and the pattern as they were; {how}"
            )
        elif was != guards.ACTIVE and now == guards.ACTIVE:
            out.append(f"the guard of {name} is active again, as the user accepted it")
    return out
