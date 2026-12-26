"""Repos found by their git main worktree instead of a `[repos] roots` entry: name -> path."""

import contextlib
import json
import os
import time
from typing import Any

from juno import config
from juno.adapters import fs, store
from juno.core import jsonl

FILE = "repos.json"
PRUNED_FILE = "repos-pruned.jsonl"
PRUNED_BYTES = 64 * 1024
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


def save(cfg: config.Config, rows: dict[str, dict[str, object]]) -> None:
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(file_path(cfg), (json.dumps(rows, sort_keys=True) + "\n").encode(), 0o600)


def prune(cfg: config.Config, now: float | None = None) -> list[str]:
    """Drop the recorded repos whose folder is gone (a deleted scratch clone or worktree) and log
    each to `repos-pruned.jsonl`; the repo is recorded again the next time a session works in it."""
    rows = read(cfg)
    gone = sorted(n for n, row in rows.items() if not os.path.isdir(str(row["path"])))
    if not gone:
        return []
    stamp = int(time.time() if now is None else now)
    try:
        save(cfg, {n: row for n, row in rows.items() if n not in gone})
    except OSError:
        return []
    for name in gone:
        with contextlib.suppress(OSError):
            fs.append_log(
                os.path.join(cfg.state, PRUNED_FILE),
                json.dumps({"t": stamp, "name": name, "path": rows[name]["path"]}),
                PRUNED_BYTES,
            )
    return gone


def pruned(cfg: config.Config, since: float) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for line in jsonl.rows(store.read_text(os.path.join(cfg.state, PRUNED_FILE))):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("t"), int | float) and row["t"] >= since:
            found.append(row)
    return found
