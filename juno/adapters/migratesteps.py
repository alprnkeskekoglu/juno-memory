import os
import time
from collections.abc import Callable

from juno import config
from juno.adapters import decisionmoveio, emptyio, fs, movedatesio, protocolio
from juno.core import cardfmt, exactlinks, links, migrate, prefs, taskfile, writegate


def stale_exception(vault: str) -> None:
    path = os.path.join(vault, "core.md")
    raw = fs.read_bytes(path)
    if raw is None:
        return
    text = raw.decode("utf-8")
    updated = migrate.add_stale_exception(text)
    if updated != text:
        fs.atomic_write(path, updated.encode("utf-8"))


def rules_promote(vault: str) -> None:
    """Schema 7: the Rules block names learned-preference promotion, and `self/preferences.md`
    gets its header. A Rules block edited by hand is left alone; promotion then stays off."""
    path = os.path.join(vault, "core.md")
    raw = fs.read_bytes(path)
    if raw is not None:
        text = raw.decode("utf-8")
        updated = migrate.add_rules_promote(text)
        if updated != text:
            fs.atomic_write(path, updated.encode("utf-8"))
        elif migrate.RULES_PROMOTE_MARK not in text.partition("## Rules")[2].partition("<!--")[0]:
            print("migrate: core.md Rules block was edited; promotion stays off (juno doctor)")
    target = os.path.join(vault, *prefs.REL.split("/"))
    if fs.read_bytes(target) is None:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        fs.atomic_write(target, prefs.HEADER.encode("utf-8"))


def rules_one_policy(vault: str) -> None:
    """Schema 8: the stock 1.0.18 Rules line that says `juno rule` only and also allows
    promotion names both paths (issue #47). Other text is left alone."""
    path = os.path.join(vault, "core.md")
    raw = fs.read_bytes(path)
    if raw is None:
        return
    text = raw.decode("utf-8")
    updated = migrate.rules_one_policy(text)
    if updated != text:
        fs.atomic_write(path, updated.encode("utf-8"))


def procedure_trigger(vault: str) -> None:
    """Schema 9: the verb list in core.md says when to write a procedure (issue #49). A verb
    list edited by hand is left alone."""
    path = os.path.join(vault, "core.md")
    raw = fs.read_bytes(path)
    if raw is None:
        return
    text = raw.decode("utf-8")
    updated = migrate.add_procedure_trigger(text)
    if updated != text:
        fs.atomic_write(path, updated.encode("utf-8"))


def english_vault(vault: str) -> None:
    """Schema 10: core.md says vault text is written in English; a hand-edited line is kept."""
    path = os.path.join(vault, "core.md")
    raw = fs.read_bytes(path)
    if raw is None:
        return
    text = raw.decode("utf-8")
    updated = migrate.add_english_rule(text)
    if updated != text:
        fs.atomic_write(path, updated.encode("utf-8"))


def _replace_in(vault: str, rel: str, old: str, new: str) -> None:
    path = os.path.join(vault, rel)
    raw = fs.read_bytes(path)
    if raw is None:
        return
    text = raw.decode("utf-8")
    updated = migrate.replace_exact(text, old, new)
    if updated != text:
        fs.atomic_write(path, updated.encode("utf-8"))


def quote_and_cap_text(vault: str) -> None:
    _replace_in(
        vault,
        os.path.join("protocol", "rules.md"),
        migrate.RULES_QUOTE_OLD,
        migrate.RULES_QUOTE_NEW,
    )
    _replace_in(vault, "core.md", migrate.CAPS_OLD, migrate.CAPS_NEW)


def exact_vault_links(
    vault: str, write: Callable[[str, str], None] | None = None, report: bool = True
) -> tuple[int, int]:
    """Schema 12 (and `juno migrate --links`): bare links to a file name more than one file
    shares are written as the path Juno already resolved them to (`exactlinks`), so every reader
    of the vault agrees. `write(path, text)` replaces the plain atomic write. Returns (links,
    files)."""
    from juno.adapters import linksio

    names = [relpath for relpath, _, _ in linksio.walk(vault)]
    index = links.build_index(names)
    changed = files = 0
    for rel in names:
        if not exactlinks.applies(rel):
            continue
        path = os.path.join(vault, *rel.split("/"))
        text = (fs.read_bytes(path) or b"").decode("utf-8", "replace")
        new, count = exactlinks.exact(text, index)
        if count:
            if write is None:
                fs.atomic_write(path, new.encode("utf-8"))
            else:
                write(path, new)
            changed += count
            files += 1
    if changed and report:
        print(f"migrate: {changed} links to a shared file name made exact in {files} files")
    return changed, files


