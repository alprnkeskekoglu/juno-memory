import datetime
import time
from typing import Any

from juno import config
from juno.adapters import (
    cardjob,
    checks,
    healthcache,
    ledgerio,
    noticeack,
    refusallog,
    writelog,
)
from juno.core import health, isoweek, sessionkey

NOTIFIED_FILE = "health-notified"


def meaningful_sids(cfg: config.Config, now: float, days: int, current: str) -> list[str]:
    """Meaningful segments of the window. One that may still be open (no `end` since its last
    start, quiet for less than `stub_open_seconds`) owes no card yet and does not count; it
    counts again once it is that quiet."""
    found: list[str] = []
    for sid in ledgerio.ledger_ids(cfg):
        if sid == current or sid.startswith(checks.JOB_PREFIX):
            continue
        stamp = ledgerio.mtime(cfg, sid)
        if now - stamp > days * health.DAY:
            continue
        seg = ledgerio.fold(cfg, sid)
        if seg.meaningful and not ledgerio.maybe_live(cfg, seg, stamp, now):
            found.append(sid)
    return found


NOT_OUTPUT_ACTORS = frozenset({"auto", "job:stale-weekly"})


def write_times(cfg: config.Config) -> list[float]:
    """Writes that show the memory pipeline is alive: automatic settling and the stale fixer
    write without any session's work, so they never count."""
    return [
        health.stamp(r)
        for r in writelog.read(cfg)
        if str(r.get("actor") or "") not in NOT_OUTPUT_ACTORS
    ]


def inputs(cfg: config.Config, current: str = "", now: float | None = None) -> health.Inputs:
    now = time.time() if now is None else now
    days = healthcache.window_days(cfg)
    current = sessionkey.key(current) or current
    return health.Inputs(
        now=now,
        days=days,
        current=current,
        ends=cardjob.read_decisions(cfg),
        runs=cardjob.read_runs(cfg),
        write_times=write_times(cfg),
        meaningful=meaningful_sids(cfg, now, days, current),
    )


def silence(
    cfg: config.Config, current: str = "", now: float | None = None
) -> health.Finding | None:
    if healthcache.min_sessions(cfg) <= 0:
        return None
    return health.silence(inputs(cfg, current, now), healthcache.min_sessions(cfg))


def cached(
    cfg: config.Config, current: str = "", now: float | None = None
) -> health.Finding | None:
    """The silence finding, recomputed at most every six hours."""
    if healthcache.min_sessions(cfg) <= 0:
        return None
    now = time.time() if now is None else now
    fresh, found = healthcache.read(cfg, now)
    if fresh:
        return found
    found = silence(cfg, current, now)
    healthcache.write(cfg, now, found)
    return found


def notice(cfg: config.Config, current: str, now: float | None = None) -> noticeack.Notice | None:
    """The context line, once per cause per ISO week, until it is confirmed (`noticeack`)."""
    now = time.time() if now is None else now
    found = cached(cfg, current, now)
    if found is None:
        return None
    token = f"{found.cause}:{isoweek.week_label(datetime.date.fromtimestamp(now))}"
    if noticeack.confirmed(cfg, NOTIFIED_FILE) == token:
        return None
    return noticeack.Notice(NOTIFIED_FILE, token, health.notice(found))


def refusal_rows(cfg: config.Config, now: float, days: int = 7) -> list[dict[str, Any]]:
    """The refusals of the window, without another vault's and those from before a migration."""
    ours = refusallog.ours(cfg)
    return [
        r
        for r in refusallog.read(cfg)
        if 0 <= now - health.stamp(r) <= days * health.DAY and ours(r)
    ]
