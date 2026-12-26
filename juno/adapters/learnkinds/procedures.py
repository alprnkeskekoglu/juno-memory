from typing import Any

from juno.adapters import gate, proccurator, procgate, procpool, procroute, vaultview
from juno.adapters.learnkinds.base import Ctx, Placed, commit, status_of, today
from juno.core import (
    privacy,
    procfmt,
    procids,
    procverify,
    topics,
    trigshape,
    vaultfmt,
    writegate,
)
from juno.core.errors import Refused
from juno.core.textchecks import SECOND_PERSON_RE, as_list, text_field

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
        "pipeline, a release, a deploy check, a migration). Propose it also when it ran only once: "
        "Juno holds a new flow back and writes it when it works again on another day. Leave out "
        "a flow the user called one-off and one that serves a single ticket or fix. "
        '"slug": lowercase words joined by `-`. "title": 5-80 chars. "steps": 2-12 strings of '
        "5-200 chars. At least 2 steps, and at least half of them, name a command, file name or "
        "path (a token with a digit or one of `/ . _ -`) that this segment ran or that appears "
        "verbatim in the digest; plain steps between them are fine. Only a flow whose commands "
        "ended working: a step whose last run failed drops the procedure. "
        "A flow of one repo counts (a QA round, a deploy, a re-seed): name the repo in "
        '"repos"; only a single start or test command belongs in the project profile instead. '
        '"triggers": 0-5 whole words or commands that mark when it applies, at least one of '
        "them specific (a script or command name, a path, a hyphenated name, a two-word phrase), "
        'never only plain words. "repos": segment repos it is specific to, or []. '
        "No `·`, no secrets, no second person. Write `<placeholders>` for run-specific values "
        "(ids, timestamps) and repo-relative script paths, never a literal run id or an absolute "
        "home path. Skip what the existing procedure files already cover; a flow one of them "
        "covers keeps its slug. "
        'Optional: "when" (one line, 20-200 chars: when the flow applies), "pitfalls" (0-5 '
        "lines: a failure this segment hit and the fix that worked), "
        '"verification" (0-3 lines: how to tell the flow worked). A flow under "Repeated flows" '
        "ran in other sessions too: propose it when it worked here, unless a procedure covers it."
    ]


def state(ctx: Ctx) -> str:
    names = list(procpool.pool(ctx.cfg))  # an archived one covers nothing (#82)
    return "Procedure files: " + (", ".join(names) or "-")


def check(ctx: Ctx, item: object) -> tuple[str | None, dict[str, Any]]:
    if not isinstance(item, dict):
        return "invalid", {}
    slug, title = text_field(item.get("slug")), text_field(item.get("title"))
    raw = item.get("steps")
    if not (isinstance(raw, list) and MIN_STEPS <= len(raw) <= MAX_STEPS):
        return "invalid", {}
    literal = [text_field(s) for s in raw]
    steps, ids = procids.generalised(literal)  # a repeated run id as `<run-id>` (#92)
    title = procids.substitute(title, ids)
    if not topics.SLUG_RE.match(slug) or not TITLE_CHARS[0] <= len(title) <= TITLE_CHARS[1]:
        return "invalid", {}
    for text in (title, *steps):
        if "·" in text or "[[" in text or SECOND_PERSON_RE.search(text):
            return "invalid", {}
    if any(not STEP_CHARS[0] <= len(s) <= STEP_CHARS[1] for s in steps):
        return "invalid", {}
    problem = procverify.verdict(  # on the literal steps: the verdict the id would get
        literal,
        ctx.commands,
        ctx.digest or "",
        ctx.cfg.get_int("procedures", "min_grounded"),
        ctx.cfg.get_float("procedures", "grounded_share"),
    )
    if problem:
        head = f"{title} | {procverify.first_ungrounded(literal, ctx.commands, ctx.digest or '')}"
        if privacy.scan(head) is None:
            ctx.result["procedure_dropped_head"] = head[:200]
        return problem, {}
    given = item.get("triggers")
    if given is not None and not (
        isinstance(given, list) and all(isinstance(v, str) for v in given)
    ):
        return "trigger", {}
    preset = ctx.cfg.get_str("language", "preset")
    triggers = topics.split_triggers(",".join(str(v) for v in as_list(given)), preset)
    if len(triggers) > MAX_TRIGGERS or any(topics.trigger_problem(t) for t in triggers):
        return "trigger", {}
    if trigshape.plain_only_problem(triggers):
        return "trigger", {}
    known = {r.casefold(): r for r in ctx.seg.repos}
    named = [
        known[str(r).casefold()] for r in as_list(item.get("repos")) if str(r).casefold() in known
    ]
    when = procids.substitute(text_field(item.get("when")), ids)
    pitfalls = [procids.substitute(text_field(v), ids) for v in as_list(item.get("pitfalls"))]
    checks = [procids.substitute(text_field(v), ids) for v in as_list(item.get("verification"))]
    low, high = procfmt.WHEN_CHARS
    if (when and not low <= len(when) <= high) or len(pitfalls) > procfmt.MAX_PITFALLS:
        return "invalid", {}
    if len(checks) > procfmt.MAX_CHECKS or any(
        not 5 <= len(v) <= 200 or "·" in v or SECOND_PERSON_RE.search(v) for v in pitfalls + checks
    ):
        return "invalid", {}
    return None, {
        "slug": slug,
        "title": title,
        "steps": steps,
        "triggers": triggers,
        "repos": list(dict.fromkeys(named)),
        "when": when,
        "pitfalls": pitfalls,
        "checks": checks,
        "ids": ids,
    }


