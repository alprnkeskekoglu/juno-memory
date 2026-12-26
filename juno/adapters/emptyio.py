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
            if text is not None and emptyfile.empty(f"{folder}/{name}", text):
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


def archive(cfg: config.Config, say: Callable[[str], None], dry_run: bool = False) -> int:
    """Move every empty file to the archive: its front matter, headings and links as one line, or
    for a rule file its triggers in the rule history. Returns how many there were."""
    found = find(cfg)
    day = time.strftime("%Y-%m-%d")
    preset = cfg.get_str("language", "preset")
    for rel, text in found.items():
        rules = rel.startswith("rules/")
        target = rulehistory.HISTORY if rules else forgotten.path_now()
        if dry_run:
            say(f"empty: would archive {rel}")
            continue
        old = DiskVault(cfg).readable(target)
        if old is None:
            say(f"empty: kept {rel}: {target} cannot be read")
            continue
        if rules:
            line = rulehistory.file_line(day, rel, "", topics.file_triggers(text, preset))
            new = rulehistory.appended(old, line)
        else:
            line = emptyfile.archive_line(WHY, "archived", day, rel, None, text)
            new = forgotten.appended(old, [line])
        store.backup(cfg, path_of(cfg, target))
        store.write_text(path_of(cfg, target), new)
        store.backup(cfg, path_of(cfg, rel))
        os.unlink(path_of(cfg, rel))
        say(f"empty: archived {rel} to {target} (backup under {cfg.state}/backups)")
    return len(found)


def step(cfg: config.Config) -> migrate.Step:
    def empty_files(vault: str) -> None:
        archive(cfg, print)

    return empty_files


def preview(cfg: config.Config) -> list[str]:
    return [f"{rel} has no content line: would archive it" for rel in find(cfg)]
