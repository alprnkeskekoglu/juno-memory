import contextlib
import json
import os
from typing import Any

from juno import config
from juno.adapters import fs, ledgerio, store
from juno.core import privacy
from juno.core.errors import OTHER, PRIVACY

FILE = "refusals.jsonl"
MAX_BYTES = 256 * 1024


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


REASON_CHARS = 80


def reason(cfg: config.Config, code: str, error: BaseException) -> str:
    """The head of the refusal message, or "" for a privacy refusal or one the privacy scan
    flags: the message can quote the refused text."""
    if code == PRIVACY:
        return ""
    text = " ".join(str(error).split())
    # the whole message, so an id cut in half at 80 characters is still caught; no acks: an
    # acknowledged value may go to the vault, not into this log
    return "" if privacy.scan(text, cfg.privacy_prefixes()) else text[:REASON_CHARS]


def record(cfg: config.Config, verb: str, error: BaseException) -> None:
    """One row per refused write: when, which session, which verb, the typed code and kind, and
    the first 80 characters of the message when the privacy scan passes it (#68)."""
    code = getattr(error, "code", OTHER)
    row: dict[str, Any] = {
        "t": ledgerio.stamp(),
        "sid": cfg.env.get("CLAUDE_CODE_SESSION_ID", ""),
        "verb": verb,
        "code": code,
    }
    kind = getattr(error, "kind", None)
    if kind:
        row["kind"] = kind
    with contextlib.suppress(Exception):
        text = reason(cfg, code, error)
        if text:
            row["reason"] = text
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
