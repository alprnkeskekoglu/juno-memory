"""One word per item that hooks injected into this segment: used, not relevant or contradicted
(#125). The run already reads the segment, so the judge costs the lines below and nothing else."""

from typing import Any

from juno.adapters import evidenceio, judgeio, store
from juno.adapters.learnkinds.base import Ctx, status_of
from juno.core import judge, redact

KEY = "judgements"
SHAPE = dict
LOCKED = False
STATE_RANK = 10  # its own share of the prompt (`judge.PROMPT_SHARE`), so never clipped

Listed = tuple[list[judge.Item], list[tuple[judge.Item, str]]]  # (shown, listed with their line)
# What the prompt of this process listed, by session: the answer is read against that list, not
# against one made after the model call.
ASKED: dict[str, Listed] = {}


def listed(ctx: Ctx) -> Listed:
    if not ctx.cfg.get_bool("judge", "enabled"):
        return [], []
    found = judgeio.uncounted(ctx.cfg, ctx.seg.sid)
    clean = [i._replace(text=redact.redact(i.text)) for i in found]
    return found, judge.item_lines(clean, ctx.digest or "")


def instructions(ctx: Ctx) -> list[str]:
    ASKED[ctx.seg.sid] = listed(ctx)
    return [judge.INSTRUCTION] if ASKED[ctx.seg.sid][1] else []


def state(ctx: Ctx) -> str:
    asked = ASKED.get(ctx.seg.sid) or listed(ctx)
    return "\n".join([judge.HEAD, *(line for _, line in asked[1])]) if asked[1] else ""


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    seen, asked = ASKED.pop(ctx.seg.sid) if ctx.seg.sid in ASKED else listed(ctx)
    if not seen:
        return
    raw = data.get(KEY)
    answers = raw if isinstance(raw, dict) else {}
    ids = {judge.short_id(item.name): item.name for item, _ in asked}
    good = {ids[k]: v for k, v in answers.items() if k in ids and v in judge.VERDICTS}
    stored = judgeio.record(ctx.cfg, ctx.seg.sid, seen, good, ctx.now, set(ids.values()))
    try:
        for item in seen:
            if good.get(item.name) == judge.CONTRADICTED:
                lines = judgeio.lines_of(ctx.cfg, item, ctx.seg.sid)
                evidenceio.disputed(ctx.cfg, item.rel, lines)
    except (OSError, TimeoutError) as exc:
        store.log_error(ctx.cfg, "evidence.disputed", exc)
    if not asked:
        return
    chars = len(judge.INSTRUCTION) + len(judge.HEAD) + sum(len(line) + 1 for _, line in asked)
    ctx.result[KEY] = {"listed": len(asked), **stored, "chars": chars + len(KEY) + 4}
    invalid = {"invalid": len(answers) - len(good)} if len(answers) > len(good) else {}
    sections[KEY] = status_of(len(answers), len(good), invalid)
