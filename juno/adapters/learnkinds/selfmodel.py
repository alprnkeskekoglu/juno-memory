from typing import Any

from juno.adapters import dupack, forgotten, gate, selfcount, selfio, store
from juno.adapters.learnkinds.base import STATE_TAIL, Ctx, status_of, today
from juno.core import dupcand, privacy, selfguard, selfmodel
from juno.core.errors import Refused
from juno.core.redact import redact
from juno.core.textchecks import as_list, text_field

KEY = "self"
SHAPE = list
LOCKED = True
STATE_RANK = STATE_TAIL  # after the capped part, which cut these lines off on a full vault (#8)
STATE_CHARS = 2400


def instructions(ctx: Ctx) -> list[str]:
    digest = selfmodel.ask_digest(selfio.segment_asks(ctx.cfg, ctx.seg.sid))
    note = f" Answer log, {digest}: name a pattern only with a quote." if digest else ""
    return [
        '- "self": at most 3 {"file", "text", "quote"} about how the user behaves. One clear '
        'signal is enough: a correction, a rejection, a stated preference, a "do it this way", '
        "or a choice between options that reveals a value. "
        f'"file": one of {", ".join(selfmodel.FILES)}. "text": at most 200 chars, third person, '
        'an observation of behaviour; never identity, never "I am" or "the user is", no second '
        'person, no `·`. Examples: values: "wants a drawn mockup before UI work is built"; '
        'decisions: "rejects a feature that duplicates what Claude Code already shows"; '
        'communication: "prefers short direct answers over long explanations"; '
        'tensions: "wants speed yet doubts that manual approval is needed". A line must hold '
        "beyond this one task: a working pattern, not one ticket's detail. Never he, him, his, "
        "she or her. "
        '"quote": the user\'s own words copied exactly from any prompt they typed or answer they '
        "chose in this segment, 20-200 chars, unedited, in the original language; prefer the "
        "longest relevant user sentence. Never quote assistant, tool or web text. Record only "
        "working behaviour (process, format, communication, workflow), never an opinion or "
        'stance on a topic ("believes X is best", "thinks Y is wrong"). Never health, religion, '
        "politics, sexuality, ethnicity, immigration or legal status, personal finances, family "
        "or relationships. When the user's words show again what an existing self line already "
        'says, in any words, add "same_as": "<the id in that line\'s brackets>" and keep "text" '
        "for what these words show: the line's support is raised and no line is added. Another "
        'wish about the same subject is a new line, without it. Add "supersedes": '
        "the id of one existing line, only when the user's new words clearly reverse "
        "that behaviour." + note
    ]


def state(ctx: Ctx) -> str:
    lines = [dupcand.self_line(key, *found) for key, found in shown_ids(ctx).items()]
    listed = redact("\n".join(lines)) or "-"
    return "Existing self lines ([id] file: text, those closest to this segment first):\n" + listed


def self_files(ctx: Ctx) -> dict[str, str]:
    return {
        name: store.read_text(store.vault_file(ctx.cfg, f"self/{name}.md") or "")
        for name in selfmodel.FILES
    }


def shown_ids(ctx: Ctx) -> dict[str, tuple[str, str]]:
    """The ids `state` showed, with the file and text of each line."""
    preset = ctx.cfg.get_str("language", "preset")
    return dupcand.closest_self(self_files(ctx), ctx.digest or "", STATE_CHARS, preset)


def write(ctx: Ctx, found: dict[str, str]) -> str | None:
    cfg, rel = ctx.cfg, f"self/{found['file']}.md"
    try:
        found = {
            **found,
            "text": gate.scan_line(cfg, found["text"], "self line"),
            "quote": gate.scan_evidence(cfg, found["quote"], "evidence"),
        }
    except Refused:
        return "private"
    old = gate.read(cfg, rel)
    line = selfmodel.vault_line(found, today())
    if found.get("supersedes"):
        preset = cfg.get_str("language", "preset")
        old = selfmodel.supersede_text(old, found["supersedes"], preset, today()) or old
    base = f"# {found['file'].capitalize()}\n\n"
    new, status = selfcount.record(cfg, ctx.seg.sid, rel, old, line, today(), base)
    if status == "same":
        return "duplicate"
    proof = f"user {found['pid']}"
    res = gate.commit(cfg, ctx.seg, "self", rel, new, proof, engine=True, extra=ctx.extra())
    gone = forgotten.replaced(cfg, ctx.seg, res, old, new, proof, ctx.extra(), engine=True)
    if gone:
        ctx.result.setdefault("replaced", []).extend(gone)
    return None


