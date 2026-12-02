import os
from dataclasses import dataclass

from juno import config
from juno.adapters import cardwrite, fs, store
from juno.adapters.vaultview import RETIRED_FILE, DiskVault
from juno.core import hubs, vaultfmt

SOURCE_DIRS = (*hubs.MOC_FOLDERS, "handoffs")


@dataclass(frozen=True)
class Result:
    written: int
    unchanged: int
    removed: int


def target(cfg: config.Config, rel: str) -> str:
    return os.path.join(cfg.vault, *rel.split("/"))


def sources(cfg: config.Config) -> tuple[dict[str, str], hubs.Cards]:
    """The visible files of the mapped folders, and the valid cards of the visible handoffs."""
    view = DiskVault(cfg)
    docs: dict[str, str] = {}
    cards: dict[str, list[dict[str, object]]] = {}
    for top in SOURCE_DIRS:
        for name in view.names(top):
            rel = f"{top}/{name}"
            try:
                text = view.read(rel)
            except OSError, UnicodeDecodeError:
                continue
            if vaultfmt.hidden_reason(rel, text, view.retired) is not None:
                continue
            if top == "handoffs":
                cards[rel] = vaultfmt.parse_cards(text, rel)
            else:
                docs[rel] = text
    return docs, cards


def newest_source(cfg: config.Config) -> float:
    newest = 0.0
    marker = os.path.join(cfg.state, RETIRED_FILE)
    paths = [marker] if os.path.exists(marker) else []
    for top in SOURCE_DIRS:
        directory = os.path.join(cfg.vault, top)
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        paths.append(directory)
        paths += [os.path.join(directory, n) for n in names if n.endswith(".md")]
    for path in paths:
        try:
            newest = max(newest, os.stat(path).st_mtime)
        except OSError:
            continue
    return newest


def stale(cfg: config.Config) -> bool:
    newest = newest_source(cfg)
    try:
        built = os.stat(target(cfg, hubs.INDEX_REL)).st_mtime
    except OSError:
        return newest > 0.0
    return newest > built


def built(cfg: config.Config) -> bool:
    return os.path.exists(target(cfg, hubs.INDEX_REL))


def existing(cfg: config.Config) -> list[str]:
    found = []
    for prefix in (hubs.HUBS_DIR, hubs.MOC_DIR):
        try:
            names = os.listdir(target(cfg, prefix.rstrip("/")))
        except OSError:
            continue
        found += [prefix + n for n in sorted(names) if n.endswith(".md")]
    return found


def write_all(cfg: config.Config) -> Result:
    docs, cards = sources(cfg)
    files = hubs.build(docs, cards)
    written = unchanged = removed = 0
    for rel, text in files.items():
        path = target(cfg, rel)
        data = text.encode()
        if fs.read_bytes(path) == data:
            unchanged += 1
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fs.atomic_write(path, data)
        written += 1
    for rel in existing(cfg):
        if rel not in files:
            os.remove(target(cfg, rel))
            removed += 1
    os.utime(target(cfg, hubs.INDEX_REL))
    return Result(written, unchanged, removed)


def rebuild(cfg: config.Config, timeout: float = 2.0) -> Result | None:
    """Write the generated files whose text changed and remove those of a repo that is gone;
    None when the vault lock stays busy or a file cannot be written."""
    try:
        with cardwrite.vault_lock(cfg, timeout):
            return write_all(cfg)
    except OSError as exc:
        store.log_error(cfg, "hubs", exc)
    return None
