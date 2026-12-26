"""Guards (#119): a pitfall's `guard:` pattern that denies a wrong command form once.

A guard in pitfalls.md is a candidate and does nothing. It denies only while the state says it was
accepted for exactly this pattern, so a changed pattern is a candidate again by itself. A guard
catches forgetting; it is not a security boundary."""

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from juno.core import patterns, topics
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
    key: str  # the name its record is kept under
    record: Record


def sha(pattern: str) -> str:
    return hashlib.sha256(pattern.encode("utf-8")).hexdigest()[:16]


def name_of(raw: str) -> str | None:
    """The pitfall name of an id as typed: `pitfall-1234abcd` or `1234abcd`."""
    found = ID_RE.match(raw.strip().casefold())
    return topics.PITFALL_PREFIX + found.group(1) if found else None


def key_for(name: str, sha: str, store: Store, lines: Sequence[tuple[str, str]]) -> str:
    """The key of a pitfall's record; `lines`: (name, pattern hash) of every pitfall line. A
    pitfall is named after its text, so a reworded one has a new name. It takes over the record of
    a pitfall that is gone, but only when no other line could be meant: it alone holds the
    pattern, and it did not hold it already beside the accepted one."""
    if name in store:
        return name
    names = {n for n, _ in lines}
    for key, record in store.items():
        if (
            key not in names
            and record.get("sha") == sha
            and name not in (record.get("beside") or [])
            and sum(h == sha for _, h in lines) == 1
        ):
            return key
    return name


def active_shas(store: Store) -> set[object]:
    return {r.get("sha") for r in store.values() if r.get("status") == ACTIVE}


def candidates_in(entries: Sequence[topics.Entry], store: Store) -> list[topics.Entry]:
    """The index entries whose pattern was accepted for some pitfall: worth matching. Only `rows`
    tells whether the guard of this very pitfall is active."""
    shas = active_shas(store)
    return [e for e in entries if len(e) > 6 and e[6] and sha(e[6]) in shas]


def beside(rows: Sequence[Row], row: Row) -> list[str]:
    """The other pitfalls that hold the same pattern now."""
    return sorted({r.name for r in rows if r.pattern == row.pattern and r.name != row.name})


def rows(text: str, store: Store, preset: str = "none", active: bool = False) -> list[Row]:
    """Every guard of pitfalls.md, valid or not, in file order. `active`: only the ones that may
    deny. This is the one place that decides it, for the hook as for `juno guard`."""
    lines = [
        (number, found)
        for number, line in enumerate(text.splitlines(), 1)
        if line.startswith("- ") and (found := topics.pitfall_line(line, preset))
    ]
    known = [(topics.pitfall_name(f["text"], preset), sha(f["guard"])) for _, f in lines]
    shas = active_shas(store)
    out: list[Row] = []
    for number, found in lines:
        pattern = found["guard"]
        if not pattern or (active and sha(pattern) not in shas):
            continue
        name = topics.pitfall_name(found["text"], preset)
        key = key_for(name, sha(pattern), store, known)
        record = store.get(key) or {}
        status, why = judge(pattern, record)
        if active and status != ACTIVE:
            continue
        out.append(
            Row(
                name,
                number,
                found["text"],
                pattern,
                found["error"],
                found["evidence"],
                status,
                why,
                key,
                record,
            )
        )
    return out


def judge(pattern: str, record: Record) -> tuple[str, str]:
    """(status, why) of one guard."""
    broken = patterns.problem(pattern)
    if broken:
        return INVALID, broken
    if not record:
        return CANDIDATE, "not accepted yet"
    if record.get("status") == CANDIDATE:
        return CANDIDATE, "its pattern changed after it was accepted; accept it again"
    if record.get("sha") != sha(pattern):
        return CANDIDATE, "its pattern changed since it was accepted"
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
