from typing import Any, TypeGuard

from juno.adapters import gate, procpool, procrunio, store, triggervet, vaultview
from juno.adapters.learnkinds.base import Ctx, Placed, commit, list_md, status_of, today
from juno.core import (
    privacy,
    procasks,
    procfmt,
    procids,
    procmatch,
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
MAX_ASKED = 3  # items that only bring phrases to a procedure that ran, per card


def instructions(ctx: Ctx) -> list[str]:
    return [
        '- "procedures": at most 1 {"slug", "title", "steps", "triggers", "repos"}: a repeatable '
        "step sequence that worked in this segment and will be needed again (a build or render "
        "pipeline, a release, a deploy check, a migration). A multi-step flow this segment built "
        "and verified working counts as repeatable unless the user said it is one-off. "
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
        "ran in other sessions too: write it when it worked here, unless a procedure covers it. "
        '"asks" (optional, 0-4): how the user asked for this flow, 2-6 words each, copied word '
        "for word from a typed user prompt in the language they typed; only words they would "
        "use again to start it: no person names, ticket keys, paths or numbers. "
        'For a procedure listed under "Ran clean in this segment" that the user started in words '
        'its phrases lack, add an item with only {"slug", "asks"}, on top of the 1 above: nothing '
        "else of it changes."
    ]


def state(ctx: Ctx) -> str:
    names = [n[:-3] for n in list_md(ctx.cfg, "procedures")]
    found = "Procedure files: " + (", ".join(names) or "-")
    clean = [slug for slug in procrunio.ran_clean(ctx.cfg, ctx.seg.sid) if slug in names]
    if not clean:
        return found
    asks = {s: procfmt.asks_of(live_fields(ctx, s)) for s in clean}
    shown = [s + (f" (phrases: {'; '.join(asks[s])})" if asks[s] else "") for s in clean]
    return found + "\nRan clean in this segment: " + ", ".join(shown)


def live_text(ctx: Ctx, slug: str) -> str:
    """The procedure's text, `""` when it is missing, hidden, private or archived."""
    rel = f"procedures/{slug}.md"
    text = store.read_text(gate.vault_file(ctx.cfg, rel))
    hidden = vaultfmt.hidden_reason(rel, text, vaultview.read_retired(ctx.cfg.state))
    return "" if hidden else text


def live_fields(ctx: Ctx, slug: str) -> vaultfmt.Fields:
    return vaultfmt.parse_frontmatter(live_text(ctx, slug))[0]


def phrases(ctx: Ctx, raw: object, old: list[str], slug: str) -> list[str]:
    """`old` with the phrases the user typed in this segment (`procasks`, #132)."""
    cfg = ctx.cfg
    limits = procasks.Limits(
        cfg.get_str("language", "preset"),
        cfg.language_list("stopwords"),
        triggervet.stoplist(cfg),
        cfg.get_list("privacy", "names"),
        cfg.privacy_prefixes(),
    )
    new = procasks.accepted(raw, list(ctx.seg.prompts.values()), limits)
    return procasks.merged(old, new, procrunio.ask_counts(cfg, slug), limits.preset)


def asks_only(item: object) -> TypeGuard[dict[str, Any]]:
    return isinstance(item, dict) and "asks" in item and not item.get("steps")


def place_asks(ctx: Ctx, item: dict[str, Any]) -> tuple[Placed | None, str | None]:
    """New phrases for a procedure that ran clean in this segment; its steps, `updated` day and
    earned state stay."""
    slug = text_field(item.get("slug"))
    if slug not in procrunio.ran_clean(ctx.cfg, ctx.seg.sid):
        return None, "asks"
    text = live_text(ctx, slug)
    old = procfmt.asks_of(vaultfmt.parse_frontmatter(text)[0])
    asks = phrases(ctx, item.get("asks"), old, slug)
    if not text or asks == old:
        return None, "asks"
    new = writegate.with_field(text, "asks", procfmt.asks_value(asks))
    try:
        writegate.check_length(new, "procedure")
    except Refused:
        return None, "asks"
    return Placed(f"procedures/{slug}.md", new, "procedure", notes=(slug,)), None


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
        "asks": item.get("asks"),
        "ids": ids,
    }