def place(ctx: Ctx, found: dict[str, Any]) -> tuple[Placed | None, str | None]:
    """The file the item is written to now, or why not: a new flow waits (`candidate`) until it
    repeats, and none is written that an installed skill covers (#131)."""
    way = procroute.route(ctx, found)
    if way.problem:
        return None, way.problem
    placed, problem = rendered(ctx, way)
    back = procroute.RESTORED_KEY in ctx.result
    if placed and (way.fresh or back):  # one that comes back has repeated long ago
        problem = procgate.judge(ctx, way.found, placed.text, repeat=way.fresh)
        if problem:
            ctx.result.pop(procroute.RESTORED_KEY, None)
    return (None, problem) if problem else (placed, None)


def rendered(ctx: Ctx, way: procroute.Route) -> tuple[Placed | None, str | None]:
    cfg = ctx.cfg
    found, old = way.found, way.old
    rel = f"procedures/{found['slug']}.md"
    kept = procroute.unarchived(old)  # an archived file only gets here to come back
    if old and vaultfmt.hidden_reason(rel, kept, vaultview.read_retired(cfg.state)):
        ctx.result.pop(procroute.RESTORED_KEY, None)
        return None, "path"
    if way.text:
        return Placed(rel, way.text, "procedure", notes=(found["slug"],)), None
    try:
        title = gate.scan_line(cfg, found["title"], "title")
        steps = [gate.scan_line(cfg, s, "step") for s in found["steps"]]
        when = gate.scan_line(cfg, found["when"], "when", 200) if found["when"] else ""
        pitfalls = [gate.scan_line(cfg, v, "pitfall", 200) for v in found["pitfalls"]]
        checks = [gate.scan_line(cfg, v, "verify", 200) for v in found["checks"]]
        origin, was, pinned = procfmt.kept(vaultfmt.parse_frontmatter(old)[0] if old else {})
        ids = found.get("ids") or {}
        ran = [procids.restore(v, ids) for v in steps], [procids.restore(v, ids) for v in checks]
        now = "test" if procverify.tested(*ran, ctx.commands) else "none"
        text = procfmt.procedure_text(
            title, today(), ctx.seg.seg8, steps, found["triggers"], found["repos"],
            origin=origin, verified=procfmt.rewritten(was, now),
            when=when, pitfalls=pitfalls, checks=checks, pinned=pinned,
        )  # fmt: skip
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
    if placed and procroute.RESTORED_KEY in ctx.result:
        proccurator.touch(ctx.cfg, *placed[0].notes)  # a fresh signal: not archived again tomorrow


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    if not as_list(data.get(KEY)):
        return
    placed, dropped = propose(ctx, data)
    write(ctx, placed)
    reason = next(iter(dropped), None)
    if procgate.settle(ctx, sections):
        sections[KEY], reason = procfmt.CANDIDATE, None
    else:
        sections[KEY] = status_of(1, len(placed), dropped)
    written = [slug for item in placed for slug in item.notes]
    ctx.result[KEY] = {"written": written, "dropped": reason}
