from typing import Any

from juno.adapters import cardwrite, keysio, store
from juno.adapters.learnkinds.base import Ctx
from juno.core import keys as keycore
from juno.core import replylang, search, vaultfmt

KEY = "keys"
SHAPE = list
LOCKED = False
STATE_RANK = 4


def language(ctx: Ctx) -> str:
    """The conversation language when it is not the vault's, else ''."""
    setting, preset = (ctx.cfg.get_str("language", key) for key in ("reply", "preset"))
    return replylang.spoken(setting, preset, list(ctx.seg.prompts.values()))


def second_language(lang: str) -> str:
    """The user searches in `lang` and the vault is English: each fact also gets the words the
    user would type for it (#122)."""
    name = replylang.name(lang)
    return (
        f'  The user talks in {name}, so write each entry of "keys" as {{"fact": "<the string>", '
        f'"{lang}": [1-{keycore.SAID_MAX} short search keys in {name}]}}: the everyday {name} '
        f"words, at most {keycore.SAID_CHARS[1]} characters each, the user would type to find that "
        "fact. Names and identifiers stay as they are."
    )


def instructions(ctx: Ctx) -> list[str]:
    lang = language(ctx)
    return [
        '- "keys": 2-5 strings of 10-160 chars, or one context sentence of at most 240 chars, '
        "about the card you just wrote: the facts, names and terms someone would later type to "
        "find it, including wording the card itself does not use. Only what the digest shows. "
        "No `·`, no secrets, emails, phone numbers or ids of 6 or more digits."
    ] + ([second_language(lang)] if lang else [])


def state(ctx: Ctx) -> str:
    return ""


def card_passages(ctx: Ctx) -> list[tuple[str, str]]:
    seg8 = ctx.seg.seg8
    found: list[tuple[str, str]] = []
    for rel in ctx.card_files:
        path = cardwrite.safe_path(ctx.cfg, *rel.split("/"))
        if path is None:
            continue
        _, body = vaultfmt.parse_frontmatter(store.read_text(path))
        for head, raw in search.split_passages(body):
            if any(part.endswith(f" · {seg8}") for part in head.split(" > ")):
                found.append((rel, raw))
    return found


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    if not data.get(KEY):
        return
    if not isinstance(data[KEY], list):
        sections[KEY] = "dropped:invalid"
        return
    lang = language(ctx)
    entries, by_fact = keycore.split_said(data[KEY], lang)
    facts, reason, dropped = keycore.check_facts(entries)
    if facts is None:
        sections[KEY] = f"dropped:{reason}"
        return
    model = ctx.cfg.get_str("keys", "model") or ctx.cfg.get_str("handoff", "model")
    keys = keycore.said_for(facts, by_fact)
    said = {lang: keys} if keys else None  # none: left for `juno keys backfill`
    # A clearly English session: the batch leaves its passages alone too.
    spoken = replylang.VAULT if replylang.clearly_english(list(ctx.seg.prompts.values())) else ""
    rows = {
        keycore.passage_hash(raw): keysio.row(
            keycore.passage_hash(raw),
            rel,
            facts,
            "card",
            model,
            dropped=dropped,
            said=said,
            spoken=spoken,
        )
        for rel, raw in card_passages(ctx)
    }
    if not rows:
        sections[KEY] = "dropped:no card passage"
        return
    keysio.append(ctx.cfg.state, rows.values())
    ctx.result[KEY] = {"stored": len(rows)}
    sections[KEY] = "ok"
