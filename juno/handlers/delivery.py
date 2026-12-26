import dataclasses
from typing import Any

from juno import config
from juno.adapters import armsio, ledgerio, nextio, shadowio
from juno.core import packs, trim
from juno.core.ledger import Segment
from juno.core.packs import Caps, Card, NextPlan, Wanted
from juno.core.view import VaultView

DEFERRED = " Its full pack follows with the next prompt."


def ranked_on(cfg: config.Config, sid: str) -> bool:
    side = armsio.side_of(cfg, sid, "ranked")
    return side == "on" if side else cfg.get_bool("packs", "ranked_trim")


def deferred_packs(seg: Segment) -> Wanted:
    """Packs a hook gave only as a pointer for lack of room, oldest first. A ticket the segment
    is not attributed to stays a pointer (a ledger from before #118 can hold one)."""
    out: Wanted = []
    for pack_key, mode in seg.packs.items():
        kind, _, key = pack_key.partition(":")
        if mode == "pointer" and key and (kind != "ticket" or key in seg.tickets):
            out.append((kind, key))
    return out


def deliver_packs(
    cfg: config.Config,
    view: VaultView,
    seg: Segment,
    wanted: Wanted,
    budget: int,
    query: str = "",
    record: bool = True,
) -> str:
    """The packs that fit `budget`, full or as a pointer, each recorded in the ledger (`record`
    false: doctor's dry render). A pack with no room even for its pointer is still recorded as a
    deferred pointer, so the next prompt delivers it."""
    caps = Caps.from_config(cfg)
    side = armsio.side_of(cfg, seg.sid, "linked")
    if side:
        caps = dataclasses.replace(caps, linked=side == "on")
    next_side = armsio.side_of(cfg, seg.sid, "next")
    stored = nextio.load(cfg) if next_side else {}
    ranking = trim.Ranking(query, ranked_on(cfg, seg.sid))
    parts: list[str] = []
    used = 0
    cards: list[Card] | None = None
    shown: set[str] = set()
    for kind, key in wanted:
        pack_key = f"{kind}:{key}"
        prior = seg.packs.get(pack_key)
        # A pointer given for lack of room is a deferral: the full pack follows with the next
        # hook that has room. A pointer given at the full-pack cap stays the answer.
        if prior == "full" or (prior == "pointer" and seg.full_packs >= caps.max_full_packs):
            continue
        cards = packs.all_cards(view) if cards is None else cards
        plan = (
            NextPlan({k: nextio.block(v) for k, v in stored.items()}, next_side == "on")
            if next_side
            else None
        )
        text = packs.render_pack(view, caps, kind, key, cards, shown, plan, ranking)
        if not text:
            continue
        mode = "full"
        deferred = False
        if seg.full_packs >= caps.max_full_packs or used + len(text) + 2 > budget:
            if prior == "pointer":
                continue
            deferred = seg.full_packs < caps.max_full_packs
            text, mode = packs.pack_pointer(view, kind, key), "pointer"
            if deferred:
                text += DEFERRED
            if used + len(text) + 2 > budget:
                if deferred and record:
                    ledgerio.record(
                        cfg, seg, {"ev": "pack", "key": pack_key, "mode": mode, "shown": False}
                    )
                continue
        parts.append(text)
        used += len(text) + 2
        event: dict[str, Any] = {"ev": "pack", "key": pack_key, "mode": mode}
        # A deferred pointer shows no linked file; its full pack records them once (eval).
        nb = [] if deferred else view.linked_paths(kind, key, packs.own_files(kind, key))
        if nb:
            event["nb"] = nb
        if mode == "full" and plan and plan.seg:
            held = not plan.show or f"[Next · {plan.seg}]" not in text
            event["next_held" if held else "next_shown"] = plan.seg
        if record:
            ledgerio.record(cfg, seg, event)
    if record:
        shadowio.append_trim(cfg, seg, ranking.on, ranking.log)
    return "\n\n".join(parts)
