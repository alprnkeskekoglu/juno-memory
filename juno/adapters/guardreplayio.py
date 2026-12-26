"""Replay a guard over the stored transcripts and judge the result (#128). Reads only."""

import os
import time
from collections.abc import Sequence
from dataclasses import dataclass

from juno import config
from juno.adapters import guardio, patternrun, transcriptscan
from juno.core import guardrecord, guardreplay, guards
from juno.core.errors import MISSING, OTHER, Refused
from juno.core.guardreplay import FAILED, MISSED, SUCCEEDED

DAY = 86400


@dataclass
class Result:
    tally: guardreplay.Tally
    scan: transcriptscan.Scan
    days: int
    why: list[str]  # what is wrong with the numbers; empty when they are within the limits
    limits: str
    partial: str  # what a reading the time limit ended did not cover, "" for a complete one
    whole_days: int  # the last days that were read without a gap

    @property
    def counts(self) -> dict[str, int]:
        return self.tally.counts


def accept(
    cfg: config.Config, row: guards.Row, days: int | None = None, seconds: float | None = None
) -> Result:
    """Make a guard active after a replay within the limits; raises `Refused` with the numbers.
    The caller has checked that the user chose it.

    Fewer days than `[guards] replay_days` never hide a part of the history: the replay goes for
    all of them, and everything it read counts. `days` only says how much of it must have been read
    completely when the time limit ended the reading."""
    full = days_of(cfg, None)
    result = replay(cfg, row, max(days or full, full), seconds=seconds)
    failed, succeeded = result.counts[FAILED], result.counts[SUCCEEDED]
    why = list(result.why)
    if result.partial and result.whole_days < (days or result.days):
        why.append(result.partial)
        if result.whole_days:
            why.append(
                f"the last {result.whole_days} days were read completely: `juno guard accept "
                f"{row.name} --days {result.whole_days}` is enough with these"
            )
    if why:
        raise Refused(
            f"{row.name} stays a candidate: {'; '.join(why)} (matched and failed {failed}, "
            f"matched and succeeded {succeeded}; {result.limits})",
            OTHER,
        )
    read = result.whole_days if result.partial else result.days
    guardio.activate(cfg, row, {"failed": failed, "succeeded": succeeded, "days": read})
    return result


def sample(cfg: config.Config, command: str) -> str:
    return guardreplay.sample(command, os.path.expanduser("~"), cfg.privacy_prefixes())


def days_of(cfg: config.Config, asked: int | None) -> int:
    return max(asked or cfg.get_int("guards", "replay_days"), 1)


def replay(
    cfg: config.Config,
    row: guards.Row,
    days: int | None = None,
    samples: bool = False,
    seconds: float | None = None,
    now: float | None = None,
) -> Result:
    days = days_of(cfg, days)
    now = time.time() if now is None else now
    since = now - days * DAY
    limit = cfg.get_int("guards", "replay_seconds") if seconds is None else seconds
    slow = 0

    def search(pattern: str, text: str) -> bool:
        nonlocal slow
        try:
            return patternrun.found(pattern, text)
        except patternrun.TooSlow:
            slow += 1
            return False

    scan = transcriptscan.Scan()
    home, prefixes = os.path.expanduser("~"), cfg.privacy_prefixes()
    active = guardrecord.active_times(guardio.load(cfg), row.name, guards.sha(row.pattern))
    tally = guardreplay.Tally(row, search, active, samples, home=home, prefixes=prefixes)
    for call in transcriptscan.calls(cfg, scan, since, limit):
        tally.add(call)
    least = cfg.get_int("guards", "min_failed")
    share = cfg.get_float("guards", "max_succeeded_share")
    why = guardreplay.verdict(tally.counts, least, share)
    if slow:
        why.append(f"its patterns took too long on {slow} commands or outputs")
    partial = (
        f"only {scan.read} of {scan.files} transcripts were read in {limit:g} s, newest first"
        if scan.partial
        else ""
    )
    limits = f"limits: {least} failed, {share * 100:g}% succeeded"
    return Result(tally, scan, days, why, limits, partial, min(scan.whole_days(now), days))


@dataclass
class Measured:
    before: guardreplay.Window
    after: guardreplay.Window | None  # None: the guard was never active
    scan: transcriptscan.Scan
    notes: list[str]


