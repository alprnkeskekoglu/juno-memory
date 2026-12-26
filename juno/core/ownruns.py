"""Which commands of a transcript the session ran itself, and when a flow last ran in it (#131).

A forked or resumed session starts from a copy of another one's rows. What those rows show did not
happen again, so they are no second sighting of a flow: a row counts when it names this session
(or none, as old transcripts do), and at the time it carries.
"""

import datetime
import json
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from juno.core import cmdseq, procmatch, procverify

RAW_CHARS = 4000


class Ran(NamedTuple):
    raw: str  # a Bash command as typed
    t: float  # 0.0 when the row has no time
    own: bool


def stamp(entry: dict[str, object]) -> float:
    try:
        return datetime.datetime.fromisoformat(str(entry.get("timestamp"))).timestamp()
    except ValueError, OverflowError:
        return 0.0


def runs(lines: Iterable[str], sid: str) -> list[Ran]:
    """The main chain's Bash commands, in order."""
    out: list[Ran] = []
    for line in lines:
        if '"Bash"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain"):
            continue
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else ():
            if not isinstance(item, dict) or item.get("name") != "Bash":
                continue
            args = item.get("input")
            raw = args.get("command") if isinstance(args, dict) else None
            if isinstance(raw, str):
                own = entry.get("sessionId") in (None, "", sid)
                out.append(Ran(raw[:RAW_CHARS], stamp(entry), own))
    return out


def sighted(steps: Sequence[str], ran: Sequence[Ran]) -> float | None:
    """When the session ran the flow: the earliest of its commands' last own runs, so a session
    that repeats one command of a copied flow did not run it. None when a command of the flow is
    only in copied rows, 0.0 when the transcript does not say."""
    shaped = [(cmdseq.shapes(r.raw), r) for r in ran]
    wanted = {shape for _, shape in procmatch.skeleton(steps)}
    found = [[r for shapes, r in shaped if shape in shapes] for shape in sorted(wanted)]
    if not any(found):
        found = [[r for r in ran if procverify.matches(step, r.raw)] for step in steps]
    times: list[float] = []
    for group in filter(None, found):
        own = [r.t for r in group if r.own]
        if not own:
            return None
        times.append(max(own))
    return min(times, default=0.0)
