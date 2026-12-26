"""Which file a session-end procedure goes to (#82): the live one it updates, the archived one it
brings back, a new one, or none.

A live file under its slug, or one alike in words, is updated. Then the archived files decide
(`core/procarchive.py`), and only then does a live file that runs the same commands under other
words hold it back: an archived file may name exactly that one as the file to update.
"""

from typing import Any, NamedTuple

from juno.adapters import gate, procpool, store
from juno.adapters.learnkinds.base import Ctx
from juno.core import procarchive, procfmt, procmatch, topics, vaultfmt, writegate
from juno.core.errors import Refused
from juno.core.textchecks import as_list

MAX_STEPS = 12
RESTORED_KEY = "archived_restored"  # the run row's note that an archived file came back
RESTORED = ("status", procfmt.REASON, procfmt.COVERED_BY)


class Route(NamedTuple):
    found: dict[str, Any]  # the item under the slug it is written to
    old: str = ""  # that file's text now, "" for a new one
    problem: str | None = None
    text: str = ""  # the whole new text, when the item adds nothing to the old one
    fresh: bool = False  # a new file: `procgate` judges it first


def text_of(ctx: Ctx, slug: str) -> str:
    return store.read_text(gate.vault_file(ctx.cfg, f"procedures/{slug}.md"))


def unarchived(text: str) -> str:
    return writegate.without_fields(text, *RESTORED)


def had(old: str) -> dict[str, Any]:
    """What a file has besides title and steps, in the item's keys."""
    fields, body = vaultfmt.parse_frontmatter(old)
    return {
        "triggers": [str(v) for v in as_list(fields.get("triggers"))],
        "repos": [str(v) for v in as_list(fields.get("repos"))],
        "when": str(fields.get("when") or ""),
        "pitfalls": procfmt.section(body, "Pitfalls"),
        "checks": procfmt.section(body, "Verification"),
    }


def carried(found: dict[str, Any], slug: str, old: str) -> dict[str, Any]:
    """The new item under the existing slug, keeping what the existing file has and the model
    did not see: its triggers, repos, `when`, pitfalls and checks, where the item brings none."""
    return {**found, "slug": slug, **{k: v for k, v in had(old).items() if not found.get(k)}}


def covered(ctx: Ctx, found: dict[str, Any], slug: str) -> Route:
    """The live file that covers an archived flow, with this run's steps: it stays what it is
    (title, `when`, triggers), and gains the steps and pitfalls the run brings. One that shares no
    command with the run does the task in another way: it keeps its text and gains only the
    pitfalls, and with none to gain the flow is dropped as `archived_copy`."""
    old = text_of(ctx, slug)
    fields, body = vaultfmt.parse_frontmatter(old)
    has = {k: v for k, v in had(old).items() if v}
    new = [p for p in found["pitfalls"] if p not in has.get("pitfalls", [])]
    live = procpool.proc_of(fields, body).texts[1:]
    steps = procarchive.merged(live, found["steps"], MAX_STEPS)
    if steps is None:
        room = max(procfmt.MAX_PITFALLS - len(has.get("pitfalls", [])), 0)
        try:
            more = [gate.scan_line(ctx.cfg, p, "pitfall", 200) for p in new[:room]]
        except Refused:
            return Route(found, problem="private")
        if not more:
            return Route(found, problem="archived_copy")
        return Route({**found, "slug": slug}, old, text=procfmt.with_pitfalls(old, more))
    item = {
        **found,
        **has,
        "slug": slug,
        "title": str(fields.get("title") or found["title"]),
        "steps": steps,
        "pitfalls": [*has.get("pitfalls", []), *new][: procfmt.MAX_PITFALLS],
    }
    return Route(item, old)


def free_slug(ctx: Ctx, slug: str) -> str:
    """`slug`, or `slug-2` and on when an archived file holds it: that file stays as it is."""
    n, name = 1, slug
    while text_of(ctx, name):
        n += 1
        name = f"{slug[:36].rstrip('-')}-{n}"
        if not topics.SLUG_RE.match(name):
            return slug
    return name


def route(ctx: Ctx, found: dict[str, Any]) -> Route:
    slug = str(found["slug"])
    old = text_of(ctx, slug)
    if old and not vaultfmt.is_archived(vaultfmt.parse_frontmatter(old)[0]):
        return Route(found, old)
    mine = procmatch.Proc([found["title"], *found["steps"]], found["repos"], found["triggers"])
    live = procpool.pool(ctx.cfg)
    near = procmatch.nearest(mine, live)
    if near and near.reason == "words":  # a copy under a new slug updates the one the vault has
        old = text_of(ctx, near.slug)
        return Route(carried(found, near.slug, old), old)
    hit = procarchive.deciding(mine, procpool.archived(ctx.cfg), live)
    if hit:
        return from_archive(ctx, found, hit)
    if near:  # the same commands, maybe another flow: never overwritten on that alone
        ctx.result["procedure_alike"] = near.slug
        return Route(found, problem="alike")
    return Route({**found, "slug": free_slug(ctx, slug)}, fresh=True)


def from_archive(ctx: Ctx, found: dict[str, Any], hit: procarchive.Hit) -> Route:
    log = {"slug": found["slug"], "archived": hit.slug, "reason": hit.item.reason}
    if hit.kind == procarchive.COVERED:
        way = covered(ctx, found, hit.item.covered_by)
        name = "archived_copy" if way.problem else "archived_covered"
        ctx.result[name] = {**log, "covered_by": hit.item.covered_by}
        return way
    if hit.kind == procarchive.IDLE:
        ctx.result[RESTORED_KEY] = log
        old = text_of(ctx, hit.slug)
        if hit.near.reason == "words":  # as a live copy: the steps of the newer run
            return Route(carried(found, hit.slug, old), old)
        return Route({**found, "slug": hit.slug}, old, text=unarchived(old))
    if hit.item.covered_by:
        log["covered_by"] = hit.item.covered_by
    ctx.result["archived_copy"] = log
    return Route(found, problem="archived_copy")
