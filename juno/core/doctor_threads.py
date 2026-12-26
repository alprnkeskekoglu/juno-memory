"""Doctor's thread lines kept out of doctor_vault (#70): closes by actor, the near-cap warning."""

from collections.abc import Mapping, Sequence
from typing import Any

Check = tuple[str, str, str]


def thread_closes(writes: Sequence[Mapping[str, Any]], now: float) -> tuple[int, int]:
    """(auto, user) `thread-close` writes of the last 7 days (#70); the caller drops undone ones."""
    recent = [
        w
        for w in writes
        if w.get("verb") == "thread-close"
        and isinstance(w.get("t"), (int, float))
        and 0 <= now - float(w["t"]) <= 7 * 86400
    ]
    auto = sum(1 for w in recent if w.get("actor"))
    return auto, len(recent) - auto


def near_cap(open_lines: int, cap: int) -> list[Check]:
    """A WARN from 90% of the cap up to the cap itself (over it, the caller warns already)."""
    if not cap * 9 // 10 <= open_lines <= cap:
        return []
    return [
        (
            "WARN",
            "threads",
            f"threads.md has {open_lines} open threads, near its cap of {cap}; "
            "close settled ones so new threads are still recorded",
        )
    ]


def refused(count: int, open_lines: int, cap: int, held: int, days: int) -> Check:
    """`thread add` refusals of the last `days` days for the file cap: a warning only while the
    file is at its cap now (#123), else a line about the past that asks for nothing."""
    if open_lines < cap:
        return (
            "INFO",
            "threads",
            f"{count} new threads were refused in the last {days} days while threads.md was at "
            f"its cap; {open_lines} open lines now (cap {cap})",
        )
    waiting = f", {held} held until a slot frees" if held else ""
    return (
        "WARN",
        "threads",
        f"threads.md is full; {count} threads were refused in the last {days} days{waiting}; "
        'close a settled one: juno thread close --line <n> --was "<words of the line>" '
        '--evidence "<your words>"',
    )
