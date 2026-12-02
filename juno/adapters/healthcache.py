"""The 6-hour cache of the silence finding; light enough for every hook that updates the status."""

import json
import os
import time
from typing import Any

from juno import config
from juno.adapters import fs, store
from juno.core import health

HEALTH_FILE = "health.json"
CACHE_SECONDS = 6 * 3600


def window_days(cfg: config.Config) -> int:
    return max(
        1, min(cfg.get_int("thresholds", "silent_days"), cfg.get_int("retention", "ledger_days"))
    )


def min_sessions(cfg: config.Config) -> int:
    return cfg.get_int("thresholds", "silent_sessions")


def read(cfg: config.Config, now: float) -> tuple[bool, health.Finding | None]:
    """(fresh, finding): fresh is False when the cache is missing, old or for other thresholds."""
    data = store.read_json_dict(os.path.join(cfg.state, HEALTH_FILE))
    stamp = data.get("t")
    if not isinstance(stamp, (int, float)) or not 0 <= now - stamp < CACHE_SECONDS:
        return False, None
    if data.get("key") != [window_days(cfg), min_sessions(cfg)]:
        return False, None
    row = data.get("finding")
    if not isinstance(row, dict):
        return True, None
    days, sessions, cause = row.get("days"), row.get("sessions"), row.get("cause")
    if isinstance(days, int) and isinstance(sessions, int) and isinstance(cause, str):
        return True, health.Finding(days, sessions, cause)
    return False, None


def write(cfg: config.Config, now: float, found: health.Finding | None) -> None:
    data: dict[str, Any] = {"t": now, "key": [window_days(cfg), min_sessions(cfg)]}
    data["finding"] = (
        {"days": found.days, "sessions": found.sessions, "cause": found.cause} if found else None
    )
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(os.path.join(cfg.state, HEALTH_FILE), (json.dumps(data) + "\n").encode(), 0o600)


def status_field(cfg: config.Config) -> dict[str, Any] | None:
    """The cached finding for the status record; never computes."""
    if min_sessions(cfg) <= 0:
        return None
    fresh, found = read(cfg, time.time())
    return {"days": found.days, "cause": found.cause} if fresh and found else None
