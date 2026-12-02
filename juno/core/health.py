"""Pipeline liveness: many meaningful sessions in a window and nothing written."""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

DAY = 86400
CAUSE_NO_ROOT = "no repo root"
CAUSE_OUTSIDE = "repos outside roots"
CAUSE_NO_END = "no session end recorded"
CAUSE_FAILED = "card runs failed"
CAUSE_NO_CARD = "no card written"
HINTS = {
    CAUSE_NO_ROOT: (
        "set [repos] roots to the folders that hold your repos; without a repo root Juno does "
        "not record edits, so only tool-call and turn counts make a session meaningful"
    ),
    CAUSE_OUTSIDE: "add the folders of those repos to [repos] roots (the repos check lists them)",
    CAUSE_NO_END: "SessionEnd did not run or did not reach Juno; see the session end check",
    CAUSE_FAILED: "see the card runs check for the errors",
    CAUSE_NO_CARD: "see the session end and card runs checks",
}


@dataclass(frozen=True)
class Tally:
    sessions: int
    runs: int
    stubs: int
    writes: int

    @property
    def output(self) -> int:
        return self.runs + self.stubs + self.writes


@dataclass(frozen=True)
class Finding:
    days: int
    sessions: int
    cause: str

    @property
    def hint(self) -> str:
        return HINTS.get(self.cause, "see the session end check")


def stamp(row: Mapping[str, Any]) -> float:
    value = row.get("t")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def in_window(rows: Sequence[Mapping[str, Any]], now: float, days: int) -> list[Mapping[str, Any]]:
    return [r for r in rows if 0 <= now - stamp(r) <= days * DAY]


@dataclass(frozen=True)
class Inputs:
    """What the check reads. `meaningful` is the sids of the ledgers in the window that fold
    meaningful; `outside` is asked only when a cause is needed."""

    now: float
    days: int
    current: str
    ends: Sequence[Mapping[str, Any]]
    runs: Sequence[Mapping[str, Any]]
    write_times: Sequence[float]
    meaningful: Sequence[str]
    roots_exist: bool
    outside: Callable[[], bool]


def tally(inp: Inputs) -> Tally:
    window = in_window(inp.ends, inp.now, inp.days)
    active = {str(r.get("sid")) for r in window if r.get("reason") != "not meaningful"}
    active |= set(inp.meaningful)
    active.discard(inp.current)
    return Tally(
        len(active),
        sum(1 for r in in_window(inp.runs, inp.now, inp.days) if r.get("status") == "ok"),
        sum(1 for r in window if r.get("decision") == "stubbed"),
        sum(1 for t in inp.write_times if 0 <= inp.now - t <= inp.days * DAY),
    )


def cause(inp: Inputs) -> str:
    window = in_window(inp.ends, inp.now, inp.days)
    if not inp.roots_exist:
        return CAUSE_NO_ROOT
    if inp.outside():
        return CAUSE_OUTSIDE
    if window and all(r.get("decision") == "skipped" for r in window):
        top = Counter(str(r.get("reason")) for r in window).most_common(1)[0][0]
        return f"every session end skipped ({top})"
    if not window:
        return CAUSE_NO_END
    failed = any(r.get("decision") == "failed" for r in window)
    failed = failed or any(
        r.get("status") == "failed" for r in in_window(inp.runs, inp.now, inp.days)
    )
    return CAUSE_FAILED if failed else CAUSE_NO_CARD


def silence(inp: Inputs, min_sessions: int) -> Finding | None:
    found = tally(inp)
    if min_sessions <= 0 or found.sessions < min_sessions or found.output:
        return None
    return Finding(inp.days, found.sessions, cause(inp))


def notice(finding: Finding) -> str:
    return (
        f"Juno: no memory written in {finding.days} days across {finding.sessions} sessions "
        f"({finding.cause}); see juno doctor"
    )