def card_link_reasons(vault: str) -> None:
    _replace_in(vault, "core.md", migrate.LINKS_FORMAT_OLD, migrate.LINKS_FORMAT_NEW)
    _replace_in(vault, "core.md", migrate.LINKS_CMD_OLD, migrate.LINKS_CMD_NEW)


def ticket_decisions(vault: str) -> None:
    day = time.strftime("%Y-%m-%d")
    folder = os.path.join(vault, "decisions")
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    for name in names:
        stem = name[:-3]
        topic = taskfile.canonical_topic(stem)
        if not name.endswith(".md") or topic == stem:
            continue
        old = os.path.join(folder, name)
        text = (fs.read_bytes(old) or b"").decode("utf-8")
        target = os.path.join(folder, topic + ".md")
        # On a case-insensitive filesystem the target is the same file: rename in place.
        same = os.path.exists(target) and os.path.samefile(old, target)
        have = None if same else fs.read_bytes(target)
        if have is None:
            new = writegate.set_field(text, "topic", topic)
            fs.atomic_write(old, new.encode("utf-8"))
            os.rename(old, target)
        else:
            new = migrate.merge_decision_files(have.decode("utf-8"), text)
            fs.atomic_write(target, new.encode("utf-8"))
            os.remove(old)
    tasks = os.path.join(vault, "tasks")
    for name in sorted(os.listdir(tasks)) if os.path.isdir(tasks) else []:
        path = os.path.join(tasks, name)
        stem = name[:-3]
        if not name.endswith(".md") or not taskfile.TICKET_TOPIC_RE.match(stem):
            continue
        text = (fs.read_bytes(path) or b"").decode("utf-8")
        lines, rest = migrate.take_task_decisions(text)
        if rest == text:
            continue
        if lines:
            target = os.path.join(folder, taskfile.canonical_topic(stem) + ".md")
            have = fs.read_bytes(target)
            base = have.decode("utf-8") if have is not None else None
            base = base or migrate.new_decision_file(taskfile.canonical_topic(stem), day)
            merged = migrate.add_decisions(base, lines, "Current")
            if merged != base:
                merged = writegate.set_field(merged, "updated", day)
            fs.ensure_private_dir(folder)
            fs.atomic_write(target, merged.encode("utf-8"))
        fs.atomic_write(path, rest.encode("utf-8"))


STEPS: dict[int, migrate.Step] = {
    1: stale_exception,
    2: quote_and_cap_text,
    3: ticket_decisions,
    4: card_link_reasons,
    6: rules_promote,
    7: rules_one_policy,
    8: procedure_trigger,
    9: english_vault,
}


def steps_for(cfg: config.Config) -> dict[int, migrate.Step]:
    """STEPS plus the steps that need the configuration (routing by `[jira] prefixes`)."""

    def owner_decisions(vault: str) -> None:
        plan = decisionmoveio.plan_for(cfg)
        if decisionmoveio.apply(cfg, plan, lambda _: None) or decisionmoveio.carry_acks(
            cfg, plan, False, lambda _: None
        ):
            raise RuntimeError("decisions: a file did not read back as written; run juno migrate")

    def short_core(vault: str) -> None:
        """Schema 11: core.md keeps its short form; the card command and Format move to
        protocol/handoffs.md, so the card section is shortened only once that file holds them."""
        if dict(protocolio.scan(cfg)).get("handoffs.md") in ("outdated", "missing"):
            protocolio.update(cfg, "handoffs.md")
        handoffs = fs.read_bytes(os.path.join(vault, "protocol", "handoffs.md")) or b""
        cards = cardfmt.FORMAT_RE.search(handoffs.decode("utf-8", "replace")) is not None
        path = os.path.join(vault, "core.md")
        raw = fs.read_bytes(path)
        if raw is not None:
            text = raw.decode("utf-8")
            updated = migrate.slim_core(text, cards)
            if updated != text:
                fs.atomic_write(path, updated.encode("utf-8"))

    def exact_links_rebuilt(vault: str) -> None:
        """Schema 12, then the learned digest and hubs, whose sources it rewrote."""
        exact_vault_links(vault)
        from juno.adapters import hubsio, learned

        learned.rebuild(cfg)
        hubsio.rebuild(cfg)

    return {
        **STEPS,
        5: owner_decisions,
        10: short_core,
        11: exact_links_rebuilt,
        12: movedatesio.step(cfg),
        13: emptyio.step(cfg),
    }


def previews_for(cfg: config.Config) -> dict[int, Callable[[str], list[str]]]:
    """What a step would change in the vault as it is now, for the steps that can name it."""
    return {
        12: lambda vault: movedatesio.preview(cfg, vault),
        13: lambda vault: emptyio.preview(cfg),
    }
