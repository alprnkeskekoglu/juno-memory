"""`juno init` and `juno migrate`: offer a schema migration, and the one-off clean-ups.

Init asks only in an interactive run without --dry-run; otherwise it behaves as before this
module existed (an older schema stops init with a pointer, pending clean-ups stay silent).
Every change runs through the `juno migrate` code itself, so init and migrate never disagree.
"""

import argparse
import contextlib
import io
from collections.abc import Callable, Mapping

from juno import config
from juno.adapters import emptyio, fs, migratesteps, protocolio, vault
from juno.adapters.vaultview import DiskVault
from juno.cmd import initui, migratedecisions, migratenotes
from juno.cmd.initui import say
from juno.core import migrate as core_migrate
from juno.core import notebody, settings_merge

SCHEMA_QUESTION = "Migrate the vault now (a backup is taken first)? [Y/n] "
CLEANUP_QUESTION = "Apply these now? [Y/n] "
# Applied in this order: links last, because moving cards or decisions can share a name anew.
FLAGS = ("protocol", "cards", "decisions", "notes", "empty", "style", "links")
Pending = tuple[str, str]  # (flag, what is waiting)


def command(flag: str) -> str:
    return f"juno migrate --{flag}"


def captured(fn: Callable[[], int]) -> tuple[int, list[str]]:
    """Run a migrate function with its printed lines caught instead of shown."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = fn()
    return code, buffer.getvalue().splitlines()


def relay(fn: Callable[[], int]) -> int:
    """Run a migrate function; its plain lines go through `say`, so a terminal renders them
    (also the lines printed before a step raised)."""
    if not initui.fancy():
        return fn()
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            return fn()
    finally:
        for line in buffer.getvalue().splitlines():
            say(line)


def answer_yes(question: str) -> bool:
    try:
        answer = input(initui.ask(question)).strip().lower()
    except EOFError:
        answer = "n"
    return answer in ("", "y", "yes")


def migrate_args(dry_run: bool) -> argparse.Namespace:
    return argparse.Namespace(dry_run=dry_run, to=None)


def offer_schema(cfg: config.Config, env: Mapping[str, str], problem: str) -> str | None:
    """An interactive init at an older schema: show the `juno migrate --dry-run` steps, ask, and
    migrate on yes (the same code and backup as `juno migrate`). Returns the problem that still
    stops init, None when the vault is now current."""
    from juno.cmd import migrate

    found = vault.schema_version(cfg.vault)
    if vault.status(cfg.vault) != "juno" or found is None:
        return problem
    if found >= core_migrate.CODE_SCHEMA_VERSION:
        return problem
    code, steps = captured(lambda: migrate.run(migrate_args(True), env))
    if code != 0:
        return problem
    newest = core_migrate.CODE_SCHEMA_VERSION
    say(f"vault: schema {found} is older than {newest}; juno migrate would take these steps:")
    for line in steps:
        say(line)
    if not answer_yes(SCHEMA_QUESTION):
        return problem
    if relay(lambda: migrate.run(migrate_args(False), env)) != 0:
        return "vault: the migration stopped; see the lines above, then run juno migrate"
    now = vault.schema_version(cfg.vault)
    say(f"vault: {cfg.vault} migrated to schema {now}")
    return None


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def would(lines: list[str]) -> int:
    return sum(1 for line in lines if " would " in line)


def retired_style(settings: str) -> str | None:
    try:
        current = settings_merge.parse(fs.read_bytes(settings) or b"").get("outputStyle")
    except ValueError, settings_merge.SettingsError:
        return None
    from juno.cmd import init

    return current if isinstance(current, str) and current in init.RETIRED_STYLES else None


def shared_links(cfg: config.Config) -> int:
    count, _ = migratesteps.exact_vault_links(cfg.vault, lambda path, text: None, report=False)
    return count


def pending(cfg: config.Config, settings: str) -> list[Pending]:
    """What `juno migrate --<flag>` would change now, one entry per flag; reads, never writes.

    Each test is the migrate function's own: its dry run (cards, decisions) or the predicate it
    acts on. Protocol files edited here are never listed: migrate leaves them alone too."""
    from juno.cmd import migrate

    if vault.status(cfg.vault) != "juno":
        return []
    found: dict[str, str] = {}
    stale = [n for n, s in protocolio.scan(cfg) if s in ("outdated", "missing")]
    if stale:
        found["protocol"] = f"{plural(len(stale), 'protocol file')} out of date or missing"
    if would(captured(lambda: migrate.drop_card_copies(cfg, True))[1]):
        found["cards"] = "card copies to drop or move, or empty handoff files"
    if would(captured(lambda: migratedecisions.move_decisions(cfg, True))[1]):
        found["decisions"] = "decisions files that belong in a profile or ticket file"
    view = DiskVault(cfg)
    bare = [n for n in view.names("notes") if notebody.bodyless(view.read(f"notes/{n}"))]
    if bare:
        found["notes"] = f"{plural(len(bare), 'note')} with no body line to archive"
    empty = emptyio.find(cfg)
    if empty:
        found["empty"] = (
            f"{plural(len(empty), 'knowledge or rule file')} with no content to archive"
        )
    style = retired_style(settings)
    if style:
        found["style"] = f"the retired output style {style} to rename"
    links = shared_links(cfg)
    if links:
        found["links"] = f"{plural(links, 'link')} to a shared file name to write as a path"
    return [(flag, found[flag]) for flag in FLAGS if flag in found]


def apply(cfg: config.Config, settings: str, flag: str) -> int:
    from juno.cmd import init, migrate

    if flag == "style":
        return init.migrate_output_style(cfg, settings, False)  # says through initui already
    runs: dict[str, Callable[[], int]] = {
        "protocol": lambda: migrate.sync_protocol(cfg, False),
        "cards": lambda: migrate.drop_card_copies(cfg, False),
        "decisions": lambda: migratedecisions.move_decisions(cfg, False),
        "notes": lambda: migratenotes.archive_bodyless(cfg, False),
        "empty": lambda: migratenotes.archive_empty(cfg, False),
        "links": lambda: migrate.exact_links(cfg, False),
    }
    return relay(runs[flag])


def offer_cleanups(cfg: config.Config, settings: str, interactive: bool) -> None:
    """List the pending clean-ups once and apply them on yes; print the commands on no."""
    if not interactive:
        return
    found = pending(cfg, settings)
    if not found:
        return
    say("migrate: the vault has clean-ups waiting:")
    for flag, what in found:
        say(f"migrate: {what} ({command(flag)})")
    if not answer_yes(CLEANUP_QUESTION):
        for flag, _ in found:
            say(f"migrate: left as is; run later: {command(flag)}")
        return
    for flag, _ in found:
        code = apply(cfg, settings, flag)
        if code != 0:
            say(f"migrate: {command(flag)} stopped (exit {code}); see the line above")


def summary_row(left: list[Pending]) -> tuple[str, str, bool]:
    if not left:
        return ("Migrations", "none pending", True)
    return ("Migrations", f"{len(left)} pending", False)


def summary_steps(left: list[Pending]) -> list[str]:
    return [command(flag) for flag, _ in left]
