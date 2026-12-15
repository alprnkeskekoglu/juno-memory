"""One SessionStart line after a Juno version change: what `juno migrate` would still do here.

Updating the plugin runs nothing in the vault: a new schema step, a newer protocol template or a
one-off clean-up waits until the user runs `juno migrate`, and only `juno doctor` said so. The
first start under a version this state dir has not confirmed (`version-seen`, a missing file
counts as another version) checks the vault once: schema older than the code, protocol files that
are an unedited older shipped version or missing (`protocolio.scan`; an edited file is never
offered), and the clean-ups `juno migrate --cards`, `--decisions`, `--links`, `--notes` and
`--style` would make. Something pending gives one line, kept and confirmed like the other
one-shot notices (`noticeack`); nothing pending confirms the version at once. Nothing is migrated
here. The line names commands and shipped protocol file names only, never a vault file of the
user's. Heavy imports wait until a check runs, so an unchanged version costs one file read."""

import json
import os
from typing import Any

import juno
from juno import config, paths
from juno.adapters import fs, noticeack
from juno.adapters.noticeack import Notice

MARKER = "version-seen"
CLEANUPS = ("cards", "decisions", "links", "notes", "style")


def notice(cfg: config.Config, now: float) -> Notice | None:
    """The update line when it is due at this start; None when the version is confirmed, the line
    was shown within a day (it waits for its confirmation), or nothing is pending."""
    version = juno.__version__
    previous = noticeack.confirmed(cfg, MARKER)
    if previous == version or noticeack.offer(cfg, Notice(MARKER, version, "-"), now) is None:
        return None
    schema, protocol, cleanups = pending(cfg)
    if schema is None and not protocol and not cleanups:
        noticeack.confirm(cfg, Notice(MARKER, version, ""))
        return None
    return Notice(MARKER, version, line(version, previous, schema, protocol, cleanups))


def line(
    version: str,
    previous: str,
    schema: int | None,
    protocol: list[tuple[str, str]],
    cleanups: list[str],
) -> str:
    from juno.core import migrate

    parts = []
    if schema is not None:
        parts.append(
            f"the vault is at schema {schema} and this Juno uses {migrate.CODE_SCHEMA_VERSION}: "
            "run `juno migrate` (it backs up the vault before each step)"
        )
    if protocol:
        old = [f"protocol/{n}" for n, s in protocol if s == "outdated"]
        gone = [f"protocol/{n}" for n, s in protocol if s == "missing"]
        said = [" and ".join(old) + " can be updated"] if old else []
        if gone:
            said.append(" and ".join(gone) + (" is missing" if len(gone) == 1 else " are missing"))
        parts.append(", ".join(said) + ": run `juno migrate --protocol`")
    if cleanups:
        flags = ", ".join(f"`juno migrate --{flag}`" for flag in cleanups)
        parts.append(f"one-off clean-ups wait: {flags}")
    since = f" (from {previous[:20]})" if previous else ""
    return (
        f"Juno updated to {version}{since}: " + "; ".join(parts) + ". `--dry-run` first lists "
        "each change. In your first reply, tell the user this in one line; the user runs it, "
        "not you."
    )


def pending(cfg: config.Config) -> tuple[int | None, list[tuple[str, str]], list[str]]:
    """(the vault's schema when older than the code, protocol files to update or restore, the
    clean-up flags with something to do)."""
    from juno.adapters import protocolio, vault
    from juno.core import migrate

    found = vault.schema_version(cfg.vault)
    schema = found if found is not None and found < migrate.CODE_SCHEMA_VERSION else None
    protocol = [(n, s) for n, s in protocolio.scan(cfg) if s in ("outdated", "missing")]
    checks = {
        "cards": cards_pending,
        "decisions": decisions_pending,
        "links": links_pending,
        "notes": notes_pending,
        "style": style_pending,
    }
    return schema, protocol, [flag for flag in CLEANUPS if checks[flag](cfg)]


