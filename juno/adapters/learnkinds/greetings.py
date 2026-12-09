"""The lines Juno shows when the user's next sessions start: written in the card run, kept in
state (never the vault), taken one per interactive session start."""

from typing import Any

from juno.adapters import gate, greetingio
from juno.adapters.learnkinds.base import Ctx
from juno.core import greeting
from juno.core.errors import Refused
from juno.core.textchecks import as_list

KEY = "greetings"
SHAPE = list
LOCKED = False
STATE_RANK = 9


def instructions(ctx: Ctx) -> list[str]:
    lang, dose = greetingio.voice(ctx.cfg)
    return greeting.instructions(lang, dose) if dose else []


def state(ctx: Ctx) -> str:
    return ""


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    items = as_list(data.get(KEY))
    if not items or not greetingio.voice(ctx.cfg)[1]:
        return
    lines: list[str] = []
    for item in items[: greeting.PER_RUN[1]]:
        text = greeting.clean(item)
        if not text or text in lines:
            continue
        try:
            lines.append(gate.scan_line(ctx.cfg, text, "greeting"))
        except Refused:
            continue
    if not lines:
        sections[KEY] = "dropped:invalid"
        return
    ctx.result[KEY] = {"stored": greetingio.add(ctx.cfg, lines, ctx.seg.sid, ctx.now or None)}
    sections[KEY] = "ok"
