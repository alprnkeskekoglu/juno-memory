"""Per-session counts for the arms that withhold injected items (`core/effectmetrics`, #127),
taken from the ledger and the fire log while both still exist (`armseg`). Counts only."""

import json
from collections import Counter
from typing import Any

from juno import config
from juno.adapters import armsio, firesio, fs, itemgate, ledgerio, store
from juno.core import effectmetrics, sessionkey

INTERRUPTED = "interrupt"  # the user stopped the call: it neither worked nor failed
Fired = dict[str, tuple[set[str], set[str]]]  # session key -> names (shown, withheld)
CACHE: dict[str, tuple[object, Fired]] = {}


def measures(cfg: config.Config, name: str) -> bool:
    """The arm withholds items, or registered one of the metrics (an A/A run gates nothing)."""
    data = armsio.read_arm(armsio.arm_path(cfg, name)) or {}
    metric = (data.get("prereg") or {}).get("metric")
    code = metric.get("code") if isinstance(metric, dict) else None
    return armsio.feature_of(cfg, name) in itemgate.HELD or code in effectmetrics.CODES


def fired(cfg: config.Config) -> Fired:
    path = firesio.path(cfg)
    stamp = store.file_sig(path)
    cached = CACHE.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    found: Fired = {}
    for row in firesio.every_row(cfg):
        sid = sessionkey.key(row.get("sid"))
        if sid and row["name"].startswith(tuple(itemgate.HELD.values())):
            found.setdefault(sid, (set(), set()))[bool(row.get("withheld"))].add(row["name"])
    CACHE[path] = (stamp, found)
    return found


def counters(cfg: config.Config, sid: str, name: str) -> dict[str, Any]:
    """`whole`: the session began while the arm ran, so all of it is on one side."""
    path = ledgerio.ledger_path(cfg, sid)
    calls = chars = 0
    recalled: set[str] = set()
    failures: Counter[tuple[str, str]] = Counter()
    for line in ((fs.read_bytes(path) if path else None) or b"").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        kind = rec.get("ev") if isinstance(rec, dict) else None
        if kind == "tool":
            calls += 1
        elif kind == "fail" and rec.get("class") != INTERRUPTED:
            calls += 1
            failures[(str(rec.get("tool")), str(rec.get("class")))] += 1
        elif kind == "inject":
            chars += int(rec.get("chars") or 0)
        elif kind == "recall":
            recalled.update(str(k) for k in rec.get("kinds") or [])
    feature = armsio.feature_of(cfg, name)
    prefix = itemgate.HELD.get(feature, "")
    shown, withheld = fired(cfg).get(sid, (set(), set()))
    began = ledgerio.first_start(cfg, sid) or {}
    return {
        "whole": name in (began.get("arms") or {}),
        "calls": calls,
        "fails": failures.total(),
        "repeats": failures.total() - len(failures),
        "chars": chars,
        "recalled": feature in recalled,
        "shown": sum(n.startswith(prefix) for n in shown),
        "withheld": sum(n.startswith(prefix) for n in withheld),
    }