def cards_pending(cfg: config.Config) -> bool:
    """What `juno migrate --cards` changes: extra copies of a card, a misfiled card it can move,
    and a handoff file with no card that no link names."""
    from juno.adapters.vaultview import DiskVault, scan_metas
    from juno.core import cardcopies, doctor_handoffs, vaultfmt

    view = DiskVault(cfg)
    texts: dict[str, str] = {}
    hidden: set[str] = set()
    for name in view.names("handoffs"):
        rel = f"handoffs/{name}"
        text = view.read(rel)
        if view.hidden(rel, text):
            hidden.add(rel)
        else:
            texts[rel] = text
    cards = [c for rel, text in sorted(texts.items()) for c in vaultfmt.parse_cards(text, rel)]
    profiles = [n[:-3] for n in view.names("projects")]
    if cardcopies.extra_copies(cards):
        return True
    if any(cardcopies.move_target(c, hidden) for c in cardcopies.misfiled(cards, profiles)):
        return True
    names = {rel.removeprefix("handoffs/"): text for rel, text in texts.items()}
    if not any(doctor_handoffs.empty_handoff(text) for text in names.values()):
        return False
    files = [
        fs.read_bytes(os.path.join(cfg.vault, *rel.split("/"))) for rel in scan_metas(cfg.vault, [])
    ]
    linked = doctor_handoffs.link_targets((raw or b"").decode("utf-8", "replace") for raw in files)
    return bool(doctor_handoffs.removable(names, linked))


def decisions_pending(cfg: config.Config) -> bool:
    from juno.adapters import decisionmoveio

    if not os.path.isdir(os.path.join(cfg.vault, "decisions")):
        return False
    plan = decisionmoveio.plan_for(cfg)
    return bool(plan.moves or plan.drops or decisionmoveio.acks_to_move(cfg, plan))


def links_pending(cfg: config.Config) -> bool:
    """A bare link `juno migrate --links` makes exact: its name is shared by two or more files.
    The cached link map (`links.json`, never written here) names the candidate files without
    reading the vault; only files it lacks or holds stale are read, and a candidate is confirmed
    by the rewrite itself, which writes nothing."""
    from juno.adapters import linksio
    from juno.core import exactlinks, links

    walked = list(linksio.walk(cfg.vault))
    index = links.build_index([rel for rel, _, _ in walked])
    if all(len(names) < 2 for names in index["stems"].values()):
        return False
    cached = linksio.load_cache(cfg)
    for rel, path, sig in walked:
        if not exactlinks.applies(rel):
            continue
        entry: Any = cached.get(rel)
        text: str | None = None
        if isinstance(entry, dict) and links.valid_entry(entry) and entry.get("sig") == sig:
            targets = [str(t) for _, t in entry["links"]]
        else:
            text = (fs.read_bytes(path) or b"").decode("utf-8", "replace")
            # every `[[...]]`, code included: a superset of what the rewrite may touch
            targets = [links.link_target(raw) for raw in links.LINK_RE.findall(text)]
        if not any(shared(t, index) for t in targets):
            continue
        if text is None:
            text = (fs.read_bytes(path) or b"").decode("utf-8", "replace")
        if exactlinks.exact(text, index)[1]:
            return True
    return False


def shared(target: str, index: dict[str, Any]) -> bool:
    """A bare link target whose name two or more files share and that resolves (`exactlinks`)."""
    from juno.core import links

    if not target or "/" in target or "\\" in target:
        return False
    stem = links.key_of(target).removesuffix(".md")
    return len(index["stems"].get(stem, [])) > 1 and links.resolve_link(target, index) is not None


def notes_pending(cfg: config.Config) -> bool:
    from juno.adapters.vaultview import DiskVault
    from juno.core import notebody

    view = DiskVault(cfg)
    return any(notebody.bodyless(view.read(f"notes/{n}")) for n in view.names("notes"))


def style_pending(cfg: config.Config) -> bool:
    """A retired `juno:*` outputStyle that `juno migrate --style` renames. A style the plugin
    ships is not retired, so the init module (slow to import) is read only for another one."""
    try:
        data = json.loads(fs.read_bytes(os.path.join(cfg.claude_dir, "settings.json")) or b"{}")
    except ValueError:
        return False
    current = data.get("outputStyle") if isinstance(data, dict) else None
    if not isinstance(current, str) or not current.startswith("juno:"):
        return False
    shipped = os.path.join(paths.plugin_root(), "output-styles", current[5:] + ".md")
    if current[5:] and "/" not in current and os.path.isfile(shipped):
        return False
    from juno.cmd import init

    return current in init.RETIRED_STYLES
