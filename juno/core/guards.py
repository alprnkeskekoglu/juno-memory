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
REASON_HEAD = "Juno: not run, a known mistake"
REASON_TAIL = (
    "Write the command again without it. If it is right as it is, send the identical command "
    "again and it runs."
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


def key_for(name: str, pattern: str, store: Store, names: frozenset[str]) -> str:
    """The key of a pitfall's record. A pitfall is named after its text, so a reworded one has a
    new name: its pattern then finds the record of a pitfall that is no longer there."""
    if name in store:
        return name
    wanted = sha(pattern)
    for key, record in store.items():
        if key not in names and record.get("sha") == wanted:
            return key
    return name


def live(entries: Sequence[topics.Entry], store: Store) -> list[tuple[str, topics.Entry]]:
    """(record key, index entry) of the guards that may deny."""
    names = frozenset(str(e[0]) for e in entries)
    found: list[tuple[str, topics.Entry]] = []
    for entry in entries:
        pattern = entry[6] if len(entry) > 6 else ""
        if not pattern:
            continue
        key = key_for(entry[0], pattern, store, names)
        record = store.get(key) or {}
        if record.get("status") == ACTIVE and record.get("sha") == sha(pattern):
            found.append((key, entry))
    return found


def rows(text: str, store: Store, preset: str = "none") -> list[Row]:
    """Every guard of pitfalls.md, valid or not, in file order."""
    lines = [
        (number, found)
        for number, line in enumerate(text.splitlines(), 1)
        if line.startswith("- ") and (found := topics.pitfall_line(line, preset))
    ]
    names = frozenset(topics.pitfall_name(f["text"], preset) for _, f in lines)
    out: list[Row] = []
    for number, found in lines:
        pattern = found["guard"]
        if not pattern:
            continue
        name = topics.pitfall_name(found["text"], preset)
        key = key_for(name, pattern, store, names)
        record = store.get(key) or {}
        status, why = judge(pattern, record)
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


def reason(lessons: Sequence[str], limit: int) -> str:
    """What the model reads instead of the result."""
    room = limit - len(REASON_HEAD) - len(REASON_TAIL) - 4
    kept: list[str] = []
    for lesson in lessons:
        line = f"- [Pitfall · {topics.PITFALLS_FILE}] {neutralize(lesson)}"
        if len(line) + 1 > room:
            break
        kept.append(line)
        room -= len(line) + 1
    return "\n".join([REASON_HEAD + ":", *kept, REASON_TAIL])
