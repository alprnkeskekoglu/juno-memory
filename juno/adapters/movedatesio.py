"""Schema 13 (#120): files an automatic overflow move stamped `verified` on the day of the move,
although their profile had no such date, say `updated` instead.

A file somebody checked after the move keeps its date. The write log tells (a later write of the
field, or another date than the move wrote); when the log no longer holds the move, a date after
the day the queue settled it was set later too. When neither tells, the date goes: a file that
was checked is then listed by `juno stale` early, which costs one look, while a kept false date
hides a wrong fact."""

import os
import time

from juno import config
from juno.adapters import forgotten, fs, queues, writelog
from juno.core import migrate, movedates, stale, topics, vaultfmt

FOLDER = "knowledge"


def settled_days(cfg: config.Config) -> dict[str, str]:
    found: dict[str, str] = {}
    for item in queues.read(cfg, queues.RULES):
        stamp = item.get("decided_t")
        if isinstance(stamp, int | float) and item.get("status") == "accepted":
            found[str(item.get("id"))] = time.strftime("%Y-%m-%d", time.localtime(stamp))
    return found


def profile_fields(vault: str, fields: vaultfmt.Fields, name: str) -> vaultfmt.Fields:
    """The front matter of the profile the file came from; {} when it is gone. Raises OSError for
    one that cannot be read."""
    repos = stale.file_repos("knowledge", fields, name)
    raw = fs.read_bytes(os.path.join(vault, "projects", f"{repos[0]}.md")) if repos else None
    return vaultfmt.parse_frontmatter((raw or b"").decode("utf-8-sig", "replace"))[0]


def made_day(records: list[dict[str, object]], rel: str) -> str:
    stamps = [r.get("t") for r in records if r.get("file") == rel and r["verb"] == "move-knowledge"]
    last = next((t for t in reversed(stamps) if isinstance(t, int | float)), None)
    return "" if last is None else time.strftime("%Y-%m-%d", time.localtime(last))


def shown(rel: str, text: str) -> str:
    return "a private knowledge file" if forgotten.private(text) else rel


def plan(cfg: config.Config, vault: str) -> list[tuple[str, str]]:
    """(file, new text) of every file whose `verified` only says when it was moved."""
    folder = os.path.join(vault, FOLDER)
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    records = [r for r in writelog.read(cfg) if isinstance(r.get("verb"), str)]
    undone = writelog.undone(records)
    settled = settled_days(cfg)
    today = time.strftime("%Y-%m-%d")
    found: list[tuple[str, str]] = []
    for name in names:
        rel = f"{FOLDER}/{name}"
        path = os.path.join(folder, name)
        if not topics.KNOWLEDGE_RE.match(name) or os.path.islink(path):
            continue
        try:
            text = (fs.read_bytes(path) or b"").decode("utf-8")
        except OSError, UnicodeDecodeError:
            continue  # `juno doctor` names it; nothing here can keep its bytes
        fields, _ = vaultfmt.parse_frontmatter(text)
        verified, ids = movedates.day_of(fields, "verified"), movedates.auto_ids(fields)
        if not verified or not ids:
            continue
        try:
            profile = profile_fields(vault, fields, name)
        except OSError:
            continue  # the profile may have the date
        had = movedates.day_of(profile, "verified")
        # A profile checked after the move did not give the file its date; the move day did.
        if had and not (had > verified and verified == made_day(records, rel)):
            continue
        later = movedates.checked_later(list(records), undone, rel, verified)
        if later is None:
            days = [settled[i] for i in ids if i in settled]
            later = bool(days) and verified > max(days)
        new = "" if later else movedates.unchecked(text, today, profile)
        if new:
            found.append((rel, new))
    return found


def step(cfg: config.Config) -> migrate.Step:
    def moved_dates(vault: str) -> None:
        for rel, new in plan(cfg, vault):
            fs.atomic_write(os.path.join(vault, *rel.split("/")), new.encode("utf-8"))
            print(f"migrate: {shown(rel, new)}: `verified` was the day of the move; now `updated`")

    return moved_dates


def preview(cfg: config.Config, vault: str) -> list[str]:
    return [
        f"{shown(rel, new)}: would replace `verified` (the day of the move) by `updated`"
        for rel, new in plan(cfg, vault)
    ]
