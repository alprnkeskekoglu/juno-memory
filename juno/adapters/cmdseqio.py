"""`<state>/cmdseq.jsonl`: which 3-command flows each segment ran, as hashed shapes.

One row per segment (`sid`, `t`, `keys`), rows older than `WINDOW_DAYS` dropped on each write.
No command text is stored. A flow of this segment whose key another segment also ran within the
window is named in the card digest as a procedure candidate.
"""

import json
import os
import time
from collections.abc import Sequence

from juno import config
from juno.adapters import fs, store
from juno.core import cmdseq, commandmask
from juno.core.redact import redact

FILE = "cmdseq.jsonl"
WINDOW_DAYS = 30
HINTS = 3
CHARS = 120


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def rows(cfg: config.Config, now: float) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for line in (store.read_text(path(cfg)) or "").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and now - float(row.get("t") or 0) <= WINDOW_DAYS * 86400:
            out.append(row)
    return out


def record(
    cfg: config.Config, sid: str, keys: Sequence[str], now: float
) -> list[dict[str, object]]:
    """Merge `keys` into this segment's row (a later card reads only the newer part of the
    transcript) and return the other segments' rows, within the window."""
    found = rows(cfg, now)
    others = [r for r in found if r.get("sid") != sid]
    mine = {str(k) for r in found if r.get("sid") == sid for k in r.get("keys") or []}  # type: ignore[attr-defined]
    mine |= set(keys)
    kept = [*others, {"sid": sid, "t": round(now, 3), "keys": sorted(mine)}] if mine else others
    fs.ensure_private_dir(cfg.state)
    data = "".join(json.dumps(r, sort_keys=True) + "\n" for r in kept)
    fs.atomic_write(path(cfg), data.encode("utf-8"), 0o600)
    return others


def hint(cfg: config.Config, sid: str, commands: Sequence[cmdseq.Command]) -> str:
    """Record this segment's flows; name the ones other segments ran too."""
    found = cmdseq.flows(commands)
    others = record(cfg, sid, list(found), time.time())
    seen: dict[str, set[str]] = {}
    for row in others:
        for key in row.get("keys") or []:  # type: ignore[attr-defined]
            seen.setdefault(str(key), set()).add(str(row.get("sid")))
    lines: list[str] = []
    hinted: list[int] = []
    for key, starts in found.items():
        near = any(abs(starts[-1] - h) <= 2 for h in hinted)  # overlapping windows of one loop
        if key in seen and len(lines) < HINTS and not near:
            hinted.append(starts[-1])
            texts = (commandmask.shown(c)[:CHARS] for c in cmdseq.span(commands, starts[-1]))
            flow = " ; ".join("$ " + c for c in texts)
            lines.append(f"- {flow} (also in {len(seen[key])} other sessions)")
    if not lines:
        return ""
    return redact(
        f"Repeated flows (the same command sequence ran in other sessions within {WINDOW_DAYS} "
        "days; a strong procedure candidate when it worked here):\n" + "\n".join(lines)
    )
