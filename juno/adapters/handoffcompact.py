"""Move the oldest cards of a handoff file over `MAX_CARDS` to `archive/handoffs/<YYYY-MM>.md`.

`juno compact` runs it over every handoff file; a card writer (the session-end job, a stub,
`juno card`) runs it on the files it just wrote (#65). Every file changes through `gate.commit`:
the first write's id is the compaction's, the others link to it, so one `juno undo <id>` puts
the moved cards back and empties the archive section again."""

import os
from typing import Any

from juno import config
from juno.adapters import fs, gate, ledgerio, store
from juno.core import compact
from juno.core.errors import Refused
from juno.core.ledger import Segment

MAX_CARDS = 20
ARCHIVE = "archive/handoffs"
LOCK_SECONDS = 2.0


def new_result() -> dict[str, Any]:
    return {"moved": {}, "archived": {}, "private_fixed": [], "skipped": {}, "writes": []}


def vault_file(cfg: config.Config, rel: str) -> str:
    return os.path.join(cfg.vault, *rel.split("/"))


def safe(cfg: config.Config, rel: str) -> bool:
    return store.vault_file(cfg, rel) is not None


def over_limit(cfg: config.Config, rel: str) -> bool:
    return len(compact.split_blocks(store.read_text(vault_file(cfg, rel)))[1]) > MAX_CARDS


def compact_one(
    cfg: config.Config, seg: Segment, rel: str, result: dict[str, Any], engine: bool = False
) -> None:
    """Compact one handoff file; the caller holds the vault lock."""
    original = store.read_text(vault_file(cfg, rel))
    preamble, blocks = compact.split_blocks(original)
    if len(blocks) <= MAX_CARDS:
        return
    if preamble + "".join(b.text for b in blocks) != original:
        result["skipped"][rel] = "split would not reproduce the file"
        return
    found = compact.plan(preamble, blocks, MAX_CARDS, ledgerio.live_seg8s(cfg))
    if found is None:
        result["skipped"][rel] = "every card over the limit is an open segment's"
        return
    source = os.path.basename(rel)
    planned: dict[str, tuple[str, list[str]]] = {}
    for month, texts in found.moved.items():
        target = f"{ARCHIVE}/{month}.md"
        if not safe(cfg, target):
            result["skipped"][rel] = f"unsafe path: {target}"
            return
        text = compact.ensure_private(store.read_text(vault_file(cfg, target)), f"Archive {month}")
        fresh = compact.fresh_blocks(text, texts)
        if fresh:
            text = compact.append_section(text, source, fresh)
        planned[month] = (text, texts)
    evidence = f"compact {rel}: {found.count} cards over {MAX_CARDS}"
    first: str | None = None

    def commit(target: str, text: str) -> None:
        nonlocal first
        extra: dict[str, object] = {"link": first} if first else {}
        res = gate.commit(
            cfg, seg, "compact", target, text, evidence, extra=extra, engine=engine, run_cap=False
        )
        if res.id:
            first = first or res.id
            result["writes"].append(res.id)

    for month, (text, texts) in planned.items():
        name = f"{ARCHIVE}/{month}.md"
        commit(name, text)
        os.chmod(vault_file(cfg, name), 0o600)
        result["archived"][name] = result["archived"].get(name, 0) + len(texts)
    missing = [
        m
        for m, (_, texts) in planned.items()
        if not compact.archive_holds(store.read_text(vault_file(cfg, f"{ARCHIVE}/{m}.md")), texts)
    ]
    if missing:
        result["skipped"][rel] = f"archive verification failed for {', '.join(missing)}"
        return
    if store.read_text(vault_file(cfg, rel)) != original:
        result["skipped"][rel] = "file changed during compact; archive kept, handoff untouched"
        return
    commit(rel, found.kept)
    result["moved"][rel] = found.count


def lock(cfg: config.Config, seconds: float) -> Any:
    return fs.locked(os.path.join(cfg.state, "vault.lock"), seconds)


def after_card(cfg: config.Config, seg: Segment, rels: list[str]) -> dict[str, Any]:
    """Compact the handoff files a card was just written to, only those over the limit; a busy
    lock or a refused write is logged and left to the next card or `juno compact`."""
    result = new_result()
    for rel in dict.fromkeys(rels):
        if not rel.startswith("handoffs/") or not safe(cfg, rel):
            continue
        try:
            if not over_limit(cfg, rel):
                continue
            with lock(cfg, LOCK_SECONDS):
                compact_one(cfg, seg, rel, result, engine=True)
        except (TimeoutError, Refused, OSError) as exc:
            result["skipped"][rel] = type(exc).__name__
            store.log_error(cfg, "auto-compact", exc)
    return result
