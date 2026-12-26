"""State files of `juno selftest`, in the state dir (mode 0600, atomic): `selftest.json`, the
questions (locked), and `selftest-last.json`, the ranks of the last run (rewritten whole)."""

import contextlib
import json
import os
from collections.abc import Iterator
from typing import Any

from juno import config
from juno.adapters import fs, glossaryio, index, indexquery
from juno.core import search as search_core
from juno.core import selftest as core

STATE_FILE = "selftest.json"
LAST_FILE = "selftest-last.json"
LOCK_FILE = "selftest.lock"
LOCK_SECONDS = 5.0


def state_path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, STATE_FILE)


def load(cfg: config.Config) -> dict[str, Any]:
    try:
        data = json.loads((fs.read_bytes(state_path(cfg)) or b"{}").decode("utf-8", "replace"))
    except ValueError:
        data = {}
    rows = data.get("questions") if isinstance(data, dict) else None
    good = [r for r in rows or [] if isinstance(r, dict) and isinstance(r.get("id"), str)]
    nxt = data.get("next") if isinstance(data, dict) else None
    return {"next": nxt if isinstance(nxt, int) else len(good) + 1, "questions": good}


def save(cfg: config.Config, state: dict[str, Any]) -> None:
    fs.ensure_private_dir(cfg.state)
    text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fs.atomic_write(state_path(cfg), text.encode(), 0o600)


def load_last(cfg: config.Config) -> dict[str, Any] | None:
    """The stored last run; None when there is none, {} when it cannot be read."""
    try:
        raw = fs.read_bytes(os.path.join(cfg.state, LAST_FILE))
        data = None if raw is None else json.loads(raw.decode("utf-8", "replace"))
    except OSError, ValueError:
        return {}
    if raw is None:
        return None
    return data if isinstance(data, dict) else {}


def save_last(cfg: config.Config, data: dict[str, Any]) -> None:
    fs.ensure_private_dir(cfg.state)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fs.atomic_write(os.path.join(cfg.state, LAST_FILE), text.encode(), 0o600)


@contextlib.contextmanager
def locked(cfg: config.Config) -> Iterator[None]:
    fs.ensure_private_dir(cfg.state)
    with fs.locked(os.path.join(cfg.state, LOCK_FILE), LOCK_SECONDS):
        yield


def vault_file(cfg: config.Config, rel: str) -> None:
    """Raise Invalid unless `rel` is a regular file in the vault with no symlink on the way."""
    path = os.path.abspath(cfg.vault)
    for part in rel.split("/"):
        path = os.path.join(path, part)
        if os.path.islink(path):
            raise core.Invalid("--expect goes through a symlink")
    if not os.path.isfile(path):
        raise core.Invalid(f"--expect: no such file in the vault: {rel}")


def gone_files(cfg: config.Config, paths: list[str]) -> list[str]:
    """The expected files a question can no longer find: deleted, or now behind a symlink."""
    gone = []
    for rel in paths:
        try:
            vault_file(cfg, rel)
        except core.Invalid:
            gone.append(rel)
    return gone


def search(
    cfg: config.Config, db: str, query: str, limit: int, corr: dict[str, list[str]] | None = None
) -> list[dict[str, Any]]:
    """The retrieval `juno search <query> --limit K` runs, with no filters.

    Keep the arguments in step with juno/cmd/search.py, including the Turkish stem fallback, the
    glossary's English wording and the user glossary's synonym wording, merged the same way.
    """
    preset = cfg.get_str("language", "preset")
    common: dict[str, Any] = {
        "repo": None,
        "ticket": None,
        "limit": limit,
        "spread": True,
        "archive": False,
        "preset": preset,
        "ticket_files": bool(cfg.get_list("jira", "prefixes")),
        "keys_weight": cfg.get_float("keys", "weight"),
        "since": None,
        "until": None,
    }
    hits = indexquery.search(
        db,
        query,
        corrections={} if corr is None else corr,
        stems={},
        unmatched=[],
        **common,
    )
    per_query = [hits]
    extra = indexquery.glossary_wording(query, preset, {})
    if extra and extra != query:
        per_query.append(indexquery.search(db, extra, **common))
    more = indexquery.synonym_wording(query, preset, glossaryio.load(cfg), {}, extra)
    if more and more != query:
        per_query.append(indexquery.search(db, more, any_term=True, **common))
    return hits if len(per_query) == 1 else search_core.merge(per_query, limit)


def synced_db(cfg: config.Config) -> str:
    return index.sync(cfg)[0]
