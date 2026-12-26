"""Whether a new session-end flow becomes a procedure now (#131).

It is not written while an installed skill covers it, and not before it repeated on another day
(`core/proccandidate.py`). `judge` only reads and leaves its finding on the context; `settle`
makes the writes that go with it, after the procedure itself was written: the candidate file,
and the pitfall of a covered flow that its skill does not tell.
"""

from dataclasses import dataclass, replace
from typing import Any

from juno.adapters import gate, proccandio, skillcatalog, store
from juno.adapters.learnkinds import pitfalls
from juno.adapters.learnkinds.base import Ctx
from juno.core import (
    ownruns,
    privacy,
    proccandidate,
    procfmt,
    procids,
    procmatch,
    procrun,
    procverify,
    skillcover,
    vaultfmt,
)
from juno.core.errors import Refused
from juno.core.textchecks import as_list

COVERED = "covered_by"
EVIDENCE_CHARS = 200


@dataclass
class Flow:
    """What `judge` found, for `settle`."""

    proc: procmatch.Proc
    item: proccandidate.Item | None = None  # to store: the flow has not repeated yet
    lesson: str = ""  # a pitfall the covering skill does not tell
    evidence: str = ""  # the step this segment ran that anchors it
    asks: tuple[str, ...] = ()  # the user's phrases of the earlier sessions (#132)


def prepare(ctx: Ctx, data: dict[str, Any]) -> None:
    """Read the installed skills before the run takes the vault lock: hundreds of them take
    seconds, and hooks and other sessions wait for that lock."""
    if as_list(data.get("procedures")) and not (ctx.seg.private or ctx.seg.nosave):
        ctx.skills = skillcatalog.loaded(ctx.cfg, ctx.seg.repos)


def judge(ctx: Ctx, found: dict[str, Any], text: str, repeat: bool = True) -> str | None:
    """None when the file may be written, else `candidate`, `covered_by`, `copied` (the flow is
    only in rows a fork took over from another session), or why the segment
    stores nothing. `text` is the rendered file: what a candidate keeps has passed
    the same privacy checks. Without `repeat` only the skills are asked."""
    ctx.flow = None
    if ctx.seg.private or ctx.seg.nosave:
        return "private" if ctx.seg.private else "nosave"
    fields, body = vaultfmt.parse_frontmatter(text)
    steps = procrun.steps_of(body)
    title = str(fields.get("title") or "")
    mine = procmatch.Proc([title, *steps], found["repos"], found["triggers"])
    if any(privacy.scan(t, gate.prefixes(ctx.cfg)) for t in found["triggers"]):
        return "private"  # the state file has no write gate of its own
    covering = skillcatalog.covering(ctx.cfg, ctx.skills, steps)
    if covering:
        cover, said = covering
        lessons = [p for p in procfmt.section(body, "Pitfalls") if not skillcover.says(said, p)]
        ctx.flow = Flow(mine, lesson=lessons[0] if lessons else "")
        ctx.flow.evidence = ran_step(ctx, steps, found.get("ids") or {})
        ctx.result[COVERED] = {
            "slug": found["slug"],
            "skill": cover.skill,
            "share": round(cover.share, 2),
        }
        return COVERED
    if not repeat:
        return None
    at = ownruns.sighted(steps, ctx.ran)
    if at is None:
        return procfmt.COPIED
    at = at or proccandio.worked_at(ctx.cfg, ctx.seg.sid, ctx.now)
    seen = proccandidate.alike(proccandio.load(ctx.cfg, ctx.now), mine)
    ctx.flow = Flow(mine)
    if proccandidate.repeated(seen, ctx.seg.sid, at, steps):
        ctx.flow.asks = tuple(proccandidate.asks_of(seen))
        return None
    asks = procfmt.asks_of(fields)
    ctx.flow.item = proccandidate.item(str(found["slug"]), mine, ctx.seg.sid, at, asks)
    ctx.result["procedure_candidate"] = {
        "slug": found["slug"],
        "sessions": proccandidate.sessions(seen, ctx.seg.sid),
        "needs": proccandidate.needed(steps),
    }
    return procfmt.CANDIDATE


def ran_step(ctx: Ctx, steps: list[str], ids: dict[str, str]) -> str:
    """The first step this segment ran, as evidence of its pitfall."""
    literal = ((s, procids.restore(s, ids)) for s in steps)
    return next(
        (s for s, ran in literal if procverify.grounded(ran, ctx.commands, ctx.digest or "")), ""
    )[:EVIDENCE_CHARS]


def settle(ctx: Ctx, sections: dict[str, str]) -> bool:
    """After the write: store the candidate (True), or drop the ones this flow answers, and offer
    a covered flow's pitfall. A state file that cannot be written never fails the run."""
    flow = ctx.flow
    if not isinstance(flow, Flow):
        return False
    try:
        if flow.item:
            proccandio.keep(ctx.cfg, flow.item, ctx.now)
            return True
        proccandio.forget(ctx.cfg, flow.proc, ctx.now)
    except OSError as exc:  # a busy lock is one too
        store.log_error(ctx.cfg, "procedure-candidates", exc)
        ctx.result.pop("procedure_candidate", None)
        return False
    if flow.lesson:
        offer(ctx, flow, sections)
    return False


def offer(ctx: Ctx, flow: Flow, sections: dict[str, str]) -> None:
    """The one pitfall goes the way of the `pitfalls` kind: same checks, same write."""
    item = {
        "text": flow.lesson,
        "evidence": flow.evidence,
        "triggers": list(flow.proc.triggers),
    }
    seen = replace(ctx, digest=f"{ctx.digest or ''}\n{flow.evidence}")
    placed, dropped = pitfalls.propose(seen, {pitfalls.KEY: [item]})
    try:
        pitfalls.write(ctx, placed)
    except (Refused, OSError) as exc:  # the flow itself is settled either way
        store.log_error(ctx.cfg, "procedure-pitfall", exc)
        placed, dropped = [], {f"error:{type(exc).__name__}": 1}
    if placed:
        sections[pitfalls.KEY] = "ok"
    ctx.result[COVERED]["pitfall"] = "written" if placed else f"dropped:{next(iter(dropped), '-')}"
