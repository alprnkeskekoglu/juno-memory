"""Flows seen, but not often enough to be a procedure (#131).

A flow that worked in one session is a candidate. An alike one (`procmatch.verdict`) in another
session on another day makes it a procedure, with the steps of the newer run; one task often spans
several sessions of a day, so those alone are no repeat, and neither are two sessions around
midnight: another day also means at least `GAP_HOURS` apart. A flow of fewer than `SKELETON_MIN`
commands has no reliable skeleton and needs a third session. `DAYS` after its last sighting it is
dropped. The words the user typed to start it (`asks`, #132) wait with it.

`seen` has the first and the last sighting per session: the first shows the repeat of a flow whose
session was resumed later, the last keeps the candidate alive.
"""

import datetime
import hashlib
from collections.abc import Sequence
from typing import Any

from juno.core import procasks, procfmt, procmatch

DAYS = 45
GAP_HOURS = 4  # a late evening and the hour after midnight are one sitting
MAX_TIME = 1 << 33  # seconds; a broken file may hold anything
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
        and all(is_span(span) for span in seen.values())
    )


def is_span(span: object) -> bool:
    """[first, last] in seconds."""
    return (
        isinstance(span, list)
        and len(span) == 2
        and all(isinstance(t, int | float) and not isinstance(t, bool) for t in span)
        and 0 < span[0] <= span[1] < MAX_TIME
    )


def day_of(t: float) -> str:
    """The local day."""
    return datetime.date.fromtimestamp(t).isoformat()


def days(item: Item) -> list[str]:
    return sorted({day_of(t) for span in item["seen"].values() for t in span})


def last(item: Item) -> float:
    return max(float(span[1]) for span in item["seen"].values())


def live(items: Sequence[object], now: float) -> list[Item]:
    """The well-formed items not older than `DAYS` local days, and none from the future."""
    today = datetime.date.fromtimestamp(now)
    good = [i for i in items if isinstance(i, dict) and valid(i)]
    ages = [(today - datetime.date.fromtimestamp(last(i))).days for i in good]
    return [i for i, age in zip(good, ages, strict=True) if -1 <= age <= DAYS]


def alike(items: Sequence[Item], mine: procmatch.Proc) -> list[Item]:
    return [i for i in items if procmatch.verdict(mine, proc_of(i))]


def others(found: Sequence[Item], sid: str) -> dict[str, list[float]]:
    """The other sessions that ran the flow, each with its first and last sighting."""
    me = session(sid)
    return {s: span for i in found for s, span in i["seen"].items() if s != me}


def sessions(found: Sequence[Item], sid: str) -> int:
    return len(others(found, sid)) + 1


def needed(steps: Sequence[str]) -> int:
    return 2 if len(procmatch.skeleton(steps)) >= procmatch.SKELETON_MIN else 3


def another_day(a: float, b: float) -> bool:
    return day_of(a) != day_of(b) and abs(a - b) >= GAP_HOURS * 3600


def repeated(found: Sequence[Item], sid: str, t: float, steps: Sequence[str]) -> bool:
    """Enough sessions, this one included, and at least one of them on another day."""
    spans = others(found, sid).values()
    enough = sessions(found, sid) >= needed(steps)
    return enough and any(another_day(t, then) for span in spans for then in span)


def asks_of(items: Sequence[Item]) -> list[str]:
    """The user's phrases the candidates keep, oldest candidate first."""
    return list(dict.fromkeys(a for i in items for a in procfmt.asks_of(i)))


def item(slug: str, mine: procmatch.Proc, sid: str, t: float, asks: Sequence[str] = ()) -> Item:
    return {
        "slug": slug,
        "title": mine.texts[0],
        "steps": list(mine.texts[1:]),
        "skeleton": [shape for _, shape in procmatch.skeleton(mine.texts[1:])],
        "repos": list(mine.repos),
        "triggers": list(mine.triggers),
        "seen": {session(sid): [round(t), round(t)]},
        **({"asks": list(asks)} if asks else {}),
    }


def kept(items: Sequence[Item], new: Item) -> list[Item]:
    """`items` with `new` in place of the ones alike it, whose sightings it takes over and whose
    phrases it keeps when it has too few of its own."""
    found = alike(items, proc_of(new))
    asks = procasks.merged([], [*asks_of([new]), *asks_of(found)], {})
    seen: dict[str, list[float]] = {}
    for old in [*found, new]:
        for sid, (first, late) in old["seen"].items():
            was = seen.get(sid, [first, late])
            seen[sid] = [min(first, was[0]), max(late, was[1])]
    joined = {**new, "seen": seen} | ({"asks": asks} if asks else {})
    return sorted([*(i for i in items if i not in found), joined], key=last)[-KEEP:]
