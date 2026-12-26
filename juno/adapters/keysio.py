import json
import os
import time
from collections.abc import Iterable
from typing import Any

from juno import config
from juno.adapters import fs

FILE = "keys.jsonl"


def keys_path(state: str) -> str:
    return os.path.join(state, FILE)


def signature(path: str) -> str:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return "none"
    return f"{st.st_size}:{st.st_mtime_ns}"


def load_rows(path: str) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except FileNotFoundError:
        return found
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(row, dict)
            and isinstance(row.get("h"), str)
            and isinstance(row.get("facts"), list)
        ):
            row["facts"] = [f for f in row["facts"] if isinstance(f, str)]
            if "said" in row:
                row["said"] = said_of(row["said"])
            found[row["h"]] = row
    return found


def said_of(value: object) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        return {}
    return {
        lang: [k for k in keys if isinstance(k, str)]
        for lang, keys in value.items()
        if isinstance(keys, list)
    }


def said_counts(cfg: config.Config) -> bool:
    """Whether keys in another language are searched: only once the user gave the keys a weight.
    They are short and many notes share them; recall matches on the facts without one."""
    return ("keys", "weight") in cfg.explicit and cfg.get_float("keys", "weight") > 0


def load(path: str, said: bool = False) -> dict[str, list[str]]:
    """What the index holds per passage: its facts and, with `said` (`said_counts`), their keys in
    other languages."""
    return {
        h: row["facts"] + [k for keys in row.get("said", {}).values() for k in keys if said]
        for h, row in load_rows(path).items()
    }


def row(
    h: str,
    rel: str,
    facts: list[str],
    by: str,
    model: str,
    why: str = "",
    dropped: int = 0,
    retried: bool = False,
    said: dict[str, list[str]] | None = None,
    spoken: str = "",
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "h": h,
        "rel": rel,
        "facts": facts,
        "by": by,
        "model": model,
        "t": int(time.time()),
    }
    if not facts:
        out["why"] = why or "none"
    if dropped:
        out["dropped"] = dropped
    if retried:
        out["retried"] = True
    if said:
        out["said"] = said
    if spoken:
        out["spoken"] = spoken
    return out


def append(state: str, rows: Iterable[dict[str, Any]]) -> None:
    data = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)
    if not data:
        return
    fs.ensure_private_dir(state)
    blob = data.encode("utf-8")
    fd = os.open(keys_path(state), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        if os.write(fd, blob) != len(blob):
            raise OSError("short write to keys.jsonl")
    finally:
        os.close(fd)
