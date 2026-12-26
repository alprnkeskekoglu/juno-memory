"""Archive the empty knowledge and rule files earlier writes left behind (#124): schema 14 and
`juno migrate --empty`. Like the other migrations it writes under a backup, not through the write
gate: there is no session and no user quote. A second run finds nothing."""

import os
import time
from collections.abc import Callable

from juno import config
from juno.adapters import forgotten, store
from juno.adapters.vaultview import DiskVault
from juno.core import emptyfile, migrate, rulehistory, topics

FOLDERS = ("knowledge", "rules/topics", "rules/repos")
WHY = "(no content line)"


def path_of(cfg: config.Config, rel: str) -> str:
    return os.path.join(cfg.vault, *rel.split("/"))


def find(cfg: config.Config) -> dict[str, str]:
    """rel -> text of every empty file, archived and private ones too. A symlink is left out, and
    so is a file that cannot be read: nobody knows that it is empty."""
    view = DiskVault(cfg)
    found: dict[str, str] = {}
    for folder in FOLDERS:
        directory = path_of(cfg, folder)
        for name in sorted(os.listdir(directory)) if os.path.isdir(directory) else []:
            path = os.path.join(directory, name)
            if not name.endswith(".md") or os.path.islink(path) or not os.path.isfile(path):
                continue
            text = view.readable(f"{folder}/{name}")
            if text is None or store.foreign(path):
                continue  # its letters would not survive the archive line
            if emptyfile.empty(f"{folder}/{name}", text):
                found[f"{folder}/{name}"] = text
    return found


def left(cfg: config.Config) -> set[str]:
    """The files the archive says left the vault with their last line."""
    directory = path_of(cfg, os.path.dirname(forgotten.ARCHIVE))
    names = sorted(os.listdir(directory)) if os.path.isdir(directory) else []
    folder = os.path.dirname(forgotten.ARCHIVE)
    rels = [f"{folder}/{n}" for n in names if n.endswith(".md")]
    view = DiskVault(cfg)
    return emptyfile.left(view.readable(rel) or "" for rel in (*rels, rulehistory.HISTORY))


def shown(rel: str, text: str) -> str:
    return "a private file" if forgotten.private(text) else rel


def entry(cfg: config.Config, rel: str, text: str, day: str) -> tuple[str, str]:
    """(archive file, line). A private rule file goes with the private lines, not to the history."""
    if rel.startswith("rules/") and not forgotten.private(text):
        found = topics.file_triggers(text, cfg.get_str("language", "preset"))
        whole = emptyfile.whole(text)
        return rulehistory.HISTORY, rulehistory.file_line(day, rel, "", found, whole)
    line = emptyfile.archive_line(WHY, "archived", day, rel, None, text)
    return forgotten.path_now(forgotten.private(text)), line


def archive(cfg: config.Config, say: Callable[[str], None], dry_run: bool = False) -> int:
    """Move every empty file to the archive, its whole text as one line. Returns how many there
    were."""
    found = find(cfg)
    day = time.strftime("%Y-%m-%d")
    for rel, text in found.items():
        name = shown(rel, text)
        target, line = entry(cfg, rel, text, day)
        if dry_run:
            say(f"empty: would archive {name}")
            continue
        old = DiskVault(cfg).readable(target)
        if old is None or store.foreign(path_of(cfg, target)):
            why = "cannot be read" if old is None else "is not UTF-8"
            say(f"empty: kept {name}: {target} {why}")
            continue
        if not emptyfile.archived(old, rel, text):
            history = target == rulehistory.HISTORY
            add = rulehistory.appended if history else appended_line(target)
            store.backup(cfg, path_of(cfg, target))
            store.write_text(path_of(cfg, target), add(old, line))
        store.backup(cfg, path_of(cfg, rel))
        os.unlink(path_of(cfg, rel))
        say(f"empty: archived {name} to {target} (backup under {cfg.state}/backups)")
    return len(found)


def appended_line(target: str) -> Callable[[str, str], str]:
    return lambda old, line: forgotten.appended(old, [line], target)


def step(cfg: config.Config) -> migrate.Step:
    def empty_files(vault: str) -> None:
        archive(cfg, print)

    return empty_files


def preview(cfg: config.Config) -> list[str]:
    return [
        f"{shown(rel, text)} has no content line: would archive it"
        for rel, text in find(cfg).items()
    ]
