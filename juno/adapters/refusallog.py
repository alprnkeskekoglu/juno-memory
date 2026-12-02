import contextlib
import json
import os
from typing import Any

from juno import config
from juno.adapters import fs, ledgerio, store

FILE = "refusals.jsonl"
MAX_BYTES = 256 * 1024


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def record(cfg: config.Config, verb: str, error: BaseException) -> None:
    """One row per refused write: when, which session, which verb, and the typed code. No message,
    argument or text is stored."""
    row: dict[str, Any] = {
        "t": ledgerio.stamp(),
        "sid": cfg.env.get("CLAUDE_CODE_SESSION_ID", ""),
        "verb": verb,
        "code": getattr(error, "code", "other"),
    }
    kind = getattr(error, "kind", None)
    if kind:
        row["kind"] = kind
    with contextlib.suppress(OSError):
        fs.append_log(path(cfg), json.dumps(row, ensure_ascii=False, sort_keys=True), MAX_BYTES)


def read(cfg: config.Config) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in (path(cfg) + ".1", path(cfg)):
        for line in store.read_text(name).splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("t"), (int, float)):
                rows.append(row)
    return rows
