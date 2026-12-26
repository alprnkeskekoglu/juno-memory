"""Flows seen, but not often enough to be a procedure (#131).

A flow that worked in one session is a candidate. An alike one (`procmatch.verdict`) in another
session on another day makes it a procedure, with the steps of the newer run; one task often spans
several sessions of a day, so those alone are no repeat. A flow of fewer than `SKELETON_MIN`
commands has no reliable skeleton and needs a third session. `DAYS` after its last sighting it is
dropped. The words the user typed to start it (`asks`, #132) wait with it.
"""

import datetime
import hashlib
from collections.abc import Sequence
from typing import Any

from juno.core import procasks, procfmt, procmatch

DAYS = 45
KEEP = 200  # the newest candidates kept

Item = dict[str, Any]


def session(sid: str) -> str:
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16]


def proc_of(item: Item) -> procmatch.Proc:
    return procmatch.Proc([item["title"], *item["steps"]], item["repos"], item["triggers"])


def valid(item: object) -> bool:
    if not isinstance(item, dict) or not isinstance(item.get("title"), str):
        return False
    lists = ("steps", "repos", "triggers")
    if not all(isinstance(item.get(k), list) for k in lists):
        return False
    seen = item.get("seen")
    return (
        all(isinstance(v, str) for k in lists for v in item[k])
        and isinstance(seen, dict)
        and bool(seen)
        and all(isinstance(day, str) and age(day, day) is not None for day in seen.values())
    )


def age(day: str, today: str) -> int | None:
    try:
        return (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(day)).days
    except ValueError:
        return None


def last_day(item: Item) -> str:
    return str(max(item["seen"].values()))


def live(items: Sequence[object], today: str) -> list[Item]:
    """The well-formed items not older than `DAYS`."""
    good = [i for i in items if isinstance(i, dict) and valid(i)]
    return [i for i in good if (age(last_day(i), today) or 0) <= DAYS]


def alike(items: Sequence[Item], mine: procmatch.Proc) -> list[Item]:
    return [i for i in items if procmatch.verdict(mine, proc_of(i))]


def others(found: Sequence[Item], sid: str) -> dict[str, str]:
    """The other sessions that ran the flow, each with its first day."""
    return {s: d for i in found for s, d in i["seen"].items() if s != session(sid)}


def sessions(found: Sequence[Item], sid: str) -> int:
    return len(others(found, sid)) + 1


def needed(steps: Sequence[str]) -> int:
    return 2 if len(procmatch.skeleton(steps)) >= procmatch.SKELETON_MIN else 3


def repeated(found: Sequence[Item], sid: str, day: str, steps: Sequence[str]) -> bool:
    """Enough sessions, this one included, and at least one of them on another day."""
    enough = sessions(found, sid) >= needed(steps)
    return enough and any(d != day for d in others(found, sid).values())


def asks_of(items: Sequence[Item]) -> list[str]:
    """The user's phrases the candidates keep, oldest candidate first."""
    return list(dict.fromkeys(a for i in items for a in procfmt.asks_of(i)))


def item(slug: str, mine: procmatch.Proc, sid: str, day: str, asks: Sequence[str] = ()) -> Item:
    return {
        "slug": slug,
        "title": mine.texts[0],
        "steps": list(mine.texts[1:]),
        "skeleton": [shape for _, shape in procmatch.skeleton(mine.texts[1:])],
        "repos": list(mine.repos),
        "triggers": list(mine.triggers),
        "seen": {session(sid): day},
        **({"asks": list(asks)} if asks else {}),
    }


def kept(items: Sequence[Item], new: Item) -> list[Item]:
    """`items` with `new` in place of the ones alike it, whose sightings it takes over (the first
    day of each session) and whose phrases it keeps when it has too few of its own."""
    found = alike(items, proc_of(new))
    asks = procasks.merged([], [*asks_of([new]), *asks_of(found)], {})
    seen = dict(new["seen"])
    for old in found:
        for sid, day in old["seen"].items():
            seen[sid] = min(day, seen.get(sid, day))
    joined = {**new, "seen": seen} | ({"asks": asks} if asks else {})
    return sorted([*(i for i in items if i not in found), joined], key=last_day)[-KEEP:]
