"""One index sync per process after a vault write (#71).

`gate.commit` notes each write; `flush` brings `index.sqlite3` up to date once, and only when the
index already exists (`juno search` builds it the first time). A busy lock, a broken database or a
missing vault never fails the write that caused the sync: the next search syncs anyway."""

import atexit
import os
import sqlite3

from juno import config
from juno.adapters import index, store

LOCK_SECONDS = 1.0  # a search holding the lock syncs anyway; never stall the write
pending: dict[str, config.Config] = {}
registered = False


def note(cfg: config.Config) -> None:
    global registered
    pending[index.db_path(cfg)] = cfg
    if not registered:
        atexit.register(flush)
        registered = True


def flush() -> int:
    """Sync each noted index once; the number synced."""
    done = 0
    while pending:
        db, cfg = pending.popitem()
        if not os.path.isfile(db) or cfg.env.get("JUNO_INDEX_SYNC") == "0":
            continue
        try:
            index.sync(cfg, LOCK_SECONDS)
            done += 1
        except TimeoutError, NotADirectoryError:
            continue
        except (sqlite3.Error, OSError) as exc:
            store.log_error(cfg, "index-sync", exc)
    return done