def carried(found: dict[str, Any], slug: str, old: str) -> dict[str, Any]:
    """The new item under the existing slug, keeping what the existing file has and the model
    did not see: its triggers, repos, `when`, pitfalls and checks, where the item brings none."""
    fields, body = vaultfmt.parse_frontmatter(old)
    had = {
        "triggers": [str(v) for v in as_list(fields.get("triggers"))],
        "repos": [str(v) for v in as_list(fields.get("repos"))],
        "when": str(fields.get("when") or ""),
        "pitfalls": procfmt.section(body, "Pitfalls"),
        "checks": procfmt.section(body, "Verification"),
    }
    return {**found, "slug": slug, **{k: v for k, v in had.items() if not found.get(k)}}


def place(ctx: Ctx, found: dict[str, Any]) -> tuple[Placed | None, str | None]:
    cfg = ctx.cfg
    rel = f"procedures/{found['slug']}.md"
    old = store.read_text(gate.vault_file(cfg, rel))
    if not old:
        mine = procmatch.Proc([found["title"], *found["steps"]], found["repos"], found["triggers"])
        near = procmatch.nearest(mine, procpool.pool(cfg, found["slug"]))
        if near and near.reason != "words":
            ctx.result["procedure_alike"] = near.slug  # the same commands, maybe another flow:
            return None, "alike"  # never overwritten on that alone
        if near:  # a copy under a new slug updates the one the vault has (#82)
            rel = f"procedures/{near.slug}.md"
            old = store.read_text(gate.vault_file(cfg, rel))
            found = carried(found, near.slug, old)
    if old and vaultfmt.hidden_reason(rel, old, vaultview.read_retired(cfg.state)):
        return None, "path"
    try:
        title = gate.scan_line(cfg, found["title"], "title")
        steps = [gate.scan_line(cfg, s, "step") for s in found["steps"]]
        when = gate.scan_line(cfg, found["when"], "when", 200) if found["when"] else ""
        pitfalls = [gate.scan_line(cfg, v, "pitfall", 200) for v in found["pitfalls"]]
        checks = [gate.scan_line(cfg, v, "verify", 200) for v in found["checks"]]
        fields = vaultfmt.parse_frontmatter(old)[0] if old else {}
        origin, was, pinned = procfmt.kept(fields)
        asks = phrases(ctx, found.get("asks"), procfmt.asks_of(fields), found["slug"])
        ids = found.get("ids") or {}
        ran = [procids.restore(v, ids) for v in steps], [procids.restore(v, ids) for v in checks]
        now = "test" if procverify.tested(*ran, ctx.commands) else "none"
        text = procfmt.procedure_text(
            title, today(), ctx.seg.seg8, steps, found["triggers"], found["repos"],
            origin=origin, verified=procfmt.rewritten(was, now),
            when=when, pitfalls=pitfalls, checks=checks, pinned=pinned, asks=asks,
        )  # fmt: skip
        writegate.check_length(text, "procedure")
    except Refused:
        return None, "private"
    return Placed(rel, text, "procedure", notes=(found["slug"],)), None


def propose(ctx: Ctx, data: dict[str, Any]) -> tuple[list[Placed], dict[str, int]]:
    items = as_list(data.get(KEY))
    if not items:
        return [], {}
    out: list[Placed] = []
    dropped: dict[str, int] = {}
    whole = [item for item in items if not asks_only(item)][:1]
    for item in [*whole, *[item for item in items if asks_only(item)][:MAX_ASKED]]:
        placed: Placed | None = None
        if asks_only(item):
            placed, problem = place_asks(ctx, item)
        else:
            problem, found = check(ctx, item)
            if not problem:
                placed, problem = place(ctx, found)
        if placed and placed.rel not in {p.rel for p in out}:
            out.append(placed)
        if problem:
            dropped[problem] = dropped.get(problem, 0) + 1
    return out, dropped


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
