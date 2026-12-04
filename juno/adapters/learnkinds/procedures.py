from typing import Any

from juno.adapters import gate, store, vaultview
from juno.adapters.learnkinds.base import Ctx, Placed, commit, list_md, status_of, today
from juno.core import topics, vaultfmt, writegate
from juno.core.errors import Refused
from juno.core.textchecks import SECOND_PERSON_RE, anchored, as_list, text_field

KEY = "procedures"
SHAPE = list
LOCKED = True
STATE_RANK = 5
MIN_STEPS, MAX_STEPS = 2, 12
STEP_CHARS = (5, 200)
TITLE_CHARS = (5, 80)
MAX_TRIGGERS = 5


def instructions(ctx: Ctx) -> list[str]:
    return [
        '- "procedures": at most 1 {"slug", "title", "steps", "triggers", "repos"}: a repeatable '
        "step sequence that worked in this segment and will be needed again (a build or render "
        "pipeline, a release, a deploy check, a migration). A multi-step flow this segment built "
        "and verified working counts as repeatable unless the user said it is one-off. "
        '"slug": lowercase words joined by `-`. "title": 5-80 chars. "steps": 2-12 strings of '
        "5-200 chars; each step is either copied from a digest line, or contains a command, file "
        "name or path (a token with a digit or one of `/ . _ -`) that appears verbatim in the "
        "digest. A flow of one repo counts (a QA round, a deploy, a re-seed): name the repo in "
        '"repos"; only a single start or test command belongs in the project profile instead. '
        '"triggers": 0-5 whole words or commands that mark when it applies. "repos": segment '
        "repos it is specific to, or []. No `·`, no secrets, no second person. Skip what the "
        "existing procedure files already cover."
    ]


def state(ctx: Ctx) -> str:
    names = [n[:-3] for n in list_md(ctx.cfg, "procedures")]
    return "Procedure files: " + (", ".join(names) or "-")


def enough_anchored(steps: list[str], digest: str) -> bool:
    """At least half the steps (and two) are in the digest. All of them was too strict: a card
    digest is short, and a real vault produced 3 proposals in six weeks, none written."""
    found = sum(1 for s in steps if anchored(s, digest))
    return found >= max(MIN_STEPS, (len(steps) + 1) // 2)


def check(ctx: Ctx, item: object) -> tuple[str | None, dict[str, Any]]:
    if not isinstance(item, dict):
        return "invalid", {}
    slug, title = text_field(item.get("slug")), text_field(item.get("title"))
    raw = item.get("steps")
    if not (isinstance(raw, list) and MIN_STEPS <= len(raw) <= MAX_STEPS):
        return "invalid", {}
    steps = [text_field(s) for s in raw]
    if not topics.SLUG_RE.match(slug) or not TITLE_CHARS[0] <= len(title) <= TITLE_CHARS[1]:
        return "invalid", {}
    for text in (title, *steps):
        if "·" in text or "[[" in text or SECOND_PERSON_RE.search(text):
            return "invalid", {}
    if any(not STEP_CHARS[0] <= len(s) <= STEP_CHARS[1] for s in steps):
        return "invalid", {}
    if not enough_anchored(steps, ctx.digest or ""):
        return "unanchored", {}
    given = item.get("triggers")
    if given is not None and not (
        isinstance(given, list) and all(isinstance(v, str) for v in given)
    ):
        return "trigger", {}
    preset = ctx.cfg.get_str("language", "preset")
    triggers = topics.split_triggers(",".join(str(v) for v in as_list(given)), preset)
    if len(triggers) > MAX_TRIGGERS or any(topics.trigger_problem(t) for t in triggers):
        return "trigger", {}
    known = {r.casefold(): r for r in ctx.seg.repos}
    named = [
        known[str(r).casefold()] for r in as_list(item.get("repos")) if str(r).casefold() in known
    ]
    return None, {
        "slug": slug,
        "title": title,
        "steps": steps,
        "triggers": triggers,
        "repos": list(dict.fromkeys(named)),
    }


def place(ctx: Ctx, found: dict[str, Any]) -> tuple[Placed | None, str | None]:
    cfg = ctx.cfg
    rel = f"procedures/{found['slug']}.md"
    old = store.read_text(gate.vault_file(cfg, rel))
    if old and vaultfmt.hidden_reason(rel, old, vaultview.read_retired(cfg.state)):
        return None, "path"
    try:
        title = gate.scan_line(cfg, found["title"], "title")
        steps = [gate.scan_line(cfg, s, "step") for s in found["steps"]]
        text = topics.procedure_text(
            title, today(), ctx.seg.sid[:8], steps, found["triggers"], found["repos"]
        )
        writegate.check_length(text, "procedure")
    except Refused:
        return None, "private"
    return Placed(rel, text, "procedure", notes=(found["slug"],)), None


def propose(ctx: Ctx, data: dict[str, Any]) -> tuple[list[Placed], dict[str, int]]:
    items = as_list(data.get(KEY))
    if not items:
        return [], {}
    problem, found = check(ctx, items[0])
    placed = None
    if not problem:
        placed, problem = place(ctx, found)
    return [placed] if placed else [], {problem: 1} if problem else {}


def write(ctx: Ctx, placed: list[Placed]) -> None:
    for item in placed:
        commit(ctx, item)


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    if not as_list(data.get(KEY)):
        return
    placed, dropped = propose(ctx, data)
    write(ctx, placed)
    ctx.result[KEY] = {
        "written": [slug for item in placed for slug in item.notes],
        "dropped": next(iter(dropped), None),
    }
    sections[KEY] = status_of(1, len(placed), dropped)