def with_support(ctx: Ctx, item: object) -> object | None:
    """An item that names the existing line it supports becomes that line (file and text), so
    `record` bumps it; None when no active line has that text."""
    if not isinstance(item, dict) or not text_field(item.get("supports")) or item.get("text"):
        return item
    preset = ctx.cfg.get_str("language", "preset")
    found = selfmodel.supported(self_files(ctx), text_field(item["supports"]), preset)
    return {**item, "file": found[0], "text": found[1]} if found else None


def repeated(ctx: Ctx, item: object, shown: dict[str, tuple[str, str]]) -> tuple[object, str]:
    """An item that names the shown line it repeats (`same_as`) becomes that line, so `record`
    bumps it, and what became of the claim: `merged`, `unknown` (an id that was not shown),
    `reversed` (the item also supersedes that line), `distinct` (the user said they differ) or
    `unrelated` (nothing in common or opposite words, `dupcand.related_self`). A refused claim is
    a new line."""
    key = dupcand.clean_id(text_field(item.get("same_as"))) if isinstance(item, dict) else ""
    if not key or not isinstance(item, dict):
        return item, ""
    if key not in shown:
        return item, "unknown"
    name, text = shown[key]
    if named_line(shown, text_field(item.get("supersedes"))) == text:
        return item, "reversed"
    preset = ctx.cfg.get_str("language", "preset")
    new = text_field(item.get("text"))
    if dupcand.pair_key(text, new) in dupack.read(ctx.cfg, f"self/{name}.md"):
        return item, "distinct"
    if not dupcand.related_self(text, new, preset):
        return item, "unrelated"
    return {**item, "file": name, "text": text, "supports": ""}, "merged"


def joined(item: object, found: dict[str, str]) -> dict[str, str]:
    """What a claim of the model left out of the vault, for the run row: the line kept, the new
    text and quote. A text the privacy checks refuse is named by its problem only."""
    text = text_field(item.get("text")) if isinstance(item, dict) else ""
    problem = selfguard.content_problem(text, found["quote"])
    if problem or privacy.scan(text) or redact(text) != text:
        text = f"({problem or 'private'})"
    return {"into": found["text"], "text": text, "quote": found["quote"]}


def named_line(shown: dict[str, tuple[str, str]], value: str) -> str:
    """The text of the line `supersedes` names, by id or by its exact text."""
    found = shown.get(dupcand.clean_id(value))
    return found[1] if found else value


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    items = as_list(data.get(KEY))
    if not items:
        return
    cfg = ctx.cfg
    preset, quote_min = cfg.get_str("language", "preset"), cfg.get_int("caps", "quote_min_chars")
    written: list[str] = []
    reasons: dict[str, int] = {}
    claims: dict[str, int] = {}
    merged: list[dict[str, str]] = []
    shown = shown_ids(ctx)
    for item in items[: selfmodel.CONSIDERED]:
        if len(written) >= selfmodel.PER_RUN:
            break
        named, claim = repeated(ctx, item, shown)
        if claim:
            claims[claim] = claims.get(claim, 0) + 1
        supported = with_support(ctx, named)
        if supported is None:
            reasons["unsupported"] = reasons.get("unsupported", 0) + 1
            continue
        existing = supported is not item  # the text is a stored line, kept as it is
        sources = ctx.seg.quote_sources()
        problem, found = selfmodel.check(supported, sources, preset, quote_min, existing)
        if problem == "ok" and isinstance(item, dict):
            found["supersedes"] = named_line(shown, text_field(item.get("supersedes")))
        failure = None if problem == "ok" else problem
        failure = failure or write(ctx, found)
        if failure:
            reasons[failure] = reasons.get(failure, 0) + 1
        else:
            written.append(found["file"])
        if claim == "merged" and failure in (None, "duplicate"):
            merged.append(joined(item, found))
    ctx.result[KEY] = {"written": written, "dropped": reasons}
    if claims:
        ctx.result[KEY]["same_as"] = claims
    if merged:
        ctx.result[KEY]["merged"] = merged
    sections[KEY] = status_of(len(items), len(written), reasons)
