"""Doctor checks on whether the write pipeline is alive: liveness, refusals, auto-detected repos."""

import os
import time
from collections import Counter

from juno import config
from juno.adapters import healthcache, healthio, knownrepos, ledgerio, writelog
from juno.core import health
from juno.core.doctor_vault import Check
from juno.core.ledger import SIGNALS

WEEK = 7


def repo_root_checks(cfg: config.Config) -> list[Check]:
    """Repos found by their git main worktree need no `[repos] roots`; warn on a recorded repo
    whose folder is gone or has become unusable."""
    known = knownrepos.read(cfg)
    gone = sorted(n for n, row in known.items() if not os.path.isdir(str(row["path"])))
    if gone:
        return [
            (
                "WARN",
                "repos",
                f"{len(gone)} auto-detected repos no longer exist on disk ({', '.join(gone[:3])}); "
                f"delete their entries in {knownrepos.file_path(cfg)} or restore the folders",
            )
        ]
    if known:
        names = sorted(known)
        more = f", +{len(names) - 3} more" if len(names) > 3 else ""
        return [
            (
                "INFO",
                "repos",
                f"{len(names)} repos found by their git folder, no [repos] roots needed "
                f"({', '.join(names[:3])}{more})",
            )
        ]
    return []


def pipeline_checks(cfg: config.Config, now: float | None = None) -> list[Check]:
    now = time.time() if now is None else now
    if healthcache.min_sessions(cfg) <= 0:
        return [("INFO", "pipeline", "liveness check is off ([thresholds] silent_sessions = 0)")]
    inp = healthio.inputs(cfg, "", now)
    found = health.tally(inp)
    refusals = len(healthio.refusal_rows(cfg, now, inp.days))
    counts = (
        f"{found.sessions} sessions, {found.runs} card runs, {found.stubs} stubs, "
        f"{found.writes} writes, {refusals} refusals"
    )
    finding = health.silence(inp, healthcache.min_sessions(cfg))
    if finding is None:
        return [("PASS", "pipeline", f"{inp.days} days: {counts}")]
    return [
        (
            "WARN",
            "pipeline",
            f"{inp.days} days: no memory written across {finding.sessions} sessions "
            f"({finding.cause}); {counts}; {finding.hint}",
        )
    ]


def refusal_checks(cfg: config.Config, now: float | None = None) -> list[Check]:
    now = time.time() if now is None else now
    rows = healthio.refusal_rows(cfg, now, WEEK)
    writes = sum(
        1
        for r in writelog.read(cfg)
        if 0 <= now - health.stamp(r) <= WEEK * health.DAY and r.get("verb") != "undo"
    )
    by_code = Counter(str(r.get("code")) for r in rows)
    split = ", ".join(f"{code} {n}" for code, n in by_code.most_common())
    text = (
        f"{WEEK} days: {len(rows)} refused"
        + (f" ({split})" if split else "")
        + f"; {writes} writes"
    )
    hot = len(rows) >= cfg.get_int("thresholds", "refusal_warn_7d") and len(rows) > writes
    return [("WARN" if hot else "INFO", "refusals", text)]


def signal_checks(cfg: config.Config) -> list[Check]:
    """Segments that only a cheap signal (not work) would turn meaningful, per signal."""
    found: Counter[str] = Counter()
    for sid in ledgerio.ledger_ids(cfg):
        seg = ledgerio.fold(cfg, sid)
        if not seg.worked:
            found.update(seg.signals_seen())
    if not found:
        return []
    on = ledgerio.rules_from(cfg).signals
    shown = ", ".join(
        f"{name} {found[name]}" + ("" if name in on else " (off)")
        for name in SIGNALS
        if found[name]
    )
    return [
        (
            "INFO",
            "signals",
            f"kept ledgers: segments without enough work that a cheap signal would make "
            f"meaningful: {shown}",
        )
    ]
