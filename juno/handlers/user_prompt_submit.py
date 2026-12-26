from typing import Any

from juno import config, hookcore
from juno.adapters import (
    itemgate,
    ledgerio,
    recall,
    repos,
    shadowio,
    status,
    store,
    topicsio,
    voiceio,
)
from juno.adapters.vaultview import DiskVault
from juno.core import correctioncue, fold, inject, pinned, prompts, replylang
from juno.core.ledger import Segment
from juno.core.redact import chunks, redact
from juno.handlers import delivery
from juno.handlers.common import capture_title, main_session, output, payload_cwd

NOSAVE_SET_LINE = (
    "Juno: [nosave] is set for this segment: nothing is written to the vault and no handoff "
    "card is made."
)
NOSAVE_MENTION_LINE = (
    "Juno: [nosave] was mentioned but not set; it counts only as the first or last word of a "
    "message."
)
CUE_LINE = (
    "If the user is correcting you or stating how you should work from now on, add it with "
    "`juno rule add` using their exact words. Descriptions of how a team, a tool or another "
    "person works are not rules."
)


def store_prompt(
    cfg: config.Config,
    seg: Segment,
    prompt_id: object,
    typed: str,
    tickets: list[str],
    nosave: bool,
    decided: bool = False,
    cut: bool = False,
) -> None:
    pid = str(prompt_id or "-")[:64]
    matcher = repos.tickets_from(cfg)
    for i, piece in enumerate(chunks(typed)):
        rec: dict[str, Any] = {"ev": "prompt", "pid": pid, "part": i, "text": piece}
        if i == 0:
            rec.update(
                tickets=tickets[:20],
                cmd_tickets=matcher.command_tickets(typed)[:20],
                nosave=nosave,
                **({"cue": True} if decided else {}),
                **({"cut": True} if cut else {}),
            )
        ledgerio.record(cfg, seg, rec)


def nosave_notice(seg: Segment, own: str, nosave: bool) -> str:
    if seg.nosave:
        return ""
    if nosave:
        return NOSAVE_SET_LINE
    return NOSAVE_MENTION_LINE if prompts.nosave_mentioned(own) else ""


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    if not main_session(payload):
        return None
    try:
        return handle_prompt(payload, cfg)
    except OSError as exc:
        if not hookcore.state_unwritable(cfg, exc):
            raise
        ledgerio.mark_unrecorded(cfg, payload.get("session_id"))
        store.log_error(cfg, "user_prompt_submit", exc)
        seg = ledgerio.fold(cfg, payload.get("session_id"))
        text = "\n\n".join(t for t in (pins_for(cfg, seg), hookcore.STATE_LINE) if t)
        return output(cfg, "UserPromptSubmit", text)


def pins_for(cfg: config.Config, seg: Segment) -> str:
    return pinned.pinned_block(
        DiskVault(cfg),
        list(seg.repos),
        list(seg.topics_fired),
        min(cfg.get_int("caps", "pinned_rules_chars"), cfg.get_int("caps", "hook_output_chars")),
    )


def lang_line(cfg: config.Config, seg: Segment) -> str:
    """Once per drift the Stop hook logged: ask for the expected reply language."""
    want = seg.lang_due
    if not want or not cfg.reply_language():
        return ""
    ledgerio.record(cfg, seg, {"ev": "lang_note"})
    return replylang.note(want)


def handle_prompt(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    sid = payload.get("session_id")
    prompt = payload.get("prompt")
    prompt = fold.nfc(prompt) if isinstance(prompt, str) else ""
    seg = ledgerio.fold(cfg, sid)
    capture_title(cfg, seg, payload)
    view = DiskVault(cfg)
    cap = cfg.get_int("caps", "hook_output_chars")
    pins = pins_for(cfg, seg)
    drift = lang_line(cfg, seg)
    if prompts.is_learn_command(prompt):
        ledgerio.record(cfg, seg, {"ev": "learn_cmd", "pid": payload.get("prompt_id")})
    if prompts.invoked_skill(prompt):
        ledgerio.record(cfg, seg, {"ev": "proc_used", "slug": prompts.invoked_skill(prompt)})
    command = prompts.typed_command(prompt)
    synthetic = prompts.is_synthetic(prompt)
    if command:
        turn = seg.turns + (not synthetic)  # a typed one is part of the turn recorded below
        call = {"ev": "skill", "name": command, "by": "user", "turn": turn}
        if prompts.expanded_command(prompt):  # Claude Code knows it; a typed `/word` may be prose
            call["known"] = True
        ledgerio.record(cfg, seg, call)
    if synthetic:
        status.update(cfg, seg)
        head = "\n\n".join(t for t in (pins, drift) if t)
        return output(cfg, "UserPromptSubmit", head) if head else None
    own = prompts.user_text(prompt) if prompt.strip() else prompt
    typed = redact(prompts.strip_pastes(own))
    tickets = repos.tickets_from(cfg).find(typed)
    nosave = prompts.nosave_set(own)
    notice = nosave_notice(seg, own, nosave)
    preset = cfg.get_str("language", "preset")
    decided = fold.has_cue(typed, cfg.language_list("decision_cues"), preset)
    pid, cut = payload.get("prompt_id"), prompts.has_paste(own)
    store_prompt(cfg, seg, pid, typed, tickets, nosave, decided, cut)
    corrects = correctioncue.addresses_assistant(
        typed, cfg.language_list("correction_cues"), preset
    )
    cue = CUE_LINE if corrects else ""
    voice = voiceio.on_prompt(cfg, seg, typed, nosave)
    budget = (
        cap
        - (len(pins) + 2 if pins else 0)
        - (len(drift) + 2 if drift else 0)
        - len(cue)
        - 2
        - (len(notice) + 2 if notice else 0)
        - (len(voice) + 2 if voice else 0)
    )
    before = set(seg.packs)
    delivered = delivery.deliver_packs(
        cfg,
        view,
        seg,
        list(dict.fromkeys([("ticket", k) for k in tickets] + delivery.deferred_packs(seg))),
        budget,
        typed,
    )
    topic_text = topicsio.for_text(
        cfg, sid, None, typed, budget - len(delivered) - 2, view, hook="UserPromptSubmit",
        cwd=payload_cwd(payload), known=list(seg.repos),
    )  # fmt: skip
    left = budget - len(delivered) - len(topic_text) - 4
    recalled = recall.block(cfg, typed, left) if main_session(payload) else ""
    topicsio.failing_open(
        cfg, "note_recall", lambda: itemgate.note_recall(cfg, sid, recalled), None
    )
    status.update(cfg, seg)
    shadowio.observe(cfg, seg, view, typed, own, nosave, tickets, before, delivered)
    parts = (pins, drift, notice, cue, voice, delivered, topic_text, recalled)
    text = "\n\n".join(t for t in parts if t)
    return output(cfg, "UserPromptSubmit", inject.trim(text, cap, "the vault"))
