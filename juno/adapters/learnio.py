import contextlib
import secrets
import time
from collections.abc import Sequence
from typing import Any

from juno import config
from juno.adapters import (
    cardwrite,
    knowledgetriggers,
    learnkinds,
    overflowio,
    procgate,
    store,
    usageio,
)
from juno.adapters.learnkinds.base import STATE_TAIL, Ctx
from juno.core import extract, extract_prompt
from juno.core.glossarylearn import Search
from juno.core.ledger import Segment
from juno.core.ownruns import Ran


def enabled(cfg: config.Config) -> bool:
    return cfg.get_bool("handoff", "extract")


def instructions(
    cfg: config.Config,
    seg: Segment,
    digest: str | None = None,
    turns: tuple[list[tuple[int, str]], int] | None = None,
    kinds: Sequence[Any] | None = None,
) -> list[str]:
    ctx = Ctx(cfg, seg, digest, turns=turns[0] if turns else None)
    keys: list[str] = []
    bullets: list[str] = []
    for kind in kinds or learnkinds.KINDS:
        lines = kind.instructions(ctx)
        if lines:
            keys.append(kind.KEY)
            bullets += lines
    return extract_prompt.instructions(keys, bullets)


def vault_state(
    cfg: config.Config,
    seg: Segment,
    digest: str | None = None,
    turns: tuple[list[tuple[int, str]], int] | None = None,
    kinds: Sequence[Any] | None = None,
) -> str:
    ctx = Ctx(
        cfg, seg, digest, turns=turns[0] if turns else None, turns_total=turns[1] if turns else 0
    )
    ranked = sorted(kinds or learnkinds.KINDS, key=lambda kind: kind.STATE_RANK)
    body = [kind.state(ctx) for kind in ranked if kind.STATE_RANK < STATE_TAIL]
    parts = [kind.state(ctx) for kind in ranked if kind.STATE_RANK >= STATE_TAIL]
    tail = "\n\n".join(text for text in parts if text)
    return extract_prompt.vault_state([text for text in body if text], tail)


def guarded(cfg: config.Config, kind: str, sections: dict[str, str], call: Any) -> None:
    try:
        call()
    except TimeoutError:
        sections[kind] = "dropped:vault lock busy"
    except Exception as exc:
        store.log_error(cfg, f"card-learn.{kind}", exc)
        sections[kind] = f"dropped:error:{type(exc).__name__}"


def log_cites(cfg: config.Config, seg: Segment, data: dict[str, Any]) -> None:
    evidence = [
        item["evidence"]
        for items in data.values()
        if isinstance(items, list)
        for item in items
        if isinstance(item, dict) and isinstance(item.get("evidence"), str)
    ]
    with contextlib.suppress(OSError):
        usageio.append(cfg.state, seg.sid, usageio.cited_rels(cfg, evidence), "cite")


def proposed_count(value: object) -> int:
    """How many items the model returned for one kind (a lone object counts as one)."""
    if isinstance(value, list):
        return len(value)
    return 1 if isinstance(value, dict) and value else 0


def apply(
    cfg: config.Config,
    seg: Segment,
    raw: str | None,
    digest: str,
    card_files: list[str],
    now: float | None = None,
    turns: tuple[list[tuple[int, str]], int] | None = None,
    run: str | None = None,
    commands: list[tuple[str, bool]] | None = None,
    searches: list[Search] | None = None,
    ran: list[Ran] | None = None,
    failures: list[tuple[str, str]] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    ctx = Ctx(
        cfg,
        seg,
        digest,
        card_files,
        now or time.time(),
        turns=turns[0] if turns else None,
        turns_total=turns[1] if turns else 0,
        run=run or "card-" + secrets.token_hex(4),
        commands=commands or [],
        searches=searches or [],
        ran=ran or [],
        failures=failures or [],
    )
    ctx.result["run"] = ctx.run
    try:
        ctx.result["overflow_candidates"] = overflowio.propose(cfg, "session-end", ctx.now)
    except Exception as exc:
        store.log_error(cfg, "card-learn.overflow", exc)
    sections = dict.fromkeys(learnkinds.KEYS, "none")
    ctx.result["extract_error"] = None
    try:
        data = extract.parse_extract(raw)
    except ValueError as exc:
        ctx.result["extract_error"] = str(exc)
        return ctx.result, dict.fromkeys(learnkinds.KEYS, f"dropped:{exc}")
    log_cites(cfg, seg, data)
    ctx.result["proposed"] = {
        kind.KEY: proposed_count(data.get(kind.KEY)) for kind in learnkinds.KINDS
    }
    for kind in learnkinds.KINDS:
        if kind.KEY in data and not isinstance(data[kind.KEY], kind.SHAPE):
            sections[kind.KEY] = "dropped:invalid"
    for kind in learnkinds.KINDS:
        if not kind.LOCKED:
            guarded(cfg, kind.KEY, sections, lambda kind=kind: kind.apply(ctx, data, sections))
    try:
        ctx.result["trigger_candidates"] = knowledgetriggers.propose(ctx)
    except Exception as exc:
        store.log_error(cfg, "card-learn.knowledge-triggers", exc)
    procgate.prepare(ctx, data)
    with contextlib.ExitStack() as stack:
        locked = [kind for kind in learnkinds.KINDS if kind.LOCKED]
        try:
            stack.enter_context(cardwrite.vault_lock(cfg))
        except TimeoutError:
            for kind in locked:
                if data.get(kind.KEY) and sections[kind.KEY] == "none":
                    sections[kind.KEY] = "dropped:vault lock busy"
            return ctx.result, sections
        for kind in locked:
            guarded(cfg, kind.KEY, sections, lambda kind=kind: kind.apply(ctx, data, sections))
    return ctx.result, sections
