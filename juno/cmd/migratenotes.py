import os

from juno import config
from juno.adapters import emptyio, forgotten, store
from juno.adapters.vaultview import DiskVault
from juno.cmd import write
from juno.cmd.common import say
from juno.core import notebody


def bodyless(cfg: config.Config) -> dict[str, str]:
    """rel -> text of each notes/*.md file that has a frontmatter and no body line. One that is
    not UTF-8 stays: the archive line would lose its letters."""
    view = DiskVault(cfg)
    return {
        rel: text
        for rel in (f"notes/{n}" for n in view.names("notes"))
        if notebody.bodyless(text := view.read(rel)) and not store.foreign(view.path(rel))
    }


def archive_bodyless(cfg: config.Config, dry_run: bool) -> int:
    """Archive the notes `bodyless` finds."""
    found = bodyless(cfg)
    if not found:
        say("notes: no body-less notes")
        return 0
    day = write.today()
    for rel, text in found.items():
        hidden = forgotten.private(text)
        archive = forgotten.path_now(hidden)
        path = os.path.join(cfg.vault, *archive.split("/"))
        name = "a private note" if hidden else rel
        if dry_run:
            say(f"notes: would archive {name}")
            continue
        note = os.path.join(cfg.vault, *rel.split("/"))
        line = notebody.archive_line("(no body line)", "archived", day, rel, None, text)
        store.backup(cfg, path)
        store.write_text(path, forgotten.appended(store.read_text(path), [line], archive))
        store.backup(cfg, note)
        os.unlink(note)
        say(f"notes: archived {name} to {archive} (backup under {cfg.state}/backups)")
    return 0


def archive_empty(cfg: config.Config, dry_run: bool) -> int:
    """`juno migrate --empty`: the schema 14 clean-up again, for a file emptied by hand since."""
    if not emptyio.archive(cfg, say, dry_run):
        say("empty: no empty knowledge or rule files")
    return 0