def measure(cfg: config.Config, row: guards.Row, days: int, now: float | None = None) -> Measured:
    """Failures with the pitfall's error in the `days` before the guard became active and the
    `days` after it (#119)."""
    now = time.time() if now is None else now
    test = guardreplay.error_test(row, patternrun.quietly)
    if test is None:
        raise Refused(f"{row.name} names no error to count: give it an `error:` pattern", MISSING)
    record = row.record
    stamp = record.get("t")
    matches = record.get("sha") == guards.sha(row.pattern)
    began = float(stamp) if matches and isinstance(stamp, (int, float)) else None
    at = now if began is None else began
    before = guardreplay.Window(at - days * DAY, at)
    after = None if began is None else guardreplay.Window(at, min(at + days * DAY, now))
    notes: list[str] = []
    if after is None:
        notes.append("the guard was never active: only the last days are counted")
    elif now < at + days * DAY:
        notes.append(f"the time after is incomplete: {(now - at) / DAY:.1f} of {days} days")
    spans = guardrecord.windows(record)
    if any(a < before.end and (b is None or b > before.start) for a, b in spans if a != began):
        notes.append("a guard of this pitfall was also active in part of the time before")
    if after and any(b is not None and b < after.end for a, b in spans if a == began):
        notes.append("the guard was turned off in the time after")
    scan = transcriptscan.Scan()
    limit = cfg.get_int("guards", "replay_seconds")
    for call in transcriptscan.calls(cfg, scan, before.start, limit):
        for window in filter(None, (before, after)):
            window.add(call, test)
    if scan.partial:
        notes.append(
            f"PARTIAL: only {scan.read} of {scan.files} transcripts were read in {limit:g} s, "
            "newest first: the time before is too low"
        )
    return Measured(before, after, scan, notes)


def measured_lines(found: Measured, row: guards.Row, days: int) -> list[str]:
    def cells(window: guardreplay.Window | None) -> Sequence[str]:
        if window is None:
            return ("-",) * 5
        rate = f"{1000 * window.failures / window.calls:.1f}" if window.calls else "-"
        return (
            str(window.failures),
            str(len(window.hit_sessions)),
            str(window.calls),
            str(len(window.sessions)),
            rate,
        )

    labels = (
        "failures with its error",
        "sessions with one",
        "Bash calls",
        "sessions",
        "failures per 1000 calls",
    )
    out = [f"{row.name}: {days} days before and after the guard became active"]
    out.append(f"{'':<24} {'before':>8} {'after':>8}")
    for label, old, new in zip(labels, cells(found.before), cells(found.after), strict=True):
        out.append(f"{label:<24} {old:>8} {new:>8}")
    denied, resent, passed = (row.record.get(k) or 0 for k in ("denied", "resent", "passed"))
    out.append(
        f"denied since it became active: {denied}, sent again: {resent}, "
        f"ran after {guards.DENIALS} denials: {passed}"
    )
    out.append(f"skipped lines: {found.scan.reader.skipped}")
    return out + [f"note: {note}" for note in found.notes]


def lines(result: Result, name: str, samples: bool, full: int = 0) -> list[str]:
    """`full`: the days `juno guard accept` judges by, when these are fewer."""
    tally, reader = result.tally, result.scan.reader
    out = [
        f"{name}: {tally.calls} Bash calls in {len(tally.sessions)} sessions of the last "
        f"{result.days} days"
        + (f"; {tally.left_out} calls while it was active left out" if tally.left_out else "")
    ]
    if result.scan.partial:
        out.append(
            f"PARTIAL: the time limit ended the reading after {result.scan.read} of "
            f"{result.scan.files} transcripts, newest first"
        )
    hidden = f" ({tally.hidden} of them hid the exit code)" if tally.hidden else ""
    missed = str(tally.counts[MISSED]) if tally.knows_error else "- (the pitfall names no error)"
    out += [
        f"matched and failed      {tally.counts[FAILED]}{hidden}",
        f"matched and succeeded   {tally.counts[SUCCEEDED]}",
        f"same error, not matched {missed}",
        f"matched in subagents    {tally.agents}",
        f"skipped lines           {reader.skipped}"
        + (
            f" ({reader.broken} broken, {reader.unknown} unknown, {reader.long} too long)"
            if reader.skipped
            else ""
        ),
    ]
    if result.scan.unreadable:
        out.append(f"unreadable transcripts  {result.scan.unreadable}")
    if samples:
        for group, label in (
            (FAILED, "matched and failed"),
            (SUCCEEDED, "matched and succeeded"),
            (MISSED, "same error, not matched"),
        ):
            kept = tally.samples.get(group)
            if kept:
                out += [f"{label}, for example:", *(f"  $ {text}" for text in kept)]
    elif any(tally.counts.values()):
        out.append("(--samples shows up to five redacted commands of each group)")
    why = [*result.why, *([result.partial] if result.partial else [])]
    if not why and result.days < full:
        why = [f"`juno guard accept` judges the last {full} days, not {result.days}"]
    if tally.row.status == guards.ACTIVE:
        judged = "; ".join(why) or "within the limits"
        out.append(f"result: it is active; without its active time: {judged} ({result.limits})")
    elif why:
        out.append(f"result: stays candidate: {'; '.join(why)} ({result.limits})")
    else:
        out.append(f"result: may become active ({result.limits})")
    return out
