import contextlib
import hashlib
import json
import os
from collections.abc import Callable
from typing import Any

from juno import config
from juno.adapters import fs, ledgerio, store, vault
from juno.core import jsonl, privacy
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


def vault_tag(cfg: config.Config) -> str:
    """The vault a row is about, without its path: one state dir can serve another vault later."""
    return hashlib.sha256(os.path.realpath(cfg.vault).encode("utf-8")).hexdigest()[:8]


def ours(cfg: config.Config) -> Callable[[dict[str, Any]], bool]:
    """Whether a row was refused by this vault at its present schema (#123). A row from before
    the two fields existed counts: nothing says it was another vault's."""
    tag, schema = vault_tag(cfg), vault.schema_version(cfg.vault)

    def test(row: dict[str, Any]) -> bool:
        at = row.get("schema")
        older = isinstance(at, int) and schema is not None and at < schema
        return row.get("vault", tag) == tag and not older

    return test


def record(cfg: config.Config, verb: str, error: BaseException) -> None:
    """One row per refused write: when, which session, which verb, the typed code and kind, the
    vault and its schema, and the first 80 characters of the message when the privacy scan
    passes it (#68)."""
    code = getattr(error, "code", OTHER)
    row: dict[str, Any] = {
        "t": ledgerio.stamp(),
        "sid": cfg.env.get("CLAUDE_CODE_SESSION_ID", ""),
        "verb": verb,
        "code": code,
        "vault": vault_tag(cfg),
    }
    with contextlib.suppress(OSError):
        schema = vault.schema_version(cfg.vault)
        if schema is not None:
            row["schema"] = schema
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
        for line in jsonl.rows(store.read_text(name)):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("t"), (int, float)):
                rows.append(row)
    return rows
