"""Repos found by their git main worktree instead of a `[repos] roots` entry: name -> path."""

import json
import os
import time

from juno import config
from juno.adapters import fs, store

FILE = "repos.json"
REFRESH_SECONDS = 86400


def file_path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def read(cfg: config.Config) -> dict[str, dict[str, object]]:
    """Name -> {path, seen}; an unreadable or malformed file is an empty record."""
    try:
        data = json.loads(store.read_text(file_path(cfg)) or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        k: v
        for k, v in data.items()
        if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("path"), str)
    }


def path_of(cfg: config.Config, name: str) -> str | None:
    row = read(cfg).get(name)
    return str(row["path"]) if row else None


def record(cfg: config.Config, name: str, path: str, now: float | None = None) -> None:
    """Remember `name` -> `path`; rewritten only when the path changed or the stamp is a day old."""
    now = time.time() if now is None else now
    rows = read(cfg)
    row = rows.get(name)
    seen = row.get("seen") if row else None
    if (
        row
        and row["path"] == path
        and isinstance(seen, int | float)
        and now - seen < REFRESH_SECONDS
    ):
        return
    rows[name] = {"path": path, "seen": int(now)}
    try:
        fs.ensure_private_dir(cfg.state)
        fs.atomic_write(file_path(cfg), (json.dumps(rows, sort_keys=True) + "\n").encode(), 0o600)
    except OSError:
        pass
