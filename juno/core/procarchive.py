"""What an archived procedure says about an alike new one (#82).

Archiving is a decision that lasts: the session-end run compares a flow with the archived files
too, and the reason in the front matter decides. `covered_by` naming a live procedure: the flow
updates that one. `idle` (the curator's own archive): the old file comes back. `copy`, `obsolete`
or no reason: the flow is not written again. `other`: the archived file does not matter.
A file the flow shares few commands with, or whose commands this machine no longer has while the
flow uses others, is another flow however alike the prose is.
"""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from typing import NamedTuple

from juno.core import procmatch

COVERED, IDLE, COPY = "covered", "idle", "copy"  # in the order they win
ORDER = (COVERED, IDLE, COPY)


class Archived(NamedTuple):
    proc: procmatch.Proc
    reason: str
    covered_by: str = ""
    missing: tuple[str, ...] = ()  # commands its steps name that this machine lacks


class Hit(NamedTuple):
    slug: str
    kind: str  # `covered`, `idle` or `copy`
    near: procmatch.Near
    item: Archived


def shapes(proc: procmatch.Proc) -> list[str]:
    return [shape for _, shape in procmatch.skeleton(proc.texts[1:])]


def other_commands(mine: procmatch.Proc, old: Archived) -> bool:
    """The flow runs mostly commands the archived file does not name, or it replaces commands
    that are gone from this machine. Flows without a command are compared by their words only."""
    new, had = shapes(mine), shapes(old.proc)
    if not new or not had:
        return False
    if 2 * sum((Counter(new) & Counter(had)).values()) < len(new):
        return True
    names, before = ({s.split()[0] for s in found} for found in (new, had))
    return bool(set(old.missing) - names and names - before)


def alike(mine: procmatch.Proc, old: Archived) -> tuple[float, str] | None:
    found = procmatch.verdict(mine, old.proc)
    if found and found[1] != "commands" and other_commands(mine, old):
        return None
    return found


def kind_of(item: Archived, live: Collection[str]) -> str:
    """Empty for `other`: an alike flow is written as if the file were not there."""
    if item.covered_by in live:
        return COVERED
    return {"idle": IDLE, "other": ""}.get(item.reason, COPY)


def hits(
    mine: procmatch.Proc, archived: Mapping[str, Archived], live: Collection[str]
) -> list[Hit]:
    """Every alike archived file, the one that decides first; those of reason `other` last."""
    found = [
        Hit(slug, kind_of(item, live), procmatch.Near(slug, *verdict), item)
        for slug, item in archived.items()
        if (verdict := alike(mine, item))
    ]
    rank = {kind: n for n, kind in enumerate(ORDER)}
    return sorted(
        found,
        key=lambda h: (rank.get(h.kind, len(ORDER)), h.near.reason != "words", -h.near.score),
    )


def deciding(
    mine: procmatch.Proc, archived: Mapping[str, Archived], live: Collection[str]
) -> Hit | None:
    found = hits(mine, archived, live)
    return found[0] if found and found[0].kind else None


def merged(live: Sequence[str], new: Sequence[str], limit: int) -> list[str] | None:
    """The live procedure's steps updated from a run of the flow it covers. A step that runs the
    same command takes the new wording, a new command goes in where the run had it, and a live
    step the run did not need stays: the live file may cover more than this one flow. With no
    command in common it does the task in another way and may not be touched: None."""
    keys = [procmatch.step_command(s) for s in live]
    placed: dict[int, str] = {}
    added: dict[int, list[str]] = {}
    at = 0
    for step in new:
        key = procmatch.step_command(step)
        if not key:
            continue
        hit = next((i for i in range(at, len(live)) if same(key, keys[i])), None)
        if hit is None:
            added.setdefault(at, []).append(step)
        else:
            placed[hit] = step
            at = hit + 1
    if not placed:
        return None
    if len(live) + sum(map(len, added.values())) > limit:
        added = {}
    out: list[str] = []
    for i in range(len(live) + 1):
        out += added.get(i, [])
        if i < len(live):
            out.append(placed.get(i, live[i]))
    return out


def same(a: Sequence[procmatch.Step], b: Sequence[procmatch.Step]) -> bool:
    return len(a) == len(b) and all(procmatch.same_step(x, y) for x, y in zip(a, b, strict=True))


def curator_reason(why: str) -> str:
    """The reason the curator writes: `idle`, which brings the file back when the flow runs again,
    or `other` for one that kept failing: a flow that works now is a new one."""
    return "other" if why.startswith("in review") else "idle"
