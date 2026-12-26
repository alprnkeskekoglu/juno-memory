"""Guards (#119): a pitfall's `guard:` pattern that denies a wrong command form once.

A guard in pitfalls.md is a candidate and does nothing. It denies only while the state says it was
accepted for exactly this lesson with exactly this pattern, so a line that changed is a candidate
again by itself, whoever changed it; only `juno undo` brings an acceptance back
(`core/guardrecord.py`). A guard catches forgetting; it is not a security boundary."""

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from juno.core import mdscan, patterns, topics
from juno.core.inject import neutralize

ACTIVE = "active"
OFF = "off"
CANDIDATE = "candidate"
INVALID = "invalid"
ID_RE = re.compile(r"^(?:pitfall-)?([0-9a-f]{8})$")
DENIALS = 3  # per guard, session and agent
REASON_HEAD = "Juno: not run, a known mistake"
REASON_TAIL = (
    "Write the command again without it. If it is right as it is, send the identical command "
    "again and it runs."
)
REMINDER_HEAD = "Juno: a known mistake"
REMINDER_TAIL = (
    f"The command ran: this was already denied {DENIALS} times here. Leave the wrong form out of "
    "the next one."
)

Record = dict[str, Any]
Store = Mapping[str, Record]


@dataclass(frozen=True)
class Row:
    """One guard of pitfalls.md with its state."""

    name: str
    number: int
    text: str
    pattern: str
    error: str
    evidence: str
    status: str
    why: str
    record: Record


class Line(NamedTuple):
    """One pitfall as it stands in the file."""

    name: str
    text: str
    pattern: str
    number: int
    fields: dict[str, Any]
    size: int


def sha(pattern: str) -> str:
    return hashlib.sha256(pattern.encode("utf-8")).hexdigest()[:16]


def name_of(raw: str) -> str | None:
    """The pitfall name of an id as typed: `pitfall-1234abcd` or `1234abcd`."""
    found = ID_RE.match(raw.strip().casefold())
    return topics.PITFALL_PREFIX + found.group(1) if found else None


def active_shas(store: Store) -> set[str]:
    found = (r.get("sha") for r in store.values() if r.get("status") == ACTIVE)
    return {sha for sha in found if isinstance(sha, str)}


def candidates_in(entries: Sequence[topics.Entry], store: Store) -> list[topics.Entry]:
    """The index entries whose pattern was accepted for some pitfall: worth matching. Only `rows`
    tells whether the guard of this very pitfall is active."""
    shas = active_shas(store)
    return [e for e in entries if len(e) > 6 and e[6] and sha(e[6]) in shas]


def lines(text: str, preset: str = "none") -> list[Line]:
    """Every pitfall of pitfalls.md in file order, also one without a guard."""
    return [
        Line(topics.pitfall_name(f["text"], preset), f["text"], f["guard"], number, f, len(line))
        for number, row in enumerate(mdscan.live_rows(text), 1)
        if (line := row.rstrip("\r")).startswith("- ") and (f := topics.pitfall_line(line, preset))
    ]


def accepted(record: Record, line: Line) -> bool:
    """The user accepted this pattern for this very lesson."""
    return record.get("status") == ACTIVE and same(record, line)


def same(record: Record, line: Line) -> bool:
    return record.get("sha") == sha(line.pattern) and record.get("text") == sha(line.text)


def rows(text: str, store: Store, preset: str = "none", active: bool = False) -> list[Row]:
    """Every guard of pitfalls.md, valid or not, in file order. `active`: only the ones that may
    deny. This is the one place that decides it, for the hook as for `juno guard`."""
    shas = active_shas(store)
    out: list[Row] = []
    for line in lines(text, preset):
        if not line.pattern or (active and sha(line.pattern) not in shas):
            continue
        record = store.get(line.name) or {}
        status, why = judge(line, record)
        if active and status != ACTIVE:
            continue
        error, evidence = line.fields["error"], line.fields["evidence"]
        out.append(
            Row(
                line.name, line.number, line.text, line.pattern, error, evidence, status, why,
                record,
            )
        )  # fmt: skip
    return out


def judge(line: Line, record: Record) -> tuple[str, str]:
    """(status, why) of one guard."""
    broken = patterns.problem(line.pattern)
    if broken:
        return INVALID, broken
    if line.size > topics.PITFALL_LINE_CHARS:
        return INVALID, f"its line is over {topics.PITFALL_LINE_CHARS} characters"
    if not record:
        return CANDIDATE, "not accepted yet"
    if record.get("status") == CANDIDATE:
        return CANDIDATE, "its line changed after it was accepted; accept it again"
    if record.get("sha") != sha(line.pattern):
        return CANDIDATE, "its pattern changed since it was accepted"
    if record.get("text") != sha(line.text):
        return CANDIDATE, "its text changed since it was accepted"
    if record.get("status") == ACTIVE:
        return ACTIVE, ""
    return CANDIDATE, "turned off"


def identical(command: str) -> str:
    """The hash that says two commands are the same: white space collapsed, nothing else."""
    return hashlib.sha256(" ".join(command.split()).encode("utf-8", "replace")).hexdigest()[:24]


def lesson_text(head: str, lessons: Sequence[str], tail: str, limit: int) -> str:
    room = limit - len(head) - len(tail) - 4
    kept: list[str] = []
    for lesson in lessons:
        line = f"- [Pitfall · {topics.PITFALLS_FILE}] {neutralize(lesson)}"
        if len(line) + 1 > room:
            break
        kept.append(line)
        room -= len(line) + 1
    return "\n".join([head + ":", *kept, tail])


def reason(lessons: Sequence[str], limit: int) -> str:
    """What the model reads instead of the result."""
    return lesson_text(REASON_HEAD, lessons, REASON_TAIL, limit)


def reminder(lessons: Sequence[str], limit: int) -> str:
    """The context of a command that ran because its guards had denied often enough."""
    return lesson_text(REMINDER_HEAD, lessons, REMINDER_TAIL, limit)
