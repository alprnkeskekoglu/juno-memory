from typing import Any

from juno.adapters import cardwrite, dupack, patternrun, store
from juno.adapters.learnkinds.base import (
    STATE_TAIL,
    Ctx,
    Placed,
    commit,
    status_of,
    today,
    vault_text,
)
from juno.adapters.topicsio import preset_of
from juno.core import dupcand, extract_place, guardreplay, mdscan
from juno.core.redact import redact
from juno.core.textchecks import as_list

KEY = "pitfalls"
SHAPE = list
LOCKED = True
STATE_RANK = STATE_TAIL  # after the capped part: a cut line would be written again (#8)
STATE_CHARS = 2400


def instructions(ctx: Ctx) -> list[str]:
    return [
        '- "pitfalls": at most 2 {"text", "evidence", "triggers", "error", "guard"}: Claude\'s own '
        "mistakes visible in the digest (mostly Learning moments) with the verified correct "
        'behaviour, such as a wrong profile, branch or directory and the right one. "text": one '
        "neutral sentence, 20-300 chars, no `·`, no second person; name the check to reuse. "
        '"evidence": the command, result or file:line copied from the digest, 4-200 chars. '
        '"triggers": 0-5 whole words, commands or path terms that mark when the lesson applies; '
        'use [] only for a lesson that applies to every session. "error": when the mistake made a '
        "tool call fail, a short regular expression for the lasting part of that error text "
        "(3-200 chars, no file name, number or path of this case, no `·`), so the lesson comes "
        'with the next such failure; else "". "guard": when the mistake shows in the text of the '
        "failed Bash command itself, a regular expression for that wrong form (3-200 chars, no "
        "name or path of this case, no `·`) that does not match the corrected command, so the "
        "same mistake can be stopped before it runs; quoted strings read as '_' there; else "
        '"". Not repo facts (those are gotchas in "knowledge"), not user preferences (rules). When '
        "an existing pitfall line in the vault state already teaches the same lesson, in any words "
        'or for another command, add "same_as": "<the id in its brackets>": that line is then '
        'updated instead of a copy added, and takes the "guard" when it has none. The same tool '
        "with another lesson is a new pitfall, without it."
    ]


def state(ctx: Ctx) -> str:
    rows = mdscan.live_rows(vault_text(ctx.cfg, "pitfalls.md"))
    lines = [dupcand.prompt_line(name, rows[i]) for name, i in shown_ids(ctx, rows).items()]
    listed = redact("\n".join(lines)) or "-"
    return "Existing pitfall lines ([id], those closest to this segment first):\n" + listed


def shown_ids(ctx: Ctx, rows: list[str]) -> dict[str, int]:
    """The ids `state` showed and their rows. An id names the text of its line, so one that
    another session reworded since the prompt is no longer found."""
    return dupcand.closest(rows, ctx.digest or "", STATE_CHARS, preset_of(ctx.cfg))


def propose(ctx: Ctx, data: dict[str, Any]) -> tuple[list[Placed], dict[str, int]]:
    items = as_list(data.get(KEY))
    if not items:
        return [], {}
    path = cardwrite.safe_path(ctx.cfg, "pitfalls.md")
    if path is None:
        return [], {"path": len(items)}
    old = store.read_text(path)
    text, written, dropped = extract_place.apply_pitfalls(
        old,
        items,
        ctx.digest or "",
        ctx.seg.seg8,
        today(),
        shown_ids(ctx, mdscan.live_rows(old)),
        dupack.read(ctx.cfg, "pitfalls.md"),
        patternrun.quietly,
        lambda raw: guardreplay.proposed(raw, [c for c, _ in ctx.failures], patternrun.quietly),
        preset_of(ctx.cfg),
    )
    if text is None:
        return [], dropped
    return [Placed("pitfalls.md", text, "pitfall", notes=tuple(written))], dropped


def write(ctx: Ctx, placed: list[Placed]) -> list[str]:
    """What the writes did to the guards."""
    return [note for item in placed for note in commit(ctx, item, replaces=True).notes]


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    items = as_list(data.get(KEY))
    if not items:
        return
    if cardwrite.safe_path(ctx.cfg, "pitfalls.md") is None:
        sections[KEY] = "dropped:path"
        return
    placed, dropped = propose(ctx, data)
    ended = write(ctx, placed)
    written = [note for item in placed for note in item.notes]
    ctx.result[KEY] = {"written": written, "dropped": dropped} | (
        {"guards": ended} if ended else {}
    )
    sections[KEY] = status_of(len(items), len(written), dropped)
