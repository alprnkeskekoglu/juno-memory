"""Doctor checks that say whether the write pipeline is alive: liveness, refusals, repo roots."""

import time
from collections import Counter

from juno import config
from juno.adapters import healthcache, healthio, ledgerio, repos, rootshint, writelog
from juno.core import health
from juno.core.doctor_vault import Check
from juno.core.ledger import SIGNALS

WEEK = 7


def repo_root_checks(cfg: config.Config) -> list[Check]:
    roots = cfg.repo_roots()
    disc = repos.discover(cfg)
    if disc.outside:
        shown = ", ".join(rootshint.tilde(cfg, t) for t in disc.outside[:3])
        fix = f"set `{rootshint.roots_line(cfg, disc)}`" if disc.proposals else "no root to suggest"
        if rootshint.covers(disc):
            fix += f" (it also covers {rootshint.covers(disc)} other git folders)"
        note = rootshint.home_note(disc)
        if note:
            fix += "; " + note
        return [
            (
                "WARN",
                "repos",
                f"{len(disc.outside)} recent session folders are git repos outside every "
                f"[repos] roots entry ({shown}), so they get no repo profile or repo evidence; "
                + fix,
            )
        ]
    if not roots:
        listed = ", ".join(rootshint.tilde(cfg, r) for r in cfg.configured_roots()) or "none"
        return [
            (
                "WARN",
                "repos",
                f"none of the configured [repos] roots exists ({listed}), so no repo is ever "
                "detected; set `[repos] roots = [...]` to the folders that hold your repos",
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
